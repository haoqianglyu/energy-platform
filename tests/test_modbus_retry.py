"""Modbus 总线重试 + 每拍时间预算（12-04，实验台电表 meter-c1 间歇不应答）。

验收：
1. 丢帧（超时 / 无回应 / CRC 坏帧）后在本拍内重发，成功就出 GOOD，不出 BAD_COMM；
2. 重试次数用完仍失败 → BAD_COMM，只计一次失败；
3. 从站回 Modbus 异常码不重发；
4. 缺省 retries = 0，和以前一样只发一次；
5. 重发计入本拍时间预算：每次请求的超时不超过剩余时间，剩余时间不够就不发，一拍不会拖过截止；
   首读不够时间的 poll 跳过、计数、下一拍优先补读；
6. 串口超时不关口（关了重开 FTDI 口要 1.6 s），连接级错误照旧关；TCP 照旧任何错误都关；
7. 配置校验：retries 0–5 整数，只对 Modbus 总线。
"""
import copy
import queue
import socket
import threading
import time
import unittest

from pymodbus.exceptions import ConnectionException, ModbusIOException

from newco import cfgcheck, collector, drivers, modbus_ro
from newco.collector import BUDGET_MARGIN_S, COLLECT_FRAC, BusWorker
from newco.drivers import DriverError, PollDriver, Reading
from newco.pointmap import BAD_COMM, GOOD, load_site

LAB = load_site("config/site-lab.yaml")
DEV = {d.id: d for d in LAB.devices}
RS485 = [d for d in LAB.devices if d.bus == "rs485-a"]


# ---------------------------------------------------------------- modbus_ro：失败分类 / 关口 / 单次超时
class _CP:
    def __init__(self, timeout):
        self.timeout_connect = timeout


class _RR:
    def __init__(self, dev_id=1, fc=3, regs=(1, 2), error=False):
        self.dev_id, self.function_code, self.registers, self._err = dev_id, fc, list(regs), error

    def isError(self):  # noqa: N802  pymodbus 的接口名
        return self._err


class FakePymodbus:
    """替身 pymodbus 同步客户端：按脚本逐次返回 / 抛出；记下每次请求时的应答超时和 close 次数。"""

    def __init__(self, script, timeout=0.5):
        self.script = list(script)
        self.comm_params = _CP(timeout)
        self.connected = True
        self.closes = 0
        self.seen_timeouts = []

    def connect(self):
        self.connected = True
        return True

    def close(self):
        self.closes += 1
        self.connected = False

    def read_holding_registers(self, start, count, device_id):
        self.seen_timeouts.append(self.comm_params.timeout_connect)
        x = self.script.pop(0)
        if isinstance(x, Exception):
            raise x
        return x

    read_input_registers = read_holding_registers


def ro(script, serial=True, timeout=0.5):
    fake = FakePymodbus(script, timeout)
    return modbus_ro._ReadOnly(fake, keep_open_on_timeout=serial), fake


class ReadOnlyClassifyTest(unittest.TestCase):
    def test_no_response_is_retryable_and_serial_stays_open(self):
        r, fake = ro([ModbusIOException("No response received after 0 retries")])
        with self.assertRaises(modbus_ro.ModbusReadError) as cm:
            r.read(3, 1, 0x2000, 2)
        self.assertTrue(cm.exception.retryable)
        self.assertEqual(fake.closes, 0)                       # 串口超时不关口

    def test_tcp_closes_on_timeout_as_before(self):
        r, fake = ro([ModbusIOException("timeout")], serial=False)
        with self.assertRaises(modbus_ro.ModbusReadError) as cm:
            r.read(3, 1, 0x2000, 2)
        self.assertTrue(cm.exception.retryable)
        self.assertEqual(fake.closes, 1)

    def test_connection_error_closes_and_not_retryable(self):
        r, fake = ro([ConnectionException("port gone")])
        with self.assertRaises(modbus_ro.ModbusReadError) as cm:
            r.read(3, 1, 0x2000, 2)
        self.assertFalse(cm.exception.retryable)
        self.assertEqual(fake.closes, 1)

    def test_exception_code_not_retryable(self):
        r, fake = ro([_RR(error=True)])
        with self.assertRaises(modbus_ro.ModbusReadError) as cm:
            r.read(3, 1, 0x2000, 2)
        self.assertFalse(cm.exception.retryable)
        self.assertEqual(fake.closes, 0)

    def test_mismatched_frame_retryable(self):
        r, _ = ro([_RR(dev_id=2)])
        with self.assertRaises(modbus_ro.ModbusReadError) as cm:
            r.read(3, 1, 0x2000, 2)
        self.assertTrue(cm.exception.retryable)

    def test_timeout_override_clamped_and_restored(self):
        r, fake = ro([_RR(), _RR(), _RR()], timeout=0.5)
        self.assertEqual(r.read(3, 1, 0x2000, 2, timeout_s=0.2), [1, 2])
        r.read(3, 1, 0x2000, 2, timeout_s=3.0)                 # 不会比总线 timeout_s 还长
        r.read(3, 1, 0x2000, 2)
        self.assertEqual(fake.seen_timeouts, [0.2, 0.5, 0.5])
        self.assertEqual(fake.comm_params.timeout_connect, 0.5)

    def test_timeout_restored_after_error(self):
        r, fake = ro([ModbusIOException("x")], timeout=0.5)
        with self.assertRaises(modbus_ro.ModbusReadError):
            r.read(3, 1, 0x2000, 2, timeout_s=0.1)
        self.assertEqual(fake.comm_params.timeout_connect, 0.5)

    def test_rtu_serial_keeps_open_tcp_link_does_not(self):
        bus = {"id": "b", "driver": "modbus_rtu", "link": "serial", "port": "/dev/null-rs485", "timeout_s": 0.5}
        d = drivers.ModbusRtuDriver(bus)                       # 只建对象，不打开串口
        fake = FakePymodbus([ModbusIOException("x")])
        d.client._ReadOnly__client = fake
        with self.assertRaises(DriverError) as cm:
            d.read(DEV["meter-c1"], DEV["meter-c1"].template.polls[0])
        self.assertTrue(cm.exception.retryable)
        self.assertEqual(fake.closes, 0)
        d2 = drivers.ModbusRtuDriver({**bus, "link": "tcp", "host": "127.0.0.1", "port": 1})
        fake2 = FakePymodbus([ModbusIOException("x")])
        d2.client._ReadOnly__client = fake2
        with self.assertRaises(DriverError):
            d2.read(DEV["meter-c1"], DEV["meter-c1"].template.polls[0])
        self.assertEqual(fake2.closes, 1)


