"""网关 collector：驱动注册表 → 每条总线一个线程轮询 → 核心线程统一打时间戳 / 会话 UUID / seq → JSON 发 MQTT（QoS1）。

第 2 周（方案 v3 修订 §3.1–3.3）：
  - 驱动注册表 newco/drivers.py：modbus_tcp / modbus_rtu（串口或 RTU over TCP）/ miot_plug（轮询型），
    lorawan_ug65（推送型）。主循环不按协议分支；单条总线配置错 → 该总线测点报 BAD_CONFIG，其余照常。
  - 每条轮询总线一个线程（串口天然串行）。每拍（网关周期，缺省 1 s）核心线程给各总线发「第 n 拍」，
    总线线程只读本拍到期的 poll（按 polls[].interval_s：压力 1 s、电表 1 s、电能 60 s、温湿度 10 s），结果带拍号回队列；
    核心等到本拍截止（0.8 × 周期），只把**本拍新完成**的读数打成一个 sample（同一拍的功率类测点共用一个采样时刻）。
    超时 / 迟到的结果直接丢弃并计数，不补旧值；总线线程还在忙时本拍跳过它（记一次超时）。
  - 从站连续失败 3 次 → 降频到 30 s 一次（方案 v2 §3.1），恢复后回到原周期。
  - 总线时间预算（12-04）：每拍总线线程只能用到核心收结果的截止（拍起点 + 0.8 × 周期，再留 BUDGET_MARGIN_S）。
    先把本拍到期的 poll 各读一遍；可重试的失败（超时 / 无回应 / 坏帧，驱动判定）再用剩下的时间重发，最多 retries 次
    （总线配置，缺省 0 = 不重试），每次重发前静默 retry_gap_s；每次请求的应答超时不超过剩余预算。
    剩余时间连一次请求都不够：首读跳过（不出读数，下一拍排最前补读，stats.budget_skip），重发放弃（按失败记 BAD_COMM，
    stats.retry_no_budget）。这样失败吃掉的时间不会让一拍拖过截止，不再出现「整拍迟到作废 + 下一拍总线忙跳过」。
    首读的跳过和压超时只在本拍有失败真的耗掉了时间（等了超时）之后才生效：没有这种失败的拍（哪怕本来就排得很满、
    周期很短，或者有设备很快地回异常码）和以前逐条相同。
  - 推送型读数（LoRa 上行）每条自成一个 sample、占一个 seq，时间 = UG65 接收时间（time_source = ns）；
    同一条上行只会发一次（驱动按 (DevEUI, fCnt) 去重），不会把旧值当新观测重复写入。
  - seq 只由核心线程分配（SeqState 不跨线程）；一条消息 = 一个批次 = 一个 sample，生成后不再改。
    本地缓存补传（批次落盘不可变、重发原样、cfg_version 变化拆批）随 SQLite 缓存一起做，见方案 §3.3。

去重标识（方案 3.5）：
  session_uuid  首次启动生成，持久保存在 STATE_PATH；状态文件丢失/网关重装时换新
  seq           会话内单调递增，**先落盘再发送**：崩溃最多造成 seq 空洞，不会出现
                「同一 seq 对应两份不同数据」而被云端去重误丢
"""
from __future__ import annotations

import json
import logging
import os
import queue
import signal
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt

from .drivers import DRIVERS, DriverError, PollDriver, PushDriver, Reading
from .pointmap import BAD_COMM, BAD_CONFIG, load_site

log = logging.getLogger("collector")


