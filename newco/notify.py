"""告警通知发送循环（二期第 17 段 PR-B1；方案 s17-design.md §3.1–3.3）：把 notify_task（99ze 的触发器在告警事件同一事务里入队）
按当时的授权展开成每人一条站内通知 notification。本段只有站内通道；升级 / 风暴合并 / 频率限制在 PR-B2。

线程（REVIEW 12.1 F：出错或变慢不能拖评估）：
- 独立线程 notify，在 api 的 lifespan 里和 diag_task.Worker 并排启动（DIAG_WORKER=0 时都不启动）；每 INTERVAL_S 秒一轮。
- 不写 alarm 表、不拿 LOCK_ALARM、不锁告警行（往 alarm_event / notification 插行时外键只对告警行加 KEY SHARE，
  和评估线程的普通 UPDATE 不冲突）。同一时间最多占 1 个连接（一轮借一个，轮与轮之间归还）。
- 每个任务一个事务：语句超时 STATEMENT_TIMEOUT、锁超时 LOCK_TIMEOUT → pg_try_advisory_xact_lock(LOCK_NOTIFY)（多进程只有一个在发，
  拿不到就结束本轮）→ FOR UPDATE SKIP LOCKED 取一条到点的 pending → 判 → 写状态。处理抛错：回滚，另开一个小事务记
  attempts + 1、last_error、due_at 按 30 秒 × 2^attempts 后推；满 MAX_ATTEMPTS 次标 failed。一个坏任务不挡后面的，线程不退出。

开关 ALARM_NOTIFY（缺省 0，只认 1 为开）：关着时每轮只做一件事——把到点的 pending 任务标成 skipped / disabled，不产生通知、
不写 alarm_event。所以 PR-A 上线后攒下的任务在本模块启动后就被标掉，以后打开开关不会补发旧通知。

通道：Channel 协议 + CHANNELS 表，本段只实现站内（InAppChannel：同一连接、同一事务批量 INSERT，ON CONFLICT DO NOTHING，
所以恰好一次）。以后的外发通道（企业微信 / 短信 / 邮件）要调外部接口：必须在事务外发、带超时，不能在持有任务行锁的时候发请求；
逐人逐渠道的重试另加 notify_delivery 表（任务 + 接收人 + 渠道）。

接收人只从 authz.station_users 来（按发送那一刻的授权反查；和正查的等价有库测试钉住）；一律排除 authz.READONLY_LOGINS
（demo-admin）和 authz.AI_LOGINS（AI 巡检账号）。
通知快照（title / body）只放告警标题和描述，不放任何账号登录名、代理商信息（「指派给你」不写是谁指派的）。

给以后改迁移的人（PR #57 Opus 第 2 轮建议）：99ze 的入队函数带函数级 lock_timeout = 200ms，以后任何对 notify_task 拿与 INSERT
冲突的锁的迁移（ALTER TABLE、非 CONCURRENTLY 建索引、LOCK TABLE），期间告警写入的入队会在 200ms 后放弃、只留 WARNING。
所以这类迁移要么在文件开头先 LOCK TABLE alarm IN SHARE ROW EXCLUSIVE MODE（让告警写入整体等迁移，和 99ze 同一道屏障），
要么部署后跑一次 PR #57 描述「部署注意」里的对账语句，确认没有丢任务。
"""
from __future__ import annotations

import functools
import logging
import os
import threading
from dataclasses import dataclass
from typing import Protocol

from psycopg.types.json import Jsonb

from . import authz

log = logging.getLogger("notify")

LOCK_NOTIFY = 0x6E6463_04   # 和 diag_task 的 LOCK_DIAG / LOCK_ALARM / LOCK_LIFECYCLE（_01 / _02 / _03）同一组编号
INTERVAL_S = 5              # 每轮间隔
BATCH = 200                 # 每轮最多处理的任务数
STALE_S = 3600              # 超过 1 小时才轮到的任务：告警已恢复（或本身是恢复通知）就不发了
MAX_ATTEMPTS = 5            # 处理抛错的重试次数上限，满了标 failed
RETRY_BASE_S = 30           # 重试间隔 = 30 秒 × 2^已失败次数
STATEMENT_TIMEOUT, LOCK_TIMEOUT = "5s", "2s"   # 每个事务都带（SET LOCAL）
TRIGGER_KINDS = frozenset({"triggered", "reopened", "unsuppressed"})
NOTIFIED_KINDS = ("triggered", "reopened", "unsuppressed", "escalated")   # 恢复通知发给「收到过其中一种」的人
TITLE_PREFIX = {"triggered": "", "reopened": "再次触发：", "unsuppressed": "维护结束仍在告警：", "recovered": "已恢复：",
                "assigned": "指派给你："}


