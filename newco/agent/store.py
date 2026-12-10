"""agent_insight 读写（库账号 newco_agent：只读 station / alarm，读写 agent_insight）。

- 先占位再跑：claim() 先插一行 status=running（调度产出同站同类同时段唯一，agent_insight_sched_uniq → 抢不到就不跑），
  跑完 finish() 更新成最终状态；进程重启遗留的 running 由 reap_stale() 标 failed。
- 站点按 tenant + code 定位（code 只在租户内唯一）。
- 每条连接都带 statement_timeout / lock_timeout，数据库卡住不会把调度线程无限挂住。
"""
from __future__ import annotations

import json
import os
from datetime import date as date_cls, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..alarm_names import EVENT_RULES
from .tools import timeutil as tu

STATEMENT_TIMEOUT_MS = 10_000
LOCK_TIMEOUT_MS = 3_000
STALE_RUNNING_MIN = 10


class Store:
    def __init__(self, ic, conninfo: str | None = None):
        import psycopg
        from psycopg.conninfo import make_conninfo

        self._psycopg = psycopg
        self.tenant = getattr(ic, "tenant", "t-demo")
        self.site_tenants = dict(getattr(ic, "site_tenants", None) or {})   # config-local 叠加的别的租户的站
        self.conninfo = conninfo or make_conninfo(
            host=os.environ.get("DB_HOST", "db"), port=os.environ.get("DB_PORT", "5432"),
            dbname=os.environ.get("DB_NAME", "newco"), user=os.environ.get(ic.db_user_env, "newco_agent"),
            password=os.environ.get(ic.db_password_env, ""), connect_timeout=10,
            options=f"-c statement_timeout={STATEMENT_TIMEOUT_MS} -c lock_timeout={LOCK_TIMEOUT_MS}")
        self._st: dict[str, tuple] = {}

    def _conn(self):
        return self._psycopg.connect(self.conninfo, autocommit=True)

    def station(self, site: str) -> tuple[int, str, str]:
        """站 code → (id, tenant_id, timezone)，限定在 insight.tenant 租户内（code 只在租户内唯一）；
        config-local 叠加的站限定在它登记的租户内。"""
        if site not in self._st:
            tenant = self.site_tenants.get(site, self.tenant)
            with self._conn() as c:
                row = c.execute("SELECT id, tenant_id, timezone FROM station WHERE tenant_id = %s AND code = %s",
                                (tenant, site)).fetchone()
            if row is None:
                raise LookupError(f"站点 {tenant}/{site} 不存在")
            self._st[site] = row
        return self._st[site]

    def station_name(self, site: str) -> str:
        """站 code → 项目名（station.name），同样限定在本租户内；每次都读库（改名后下一次巡检就用新名字）。"""
        with self._conn() as c:
            row = c.execute("SELECT name FROM station WHERE id = %s", (self.station(site)[0],)).fetchone()
        return (row[0] if row else "") or ""

    def license_state(self, site: str) -> str:
        """年费许可状态（newco/license.py 口径）。每次都读库：续费后下一轮立即恢复。"""
        from .. import license
        sid = self.station(site)[0]
        with self._conn() as c:
            lic = license.load(c, [sid]).get(sid)
            return license.state(license.today(), lic, lic is None and sid in license.lead_ids(c, [sid]))

    def products(self, site: str) -> list[str] | None:
        """项目开通的产品模块（newco/products.py 口径，当前生效那一行许可的 products）；没有许可行 = None。每次读库：加购后下一轮立即生效。"""
        sid = self.station(site)[0]
        with self._conn() as c:
            row = c.execute("SELECT products FROM station_license_products WHERE station_id = %s", (sid,)).fetchone()
            return None if row is None or row[0] is None else list(row[0])

    def exists(self, site: str, kind: str, period_start: datetime) -> bool:
        sid = self.station(site)[0]
        with self._conn() as c:
            return c.execute("SELECT EXISTS (SELECT 1 FROM agent_insight WHERE station_id = %s AND kind = %s "
                             "AND period_start = %s AND trigger = 'schedule')", (sid, kind, period_start)).fetchone()[0]

    def spent_today(self, site: str, now: datetime | None = None) -> float:
        sid, _, tz = self.station(site)
        day0 = datetime.combine((now or tu.now(tz)).astimezone(ZoneInfo(tz)).date(), time(0), ZoneInfo(tz))
        with self._conn() as c:
            return float(c.execute("SELECT coalesce(sum(cost_cny_est), 0) FROM agent_insight WHERE station_id = %s "
                                   "AND created_at >= %s", (sid, day0)).fetchone()[0])

    def claim(self, site: str, kind: str, trigger: str, period_start: datetime, period_end: datetime) -> int | None:
        """占位：插一行 status=running。调度产出同一时段已有记录（含失败 / 另一进程正在跑）→ 返回 None，不要跑。"""
        from psycopg.types.json import Jsonb

        sid, tenant, _ = self.station(site)
        with self._conn() as c:
            r = c.execute(
                "INSERT INTO agent_insight (tenant_id, station_id, site, kind, trigger, period_start, period_end, status, payload) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,'running',%s) ON CONFLICT DO NOTHING RETURNING id",
                (tenant, sid, site, kind, trigger, period_start, period_end,
                 Jsonb({"site": site, "kind": kind, "status": "running", "summary": "巡检进行中" if kind == "patrol" else "日报生成中",
                        "findings": []}))).fetchone()
        return r[0] if r else None

    def finish(self, iid: int, outcome) -> None:
        """把占位行更新成最终结果（ok / failed / stale_data / skipped），含已花 token / 费用。"""
        from psycopg.types.json import Jsonb

        p = outcome.payload
        with self._conn() as c:
            c.execute(
                "UPDATE agent_insight SET status = %s, payload = %s, tokens = %s, cost_cny_est = %s, model = %s, "
                "duration_s = %s, error = %s WHERE id = %s",
                (outcome.status, Jsonb(json.loads(json.dumps(p, ensure_ascii=False, default=str))), int(p.get("tokens") or 0),
                 float(p.get("cost_cny_est") or 0), p.get("model"), outcome.duration_s, outcome.error, iid))

    def add_usage(self, iid: int, tokens: int, cost: float, usage: dict) -> None:
        """超时后迟到的模型回复：补记 token / 费用（只增不减，不改状态）。"""
        from psycopg.types.json import Jsonb

        with self._conn() as c:
            c.execute("UPDATE agent_insight SET tokens = GREATEST(tokens, %s), cost_cny_est = GREATEST(cost_cny_est, %s), "
                      "payload = payload || jsonb_build_object('tokens', GREATEST(tokens, %s), 'usage', %s::jsonb, "
                      "  'late_usage', true) WHERE id = %s",
                      (tokens, cost, tokens, Jsonb(usage), iid))

    def insert(self, site: str, kind: str, trigger: str, period_start: datetime, period_end: datetime, outcome) -> int | None:
        """一步写完（claim + finish）。调度产出同一时段已有记录 → 不写，返回 None。"""
        iid = self.claim(site, kind, trigger, period_start, period_end)
        if iid is not None:
            self.finish(iid, outcome)
        return iid

    def reap_stale(self, minutes: float = STALE_RUNNING_MIN) -> int:
        """进程重启 / 崩溃遗留的 running（超过 minutes 分钟）→ failed。返回改了几条。"""
        with self._conn() as c:
            cur = c.execute(
                "UPDATE agent_insight SET status = 'failed', error = %s, "
                "  payload = payload || jsonb_build_object('status', 'failed', 'summary', %s::text, 'error_kind', '进程中断') "
                "WHERE status = 'running' AND tenant_id = ANY(%s) AND created_at < now() - make_interval(mins => %s)",
                (f"进程中断（running 超过 {minutes:g} 分钟未完成）", "上次运行未完成（进程中断）",
                 sorted({self.tenant, *self.site_tenants.values()}), minutes))
            return cur.rowcount or 0

    def patrols_of_day(self, site: str, day: date_cls) -> list[dict]:
        sid, _, tz = self.station(site)
        z = ZoneInfo(tz)
        t0 = datetime.combine(day, time(0), z)
        with self._conn() as c:
            rows = c.execute("SELECT created_at, status, payload FROM agent_insight WHERE station_id = %s AND kind = 'patrol' "
                             "AND status <> 'running' AND created_at >= %s AND created_at < %s ORDER BY created_at",
                             (sid, t0, t0 + timedelta(days=1))).fetchall()
        return [{"time": ca.astimezone(z).isoformat(timespec="seconds"), "status": st, "findings": (p or {}).get("findings") or []}
                for ca, st, p in rows]

    def alarm_stats(self, site: str, t0: datetime, t1: datetime) -> dict:
        """[t0, t1) 内的告警汇总（SQL 聚合，不依赖明细条数上限）：按规则 / 级别的条数、裁剪到区间内的累计时长、进行中条数；
        网关离线按网关分别裁剪求和，返回最差那台的离线秒数。
        一次性事件（EVENT_RULES，产品决策 B1）按「发生时刻落在 [t0, t1)」取数、累计时长记 0、不算进行中；持续型仍按与时段重叠。"""
        sid = self.station(site)[0]
        clip = ("GREATEST(0, EXTRACT(EPOCH FROM (LEAST(coalesce(ended_at, now()), %(t1)s) - GREATEST(started_at, %(t0)s))))")
        where = ("station_id = %(sid)s AND started_at < %(t1)s AND CASE WHEN rule = ANY(%(ev)s) THEN started_at >= %(t0)s "
                 "ELSE (ended_at IS NULL OR ended_at > %(t0)s) END")
        args = {"sid": sid, "t0": t0, "t1": t1, "ev": sorted(EVENT_RULES)}
        with self._conn() as c:
            rows = c.execute(
                f"SELECT rule, severity, count(*), coalesce(sum(CASE WHEN rule = ANY(%(ev)s) THEN 0 ELSE {clip} END), 0), "
                "  count(*) FILTER (WHERE ended_at IS NULL AND rule <> ALL(%(ev)s)), "
                f"  min(started_at), min(title), count(*) FILTER (WHERE acked_at IS NULL) FROM alarm WHERE {where} GROUP BY rule, severity ORDER BY min(started_at)",
                args).fetchall()
            gw = c.execute(
                f"SELECT subject, coalesce(sum({clip}), 0), count(*) FROM alarm WHERE {where} AND rule = 'gateway_offline' "
                "GROUP BY subject", args).fetchall()
        tz = ZoneInfo(self.station(site)[2])
        by_rule = [{"rule": r, "severity": sv, "count": n, "total_duration_s": round(float(d)), "active": a,
                    "first": f.astimezone(tz).isoformat(timespec="seconds"), "sample_title": t, "unacked": u}
                   for r, sv, n, d, a, f, t, u in rows]
        return {"total": sum(x["count"] for x in by_rule), "active": sum(x["active"] for x in by_rule),
                "unacked": sum(x["unacked"] for x in by_rule), "by_rule": by_rule,
                "gateway_offline_s": max((float(d) for _, d, _ in gw), default=0.0),
                "gateway_offline_n": sum(n for _, _, n in gw), "span_s": (t1 - t0).total_seconds()}
