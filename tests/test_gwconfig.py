"""网关端接收云端配置（二期第 12 段）：验签 / 目标网关 / 序号 / 结构 / 版本 / 试读 / 原子落盘 / 自动回滚 / local 不变 / 写功能码。
密钥测试里临时生成，不落仓库。"""
import copy
import json
import os
import tempfile
import unittest

from newco import configd, gateway, gwconfig, modbus_ro
from newco.drivers import DriverError, Reading
from tests.test_gateway import FakeClient, SyncedTS, lab_cfg

GW = "gw-t-01"
IDENT = {"id": GW, "tenant": "t1", "site": "st-1"}


def pack(**over):
    c = {"schema": 1, "gateway": dict(IDENT, poll_interval_s=1), "data_source": "simulated", "simulator": {},
         "buses": [{"id": "rs485-a", "driver": "modbus_rtu", "link": "tcp", "host": "127.0.0.1", "port": 5021}],
         "templates": {"meter": {"transport": "modbus", "byte_order": "ABCD",
                                 "points": [{"key": "p_total", "addr": 0, "type": "float32", "unit": "kW", "range": [0, 100]},
                                            {"key": "u", "addr": 2, "type": "float32", "unit": "V"}],
                                 "polls": [{"fc": 3, "start": 0, "count": 4}]}},
         "profiles": {"meter": {"profile_id": 1, "model_id": 1, "version": 1}},
         "devices": [{"id": "m1", "bus": "rs485-a", "template": "meter", "unit_id": 1, "name": "电表 1"},
                     {"id": "m2", "bus": "rs485-a", "template": "meter", "unit_id": 2}]}
    c.update(over)
    return c


class FakeDrv:
    dead: set = set()
    value = 50.0

    def __init__(self, bus):
        self.bus = bus

    def open(self):
        pass

    def close(self):
        pass

    def read(self, dev, poll):
        if dev.id in FakeDrv.dead:
            raise DriverError("timeout")
        return [Reading(dev.id, p.key, FakeDrv.value, "GOOD", p.unit) for p in poll.points]


def factory(cls, bus):
    return FakeDrv(bus)


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.signer = configd.Signer.generate()
        self.clk = Clock()
        FakeDrv.dead, FakeDrv.value = set(), 50.0
        self.watch = gwconfig.GoodWatch(now=self.clk)
        self.ap = self.applier()

    def tearDown(self):
        self.d.cleanup()

    def applier(self, fault=None, watch=None):
        return gwconfig.Applier(GW, IDENT, self.signer.public_b64, gwconfig.Store(self.d.name, fault), "0.2.0",
                                watch=watch or self.watch, factory=factory, now=self.clk)

    def msg(self, seq, content=None, gw=GW, signer=None, ver="abcdef012345"):
        return configd.build_message(signer or self.signer, gw, seq, ver, content or pack(), "2026-11-16T00:00:00+00:00").encode()

    def apply_ok(self, seq, content=None):
        acks, restart = self.ap.handle(self.msg(seq, content))
        self.assertTrue(restart, acks)
        self.assertEqual([a["status"] for a in acks], ["received"])
        self.ap = self.applier()
        self.ap.recover()
        self.assertIsNotNone(self.ap.load_current())
        return acks

    def assert_rejected(self, m, reason):
        before = (self.ap.store.linked_seq(), sorted(os.listdir(self.d.name)))
        acks, restart = self.ap.handle(m)
        self.assertFalse(restart)
        self.assertEqual(acks[-1]["status"], "rejected", acks)
        self.assertIn(reason, acks[-1]["reason"])
        self.assertEqual(self.ap.store.linked_seq(), before[0])   # 旧配置原样
        self.assertEqual([f for f in sorted(os.listdir(self.d.name)) if f.endswith(".json") and f != "state.json"],
                         [f for f in before[1] if f.endswith(".json") and f != "state.json"])


