"""通知循环（自动化 A 期 N3，docs/platform-plan/自动化A期-提醒类.md §6.2、§6.4、§6.6）。

N3a（本文件现在的内容）：领到点的 notify_task → 判跳过 → 按订阅路由 → 展开成 notify_delivery（每渠道一行，queued）。
N3b 接着做：领投递、发 HTTP、记结果、重试、限频、去重、停用渠道；那之前 SENDER_READY = False，ALARM_NOTIFY=1 拒绝启动。

- 开关关（ALARM_NOTIFY 不是 1）：只把到点的 pending 标 skipped / disabled，不展开、不外发。
- 单副本靠会话锁 LOCK_NOTIFY_SEND；锁和干活用同一条连接，连接断了锁也没了，不会两个进程同时写。
- 时间一律用库的 now()。一轮展开是一个短事务：任务状态和投递行一起提交，(task_id, channel_id) 唯一键保证重跑不重复。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import yaml

from ..notify_wire import redact

log = logging.getLogger("automation.notify")
LOCK_NOTIFY_SEND = 0x6E6463_05   # 接 diag_task 的 _01.._03（_04 被 PR #58 分支用过）
ROUND_S, LOCK_RETRY_S, RECONNECT_S = 5, 30, 5
BATCH, SKIP_BATCH = 200, 5000
SENDER_READY = False             # N3b 接上发送环节后删掉
FULL_SPAM_GUARD = False          # 整套防刷屏（N6）合完，N6b 改成 True；之前只有兜底群和实验台的订阅能发（§9）
# 实验台 = 站码 st-lab-01：REVIEW.md §12 和 60-lab-station.sql 都按站码定它，库里没有「实验台」标记列；站码全库唯一（99c）
LAB_STATION = "st-lab-01"
CONFIG = Path(__file__).resolve().parents[2] / "config"
_RANK = {"warning": 1, "critical": 2}   # 一般级（info）不即时发，只进 08:00 汇总（N6）


def enabled(env=os.environ) -> bool:
    return env.get("ALARM_NOTIFY", "0") == "1"


def yaml_simulated() -> set[str]:
    """库里 station.simulated 为空的站按配置判，口径同 api._station_cfg()（有测试对齐；不 import api：它会建应用和连接池）。"""
    def load(name):
        return yaml.safe_load((CONFIG / name).read_text(encoding="utf-8")) or {}
    st = load("stations.yaml")
    sim = set(st.get("simulated") or [])
    for code, f in (st.get("site_configs") or {}).items():
        (sim.add if load(f).get("data_source") == "simulated" else sim.discard)(code)
    return sim


# ---------------- 判跳过和路由（纯函数） ----------------
def skip_reason(t: dict) -> str | None:
    """不用看订阅就能定的跳过原因。"""
    if t["kind"] in ("recovered", "escalate"):
        return "before_n6"        # N6b 合入前不发恢复和升级提醒
    if t["kind"] == "assigned":
        return "no_personal"      # 只发群，不发个人
    if t["rule"].startswith("ur_"):
        return "rule_no_notify"   # 规则告警的通知动作在 R5 才有
    if t["suppressed"]:
        return "suppressed"       # 入队之后进了维护窗口
    return None


def owner_ok(ch: dict, t: dict) -> bool:
    """站现在还在不在渠道归属范围内（§6.2）。N3b 发送前要用当时的归属再判一次。"""
    if ch["owner_kind"] == "platform":
        return True
    if ch["owner_kind"] == "agent":
        return ch["agent_id"] == t["agent_id"]
    return ch["station_id"] == t["station_id"] and ch["tenant_id"] == t["tenant_id"]


def matches(sub: dict, t: dict) -> bool:
    """订阅（连同它的渠道）要不要这条告警。"""
    return (_RANK.get(t["severity"], 0) >= _RANK[sub["min_severity"]]
            and (sub["scope"] == "all" or t["station_id"] in sub["station_ids"])
            and (not t["simulated"] or sub["include_simulated"])
            and owner_ok(sub, t))


def guard_ok(sub: dict, lab_id: int | None) -> bool:
    """FULL_SPAM_GUARD = False 时放行谁：兜底群；只覆盖实验台的订阅（站点渠道就是实验台，或明确只订了实验台）。
    订「全部站」的普通群不算，哪怕这条告警来自实验台。"""
    if FULL_SPAM_GUARD or sub["is_fallback"]:
        return True
    return lab_id is not None and ((sub["owner_kind"] == "station" and sub["station_id"] == lab_id)
                                   or (sub["scope"] == "stations" and set(sub["station_ids"]) == {lab_id}))


def route(t: dict, subs: list[dict], lab_id: int | None) -> tuple[dict[int, bytes], str | None]:
    """→ ({渠道 id: url_hash}, 一个都没有时的跳过原因)。同一渠道多条订阅命中只算一次。"""
    hit = [s for s in subs if matches(s, t)]
    out = {s["channel_id"]: s["url_hash"] for s in hit if guard_ok(s, lab_id)}
    return out, None if out else ("spam_guard" if hit else "no_channel")


# ---------------- 库 ----------------
CLAIM_SQL = """
SELECT t.id, t.kind, t.alarm_id, a.rule, a.severity, a.suppressed, a.station_id, s.code, s.tenant_id, s.agent_id, s.simulated
FROM notify_task t JOIN alarm a ON a.id = t.alarm_id JOIN station s ON s.id = a.station_id
WHERE t.status = 'pending' AND t.due_at <= now()
ORDER BY t.due_at, t.id LIMIT %s FOR UPDATE OF t SKIP LOCKED"""
SUBS_SQL = """
SELECT c.id AS channel_id, c.url_hash, c.owner_kind, c.agent_id, c.tenant_id, c.station_id, c.is_fallback,
       b.scope, b.station_ids, b.min_severity, b.include_simulated
