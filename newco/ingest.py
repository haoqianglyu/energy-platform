"""ingest：订阅 MQTT telemetry → 同一事务写 ingest_batch（去重）+ telemetry → 提交后才回 PUBACK。

去重（方案 3.5）：ingest_batch 主键 (gateway, session, seq_from)。批次已存在就跳过写入，
直接确认。所以 broker 重投、网关重发都不会产生重复行。
MQTT 用 manual_ack：数据库提交之后才对 broker 回 PUBACK；ingest 在提交前崩溃，
持久会话会在重连后重投（第 2 周再加发往网关的应用层 ACK 主题）。
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime

import paho.mqtt.client as mqtt
import psycopg
from psycopg.conninfo import make_conninfo

log = logging.getLogger("ingest")

SUB_TOPICS = [("v1/+/+/+/telemetry", 1), ("v1/+/+/+/status", 1)]


class BadMessage(Exception):
    pass


class Store:
    def __init__(self, conninfo: str):
        self.conninfo = conninfo
        self.conn: psycopg.Connection | None = None
        self.point_ids: dict[tuple, int] = {}
        self.gateways: dict[str, tuple[str, str]] = {}
        self.unknown_devices: set[tuple] = set()
        self.last_ts: dict[int, datetime] = {}   # 每个测点最近写入的样本时间（推送型按样本时间去重）

    def _connect(self) -> psycopg.Connection:
        if self.conn is None or self.conn.closed:
            self.conn = psycopg.connect(self.conninfo, autocommit=True)
        return self.conn

    def check_gateway(self, tenant: str, site: str, gw: str) -> None:
        """主题里的 {tenant}/{site}/{gateway} 必须和数据库登记一致（网关挂在哪个站）。"""
        if self.gateways.get(gw) == (tenant, site):
            return
        row = self._connect().execute(
            "SELECT g.tenant_id, s.code FROM gateway g JOIN station s ON s.id = g.station_id WHERE g.id = %s",
            (gw,)).fetchone()
        if row is None or tuple(row) != (tenant, site):
            raise BadMessage(f"gateway {gw} not registered under {tenant}/{site} (db: {row})")
        self.gateways[gw] = (tenant, site)

    def point_id(self, tenant, site, dev, key, unit) -> int | None:
        """按 tenant + 站 code + 设备 code 找设备，测点不存在则登记。设备未登记返回 None（丢弃该点并告警）。"""
        k = (tenant, site, dev, key)
        if k in self.point_ids:
            return self.point_ids[k]
        conn = self._connect()  # 测点登记单独提交，避免批次回滚后缓存里留下不存在的 id
        row = conn.execute(
            "SELECT d.id FROM device d JOIN station s ON s.id = d.station_id "
            "WHERE s.tenant_id = %s AND s.code = %s AND d.code = %s", (tenant, site, dev)).fetchone()
        if row is None:
            if (tenant, site, dev) not in self.unknown_devices:
                log.warning("device %s/%s/%s not registered, dropping its points", tenant, site, dev)
                self.unknown_devices.add((tenant, site, dev))
            return None
        conn.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s,%s,%s,%s) "
                     "ON CONFLICT DO NOTHING", (tenant, row[0], key, unit))
        pid = conn.execute("SELECT id FROM point WHERE device_id=%s AND key=%s", (row[0], key)).fetchone()[0]
        # 预建的测点（status = 'pending'，「未接入」）收到第一条数据 → 已接入
        conn.execute("UPDATE point SET status = 'active' WHERE id = %s AND status = 'pending'", (pid,))
        self.point_ids[k] = pid
        return pid

    def write_batch(self, tenant: str, site: str, gw: str, msg: dict) -> str:
        if msg.get("gateway") != gw:
            raise BadMessage(f"gateway mismatch topic={gw} payload={msg.get('gateway')}")
        self.check_gateway(tenant, site, gw)
        session = uuid.UUID(msg["session"])
        seq_from, seq_to = int(msg["seq_from"]), int(msg["seq_to"])
        check_seqs(msg, seq_from, seq_to)
        rows, last = [], {}
        for s in msg["samples"]:
            ts = datetime.fromisoformat(s["ts"].replace("Z", "+00:00"))
            tq = s.get("time_quality", "UNSYNCED")
            push = s.get("time_source") == "ns"
            for p in s["points"]:
                pid = self.point_id(tenant, site, p["d"], p["k"], p.get("u", ""))
                if pid is None:
                    continue
                # 按样本时间去重：同一测点同一时刻只写一次；推送型（LoRa，时间 = 网络服务器接收时间）比已写入的还旧
                # 说明是重发的旧观测，不当新数据写入（轮询型的历史补传以后走 backfill 主题，不受影响）
                prev = self.last_ts.get(pid)
                if prev is not None and (ts == prev or (push and ts < prev)):
                    continue
                rows.append((ts, tenant, pid, p["v"], p["q"], tq))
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
        for pid, ts in last.items():   # 提交成功后才更新
            if pid not in self.last_ts or ts > self.last_ts[pid]:
                self.last_ts[pid] = ts
        return "ok"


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
    stats = {"ok": 0, "dup": 0, "bad": 0}
    last_log = time.monotonic()

    def on_connect(c, userdata, flags, rc, props):
        log.info("mqtt connected rc=%s session_present=%s", rc, flags.session_present)
        c.subscribe(SUB_TOPICS)

    def on_message(c, userdata, m):
        nonlocal last_log
        parts = m.topic.split("/")
        try:
            if len(parts) < 5 or parts[0] != "v1":
                raise BadMessage(f"unexpected topic {m.topic}")
            _, tenant, site, gw, kind = parts[:5]
            if kind == "status":
                log.info("status %s: %s", gw, m.payload.decode(errors="replace"))
            else:
                for attempt in range(3):
                    try:
                        stats[store.write_batch(tenant, site, gw, json.loads(m.payload))] += 1
                        break
                    except psycopg.OperationalError as e:
                        log.warning("db error (attempt %d): %s", attempt + 1, e)
                        store.conn = None
                        time.sleep(2 ** attempt)
                else:
                    # 数据库持续不可用：不回 PUBACK，直接退出，由 docker 重启；持久会话会重投
                    log.error("db unavailable, exiting without ack")
                    os._exit(1)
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