def enabled_from_env() -> bool:
    v = os.environ.get("ALARM_NOTIFY", "0").strip()
    if v not in ("0", "1"):
        log.warning("ALARM_NOTIFY=%r 不是 0 / 1，按关处理", v)
    return v == "1"


# ---------------- 数据 ----------------
@dataclass(frozen=True)
class Task:
    id: int
    alarm_id: int
    station_id: int
    event_id: int | None
    kind: str
    level: int
    attempts: int
    stale: bool   # 到点已超过 STALE_S


@dataclass(frozen=True)
class Alarm:
    id: int
    station_id: int
    rule: str
    module: str
    severity: str
    title: str
    descr: str
    active: bool          # ended_at IS NULL
    acked: bool
    closed: bool
    suppressed: bool
    in_maint: bool        # 当前被生效中的维护窗口覆盖（同告警中心 IN_MAINT）
    onboarding: bool      # 站是接入中（同 api.PENDING_SQL）
    assignee_id: int | None
    notify: bool          # alarm_level.notify
    notify_roles: tuple[str, ...]


@dataclass(frozen=True)
class Event:
    actor_id: int | None
    to: int | None        # assigned 的被指派人


@dataclass(frozen=True)
class Message:
    kind: str
    level: int
    severity: str
    title: str
    body: str


CLAIM_SQL = ("SELECT id, alarm_id, station_id, event_id, kind, level, attempts, now() - due_at > make_interval(secs => %s) "
             "FROM notify_task WHERE status = 'pending' AND due_at <= now() ORDER BY due_at, id LIMIT 1 FOR UPDATE SKIP LOCKED")
DISABLE_SQL = ("UPDATE notify_task SET status = 'skipped', reason = 'disabled', done_at = now() WHERE id IN ("
               "SELECT id FROM notify_task WHERE status = 'pending' AND due_at <= now() ORDER BY due_at, id LIMIT %s "
               "FOR UPDATE SKIP LOCKED)")
DONE_SQL = "UPDATE notify_task SET status = %s, reason = %s, recipients = %s, done_at = now() WHERE id = %s"
FAIL_SQL = ("UPDATE notify_task SET attempts = attempts + 1, last_error = %(err)s, "
            "status = CASE WHEN attempts + 1 >= %(max)s THEN 'failed' ELSE status END, "
            "done_at = CASE WHEN attempts + 1 >= %(max)s THEN now() END, "
            "due_at = now() + make_interval(secs => %(base)s * power(2, attempts)) WHERE id = %(id)s AND status = 'pending'")
EVENT_SQL = "SELECT actor_id, detail->>'to' FROM alarm_event WHERE id = %s"
NOTIFIED_SQL = "SELECT DISTINCT user_id FROM notification WHERE alarm_id = %s AND kind = ANY(%s)"
READONLY_SQL = "SELECT id FROM users WHERE login = ANY(%s)"
NOTIFIED_EVENT_SQL = ("INSERT INTO alarm_event (alarm_id, station_id, kind, detail) VALUES (%s, %s, 'notified', %s)")


@functools.cache
def _alarm_sql() -> str:
    """告警行（不加锁）+ 站是否接入中 + 是否在窗口内 + 级别。和看板 / 告警中心用同一个表达式（延迟导入：api 在启动时才导入本模块）。"""
    from .api import PENDING_SQL
    from .api_admin_alarms import IN_MAINT
    return (f"SELECT a.id, a.station_id, a.rule, a.module, a.severity, a.title, a.descr, a.ended_at IS NULL, a.acked_at IS NOT NULL, "
            f"a.closed_at IS NOT NULL, a.suppressed, {IN_MAINT}, {PENDING_SQL}, a.assignee_id, coalesce(l.notify, false), "
            f"coalesce(l.notify_roles, '{{}}') FROM alarm a JOIN station s ON s.id = a.station_id "
            f"LEFT JOIN alarm_level l ON l.severity = a.severity WHERE a.id = %s")


