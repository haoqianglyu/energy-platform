"""ingest：订阅 MQTT telemetry → 同一事务写 ingest_batch（去重）+ telemetry → 提交后才回 PUBACK。

去重（方案 3.5）：ingest_batch 主键 (gateway, session, seq_from)。批次已存在就跳过写入，
直接确认。所以 broker 重投、网关重发都不会产生重复行。另外按「测点 + 样本时间」去重：
  - 实时主题 .../telemetry：内存里记每个测点最近写入的时间，同一时刻不重复写；推送型（LoRa）比已写入还旧的丢弃。
  - 补传主题 .../telemetry/backfill（边缘网关断网补传、超时重发）：按批次时间范围查库，(point, time) 已存在的跳过。
MQTT 用 manual_ack：数据库提交之后才对 broker 回 PUBACK；ingest 在提交前崩溃，持久会话会在重连后重投。
应用层 ACK（方案 v2 §3.4）：提交后（或判定为重复后）向 v1/{tenant}/{site}/{gw}/ack 发
  {"session", "acked": [[seq_from, seq_to]], "status": "ok" | "dup" | "rejected"}，
边缘网关收到才删本地缓存。网关未登记 / 主题与登记不符、会话冲突时不回 ACK（网关继续缓存，之后重发）。

安全校验（管理平台架构设计 §2.6 缺口 ③）：
  - 主题里的 {tenant}/{site}/{gateway} 必须与库里登记一致；payload.gateway 必须等于主题里的网关。
  - 设备必须归这个网关采（device.gateway_id = 网关），否则该设备的测点丢弃并告警（防止一个网关冒写别的网关的设备）。
  - 网关 / 设备校验结果缓存 CACHE_TTL_S 秒后重查（网关迁站、换绑后最多这么久生效）。
  - 同一网关同时只认一个采集会话（混跑保护）：另一个 session 在 SESSION_LOCK_S 内还在发实时数据时，新 session 的
    批次不写、不回 ACK——防止云端模拟网关和树莓派同时写同一站点。旧会话停发 SESSION_LOCK_S 后新会话接管，
    它积压的数据走补传，按 (测点, 时间) 去重，不会和旧会话已写入的时刻重叠。
  - 样本时间比服务器时间超前 FUTURE_TOL_S 以上的整条样本丢弃（网关钟错）。

准入控制（二期第 9 段，三层校验）：
  ① 网关：上面的主题 / 登记校验（不变）。
  ② 设备：存在且归这个网关采（不变）；REGISTRY_ENFORCE 开时还要求设备在设备库登记（device.asset_id 或 device_asset.device_id）。
  ③ 测点：REGISTRY_ENFORCE 开时，config_source = 'db' 的网关上报点表里没有的 key 不建测点、丢弃。
  被拒的点记 ingest_reject（按 网关 + 设备 + key + 原因 去重计数；设备类原因 key 记空串），批次提交成功后单独写，
  失败只打日志、不影响入库和 ACK。开关关时只记现有的真实丢弃（device_unknown / device_wrong_gateway），入库行为不变。
  同批其余点照常入库、照常 ACK（整批都被拒也回 ok，否则网关会无限重发）。
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import paho.mqtt.client as mqtt
import psycopg
from psycopg.conninfo import make_conninfo

log = logging.getLogger("ingest")

SUB_TOPICS = [("v1/+/+/+/telemetry", 1), ("v1/+/+/+/telemetry/backfill", 1), ("v1/+/+/+/status", 1)]
CACHE_TTL_S = 120
def env_on(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


REGISTRY_ENFORCE = env_on(os.environ.get("REGISTRY_ENFORCE"))
REJECT_LOCK_TIMEOUT = "200ms"    # 拒收写入是观测数据：锁等待 / 语句超时都要短，不能拖住 ACK 和后续消息
REJECT_KEY_MAX = 64          # device_code / point_key 来自载荷，不可信：截断
REJECT_BATCH_MAX = 200       # 每批最多记这么多个不同组合，超出的只计日志
REJECT_REASONS = ("device_unknown", "device_wrong_gateway", "device_unregistered", "point_unknown")
SESSION_LOCK_S = 30
FUTURE_TOL_S = 300
LATE_S = 300                 # 样本晚到这么久、又不在当前小时里：诊断任务平时不会再算那个小时，要记下来（mark_late）


class BadMessage(Exception):
    """格式错误 / 越权：确认掉并回 ACK status=rejected（网关不再重发）。"""


class NotRegistered(Exception):
    """网关未登记或挂错站：不回应用层 ACK，网关继续缓存。"""


class Conflict(Exception):
    """同一网关另一个会话正在发数据（混跑）。"""


class Store:
    def __init__(self, conninfo: str, clock=time.monotonic, enforce: bool | None = None):
        self.conninfo = conninfo
        self.enforce = REGISTRY_ENFORCE if enforce is None else enforce
        self.unknown_points: set[tuple] = set()     # 开关开时 db 网关点表里没有的 key（负缓存，随 TTL 清）
        self.gw_source: dict[str, str] = {}         # 网关 → config_source（开关开时才查）
        self.reject_reason: dict[tuple, str] = {}   # unknown_devices 里每个设备的拒收原因
        self.clock = clock
        self.conn: psycopg.Connection | None = None
        self.point_ids: dict[tuple, int] = {}
        self.gateways: dict[str, tuple[str, str]] = {}
        self.unknown_devices: set[tuple] = set()
        self.last_ts: dict[int, datetime] = {}   # 每个测点最近写入的样本时间（推送型按样本时间去重）
        self.sessions: dict[str, tuple[str, float]] = {}   # 网关 → (当前会话, 最近一次收到实时数据的时刻)
        self.cache_at = clock()

    def _connect(self) -> psycopg.Connection:
        if self.conn is None or self.conn.closed:
            self.conn = psycopg.connect(self.conninfo, autocommit=True)
        return self.conn

    def _expire(self) -> None:
        if self.clock() - self.cache_at > CACHE_TTL_S:
            self.point_ids.clear()
            self.gateways.clear()
            self.unknown_devices.clear()
            self.unknown_points.clear()
            self.gw_source.clear()
            self.reject_reason.clear()
            self.cache_at = self.clock()

    def check_gateway(self, tenant: str, site: str, gw: str) -> None:
        """主题里的 {tenant}/{site}/{gateway} 必须和数据库登记一致（网关挂在哪个站）。"""
        if self.gateways.get(gw) == (tenant, site):
            return
        row = self._connect().execute(
            "SELECT g.tenant_id, s.code FROM gateway g JOIN station s ON s.id = g.station_id WHERE g.id = %s",
            (gw,)).fetchone()
        if row is None or tuple(row) != (tenant, site):
            raise NotRegistered(f"gateway {gw} not registered under {tenant}/{site} (db: {row})")
        self.gateways[gw] = (tenant, site)

    def check_session(self, gw: str, session: str, live: bool) -> None:
        """混跑保护：同一网关只认一个正在发实时数据的会话。旧会话静默 SESSION_LOCK_S 后新会话接管。"""
        now = self.clock()
        cur = self.sessions.get(gw)
        if cur is None or cur[0] == session or now - cur[1] > SESSION_LOCK_S:
            if cur is not None and cur[0] != session and live:
                log.warning("gateway %s: session %s takes over from %s", gw, session, cur[0])
            if live or cur is None or cur[0] == session:
                self.sessions[gw] = (session, now if live or cur is None else cur[1])
            return
        raise Conflict(f"gateway {gw}: session {session} conflicts with active session {cur[0]} "
                       f"(seen {now - cur[1]:.0f}s ago) — two gateway instances share one identity")

    def _reject(self, rej: dict | None, tenant, gw, dev, key, reason) -> None:
        if rej is None:
            return
        k = (tenant, gw, str(dev)[:REJECT_KEY_MAX], str(key)[:REJECT_KEY_MAX] if reason == "point_unknown" else "", reason)
        if k in rej or len(rej) < REJECT_BATCH_MAX:
            rej[k] = rej.get(k, 0) + 1

    def _source(self, gw: str) -> str:
        if gw not in self.gw_source:
            row = self._connect().execute("SELECT config_source FROM gateway WHERE id = %s", (gw,)).fetchone()
            self.gw_source[gw] = row[0] if row else "yaml"
        return self.gw_source[gw]

    def flush_rejects(self, rej: dict) -> None:
        """拒收记录：按唯一键排序后 upsert（并发 ingest 不互相死锁）。best-effort，失败只打日志。"""
        if not rej:
            return
        try:
            conn = self._connect()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(f"SET LOCAL lock_timeout = '{REJECT_LOCK_TIMEOUT}'")
                    cur.execute("SET LOCAL statement_timeout = '1s'")
                    cur.executemany(
                        "INSERT INTO ingest_reject (tenant_id, gateway_id, device_code, point_key, reason, count) "
                        "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (gateway_id, device_code, point_key, reason) "
                        "DO UPDATE SET count = ingest_reject.count + EXCLUDED.count, last_at = now()",
                        [(*k, n) for k, n in sorted(rej.items())])
        except Exception as e:   # noqa: BLE001 — 观测数据，不能影响入库和 ACK
            log.warning("ingest_reject write failed (%d combos): %s", len(rej), e)

    def point_id(self, tenant, site, gw, dev, key, unit, rej: dict | None = None) -> int | None:
        """按 tenant + 站 code + 设备 code 找设备，测点不存在则登记。设备未登记、或不归这个网关采 → None（丢弃该点并告警）。"""
        k = (tenant, site, gw, dev, key)
        if k in self.point_ids:
            return self.point_ids[k]
        if (tenant, site, gw, dev) in self.unknown_devices:
            self._reject(rej, tenant, gw, dev, key, self.reject_reason.get((tenant, site, gw, dev), "device_unknown"))
            return None
        if (tenant, site, gw, dev, key) in self.unknown_points:
            self._reject(rej, tenant, gw, dev, key, "point_unknown")
            return None
        conn = self._connect()  # 测点登记单独提交，避免批次回滚后缓存里留下不存在的 id
        if self.enforce:
            row = conn.execute(
                "SELECT d.id, d.gateway_id, (d.asset_id IS NOT NULL OR EXISTS "
                "(SELECT 1 FROM device_asset a WHERE a.device_id = d.id)) FROM device d JOIN station s ON s.id = d.station_id "
                "WHERE s.tenant_id = %s AND s.code = %s AND d.code = %s", (tenant, site, dev)).fetchone()
        else:
            row = conn.execute(
                "SELECT d.id, d.gateway_id FROM device d JOIN station s ON s.id = d.station_id "
                "WHERE s.tenant_id = %s AND s.code = %s AND d.code = %s", (tenant, site, dev)).fetchone()
        if row is None or row[1] != gw or (self.enforce and not row[2]):
            reason = ("device_unknown" if row is None else "device_wrong_gateway" if row[1] != gw else "device_unregistered")
            log.warning("device %s/%s/%s %s, dropping its points from %s", tenant, site, dev,
                        {"device_unknown": "not registered", "device_unregistered": "not in device registry"}.get(
                            reason, f"belongs to gateway {row[1] if row else None}"), gw)
            self.unknown_devices.add((tenant, site, gw, dev))
            self.reject_reason[(tenant, site, gw, dev)] = reason
            self._reject(rej, tenant, gw, dev, key, reason)
            return None
        if self.enforce and self._source(gw) == "db":
            # ③ db 网关：点表由平台下发，点表里没有的 key 不建测点
            got = conn.execute("SELECT id FROM point WHERE device_id=%s AND key=%s", (row[0], key)).fetchone()
            if got is None:
                log.warning("gateway %s (config_source=db): %s/%s not in point table, dropped", gw, dev, key)
                self.unknown_points.add(k)
                self._reject(rej, tenant, gw, dev, key, "point_unknown")
                return None
        conn.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s,%s,%s,%s) "
                     "ON CONFLICT DO NOTHING", (tenant, row[0], key, unit))
        pid = conn.execute("SELECT id FROM point WHERE device_id=%s AND key=%s", (row[0], key)).fetchone()[0]
        # 预建的测点（status = 'pending'，「未接入」）收到第一条数据 → 已接入
        conn.execute("UPDATE point SET status = 'active' WHERE id = %s AND status = 'pending'", (pid,))
        self.point_ids[k] = pid
        return pid

    def existing(self, pids: set, t0: datetime, t1: datetime) -> set:
        """pids = {(point_id, time)}。"""
        """补传去重：库里已有的 (point_id, time)。"""
        if not pids:
            return set()
        # 只查候选的 (point, time) 本身，不把时间范围内的全部历史读出来（Codex 审 3）
        pts = sorted(pids)
        rows = self._connect().execute(
            "SELECT t.point_id, t.time FROM telemetry t JOIN unnest(%s::int[], %s::timestamptz[]) AS c(pid, ts) "
            "ON t.point_id = c.pid AND t.time = c.ts WHERE t.time BETWEEN %s AND %s",
            ([p for p, _ in pts], [t for _, t in pts], t0, t1)).fetchall()
        return {(r[0], r[1]) for r in rows}

    def write_batch(self, tenant: str, site: str, gw: str, msg: dict, backfill: bool = False) -> str:
        if msg.get("gateway") != gw:
            raise BadMessage(f"gateway mismatch topic={gw} payload={msg.get('gateway')}")
        self._expire()
        self.check_gateway(tenant, site, gw)
        session = uuid.UUID(msg["session"])
        seq_from, seq_to = int(msg["seq_from"]), int(msg["seq_to"])
        check_seqs(msg, seq_from, seq_to)
        self.check_session(gw, str(session), live=not backfill)
        limit = datetime.now(timezone.utc) + timedelta(seconds=FUTURE_TOL_S)
        cand, future, rej = [], 0, {}
        for s in msg["samples"]:
            ts = datetime.fromisoformat(s["ts"].replace("Z", "+00:00"))
            if ts > limit:
                future += 1
                continue
            tq = s.get("time_quality", "UNSYNCED")
            push = s.get("time_source") == "ns"
            for p in s["points"]:
                pid = self.point_id(tenant, site, gw, p["d"], p["k"], p.get("u", ""), rej)
                if pid is not None:
                    cand.append((ts, tenant, pid, p["v"], p["q"], tq, push))
        if future:
            log.warning("gateway %s batch %d: %d samples ahead of server clock > %ds dropped", gw, seq_from, future,
                        FUTURE_TOL_S)
        rows, last, seen = [], {}, set()
        if backfill and self._connect().execute(   # 已提交过的批次：直接判重，不做逐点查重
                "SELECT 1 FROM ingest_batch WHERE gateway_id = %s AND session_uuid = %s AND seq_from = %s",
                (gw, session, seq_from)).fetchone():
            return "dup"
        have = self.existing({(c[2], c[0]) for c in cand}, min(c[0] for c in cand), max(c[0] for c in cand)) \
            if backfill and cand else set()
        for ts, ten, pid, v, q, tq, push in cand:
            if (pid, ts) in seen:
                continue
            if backfill:
                # 补传：只按 (测点, 时间) 精确去重（不能用「比已写入的旧就丢」——补传的本来就比实时数据旧）
                if (pid, ts) in have:
                    continue
            else:
                # 按样本时间去重：同一测点同一时刻只写一次；推送型（LoRa，时间 = 网络服务器接收时间）比已写入的还旧
                # 说明是重发的旧观测，不当新数据写入
                prev = self.last_ts.get(pid)
                if prev is not None and (ts == prev or (push and ts < prev)):
                    continue
            seen.add((pid, ts))
            rows.append((ts, ten, pid, v, q, tq))
            last[pid] = max(ts, last.get(pid, ts))
        conn = self._connect()
        with conn.transaction():
            cur = conn.execute(
                "INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, cfg_version, n_rows) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (tenant, gw, session, seq_from, seq_to, msg.get("cfg_version"), len(rows)))
            if cur.rowcount == 0:
                return "dup"
            with conn.cursor().copy(
                    "COPY telemetry (time, tenant_id, point_id, value, quality, time_quality) FROM STDIN") as cp:
                for r in rows:
                    cp.write_row(r)
            self.mark_late(conn, tenant, site, rows)
        for pid, ts in last.items():   # 提交成功后才更新
            if pid not in self.last_ts or ts > self.last_ts[pid]:
                self.last_ts[pid] = ts
        self.flush_rejects(rej)   # 提交成功后才记拒收（重复批次 / 失败批次不重复计数）
        return "ok"

    def mark_late(self, conn, tenant: str, site: str, rows: list[tuple]) -> None:
        """迟到样本所在的小时记进 diag_late_hour，诊断任务据此重算（newco/diag_task.py:run_late）。和样本同一个事务：要么都在，要么都不在。
        后一个小时也记：它开头那一下「加载 → 卸载」要看上一小时最后的样本。当前小时诊断每分钟都在算，不记。"""
        now = datetime.now(timezone.utc)
        this_hour = now.replace(minute=0, second=0, microsecond=0)
        hours = {r[0].astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0) for r in rows
                 if r[0] < this_hour and (now - r[0]).total_seconds() > LATE_S}
        hours |= {h + timedelta(hours=1) for h in hours}
        hours = sorted(h for h in hours if h < this_hour)   # 排好序再写，少和诊断任务撞锁（真死锁了这一批会重试）
        if not hours:
            return
        try:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO diag_late_hour (station_id, hour) SELECT s.id, h FROM station s, unnest(%s::timestamptz[]) AS h "
                    "WHERE s.tenant_id = %s AND s.code = %s ORDER BY h "
                    "ON CONFLICT (station_id, hour) DO UPDATE SET marked_at = clock_timestamp()", (hours, tenant, site))
        except (psycopg.errors.UndefinedTable, psycopg.errors.InsufficientPrivilege) as e:   # 99zzp 还没跑：样本照常入库
            log.warning("diag_late_hour not available, late hours of %s/%s not marked: %s", tenant, site, e)


def check_seqs(msg: dict, seq_from: int, seq_to: int) -> None:
    """批次边界校验（方案 v3 修订 §3.3 / C1）：samples[].seq 必须正好是 seq_from..seq_to 连续递增，
    否则批次边界不可信（重发时内容可能和第一次不同），整批拒收。"""
    seqs = [int(s.get("seq", -1)) for s in msg["samples"]]
    if seq_to < seq_from or seqs != list(range(seq_from, seq_to + 1)):
        raise BadMessage(f"batch seq mismatch: [{seq_from},{seq_to}] vs samples {seqs[:5]}{'…' if len(seqs) > 5 else ''}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    store = Store(make_conninfo(host=os.environ.get("DB_HOST", "db"), dbname=os.environ.get("DB_NAME", "newco"),
                                user=os.environ.get("DB_USER", "newco_ingest"), password=os.environ["DB_PASSWORD"]))
    stats = {"ok": 0, "dup": 0, "bad": 0, "conflict": 0, "unregistered": 0}
    last_log = time.monotonic()

    def on_connect(c, userdata, flags, rc, props):
        log.info("mqtt connected rc=%s session_present=%s", rc, flags.session_present)
        c.subscribe(SUB_TOPICS)

    def send_ack(c, tenant, site, gw, msg, status, reason=""):
        try:
            body = {"session": msg["session"], "acked": [[int(msg["seq_from"]), int(msg["seq_to"])]], "status": status}
        except (KeyError, TypeError, ValueError):
            return
        if reason:
            body["reason"] = reason[:200]
        c.publish(f"v1/{tenant}/{site}/{gw}/ack", json.dumps(body, separators=(",", ":")), qos=1)

    def on_message(c, userdata, m):
        nonlocal last_log
        parts = m.topic.split("/")
        try:
            if len(parts) < 5 or parts[0] != "v1":
                raise BadMessage(f"unexpected topic {m.topic}")
            _, tenant, site, gw, kind = parts[:5]
            backfill = parts[5:] == ["backfill"]
            if kind == "status":
                log.info("status %s: %s", gw, m.payload.decode(errors="replace"))
            elif kind != "telemetry" or (len(parts) > 5 and not backfill):
                raise BadMessage(f"unexpected topic {m.topic}")
            else:
                msg = None
                try:
                    msg = json.loads(m.payload)
                    for attempt in range(3):
                        try:
                            res = store.write_batch(tenant, site, gw, msg, backfill=backfill)
                            stats[res] += 1
                            send_ack(c, tenant, site, gw, msg, res)
                            break
                        except psycopg.OperationalError as e:
                            log.warning("db error (attempt %d): %s", attempt + 1, e)
                            store.conn = None
                            time.sleep(2 ** attempt)
                    else:
                        # 数据库持续不可用：不回 PUBACK，直接退出，由 docker 重启；持久会话会重投
                        log.error("db unavailable, exiting without ack")
                        os._exit(1)
                except NotRegistered as e:
                    stats["unregistered"] += 1   # 不回应用层 ACK：网关继续缓存，等登记修好后重发
                    log.error("rejected (no ack) on %s: %s", m.topic, e)
                except Conflict as e:
                    stats["conflict"] += 1   # 不回应用层 ACK：这份数据留在网关缓存里，旧会话停发后走补传（按测点 + 时间去重）
                    log.error("conflict (no ack) on %s: %s", m.topic, e)
                except (BadMessage, ValueError, KeyError, TypeError) as e:
                    stats["bad"] += 1
                    log.error("bad message on %s: %s", m.topic, e)
                    if isinstance(msg, dict) and msg.get("gateway") == gw:
                        send_ack(c, tenant, site, gw, msg, "rejected", str(e))
        except (BadMessage, ValueError, KeyError, TypeError) as e:
            stats["bad"] += 1  # 格式错误的消息确认掉，避免毒消息反复重投
            log.error("bad message on %s: %s", m.topic, e)
        c.ack(m.mid, m.qos)
        if time.monotonic() - last_log > 60:
            log.info("stats %s", stats)
            last_log = time.monotonic()

    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=os.environ.get("MQTT_CLIENT_ID", "ingest-01"),
                      clean_session=False, protocol=mqtt.MQTTv311, manual_ack=True)
    cli.username_pw_set(os.environ.get("MQTT_USER", "ingest"), os.environ["MQTT_PASSWORD"])
    cli.on_connect = on_connect
    cli.on_message = on_message
    cli.reconnect_delay_set(1, 30)
    cli.connect_async(os.environ.get("MQTT_HOST", "mosquitto"), int(os.environ.get("MQTT_PORT", "1883")), 30)
    cli.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    sys.exit(main())
