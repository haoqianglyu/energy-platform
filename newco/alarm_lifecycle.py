"""告警生命周期（二期第 16 段，设备与告警管理计划 §5.3 / §5.6）。纯函数，收连接，不自己开事务。

状态列的跳变（触发 / 恢复 / 重开 / 确认 / 关闭 / 屏蔽 / 解除屏蔽）由 99zc 的触发器写 alarm_event；
提示级恢复自动关闭、repeat_count、suppressed、device_id 也在触发器里。这里只放后台任务（diag_task.Worker.run_lifecycle
每 60 秒一轮）：
- archive_expired：恢复超过 ALARM_ARCHIVE_DAYS 天（缺省 7，0 = 不归档）仍未关闭的 → 关闭，原因 expired
- unsuppress_expired：维护窗口到期（或提前结束）后仍在触发的被屏蔽告警 → suppressed = false（触发器写 unsuppressed）
PR-B 再加处置函数（ack / assign / add_note / close）。
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger("diag")
ARCHIVE_DAYS_DEFAULT = 7
ARCHIVE_BATCH = 500
_warned: set = set()   # 无效值只警告一次   # 每轮最多关这么多行；SKIP LOCKED 不和关闭接口互等

ARCHIVE_SQL = ("UPDATE alarm SET closed_at = now(), close_reason = 'expired' "
               "WHERE id IN (SELECT id FROM alarm WHERE closed_at IS NULL AND ended_at IS NOT NULL "
               "AND ended_at < now() - make_interval(days => %s) ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED)")

# 口径：suppressed = 触发时在窗口内。窗口内已恢复的保持 suppressed（不计入统计）；只有仍在触发、已没有生效窗口覆盖的才解除
UNSUPPRESS_SQL = ("UPDATE alarm SET suppressed = false "   # 不动 updated_at（口径 = 最近一次评估）
                  "WHERE id IN (SELECT a.id FROM alarm a WHERE a.suppressed AND a.ended_at IS NULL AND NOT EXISTS ("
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


def unsuppress_expired(c) -> int:
    """仍在触发、已没有生效窗口覆盖的被屏蔽告警 → suppressed = false。返回解除的行数。"""
    return c.execute(UNSUPPRESS_SQL).rowcount
