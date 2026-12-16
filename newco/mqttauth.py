"""从数据库生成 broker 的账号和 ACL 片段（设备与告警管理计划 §2.4、§4.5，二期第 6 段）。

生成两份文件写到共享卷（compose 卷 mqttauth，api 读写、mosquitto 只读）：
  passwd  每行 `<网关 id>:<mosquitto $7$ 哈希>`：status = active 且有未吊销凭据的网关
  acl     每个 active 网关 8 行（写 telemetry / telemetry/backfill / status / health / event / config/ack，读 ack / config）
两份都以 `# newco-mqttauth v1 n=<条数>` 开头、`# end` 结尾，截断或空文件都过不了校验。
mosquitto 侧（deploy/mosquitto/entrypoint.sh）每 5 秒看一次：变了 → 和静态段（.env 账号 + acl.static）合并 →
校验 → 原子改名 → SIGHUP；任何一步不过就沿用上一份。静态段同名账号优先，库段同名行跳过（暂定，按 Fable）。

总开关 MQTT_DB_AUTH（默认 0 = 关）：关时 api 不写卷、生成账号接口 409，entrypoint 也不合并，行为和现在完全一样。
写入方：api 在登记 / 生成账号 / 停用 / 启用后同步调 write_files，启动时调一次；第 11 段 configd 复用同一个函数。
命令行：python -m newco.mqttauth render [--out DIR]（手动重写一次；DIR 缺省 MQTT_AUTH_DIR）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import base64
import hashlib
import logging
import os
import re
import secrets
import sys
import tempfile
import threading
import time
from pathlib import Path

log = logging.getLogger("newco.mqttauth")
HEADER = "# newco-mqttauth v1"
FOOTER = "# end"
ITERATIONS = 101          # mosquitto_passwd 2.x 缺省（PBKDF2-SHA512）
SALT_LEN = 12
USER_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
SEG_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")    # 主题段：不能含 / + # 和空白
HASH_RE = re.compile(r"^\$7\$[0-9]+\$[A-Za-z0-9+/]+=*\$[A-Za-z0-9+/]+=*$")
ACL_LINE_RE = re.compile(r"^(user [a-z0-9][a-z0-9._-]{0,63}|topic (read|write) [A-Za-z0-9._/+-]+)$")
EXTRA_READ_RE = re.compile(r"^lora/[a-z0-9][a-z0-9._-]{0,63}/uplink$")   # 和库约束 gateway_extra_read_chk 同规则
UPLINK = ("telemetry", "telemetry/backfill", "status", "health", "event")


def enabled() -> bool:
    return os.environ.get("MQTT_DB_AUTH", "0") == "1"


def out_dir() -> Path:
    return Path(os.environ.get("MQTT_AUTH_DIR", "/var/lib/newco/mqttauth"))


def new_password() -> str:
    """32 字节随机（§2.4），URL 安全 base64，43 个字符。"""
    return secrets.token_urlsafe(32)


def hash_password(password: str, salt: bytes | None = None, iterations: int = ITERATIONS) -> str:
    """mosquitto 2.x 的 $7$ 格式：$7$<迭代>$<base64 盐>$<base64 PBKDF2-SHA512(密码, 盐)>。"""
    salt = salt if salt is not None else secrets.token_bytes(SALT_LEN)
    dk = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, iterations, 64)
    return f"$7${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, encoded: str) -> bool:
    if not HASH_RE.match(encoded or ""):
        return False
    _, _, it, salt, _ = encoded.split("$")
    return secrets.compare_digest(hash_password(password, base64.b64decode(salt), int(it)), encoded)


def acl_lines(gw: dict) -> list[str]:
    """一个网关的 ACL 段，主题 v1/<租户>/<站码>/<网关>/…（和 deploy/mosquitto/acl 的旧写法逐行相同）。"""
    for k in ("id", "tenant_id", "station_code"):
        if not SEG_RE.match(gw.get(k) or ""):
            raise ValueError(f"{k} 不能用作主题段: {gw.get(k)!r}")
    base = f"v1/{gw['tenant_id']}/{gw['station_code']}/{gw['id']}"
    extra = list(gw.get("extra_read_topics") or [])
    for t in extra:
        if not EXTRA_READ_RE.match(t):
            raise ValueError(f"网关 {gw['id']} 的额外订阅主题不合规: {t!r}")
    return [f"user {gw['id']}", *(f"topic write {base}/{t}" for t in UPLINK), f"topic read {base}/ack",
            f"topic read {base}/config", f"topic write {base}/config/ack",   # 配置下发（第 11 段）：只读自己的期望配置、只写自己的回执
            f"topic read {base}/ota", f"topic write {base}/ota/ack",         # 程序远程升级：只读自己的指令、只写自己的状态
            *(f"topic read {t}" for t in extra)]


def render(gateways: list[dict]) -> tuple[str, str]:
    """gateways：[{id, tenant_id, station_code, secret_hash?, extra_read_topics?}]，调用方已筛好 status = active。返回 (passwd, acl)。"""
    gws = sorted(gateways, key=lambda g: g["id"])
    acl, pw = [], []
    for g in gws:
        if not USER_RE.match(g["id"]):
            raise ValueError(f"网关 id 不能用作 MQTT 账号: {g['id']!r}")
        acl += [*acl_lines(g), ""]
        if g.get("secret_hash"):
            if not HASH_RE.match(g["secret_hash"]):
                raise ValueError(f"网关 {g['id']} 的凭据哈希格式不对")
            pw.append(f"{g['id']}:{g['secret_hash']}")
    passwd = "\n".join([f"{HEADER} n={len(pw)}", *pw, FOOTER]) + "\n"
    acl_txt = "\n".join([f"{HEADER} n={len(gws)}", *acl, FOOTER]) + "\n"
    return passwd, acl_txt


def validate(kind: str, text: str) -> int:
    """校验生成文件（entrypoint.sh 里有一份同样规则的 shell 版）。返回条数；不合格抛 ValueError。"""
    lines = text.split("\n")
    if text.endswith("\n"):
        lines = lines[:-1]
    if len(lines) < 2 or not lines[0].startswith(HEADER + " n=") or lines[-1] != FOOTER:
        raise ValueError(f"{kind}: 缺头尾标记（空文件或被截断）")
    n = int(lines[0].rsplit("=", 1)[1])
    body = [x for x in lines[1:-1] if x]
    if kind == "passwd":
        users = [x.split(":", 1)[0] for x in body]
        if any(":" not in x or not USER_RE.match(x.split(":", 1)[0]) or not HASH_RE.match(x.split(":", 1)[1]) for x in body):
            raise ValueError("passwd: 行格式不对")
    else:
        if any(not ACL_LINE_RE.match(x) for x in body):
            raise ValueError("acl: 行格式不对")
        users = [x[5:] for x in body if x.startswith("user ")]
    if len(users) != n or len(set(users)) != n:
        raise ValueError(f"{kind}: 条数和头部不一致或有重复（头部 {n}，实际 {len(users)}）")
    return n


def _write_atomic(path: Path, text: str):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


GW_SQL = """SELECT g.id, g.tenant_id, s.code,
       (SELECT k.secret_hash FROM gateway_credential k WHERE k.gateway_id = g.id AND k.revoked_at IS NULL
        ORDER BY k.issued_at DESC, k.id DESC LIMIT 1), g.extra_read_topics