class SeqState:
    """会话 + seq 持久化（原子写：临时文件 + fsync + rename）。"""

    def __init__(self, path: Path, gateway_id: str):
        self.path = path
        st = None
        if path.exists():
            st = json.loads(path.read_text())
            if st.get("gateway_id") != gateway_id:
                log.warning("state file belongs to %s, starting new session", st.get("gateway_id"))
                st = None
        if st is None:
            st = {"gateway_id": gateway_id, "session_uuid": str(uuid.uuid4()), "next_seq": 1,
                  "created": datetime.now(timezone.utc).isoformat()}
            log.info("new session %s", st["session_uuid"])
        else:
            log.info("resume session %s at seq %d", st["session_uuid"], st["next_seq"])
        self.st = st
        self._save()

    @property
    def session(self) -> str:
        return self.st["session_uuid"]

    def take(self) -> int:
        seq = self.st["next_seq"]
        self.st["next_seq"] = seq + 1
        self._save()
        return seq

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w") as f:
            json.dump(self.st, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        dfd = os.open(self.path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


def boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return "unknown"


def iso_ms(ts_ns: int) -> str:
    dt = datetime.fromtimestamp(ts_ns / 1e9, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


FAIL_BACKOFF_N = 3        # 从站连续失败 N 次后降频
BACKOFF_S = 30
QUEUE_MAX = 2000          # 总线线程 / 推送驱动 → 核心的队列上限；满了丢最旧并计数
COLLECT_FRAC = 0.8        # 核心等本拍结果到 拍起点 + 0.8 × 周期
BUDGET_MARGIN_S = 0.05    # 总线线程的截止比核心早这么多：留给结果入队 / 核心收取


def put_drop_oldest(q: queue.Queue, item, stats: dict) -> None:
    while True:
        try:
            q.put_nowait(item)
            return
        except queue.Full:
            try:
                q.get_nowait()
                stats["dropped"] = stats.get("dropped", 0) + 1
            except queue.Empty:
                pass


def due_polls(devices, tick: int, base_s: float, fails: dict) -> list:
    """第 tick 拍要读的 (设备, poll)：tick 是 interval_s / 网关周期 的整数倍；连续失败的设备降频到 BACKOFF_S。"""
    out = []
    for dev in devices:
        backoff = fails.get(dev.id, 0) >= FAIL_BACKOFF_N
        for pl in dev.template.polls or [None]:
            iv = (pl.interval_s if pl else float(dev.template.interval_s or base_s))
            every = max(1, round((BACKOFF_S if backoff else iv) / base_s))
            if tick % every == 0:
                out.append((dev, pl))
    return out


def bad_readings(dev, pl, q: str) -> list[Reading]:
    pts = pl.points if pl else tuple(dev.template.points.values())
    return [Reading(dev.id, p.key, None, q, p.unit) for p in pts]


def poll_key(dev, pl) -> tuple:
    return (dev.id, None) if pl is None else (dev.id, pl.fc, pl.start, pl.count)


def _bump(stats: dict, k: str, n: int = 1) -> None:
    stats[k] = stats.get(k, 0) + n


class BusWorker(threading.Thread):
    """一条轮询总线：同一时刻只发一个请求。driver 为 None = 配置错，到期的测点报 BAD_CONFIG。"""

    def __init__(self, bus_id: str, driver: PollDriver | None, devices: list, out: queue.Queue, base_s: float,
                 stats: dict, config_error: str = "", clock=time.monotonic, sleep=time.sleep):
        super().__init__(name=f"bus-{bus_id}", daemon=True)
        self.bus_id, self.driver, self.devices, self.out, self.base_s = bus_id, driver, devices, out, base_s
        self.stats, self.config_error = stats, config_error
        self.clock, self.sleep = clock, sleep
        self.ev = threading.Event()
        self.job: int | None = None
        self.deadline: float | None = None
        self.busy = False
        self.fails: dict[str, int] = {}
        self.carry: list = []          # 上一拍因预算不够没读的 (设备, poll)，本拍优先读
        self.down = False
        self.stop = False
        # 启动以来的累计结果，只有本线程写，健康文件（newco/gwhealth.py）读。一个「设备 + 轮询段」算一次，重试不另算
        self.counts = {"attempts": 0, "ok": 0, "fail_retry": 0, "fail_other": 0, "bad_config": 0, "bus_exc": 0}
        self.dev_counts: dict[str, list] = {d.id: [0, 0, None] for d in devices}   # 设备 → [次数, 成功, 最近成功的单调时刻]
        self.last_attempt: float | None = None
        self.lock = threading.Lock()   # 云端配置试读时持有（同一总线同一时刻只一个请求）

    def trigger(self, tick: int, deadline: float | None = None) -> bool:
        """deadline：本拍总线线程最晚什么时候交结果（self.clock 时基，即 time.monotonic）；None = 不限时（不按预算跳过）。"""
        if self.busy:
            self.stats["bus_timeout"] = self.stats.get("bus_timeout", 0) + 1
            return False
        self.busy, self.job, self.deadline = True, tick, deadline
        self.ev.set()
        return True

    def run(self):
        while not self.stop:
            self.ev.wait()
            self.ev.clear()
            if self.stop:
                break
            tick, deadline = self.job, self.deadline
            try:
                with self.lock:
                    out = self.poll_once(tick, deadline)
            except Exception:  # noqa: BLE001  总线线程不能死
                log.exception("bus %s poll failed", self.bus_id)
                self.counts["bus_exc"] += 1
                out = []
            self.busy = False
            put_drop_oldest(self.out, (tick, self.bus_id, out), self.stats)

    def _left(self, deadline: float | None) -> float | None:
        return None if deadline is None else deadline - self.clock()

    def _ok(self, dev) -> None:
        if self.fails.get(dev.id, 0) >= FAIL_BACKOFF_N:
            log.info("bus %s: %s back", self.bus_id, dev.id)
        self.fails[dev.id] = 0
        self.counts["ok"] += 1
        c = self.dev_counts[dev.id]
        c[1], c[2] = c[1] + 1, self.clock()

    def _attempt(self, dev) -> None:
        self.counts["attempts"] += 1
        self.dev_counts[dev.id][0] += 1
        self.last_attempt = self.clock()

    def _fail(self, dev, pl, e, tries: int) -> list[Reading]:
        self.counts["fail_retry" if e.retryable else "fail_other"] += 1
        n = self.fails[dev.id] = self.fails.get(dev.id, 0) + 1
        if n == 1 or n == FAIL_BACKOFF_N:
            log.warning("bus %s: %s read failed (%d): %s%s%s", self.bus_id, dev.id, n, e,
                        f" [{tries} tries]" if tries > 1 else "", f" → backoff {BACKOFF_S}s" if n == FAIL_BACKOFF_N else "")
        return bad_readings(dev, pl, BAD_COMM)

    def poll_once(self, tick: int, deadline: float | None = None) -> list[Reading]:
        out: list[Reading] = []
        due = due_polls(self.devices, tick, self.base_s, self.fails)
        if self.carry:   # 上一拍预算不够没读的排最前（本拍也到期的只读一次，按补读的位置），轮着来，谁都不会一直被挤掉
            keys = {poll_key(d, p) for d, p in self.carry}
            due = self.carry + [x for x in due if poll_key(*x) not in keys]
            self.carry = []
        drv = self.driver
        if drv is None:
            self.counts["bad_config"] += len(due)
            return [r for dev, pl in due for r in bad_readings(dev, pl, BAD_CONFIG)]
        retry: list = []   # [设备, poll, 最后一次的错误, 已发次数]
        # 本拍有失败真的耗掉了时间（比一次正常请求要的时间长，即等超时）之后，首读才按预算跳过 / 压超时；
        # 没有这种失败的拍（含很快返回的异常码 / 连接被拒）和以前逐条相同
        slow_fail = False
        for dev, pl in due:   # 第一遍：每个到期的 poll 各读一次
            need = drv.min_attempt_s(pl)
            left = self._left(deadline) if slow_fail else None
            if left is not None and left < need:
                self.carry.append((dev, pl))
                _bump(self.stats, "budget_skip")
                continue
            t0 = self.clock()
            self._attempt(dev)
            try:
                out += drv.read(dev, pl, timeout_s=left)
                self._ok(dev)
            except DriverError as e:
                if self.clock() - t0 > need:
                    slow_fail = True
                if e.retryable and drv.retries > 0:
                    retry.append([dev, pl, e, 1])
                else:
                    out += self._fail(dev, pl, e, 1)
        for _ in range(drv.retries):   # 之后每一轮：把还失败着的各重发一次，直到成功 / 次数用完 / 预算用完
            if not retry:
                break
            nxt = []
            for item in retry:
                dev, pl, e, tries = item
                left = self._left(deadline)
                if left is not None and left < drv.retry_gap_s + drv.min_attempt_s(pl):
                    _bump(self.stats, "retry_no_budget")
                    out += self._fail(dev, pl, e, tries)
                    continue
                self.sleep(drv.retry_gap_s)   # 帧间静默：让从站 / 转换器把上一帧的残余收完
                _bump(self.stats, "retry")
                try:
                    out += drv.read(dev, pl, timeout_s=self._left(deadline))
                    self._ok(dev)
                    _bump(self.stats, "retry_ok")
                except DriverError as e2:
                    item[2], item[3] = e2, tries + 1
                    if e2.retryable:
                        nxt.append(item)
                    else:
                        out += self._fail(dev, pl, e2, tries + 1)
            retry = nxt
        for dev, pl, e, tries in retry:   # 重试次数用完
            _bump(self.stats, "retry_exhausted")
            out += self._fail(dev, pl, e, tries)
        return out


class Core:
    """核心：唯一分配 seq 的地方（直发模式：seq 存 STATE_PATH，消息直接发 MQTT；网关模式见 newco/gateway.py）。"""

    def __init__(self, site, state, publish, time_quality: str):
        self.site, self.state, self.publish, self.time_quality = site, state, publish, time_quality
        self.bid = boot_id()
        self.stats: dict = {}
        self.ticks = 0             # 主循环走过的拍数（健康文件用）

    def sample_tq(self, time_source: str) -> str:
        if time_source == "ns":   # 网络服务器（UG65）时间：确认 UG65 已对时才算 SYNCED（方案 v3 修订 §3.1 / §3.5）
            return "SYNCED" if self.site.gateway.get("ns_time_synced") else "UNSYNCED"
        return self.time_quality

    def make_sample(self, readings: list[Reading], ts_ns: int, mono_ns: int, time_source: str = "gateway") -> dict:
        """不含 seq 的 sample（seq 由调用方分配）。"""
        return {"ts": iso_ms(ts_ns), "mono_ns": mono_ns, "boot_id": self.bid,
                "time_quality": self.sample_tq(time_source), "time_source": time_source,
                "points": [{"d": r.d, "k": r.k, "v": r.v, "q": r.q, "u": r.u} for r in readings]}

    def emit(self, readings: list[Reading], ts_ns: int, mono_ns: int, time_source: str = "gateway") -> int:
        seq = self.state.take()
        msg = {
            "v": 1, "gateway": self.site.gateway["id"], "session": self.state.session,
            "seq_from": seq, "seq_to": seq, "cfg_version": self.site.cfg_version,
            "samples": [{"seq": seq, **self.make_sample(readings, ts_ns, mono_ns, time_source)}],
        }
        self.publish(msg)
        return seq


def build_drivers(site, push_q: queue.Queue, stats: dict, base_s: float):
    """按 driver 名实例化。返回 (轮询总线线程列表, 推送驱动列表)。单条总线出错只影响它自己。"""
    workers, pushers = [], []
    for bid, b in site.buses.items():
        devs = [d for d in site.devices if d.bus == bid]
        cls = DRIVERS.get(b.get("driver") or "")
        err, drv = "", None
        try:
            if cls is None:
                raise ValueError(f"unknown driver {b.get('driver')!r}")
            if issubclass(cls, PushDriver):
                drv = cls(b, devs)
                drv.open(lambda rs: put_drop_oldest(push_q, rs, stats))
                pushers.append(drv)
                continue
            drv = cls(b)
            drv.open()
        except Exception as e:  # noqa: BLE001
            err = str(e)
            log.error("bus %s: BAD_CONFIG (%s) — its points report BAD_CONFIG, other buses continue", bid, e)
            drv = None
            if cls is not None and issubclass(cls, PushDriver):
                continue   # 推送型配置错：没有数据可报，该设备会按 stale / LoRa 离线告警
        w = BusWorker(bid, drv, devs, queue.Queue(QUEUE_MAX), base_s, stats, err)
        workers.append(w)
    return workers, pushers


def poll_loop(core, workers: list, results: queue.Queue, push_q: queue.Queue, pushers: list, interval: float,
              should_stop) -> None:
    """主循环：每拍触发各总线、收本拍结果、打成一个 sample 交给 core.emit；推送型读数每条自成一个 sample。"""
    next_t = (time.time() // interval + 1) * interval
    tick = int(next_t // interval)
    while not should_stop():
        time.sleep(max(0.0, min(next_t - time.time(), interval)))   # 时钟往回跳（对时）时最多睡一拍，不会卡住
        if time.time() < next_t - 0.001:
            if next_t - time.time() > 2 * interval:   # 墙钟往回跳了：重新对齐
                next_t = (time.time() // interval + 1) * interval
                tick = int(next_t // interval)
            continue
        ts_ns, mono_ns = time.time_ns(), time.monotonic_ns()
        deadline = next_t + COLLECT_FRAC * interval
        bus_deadline = time.monotonic() + (deadline - time.time()) - BUDGET_MARGIN_S   # 换成单调时钟：总线线程按它算预算
        waiting = {w.bus_id for w in workers if w.trigger(tick, bus_deadline)}
        pts: list[Reading] = []
        while waiting:
            try:
                t, bus, rs = results.get(timeout=max(0.0, deadline - time.time()))
            except queue.Empty:
                core.stats["late"] = core.stats.get("late", 0) + len(waiting)
                break
            if t != tick:   # 上一拍迟到的结果：不补发旧值
                core.stats["late"] = core.stats.get("late", 0) + 1
                continue
            pts += rs
            waiting.discard(bus)
        if pts:
            seq = core.emit(pts, ts_ns, mono_ns)
            if seq % 60 == 0:
                log.info("seq=%d points=%d bad=%d stats=%s%s", seq, len(pts), sum(p.q != "GOOD" for p in pts), core.stats,
                         "".join(f" {d.bus['id']}={d.stats}" for d in pushers if hasattr(d, "stats")))
        while True:   # 推送型：每条上行自成一个 sample
            try:
                rs = push_q.get_nowait()
            except queue.Empty:
                break
            t_ns = rs[0].ts_ns or time.time_ns()
            core.emit(rs, t_ns, time.monotonic_ns(), rs[0].time_source)
        next_t += interval
        tick += 1
        if core is not None:
            core.ticks += 1
        if next_t < time.time():  # 采集超时 / 墙钟往前跳：跳过错过的周期，不追帧
            next_t = (time.time() // interval + 1) * interval
            tick = int(next_t // interval)


def stop_drivers(workers: list, pushers: list) -> None:
    for w in workers:
        w.stop = True
        w.ev.set()
    for d in pushers:
        d.close()


def start_workers(workers: list) -> queue.Queue:
    results: queue.Queue = queue.Queue(QUEUE_MAX)
    for w in workers:
        w.out = results
        w.start()
    return results


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("pymodbus").setLevel(logging.CRITICAL)  # 连接错误由本模块按状态变化记录
    site = load_site(sys.argv[1] if len(sys.argv) > 1 else "config/site-sim.yaml")
    gw = site.gateway
    gid = gw["id"]
    prefix = f"v1/{gw['tenant']}/{gw['site']}/{gid}"
    interval = float(gw.get("poll_interval_s", 1))
    time_quality = os.environ.get("TIME_QUALITY", "SYNCED")  # 云端服务器由 chrony 对时；树莓派上按对时状态填
    state = SeqState(Path(os.environ.get("STATE_PATH", "/data/collector-state.json")), gid)

    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=gid, clean_session=False,
                      protocol=mqtt.MQTTv311)
    cli.username_pw_set(gid, os.environ["MQTT_PASSWORD"])
    cli.will_set(f"{prefix}/status", json.dumps({"status": "offline"}), qos=1, retain=True)
    cli.max_queued_messages_set(3600)  # 断线时内存里最多排 1 小时；真正的缓存第 2 周做

    def on_connect(c, userdata, flags, rc, props):
        log.info("mqtt connected rc=%s", rc)
        c.publish(f"{prefix}/status", json.dumps({"status": "online", "session": state.session,
                                                  "data_source": site.data_source}), qos=1, retain=True)

    cli.on_connect = on_connect
    cli.reconnect_delay_set(1, 30)
    cli.connect_async(os.environ.get("MQTT_HOST", "mosquitto"), int(os.environ.get("MQTT_PORT", "1883")), 30)
    cli.loop_start()

    last = [None]

    def publish(msg):
        last[0] = cli.publish(f"{prefix}/telemetry", json.dumps(msg, separators=(",", ":")), qos=1)

    core = Core(site, state, publish, time_quality)
    push_q: queue.Queue = queue.Queue(QUEUE_MAX)
    workers, pushers = build_drivers(site, push_q, core.stats, interval)
    results = start_workers(workers)

    stop = False

    def _stop(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log.info("collector %s cfg=%s session=%s interval=%.1fs buses=%s source=%s", gid, site.cfg_version, state.session,
             interval, {b: site.buses[b].get("driver") for b in site.buses}, site.data_source)

    poll_loop(core, workers, results, push_q, pushers, interval, lambda: stop)

    log.info("stopping at seq=%d", state.st["next_seq"] - 1)
    stop_drivers(workers, pushers)
    try:  # 优雅退出：等最后一条 PUBACK，再发 offline
        if last[0] is not None:
            last[0].wait_for_publish(3)
        cli.publish(f"{prefix}/status", json.dumps({"status": "offline"}), qos=1, retain=True).wait_for_publish(2)
    except (RuntimeError, ValueError) as e:
        log.warning("shutdown publish: %s", e)
    cli.disconnect()
    cli.loop_stop()


if __name__ == "__main__":
    main()
