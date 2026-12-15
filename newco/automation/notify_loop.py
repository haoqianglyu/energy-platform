"""通知循环（自动化 A 期 N3，docs/platform-plan/自动化A期-提醒类.md §6.2、§6.4、§6.6）。

每轮：领到点的 notify_task → 判跳过 → 按订阅路由 → 展开成 notify_delivery（每渠道一行，queued）；
再一条一条发：短事务领一条（发送前重判）→ 事务外发 HTTP → 短事务记结果。
最终结果之后：连续 5 次失败停用渠道（审计 + 兜底群系统消息）、严重级没送达告诉兜底群、测试成功写 verified_at；进程内每天清一次 90 天前的投递。

- 开关关（ALARM_NOTIFY 不是 1）：把到点的 pending 和没发出去的投递标 skipped / disabled，不展开、不外发。
- 发 HTTP 中途进程死掉：租约过期后重发，对方可能多收到一次（不做两阶段）；领取时就计次，最多发 4 次。
- 单副本靠会话锁 LOCK_NOTIFY_SEND；锁和干活用同一条连接，连接断了锁也没了，不会两个进程同时写。
- 时间一律用库的 now()。一轮展开是一个短事务：任务状态和投递行一起提交，(task_id, channel_id) 唯一键保证重跑不重复。
"""
from __future__ import annotations

import json
import logging
import os
import time
from contextlib import contextmanager
from pathlib import Path

import yaml

from .. import notify_wire
from ..alarm_kinds import is_event
from ..alarm_names import RULE_NAME
from ..notify_wire import Outcome, redact

log = logging.getLogger("automation.notify")
LOCK_NOTIFY_SEND = 0x6E6463_05   # 接 diag_task 的 _01.._03（_04 被 PR #58 分支用过）
ROUND_S, LOCK_RETRY_S, RECONNECT_S = 5, 30, 5
BATCH, SKIP_BATCH = 200, 5000
# 清理每批条数，每轮一批。别调大：merged_into 外键没有索引，每删一行都要全表扫一次，批大了会超过 5 秒的语句时限（N6a 迁移补部分索引）
PURGE_BATCH = 100
MAX_FAIL_STREAK = 5              # 连续几条投递最终失败就停用渠道
# 整套防刷屏（N6）合完，N6b 改成 True；之前只有兜底群和实验台的订阅能发（§9）。
# 改 True 之前必做：授 newco_auto SELECT (id, status) ON agent，发送前判服务商没被停用（停用只改 agent.status，站仍归它，群照样会收到）
FULL_SPAM_GUARD = False
LEASE_S, SEND_ROUND_S = 60, 30   # 租约要大于一次发送的总时长（10 秒）；一轮最多发 30 秒，再回去展开新任务
RETRY_S = (10, 60, 300)          # 失败后隔多久再发；首发 + 3 次重试 = 最多 4 次
RATE_PER_MIN = 15                # 每个机器人（url_hash）60 秒内最多发几条（官方上限 20）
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
    if t["stale"] and not (t["severity"] == "critical" and not t["ended"]):
        return "stale"            # 任务入队超过 30 分钟（服务停过、限频排太久）不再即时发；严重级还没恢复的，晚了也发
    if t["ended"] and not is_event(t["rule"]):
        return "ended"            # 还没发就恢复了；一次性事件开出时就带 ended_at，不算恢复
    return None


def owner_ok(ch: dict, t: dict) -> bool:
    """站现在还在不在渠道归属范围内（§6.2）。展开和发送前各判一次。"""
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
TASK_SQL = """
SELECT t.id, t.kind, t.alarm_id, t.created_at < now() - interval '30 minutes' AS stale, a.ended_at IS NOT NULL AS ended,
       a.rule, a.subject, a.severity, a.suppressed, a.title, a.descr, a.value, a.threshold, a.started_at,
       a.station_id, s.code, s.name AS station, s.tenant_id, s.agent_id, s.simulated,
       (SELECT name FROM device WHERE id = a.device_id) AS device
FROM notify_task t JOIN alarm a ON a.id = t.alarm_id JOIN station s ON s.id = a.station_id """
CLAIM_SQL = TASK_SQL + """
WHERE t.status = 'pending' AND t.due_at <= now()
ORDER BY t.due_at, t.id LIMIT %s FOR UPDATE OF t SKIP LOCKED"""
SUBS_SQL = """
SELECT c.id AS channel_id, c.url_hash, c.owner_kind, c.agent_id, c.tenant_id, c.station_id, c.is_fallback,
       b.scope, b.station_ids, b.min_severity, b.include_simulated
FROM notify_subscription b JOIN notify_channel c ON c.id = b.channel_id
WHERE b.enabled AND c.enabled AND c.url_hash IS NOT NULL"""


