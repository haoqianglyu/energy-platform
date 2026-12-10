"""告警生命周期（二期第 16 段，设备与告警管理计划 §5.3 / §5.6）。纯函数，收连接，不自己开事务。

状态列的跳变（触发 / 恢复 / 重开 / 确认 / 关闭 / 屏蔽 / 解除屏蔽）由 99zc 的触发器写 alarm_event；
提示级恢复自动关闭、repeat_count、suppressed、device_id 也在触发器里。这里只放后台任务（diag_task.Worker.run_lifecycle
每 60 秒一轮）：
- archive_expired：恢复超过 ALARM_ARCHIVE_DAYS 天（缺省 7，0 = 不归档）仍未关闭的 → 关闭，原因 expired；
  一次性事件（alarm_kinds.EVENT_RULES）未确认的跳过，等人确认
- unsuppress_expired：维护窗口到期（或提前结束）后仍在触发的被屏蔽告警 → suppressed = false（触发器写 unsuppressed）

以及处置函数（PR-B，看板确认和管理平台告警中心共用）：ack / assign / add_note / close，和维护窗口的时长上限 MAINT_MAX_S。
规矩：状态列（acked_at / closed_at）的跳变由触发器记事件，这里不重复写；指派、备注没有状态跳变可判操作人，在同一事务里显式记。
调用方负责：事务、权限、先 SELECT … FOR UPDATE 锁行再判状态（和 apply_alarms 的重开互斥）、审计。
"""
from __future__ import annotations

import logging
import os

from psycopg.types.json import Jsonb

from .alarm_kinds import unacked_event_sql

log = logging.getLogger("diag")
ARCHIVE_DAYS_DEFAULT = 7
ARCHIVE_BATCH = 500   # 每轮最多关这么多行；SKIP LOCKED 不和关闭接口互等
_warned: set = set()   # 无效值只警告一次

ARCHIVE_SQL = ("UPDATE alarm SET closed_at = now(), close_reason = 'expired' "
               "WHERE id IN (SELECT id FROM alarm WHERE closed_at IS NULL AND ended_at IS NOT NULL "
               "AND ended_at < now() - make_interval(days => %s) "
               f"AND NOT {unacked_event_sql('')} "   # 事件类（gateway_new_ip）未确认的不归档；确认后照常按 ended_at 起算
               "ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED)")

# 口径：suppressed = 触发时在窗口内。窗口内已恢复的保持 suppressed（不计入统计）；只有仍在触发、已没有生效窗口覆盖的才解除
UNSUPPRESS_SQL = ("UPDATE alarm SET suppressed = false "   # 不动 updated_at（口径 = 最近一次评估）
                  "WHERE id IN (SELECT a.id FROM alarm a WHERE a.suppressed AND a.ended_at IS NULL "
                  "AND (%(sid)s::bigint IS NULL OR a.station_id = %(sid)s) AND NOT EXISTS ("
                  "SELECT 1 FROM maintenance_window w WHERE w.station_id = a.station_id "
                  "AND (w.device_id IS NULL OR w.device_id = a.device_id) AND w.starts_at <= now() AND now() < w.ends_at) "
                  "ORDER BY a.id FOR UPDATE SKIP LOCKED)")


def archive_days(env: dict | None = None) -> int:
    """ALARM_ARCHIVE_DAYS：缺省 7；0 = 不归档；写错（非整数 / 负数）按 0（不归档）并记一次日志，不让后台任务出错。"""
    raw = (os.environ if env is None else env).get("ALARM_ARCHIVE_DAYS", "")
    if str(raw).strip() == "":
        return ARCHIVE_DAYS_DEFAULT
    try:
        n = int(str(raw).strip())
    except ValueError:
        n = -1
    if n < 0:   # 它是回滚开关：写成 off / false / 负数等无效值时按「不归档」，宁可不关也不误关（Opus #54 建议 2）
        if raw not in _warned:
            _warned.add(raw)
            log.warning("ALARM_ARCHIVE_DAYS=%r 无效，按 0（不归档）", raw)
        return 0
    return n