# ---------------- 判定（纯逻辑，tests/test_notify.py） ----------------
def judge(kind: str, a: Alarm, ev: Event | None, stale: bool) -> str | None:
    """开关已开时的跳过原因（方案 §3.3 第 2–5 行，按顺序，命中即返回）；None = 继续算接收人。"""
    if stale and (not a.active or kind == "recovered"):
        return "stale"
    if kind in TRIGGER_KINDS:
        for hit, reason in ((a.closed, "closed"), (a.acked, "acked"), (a.suppressed or a.in_maint, "maintenance"),
                            (not a.notify, "level_off"), (a.onboarding, "onboarding")):
            if hit:
                return reason
    elif kind == "recovered":
        if a.active:
            return "reopened"
    elif kind == "assigned":
        if ev is None or ev.to is None or a.assignee_id != ev.to or ev.to == ev.actor_id:
            return "no_recipient"
    else:   # escalate：PR-B2
        return "unsupported"
    return None


def pick(kind: str, a: Alarm, ev: Event | None, users: dict[int, frozenset[str]], readonly: set[int],
         notified: set[int]) -> list[int]:
    """接收人（方案 §3.3「接收人」）。users = authz.station_users(该站)；notified = 收到过这条告警触发类通知的人。
    触发类：持有级别 notify_roles 里任一角色的人；平台规则（module = platform）再加平台管理员（模块规则平台管理员不收）。
    恢复：收到过通知、现在仍看得到该站的人。指派：被指派人（现在仍看得到该站）。一律去掉 readonly（只读账号 + AI 巡检账号）。"""
    if kind in TRIGGER_KINDS:
        roles = set(a.notify_roles)
        out = {u for u, rs in users.items() if rs & roles or (a.module == "platform" and "platform_admin" in rs)}
    elif kind == "recovered":
        out = notified & users.keys()
    elif kind == "assigned" and ev is not None and ev.to is not None:
        out = {ev.to} & users.keys()
    else:
        out = set()
    return sorted(out - readonly)


def message(kind: str, a: Alarm, level: int = 0) -> Message:
    """通知快照：只有告警标题和描述（不带登录名、代理商信息）。"""
    title = (TITLE_PREFIX.get(kind, "") + (a.title or a.rule))[:200]
    return Message(kind=kind, level=level, severity=a.severity, title=title, body=(a.descr or "")[:500])


# ---------------- 通道 ----------------
class Channel(Protocol):
    name: str

    def deliver(self, c, task: Task, alarm: Alarm, users: list[int], msg: Message) -> int:
        """把 msg 发给 users，返回送达人数。站内通道在任务的事务里写库；外发通道见模块说明（事务外发、带超时）。"""
        ...


class InAppChannel:
    name = "inapp"

    def deliver(self, c, task: Task, alarm: Alarm, users: list[int], msg: Message) -> int:
        c.execute("INSERT INTO notification (user_id, task_id, alarm_id, station_id, kind, level, severity, title, body) "
                  "SELECT u, %s, %s, %s, %s, %s, %s, %s, %s FROM unnest(%s::bigint[]) AS u "
                  "ON CONFLICT (task_id, user_id) WHERE task_id IS NOT NULL DO NOTHING",
                  (task.id, alarm.id, alarm.station_id, msg.kind, msg.level, msg.severity, msg.title, msg.body, users))
        return len(users)   # 同一任务重跑时已有的行不重复写，人数仍按应收的算


CHANNELS: dict[str, Channel] = {"inapp": InAppChannel()}