SEND_SQL = """
SELECT d.id, d.task_id, d.alarm_id, d.channel_id, d.url_hash, d.kind, d.attempts, d.status = 'sending' AS expired,
       d.created_at < now() - interval '30 minutes' AS stale, c.url_hash IS DISTINCT FROM d.url_hash AS url_changed,
       c.enabled, c.kind AS wire, c.name, c.url_enc, c.secret_enc, c.mention_mobiles, now() AS now,
       d.body, c.is_fallback, c.agent_id, c.tenant_id, c.station_id
FROM notify_delivery d JOIN notify_channel c ON c.id = d.channel_id
WHERE d.kind IN ('alarm', 'test', 'system') AND (d.status = 'queued' AND d.due_at <= now() OR d.status = 'sending' AND d.lease_until <= now())
ORDER BY d.kind <> 'test', d.due_at, d.id LIMIT 1 FOR UPDATE OF d SKIP LOCKED"""
DEDUP_SQL = """
SELECT 1 FROM notify_delivery d JOIN alarm a ON a.id = d.alarm_id
WHERE d.url_hash = %s AND d.kind = 'alarm' AND d.status = 'sent' AND d.sent_at > now() - interval '30 minutes'
  AND a.station_id = %s AND a.rule = %s AND a.subject = %s LIMIT 1"""
# 这个机器人要等到什么时候：对方报过限频还没到点的，或近 60 秒已发满（等最早那条滑出窗口）；都没有 = NULL
WAIT_SQL = """
SELECT greatest(
    (SELECT max(due_at) FROM notify_delivery
     WHERE url_hash = %(h)s AND status = 'queued' AND reason = 'rate_limited' AND due_at > now()),
    (SELECT sent_at + interval '60 seconds' FROM notify_delivery
     WHERE url_hash = %(h)s AND status = 'sent' AND sent_at > now() - interval '60 seconds'
     ORDER BY sent_at DESC OFFSET %(n)s LIMIT 1))"""


def skip_all(c) -> int:
    """开关关：到点的 pending 和没发出去的投递（在途的等租约过期）标掉，打开开关时不会把旧告警一次发出去。
    每轮各一批，跳过被锁的行（下一轮再标）。子查询要包成 ARRAY(…)：写成 IN (…) 时有的执行计划会重复跑它，LIMIT 就不作数。"""
    n = c.execute("UPDATE notify_delivery SET status = 'skipped', reason = 'disabled', lease_until = NULL WHERE id = ANY(ARRAY("
                  "SELECT id FROM notify_delivery WHERE status IN ('queued', 'held') OR status = 'sending' AND lease_until <= now() "
                  "ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED))", (SKIP_BATCH,)).rowcount
    return n + c.execute("UPDATE notify_task SET status = 'skipped', reason = 'disabled', done_at = now() WHERE id = ANY(ARRAY("
                     "SELECT id FROM notify_task WHERE status = 'pending' AND due_at <= now() "
                     "ORDER BY due_at, id LIMIT %s FOR UPDATE SKIP LOCKED))", (SKIP_BATCH,)).rowcount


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


