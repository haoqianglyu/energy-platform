"""配置下发服务 configd（设备与告警管理计划 §4.2–§4.5，二期第 11 段）。

api 只写库（gateway.desired_config_id + gateway_config_push status = queued）；configd 取 queued → Ed25519 签名 →
发布到保留主题 v1/{tenant}/{site}/{gw}/config（QoS 1）→ 订阅 .../config/ack 和 .../status 推状态机：

    queued → sent → received → applied   回执 applied，且 sent_at 之后有 ingest_batch.cfg_version = 期望版本
                       │                  （只有回执、APPLIED_DATA_S 内没有新版本数据 → failed）
                       └→ failed          回执 rejected / rolled_back；期望版本指回上一个已生效版本，清保留消息
             sent ⇄ waiting               网关离线（status 保留消息 / 遗嘱 = offline）：不算失败，保留消息等它上线
             sent → timeout               在线无回执：发出后等 60 s / 300 s / 900 s 各重发一次（同一字节），再等 900 s 仍无 →
                                          timeout + 平台告警 config_push_failed（SECURITY DEFINER 函数，configd 无 alarm 表权限）
    被新任务顶掉（api 同一事务）→ superseded

签名信封（暂定，按 Fable；网关端第 12 段按此验签）：
    {"kid": <公钥指纹>, "payload": "<JSON 原文>", "sig": "<base64(Ed25519(payload 的 UTF-8 字节))>"}
    payload = {gateway, seq, cfg_version, sha256, min_gateway_version, issued_at, config}；sha256 是 config 规范 JSON 的摘要。
    网关只信 payload 原文字节，不需要重新规范化。

私钥只从文件读（CONFIGD_SIGNING_KEY_FILE，容器里只读挂载），不走环境变量、不进日志和接口；日志只打公钥指纹。
网关程序的远程升级也跑在这个进程里，见 newco/otad.py（开关 GATEWAY_OTA）。
总开关 CONFIG_PUSH（缺省 0）：关时不取任务、不发布，只收 status、对账、写心跳（急停）。
重启：只取 queued；sent / waiting 按 next_retry_at 继续，已 applied 的终态任务不会再发。

命令行：python -m newco.configd run | genkey --out FILE | pubkey --key FILE
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import logging
import os
import queue
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path

log = logging.getLogger("newco.configd")

ACTIVE = ("queued", "sent", "waiting", "received")
WAITS_S = (60, 300, 900, 900)        # 第 k 次发布后等多久：前三次之后重发，第四次之后判 timeout
APPLIED_DATA_S = 600                 # 回执 applied 后多久内要见到新版本数据
RECEIVED_MAX_S = 1800                # 回执停在 received 的上限（暂定）
PUBLISH_WAIT_S = 5                   # 等 PUBACK 的上限（锁内等待，影响同网关 api 写接口）
MAX_RESUMES = 20                     # sent ⇄ waiting 抖动上限，超过判 timeout
TOPIC_RE = re.compile(r"^v1/([A-Za-z0-9._-]{1,64})/([A-Za-z0-9._-]{1,64})/([a-z0-9][a-z0-9._-]{0,63})/(config/ack|ota/ack|status)$")
ACK_STATUSES = ("received", "applied", "rejected", "rolled_back")
CAPS_REASON = "gateway_caps_missing: 网关 caps 已没有 config.v1（程序回退 / 切回 local），或配置来源已不是平台管理（db），不再发布"
CAP_RE = re.compile(r"^[a-z][a-z0-9._-]{0,31}$")
VER_RE = re.compile(r"^[0-9a-f]{12}$")
HW_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_VER3 = re.compile(r"(0|[1-9][0-9]{0,3})(\.(0|[1-9][0-9]{0,3})){2}")
OTA_FIELDS = {"slot": re.compile("[ab]"), "arch": re.compile("aarch64|x86_64"), "python": re.compile(r"3\.[0-9]{1,2}"), "prev": _VER3, "floor": _VER3}   # 同库约束（99zzi）
SW_RE = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){0,3}")   # 网关程序版本，用 fullmatch；同库约束（99zzh）
# mosquitto connection_messages：「1700000000: New client connected from 1.2.3.4:49958 as gw-x-edge (p2, c1, k60, u'gw-x').」
# client id 可含空格 / 括号（mosquitto 不限制）→ 不解析 client id，只从行尾最后一组括号里严格取 u'用户名'
CONN_RE = re.compile(r"^(\d{9,11}): New client connected from (\S+):(\d+) as .* \([^()]*\bu'([A-Za-z0-9._-]{1,64})'\)\.?\s*$")
INT_MAX = 2**31 - 1


def _seq(v):
    """库里是 int：排除 bool，限 1..2^31-1；不合规返回 None。"""
    return v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= INT_MAX else None


def _clean(s, n: int = 500) -> str:
    """网关自报文本：去控制字符（含 NUL）再截断。"""
    return "".join(ch for ch in s if ch.isprintable())[:n] if isinstance(s, str) else ""
SUBSCRIPTIONS = [("v1/+/+/+/config/ack", 1), ("v1/+/+/+/ota/ack", 1), ("v1/+/+/+/status", 1)]


def ota_info(o) -> dict:
    """网关 status 里的 ota 段（newco/otarelay.py）：只留认识的键，格式不对的键丢掉。不是对象 / 旧程序没报 → 空。"""
    if not isinstance(o, dict):
        return {}
    out = {k: o[k] for k, rx in OTA_FIELDS.items() if isinstance(o.get(k), str) and rx.fullmatch(o[k])}
    if isinstance(o.get("base"), int) and not isinstance(o["base"], bool) and 1 <= o["base"] <= 999:
        out["base"] = o["base"]
    return out


def enabled() -> bool:
    return os.environ.get("CONFIG_PUSH", "0") == "1"


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


# ---------------- 签名 ----------------
class Signer:
    """Ed25519 私钥的唯一持有者。repr / str 只给公钥指纹，私钥字节不外露。"""
    __slots__ = ("_key", "public_b64", "kid")

    def __init__(self, private_key):
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        self._key = private_key
        pub = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        self.public_b64 = base64.b64encode(pub).decode()
        self.kid = hashlib.sha256(pub).hexdigest()[:16]

    def __repr__(self):
        return f"<Signer kid={self.kid}>"

    __str__ = __repr__

    @classmethod
    def generate(cls) -> Signer:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def from_bytes(cls, data: bytes) -> Signer:
        """接受 PEM（PKCS#8）、32 字节原始种子，或其 base64。"""
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        if len(data) == 32:   # 原始种子原样用（strip 会破坏首尾恰好是空白字节的合法种子）
            return cls(Ed25519PrivateKey.from_private_bytes(data))
        s = data.strip()
        if s.startswith(b"-----BEGIN"):
            k = load_pem_private_key(s, password=None)
            if not isinstance(k, Ed25519PrivateKey):
                raise ValueError("签名私钥不是 Ed25519")
            return cls(k)
        raw = base64.b64decode(s, validate=True)
        if len(raw) != 32:
            raise ValueError("签名私钥长度不对（要 32 字节种子）")
        return cls(Ed25519PrivateKey.from_private_bytes(raw))

    @classmethod
    def from_file(cls, path: str | Path) -> Signer:
        p = Path(path)
        if p.stat().st_mode & 0o077 and os.environ.get("CONFIGD_KEY_PERM_CHECK", "1") == "1":
            log.warning("configd: 签名私钥文件 %s 对组 / 其他用户可读，建议 chmod 0400", p)
        return cls.from_bytes(p.read_bytes())

    def sign(self, data: bytes) -> str:
        return base64.b64encode(self._key.sign(data)).decode()

    def private_pem(self) -> bytes:   # 只给 genkey 写文件用
        from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
        return self._key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())