# ---------------------------------------------------------------- 驱动：配置
class DriverConfigTest(unittest.TestCase):
    BUS = {"id": "b", "driver": "modbus_rtu", "link": "serial", "port": "/dev/null-rs485", "baudrate": 9600, "timeout_s": 0.5}

    def test_default_zero_and_bounds(self):
        self.assertEqual(drivers.ModbusRtuDriver(self.BUS).retries, 0)
        self.assertEqual(drivers.ModbusRtuDriver({**self.BUS, "retries": 2}).retries, 2)
        self.assertEqual(drivers.ModbusTcpDriver({"id": "t", "host": "127.0.0.1", "port": 1, "retries": 1}).retries, 1)
        for bad in (-1, 6, True, "2", 1.0, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                drivers.ModbusRtuDriver({**self.BUS, "retries": bad})

    def test_gap_and_min_attempt(self):
        d = drivers.ModbusRtuDriver(self.BUS)
        self.assertAlmostEqual(d.char_s, 10 / 9600)
        self.assertEqual(d.retry_gap_s, drivers.RETRY_GAP_MIN_S)          # 9600：3.5 字符 3.6 ms < 20 ms 下限
        slow = drivers.ModbusRtuDriver({**self.BUS, "baudrate": 1200, "parity": "E"})
        self.assertAlmostEqual(slow.retry_gap_s, 3.5 * 11 / 1200)         # 低波特率按 3.5 字符
        pl = DEV["meter-c1"].template.polls[0]                            # 16 寄存器：8 + 37 字节
        self.assertAlmostEqual(d.min_attempt_s(pl), 45 * 10 / 9600 + drivers.REPLY_MARGIN_S)
        self.assertEqual(drivers.ModbusRtuDriver({**self.BUS, "timeout_s": 0.05}).min_attempt_s(pl), 0.05)

    def test_lab_bus_retries_2_timeout_kept(self):
        b = LAB.buses["rs485-a"]
        self.assertEqual((b["retries"], b["timeout_s"]), (2, 0.5))
        d = drivers.ModbusRtuDriver(b)
        self.assertEqual((d.retries, d.timeout_s), (2, 0.5))

    def test_bad_retries_bus_reports_bad_config(self):
        site = copy.deepcopy(LAB)
        site.buses = {"rs485-a": {**LAB.buses["rs485-a"], "retries": 9}}
        site.devices = RS485
        workers, _ = collector.build_drivers(site, queue.Queue(), {}, 1.0)
        self.assertIsNone(workers[0].driver)
        self.assertIn("retries", workers[0].config_error)


class CfgcheckTest(unittest.TestCase):
    IDENT = {"id": "gw", "tenant": "t", "site": "s"}

    def pack(self, **bus):
        return {"schema": 1, "gateway": dict(self.IDENT), "templates": {"m": {"points": [{"key": "u", "addr": 0}]}},
                "buses": [{"id": "b", "driver": "modbus_rtu", "link": "serial", "port": "/dev/rs485-a", **bus}],
                "devices": [{"id": "d", "bus": "b", "template": "m", "unit_id": 1}]}

    def test_retries(self):
        self.assertEqual(cfgcheck.check_config(self.pack(retries=2), self.IDENT), [])
        self.assertEqual(cfgcheck.check_config(self.pack(retries=drivers.MAX_RETRIES), self.IDENT), [])
        for bad in (-1, drivers.MAX_RETRIES + 1, True, "2", 1.5):
            self.assertTrue(cfgcheck.check_config(self.pack(retries=bad), self.IDENT), repr(bad))
        lora = self.pack()
        lora["buses"] = [{"id": "b", "driver": "lorawan_ug65", "retries": 1}]
        lora["templates"]["m"]["transport"] = "lorawan"
        self.assertTrue(any("retries" in e for e in cfgcheck.check_config(lora, self.IDENT)))


# ---------------------------------------------------------------- 总线线程：重试 + 预算
class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ScriptDriver(PollDriver):
    """按 (设备, poll 起始地址) 的脚本应答：'ok' / 'lost'（可重试，耗掉本次超时）/ 'exc'（异常码，立即返回）/ 'slow:x'。"""

    def __init__(self, clock, script, retries=0, timeout_s=0.5, gap=0.02, min_attempt=0.1, rtt=0.05):
        super().__init__({"id": "b"})
        self.clock, self.script, self.retries, self.timeout_s = clock, script, retries, timeout_s
        self.retry_gap_s, self._min, self.rtt = gap, min_attempt, rtt
        self.calls = []

    def min_attempt_s(self, poll):
        return self._min

    def read(self, dev, poll, timeout_s=None):
        t = self.timeout_s if timeout_s is None else min(self.timeout_s, timeout_s)
        self.calls.append((dev.id, poll.start if poll else None, round(t, 6)))
        seq = self.script.get((dev.id, poll.start if poll else None), ["ok"])
        what = seq.pop(0) if len(seq) > 1 else seq[0]
        if what == "lost":
            self.clock.t += t
            raise DriverError("No response received after 0 retries", retryable=True)
        if what == "exc":
            self.clock.t += self.rtt
            raise DriverError("exception response", retryable=False)
        self.clock.t += self.rtt
        return [Reading(dev.id, p.key, 1.0, GOOD, p.unit) for p in poll.points]


def worker(drv, clock, devices=RS485, stats=None):
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        clock.t += s
    w = BusWorker("rs485-a", drv, devices, queue.Queue(), 1.0, stats if stats is not None else {}, clock=clock, sleep=sleep)
    w.sleeps = sleeps
    return w


def by_dev(out):
    res = {}
    for r in out:
        res.setdefault(r.d, set()).add(r.q)
    return res


METER = ("meter-c1", 0x2000)
AI8 = ("ai8-lab", 0x0)
ENV = ("env-1", 0x0)


class BusRetryTest(unittest.TestCase):
    def test_lost_frame_then_retry_succeeds(self):
        clk = Clock()
        drv = ScriptDriver(clk, {METER: ["lost", "ok"]}, retries=2)
        stats = {}
        w = worker(drv, clk, stats=stats)
        out = w.poll_once(1, clk() + 0.75)
        self.assertEqual(by_dev(out), {"ai8-lab": {GOOD}, "meter-c1": {GOOD}})
        self.assertEqual(len([r for r in out if r.d == "meter-c1"]), len(DEV["meter-c1"].template.polls[0].points))
        self.assertEqual([c[:2] for c in drv.calls], [AI8, METER, METER])
        self.assertEqual(w.sleeps, [0.02])                         # 重发前静默
        self.assertEqual((stats.get("retry"), stats.get("retry_ok")), (1, 1))
        self.assertEqual(w.fails.get("meter-c1"), 0)
        self.assertLessEqual(clk(), 1000.75)                       # 没拖过截止

    def test_retries_exhausted_one_bad_comm(self):
        clk = Clock()
        drv = ScriptDriver(clk, {METER: ["lost"]}, retries=2, timeout_s=0.1)
        stats = {}
        w = worker(drv, clk, stats=stats)
        out = w.poll_once(1, None)                                 # 不限时：看次数
        self.assertEqual(by_dev(out)["meter-c1"], {BAD_COMM})
        self.assertEqual([c[:2] for c in drv.calls].count(METER), 3)   # 1 + 2 次重发
        self.assertEqual(stats.get("retry_exhausted"), 1)
        self.assertEqual(w.fails["meter-c1"], 1)                   # 一拍只算一次失败（降频按拍数，不按请求数）

    def test_exception_code_not_retried(self):
        clk = Clock()
        drv = ScriptDriver(clk, {METER: ["exc"]}, retries=2)
        stats = {}
        out = worker(drv, clk, stats=stats).poll_once(1, clk() + 0.75)
        self.assertEqual(by_dev(out)["meter-c1"], {BAD_COMM})
        self.assertEqual([c[:2] for c in drv.calls].count(METER), 1)
        self.assertNotIn("retry", stats)

    def test_default_zero_retries_sends_once(self):
        clk = Clock()
        drv = ScriptDriver(clk, {METER: ["lost", "ok"]})           # retries 缺省 0
        out = worker(drv, clk).poll_once(1, clk() + 0.75)
        self.assertEqual(by_dev(out)["meter-c1"], {BAD_COMM})
        self.assertEqual([c[:2] for c in drv.calls], [AI8, METER])

    def test_retry_after_other_first_reads(self):
        """先把本拍每个 poll 各读一遍，再用剩下的时间重发：别的设备的首读不会被重发挤掉。"""
        clk = Clock()
        drv = ScriptDriver(clk, {AI8: ["lost", "ok"]}, retries=1, timeout_s=0.2)
        out = worker(drv, clk).poll_once(10, clk() + 0.75)          # 第 10 拍：ai8、env、电表都到期
        self.assertEqual([c[:2] for c in drv.calls], [AI8, ENV, METER, AI8])
        self.assertEqual(by_dev(out), {"ai8-lab": {GOOD}, "env-1": {GOOD}, "meter-c1": {GOOD}})

    def test_retry_timeout_clamped_to_budget(self):
        """实验台：ai8 0.05 s → 电表首读 0.5 s 超时（到 0.55）→ 剩 0.2 s：重发的超时压到剩余时间，不等满 0.5 s。"""
        clk = Clock()
        drv = ScriptDriver(clk, {METER: ["lost", "lost", "lost"]}, retries=2)
        stats = {}
        w = worker(drv, clk, stats=stats)
        out = w.poll_once(1, clk() + 0.75)
        meter_calls = [c for c in drv.calls if c[:2] == METER]
        self.assertEqual(meter_calls[0][2], 0.5)
        self.assertAlmostEqual(meter_calls[1][2], 0.75 - 0.55 - 0.02)
        self.assertEqual(len(meter_calls), 2)                      # 第 2 次重发没时间了
        self.assertEqual(stats.get("retry_no_budget"), 1)
        self.assertEqual(by_dev(out)["meter-c1"], {BAD_COMM})
        self.assertLessEqual(clk(), 1000.75 + 1e-9)

    def test_no_budget_no_retry(self):
        clk = Clock()
        drv = ScriptDriver(clk, {METER: ["lost", "ok"]}, retries=2, min_attempt=0.25)
        stats = {}
        out = worker(drv, clk, stats=stats).poll_once(1, clk() + 0.75)   # 0.55 后只剩 0.2 < 0.02 + 0.25
        self.assertEqual(by_dev(out)["meter-c1"], {BAD_COMM})
        self.assertEqual(stats.get("retry_no_budget"), 1)
        self.assertEqual([c[:2] for c in drv.calls].count(METER), 1)

    def test_first_read_skipped_then_carried_next_tick(self):
        clk = Clock()
        drv = ScriptDriver(clk, {AI8: ["lost", "ok"]}, timeout_s=0.7)
        stats = {}
        w = worker(drv, clk, stats=stats)
        out = w.poll_once(1, clk() + 0.75)                        # ai8 超时吃掉 0.7 s，电表剩 0.05 < 0.1：跳过
        self.assertEqual(by_dev(out), {"ai8-lab": {BAD_COMM}})
        self.assertEqual(stats.get("budget_skip"), 1)
        self.assertNotIn("meter-c1", w.fails)                     # 跳过不算失败
        drv.calls.clear()
        energy = ("meter-c1", 0x4000)
        out = w.poll_once(2, clk() + 0.75)
        self.assertEqual([c[:2] for c in drv.calls], [METER, AI8])   # 跳过的电表排最前补读，本拍也到期的不重复读
        w.carry = [(DEV["meter-c1"], DEV["meter-c1"].template.polls[1])]   # 电能（60 s 一次）被跳过：下一拍最先补读
        drv.calls.clear()
        w.poll_once(3, clk() + 0.75)
        self.assertEqual([c[:2] for c in drv.calls], [energy, AI8, METER])
        self.assertEqual(w.carry, [])

    def test_skipped_poll_due_every_tick_not_starved(self):
        """Codex 第 1 轮必须修 1：每拍都到期、被预算挤掉的 poll 下一拍排最前，不会一直饿死。"""
        clk = Clock()
        drv = ScriptDriver(clk, {AI8: ["lost"]}, timeout_s=0.7)   # ai8 每次吃掉 0.7 s
        stats = {}
        w = worker(drv, clk, stats=stats)
        got = set()
        for tick in range(1, 5):
            out = w.poll_once(tick, clk() + 0.75)
            got |= {r.d for r in out}
        self.assertIn("meter-c1", got)
        # 第 1 拍电表被挤掉 → 第 2 拍排最前读到；第 3 拍又被挤 → 第 4 拍读到：隔拍轮到，不会一直饿死
        # （ai8 连续失败 3 拍后降频，第 4 拍不到期）
        self.assertEqual([c[0] for c in drv.calls], ["ai8-lab", "meter-c1", "ai8-lab", "ai8-lab", "meter-c1"])
        self.assertEqual(stats.get("budget_skip"), 2)

    def test_short_period_no_failure_unchanged(self):
        """Codex 第 1 轮必须修 2：周期短到预算放不下一次请求（0.1 s 周期 → 0.03 s）：没有失败就照旧全发、不压超时、不跳过。"""
        clk = Clock()
        drv = ScriptDriver(clk, {}, min_attempt=0.05, rtt=0.01)
        stats = {}
        out = worker(drv, clk, stats=stats).poll_once(1, clk() + COLLECT_FRAC * 0.1 - BUDGET_MARGIN_S)
        self.assertEqual(by_dev(out), {"ai8-lab": {GOOD}, "meter-c1": {GOOD}})
        self.assertEqual([c[2] for c in drv.calls], [0.5, 0.5])          # 总线 timeout_s，没被压
        self.assertNotIn("budget_skip", stats)

    def test_full_tick_without_failures_unchanged(self):
        """Opus 第 1 轮必须修 1：12 台表一拍 0.72 s、没有失败（改前全部 GOOD）→ 改后每拍也全部读到，不按预算跳过。"""
        from collections import Counter
        from types import SimpleNamespace

        class FixedDriver(PollDriver):
            def __init__(self, clk):
                super().__init__({"id": "b"})
                self.clk, self.calls, self.timeouts = clk, Counter(), set()

            def min_attempt_s(self, poll):
                return 0.097                       # = ModbusRtuDriver 9600 / 16 寄存器

            def read(self, dev, poll, timeout_s=None):
                self.clk.t += 0.06
                self.calls[dev.id] += 1
                self.timeouts.add(timeout_s)
                return [Reading(dev.id, "p", 1.0, GOOD, "")]

        def dev(i):
            pl = SimpleNamespace(fc=3, start=0, count=16, interval_s=1, points=(SimpleNamespace(key="p", unit=""),))
            return SimpleNamespace(id=f"m{i}", template=SimpleNamespace(polls=[pl], interval_s=1, points={}))

        clk = Clock()
        drv = FixedDriver(clk)
        stats = {}
        w = BusWorker("b", drv, [dev(i) for i in range(12)], queue.Queue(), 1.0, stats, clock=clk, sleep=lambda s: None)
        for tick in range(1, 6):
            start = clk.t = 1000.0 + tick
            w.poll_once(tick, start + COLLECT_FRAC - BUDGET_MARGIN_S)
        self.assertEqual(drv.calls["m11"], 5)
        self.assertEqual(drv.timeouts, {None})
        self.assertNotIn("budget_skip", stats)

    def test_fast_failure_does_not_shrink_full_tick(self):
        """Opus 第 2 轮必须修 1：很快返回的失败（异常码，60 ms）不耗额外时间，满拍里后面的表照常每拍读到。"""
        from collections import Counter
        from types import SimpleNamespace

        class ExcDriver(PollDriver):
            def __init__(self, clk):
                super().__init__({"id": "b"})
                self.clk = clk

            def min_attempt_s(self, poll):
                return 0.097

            def read(self, dev, poll, timeout_s=None):
                self.clk.t += 0.06
                if dev.id == "m0":
                    raise DriverError("exception response", retryable=False)
                return [Reading(dev.id, "p", 1.0, GOOD, "")]

        def dev(i):
            pl = SimpleNamespace(fc=3, start=0, count=16, interval_s=1, points=(SimpleNamespace(key="p", unit=""),))
            return SimpleNamespace(id=f"m{i}", template=SimpleNamespace(polls=[pl], interval_s=1, points={}))

        clk = Clock()
        stats = {}
        w = BusWorker("b", ExcDriver(clk), [dev(i) for i in range(12)], queue.Queue(), 1.0, stats, clock=clk, sleep=lambda s: None)
        good = Counter()
        for tick in range(1, 7):
            start = clk.t = 1000.0 + tick
            good.update(r.d for r in w.poll_once(tick, start + COLLECT_FRAC - BUDGET_MARGIN_S) if r.q == GOOD)
        self.assertEqual(dict(good), {f"m{i}": 6 for i in range(1, 12)}, stats)
        self.assertNotIn("budget_skip", stats)

    def test_exhausted_emits_one_set_of_bad_comm(self):
        """Opus 第 1 轮必须修 2：重试耗尽 / 预算不够放弃，同一 poll 只出一组 BAD_COMM（不按请求数重复）。"""
        n = len(DEV["meter-c1"].template.polls[0].points)
        clk = Clock()
        out = worker(ScriptDriver(clk, {METER: ["lost"]}, retries=2, timeout_s=0.1), clk).poll_once(1, None)
        self.assertEqual([r.q for r in out if r.d == "meter-c1"], [BAD_COMM] * n)
        clk = Clock()
        out = worker(ScriptDriver(clk, {METER: ["lost", "lost", "lost"]}, retries=2), clk).poll_once(1, clk() + 0.75)
        self.assertEqual([r.q for r in out if r.d == "meter-c1"], [BAD_COMM] * n)
        clk = Clock()
        out = worker(ScriptDriver(clk, {METER: ["lost", "exc"]}, retries=2), clk).poll_once(1, clk() + 0.75)
        self.assertEqual([r.q for r in out if r.d == "meter-c1"], [BAD_COMM] * n)

    def test_skipped_polls_read_first_next_tick(self):
        """Opus 第 1 轮必须修 2：走真实的跳过路径——被挤掉的 poll（含 60 s 一次的电能）下一拍排最前补读。"""
        clk = Clock()
        drv = ScriptDriver(clk, {AI8: ["lost", "ok"]}, timeout_s=0.7)
        stats = {}
        w = worker(drv, clk, stats=stats)
        out = w.poll_once(60, clk() + 0.75)          # ai8、env、电表两个 poll 都到期；ai8 超时吃掉预算 → 跳过 3 个
        self.assertEqual(stats.get("budget_skip"), 3)
        self.assertEqual(by_dev(out), {"ai8-lab": {BAD_COMM}})
        drv.calls.clear()
        out = w.poll_once(61, clk() + 0.75)
        self.assertEqual([c[:2] for c in drv.calls], [ENV, METER, ("meter-c1", 0x4000), AI8])
        self.assertEqual(len([r for r in out if r.k == "energy_imp_kwh"]), 1)
        self.assertEqual(w.carry, [])

    def test_first_read_timeout_clamped(self):
        clk = Clock()
        drv = ScriptDriver(clk, {AI8: ["lost"], METER: ["lost"]}, timeout_s=0.5)
        out = worker(drv, clk).poll_once(1, clk() + 0.75)
        self.assertEqual([c[2] for c in drv.calls], [0.5, 0.25])   # 电表首读只给剩下的 0.25 s
        self.assertEqual(by_dev(out), {"ai8-lab": {BAD_COMM}, "meter-c1": {BAD_COMM}})
        self.assertLessEqual(clk(), 1000.75)

    def test_backoff_counts_ticks_not_requests(self):
        clk = Clock()
        drv = ScriptDriver(clk, {METER: ["lost"]}, retries=2, timeout_s=0.1)
        w = worker(drv, clk)
        for tick in range(1, collector.FAIL_BACKOFF_N + 1):
            w.poll_once(tick, None)
        self.assertEqual(w.fails["meter-c1"], collector.FAIL_BACKOFF_N)   # 3 拍 × 3 次请求，计 3 次失败 → 降频
        self.assertNotIn("meter-c1", {d.id for d, _ in collector.due_polls(RS485, collector.FAIL_BACKOFF_N + 1, 1.0, w.fails)})


class PollLoopDeadlineTest(unittest.TestCase):
    def test_trigger_gets_budget_deadline(self):
        got = []

        class W:
            bus_id = "b"

            def trigger(self, tick, deadline=None):
                got.append((tick, deadline - time.monotonic(), time.time()))
                return False

        collector.poll_loop(None, [W()], queue.Queue(), queue.Queue(), [], 0.2, lambda: bool(got))
        _, left, now = got[0]
        start = (now + 0.001) // 0.2 * 0.2   # 本拍起点（主循环醒晚了，预算就相应少）
        # 截止 = 拍起点 + 0.8 × 周期 - 余量，换成单调时钟
        self.assertAlmostEqual(left, start + COLLECT_FRAC * 0.2 - BUDGET_MARGIN_S - now, delta=0.005)
        self.assertLessEqual(left, COLLECT_FRAC * 0.2 - BUDGET_MARGIN_S + 0.005)


# ---------------------------------------------------------------- 真 pymodbus 串口客户端 + 假串口：一次请求总耗时封顶
def rtu_reply(unit, n, values=None, bad_crc=False):
    from pymodbus.framer import FramerRTU
    vals = values or [0] * n
    f = bytes([unit, 3, 2 * n]) + b"".join(v.to_bytes(2, "big") for v in vals)
    f += FramerRTU.compute_CRC(f).to_bytes(2, "big")
    return f[:-1] + bytes([f[-1] ^ 0xFF]) if bad_crc else f


class FakeSerial:
    """假串口：每次 write（发请求）取下一份计划 [(相对发送时刻的秒数, 字节), ...]，到点出现在收缓冲里。"""

    def __init__(self, plans):
        self.plans, self.plan, self.t, self.buf, self.is_open, self.flushed = list(plans), [], 0.0, b"", True, 0
        self.inter_byte_timeout = 0

    def _pump(self):
        now = time.monotonic()
        while self.plan and now - self.t >= self.plan[0][0]:
            self.buf += self.plan.pop(0)[1]

    @property
    def in_waiting(self):
        self._pump()
        return len(self.buf)

    def read(self, n):
        self._pump()
        d, self.buf = self.buf[:n], self.buf[n:]
        return d

    def write(self, b):
        self._pump()
        self.t = time.monotonic()
        self.plan = list(self.plans.pop(0)) if self.plans else []
        return len(b)

    def reset_input_buffer(self):
        self._pump()
        self.buf, self.flushed = b"", self.flushed + 1

    def close(self):
        self.is_open = False


class SerialBoundTest(unittest.TestCase):
    BUS = {**LAB.buses["rs485-a"], "port": "/dev/null-rs485"}   # 实验台 rs485-a：9600、timeout 0.5、retries 2、串口

    def driver(self, plans, **bus):
        d = drivers.ModbusRtuDriver({**self.BUS, **bus})
        c = d.client._ReadOnly__client
        c.socket = FakeSerial(plans)
        return d, c.socket

    def test_bad_crc_late_in_attempt_does_not_double_timeout(self):
        """pymodbus 每次 recv 重新计超时：坏帧在 0.28 s 到，以前要等到约 0.6 s；现在整次请求封顶 0.3 s。"""
        meter = DEV["meter-c1"]
        pl = meter.template.polls[0]
        d, _ = self.driver([[(0.28, rtu_reply(1, pl.count, bad_crc=True))]], timeout_s=0.3)
        t0 = time.monotonic()
        with self.assertRaises(DriverError) as cm:
            d.read(meter, pl)
        self.assertTrue(cm.exception.retryable)
        self.assertLess(time.monotonic() - t0, 0.3 + 0.06)

    def test_partial_frame_bounded(self):
        meter = DEV["meter-c1"]
        pl = meter.template.polls[0]
        d, _ = self.driver([[(0.1, rtu_reply(1, pl.count)[:10])]])
        t0 = time.monotonic()
        with self.assertRaises(DriverError):
            d.read(meter, pl, timeout_s=0.2)
        self.assertLess(time.monotonic() - t0, 0.2 + 0.06)

    def test_worker_never_past_deadline_with_garbled_retry(self):
        """Opus 自审必须修 1 的复现：首读无回应，按剩余预算压短的重发里来了坏帧 → 以前 +0.89 s 才交结果（整拍作废）。"""
        meter = DEV["meter-c1"]
        n = meter.template.polls[0].count
        for at in (0.08, 0.15):
            d, _ = self.driver([[], [(at, rtu_reply(1, n, bad_crc=True))]])
            w = BusWorker("rs485-a", d, [meter], queue.Queue(), 1.0, {})
            t0 = time.monotonic()
            out = w.poll_once(1, t0 + COLLECT_FRAC - BUDGET_MARGIN_S)   # poll_loop 给的：拍起点 + 0.8 s - 余量
            self.assertLess(time.monotonic() - t0, COLLECT_FRAC, at)    # 核心截止前交结果
            self.assertEqual({r.q for r in out}, {BAD_COMM})

    def test_lost_frame_then_retry_succeeds_on_serial(self):
        meter = DEV["meter-c1"]
        n = meter.template.polls[0].count
        d, sock = self.driver([[], [(0.05, rtu_reply(1, n))]])
        stats = {}
        w = BusWorker("rs485-a", d, [meter], queue.Queue(), 1.0, stats)
        t0 = time.monotonic()
        out = w.poll_once(1, t0 + COLLECT_FRAC - BUDGET_MARGIN_S)
        self.assertEqual({r.q for r in out}, {GOOD})
        self.assertEqual(stats.get("retry_ok"), 1)
        self.assertTrue(sock.is_open)                               # 超时没关口
        self.assertLess(time.monotonic() - t0, COLLECT_FRAC)

    def test_flush_error_is_connection_error(self):
        """Opus 第 1 轮建议 1：清收缓冲时 USB 转串口掉线（pyserial 抛 OSError）→ 按连接级错误（关口、不重试），本拍别的读数照出。"""
        meter, ai8 = DEV["meter-c1"], DEV["ai8-lab"]
        d, sock = self.driver([[], [(0.02, rtu_reply(4, ai8.template.polls[0].count))]], timeout_s=0.1)

        def boom():
            raise OSError(5, "Input/output error")
        sock.reset_input_buffer = boom
        with self.assertRaises(DriverError):
            d.read(meter, meter.template.polls[0])                 # 超时：口不关，下一个请求前要清缓冲
        with self.assertRaises(DriverError) as cm:
            d.read(ai8, ai8.template.polls[0])
        self.assertFalse(cm.exception.retryable)
        self.assertFalse(sock.is_open)

    def test_stale_reply_flushed_before_next_request(self):
        """口不关之后：首读超时（0.3 s），迟到的应答 0.45 s 才到、躺在收缓冲里 → 下一个请求前清收缓冲，不会被当成它的应答。"""
        meter = DEV["meter-c1"]
        n = meter.template.polls[0].count
        stale = rtu_reply(1, n, values=[0xDEAD] * n)
        ok = [(0.05, rtu_reply(1, n, values=[7] * n))]
        d, sock = self.driver([[(0.45, stale)], ok, ok], timeout_s=0.3)
        pl = meter.template.polls[0]
        with self.assertRaises(DriverError):
            d.read(meter, pl)
        time.sleep(0.25)                                            # 迟到的应答到了收缓冲
        regs = d.client.read(pl.fc, meter.unit_id, pl.start, pl.count)
        self.assertEqual(regs, [7] * n)
        self.assertEqual(sock.flushed, 1)
        self.assertEqual(d.client.read(pl.fc, meter.unit_id, pl.start, pl.count), [7] * n)
        self.assertEqual(sock.flushed, 1)                           # 成功之后不再额外静默 / 清缓冲


# ---------------------------------------------------------------- 端到端：真 pymodbus（RTU over TCP）对一个会丢帧的从站
def crc16(b: bytes) -> bytes:
    crc = 0xFFFF
    for x in b:
        crc ^= x
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc.to_bytes(2, "little")


class FlakySlave(threading.Thread):
    """RTU over TCP 从站：按脚本对每个请求 'drop'（不回）/ 'ok' / 'exc'（异常码 02）/ 'badcrc'（CRC 错的帧）。"""

    def __init__(self, script):
        super().__init__(daemon=True)
        self.script, self.requests = list(script), 0
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.srv.settimeout(5)
        self.port = self.srv.getsockname()[1]
        self.stop = False

    def run(self):
        while not self.stop:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            conn.settimeout(5)
            with conn:
                while not self.stop:
                    try:
                        req = conn.recv(8)
                    except OSError:
                        break
                    if len(req) < 8:
                        break
                    self.requests += 1
                    what = self.script.pop(0) if self.script else "ok"
                    unit, fc, n = req[0], req[1], int.from_bytes(req[4:6], "big")
                    if what == "drop":
                        continue
                    if what == "exc":
                        body = bytes([unit, fc | 0x80, 0x02])
                        conn.sendall(body + crc16(body))
                        continue
                    body = bytes([unit, fc, 2 * n]) + b"".join(i.to_bytes(2, "big") for i in range(n))
                    frame = body + crc16(body)
                    conn.sendall(frame[:-1] + bytes([frame[-1] ^ 0xFF]) if what == "badcrc" else frame)

    def close(self):
        self.stop = True
        self.srv.close()


class EndToEndTest(unittest.TestCase):
    def run_bus(self, script, retries):
        slave = FlakySlave(script)
        slave.start()
        self.addCleanup(slave.close)
        bus = {"id": "rs485-a", "driver": "modbus_rtu", "link": "tcp", "host": "127.0.0.1", "port": slave.port,
               "timeout_s": 0.15, "retries": retries}
        drv = drivers.ModbusRtuDriver(bus)
        self.addCleanup(drv.close)
        meter = DEV["meter-c1"]
        stats = {}
        w = BusWorker("rs485-a", drv, [meter], queue.Queue(), 1.0, stats)
        out = w.poll_once(1, None)   # 不限时：这里看真 pymodbus 下的失败分类和次数（预算由上面假时钟的用例钉住）
        return out, stats, slave

    def test_dropped_frame_recovered(self):
        out, stats, slave = self.run_bus(["drop", "ok"], retries=2)
        self.assertEqual({r.q for r in out}, {GOOD})
        self.assertEqual((slave.requests, stats.get("retry_ok")), (2, 1))

    def test_crc_error_recovered(self):
        out, stats, slave = self.run_bus(["badcrc", "ok"], retries=2)
        self.assertEqual({r.q for r in out}, {GOOD})
        self.assertEqual(slave.requests, 2)

    def test_exhausted(self):
        out, stats, slave = self.run_bus(["drop", "drop", "drop", "ok"], retries=2)
        self.assertEqual([r.q for r in out], [BAD_COMM] * len(DEV["meter-c1"].template.polls[0].points))
        self.assertEqual((slave.requests, stats.get("retry_exhausted")), (3, 1))

    def test_exception_code_not_retried(self):
        out, stats, slave = self.run_bus(["exc", "ok"], retries=2)
        self.assertEqual({r.q for r in out}, {BAD_COMM})
        self.assertEqual(slave.requests, 1)

    def test_without_retries_old_behaviour(self):
        out, _, slave = self.run_bus(["drop", "ok"], retries=0)
        self.assertEqual({r.q for r in out}, {BAD_COMM})
        self.assertEqual(slave.requests, 1)


if __name__ == "__main__":
    unittest.main()