# ---------------- 发送（§6.6） ----------------
def recheck(cur, d: dict, yaml_sim: set[str]) -> str | None:
    """发送前用当时的数据重判一遍；返回跳过原因。告警投递要用的任务 / 告警数据放进 d["task"]。"""
    if d["url_changed"]:
        return "url_changed"
    if d["kind"] == "test":   # 没测通的渠道本来就没启用，不看 enabled；归属者有外键，删不掉
        return "stale" if d["stale"] else None
    if not d["enabled"]:
        return "channel_disabled"
    if d["kind"] == "system":   # 排队期间兜底群换了别的渠道：平台的系统消息不再发到这里
        return None if d["is_fallback"] else "not_fallback"
    t = d["task"] = cur.execute(TASK_SQL + "WHERE t.id = %s", (d["task_id"],)).fetchone()
    if t is None:
        return "task_gone"
    if t["simulated"] is None:
        t["simulated"] = t["code"] in yaml_sim
    if reason := skip_reason(t):
        return reason
    lab = cur.execute("SELECT id FROM station WHERE code = %s", (LAB_STATION,)).fetchone()
    subs = cur.execute(SUBS_SQL + " AND c.id = %s", (d["channel_id"],)).fetchall()
    if reason := route(t, subs, lab and lab["id"])[1]:
        return reason
    sent = cur.execute(DEDUP_SQL, (d["url_hash"], t["station_id"], t["rule"], t["subject"])).fetchone()
    return "dedup" if sent else None


def defer(c, url_hash: bytes, until, reason: str = "rate_limited") -> None:
    """这个机器人排队中的投递一起顺延到 until（不计次），其他机器人照发。在途的不动：租约过期的由 claim 按次数处理。"""
    c.execute("UPDATE notify_delivery SET reason = %s, due_at = %s WHERE url_hash = %s AND due_at < %s AND status = 'queued'",
              (reason, until, url_hash, until))


@contextmanager
def aside(c, d: dict, what: str):
    """记结果时顺带写的东西，单独一个 savepoint：写不进去（例如告警行、渠道行被锁住）只记日志，
    不能把「已发出」一起回滚，否则会重发。"""
    import psycopg
    try:
        with c.transaction():
            yield
    except psycopg.Error as e:
        log.error("notify: 投递 %d 的%s没写进去：%s", d["id"], what, redact(f"{type(e).__name__}: {e}"))


def system_message(c, d: dict, title: str, fields: list, hint: str = "") -> None:
    """给兜底群排一条系统消息。d 是引起它的投递：兜底群自己出的事不再发（防循环），没有可用的兜底群也只记日志。
    不挂 alarm_id：它不算「这条告警发过」，也不进告警时间线。"""
    if not d["is_fallback"] and c.execute(
            "INSERT INTO notify_delivery (channel_id, url_hash, kind, body) SELECT id, url_hash, 'system', %s FROM notify_channel "
            "WHERE is_fallback AND enabled", (notify_wire.render_system(title, fields, d["now"], hint),)).rowcount:
        return
    log.error("notify: %s（渠道 %d，投递 %d），%s，没有发系统消息", title, d["channel_id"], d["id"],
              "这就是兜底群" if d["is_fallback"] else "没有可用的兜底群")


# 渠道还是领取时的那个机器人：在途时换了地址或密钥，旧机器人的结果不能算到新的头上
SAME_BOT = (" WHERE id = %(channel_id)s AND (url_enc, url_hash, secret_enc) IS NOT DISTINCT FROM "
            "(%(url_enc)s::bytea, %(url_hash)s::bytea, %(secret_enc)s::bytea)")


def count_failure(c, d: dict) -> None:
    """连续失败加 1，满了就停用。只数启用中的渠道：并发的另一条等到行锁后看到已停用，不会再停一次。
    重新启用时由接口把 fail_streak 清零（N4）。"""
    row = c.execute(
        "UPDATE notify_channel SET fail_streak = fail_streak + 1, enabled = fail_streak + 1 < %(max)s, "
        "disabled_reason = CASE WHEN fail_streak + 1 < %(max)s THEN disabled_reason ELSE %(why)s END, "
        "rev = rev + (fail_streak + 1 >= %(max)s)::int, updated_at = CASE WHEN fail_streak + 1 < %(max)s THEN updated_at ELSE now() END"
        + SAME_BOT + " AND enabled RETURNING enabled, fail_streak",
        {**d, "max": MAX_FAIL_STREAK, "why": f"连续 {MAX_FAIL_STREAK} 次发送失败，自动停用"}).fetchone()
    if row and not row[0]:
        auto_disabled(c, d, row[1])


