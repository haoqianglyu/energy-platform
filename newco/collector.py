"""最简网关 collector：轮询 Modbus → 换算 → 打时间戳 / 会话 UUID / seq → JSON 发 MQTT（QoS1）。

第 1 周不做本地缓存补传和应用层 ACK（第 2 周加 SQLite 缓存后，session/seq 状态会并进缓存库）。

去重标识（方案 3.5）：
  session_uuid  首次启动生成，持久保存在 STATE_PATH；状态文件丢失/网关重装时换新
  seq           会话内单调递增，**先落盘再发送**：崩溃最多造成 seq 空洞，不会出现
                「同一 seq 对应两份不同数据」而被云端去重误丢
"""
from __future__ import annotations

import json
import logging
import os
import signal
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt

from .modbus_ro import ModbusReadError, ReadOnlyModbusTcp
from .pointmap import BAD_COMM, decode, load_site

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


_bus_down: set[str] = set()


def sample(site, drivers) -> list[dict]:
    """一个采集周期。某条总线连不上时，本周期该总线剩余设备直接记 BAD_COMM，不再逐个超时。"""
    pts = []
    failed: set[str] = set()
    for dev in site.devices:
        drv = drivers[dev.bus]
        t = dev.template
        for poll in t.polls:
            regs = None
            if dev.bus not in failed:
                try:
                    regs = drv.read(poll.fc, dev.unit_id, poll.start, poll.count)
                except ModbusReadError as e:
                    if "connect failed" in str(e):
                        failed.add(dev.bus)
                    if dev.bus not in _bus_down:
                        log.warning("read %s fc%d %#x failed: %s", dev.id, poll.fc, poll.start, e)
            if regs is None:
                pts += [{"d": dev.id, "k": p.key, "v": None, "q": BAD_COMM, "u": p.unit} for p in poll.points]
                continue
            for p in poll.points:
                off = p.addr - poll.start
                v, q = decode(t, p, regs[off:off + (2 if p.type == "float32" else 1)])
                pts.append({"d": dev.id, "k": p.key, "v": None if v is None else round(v, 6), "q": q, "u": p.unit})
    # 只在总线状态变化时记日志，避免每秒刷屏
    for b in failed - _bus_down:
        log.warning("bus %s DOWN", b)
    for b in (_bus_down - failed):
        log.info("bus %s UP", b)
    _bus_down.clear()
    _bus_down.update(failed)
    return pts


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

    drivers = {}
    for bid, b in site.buses.items():
        if b["transport"] != "tcp":
            raise SystemExit(f"bus {bid}: transport {b['transport']} not implemented yet (week 2)")
        drivers[bid] = ReadOnlyModbusTcp(b["host"], int(b["port"]), float(b.get("timeout_s", 0.3)))

    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=gid, clean_session=False,
                      protocol=mqtt.MQTTv311)
    cli.username_pw_set(gid, os.environ["MQTT_PASSWORD"])
    cli.will_set(f"{prefix}/status", json.dumps({"status": "offline"}), qos=1, retain=True)
    cli.max_queued_messages_set(3600)  # 断线时内存里最多排 1 小时；真正的缓存第 2 周做

    def on_connect(c, userdata, flags, rc, props):
        log.info("mqtt connected rc=%s", rc)
        c.publish(f"{prefix}/status", json.dumps({"status": "online", "session": state.session}),
                  qos=1, retain=True)

    cli.on_connect = on_connect
    cli.reconnect_delay_set(1, 30)
    cli.connect_async(os.environ.get("MQTT_HOST", "mosquitto"), int(os.environ.get("MQTT_PORT", "1883")), 30)
    cli.loop_start()

    stop = False

    def _stop(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    bid = boot_id()
    log.info("collector %s cfg=%s session=%s interval=%.1fs", gid, site.cfg_version, state.session, interval)

    last = None
    next_t = (time.time() // interval + 1) * interval
    while not stop:
        time.sleep(max(0.0, next_t - time.time()))
        ts_ns, mono_ns = time.time_ns(), time.monotonic_ns()
        pts = sample(site, drivers)
        seq = state.take()
        msg = {
            "v": 1, "gateway": gid, "session": state.session,
            "seq_from": seq, "seq_to": seq, "cfg_version": site.cfg_version,
            "samples": [{"seq": seq, "ts": iso_ms(ts_ns), "mono_ns": mono_ns, "boot_id": bid,
                         "time_quality": time_quality, "points": pts}],
        }
        last = cli.publish(f"{prefix}/telemetry", json.dumps(msg, separators=(",", ":")), qos=1)
        if seq % 60 == 0:
            log.info("seq=%d points=%d bad=%d", seq, len(pts), sum(p["q"] != "GOOD" for p in pts))
        next_t += interval
        if next_t < time.time():  # 采集超时：跳过错过的周期，不追帧
            next_t = (time.time() // interval + 1) * interval

    log.info("stopping at seq=%d", state.st["next_seq"] - 1)
    try:  # 优雅退出：等最后一条 PUBACK，再发 offline
        if last is not None:
            last.wait_for_publish(3)
        cli.publish(f"{prefix}/status", json.dumps({"status": "offline"}), qos=1, retain=True).wait_for_publish(2)
    except (RuntimeError, ValueError) as e:
        log.warning("shutdown publish: %s", e)
    cli.disconnect()
    cli.loop_stop()


if __name__ == "__main__":
    main()
