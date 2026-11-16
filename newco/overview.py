"""管理平台「运营概览」的共用口径（计划 §1.3「运营概览」；接口在 api_admin.admin_overview）。

- 日期一律按北京时间（Asia/Shanghai）切天，和年费许可视图 station_license_state 一致。
- 每日快照 admin_daily_snapshot（99k-admin-overview.sql）：每站每天一行项目状态 + 许可状态，由 diag_task.Worker
  每小时检查一次、每天写一次（重复写 = ON CONFLICT 覆盖，结果相同）。一期只记不画，给后续阶段留历史。

不要在模块顶层 import newco.api（diag_task 由 api 导入，会循环导入）；用到 PENDING_SQL 时在函数里延迟导入。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
ALARM_DAYS = 30
GATEWAY_DAYS = 7
TOP_N = 5
SEVERITIES = ("critical", "warning", "info")


def today() -> date:
    return datetime.now(TZ).date()


def day_range(end: date, n: int) -> list[date]:
    """以 end 结尾的连续 n 天（含 end），升序。"""
    return [end - timedelta(days=n - 1 - i) for i in range(n)]


def zero_fill_alarms(days: list[date], rows) -> list[dict]:
    """rows = [(day, severity, count)] → 每天一行、三种级别补 0。"""
    got = {(d, s): n for d, s, n in rows}
    return [{"date": d.isoformat(), **{s: int(got.get((d, s), 0)) for s in SEVERITIES}} for d in days]


def hours_in(day: date, now: datetime) -> int:
    """该天（北京时间）已经过去的整点小时数：今天 = 当前小时 + 1，过去的天 = 24，将来 = 0。"""
    local = now.astimezone(TZ)
    if day < local.date():
        return 24
    if day == local.date():
        return local.hour + 1
    return 0


def online_rates(days: list[date], gateway_hours: dict[date, int], n_gateways: int, now: datetime) -> list[dict]:
    """在线率 = 有上报的「网关 × 小时」数 / (网关数 × 当天已过小时数)。没有网关 → null。"""
    out = []
    for d in days:
        h = hours_in(d, now)
        rate = None if n_gateways == 0 or h == 0 else min(1.0, gateway_hours.get(d, 0) / (n_gateways * h))
        out.append({"date": d.isoformat(), "online_rate": None if rate is None else round(rate, 4)})
    return out


def snapshot_sql() -> str:
    from .api import PENDING_SQL   # 延迟导入，见模块说明
    # 状态口径同 api_admin.PROJECT_SQL / _project_json：接入中 / 运行（30 秒内有上报）/ 离线
    return f"""
INSERT INTO admin_daily_snapshot (day, station_id, agent_id, project_status, license_state)
SELECT %(day)s, s.id, s.agent_id,
       CASE WHEN {PENDING_SQL} THEN 'pending'
            WHEN coalesce((SELECT max(b.ts_recv) > now() - interval '30 seconds' FROM ingest_batch b
                           JOIN gateway g ON g.id = b.gateway_id
                           WHERE g.station_id = s.id AND b.ts_recv > now() - interval '10 minutes'), false) THEN 'online'
            ELSE 'offline' END,
       coalesce(l.state, 'suspended')
FROM station s LEFT JOIN station_license_state l ON l.station_id = s.id
ON CONFLICT (day, station_id) DO UPDATE SET agent_id = EXCLUDED.agent_id, project_status = EXCLUDED.project_status,
    license_state = EXCLUDED.license_state, taken_at = now()
"""


def write_snapshot(c, day: date | None = None) -> int:
    """写（或覆盖）某天的快照，返回行数。可重复执行。"""
    cur = c.execute(snapshot_sql(), {"day": day or today()})
    return cur.rowcount