def auto_disabled(c, d: dict, streak: int) -> None:
    """停用之后的审计和系统消息，和停用同一个事务。"""
    c.execute("INSERT INTO audit_log (action, target_type, target_id, agent_id, station_id, tenant_id, detail) VALUES "
              "('notify.channel_auto_disable', 'notify_channel', %s, coalesce(%s, (SELECT agent_id FROM station WHERE id = %s)), %s, %s, %s::jsonb)",
              (str(d["channel_id"]), d["agent_id"], d["station_id"], d["station_id"], d["tenant_id"],
               json.dumps({"name": notify_wire.redact_free(d["name"]), "fail_streak": streak, "delivery_id": d["id"]}, ensure_ascii=False)))
    left = c.execute("SELECT count(*) FROM notify_delivery WHERE channel_id = %s AND kind = 'alarm' "
                     "AND status IN ('queued', 'held', 'sending')", (d["channel_id"],)).fetchone()[0]   # 引起停用的这条已记成 failed
    system_message(c, d, "通知渠道已自动停用", [("渠道", d["name"]), ("原因", f"连续 {streak} 次发送失败")],
                   (f"还有 {left} 条待发告警不会再发到这个群。\n" if left else "") + "请检查群机器人，发送测试成功后再启用。")


def undelivered(c, d: dict) -> None:
    """告警通知最终没送达：严重级的告诉兜底群。"""
    a = c.execute("SELECT s.name, a.rule, a.title FROM alarm a JOIN station s ON s.id = a.station_id "
                  "WHERE a.id = %s AND a.severity = 'critical'", (d["alarm_id"],)).fetchone()
    if a:
        system_message(c, d, "严重告警通知未送达", [("渠道", d["name"]), ("站点", a[0]), ("规则", RULE_NAME.get(a[1], a[2])),
                                           ("告警编号", d["alarm_id"])], "请到管理平台查看这条告警。")


def settle(c, d: dict, status: str, counts: bool) -> None:
    """投递有了最终结果（sent / failed）之后的事，和记结果同一个事务。counts = 这次失败算不算渠道的连续失败。"""
    if d["kind"] == "test":   # 测试消息不动连续失败次数
        if status == "sent":
            with aside(c, d, "测通时间"):
                c.execute("UPDATE notify_channel SET verified_at = now()" + SAME_BOT, d)
        return
    with aside(c, d, "时间线"):   # 不写渠道名：客户侧看得到时间线。系统消息没有 alarm_id，不会写
        c.execute("INSERT INTO alarm_event (alarm_id, station_id, kind, detail) SELECT id, station_id, 'notified', %s::jsonb "
                  "FROM alarm WHERE id = %s",
                  (json.dumps({"status": status, "delivery_id": d["id"], "channel_id": d["channel_id"]}), d["alarm_id"]))
    with aside(c, d, "连续失败次数"):
        if status == "sent":
            c.execute("UPDATE notify_channel SET fail_streak = 0" + SAME_BOT + " AND fail_streak > 0", d)
        elif counts:
            count_failure(c, d)
    if status == "failed":
        with aside(c, d, "未送达提醒"):
            if d["kind"] == "system":
                log.error("notify: 系统消息（投递 %d）没送达兜底群", d["id"])
            else:
                undelivered(c, d)