def verify_envelope(message: str | bytes, public_b64: str, gateway: str, current_seq: int) -> dict:
    """网关端验签的参考实现（第 12 段照此实现）。顺序：信封字段 → kid 与本机公钥一致 → 验签 → 目标网关 = 本机 →
    seq > 本机已生效（或见过）的最大序号（防重放）→ sha256。网关端 gateway / current_seq 必传。不通过抛 ValueError。"""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        env = json.loads(message)
    except (ValueError, RecursionError):
        raise ValueError("不是合法 JSON") from None
    if not isinstance(env, dict) or set(env) != {"kid", "payload", "sig"} or not isinstance(env["payload"], str):
        raise ValueError("信封字段不对")
    pub = base64.b64decode(public_b64)
    if env["kid"] != hashlib.sha256(pub).hexdigest()[:16]:
        raise ValueError("kid 与本机公钥不符")
    try:
        Ed25519PublicKey.from_public_bytes(pub).verify(base64.b64decode(env["sig"]), env["payload"].encode())
    except InvalidSignature:
        raise ValueError("签名不对") from None
    p = json.loads(env["payload"])
    if not isinstance(p, dict) or not isinstance(p.get("config"), dict) or p.get("gateway") != gateway:
        raise ValueError("目标网关不是本机")
    if not (_seq(p.get("seq")) and p["seq"] > current_seq):
        raise ValueError("序号不大于当前序号（重放）")
    if hashlib.sha256(canonical(p["config"]).encode()).hexdigest() != p["sha256"]:
        raise ValueError("sha256 与内容不符")
    return p


def build_message(signer: Signer, gw: str, seq: int, cfg_version: str, content: dict, issued_at: str) -> str:
    payload = {"gateway": gw, "seq": seq, "cfg_version": cfg_version,
               "sha256": hashlib.sha256(canonical(content).encode()).hexdigest(),
               "min_gateway_version": str(content.get("min_gateway_version") or "0"),
               "issued_at": issued_at, "config": content}
    text = canonical(payload)
    return canonical({"kid": signer.kid, "payload": text, "sig": signer.sign(text.encode())})


