"""从数据库生成 broker 的账号和 ACL 片段（设备与告警管理计划 §2.4、§4.5，二期第 6 段）。

生成两份文件写到共享卷（compose 卷 mqttauth，api 读写、mosquitto 只读）：
  passwd  每行 `<网关 id>:<mosquitto $7$ 哈希>`：status = active 且有未吊销凭据的网关
  acl     每个 active 网关 6 行（写 telemetry / telemetry/backfill / status / health / event，读 ack）
两份都以 `# newco-mqttauth v1 n=<条数>` 开头、`# end` 结尾，截断或空文件都过不了校验。
mosquitto 侧（deploy/mosquitto/entrypoint.sh）每 5 秒看一次：变了 → 和静态段（.env 账号 + acl.static）合并 →
校验 → 原子改名 → SIGHUP；任何一步不过就沿用上一份。静态段同名账号优先，库段同名行跳过（暂定，按 Fable）。

总开关 MQTT_DB_AUTH（默认 0 = 关）：关时 api 不写卷、生成账号接口 409，entrypoint 也不合并，行为和现在完全一样。
写入方：api 在登记 / 生成账号 / 停用 / 启用后同步调 write_files，启动时调一次；第 11 段 configd 复用同一个函数。
命令行：python -m newco.mqttauth render [--out DIR]（手动重写一次；DIR 缺省 MQTT_AUTH_DIR）。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import logging
import os
import re
import secrets
import sys
import tempfile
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
    return [f"user {gw['id']}", *(f"topic write {base}/{t}" for t in UPLINK), f"topic read {base}/ack"]


def render(gateways: list[dict]) -> tuple[str, str]:
    """gateways：[{id, tenant_id, station_code, secret_hash?}]，调用方已筛好 status = active。返回 (passwd, acl)。"""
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
        ORDER BY k.issued_at DESC, k.id DESC LIMIT 1)
FROM gateway g JOIN station s ON s.id = g.station_id WHERE g.status = 'active' ORDER BY g.id"""


def load(c) -> list[dict]:
    return [{"id": r[0], "tenant_id": r[1], "station_code": r[2], "secret_hash": r[3]} for r in c.execute(GW_SQL).fetchall()]


def write_files(c, directory: Path | None = None) -> dict:
    """从库生成并写两份文件。先全部校验再写；任一步失败抛异常，卷上的旧文件不动。"""
    d = directory or out_dir()
    passwd, acl = render(load(c))
    n_pw, n_acl = validate("passwd", passwd), validate("acl", acl)
    d.mkdir(parents=True, exist_ok=True)
    _write_atomic(d / "acl", acl)        # 先 acl 后 passwd：中间被读到时最多是「有 ACL 没密码」，连不上，不会越权
    _write_atomic(d / "passwd", passwd)
    return {"passwd": n_pw, "acl": n_acl, "dir": str(d)}


def refresh(pool_or_conn) -> dict | None:
    """api 写接口提交后调用：开关关着不做；失败只记日志（凭据已入库，下一次变更或重启会再生成）。"""
    if not enabled():
        return None
    try:
        if hasattr(pool_or_conn, "connection"):
            with pool_or_conn.connection() as c:
                return write_files(c)
        return write_files(pool_or_conn)
    except Exception:   # noqa: BLE001  生成失败不能让已提交的登记 / 停用报 500
        log.exception("mqttauth: 生成 broker 账号文件失败，broker 沿用上一份")
        return {"error": True}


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