class VerifyTest(Base):
    def test_apply_then_applied_ack(self):
        self.apply_ok(5)
        self.assertEqual(self.ap.store.linked_seq(), 5)
        self.assertEqual(self.ap.state["pending_ack"]["status"], "applied")
        self.assertEqual(self.ap.site.cfg_version, "abcdef012345")   # 直接用配置包里的版本，不再本机哈希

    def test_bad_signature(self):
        other = configd.Signer.generate()
        env = json.loads(self.msg(5, signer=other))
        env["kid"] = self.signer.kid
        self.assert_rejected(json.dumps(env).encode(), "bad_signature")
        env = json.loads(self.msg(5))
        env["payload"] = env["payload"].replace('"seq":5', '"seq":6')
        self.assert_rejected(json.dumps(env).encode(), "bad_signature")

    def test_wrong_kid(self):
        self.assert_rejected(self.msg(5, signer=configd.Signer.generate()), "bad_kid")

    def test_wrong_gateway(self):
        self.assert_rejected(self.msg(5, gw="gw-other"), "wrong_gateway")
        c = pack()
        c["gateway"]["site"] = "st-2"
        self.assert_rejected(self.msg(6, c), "gateway.site 与本机不一致")

    def test_seq_replay_and_duplicate(self):
        self.apply_ok(5)
        self.assert_rejected(self.msg(4), "stale")
        acks, restart = self.ap.handle(self.msg(5))          # 同序号同内容：回当前状态，不回 rejected
        self.assertEqual((acks[0]["status"], restart), ("applied", False))
        c = pack()
        c["devices"].pop()
        self.assert_rejected(self.msg(5, c), "seq_conflict")

    def test_unknown_fields(self):
        for mut in (lambda c: c.update(extra=1), lambda c: c["gateway"].update(x=1),
                    lambda c: c["templates"]["meter"]["polls"][0].update(fc=6),
                    lambda c: c["templates"]["meter"]["polls"][0].update(coil=1),
                    lambda c: c["templates"]["meter"]["points"][0].update(write=True),
                    lambda c: c["devices"][0].update(nested={"a": 1}),
                    lambda c: c["devices"][0].update(token="s3cret"),
                    lambda c: c["buses"][0].update(password="x")):
            c = pack()
            mut(c)
            self.assert_rejected(self.msg(self.ap.state["watermark"] + 1, c), "schema")

    def test_gateway_version_too_low(self):
        self.assert_rejected(self.msg(5, pack(min_gateway_version="9.0")), "version")

    def test_size_and_json(self):
        self.assert_rejected(b"x" * (gwconfig.MAX_MESSAGE + 1), "too_large")
        self.assert_rejected(b'{"kid":1}', "bad_envelope")


class TrialTest(Base):
    def test_one_device_silent_rejects(self):
        self.apply_ok(5)
        FakeDrv.dead = {"m2"}
        c = pack()
        c["devices"][1]["unit_id"] = 3
        self.assert_rejected(self.msg(6, c), "trial")
        self.assertEqual(self.ap.store.linked_seq(), 5)

    def test_critical_out_of_range_rejects(self):
        FakeDrv.value = 500.0
        self.assert_rejected(self.msg(5), "不在量程")

    def test_range_only_change_is_reread(self):
        self.apply_ok(5)
        c = pack()
        c["templates"]["meter"]["points"][0]["range"] = [0, 1]
        self.assert_rejected(self.msg(6, c), "不在量程")

    def test_weird_shapes_rejected_not_raised(self):
        for mut in (lambda c: c["buses"][0].update(id=[]), lambda c: c["devices"][0].update(bus={}),
                    lambda c: c["simulator"].update(private_key="x"), lambda c: c["buses"][0].update(foo=1),
                    lambda c: c["templates"]["meter"].update(foo=1), lambda c: c["devices"][0].update(api_key="x"),
                    lambda c: c["buses"][0].update(port="/dev/../etc/x"), lambda c: c["buses"][0].update(id="a\n")):
            c = pack()
            mut(c)
            self.assert_rejected(self.msg(self.ap.state["watermark"] + 1, c), "schema")

    def test_driver_fields_and_transport_match(self):
        bad = (lambda c: c["buses"][0].update(link="sim"),
               lambda c: c["templates"]["meter"].update(transport="miot"),
               lambda c: c["buses"].append({"id": "rs485-b", "driver": "modbus_rtu", "port": "/dev/ttyX"}) or
               c["buses"].append({"id": "rs485-c", "driver": "modbus_rtu", "port": "/dev/ttyX"}),
               lambda c: c["buses"].append({"id": "lora", "driver": "lorawan_ug65", "port": "/dev/rs485-a"}))
        for mut in bad:
            c = pack()
            mut(c)
            self.assert_rejected(self.msg(self.ap.state["watermark"] + 1, c), "schema")

    def test_critical_point_must_be_read(self):
        c = pack()
        c["templates"]["meter"]["points"].append({"key": "x", "addr": 10, "type": "uint16", "unit": "", "range": [0, 1]})
        c["templates"]["meter"]["polls"].append({"fc": 3, "start": 10, "count": 1})
        orig = FakeDrv.read
        FakeDrv.read = lambda self, dev, poll: [] if poll.start == 10 else orig(self, dev, poll)
        try:
            self.assert_rejected(self.msg(5, c), "没有被读到")
        finally:
            FakeDrv.read = orig

    def test_borrow_endpoint_closes_and_shares_lock(self):
        import threading
        from types import SimpleNamespace
        closed = []
        drv = SimpleNamespace(close=lambda: closed.append(1))
        lk = threading.Lock()
        site = SimpleNamespace(buses={"a": {"driver": "modbus_rtu", "port": "/dev/x"}, "b": {"driver": "modbus_rtu", "port": "/dev/x"}})
        ws = [SimpleNamespace(bus_id="a", driver=drv, lock=lk), SimpleNamespace(bus_id="b", driver=drv, lock=lk)]
        with gateway.borrow_endpoint(ws, site, gwconfig.endpoint(site.buses["a"])):
            self.assertTrue(lk.locked())
        self.assertEqual(len(closed), 2)
        self.assertFalse(lk.locked())

    def test_lora_static_check(self):
        c = pack()
        c["buses"].append({"id": "lora", "driver": "lorawan_ug65", "host": "127.0.0.1", "port": 1883})
        c["templates"]["th"] = {"transport": "lorawan", "decoder": "milesight_em300",
                                "points": [{"key": "t", "type": "float32", "unit": "C", "field": "temperature"}]}
        c["devices"].append({"id": "th1", "bus": "lora", "template": "th"})
        self.assert_rejected(self.msg(5, c), "dev_eui")

    def test_unchanged_devices_not_reread(self):
        self.apply_ok(5)
        FakeDrv.dead = {"m1"}
        c = pack()
        c["devices"][1]["unit_id"] = 3   # 只动 m2，m1 不应答也不影响
        acks, restart = self.ap.handle(self.msg(6, c))
        self.assertTrue(restart, acks)