# ---------------- 状态机 ----------------
class Engine:
    """单线程使用：MQTT 回调只把消息放进队列，主循环调 handle / tick / reconcile。c = autocommit 连接。
    publish(topic, payload: str, retain: bool) -> bool（True = 收到 PUBACK）。now() -> aware datetime。"""

    def __init__(self, c, publish, signer: Signer, now=None, pushing=None):
        self.c, self.publish, self.signer = c, publish, signer
        self.now = now or (lambda: dt.datetime.now(dt.timezone.utc))
        self.pushing = enabled if pushing is None else pushing
        self.on_ota_ack = None              # 远程升级的回执交给谁（newco/otad.py）；没接就忽略

    # --- 工具 ---
    def _q(self, sql, *a):
        return self.c.execute(sql, a)

    def _topic(self, gw: str) -> str | None:
        r = self._q("SELECT g.tenant_id, s.code FROM gateway g JOIN station s ON s.id = g.station_id WHERE g.id = %s", gw).fetchone()
        return f"v1/{r[0]}/{r[1]}/{gw}/config" if r else None

    def _gw_matches(self, tenant: str, site: str, gw: str) -> bool:
        """网关身份以主题反查库为准，不信 payload（ACL 已限制网关只能写自己的主题）。"""
        return self._q("SELECT 1 FROM gateway g JOIN station s ON s.id = g.station_id WHERE g.id = %s AND g.tenant_id = %s "
                       "AND s.code = %s", gw, tenant, site).fetchone() is not None

    def _online(self, gw: str) -> bool:
        r = self._q("SELECT online FROM gateway_config_state WHERE gateway_id = %s", gw).fetchone()
        return bool(r and r[0])

    def heartbeat(self):
        self._q("INSERT INTO configd_heartbeat (id, beat_at, key_fp, pushing) VALUES (1, %s, %s, %s) "
                "ON CONFLICT (id) DO UPDATE SET beat_at = EXCLUDED.beat_at, key_fp = EXCLUDED.key_fp, pushing = EXCLUDED.pushing",
                self.now(), self.signer.kid, bool(self.pushing()))

    # --- 发布 ---
    @contextmanager
    def _gw_tx(self, gw: str):
        """按网关串行化：事务里先锁 gateway 行（和 api 下发 / 回滚的锁顺序一致：先 gateway 后任务行，防死锁），
        锁内重读任务状态再动作。api 顶掉旧任务也要先拿这把锁，所以锁内看到的状态就是最新的。"""
        with self.c.transaction():
            self._q("SELECT 1 FROM gateway WHERE id = %s FOR UPDATE", gw)
            yield

    def _row(self, pid: int):
        return self._q("SELECT status, attempts, next_retry_at, message, resumes FROM gateway_config_push WHERE id = %s FOR UPDATE",
                       pid).fetchone()

    def _caps_ok(self, gw: str) -> bool:
        """发布 / 重发前复查 caps（第 13 段前置 3）：下发接口查过一次，但排队期间网关可能回退程序或切回 local。
        同时复查 config_source = 'db'：切回本机（yaml）后在途任务不再发布 / 重发（Codex 第 13 段必修 1）。"""
        r = self._q("SELECT caps, config_source FROM gateway WHERE id = %s", gw).fetchone()
        return bool(r and r[1] == "db" and isinstance(r[0], dict) and r[0].get("config.v1"))

    def _claim(self):
        rows = self._q("SELECT p.id, p.gateway_id, p.seq, p.message, k.cfg_version, k.content, p.config_id FROM gateway_config_push p "
                       "JOIN gateway_config k ON k.id = p.config_id WHERE p.status = 'queued' ORDER BY p.id LIMIT 20").fetchall()
        for pid, gw, seq, msg, ver, content, cid in rows:
            topic = self._topic(gw)
            if topic is None:
                continue
            # caps 复查放在网关锁里（和重发一致，第 13 段第 1 轮建议）：锁外查完到发布之间 caps 可能被 on_status 清掉
            gone = None   # 非 None = caps 已没有 config.v1；值 = 要不要清保留消息
            if msg is None:
                # 第一步：信封先单独提交。发布后、改状态前崩溃，重启重发的是库里这同一份字节（同序号同字节）
                with self._gw_tx(gw):
                    r = self._row(pid)
                    if not r or r[0] != "queued":
                        continue
                    if not self._caps_ok(gw):
                        gone = r[3] is not None
                    else:
                        now = self.now()       # 每个任务锁内现取：前面任务等 PUBACK 的耗时不能把本任务的生效下界提前（Codex 第 4 轮必修 2）
                        msg = r[3] or build_message(self.signer, gw, seq, ver, content, now.isoformat(timespec="seconds"))
                        # issued_at = 发布时间下界（信封落库时刻）：数据确认以它为界，补收回执时也不会把早到的新版本数据排除掉
                        self._q("UPDATE gateway_config_push SET message = %s, issued_at = %s, updated_at = %s WHERE id = %s AND message IS NULL",
                                msg, now, now, pid)
            # 第二步：锁内确认仍是 queued、caps 仍在再发布（防发出已被顶掉的旧包）
            if gone is None:
                with self._gw_tx(gw):
                    r = self._row(pid)
                    if not r or r[0] != "queued":
                        continue
                    if not self._caps_ok(gw):   # 信封已落库 = 可能已发出（丢 PUBACK / 发后崩溃）→ 清保留消息（_clear_pending 有代次保护）
                        gone = r[3] is not None
                    elif not self.publish(topic, r[3], True):
                        log.warning("configd: 发布 %s seq=%s 没收到 PUBACK，保持 queued，本轮停止", gw, seq)
                        return
                    else:
                        now = self.now()
                        st = "sent" if self._online(gw) else "waiting"
                        self._q("UPDATE gateway_config_push SET status = %s, attempts = 1, sent_at = %s, next_retry_at = %s, updated_at = %s "
                                "WHERE id = %s AND status = 'queued'", st, now, now + dt.timedelta(seconds=WAITS_S[0]), now, pid)
            if gone is not None:   # 出锁再结束任务（_finish 自己取网关锁，内部按 ACTIVE 状态复核）
                self._finish(pid, gw, cid, "failed", CAPS_REASON, gone)
                continue
            log.info("configd: 下发 %s seq=%s → %s（kid=%s）", gw, seq, st, self.signer.kid)

    def _finish(self, pid: int, gw: str, config_id: int, status: str, reason: str, clear_retained: bool,
                from_applied: bool = False):
        """from_applied：网关切换后观察窗内自动回滚（第 12 段），回执 rolled_back 可能晚于 applied，已 applied 的任务也改 failed。
        applied → failed 只限该网关最新一条 applied（更早版本的迟到回滚回执不改历史），并开平台告警 config_push_failed（第 13 段前置 3）。"""
        now = self.now()
        allowed = list(ACTIVE) + (["applied"] if from_applied else [])
        with self._gw_tx(gw):
            prev = self._row(pid)
            was_applied = bool(prev and prev[0] == "applied")
            if was_applied and not from_applied:
                log.info("configd: %s 任务 %s 已生效，非回滚回执 %s 不改", gw, pid, status)
                return
            if was_applied and self._q(
                    "SELECT 1 FROM gateway_config_push WHERE gateway_id = %s AND status = 'applied' AND id > %s LIMIT 1", gw, pid).fetchone():
                log.info("configd: %s 任务 %s 不是最新的已生效任务，迟到的回滚回执 %s 不改", gw, pid, status)
                return
            n = self._q("UPDATE gateway_config_push SET status = %s, reason = %s, finished_at = %s, next_retry_at = NULL, updated_at = %s, "
                        "clear_pending = %s WHERE id = %s AND status = ANY(%s)", status, reason[:500], now, now,
                        bool(clear_retained and status in ("failed", "timeout")), pid, allowed).rowcount
            if not n:
                return
            if status in ("failed", "timeout"):
                # 期望版本指回上一个已生效版本（只在期望还是本任务的版本时；被新任务改过就不动）
                self._q("UPDATE gateway SET desired_config_id = (SELECT config_id FROM gateway_config_push WHERE gateway_id = %s "
                        "AND status = 'applied' ORDER BY id DESC LIMIT 1) WHERE id = %s AND desired_config_id = %s", gw, gw, config_id)
                if status == "timeout" or was_applied:
                    self._q("SELECT raise_config_push_alarm(%s, %s)", pid, reason)
            elif status == "applied":
                self._q("SELECT clear_config_push_alarm(%s)", gw)
        log.info("configd: %s 任务 %s → %s %s", gw, pid, status, reason)
        if clear_retained:
            self._clear_pending()

    def _clear_pending(self):
        """清掉被拒 / 超时的保留包，防网关重连后应用一份平台已放弃的配置（暂定，按 Fable）。终态和 clear_pending 同一事务落库，
        收到 PUBACK 才撤标记；没清掉就每个 tick 再试。安全方向，急停（CONFIG_PUSH=0）时也做。
        代次检查在网关锁内：同网关之后已有发出过的任务（保留消息已被它覆盖）→ 不清，只撤标记，旧清理不会盖掉新发布。"""
        for pid, gw in self._q("SELECT p.id, p.gateway_id FROM gateway_config_push p WHERE p.clear_pending ORDER BY p.id").fetchall():
            with self._gw_tx(gw):
                if not self._q("SELECT 1 FROM gateway_config_push WHERE id = %s AND clear_pending FOR UPDATE", pid).fetchone():
                    continue
                newer = self._q("SELECT 1 FROM gateway_config_push WHERE gateway_id = %s AND id > %s "
                                "AND sent_at IS NOT NULL LIMIT 1", gw, pid).fetchone()
                topic = self._topic(gw)
                if newer or topic is None or self.publish(topic, "", True):
                    self._q("UPDATE gateway_config_push SET clear_pending = false WHERE id = %s", pid)
                else:
                    log.warning("configd: 清 %s 的保留消息没收到 PUBACK，下个周期再试", gw)

    def tick(self):
        """取 queued 发布；sent 到点重发 / 判超时；received 等数据确认。每个状态转移都在网关锁内重读后条件更新。"""
        self.heartbeat()
        self._clear_pending()
        if not self.pushing():
            return
        self._claim()
        now = self.now()
        for pid, gw, cid, st, sent_at, rcv, ack_ap, ver in self._q(
                "SELECT p.id, p.gateway_id, p.config_id, p.status, coalesce(p.issued_at, p.sent_at), p.received_at, p.ack_applied_at, k.cfg_version "
                "FROM gateway_config_push p JOIN gateway_config k ON k.id = p.config_id "
                "WHERE p.status IN ('sent', 'waiting', 'received') ORDER BY p.id").fetchall():
            if st == "received":
                if ack_ap is not None:
                    if self._q("SELECT 1 FROM ingest_batch WHERE gateway_id = %s AND cfg_version = %s AND ts_recv > %s AND n_rows > 0 LIMIT 1",
                               gw, ver, sent_at).fetchone():
                        self._finish(pid, gw, cid, "applied", "", False)
                    elif (now - ack_ap).total_seconds() > APPLIED_DATA_S:
                        self._finish(pid, gw, cid, "failed", f"回执 applied 后 {APPLIED_DATA_S // 60} 分钟内没有版本 {ver} 的数据", True)
                elif rcv is not None and (now - rcv).total_seconds() > RECEIVED_MAX_S:
                    self._finish(pid, gw, cid, "failed", "回执停在 received，没有最终结果", True)
                continue
            action = None
            with self._gw_tx(gw):
                r = self._row(pid)
                if not r or r[0] not in ("sent", "waiting"):
                    continue
                cur, attempts, nxt, msg, resumes = r
                online = self._online(gw)
                if cur == "waiting":
                    if online:
                        # 重发计时按首次 sent 时刻排（不因上下线抖动重置）；回到在线至少再给 60 s；抖动次数有上限
                        if resumes + 1 > MAX_RESUMES:
                            action = ("timeout", f"网关在线状态反复抖动 {resumes + 1} 次仍无回执")
                        else:
                            self._q("UPDATE gateway_config_push SET status = 'sent', resumes = resumes + 1, "
                                    "next_retry_at = greatest(next_retry_at, %s), updated_at = %s WHERE id = %s AND status = 'waiting'",
                                    now + dt.timedelta(seconds=WAITS_S[0]), now, pid)
                elif not online:
                    self._q("UPDATE gateway_config_push SET status = 'waiting', updated_at = %s WHERE id = %s AND status = 'sent'", now, pid)
                elif nxt is not None and nxt <= now:
                    if attempts >= len(WAITS_S):
                        action = ("timeout", f"网关在线，重发 {attempts - 1} 次仍无回执")
                    elif not self._caps_ok(gw):   # 重发前复查 caps
                        action = ("failed", CAPS_REASON)
                    elif self.publish(self._topic(gw), msg, True):   # 同一字节重发
                        self._q("UPDATE gateway_config_push SET attempts = attempts + 1, next_retry_at = %s, updated_at = %s "
                                "WHERE id = %s AND status = 'sent'", max(nxt, now) + dt.timedelta(seconds=WAITS_S[attempts]), now, pid)
                        log.info("configd: 重发 %s 任务 %s（第 %d 次）", gw, pid, attempts + 1)
            if action:
                self._finish(pid, gw, cid, action[0], action[1], True)

    # --- 收消息 ---
    def handle(self, topic: str, payload: bytes):
        m = TOPIC_RE.match(topic)
        if not m:
            return
        tenant, site, gw, kind = m.groups()
        if not payload or not self._gw_matches(tenant, site, gw):
            return
        try:
            if len(payload) > 65536:
                raise ValueError("太大")
            body = json.loads(payload)
            if not isinstance(body, dict):
                raise ValueError("不是对象")
        except (ValueError, RecursionError) as e:
            log.warning("configd: %s 的 %s 不是合法 JSON：%s", gw, kind, str(e)[:100])
            return
        fn = {"config/ack": self.on_ack, "ota/ack": self.on_ota_ack}.get(kind, self.on_status)
        if fn:
            fn(gw, body)

    def on_status(self, gw: str, b: dict):
        now = self.now()
        online = b.get("status") == "online"
        seq = _seq(b.get("cfg_seq"))
        ver = b.get("cfg_version") if isinstance(b.get("cfg_version"), str) and VER_RE.match(b["cfg_version"]) else None
        hw = b.get("hw_serial") if isinstance(b.get("hw_serial"), str) and HW_RE.match(b["hw_serial"]) else None
        sw = b.get("version") if isinstance(b.get("version"), str) and SW_RE.fullmatch(b["version"]) else None
        if online:   # sw_version 同 running_*：在线却没报 / 格式不对 → 清空，不留旧版本号；离线消息不带 version，保留最后一次的
            self._q("INSERT INTO gateway_config_state (gateway_id, online, running_seq, running_cfg_version, hw_serial, sw_version, seen_at) "
                    "VALUES (%s, true, %s, %s, %s, %s, %s) ON CONFLICT (gateway_id) DO UPDATE SET online = true, running_seq = EXCLUDED.running_seq, "
                    "running_cfg_version = EXCLUDED.running_cfg_version, hw_serial = coalesce(EXCLUDED.hw_serial, gateway_config_state.hw_serial), "
                    "sw_version = EXCLUDED.sw_version, seen_at = EXCLUDED.seen_at", gw, seq, ver, hw, sw, now)
            caps = b.get("caps")
            from psycopg.types.json import Jsonb
            o = ota_info(b.get("ota"))
            self._q("UPDATE gateway_config_state SET sw_arch = %s, sw_python = %s, ota = %s WHERE gateway_id = %s", o.get("arch"), o.get("python"),
                    Jsonb(o) if o else None, gw)
            if isinstance(caps, list) and len(caps) <= 32 and all(isinstance(x, str) and CAP_RE.match(x) for x in caps):
                self._q("UPDATE gateway SET caps = %s WHERE id = %s", Jsonb({x: True for x in caps}), gw)
            else:   # 在线却不报 caps（local 模式 / 旧程序）：清掉旧能力，cloud → local 后不再允许下发（第 12 段审查）
                self._q("UPDATE gateway SET caps = %s WHERE id = %s AND caps IS DISTINCT FROM %s", Jsonb({}), gw, Jsonb({}))
        else:
            self._q("INSERT INTO gateway_config_state (gateway_id, online, seen_at) VALUES (%s, false, %s) "
                    "ON CONFLICT (gateway_id) DO UPDATE SET online = false, seen_at = EXCLUDED.seen_at", gw, now)
        # 两台在线网关报同一个 hw_serial（克隆镜像）→ 平台告警；上线 / 离线都复查，不撞了（含对方）自动结束
        other = self._q("SELECT check_gateway_hw_serial(%s)", gw).fetchone()[0]
        if other:
            log.warning("configd: %s 与 %s 的 hw_serial 相同（%s）", gw, other, hw)

    def on_ack(self, gw: str, b: dict):
        st, seq = b.get("status"), _seq(b.get("seq"))
        if st not in ACK_STATUSES or seq is None or b.get("gateway") not in (None, gw):
            log.warning("configd: %s 的回执格式不对，忽略", gw)
            return
        r = self._q("SELECT p.id, p.config_id, k.cfg_version FROM gateway_config_push p JOIN gateway_config k ON k.id = p.config_id "
                    "WHERE p.gateway_id = %s AND p.seq = %s", gw, seq).fetchone()
        if not r:   # 迟到 / 重复 / 已顶掉的回执：只记日志
            log.info("configd: %s seq=%s 的回执 %s 没有对应的进行中任务，忽略", gw, seq, st)
            return
        pid, cid, ver = r
        if b.get("cfg_version") not in (None, ver):
            log.warning("configd: %s seq=%s 回执的 cfg_version 与任务不符，忽略", gw, seq)
            return
        now = self.now()
        if st in ("rejected", "rolled_back"):
            self._finish(pid, gw, cid, "failed", f"{st}: {_clean(b.get('reason'), 400)}", True, from_applied=st == "rolled_back")
            return
        with self._gw_tx(gw):   # 锁内条件更新：已被顶掉 / 已终态的任务不会被回执「复活」
            n = self._q("UPDATE gateway_config_push SET status = 'received', received_at = coalesce(received_at, %s), "
                        "ack_applied_at = CASE WHEN %s THEN coalesce(ack_applied_at, %s) ELSE ack_applied_at END, next_retry_at = NULL, "
                        "sent_at = coalesce(sent_at, issued_at, %s), attempts = greatest(attempts, 1), updated_at = %s "
                        "WHERE id = %s AND status = ANY(%s) AND message IS NOT NULL", now, st == "applied", now, now, now, pid,
                        list(ACTIVE)).rowcount   # queued 但信封已落库：可能已发出（paho 重连补发 / 发后崩溃），回执照收
        if not n:
            log.info("configd: %s seq=%s 的回执 %s 到达时任务已不在进行中，忽略", gw, seq, st)

    # --- 对账 ---
    def reconcile(self):
        """db 网关：期望版本 ≠ 运行版本且没有进行中任务 → drift（页面标「配置不一致」）。不自动重推。"""
        now = self.now()
        self._q("""INSERT INTO gateway_config_state (gateway_id, drift, checked_at)
            SELECT g.id, (k.cfg_version IS DISTINCT FROM s.running_cfg_version)
                         AND NOT EXISTS (SELECT 1 FROM gateway_config_push p WHERE p.gateway_id = g.id AND p.status = ANY(%s)), %s
            FROM gateway g JOIN gateway_config k ON k.id = g.desired_config_id
            LEFT JOIN gateway_config_state s ON s.gateway_id = g.id
            WHERE g.config_source = 'db' AND g.status = 'active'
            ON CONFLICT (gateway_id) DO UPDATE SET drift = EXCLUDED.drift, checked_at = EXCLUDED.checked_at""", list(ACTIVE), now)