FROM notify_subscription b JOIN notify_channel c ON c.id = b.channel_id
WHERE b.enabled AND c.enabled AND c.url_hash IS NOT NULL"""


def skip_all(c) -> int:
    """开关关：到点的 pending 标掉，打开开关时不会把旧告警一次发出去。每轮一批，跳过被锁的行（下一轮再标）。"""
    return c.execute("UPDATE notify_task SET status = 'skipped', reason = 'disabled', done_at = now() WHERE id IN ("
                     "SELECT id FROM notify_task WHERE status = 'pending' AND due_at <= now() "
                     "ORDER BY due_at, id LIMIT %s FOR UPDATE SKIP LOCKED)", (SKIP_BATCH,)).rowcount


def expand(c, yaml_sim: set[str]) -> int:
    """领一批到点任务展开成投递（一个事务）。返回领了几个。
    任务 done = 已展开（recipients = 渠道数），不代表已送达；送没送到看 notify_delivery。"""
    from psycopg.rows import dict_row
    with c.transaction(), c.cursor(row_factory=dict_row) as cur:
        tasks = cur.execute(CLAIM_SQL, (BATCH,)).fetchall()
        if not tasks:
            return 0
        subs = cur.execute(SUBS_SQL).fetchall()
        lab = cur.execute("SELECT id FROM station WHERE code = %s", (LAB_STATION,)).fetchone()
        for t in tasks:
            if t["simulated"] is None:
                t["simulated"] = t["code"] in yaml_sim
            reason, chans = skip_reason(t), {}
            if reason is None:
                chans, reason = route(t, subs, lab and lab["id"])
            for cid, h in chans.items():
                cur.execute("INSERT INTO notify_delivery (task_id, alarm_id, channel_id, url_hash, kind) "
                            "VALUES (%s, %s, %s, %s, 'alarm') ON CONFLICT (task_id, channel_id) DO NOTHING",
                            (t["id"], t["alarm_id"], cid, h))
            cur.execute("UPDATE notify_task SET status = %s, reason = %s, recipients = %s, done_at = now() WHERE id = %s",
                        ("skipped" if reason else "done", reason, len(chans), t["id"]))
        return len(tasks)


def tick(c, on: bool, yaml_sim: set[str]) -> int:
    n = expand(c, yaml_sim) if on else skip_all(c)
    if n:
        log.info("notify: %s %d 个任务", "处理" if on else "开关关，标掉", n)
    return n


def run(stop, connect, on: bool) -> None:
    """线程主体：拿会话锁 → 每 5 秒一轮。一轮出错只记日志；连接断了重连、重新抢锁。stop 置位后在当前语句结束时退出。"""
    yaml_sim = yaml_simulated()
    while not stop.is_set():
        try:
            with connect() as c:
                while not c.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_NOTIFY_SEND,)).fetchone()[0]:
                    log.warning("notify: 另一个进程持有发送锁，%d 秒后再试", LOCK_RETRY_S)
                    if stop.wait(LOCK_RETRY_S):
                        return
                log.info("notify: 拿到发送锁")
                while not stop.is_set():
                    try:
                        tick(c, on, yaml_sim)
                    except Exception as e:   # noqa: BLE001
                        if c.closed:
                            raise
                        log.error("notify: 本轮失败：%s", redact(f"{type(e).__name__}: {e}"))
                    stop.wait(ROUND_S)
        except Exception as e:   # noqa: BLE001  库重启 / 网络断：不退出线程，过几秒重连
            log.error("notify: 库连接出错，%d 秒后重连：%s", RECONNECT_S, redact(f"{type(e).__name__}: {e}"))
            stop.wait(RECONNECT_S)