def claim(c, yaml_sim: set[str]) -> dict | None:
    """领一条到点的投递（一个短事务，测试消息优先；租约过期的也算到点）。
    None = 没有到点的；{} = 这条不用发（跳过 / 顺延 / 次数用完），接着领；否则已置 sending，要发。"""
    from psycopg.rows import dict_row
    with c.transaction(), c.cursor(row_factory=dict_row) as cur:
        d = cur.execute(SEND_SQL).fetchone()
        if d is None:
            return None
        end = "UPDATE notify_delivery SET status = %s, reason = %s, lease_until = NULL WHERE id = %s"
        if d["expired"] and d["attempts"] > len(RETRY_S):
            cur.execute(end, ("failed", "lease_expired", d["id"]))
            settle(c, d, "failed", counts=False)   # 结果没记上是本机的事，不算渠道的
            log.error("notify: 投递 %d 每次都没记上结果，不再重发", d["id"])
            return {}
        if reason := recheck(cur, d, yaml_sim):
            cur.execute(end, ("skipped", reason, d["id"]))
            if d["kind"] == "system":
                log.error("notify: 系统消息（投递 %d）没发：%s", d["id"], reason)
            return {}
        if until := cur.execute(WAIT_SQL, {"h": d["url_hash"], "n": RATE_PER_MIN - 1}).fetchone()["greatest"]:
            cur.execute("UPDATE notify_delivery SET status = 'queued', lease_until = NULL WHERE id = %s", (d["id"],))
            defer(cur, d["url_hash"], until)
            return {}
        d.update(cur.execute("UPDATE notify_delivery SET status = 'sending', reason = NULL, attempts = attempts + 1, "
                             "lease_until = now() + make_interval(secs => %s) WHERE id = %s RETURNING attempts, lease_until",
                             (LEASE_S, d["id"])).fetchone())
        return d


def deliver(d: dict, sk, domain: str) -> tuple[str | None, Outcome]:
    """事务外：解密 → 生成正文 → 发。→ (正文, 结果)。任何异常都变成一次失败，不让一条坏投递堵住队列。"""
    url = secret = body = None
    try:
        url = notify_wire.open_sealed(sk, d["url_enc"], purpose="url")
        secret = notify_wire.open_sealed(sk, d["secret_enc"], purpose="secret") if d["secret_enc"] else None
        mobiles = ()
        if d["kind"] == "test":
            body = notify_wire.render_test(d["name"], d["now"])
        elif d["kind"] == "system":
            body = d["body"]   # 排队时本服务自己生成的
        else:
            t = d["task"]
            num = lambda v: None if v is None else round(v, 2)   # noqa: E731
            body = notify_wire.render({
                "kind": "alarm", "alarm_id": t["alarm_id"], "severity": t["severity"], "station": t["station"], "device": t["device"],
                "rule": RULE_NAME.get(t["rule"], t["title"]), "value": num(t["value"]), "threshold": num(t["threshold"]),
                "at": t["started_at"], "description": t["descr"]}, domain)
            if t["severity"] == "critical":
                mobiles = d["mention_mobiles"]
        return body, notify_wire.send(d["wire"], url, notify_wire.build_payload(d["wire"], body, mobiles), secret=secret,
                                      now_ms=int(d["now"].timestamp() * 1000))
    except Exception as e:   # noqa: BLE001
        return body, Outcome("failed", not isinstance(e, notify_wire.WireError), None, None,
                             redact(f"{type(e).__name__}: {e}", url, secret, url and url.split("=", 1)[-1]), local=True)


def record(c, d: dict, body: str | None, o: Outcome) -> bool:
    """记结果（一个短事务）。只在「还是我领的这一次」时写：租约过期被重新领走后，晚到的结果不覆盖。"""
    n, wait = d["attempts"], 0
    if o.status == "sent":
        status, reason = "sent", None
    elif o.status == "rate_limited":   # 限频不计次；钉钉官方限流 10 分钟
        status, reason, n, wait = "queued", "rate_limited", n - 1, 600 if o.errcode == 410100 else 60
    elif o.retryable and n <= len(RETRY_S):
        status, reason, wait = "queued", "retry", RETRY_S[n - 1]
    else:
        status, reason = "failed", "send_failed"
    errcode = o.errcode if o.errcode is not None and abs(o.errcode) < 2**31 else None   # 列是 int4；原值在 error 里
    with c.transaction():
        row = c.execute(
            "UPDATE notify_delivery SET status = %s, reason = %s, attempts = %s, lease_until = NULL, http_status = %s, errcode = %s, "
            "error = %s, body = %s, due_at = CASE WHEN %s > 0 THEN now() + make_interval(secs => %s) ELSE due_at END, "
            "sent_at = CASE WHEN %s THEN now() END WHERE id = %s AND status = 'sending' AND attempts = %s AND lease_until = %s "
            "RETURNING due_at, now() + make_interval(secs => %s)",
            (status, reason, n, o.http_status, errcode, redact(o.error) or None, body, wait, wait, status == "sent",
             d["id"], d["attempts"], d["lease_until"], RETRY_S[0])).fetchone()
        if row is None:
            log.warning("notify: 投递 %d 的结果（%s）来晚了，不记", d["id"], o.status)
            return False
        if o.status == "rate_limited":
            defer(c, d["url_hash"], row[0])
        elif o.status == "failed" and o.retryable and (o.local or o.http_status is None):
            defer(c, d["url_hash"], row[1], "bot_unreachable")   # 连不上的机器人每条要占几秒：让别的机器人先发
        if status in ("sent", "failed"):
            # 没拿到 HTTP 响应的不计入连续失败：地址只可能是两个官方域名，连不上说明不了是哪个机器人的问题，
            # 多半是本机出口断了——计了会把所有渠道连兜底群一起停掉
            settle(c, d, status, counts=not o.local and o.http_status is not None)
    log.log(logging.INFO if status == "sent" else logging.WARNING, "notify: 投递 %d 第 %d 次：%s %s", d["id"], d["attempts"],
            o.status, redact(o.error))
    return True