def parse_conn_line(line: str):
    """mosquitto 连接日志一行 → (时间, IP, 用户名)；不是「新连接」行或 IP 不合法 → None。
    身份用经 broker 认证的用户名（= 网关编号），不用客户端自填的 client id（暂定，按 Fable）。"""
    import ipaddress
    m = CONN_RE.match(line)
    if not m:
        return None
    try:
        ip = ipaddress.ip_address(m.group(2).strip("[]"))
    except ValueError:
        return None
    return dt.datetime.fromtimestamp(int(m.group(1)), dt.timezone.utc), str(ip), m.group(4)


class ConnLog:
    """只读 tail mosquitto 的日志文件。启动时从头读（record_gateway_ip 幂等，重启 / broker 重连前的连接也补上）；
    inode 变了或文件变小（entrypoint 截断）→ 从头读。每次最多读 max_bytes，不卡主循环。"""

    def __init__(self, path: str, max_bytes: int = 1 << 20):
        self.path, self.max_bytes, self.ino, self.pos, self.buf, self.warned = path, max_bytes, None, 0, b"", False

    def poll(self) -> list:
        try:
            st = os.stat(self.path)
        except OSError:
            return []
        if st.st_ino != self.ino or st.st_size < self.pos:
            self.ino, self.pos, self.buf = st.st_ino, 0, b""
        if st.st_size == self.pos:
            return []
        try:   # 读不了（权限 0600 / 刚被删 / IO 错误）→ 告警一次、本轮跳过，不能让异常绕过 _safe 把 configd 带崩（Codex 审 PR #44 P1）
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                data = f.read(self.max_bytes)
        except OSError as e:
            if not self.warned:
                log.warning("configd: 连接日志 %s 读不了（%s），暂不记来源 IP", self.path, e)
                self.warned = True
            return []
        self.warned = False
        self.pos += len(data)
        lines = (self.buf + data).split(b"\n")
        self.buf = lines.pop()[-4096:]
        return [x for x in (parse_conn_line(b.decode("utf-8", "replace")) for b in lines) if x]