FROM gateway g JOIN station s ON s.id = g.station_id WHERE g.status = 'active' ORDER BY g.id"""


def load(c) -> list[dict]:
    return [{"id": r[0], "tenant_id": r[1], "station_code": r[2], "secret_hash": r[3], "extra_read_topics": r[4]} for r in c.execute(GW_SQL).fetchall()]


LOCK_KEY = 0x6E65_7763_6D71_7461 & 0x7FFF_FFFF_FFFF_FFFF   # pg_advisory_xact_lock 固定键（"newcmqta"）：全库只一个重写者
RETRIES = 3
BACKOFF_S = (0.2, 1.0)          # 第 1 / 2 次失败后各等多久再试
RETRY_LATER_S = 60              # 3 次都失败后，后台每隔多久再全量重写一次，直到成功


def write_files(c, directory: Path | None = None) -> dict:
    """从库生成并写两份文件。先全部校验再写；任一步失败抛异常，卷上的旧文件不动。
    串行化：在一个事务里先拿 advisory 事务锁，再读库、写文件，锁到事务结束才放。两个并发 refresh 时，后拿到锁的
    一定读到更新的库状态并最后落盘，不会出现「新状态先写、旧状态后写盖掉」（Codex 审 PR #33）。"""
    d = directory or out_dir()
    with c.transaction() if hasattr(c, "transaction") else _nullctx():
        c.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        passwd, acl = render(load(c))
        n_pw, n_acl = validate("passwd", passwd), validate("acl", acl)
        d.mkdir(parents=True, exist_ok=True)
        _write_atomic(d / "acl", acl)        # 先 acl 后 passwd：中间被读到时最多是「有 ACL 没密码」，连不上，不会越权
        _write_atomic(d / "passwd", passwd)
    return {"passwd": n_pw, "acl": n_acl, "dir": str(d)}