def send_due(c, stop, sk, domain: str, yaml_sim: set[str]) -> int:
    """串行发到点的投递，每条之间看停止信号；最多 SEND_ROUND_S 秒，剩下的下一轮接着发。返回发了几次。"""
    n, end = 0, time.monotonic() + SEND_ROUND_S
    while not stop.is_set() and time.monotonic() < end and (d := claim(c, yaml_sim)) is not None:
        if d:
            record(c, d, *deliver(d, sk, domain))
            n += 1
    return n


def purge_daily(c, last):
    """进程内每天（库的日期）清一次 90 天前的投递，每次调用删一批；删完返回今天，没删完返回 last（下一轮接着删）。
    只为减负载，不持久化：重启会再跑一次，重复执行无害。跳过被锁的行，下次再删。notify_task 不删。
    只删有了结果的；告警没恢复或恢复不满 90 天的留着：恢复通知和升级提醒（N6）要靠它判断「发过」。"""
    today = c.execute("SELECT now()::date").fetchone()[0]
    if today == last:
        return last
    n = c.execute("DELETE FROM notify_delivery WHERE id = ANY(ARRAY(SELECT d.id FROM notify_delivery d "
                  "WHERE d.status IN ('sent', 'failed', 'skipped', 'merged') AND coalesce(d.sent_at, d.created_at) < now() - interval '90 days' "
                  "AND (d.alarm_id IS NULL OR EXISTS (SELECT 1 FROM alarm a WHERE a.id = d.alarm_id AND a.ended_at < now() - interval '90 days')) "
                  "ORDER BY d.id LIMIT %s FOR UPDATE OF d SKIP LOCKED))", (PURGE_BATCH,)).rowcount
    if n:
        log.info("notify: 清理 90 天前的投递 %d 条", n)
    return today if n < PURGE_BATCH else last


def tick(c, on: bool, yaml_sim: set[str], stop=None, sk=None, domain: str = "") -> int:
    n = expand(c, yaml_sim) if on else skip_all(c)
    if n:
        log.info("notify: %s %d 个", "处理任务" if on else "开关关，标掉任务和投递", n)
    if on and sk is not None:
        send_due(c, stop, sk, domain, yaml_sim)
    return n


def run(stop, connect, on: bool, sk=None, domain: str = "") -> None:
    """线程主体：拿会话锁 → 每 5 秒一轮。一轮出错只记日志；连接断了重连、重新抢锁。stop 置位后在当前语句结束时退出。"""
    yaml_sim, purged = yaml_simulated(), None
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
                        tick(c, on, yaml_sim, stop, sk, domain)
                        purged = purge_daily(c, purged)
                    except Exception as e:   # noqa: BLE001
                        if c.closed:
                            raise
                        log.error("notify: 本轮失败：%s", redact(f"{type(e).__name__}: {e}"))
                    stop.wait(ROUND_S)
        except Exception as e:   # noqa: BLE001  库重启 / 网络断：不退出线程，过几秒重连
            log.error("notify: 库连接出错，%d 秒后重连：%s", RECONNECT_S, redact(f"{type(e).__name__}: {e}"))
            stop.wait(RECONNECT_S)