def record_ips(c, pending: list) -> None:
    """逐条入库，成功一条才从 pending 去掉一条；库错误时剩下的留到下一轮重试（不丢连接记录）。"""
    while pending:
        at, ip, user = pending[0]
        r = c.execute("SELECT record_gateway_ip(%s, %s, %s)", (user, ip, at)).fetchone()[0]
        pending.pop(0)
        if r in ("first", "new_ip", "new_ip_quiet"):
            log.info("configd: 网关 %s 来源 IP %s（%s）", user, ip, r)


# ---------------- 进程 ----------------
class _Link:
    """MQTT 连接。发布没确认（未连接 / 等 PUBACK 超时 / 抛异常）= 结果未知：整个客户端作废重建，
    丢掉 paho 出队列里的旧包，杜绝「库里已顶掉 / 已清理，旧包或旧清理在重连后才发出去」。
    持久会话 + 手动 PUBACK：未确认的入站消息由 broker 在新连接上重投；旧客户端收进收件箱的消息按代次丢弃、不确认。"""

    def __init__(self, inbox: queue.Queue):
        self.inbox, self.gen, self.cli = inbox, 0, None
        self._new()

    def _new(self):
        import paho.mqtt.client as mqtt
        self.gen += 1
        self.overflow = False
        gen = self.gen
        cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=os.environ.get("MQTT_CLIENT_ID", "configd"),
                          clean_session=False, protocol=mqtt.MQTTv311, manual_ack=True)
        cli.username_pw_set(os.environ.get("MQTT_USER", "configd"), os.environ["MQTT_PASSWORD"])
        cli.max_queued_messages_set(100)
        cli.on_connect = lambda cl, *_: cl.subscribe(SUBSCRIPTIONS)
        cli.on_message = lambda _c, _u, m: self._enqueue((gen, m.topic, m.payload, m.mid, m.qos))
        cli.connect_async(os.environ.get("MQTT_HOST", "mosquitto"), int(os.environ.get("MQTT_PORT", "1883")), 30)
        cli.loop_start()
        self.cli = cli

    dropped = 0
    overflow = False

    def _enqueue(self, item):
        """不阻塞放入：收件箱满了就丢弃、不确认，计数并记日志，置 overflow 让主线程重建连接。
        MQTT 3.1.1 只在重连时重投未确认的 QoS 1 消息，所以必须重连（Codex 第 4 轮必修 1）；保留的 status 重订阅时补回。
        阻塞 put 会卡住 paho 网络线程，进而让 reset 的 join 永远等下去（Fable 第 3 轮建议 1）。"""
        try:
            self.inbox.put_nowait(item)
        except queue.Full:
            self.dropped += 1
            self.overflow = True
            if self.dropped == 1 or self.dropped % 1000 == 0:
                log.warning("configd: 收件箱满，已丢弃 %d 条入站消息（未确认）", self.dropped)

    def reset(self):
        old = self.cli
        old.on_message = None   # join 之前先摘回调，旧线程不再往收件箱放
        try:
            old.disconnect()
        except Exception as e:   # noqa: BLE001
            log.warning("configd: 断开旧 MQTT 连接失败：%s", e)
        try:   # 必做：否则旧线程带着出队列自动重连，和新客户端抢同一 client_id 并补发旧包
            old.loop_stop()
        except Exception as e:   # noqa: BLE001
            log.warning("configd: 停旧 MQTT 循环失败：%s", e)
        self._new()

    def publish(self, topic, payload, retain) -> bool:
        if not self.cli.is_connected():   # 未连接时不入 paho 队列
            return False
        try:
            info = self.cli.publish(topic, payload, qos=1, retain=retain)
            info.wait_for_publish(timeout=PUBLISH_WAIT_S)
            if info.is_published():
                return True
        except (RuntimeError, ValueError) as e:   # 断线时 paho 直接抛
            log.warning("configd: 发布失败：%s", e)
        log.warning("configd: 发布 %s 结果未知，重建 MQTT 连接（丢弃出队列）", topic)
        self.reset()
        return False

    def ack(self, gen, mid, qos):
        if gen == self.gen:
            self.cli.ack(mid, qos)


