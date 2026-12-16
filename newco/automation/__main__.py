"""python -m newco.automation：automation 服务入口（自动化 A 期 N3）。库账号 newco_auto，单副本。

启动检查不过就退出码 2（compose 会反复重启，日志里一直有原因）：没配库密码；ALARM_NOTIFY=1 时钥匙或 ADMIN_DOMAIN 缺失 / 不合法。
ALARM_NOTIFY=0 时不要求钥匙。日志只写变量名和原因，不带钥匙内容。
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time

from .. import notify_wire
from . import notify_loop, rules_loop

log = logging.getLogger("automation")
# 收到停止信号后最多等线程这么久：要盖过正在发的那一条（发完记上结果，重启后不重发）；compose 的 stop_grace_period 要比它大。
# 没做完的事务由库回滚，没记上结果的那一条等租约过期重发
JOIN_S = notify_wire.SEND_DEADLINE_S + 5


def _connect():
    import psycopg
    from psycopg.conninfo import make_conninfo
    return psycopg.connect(make_conninfo(
        host=os.environ.get("DB_HOST", "db"), dbname=os.environ.get("DB_NAME", "newco"),
        user=os.environ.get("DB_USER", "newco_auto"), password=os.environ["DB_PASSWORD"], connect_timeout=5,
        application_name="automation", options="-c lock_timeout=3s -c statement_timeout=5s"), autocommit=True)


def startup_problem(env) -> str | None:
    if not env.get("DB_PASSWORD"):
        return "没有库密码（.env 的 AUTO_DB_PASSWORD）"
    if not notify_loop.enabled(env):
        return None
    try:
        notify_wire.load_secret_key(env)
        notify_wire.load_hash_key(env)
        notify_wire.check_domain(env.get("ADMIN_DOMAIN"))   # 正文里的告警链接要用
    except notify_wire.WireError as e:
        return f"ALARM_NOTIFY=1 但配置不可用：{e}"
    return None


def quiet_http_logs() -> None:
    for name in ("httpx", "httpcore"):   # httpx 的 INFO 日志会写出完整请求地址（含机器人令牌）
        logging.getLogger(name).setLevel(logging.WARNING)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    quiet_http_logs()
    if problem := startup_problem(os.environ):
        log.error("automation: %s，退出", problem)
        return 2
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    on = notify_loop.enabled(os.environ)
    rules = os.environ.get("AUTOMATION_RULES", "0") == "1"
    log.info("automation: 启动，ALARM_NOTIFY=%s，AUTOMATION_RULES=%s", "1" if on else "0", "1" if rules else "0")
    sk = notify_wire.load_secret_key() if on else None
    threads = [threading.Thread(target=notify_loop.run, args=(stop, _connect, on, sk, os.environ.get("ADMIN_DOMAIN", "")), name="notify", daemon=True)]
    if rules:   # 关着时连线程都不起
        threads.append(threading.Thread(target=rules_loop.run, args=(stop, _connect), name="rules", daemon=True))
    for t in threads:
        t.start()
    while not stop.wait(1):
        if dead := [t.name for t in threads if not t.is_alive()]:   # 线程意外退出：整个进程退出，由 docker 重启，不留一个不干活的空壳
            log.error("automation: %s 线程意外退出", "、".join(dead))
            return 1
    end = time.monotonic() + JOIN_S
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    log.info("automation: 已停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