class _nullctx:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


# 同步状态（进程内；网关详情和 /api/health 读它）。启动时 lifespan 会先 refresh 一次把它初始化。
_status_lock = threading.Lock()
_status = {"ok": None, "last_ok_at": None, "last_error": None, "last_error_at": None}
_retry_timer: threading.Timer | None = None


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def sync_status() -> dict:
    with _status_lock:
        return dict(_status)


def _record(ok: bool, err: str | None = None):
    with _status_lock:
        _status["ok"] = ok
        if ok:
            _status["last_ok_at"] = _now()
        else:
            _status["last_error"], _status["last_error_at"] = err, _now()


def _schedule_retry(pool_or_conn):
    """3 次都失败：后台每 RETRY_LATER_S 秒全量重写一次直到成功（停用没同步出去 = 被停的网关还能连，不能挂到下次变更）。
    只对连接池做（单个连接不跨线程用）。"""
    global _retry_timer
    if not hasattr(pool_or_conn, "connection"):
        return
    with _status_lock:
        if _retry_timer is not None and _retry_timer.is_alive():
            return
        _retry_timer = threading.Timer(RETRY_LATER_S, _retry_later, args=(pool_or_conn,))
        _retry_timer.daemon = True
        _retry_timer.start()


def _retry_later(pool):
    global _retry_timer
    with _status_lock:
        _retry_timer = None
    # 无条件重写：别的线程拿着旧库状态的成功可能在本次失败之后才记成 ok=True，按状态判断会漏掉重试（Codex 审 PR #33 r2）。
    # 多写一次是幂等的，成功后状态自然更正。
    refresh(pool)


def refresh(pool_or_conn) -> dict | None:
    """api 写接口提交后调用：开关关着不做。失败自动重试（共 RETRIES 次，退避 BACKOFF_S），还失败记进同步状态、
    排后台重试，返回 {"error": True, "broker_sync": ...}，不抛（凭据已入库，不能让已提交的登记 / 停用报 500）。"""
    if not enabled():
        return None
    err = None
    for i in range(RETRIES):
        try:
            if hasattr(pool_or_conn, "connection"):
                with pool_or_conn.connection() as c:
                    res = write_files(c)
            else:
                res = write_files(pool_or_conn)
            _record(True)
            return {**res, "broker_sync": sync_status()}
        except Exception as e:   # noqa: BLE001
            err = f"{type(e).__name__}: {e}"[:300]
            log.warning("mqttauth: 生成 broker 账号文件失败（第 %d/%d 次）：%s", i + 1, RETRIES, err)
            if i < RETRIES - 1:
                time.sleep(BACKOFF_S[min(i, len(BACKOFF_S) - 1)])
    log.error("mqttauth: 重试 %d 次仍失败，broker 沿用上一份；%ds 后后台再试", RETRIES, RETRY_LATER_S)
    _record(False, err)
    _schedule_retry(pool_or_conn)
    return {"error": True, "broker_sync": sync_status()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m newco.mqttauth")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="从库重写 passwd / acl 两份生成文件")
    r.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    import psycopg

    from .registry import _dsn
    with psycopg.connect(_dsn(), autocommit=True) as c:
        res = write_files(c, a.out)
    print(f"mqttauth render: passwd {res['passwd']} 个账号 · acl {res['acl']} 个网关 → {res['dir']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