def _run() -> int:
    import psycopg
    from psycopg.conninfo import make_conninfo

    from .otad import OtaEngine
    from .otad import enabled as ota_enabled

    path = os.environ.get("CONFIGD_SIGNING_KEY_FILE", "")
    if not path or not Path(path).is_file():
        log.error("configd: 没有签名私钥文件（CONFIGD_SIGNING_KEY_FILE），退出")
        return 2
    signer = Signer.from_file(path)
    log.info("configd: 启动，公钥指纹 kid=%s，CONFIG_PUSH=%s，GATEWAY_OTA=%s", signer.kid, "1" if enabled() else "0", "1" if ota_enabled() else "0")
    c = psycopg.connect(make_conninfo(host=os.environ.get("DB_HOST", "db"), dbname=os.environ.get("DB_NAME", "newco"),
                                      user=os.environ.get("DB_USER", "newco_configd"), password=os.environ["DB_PASSWORD"],
                                      options="-c lock_timeout=5s -c statement_timeout=30s"), autocommit=True)
    inbox: queue.Queue = queue.Queue(maxsize=10000)
    link = _Link(inbox)
    eng = Engine(c, link.publish, signer)
    ota = OtaEngine(c, link.publish, signer)
    eng.on_ota_ack = ota.on_ack
    last_rec = 0.0
    conn_log, conn_pending = ConnLog(os.environ.get("MQTT_CONN_LOG", "/mosquitto-log/mosquitto.log")), []
    while True:
        if len(conn_pending) < 20000:   # 库一直写不进时不无限读文件
            conn_pending.extend(conn_log.poll())
        _safe(c, record_ips, c, conn_pending)
        deadline = time.monotonic() + 5
        while (left := deadline - time.monotonic()) > 0:
            try:
                gen, topic, payload, mid, qos = inbox.get(timeout=left)
            except queue.Empty:
                break
            if gen != link.gen:
                continue   # 旧客户端收的：不处理不确认，broker 在新连接上重投
            if _handle_or_exit(c, eng, topic, payload):
                link.ack(gen, mid, qos)
        if link.overflow:
            # 主线程里重建（不在网络回调里 join）：代次 +1，收件箱剩下的旧代消息跳过不确认，新连接上由 broker 重投
            log.warning("configd: 收件箱溢出过，重建 MQTT 连接以触发重投")
            link.reset()
        _safe(c, eng.tick)
        _safe(c, ota.tick)
        if time.monotonic() - last_rec >= 60:
            _safe(c, eng.reconcile)
            last_rec = time.monotonic()


