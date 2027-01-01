"""边缘网关（树莓派）：站点点表 → 驱动采集 → 本地 SQLite 缓存 → MQTT over TLS → 云端 ingest（应用层 ACK 后才删缓存）。

和云端模拟用的 collector 共用采集部分（驱动注册表、每总线一个线程、poll_loop），只把「发出去」换成：
  核心线程每拍 → Buffer.add（seq 与内容同一事务落盘）→ Uplink 线程封批 → 发送 → 等 ingest 的 ACK → 删除。

  - 断网 / 云端不可用：继续采集，全部留在缓存里；恢复后实时数据先走 .../telemetry，积压按 seq 顺序（= 时间顺序）
    攒批（≤ batch_max 条）限速（backfill_rate 条/s）走 .../telemetry/backfill。
  - 去重：批次封好后内容不再改、重发原样；ingest 按 (gateway, session, seq_from) 去重，补传主题另按 (测点, 时间) 去重。
  - 对时：NTP 未同步时采样标 UNSYNCED、先不发；同步后按单调时钟把本次开机的采样校正成真实时间（CORRECTED）再发。
    连上云端超过 unsynced_hold_max_s 仍未同步（NTP 被挡）→ 带 UNSYNCED 标记照发，不无限积压。
  - 容量：7 天 / 1 GB / 磁盘剩余 500 MB，先到为准，丢最旧并记 gap，健康上报里带出。

运行：python -m newco.gateway /etc/newco-gateway/config.yaml            # 常驻（systemd）
      python -m newco.gateway status /etc/newco-gateway/config.yaml     # 看缓存积压 / 丢失区间 / 对时
      python -m newco.gateway check /etc/newco-gateway/config.yaml      # 试连云端 MQTT（TLS + 账号），不发数据
配置样例：deploy/gateway/config.example.yaml
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib
import json
import logging
import os
import queue
import signal
import socket
import ssl
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt
import yaml

from .buffer import READS, Buffer
from .collector import (QUEUE_MAX, Core, boot_id, build_drivers, poll_loop, start_workers, stop_drivers)
from . import gwconfig, gwhealth, otarelay
from .pointmap import Site, load_site
from .timesync import TimeSync

log = logging.getLogger("gateway")
VERSION = "0.4.1"   # 0.4.1：一个 UC100 接几块表（uc100.split.v1）；0.4.0：双槽位安装、能远程升级（缺省关）；0.3.0：点表 uint32 / int32、16 位按位取值（bit）；0.2.1：Modbus 总线 retries + 每拍时间预算，串口超时不关口

DEFAULTS = {
    "config_source": "local",   # local = 读 site_config（和以前逐条相同）；cloud = 收云端签名配置（二期第 12 段）
    "cloud": {"dir": "/var/lib/newco-gateway/config", "public_key_file": "/etc/newco-gateway/platform-pubkey"},
    "driver": "sim",
    "rtu": {"port": "/dev/rs485-a"},
    "mqtt": {"host": "iot.cosyhome.com.cn", "port": 8883, "tls": True, "ca_file": "", "username": "",
             "password_file": "/etc/newco-gateway/mqtt-password", "client_id": "", "keepalive": 30},
    "local_broker": {"host": "127.0.0.1", "port": 1883, "username": "gw-local",
                     "password_file": "/etc/newco-gateway/local-mqtt-password"},
    "buffer": {"path": "/var/lib/newco-gateway/buffer.db", "max_age_days": 7, "max_mb": 1024, "min_free_mb": 500},
    "uplink": {"ack": "app", "ack_timeout_s": 30, "backfill_rate": 200, "batch_max": 60, "live_window_s": 10,
               "max_inflight": 10, "health_s": 30},
    "time": {"mode": "auto", "unsynced_hold_max_s": 900},
    "bus_overrides": {},
    "ota": {"enabled": False, "base_url": ""},   # 远程升级：true 才订阅升级指令；base_url 空 = https://<mqtt.host>（升级器用）
}


def deep_merge(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    for k, v in (b or {}).items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path: str) -> dict:
    with open(path) as f:
        raw = yaml.safe_load(f) or {}
    cfg = deep_merge(DEFAULTS, raw)
    if cfg["config_source"] not in ("local", "cloud"):
        raise SystemExit(f"{path}: config_source must be local or cloud, got {cfg['config_source']!r}")
    if cfg["config_source"] == "cloud":
        for k in ("gateway_id", "tenant", "site"):   # 身份锚点：云端配置包的 gateway.id / tenant / site 必须与此一致
            if not cfg.get(k):
                raise SystemExit(f"{path}: config_source=cloud needs {k}")
        ignored = [k for k in ("driver", "rtu", "bus_overrides", "site_config") if k in raw]
        if ignored:
            log.warning("config_source=cloud: %s 被忽略（云端模式不允许本机覆盖，密钥文件除外）", ", ".join(ignored))
        cfg["mqtt"]["username"] = cfg["mqtt"]["username"] or cfg["gateway_id"]
        cfg["mqtt"]["client_id"] = cfg["mqtt"]["client_id"] or f"{cfg['gateway_id']}-edge"
        return cfg
    for k in ("gateway_id", "site_config"):
        if not cfg.get(k):
            raise SystemExit(f"{path}: missing {k}")
    if cfg["driver"] not in ("sim", "rtu"):
        raise SystemExit(f"{path}: driver must be sim or rtu, got {cfg['driver']!r}")
    cfg["mqtt"]["username"] = cfg["mqtt"]["username"] or cfg["gateway_id"]
    cfg["mqtt"]["client_id"] = cfg["mqtt"]["client_id"] or f"{cfg['gateway_id']}-edge"
    return cfg


def read_secret(path: str, env: str = "") -> str:
    if env and os.environ.get(env):
        return os.environ[env]
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def bus_overrides(cfg: dict, site) -> dict:
    """driver 预设 → 每条总线要改的字段（None = 删掉该总线）。再叠加 config 里的 bus_overrides。"""
    lb = cfg["local_broker"]
    ov: dict = {}
    lora = {"host": lb["host"], "port": int(lb["port"]), "username": lb["username"], "password_env": "LOCAL_MQTT_PASSWORD",
            "client_id": f"{cfg['gateway_id']}-lora"}
    for bid, b in site.buses.items():
        drv = b.get("driver")
        if cfg["driver"] == "sim":   # 本机 newco-sim-lab（127.0.0.1）+ 本机 mosquitto（模拟 UG65）
            if drv in ("modbus_rtu", "modbus_tcp"):
                ov[bid] = {"link": "tcp", "host": "127.0.0.1", "port": int(site.simulator.get("listen", {}).get("port", 5021))}
            elif drv == "miot_plug":
                ov[bid] = {"link": "sim", "host": "127.0.0.1", "port": int(site.simulator.get("plug_http_port", 5022))}
            elif drv == "lorawan_ug65":
                ov[bid] = lora
        else:                        # rtu：真串口；插座（还没配 token）先不接；LoRa 走本机 mosquitto（UG65 推到这里）
            if drv == "modbus_rtu":
                ov[bid] = {"link": "serial", "port": cfg["rtu"].get("port", "/dev/rs485-a"), "host": None}
            elif drv == "miot_plug":
                ov[bid] = None
            elif drv == "lorawan_ug65":
                ov[bid] = lora
    for bid, o in (cfg.get("bus_overrides") or {}).items():
        ov[bid] = None if o is None else {**(ov.get(bid) or {}), **o}
    return ov


def build_site(cfg: dict):
    path = Path(cfg["site_config"])
    site = load_site(path)
    gw = site.gateway
    if gw["id"] != cfg["gateway_id"]:
        raise SystemExit(f"site config {path} is for gateway {gw['id']}, config says {cfg['gateway_id']}")
    if cfg.get("site") and cfg["site"] != gw["site"]:
        raise SystemExit(f"site config {path} is for site {gw['site']}, config says {cfg['site']}")
    ov = bus_overrides(cfg, site)
    for bid, o in ov.items():
        if bid not in site.buses:
            continue
        if o is None:
            del site.buses[bid]
            site.devices = [d for d in site.devices if d.bus != bid]
            continue
        b = site.buses[bid]
        for k, v in o.items():
            if v is None:
                b.pop(k, None)
            else:
                b[k] = v
    site.data_source = "simulated" if cfg["driver"] == "sim" else "field"
    # 配置版本 = 站点 / 点表文件哈希 + 本机覆盖项（同一份 site-lab.yaml 在云端模拟和树莓派上版本号不同，便于区分）
    h = hashlib.sha256((site.cfg_version + json.dumps(ov, sort_keys=True) + cfg["driver"]).encode()).hexdigest()[:12]
    site.cfg_version = h
    return site


class GatewayCore(Core):
    """seq 由缓存库分配（与内容同一事务）；time_quality 按本机对时状态。"""

    def __init__(self, site, buf: Buffer, ts: TimeSync, watch=None):
        super().__init__(site, None, None, "SYNCED")
        self.buf, self.ts, self.watch = buf, ts, watch
        self._synced, self._checked = True, 0.0

    def synced(self) -> bool:
        now = time.monotonic()
        if now - self._checked >= 1.0:
            self._synced, self._checked = self.ts.synced(), now
        return self._synced

    def emit(self, readings, ts_ns, mono_ns, time_source="gateway") -> int:
        self.time_quality = "SYNCED" if self.synced() else "UNSYNCED"
        if self.watch is not None:
            self.watch.record(readings)
        return self.buf.add(self.make_sample(readings, ts_ns, mono_ns, time_source), self.site.cfg_version)


class Uplink:
    """MQTT 发送线程：封批、实时优先、补传限速、应用层 ACK（或只认 PUBACK）、重发、容量清理、健康上报。"""

    def __init__(self, cfg: dict, site, buf: Buffer, ts: TimeSync, client: mqtt.Client | None = None, gc=None):
        self.cfg, self.site, self.buf, self.ts, self.gc = cfg, site, buf, ts, gc
        gw = site.gateway
        self.prefix = f"v1/{gw['tenant']}/{gw['site']}/{gw['id']}"
        u = cfg["uplink"]
        self.ack_mode = u["ack"]
        self.ack_timeout_ms = int(float(u["ack_timeout_s"]) * 1000)
        self.rate = float(u["backfill_rate"])
        self.batch_max = int(u["batch_max"])
        self.live_window_ms = int(float(u["live_window_s"]) * 1000)
        self.max_inflight = int(u["max_inflight"])
        self.health_s = float(u["health_s"])
        self.hold_max_s = float(cfg["time"]["unsynced_hold_max_s"])
        self.boot = boot_id()
        self.connected = threading.Event()
        self.connected_since: float | None = None
        self.connects = 0
        self.last_ack: float | None = None
        self.mid_map: dict[int, int] = {}          # puback 模式：只在发送线程里读写
        self.puback_q: queue.SimpleQueue = queue.SimpleQueue()
        self.stats = {"sent_live": 0, "sent_backfill": 0, "resent": 0, "acked": 0, "rejected": 0, "conflict": 0,
                      "corrected": 0}
        self.stop_ev = threading.Event()
        self.ota = otarelay.Relay(cfg, self._publish_wait, self.connected)
        self.cli = client or self._make_client()
        self.thread = threading.Thread(target=self.run, name="uplink", daemon=True)

    def status_extra(self) -> dict:
        """cloud 模式：status / 遗嘱 / health 带 cfg_seq、caps、hw_serial（第 11 段约定）；local 模式不加（暂定，按 Fable）。
        开了远程升级的两种模式都在 caps 里多报 ota.v1。"""
        ex = self.gc.status_extra() if self.gc else {}
        return {**ex, "caps": [*ex.get("caps", []), otarelay.CAP]} if self.ota.enabled else ex

    def publish_ack(self, ack: dict) -> bool:
        return self._publish_wait("config/ack", json.dumps(ack, ensure_ascii=False, separators=(",", ":")))

    def _publish_wait(self, tail: str, payload) -> bool:
        """发到 {prefix}/{tail}，等到 broker 确认才算数。不能在 MQTT 线程里调。"""
        info = self.cli.publish(f"{self.prefix}/{tail}", payload, qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            return False
        try:
            info.wait_for_publish(5)
            return info.is_published()
        except (RuntimeError, ValueError, AttributeError):
            return False

    # ---------------------------------------------------------------- MQTT
    def _make_client(self) -> mqtt.Client:
        m = self.cfg["mqtt"]
        cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=m["client_id"], clean_session=True,
                          protocol=mqtt.MQTTv311)
        cli.username_pw_set(m["username"], read_secret(m["password_file"], "MQTT_PASSWORD"))
        if m.get("tls", True):
            ctx = ssl.create_default_context(cafile=m.get("ca_file") or None)   # 缺省用系统 CA（Let's Encrypt）
            cli.tls_set_context(ctx)
        cli.will_set(f"{self.prefix}/status", json.dumps({"status": "offline", **self.status_extra()}), qos=1, retain=True)
        cli.on_connect = self._on_connect
        cli.on_disconnect = self._on_disconnect
        cli.on_message = self._on_message
        cli.on_publish = self._on_publish
        cli.reconnect_delay_set(1, 60)
        return cli

    def _on_connect(self, c, userdata, flags, rc, props=None):
        if rc != 0:
            log.warning("mqtt connect refused: %s", rc)
            return
        log.info("mqtt connected to %s:%s", self.cfg["mqtt"]["host"], self.cfg["mqtt"]["port"])
        c.subscribe(f"{self.prefix}/ack", qos=1)
        if self.gc:
            c.subscribe(f"{self.prefix}/config", qos=1)
        if self.ota.enabled:
            c.subscribe(f"{self.prefix}/ota", qos=1)
            self.ota.again = True
        c.publish(f"{self.prefix}/status", json.dumps({
            "status": "online", "session": self.buf.session, "data_source": self.site.data_source,
            "host": socket.gethostname(), "version": VERSION, "cfg_version": self.site.cfg_version, **self.status_extra(),
            **({"ota": self.ota.status_section()} if self.ota.enabled else {})}), qos=1, retain=True)
        self.connected_since = time.monotonic()
        self.connects += 1
        self.connected.set()

    def _on_disconnect(self, c, userdata, flags, rc, props=None):
        if self.connected.is_set():
            log.warning("mqtt disconnected: %s", rc)
        self.connected.clear()
        self.connected_since = None

    def _on_message(self, c, userdata, m):
        if self.gc and m.topic == f"{self.prefix}/config":   # 只对配置主题豁免「丢弃 retain」（配置本来就是保留消息）
            self.gc.submit(m.payload)
            return
        if self.ota.enabled and m.topic == f"{self.prefix}/ota":   # 升级指令也是保留消息
            self.ota.on_command(m.payload)
            return
        try:
            msg = json.loads(m.payload)
            if m.retain:
                return   # 下行带 retain 的一律丢弃（方案 4.4）
            status = msg.get("status", "ok")
            n = self.buf.ack(msg["session"], msg["acked"], status)
        except (ValueError, KeyError, TypeError) as e:
            log.warning("bad ack: %s", e)
            return
        self.last_ack = time.monotonic()
        self.stats["acked"] += n
        if status in ("rejected", "conflict"):
            self.stats[status] += n
            log.error("ingest %s batches %s: %s", status, msg.get("acked"), msg.get("reason", ""))

    def _on_publish(self, c, userdata, mid, rc=None, props=None):
        # 在 paho 网络线程里、持有 paho 内部锁时被调用：只入队，由发送线程处理（避免和 publish() 互锁）
        if self.ack_mode == "puback":
            self.puback_q.put(mid)

    def _drain_puback(self) -> None:
        while True:
            try:
                mid = self.puback_q.get_nowait()
            except queue.Empty:
                return
            sf = self.mid_map.pop(mid, None)
            if sf is not None:
                self.stats["acked"] += self.buf.ack(self.buf.session, [[sf, sf]])
                self.last_ack = time.monotonic()

    def start(self) -> None:
        m = self.cfg["mqtt"]
        self.cli.connect_async(m["host"], int(m["port"]), int(m.get("keepalive", 30)))
        self.cli.loop_start()
        self.thread.start()

    def stop(self) -> None:
        self.stop_ev.set()
        self.thread.join(5)
        try:
            if self.connected.is_set():
                self.cli.publish(f"{self.prefix}/status", json.dumps({"status": "offline", **self.status_extra()}), qos=1,
                                 retain=True).wait_for_publish(2)
        except (RuntimeError, ValueError) as e:
            log.warning("shutdown publish: %s", e)
        self.cli.disconnect()
        self.cli.loop_stop()

    # ---------------------------------------------------------------- 发送循环
    def publish_batch(self, seq_from: int, kind: str, payload: str, resend: bool) -> bool:
        topic = f"{self.prefix}/telemetry" + ("" if kind == "live" and not resend else "/backfill")
        info = self.cli.publish(topic, payload, qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            return False
        if self.ack_mode == "puback":
            self.mid_map[info.mid] = seq_from
        self.buf.mark_sent(seq_from)
        return True

    def time_policy(self) -> bool:
        """返回本机钟是否已同步；同步后校正本次开机的 UNSYNCED 采样；决定是否放行 UNSYNCED。"""
        synced = self.ts.synced()
        if synced and self.buf.has_unsynced():
            self.stats["corrected"] += self.buf.correct_unsynced(self.boot, time.time_ns(), time.monotonic_ns())
        held_long = (self.connected_since is not None and time.monotonic() - self.connected_since > self.hold_max_s)
        # 已同步时剩下的 UNSYNCED 只可能来自之前的开机周期（无法校正）→ 带标记发；长时间同步不上 → 也放行
        self.buf.release_unsynced = synced or held_long
        return synced

    def step(self, tokens: float) -> float:
        """一轮：封批 + 发送。返回剩余补传令牌。"""
        self.buf.seal(self.live_window_ms, self.batch_max, allow_live=self.buf.unacked() < 120)
        inflight = self.buf.inflight(self.ack_timeout_ms)
        for sf, st, n, kind, payload, tries in self.buf.due(self.ack_timeout_ms, limit=200):
            resend = tries > 0
            if kind == "live" and not resend:
                if not self.publish_batch(sf, kind, payload, False):
                    break
                self.stats["sent_live"] += 1
                continue
            if tokens <= 0 or inflight >= self.max_inflight:
                break
            if not self.publish_batch(sf, kind, payload, resend):
                break
            tokens -= n
            inflight += 1
            self.stats["resent" if resend else "sent_backfill"] += 1
        return tokens

    def health(self) -> dict:
        return {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "session": self.buf.session,
                "version": VERSION, "cfg_version": self.site.cfg_version, "time_synced": self.ts.synced(),
                "buffer": self.buf.count(), "last_ack_age_s": None if self.last_ack is None
                else round(time.monotonic() - self.last_ack), "uplink": self.stats,
                "gaps_recent": self.buf.recent_gaps(3), **self.status_extra()}

    def run(self) -> None:
        tokens, last = 0.0, time.monotonic()
        next_limits = next_health = 0.0
        while not self.stop_ev.is_set():
            now = time.monotonic()
            tokens = min(self.rate, tokens + (now - last) * self.rate)
            last = now
            try:
                if now >= next_limits:
                    self.buf.enforce_limits()
                    next_limits = now + 60
                self.time_policy()
                self._drain_puback()
                if self.connected.is_set():
                    tokens = self.step(tokens)
                    if now >= next_health:
                        self.cli.publish(f"{self.prefix}/health", json.dumps(self.health(), separators=(",", ":")), qos=0)
                        next_health = now + self.health_s
            except Exception:  # noqa: BLE001  发送线程不能死
                log.exception("uplink step failed")
            self.stop_ev.wait(0.2)


@contextlib.contextmanager
def borrow_endpoint(workers: list, site, ep: str, timeout: float | None = None):
    """试读借用物理端点：持该端点的总线锁（轮询暂停），并关掉在跑驱动的连接（pymodbus 串口是独占打开）。
    归还后在跑驱动下一次 read 自动重连（modbus_ro：未连接先 connect）。"""
    mine = [w for w in workers if w.bus_id in site.buses and gwconfig.endpoint(site.buses[w.bus_id]) == ep]
    lock = mine[0].lock if mine else _SPARE_LOCK
    if not lock.acquire(timeout=-1 if timeout is None else max(0.0, timeout)):   # 超时 = 试读总时长用完
        raise TimeoutError(f"等端点 {ep} 的总线锁超时")
    try:
        for w in mine:
            if w.driver is not None:
                try:
                    w.driver.close()
                except Exception:   # noqa: BLE001
                    log.warning("trial: close %s failed", w.bus_id)
        yield
    finally:
        lock.release()


_SPARE_LOCK = threading.Lock()


def placeholder_site(cfg: dict) -> Site:
    """cloud 模式还没收到过云端配置（首次安装）：不采集，只连云端等配置。"""
    return Site(gateway={"id": cfg["gateway_id"], "tenant": cfg["tenant"], "site": cfg["site"]}, buses={}, devices=[],
                simulator={}, cfg_version="", data_source="field")


def health_snapshot(core, up: Uplink, buf: Buffer, workers: list, pushers: list, interval: float, gc, collecting: bool) -> dict:
    """健康文件的内容（newco/gwhealth.py 另加 v / pid / slot / 时刻）。"""
    s, since = up.stats, up.connected_since
    bad = s["rejected"] + s["conflict"]
    return {"version": VERSION, "config_source": "cloud" if gc else "local", "cfg_version": core.site.cfg_version, "collecting": collecting,
            "cfg_busy": gc.busy if gc else False, "time_synced": core.ts.synced(),
            "poll": gwhealth.poll_section(workers, core.ticks, interval), "push": gwhealth.push_section(pushers),
            "buffer": {"rows": buf.backlog(), "adds": buf.adds, "last_add_mono": buf.last_add},
            "mqtt": {"connected": up.connected.is_set(), "connects": up.connects, "connected_mono": since,
                     "acked": s["acked"] - bad, "rejected": bad, "last_ack_mono": up.last_ack}, "ota": up.ota.health()}


def run(cfg: dict) -> None:
    gc = gwconfig.Runtime(cfg, VERSION) if cfg["config_source"] == "cloud" else None
    site = build_site(cfg) if gc is None else (gc.site or placeholder_site(cfg))
    b = cfg["buffer"]
    buf = Buffer(b["path"], cfg["gateway_id"], max_age_s=float(b["max_age_days"]) * 86400,
                 max_bytes=int(float(b["max_mb"]) * (1 << 20)), min_free_bytes=int(float(b["min_free_mb"]) * (1 << 20)))
    ts = TimeSync(cfg["time"]["mode"])
    os.environ.setdefault("LOCAL_MQTT_PASSWORD", read_secret(cfg["local_broker"]["password_file"]))
    core = GatewayCore(site, buf, ts, gc.watch if gc else None)
    up = Uplink(cfg, site, buf, ts, gc=gc)
    interval = float(site.gateway.get("poll_interval_s", 1))
    push_q: queue.Queue = queue.Queue(QUEUE_MAX)
    collecting = gc is None or gc.site is not None
    workers, pushers = build_drivers(site, push_q, core.stats, interval) if collecting else ([], [])
    if gc:   # 同一物理端点的多条逻辑总线共用一把锁（试读按端点取锁）
        shared: dict = {}
        for w in workers:
            if w.bus_id in site.buses:
                w.lock = shared.setdefault(gwconfig.endpoint(site.buses[w.bus_id]), w.lock)
    results = start_workers(workers)
    up.start()
    hf = gwhealth.HealthFile(lambda: health_snapshot(core, up, buf, workers, pushers, interval, gc, collecting))
    hf.start()
    stop = threading.Event()
    if up.ota.enabled:
        threading.Thread(target=up.ota.loop, args=(stop,), name="ota-relay", daemon=True).start()
    if gc:
        gc.hold = up.ota.in_trial
        gc.bus_lock = lambda ep, timeout=None: borrow_endpoint(workers, site, ep, timeout)
        threading.Thread(target=gc.loop, args=(stop, up.connected, up.publish_ack, stop.set), name="gwconfig",
                         daemon=True).start()

    def _stop(*_):
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log.info("gateway %s v%s driver=%s cfg=%s session=%s next_seq=%d buses=%s → %s:%s (tls=%s, ack=%s) synced=%s backlog=%s",
             cfg["gateway_id"], VERSION, cfg["driver"], site.cfg_version, buf.session, buf.next_seq,
             {k: v.get("driver") for k, v in site.buses.items()}, cfg["mqtt"]["host"], cfg["mqtt"]["port"],
             cfg["mqtt"]["tls"], cfg["uplink"]["ack"], ts.synced(), buf.count())
    if collecting:
        poll_loop(core, workers, results, push_q, pushers, interval, stop.is_set)
    else:
        log.warning("config_source=cloud：还没有云端配置，不采集，等配置下发")
        while not stop.wait(1):
            pass
    log.info("stopping at seq=%d backlog=%s", buf.next_seq - 1, buf.count())
    hf.stop_ev.set()
    stop_drivers(workers, pushers)
    up.stop()
    buf.close()


def cmd_status(cfg: dict) -> None:
    path = cfg["buffer"]["path"]
    if not Path(path).exists():
        raise SystemExit(f"还没有缓存库 {path}：网关服务没起来过？")
    buf = Buffer.readonly(path)
    out = {"gateway": cfg["gateway_id"], "session": buf.session, "next_seq": buf.next_seq,
           "time_synced": TimeSync(cfg["time"]["mode"]).synced(), "buffer": buf.count(),
           "size_mb": round(buf.size_bytes() / (1 << 20), 1), "buffer_format": buf.format, "gaps_recent": buf.recent_gaps(5)}
    print(json.dumps(out, ensure_ascii=False, indent=1))


def cmd_selftest(cfg: dict) -> int:
    """升级器把新版本装好、还没切换时，用新版本的代码跑：依赖齐不齐、现有配置认不认、缓存库读不读得了。只读，不碰串口和网络。"""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from . import drivers  # noqa: F401
    k = Ed25519PrivateKey.generate()
    k.public_key().verify(k.sign(b"x"), b"x")
    for lib in ("pymodbus.client", "serial"):
        importlib.import_module(lib)
    if cfg["config_source"] == "local":
        build_site(cfg)
    elif os.path.lexists(Path(cfg["cloud"]["dir"]) / "current") and gwconfig.peek(cfg, VERSION) is None:
        raise SystemExit("这个版本不认当前的云端配置")
    path = cfg["buffer"]["path"]
    if Path(path).exists():
        b = Buffer.readonly(path)
        try:
            if b.format not in READS:
                raise SystemExit(f"这个版本读不了格式 {b.format} 的缓存库")
            if b.gateway_id != cfg["gateway_id"]:   # 启动时也会查（Buffer），不在这里说，就要等切换完才发现起不来
                raise SystemExit(f"缓存库 {path} 是网关 {b.gateway_id} 的，配置里是 {cfg['gateway_id']}。里面可能有还没上传的数据："
                                 f"先停采集（systemctl stop newco-gateway），把 {path} 连同 -wal、-shm 改名留好，再重来")
            b.backlog()                # 两张表都读一下；不用 count()，它扫全表，库大盘慢时会超过升级器给的 60 秒
        finally:
            b.close()
    print(f"{VERSION} 自检通过")
    return 0


def cmd_check(cfg: dict) -> int:
    """试连云端：TLS 握手 + 账号密码，不发任何数据。"""
    site = build_site(cfg) if cfg["config_source"] == "local" else (gwconfig.peek(cfg, VERSION) or placeholder_site(cfg))
    m = cfg["mqtt"]
    print(f"gateway {cfg['gateway_id']} site {site.gateway['site']} driver {cfg['driver']} source {cfg['config_source']} cfg {site.cfg_version}")
    print(f"buses: { {k: (v.get('driver'), v.get('link'), v.get('host') or v.get('port')) for k, v in site.buses.items()} }")
    print(f"time synced: {TimeSync(cfg['time']['mode']).synced()}")
    pw = read_secret(m["password_file"], "MQTT_PASSWORD")
    print(f"mqtt {m['host']}:{m['port']} tls={m['tls']} user={m['username']} password={'set' if pw else 'MISSING'}")
    res = {}
    done = threading.Event()
    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=m["client_id"] + "-check", clean_session=True)
    cli.username_pw_set(m["username"], pw)
    if m.get("tls", True):
        cli.tls_set_context(ssl.create_default_context(cafile=m.get("ca_file") or None))

    def on_connect(c, u, f, rc, p=None):
        res["rc"] = str(rc)
        done.set()

    cli.on_connect = on_connect
    try:
        cli.connect(m["host"], int(m["port"]), 10)
    except (OSError, ssl.SSLError) as e:
        print(f"connect FAILED: {e}")
        return 1
    cli.loop_start()
    done.wait(10)
    cli.disconnect()
    cli.loop_stop()
    ok = res.get("rc") == "Success"
    print(f"mqtt connect: {res.get('rc', 'timeout')} → {'OK' if ok else 'FAILED'}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv.pop(0) if argv and argv[0] in ("run", "status", "check", "--selftest") else "run"
    cfg = load_config(argv[0] if argv else "/etc/newco-gateway/config.yaml")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("pymodbus").setLevel(logging.CRITICAL)
    if cmd == "status":
        cmd_status(cfg)
        return 0
    if cmd == "check":
        return cmd_check(cfg)
    if cmd == "--selftest":
        return cmd_selftest(cfg)
    run(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