# ---------------- 线程 ----------------
class Notifier:
    def __init__(self, pool, enabled: bool | None = None):
        self.pool = pool
        self.enabled = enabled_from_env() if enabled is None else enabled
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="notify", daemon=True)

    def start(self):
        log.info("notify 线程启动：ALARM_NOTIFY=%s（%s）", int(self.enabled),
                 "发送站内通知" if self.enabled else "只把到点任务标成 skipped / disabled")
        self.thread.start()

    def shutdown(self):
        self.stop.set()
        self.thread.join(timeout=5)

    def run(self):
        while not self.stop.is_set():
            try:
                self.run_once()
            except Exception:  # noqa: BLE001  后台线程不能退出，也不能把 api 带崩
                log.exception("notify round failed")
            self.stop.wait(INTERVAL_S)

    @staticmethod
    def _begin(c) -> bool:
        """事务开头：语句超时、锁超时，再试拿发送锁（事务结束自动释放）。"""
        return c.execute("SELECT set_config('statement_timeout', %s, true), set_config('lock_timeout', %s, true), "
                         "pg_try_advisory_xact_lock(%s)", (STATEMENT_TIMEOUT, LOCK_TIMEOUT, LOCK_NOTIFY)).fetchone()[2]

    def run_once(self) -> int:
        """一轮：返回处理（含标跳过）的任务数。整轮只借一个连接。"""
        with self.pool.connection() as c:
            if not self.enabled:
                with c.transaction():
                    if not self._begin(c):
                        return 0
                    n = c.execute(DISABLE_SQL, (BATCH,)).rowcount
                if n:
                    log.info("notify: ALARM_NOTIFY 关着，%d 个任务标成 skipped / disabled", n)
                return n
            n = 0
            while n < BATCH and not self.stop.is_set() and self._one(c):   # 停机时做完手上这个就不再取新的
                n += 1
            return n

    def _one(self, c) -> bool:
        """取一个到点任务处理；没有任务或拿不到发送锁 → False（结束本轮）。"""
        t = None
        try:
            with c.transaction():
                if not self._begin(c):
                    return False
                row = c.execute(CLAIM_SQL, (STALE_S,)).fetchone()
                if row is None:
                    return False
                t = Task(*row)
                status, reason, n = self.handle(c, t)
                c.execute(DONE_SQL, (status, reason, n, t.id))
            return True
        except Exception as e:  # noqa: BLE001
            if t is None:
                raise
            log.exception("notify task %s (%s, alarm %s) failed", t.id, t.kind, t.alarm_id)
            with c.transaction():
                c.execute("SELECT set_config('statement_timeout', %s, true), set_config('lock_timeout', %s, true)",
                          (STATEMENT_TIMEOUT, LOCK_TIMEOUT))
                c.execute(FAIL_SQL, {"err": f"{type(e).__name__}: {e}"[:300], "max": MAX_ATTEMPTS, "base": RETRY_BASE_S,
                                     "id": t.id})
            return True

    def handle(self, c, t: Task) -> tuple[str, str | None, int | None]:
        """判一个任务 → (status, reason, recipients)。在任务的事务里；只读 alarm，写 notification 和一条 notified 事件。"""
        r = c.execute(_alarm_sql(), (t.alarm_id,)).fetchone()
        a = Alarm(*r[:15], notify_roles=tuple(r[15]))
        ev = None
        if t.event_id is not None:
            e = c.execute(EVENT_SQL, (t.event_id,)).fetchone()
            ev = e and Event(actor_id=e[0], to=int(e[1]) if e[1] is not None else None)
        reason = judge(t.kind, a, ev, t.stale)
        if reason:
            return "skipped", reason, None
        # 只读账号（demo-admin）、AI 巡检账号不收
        readonly = {x[0] for x in c.execute(READONLY_SQL, (sorted(authz.READONLY_LOGINS | authz.AI_LOGINS),))}
        notified = ({x[0] for x in c.execute(NOTIFIED_SQL, (a.id, list(NOTIFIED_KINDS)))} if t.kind == "recovered" else set())
        users = pick(t.kind, a, ev, authz.station_users(c, a.station_id), readonly, notified)
        if not users:
            return "skipped", "no_recipient", None
        ch = CHANNELS["inapp"]
        n = ch.deliver(c, t, a, users, message(t.kind, a, t.level))
        c.execute(NOTIFIED_EVENT_SQL, (a.id, a.station_id, Jsonb({"kind": t.kind, "channel": ch.name, "recipients": n})))
        return "done", None, n