def archive_expired(c, days: int) -> int:
    """恢复超过 days 天仍未关闭的告警关成 expired（每次最多 ARCHIVE_BATCH 行）。days <= 0 不做。返回关闭的行数。"""
    if days <= 0:
        return 0
    return c.execute(ARCHIVE_SQL, (int(days), ARCHIVE_BATCH)).rowcount


def unsuppress_expired(c, station_id: int | None = None) -> int:
    """仍在触发、已没有生效窗口覆盖的被屏蔽告警 → suppressed = false。返回解除的行数。
    station_id：只处理该站（提前结束窗口时用）；None = 全部（60 秒任务）。"""
    return c.execute(UNSUPPRESS_SQL, {"sid": station_id}).rowcount


# ---------- 处置（PR-B） ----------
CLOSE_REASONS = ("fixed", "threshold", "false_alarm", "commissioning", "other")   # 人工五种；auto_recovered / expired / legacy 只由系统写
NOTE_MAX = 1000
HOUR = 3600
# 维护窗口时长上限（计划 §5.6 / §5.8）：按本人在该站对 maintenance 有写权限的角色里最高的一个
MAINT_MAX_S = {"platform_admin": 30 * 24 * HOUR, "agent_admin": 7 * 24 * HOUR, "tenant_admin": 7 * 24 * HOUR,
               "site_manager": 7 * 24 * HOUR, "operator": 24 * HOUR}


def max_window_s(roles) -> int | None:
    """该站上的角色集合 → 窗口时长上限（秒）；没有可开窗口的角色 → None。取最大值（= ROLE_ORDER 里最高的角色）。"""
    got = [MAINT_MAX_S[r] for r in roles or () if r in MAINT_MAX_S]
    return max(got) if got else None


ACK_SQL = ("UPDATE alarm SET acked_by = CASE WHEN acked_at IS NULL THEN %s ELSE acked_by END, "
           "acked_by_id = CASE WHEN acked_at IS NULL THEN %s ELSE acked_by_id END, "
           "acked_at = coalesce(acked_at, now()), updated_at = now() "
           "WHERE id = %s RETURNING id, acked_at")


def ack(c, alarm_id: int, user: dict):
    """确认（幂等：已确认的不改确认人 / 时间）。返回 (id, acked_at)；告警不存在 → None。acked 事件由触发器写。"""
    return c.execute(ACK_SQL, (user["login"], user["id"], alarm_id)).fetchone()


def _event(c, alarm_id: int, station_id: int, kind: str, user: dict, detail: dict):
    return c.execute("INSERT INTO alarm_event (alarm_id, station_id, kind, actor_id, actor_login, detail) "
                     "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, at, kind, actor_id, actor_login, detail",
                     (alarm_id, station_id, kind, user["id"], user["login"], Jsonb(detail))).fetchone()


def assign(c, alarm_id: int, station_id: int, assignee_id: int | None, prev_id: int | None, user: dict):
    """改负责人（None = 取消指派）并记 assigned 事件 {from, to}。调用方已锁行、判过已关闭和对方资格。"""
    c.execute("UPDATE alarm SET assignee_id = %s WHERE id = %s", (assignee_id, alarm_id))
    return _event(c, alarm_id, station_id, "assigned", user, {"from": prev_id, "to": assignee_id})


def add_note(c, alarm_id: int, station_id: int, text: str, user: dict):
    """追加备注（kind = note 的事件，不能改、不能删）。返回事件行。"""
    return _event(c, alarm_id, station_id, "note", user, {"text": text})


def close(c, alarm_id: int, reason: str, note: str | None, user: dict) -> None:
    """人工关闭。调用方已锁行并判过：已恢复、未关闭、原因在 CLOSE_REASONS 里。closed 事件由触发器写。
    不动 updated_at（口径 = 最近一次评估，同 archive_expired）。"""
    if reason not in CLOSE_REASONS:
        raise ValueError(f"manual close reason must be one of {CLOSE_REASONS}")
    c.execute("UPDATE alarm SET closed_at = now(), closed_by = %s, close_reason = %s, close_note = %s WHERE id = %s",
              (user["id"], reason, note, alarm_id))