def _handle_or_exit(c, eng, topic, payload) -> bool:
    """处理一条入站消息，返回 True = 可以 PUBACK（已落库，或明确判为坏消息丢弃）。
    库错误（死锁 / 锁超时 / 语句取消）重试 3 次仍失败 → 不确认、进程退出，由 docker 重启后 broker 重投（不丢回执）。"""
    import psycopg
    for i in range(3):
        try:
            eng.handle(topic, payload)
            return True
        except psycopg.Error as e:
            log.warning("configd: 处理 %s 库错误（第 %d/3 次）：%s", topic, i + 1, f"{type(e).__name__}: {e}"[:200])
            if c.closed or c.broken:
                break
            time.sleep(1 + i)
        except Exception as e:   # noqa: BLE001  非库错误 = 消息本身的问题：记日志后丢弃（保留的坏 status 不能造成崩溃循环）
            log.error("configd: 丢弃 %s：%s", topic, f"{type(e).__name__}: {e}"[:300])
            return True
    log.error("configd: 回执处理持续失败，退出（不确认，重启后 broker 重投）")
    raise SystemExit(1)


def _safe(c, fn, *a):
    """记日志后继续；数据库连接断了才退出（由 docker 重启）。"""
    try:
        fn(*a)
    except Exception as e:   # noqa: BLE001
        if c.closed or c.broken:
            raise
        log.error("configd: %s 失败：%s", getattr(fn, "__name__", fn), f"{type(e).__name__}: {e}"[:300])


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    ap = argparse.ArgumentParser(prog="python -m newco.configd")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="常驻：下发 + 收回执 + 对账")
    g = sub.add_parser("genkey", help="生成签名私钥文件（0400），打印公钥给网关 install.sh")
    g.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("pubkey", help="打印私钥文件对应的公钥")
    p.add_argument("--key", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return _run()
    if a.cmd == "genkey":
        s = Signer.generate()
        fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(fd, "wb") as f:
            f.write(s.private_pem())
        print(f"kid={s.kid} public={s.public_b64}")
        return 0
    s = Signer.from_file(a.key)
    print(f"kid={s.kid} public={s.public_b64}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