class PowerLossTest(Base):
    def crash_at(self, step):
        def fault(s):
            if s == step:
                raise OSError("power loss")
        return fault

    def test_power_loss_keeps_old(self):
        self.apply_ok(5)
        for step in ("before_link", "before_rename:7.json", "before_rename:state.json"):
            seq = self.ap.state["watermark"] + 1
            ap = self.applier(fault=self.crash_at(step))
            acks, restart = ap.handle(self.msg(seq, pack(data_source="field")))
            if step == f"before_rename:{seq}.json":   # 写 {seq}.json 失败：还没动 state / 软链接，直接拒收不重启
                self.assertEqual((restart, acks[-1]["status"]), (False, "rejected"), step)
            else:                                    # 切换开始后出错 → 请求重启，由 recover() 收尾
                self.assertTrue(restart, step)
            self.ap = self.applier()
            self.ap.recover()
            self.assertEqual(self.ap.store.linked_seq(), 5, step)
            self.assertIsNotNone(self.ap.load_current())


class RollbackTest(Base):
    def test_good_ratio_halved_rolls_back(self):
        self.apply_ok(5)
        self.ap.ack_sent()
        good = [Reading("m1", "p_total", 1.0, "GOOD", "kW")] * 100
        self.watch.record(good)
        c = pack()
        c["devices"][1]["unit_id"] = 3
        self.ap.handle(self.msg(6, c))
        self.assertEqual(self.ap.store.linked_seq(), 6)
        w2 = gwconfig.GoodWatch(now=self.clk)
        self.ap = self.applier(watch=w2)
        self.ap.recover()
        self.ap.load_current()
        w2.record([Reading("m1", "p_total", None, "BAD_COMM", "kW")] * 80 + good[:20])
        self.clk.t += 30
        self.assertEqual(self.ap.tick(), ([], False))   # 未到最短观察时间
        self.clk.t += 40
        acks, restart = self.ap.tick()
        self.assertTrue(restart)
        self.assertEqual((acks[0]["status"], acks[0]["seq"]), ("rolled_back", 6))
        self.assertEqual(self.ap.store.linked_seq(), 5)
        self.ap = self.applier()
        acks, restart = self.ap.handle(self.msg(6, c))   # 保留消息再来：不装回去，回 rolled_back
        self.assertEqual((acks[0]["status"], restart), ("rolled_back", False))

    def test_crash_loop_rolls_back(self):
        self.apply_ok(5)
        c = pack()
        c["devices"][1]["unit_id"] = 3
        self.ap.handle(self.msg(6, c))
        for _ in range(4):                       # 切换那次重启不算，之后再崩 3 次
            self.ap = self.applier()
            self.ap.recover()
        acks, restart = self.ap.tick()
        self.assertEqual((acks[0]["status"], restart), ("rolled_back", True))

    def test_loop_stops_after_rollback(self):
        import threading
        self.apply_ok(5)
        c = pack()
        c["devices"][1]["unit_id"] = 3
        self.ap.handle(self.msg(6, c))
        rt = gwconfig.Runtime.__new__(gwconfig.Runtime)
        rt.ap, rt.bus_lock = self.applier(), None
        rt.ap.recover()
        rt.ap.state["watch"]["restarts"] = 3
        rt.inbox = __import__("queue").Queue()
        rt.inbox.put(self.msg(7, pack(data_source="field")))
        stop, conn, restarted = threading.Event(), threading.Event(), []
        rt.loop(stop, conn, lambda a: False, lambda: restarted.append(1))
        self.assertEqual(restarted, [1])
        self.assertEqual(rt.inbox.qsize(), 1)                 # 回滚后没有继续处理 seq 7
        self.assertEqual(rt.ap.state["pending_ack"]["status"], "rolled_back")

    def test_crash_loop_rolls_back_at_startup(self):
        self.apply_ok(5)
        c = pack()
        c["devices"][1]["unit_id"] = 3
        self.ap.handle(self.msg(6, c))
        kf = self.d.name + ".pub"
        with open(kf, "w") as f:
            f.write(self.signer.public_b64)
        cfg = {"gateway_id": GW, "tenant": "t1", "site": "st-1", "cloud": {"dir": self.d.name, "public_key_file": kf}}
        for _ in range(3):
            gwconfig.Runtime(cfg, "0.2.0", factory=factory)
        rt = gwconfig.Runtime(cfg, "0.2.0", factory=factory)   # 不调 tick：启动时就回滚
        self.assertEqual(rt.ap.store.linked_seq(), 5)
        self.assertEqual(rt.ap.state["pending_ack"]["status"], "rolled_back")
        os.unlink(kf)

    def test_rollback_power_loss_recovers(self):
        self.apply_ok(5)
        c = pack()
        c["devices"][1]["unit_id"] = 3
        self.ap.handle(self.msg(6, c))
        box = {}

        def fault(s):
            ap = box["ap"]
            if s == "before_rename:state.json" and ap.store.linked_seq() == 5:   # 软链接已指回 5、状态还没补完
                raise OSError("power loss")
        box["ap"] = self.applier(fault=fault)
        box["ap"].recover()
        box["ap"].load_current()
        self.assertEqual(box["ap"].rollback("test"), ([], True))
        self.ap = self.applier()
        self.ap.recover()
        self.assertEqual((self.ap.store.linked_seq(), self.ap.state["current_seq"]), (5, 5))
        self.assertEqual(self.ap.state["outcomes"]["6"]["status"], "rolled_back")


