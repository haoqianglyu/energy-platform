"""开 / 重开 / 恢复告警的公用 SQL（自动化 A 期 R1，设计 docs/platform-plan/自动化A期-提醒类.md §4.3）。

现有评估线程（diag_task.apply_alarms）和以后的规则线程（R5，rule = 'ur_<id>'）都调这两个函数，两边写告警的 SQL 是同一份。
SQL 从 diag_task.apply_alarms 原样搬来，一字未改；防抖（最短持续、clear_after_s）和日志仍在调用方。
生命周期的其余部分在 99zc 的 alarm 触发器里（suppressed、device_id、repeat_count、自动关闭、alarm_event）。
"""
from __future__ import annotations


def open_or_reopen(c, ctx: dict, rule: str, subj: str, a: dict, merge_window_s: float, module: str) -> str:
    """开一条告警，或在合并窗口内重开最近恢复的同键告警。返回 "reopen" 或 "open"。

    合并：恢复后 merge_window_s 秒内同一 规则+对象 再触发 → 重新打开原告警（不新建一条）。只看最近恢复的那一条：
    它未关闭（或是提示级恢复时系统自动关闭的 auto_recovered）才重开；已被人工关闭 / legacy / expired 的 → 新建一条，
    prev_alarm_id 指向它（第 16 段）。FOR UPDATE 与关闭接口的 SELECT … FOR UPDATE 互斥。merge_window_s = 0 不合并。
    a：severity、title、desc、value、threshold。ctx：id（站 id）、tenant。"""
    prev = c.execute(
        "SELECT id FROM alarm WHERE id = ("
        "SELECT id FROM alarm WHERE station_id = %s AND rule = %s AND subject = %s AND ended_at IS NOT NULL "
        "ORDER BY ended_at DESC LIMIT 1) "
        "AND ended_at > now() - make_interval(secs => %s) "
        "AND (closed_at IS NULL OR close_reason = 'auto_recovered') FOR UPDATE",
        (ctx["id"], rule, subj, merge_window_s)).fetchone() if merge_window_s > 0 else None
    if prev:
        c.execute("UPDATE alarm SET ended_at = NULL, severity = %s, title = %s, descr = %s, value = %s, threshold = %s, "
                  "updated_at = now() WHERE id = %s",
                  (a["severity"], a["title"], a["desc"], a["value"], a["threshold"], prev[0]))
        return "reopen"
    # prev_alarm_id：合并窗口内最近一条已关闭的同键告警（merge_window_s = 0 时查不到 = NULL，同上线前）；module 仍排最后
    c.execute("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, descr, value, threshold, "
              "started_at, prev_alarm_id, module) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s, now(), "
              "(SELECT id FROM alarm WHERE station_id = %s AND rule = %s AND subject = %s AND closed_at IS NOT NULL "
              "AND ended_at > now() - make_interval(secs => %s) ORDER BY ended_at DESC LIMIT 1), %s)",
              (ctx["tenant"], ctx["id"], rule, subj, a["severity"], a["title"], a["desc"], a["value"],
               a["threshold"], ctx["id"], rule, subj, merge_window_s, module))
    return "open"


def clear(c, alarm_id: int) -> None:
    """恢复一条告警（写 ended_at）。何时算恢复（clear_after_s 防抖、三态）由调用方判断。"""
    c.execute("UPDATE alarm SET ended_at = now(), updated_at = now() WHERE id = %s", (alarm_id,))