class LocalModeUnchangedTest(unittest.TestCase):
    def test_local_status_will_and_subscriptions_identical(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = lab_cfg(d)
            self.assertEqual(cfg["config_source"], "local")
            site = gateway.build_site(cfg)
            from newco.buffer import Buffer
            buf = Buffer(cfg["buffer"]["path"], "gw-lab-01")
            cli = FakeClient()
            subs = []
            cli.subscribe = lambda t, qos=0: subs.append(t)
            up = gateway.Uplink(cfg, site, buf, SyncedTS(), client=cli)
            up._on_connect(cli, None, None, 0)
            self.assertEqual(subs, [f"{up.prefix}/ack"])
            st = json.loads(cli.pubs[0][1])
            self.assertEqual(set(st), {"status", "session", "data_source", "host", "version", "cfg_version"})
            self.assertNotIn("caps", up.health())

            class M:
                topic, payload, retain = f"{up.prefix}/config", b"{}", True
            up._on_message(cli, None, M())   # local：配置主题和其他 retain 下行一样丢弃
            buf.close()

    def test_cloud_needs_identity(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.yaml")
            with open(p, "w") as f:
                f.write("config_source: cloud\ngateway_id: gw-t-01\nsite: st-1\n")
            with self.assertRaises(SystemExit):
                gateway.load_config(p)
            with open(p, "a") as f:
                f.write("tenant: t1\n")
            self.assertEqual(gateway.load_config(p)["config_source"], "cloud")

    def test_cloud_status_has_caps(self):
        with tempfile.TemporaryDirectory() as d:
            signer = configd.Signer.generate()
            kf = os.path.join(d, "pub")
            with open(kf, "w") as f:
                f.write(signer.public_b64)
            cfg = lab_cfg(d, config_source="cloud", tenant="t1", gateway_id=GW, site="st-1",
                          cloud={"dir": os.path.join(d, "cfg"), "public_key_file": kf})
            rt = gwconfig.Runtime(cfg, gateway.VERSION)
            self.assertIsNone(rt.site)
            ex = rt.status_extra()
            self.assertEqual((ex["cfg_seq"], ex["caps"]), (0, ["config.v1", "uc100.split.v1"]))
            self.assertTrue(ex["hw_serial"])


class ModbusReadOnlyTest(unittest.TestCase):
    def test_no_config_reaches_write_function_code(self):
        class Spy:
            connected = True
            calls = []

            def __getattr__(self, name):
                Spy.calls.append(name)
                raise AssertionError(name)
        ro = modbus_ro._ReadOnly(Spy())
        for fc in list(range(0, 256)) + [-1, 3.0, "6", True]:
            if fc in (3, 4) and not isinstance(fc, (bool, float)):
                continue
            with self.assertRaises(modbus_ro.ForbiddenFunctionCode):
                ro.read(fc, 1, 0, 1)
        self.assertEqual(Spy.calls, [])
        self.assertFalse([n for n in dir(ro) if "write" in n.lower() or n == "client"])
        for fc in (0, 1, 2, 5, 6, 15, 16, 22, 23, 43, "3", 3.0, True):
            c = pack()
            c["templates"]["meter"]["polls"][0]["fc"] = fc
            self.assertTrue(gwconfig.check_config(copy.deepcopy(c), IDENT), fc)


if __name__ == "__main__":
    unittest.main()


class Pre13Test(Base):
    """第 13 段前置修复的回归测试。"""

    def _rolled_back_restart(self):
        self.apply_ok(5)
        self.ap.ack_sent()
        c = pack()
        c["devices"][1]["unit_id"] = 3
        self.ap.handle(self.msg(6, c))
        self.ap = self.applier()
        self.ap.recover()
        self.ap.load_current()
        self.ap.rollback("测试回滚")
        self.ap = self.applier()   # 回滚后重启，rolled_back 回执还没发出去
        self.ap.recover()
        self.ap.load_current()
        self.assertEqual(self.ap.state["pending_ack"]["status"], "rolled_back")

    def test_pending_ack_not_overwritten_before_connect(self):
        import queue
        import threading
        import time
        self._rolled_back_restart()
        rt = gwconfig.Runtime.__new__(gwconfig.Runtime)
        rt.ap, rt.bus_lock, rt.inbox = self.ap, None, queue.Queue()
        rt.inbox.put(self.msg(7, pack(data_source="field")))
        stop, conn, sent, restarted = threading.Event(), threading.Event(), [], []

        def pub(a):
            if not conn.is_set():
                return False
            sent.append((a["seq"], a["status"]))
            return True

        th = threading.Thread(target=rt.loop, args=(stop, conn, pub, lambda: restarted.append(1)), daemon=True)
        th.start()
        time.sleep(1.5)                                       # 未联网：新包不处理，回执不被顶掉
        self.assertEqual(rt.inbox.qsize(), 1)
        self.assertEqual(self.ap.state["pending_ack"]["status"], "rolled_back")
        conn.set()                                            # 联网：先补发旧回执，再收新包
        th.join(6)
        stop.set()
        self.assertEqual(restarted, [1])
        self.assertEqual(sent[:2], [(6, "rolled_back"), (7, "received")])

    def test_write_seq_failure_rejects_without_restart(self):
        self.apply_ok(5)

        def fault(step):
            if step == "before_rename:6.json":
                raise OSError("disk full")
        self.ap = self.applier(fault=fault)
        self.ap.recover()
        self.ap.load_current()
        c = pack()
        c["devices"][1]["unit_id"] = 3
        self.assert_rejected(self.msg(6, c), "store:")
        self.assertEqual(self.ap.state["current_seq"], 5)

    def test_collection_stall_rolls_back(self):
        self.apply_ok(5)
        self.ap.ack_sent()
        self.watch.record([Reading("m1", "p_total", 1.0, "GOOD", "kW")] * 100)
        c = pack()
        c["devices"][1]["unit_id"] = 3
        self.ap.handle(self.msg(6, c))
        w2 = gwconfig.GoodWatch(now=self.clk)
        self.ap = self.applier(watch=w2)
        self.ap.recover()
        self.ap.load_current()
        self.clk.t += 70
        self.assertEqual(self.ap.tick(), ([], False))         # 还没到 STALL_S
        self.clk.t += gwconfig.STALL_S
        acks, restart = self.ap.tick()
        self.assertTrue(restart)
        self.assertEqual((acks[0]["status"], acks[0]["seq"]), ("rolled_back", 6))
        self.assertIn("采集全停", acks[0]["reason"])

    def test_trial_total_time_cap(self):
        import itertools
        site = gwconfig.build(pack(), "v", IDENT, "0.2.0")
        tick = itertools.count()
        errs, _ = gwconfig.trial_read(site, pack()["templates"], list(site.devices), factory=factory,
                                      now=lambda: next(tick), total_s=1)
        self.assertTrue(any("总时长" in e for e in errs), errs)

    def test_trial_cap_checked_before_every_poll(self):
        """单台从站多 poll：设备开始前没超时，读到一半超时也要停（第 1 轮必修 3）。"""
        import itertools
        c = pack()
        c["templates"]["meter"]["polls"] = [{"fc": 3, "start": 0, "count": 4}] * 4
        c["devices"] = c["devices"][:1]
        site = gwconfig.build(c, "v", IDENT, "0.2.0")
        tick = itertools.count()   # deadline = 2；设备前 1、poll1 前 2、poll2 前 3 → 超时
        errs, _ = gwconfig.trial_read(site, c["templates"], list(site.devices), factory=factory,
                                      now=lambda: next(tick), total_s=2)
        self.assertTrue(any("未读完" in e for e in errs), errs)
        c["templates"]["meter"]["polls"] = c["templates"]["meter"]["polls"][:1]
        site = gwconfig.build(c, "v", IDENT, "0.2.0")
        ts = iter([0, 0, 0, 30])                   # 唯一的 poll 截止前开始、读了 30 s 才返回
        errs, _ = gwconfig.trial_read(site, c["templates"], list(site.devices), factory=factory, now=lambda: next(ts), total_s=1)
        self.assertTrue(any("未读完" in e for e in errs), errs)

    def test_trial_lock_wait_bounded(self):
        import contextlib
        import threading
        from types import SimpleNamespace
        site = gwconfig.build(pack(), "v", IDENT, "0.2.0")
        got = []

        @contextlib.contextmanager
        def lock(ep, timeout):
            got.append(timeout)
            raise TimeoutError("busy")
            yield
        errs, _ = gwconfig.trial_read(site, pack()["templates"], list(site.devices), bus_lock=lock, factory=factory,
                                      now=lambda: 0.0, total_s=7)
        self.assertEqual(got, [7.0])
        self.assertTrue(any("锁超时" in e for e in errs), errs)
        lk = threading.Lock()
        lk.acquire()
        gsite = SimpleNamespace(buses={"a": {"driver": "modbus_rtu", "port": "/dev/x"}})
        ws = [SimpleNamespace(bus_id="a", driver=None, lock=lk)]
        with self.assertRaises(TimeoutError):
            with gateway.borrow_endpoint(ws, gsite, gwconfig.endpoint(gsite.buses["a"]), timeout=0.01):
                pass
        lk.release()

    def test_disk_full_still_acks_rejected(self):
        """state.json 也写不进去（同盘 ENOSPC）：照样回 rejected，不留 .tmp（第 1 轮必修 4）。"""
        self.apply_ok(5)

        def fault(step):
            if step in ("before_rename:6.json", "before_rename:state.json"):
                raise OSError(28, "No space left on device")
        self.ap = self.applier(fault=fault)
        self.ap.recover()
        self.ap.load_current()
        c = pack()
        c["devices"][1]["unit_id"] = 3
        acks, restart = self.ap.handle(self.msg(6, c))
        self.assertFalse(restart)
        self.assertEqual((acks[-1]["status"], acks[-1]["seq"]), ("rejected", 6))
        self.assertEqual([f for f in os.listdir(self.d.name) if f.endswith(".tmp")], [])
        self.assertEqual(self.ap.store.linked_seq(), 5)

    def _switch_to(self, c):
        self.apply_ok(5)
        self.ap.ack_sent()
        self.watch.record([Reading("m1", "p_total", 1.0, "GOOD", "kW")] * 100)
        self.ap.handle(self.msg(6, c))
        self.ap = self.applier(watch=gwconfig.GoodWatch(now=self.clk))
        self.ap.recover()
        self.ap.load_current()

    def test_stall_skipped_without_polled_devices(self):
        """新配置删光轮询设备（devices: []，纯 LoRa 同理）：没有轮询读数是正常的，不判采集全停（第 1 轮必修 2）。"""
        self._switch_to(pack(devices=[]))
        self.assertIsNone(gwconfig.stall_limit(self.ap.site))
        self.clk.t += 70
        self.ap.tick()
        self.clk.t += gwconfig.STALL_S * 2
        self.assertEqual(self.ap.tick(), ([], False))

    def test_stall_limit_follows_slow_polls(self):
        c = pack()
        c["templates"]["meter"]["polls"] = [{"fc": 3, "start": 0, "count": 4, "interval_s": 120}]
        c["devices"][1]["unit_id"] = 3
        self._switch_to(c)
        self.assertEqual(gwconfig.stall_limit(self.ap.site), 360)
        self.clk.t += 70
        self.ap.tick()
        self.clk.t += gwconfig.STALL_S + 10        # 超过 STALL_S 但没到 3 × 120 s
        self.assertEqual(self.ap.tick(), ([], False))
        for _ in range(30):                        # 按真实 tick 步长走：阈值 360 s ≥ WATCH_S，观察窗先关，不判停顿
            self.clk.t += 10
            self.assertEqual(self.ap.tick(), ([], False))
        self.assertIsNone(self.ap.state["watch"])

    def test_instance_params_override_reaches_readers(self):
        """siteconf 覆盖写在模板 params 下：网关校验通过，解析后读取方在 Template.params 顶层读到覆盖值（第 1 轮必修 1）。"""
        from newco import siteconf
        tpl = dict(pack()["templates"]["meter"], decoder="milesight_em300", report_interval_s=60, params={"ct_ratio": 5})
        out = siteconf.apply_overrides(tpl, {"params": {"ct_ratio": 40, "site_note": "x"}})
        site = gwconfig.build(pack(templates={"meter": out}), "v", IDENT, "0.2.0")
        tp = site.devices[0].template.params
        self.assertEqual((tp["ct_ratio"], tp["site_note"], tp["decoder"], tp["report_interval_s"]), (40, "x", "milesight_em300", 60))
        self.assertNotIn("params", tp)
        self.assertEqual(siteconf.check_overrides({"params": {"ct_ratio": 40}}, None), [])
        for k in ("decoder", "report_interval_s", "verify", "polls", "brand", "params"):
            self.assertTrue(siteconf.check_overrides({"params": {k: 1}}, None), k)
        self.assertTrue(siteconf.check_overrides({"params": {"api_token": "x"}}, None))
        self.assertTrue(siteconf.check_overrides({"params": {"ct_ratio": {"a": 1}}}, None))
        bad = dict(tpl, params={"decoder": "other"})   # 点表内容自带 params 也不能盖已知键（网关校验共用）
        self.assertTrue(any("模板已知键" in e for e in gwconfig.check_config(pack(templates={"meter": bad}), IDENT)))

    def test_stall_limit_uses_gateway_tick(self):
        """网关拍长 300 s：实际轮询周期 ≥ 300 s，阈值按 3 × 300 算，不按 poll 自报的 1 s（Fable 第 2 轮必修）。"""
        c = pack()
        c["gateway"] = dict(c["gateway"], poll_interval_s=300)
        site = gwconfig.build(c, "v", IDENT, "0.2.0")
        self.assertEqual(gwconfig.stall_limit(site), 900)
        c["gateway"]["poll_interval_s"] = 2
        c["templates"]["meter"]["polls"] = [{"fc": 3, "start": 0, "count": 4, "interval_s": 121}]
        self.assertEqual(gwconfig.stall_limit(gwconfig.build(c, "v", IDENT, "0.2.0")), 360)   # round(121/2)=60 拍 × 2 s × 3

    def test_single_bus_multi_slave_all_read(self):
        site = gwconfig.build(pack(), "v", IDENT, "0.2.0")
        errs, checks = gwconfig.trial_read(site, pack()["templates"], list(site.devices), factory=factory)
        self.assertEqual((errs, [c["trial"] for c in checks]), ([], ["ok", "ok"]))
        FakeDrv.dead = {"m2"}
        errs, checks = gwconfig.trial_read(site, pack()["templates"], list(site.devices), factory=factory)
        self.assertEqual([c["trial"] for c in checks], ["ok", "failed"])

    def test_serial_path_alias_conflict(self):
        from unittest import mock
        c = pack(buses=[{"id": "a", "driver": "modbus_rtu", "port": "/dev/ttyUSB0"}, {"id": "b", "driver": "modbus_rtu", "port": "/dev/rs485-a"}])
        c["devices"] = [dict(c["devices"][0], bus="a"), dict(c["devices"][1], bus="b")]
        with mock.patch("newco.cfgcheck.os.path.realpath", lambda p: "/dev/ttyUSB0"):   # udev 别名 → 同一设备
            self.assertTrue(any("同一串口" in e for e in gwconfig.check_config(c, IDENT)))

    def test_cfgcheck_pure_and_drivers_match(self):
        import subprocess
        import sys
        code = "import sys, newco.cfgcheck; bad = [m for m in ('paho', 'pymodbus', 'newco.drivers', 'newco.gwconfig') if m in sys.modules]; print(bad)"
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertEqual(out.stdout.strip(), "[]", out.stderr)
        from newco import cfgcheck, drivers
        self.assertEqual(set(cfgcheck.DRIVER_LINKS), set(drivers.DRIVERS))

    def test_tcp_same_host_different_port_ok(self):
        c = pack(buses=[{"id": "a", "driver": "modbus_rtu", "link": "tcp", "host": "10.0.0.5", "port": 502},
                        {"id": "b", "driver": "modbus_tcp", "host": "10.0.0.5", "port": 503}])
        c["devices"] = [dict(c["devices"][0], bus="a"), dict(c["devices"][1], bus="b", template="meter")]
        self.assertEqual(gwconfig.check_config(c, IDENT), [])
        self.assertNotEqual(gwconfig.endpoint(c["buses"][0]), gwconfig.endpoint(c["buses"][1]))


class HwSerialTest(unittest.TestCase):
    """hw_serial：CPU 序列号 > 网卡 MAC（eth0 / 第一块非虚拟网卡）> machine-id > unknown。"""

    def setUp(self):
        from pathlib import Path
        self._d = tempfile.TemporaryDirectory()
        self.d = Path(self._d.name)
        self.cpu, self.net, self.mid = self.d / "cpuinfo", self.d / "net", self.d / "machine-id"
        self.net.mkdir()

    def tearDown(self):
        self._d.cleanup()

    def nic(self, name, mac, hw=True):
        p = self.net / name
        p.mkdir()
        (p / "address").write_text(mac + "\n")
        if hw:
            (p / "device").mkdir()

    def hs(self):
        return gwconfig.hw_serial(self.cpu, self.net, self.mid)

    def test_order(self):
        self.mid.write_text("0123456789abcdef0123456789abcdef\n")
        self.assertEqual(self.hs(), "mid:0123456789abcdef")
        self.nic("docker0", "02:42:ac:11:00:02", hw=False)
        self.nic("lo", "00:00:00:00:00:00", hw=False)
        self.nic("wlan0", "dc:a6:32:00:00:02")
        self.assertEqual(self.hs(), "mac:dca632000002")
        self.nic("eth0", "dc:a6:32:00:00:01")
        self.assertEqual(self.hs(), "mac:dca632000001")
        self.cpu.write_text("Hardware\t: BCM2835\nSerial\t\t: 10000000abcdef01\n")
        self.assertEqual(self.hs(), "rpi:10000000abcdef01")
        self.cpu.write_text("Serial\t\t: 0000000000000000\n")
        self.assertEqual(self.hs(), "mac:dca632000001")

    def test_random_mac_and_empty_mid(self):
        self.nic("enp1s0", "02:11:22:33:44:55")   # 本地管理（随机）MAC 不算
        self.mid.write_text("\n")
        self.assertEqual(self.hs(), "unknown")
