"""诊断 + 告警后台任务（跑在 api 进程里的一个线程）。

- 诊断（每 diag.yaml:interval_s = 60 s）：
    1. 重算最近两小时的 diag_hourly（每台机：有效/加载/卸载/停机秒数、电量、空载电量、加卸载次数；站：压力分位数）；
       表空时从最近 14 天最早的数据开始回填
    2. 近 1 h 直接查原始 1 s 数据；今日 = 今日各小时聚合之和（压力分位数直接查今日原始数据）
    3. 每年浪费估算 = 近 N 天小时聚合外推 + 无用气时段泄漏
    4. 结果写 diag_result（保留 7 天），总览读最新一条
    5. 断网补传：ingest 把迟到样本所在的小时记在 diag_late_hour，这里逐个小时重算 diag_hourly，算完删掉（run_late）
- 告警（每 alarm-rules.yaml:eval_interval_s = 10 s）：网关离线、测点无数据、出口压力低实时查；
  加卸载频繁、压力带过宽用最近一次诊断的近 1 h 结果。开/恢复写 alarm 表。

覆盖范围：所有「有数据的站」= 至少有一个测点已接入（point.status = 'active'，ingest 收到第一条数据时置位）的站，
每轮重新查询，所以新站（例如 2 号模拟站、实验台）接入后自动纳入；只有预建「未接入」测点的站不跑。
测点按 diag.yaml / alarm-rules.yaml 里的 device:key 找；本站没有该设备时按 key 回退到本站采集模块/传感器上的同名测点
（实验台的模块 code 是 ai8-lab）。

多个 api 进程同时跑时靠 pg_try_advisory_xact_lock 保证只有一个在写。
"""
from __future__ import annotations

import logging
import threading
import time as _time
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
import yaml

from . import alarm_write, diag
from . import scene as scene_mod
from .device_types import STALE_MIN_S
from .diag import LeakSlot, MachineAgg, PressureAgg

log = logging.getLogger("diag")
CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
ALGO_VERSION = 1
LOCK_DIAG, LOCK_ALARM, LOCK_LIFECYCLE = 0x6E6463_01, 0x6E6463_02, 0x6E6463_03   # 诊断 / 告警评估 / 告警归档（第 16 段）
DIAG_STATEMENT_TIMEOUT = "15s"   # 诊断单条语句上限；超时跳过本站本轮（记日志），不拖住连接 / 表锁

# 补传重算（run_late）
LATE_SETTLE_S = 60        # 这个小时最后一批到了这么久才算：还在传的小时不反复算
LATE_HOURS_PER_RUN = 24   # 每站每轮最多这么多小时：6 天约 150 小时，七八轮算完
LATE_BUDGET_S = 15        # 每站每轮重算最多花这么久，超了下一轮接着算，不拖住告警评估
LATE_BACKOFF_S = 600      # 出错（多半是查询超时）后这个站隔这么久再试

# 点集在 time 下界（严格 >）之后的最早时间；点集为空或都没数据返回 NULL。
# 每点 ORDER BY time LIMIT 1 走 (point_id, time) 索引 / 压缩 chunk 的 segmentby 索引，再取 min。
# 旧写法 min(time) WHERE point_id = ANY(..) 走有序 ChunkAppend：点在窗口里没数据时要把全部 chunk 扫完（生产 >70 s）。
FIRST_TIME_SQL = ("SELECT min(s.t) FROM unnest(%s::int[]) AS p(id) CROSS JOIN LATERAL ("
                  "SELECT time AS t FROM telemetry WHERE point_id = p.id AND time > %s ORDER BY time LIMIT 1) s")


def _diag_cleanup(c) -> None:
    """恢复 statement_timeout、释放会话级诊断锁。任一步失败就关闭连接：池会丢弃关闭的连接，会话锁 / 超时设置随会话结束，
    不会把持锁或带 15s 超时的连接还回池里（Codex 审查）。"""
    if c.closed or c.broken:
        return
    try:
        c.execute("RESET statement_timeout")
        c.execute("SELECT pg_advisory_unlock(%s)", (LOCK_DIAG,))
    except Exception:  # noqa: BLE001
        log.warning("诊断连接清理失败，关闭该连接", exc_info=True)
        c.close()


def first_time(c, pids: list[int], after: datetime) -> datetime | None:
    return c.execute(FIRST_TIME_SQL, (list(pids), after)).fetchone()[0]
CLEAR_AFTER_S = 30          # 条件连续不成立 30 s 才算恢复，防抖
PRESSURE = "_pressure"
# 告警规则所属模块（方案 v3 修订 §4.2 / §6.2）：平台级规则不依赖任何场景模块；alarm.module 按它写
RULE_MODULE = {"gateway_offline": "platform", "point_stale": "platform", "lora_offline": "platform",
               "sensor_open": "platform", "plug_off": "aircomp", "pressure_low": "aircomp", "band_wide": "aircomp",
               "cycles_high": "aircomp", "unregistered_device": "platform"}


def lora_templates() -> dict[str, float]:
    """推送型 LoRa 模板（config/pointmap.yaml 里 transport: lorawan）→ 上报周期 report_interval_s（缺省 60）。
    这些设备的上报周期类测点超时报「LoRa 设备离线」；比上报周期还慢的低频测点（如 EM300 电量）不参与在线判定，
    超时照常按自己的阈值报「测点无数据」。"""
    t = load_yaml("pointmap.yaml")["templates"]
    return {k: float(v.get("report_interval_s") or 60) for k, v in t.items() if v.get("transport") == "lorawan"}


AIRCOMP_RULES = {r for r, m in RULE_MODULE.items() if m == "aircomp"}


def rules_for(rules: dict, code: str) -> dict:
    """全局规则 + 站级覆盖（alarm-rules.yaml:stations.{code}.{rule}，浅合并）。非空压站（场景模块站）只保留平台级规则，
    模块规则由场景配置给（config/scenes/{站码}.yaml:alarms，Codex 1）。

    rules 是 alarm-rules.yaml 的内容，或 newco.alarm_rules.load_db() 从库里拼出的同形快照（第 15 段）：库快照带
    `_scenes`（站码 → 规则 → 同名第一条的原始参数），有它就不再读场景 YAML；规则带 `_module`（库里的 module 列）。
    每条结果都带 `_module`（apply_alarms 写 alarm.module 用）。"""
    out, aircomp = {}, set()
    for k, v in rules["rules"].items():
        out[k] = {**v, "_module": v.get("_module") or RULE_MODULE.get(k, "aircomp")}
        if (v["_module"] == "aircomp") if "_module" in v else k in AIRCOMP_RULES:
            aircomp.add(k)
    module = scene_mod.module_of(code)
    if module != scene_mod.DEFAULT_MODULE:
        out = {k: v for k, v in out.items() if k not in aircomp}
        if "_scenes" in rules:
            params = {k: scene_mod.rule_param_entry(r) for k, r in (rules["_scenes"].get(code) or {}).items()}
        else:
            sc = scene_mod.load_scene(code)
            params = scene_mod.alarm_rule_params(sc) if sc else {}
        for k, v in params.items():
            out[k] = {**v, "_scene": True, "_module": module}
            RULE_MODULE.setdefault(k, module)
    for k, v in ((rules.get("stations") or {}).get(code) or {}).items():
        if v is None:            # 站级写 null = 本站不评估这条规则
            out.pop(k, None)
        else:
            out[k] = {**out.get(k, {}), **v}
    return out


def site_simulator(code: str) -> dict | None:
    """实验台等「按站点配置判定数据源」的站：返回模拟器参数（data_source = simulated 时），否则 None。"""
    st = load_yaml("stations.yaml")
    f = (st.get("site_configs") or {}).get(code)
    if not f:
        return None
    site = load_yaml(f)
    return site.get("simulator") if site.get("data_source") == "simulated" else None


def load_yaml(name: str) -> dict:
    return yaml.safe_load((CONFIG_DIR / name).read_text(encoding="utf-8"))


def sim_truth_leak_at_0_7(cfg: dict, code: str) -> float | None:
    """模拟站的泄漏真值参数（只用于校验诊断误差；真实站点没有这一项）。diag.yaml:sim_stations 给出站 → 模拟器配置。"""
    sims = cfg.get("sim_stations") or ({cfg["sim_station"]: "site-sim.yaml"} if cfg.get("sim_station") else {})
    if code not in sims:
        return None
    try:
        return float(load_yaml(sims[code])["simulator"]["leak_m3min_at_0_7"])
    except Exception:  # noqa: BLE001
        return None


ACTIVE_STATIONS_SQL = (
    "SELECT s.tenant_id, s.code FROM station s WHERE EXISTS (SELECT 1 FROM point p JOIN device d ON d.id = p.device_id "
    "WHERE d.station_id = s.id AND p.status = 'active') ORDER BY s.id")


# 告警评估的站：有数据的站 + 近 1 小时有拒收的站（新站全部被拒时没有 active 测点）+ 还开着 unregistered_device 的站（保证能恢复）
ALARM_STATIONS_SQL = (
    "SELECT s.tenant_id, s.code FROM station s WHERE EXISTS (SELECT 1 FROM point p JOIN device d ON d.id = p.device_id "
    "WHERE d.station_id = s.id AND p.status = 'active') "
    "OR EXISTS (SELECT 1 FROM gateway g JOIN ingest_reject r ON r.gateway_id = g.id WHERE g.station_id = s.id "
    "AND r.last_at > now() - interval '1 hour') "
    "OR EXISTS (SELECT 1 FROM alarm a WHERE a.station_id = s.id AND a.ended_at IS NULL AND a.rule = 'unregistered_device') "
    "ORDER BY s.id")


def alarm_stations(c) -> list[tuple[str, str]]:
    """告警要评估的站；ingest_reject 表还没建（99v 未部署）时退回 active_stations。"""
    try:
        with c.transaction():
            return [(r[0], r[1]) for r in c.execute(ALARM_STATIONS_SQL).fetchall()]
    except Exception as e:  # noqa: BLE001
        log.warning("alarm_stations fallback to active_stations: %s", e)
    return active_stations(c)


def active_stations(c) -> list[tuple[str, str]]:
    """有数据的站（至少一个测点已接入）。"""
    return [(r[0], r[1]) for r in c.execute(ACTIVE_STATIONS_SQL).fetchall()]


def pt(ctx: dict, name: str | None) -> int | None:
    """device:key → 测点 id；本站没有这个设备 code 时，按 key 找本站采集模块/传感器上的同名测点。"""
    if not name:
        return None
    if name in ctx["points"]:
        return ctx["points"][name]
    return ctx["by_key"].get(name.split(":")[-1])


# 网关「从未上报过数据」= 接入中：不算离线、不报网关离线 / 测点无数据（管理平台网关状态 api_admin 同用这一条）。
# ingest_batch 只留 30 天（99i-telemetry-retention.sql），查不到批次不一定是从未上报：只认登记 30 天内的网关，
# 更早登记、查不到批次的照常算离线（断了 30 天以上，或登记一个月还没数据，都该有人看）。g = gateway 表别名
NEVER_REPORTED_SQL = ("(g.created_at > now() - interval '30 days' "
                      "AND NOT EXISTS (SELECT 1 FROM ingest_batch b0 WHERE b0.gateway_id = g.id))")


# 已移出项目的设备（device.status = retired，行、测点、历史都保留）不参与诊断和告警评估（P1-06b）：
# 移出后网关停采，它的测点还是 active，不排除的话会一直报「测点无数据」。移回（status 改回 active）下一轮评估自动恢复。
# 站清单（ACTIVE_STATIONS_SQL / ALARM_STATIONS_SQL）有意不加这个条件：设备全被移出的站还要继续评估，已开着的告警才能恢复。
IN_USE = "{d}.status <> 'retired'"

# 一个站的告警评估和「把设备移出项目」不能交错：评估一轮是先取数（哪些设备在用、哪些测点断数）、最后才写告警，
# 中间如果移出事务提交了，这一轮还会按取数时的旧清单给刚移出的设备新开一条告警（移出时关告警的那一步关不到它）。
# 两边都在自己的事务一开头拿这把按站的事务级咨询锁：评估一轮没写完，移出等着；移出没提交，这个站的评估等着。
# 命名空间同 api_admin.GRANT_QUOTA_LOCK 的写法：(编号, station_id)。
ALARM_STATION_LOCK = 7202


def lock_alarm_eval(c, station_id: int) -> None:
    """拿这个站的「告警评估 / 设备移出」互斥锁，事务结束自动放。调用方必须已经在事务里。"""
    c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (ALARM_STATION_LOCK, station_id))


# ---------------- 取数 ----------------
def station_ctx(c, tenant: str, code: str) -> dict:
    sid, tz = c.execute("SELECT id, timezone FROM station WHERE tenant_id = %s AND code = %s", (tenant, code)).fetchone()
    machines = c.execute(
        "SELECT cpr.code, cpr.name, cpr.rated, "
        "  (SELECT p.id FROM point p WHERE p.device_id = m.id AND p.key = 'p_total'), "
        "  (SELECT p.expected_interval_s FROM point p WHERE p.device_id = m.id AND p.key = 'p_total') "
        f"FROM device cpr LEFT JOIN device m ON m.measures_device_id = cpr.id AND m.kind = 'meter' AND {IN_USE.format(d='m')} "
        f"WHERE cpr.station_id = %s AND cpr.kind = 'compressor' AND {IN_USE.format(d='cpr')} ORDER BY cpr.code", (sid,)).fetchall()
    pts = {f"{d}:{k}": pid for pid, d, k in c.execute(
        f"SELECT p.id, d.code, p.key FROM point p JOIN device d ON d.id = p.device_id WHERE d.station_id = %s AND {IN_USE.format(d='d')}",
        (sid,)).fetchall()}
    by_key: dict[str, int] = {}
    for pid, k in c.execute(
            "SELECT p.id, p.key FROM point p JOIN device d ON d.id = p.device_id WHERE d.station_id = %s "
            f"AND d.kind IN ('ai_module', 'sensor') AND {IN_USE.format(d='d')} ORDER BY d.id, p.id", (sid,)).fetchall():
        by_key.setdefault(k, pid)
    gws = [r[0] for r in c.execute("SELECT id FROM gateway WHERE station_id = %s", (sid,)).fetchall()]
    by_key.setdefault("p_atm_kpa", next((pid for (dk, pid) in pts.items() if dk.endswith(":p_atm_kpa")), None))
    return {"tenant": tenant, "code": code, "id": sid, "tz": ZoneInfo(tz), "points": pts, "by_key": by_key, "gateways": gws,
            "machines": [{"code": m[0], "name": m[1], "rated": m[2] or {}, "p_pid": m[3], "iv": m[4] or 1} for m in machines]}


# 每个样本代表「到下一个样本」的时长，上限 cap（断数不外推）；窗口最后一个样本到 t1（审查 E11：不再把样本条数当秒数）
DT_SQL = ("least(extract(epoch FROM coalesce(lead(time) OVER (ORDER BY time), %(t1)s::timestamptz) - time), %(cap)s)")


def machine_window(c, m: dict, t0: datetime, t1: datetime, cfg: dict) -> MachineAgg:
    """一台机在 [t0, t1) 内的加载 / 卸载 / 停机时长、电量、加卸载次数。时长 = 相邻样本时间差的有界积分。"""
    rated = m["rated"]
    agg = MachineAgg(code=m["code"], fad_m3min=float(rated.get("fad_m3min", 0)), drive=rated.get("drive", "fixed"))
    if m["p_pid"] is None:
        return agg
    rkw = float(rated.get("rated_kw", 37))
    st = cfg["state"]
    cap = diag.gap_cap_s(m.get("iv"))
    # 往前多取 cap 秒，让窗口第一个样本也有 prev（跨窗口边界的加载→卸载不丢）
    row = c.execute(
        "WITH s AS (SELECT time, value, CASE WHEN quality <> 'GOOD' THEN NULL "
        "    WHEN value >= %(lk)s THEN 1 WHEN value >= %(sk)s THEN 2 ELSE 0 END AS st "
        "  FROM telemetry WHERE point_id = %(pid)s AND time >= %(t0)s - make_interval(secs => %(cap)s) AND time < %(t1)s), "
        f"d AS (SELECT time, value, st, {DT_SQL} AS dt FROM s), "
        "z AS (SELECT time, value, st, dt, lag(st) OVER (ORDER BY time) AS prev FROM d WHERE st IS NOT NULL) "
        "SELECT coalesce(sum(dt), 0), coalesce(sum(dt) FILTER (WHERE st = 1), 0), coalesce(sum(dt) FILTER (WHERE st = 2), 0), "
        "  coalesce(sum(dt) FILTER (WHERE st = 0), 0), coalesce(sum(value * dt), 0), coalesce(sum(value * dt) FILTER (WHERE st = 2), 0), "
        "  count(*) FILTER (WHERE prev = 1 AND st = 2), count(*) FILTER (WHERE prev = 0 AND st IN (1, 2)) "
        "FROM z WHERE time >= %(t0)s",
        {"lk": st["load_ratio"] * rkw, "sk": st["stop_ratio"] * rkw, "pid": m["p_pid"], "t0": t0, "t1": t1,
         "cap": cap}).fetchone()
    agg.good_s, agg.load_s, agg.unload_s, agg.stop_s = (float(x) for x in row[:4])
    agg.kwh, agg.unload_kwh = float(row[4]) / 3600, float(row[5]) / 3600
    agg.cycles, agg.starts = row[6], row[7]
    if agg.drive == "start_stop":
        # 启停机没有加卸载：cycles（加载 → 卸载）只在停机那一秒恰好落在 5–60% 额定时才计到，偶然、偏少（11-14 实测今日 28 vs 49）。
        # 统一口径：启停机的 cycles = starts = 1 s 原始数据「停机（< 5% 额定）→ 运行」的次数；diag_hourly.cycles 对启停机也存这个
        agg.cycles = agg.starts
    return agg


def pressure_window(c, pid: int | None, t0: datetime, t1: datetime, sample_s: float = 1) -> PressureAgg:
    """压力分位数（按样本）+ 有效时长（按相邻时间差有界积分，sample_s = 预期周期）。"""
    if pid is None:
        return PressureAgg()
    n, q, pmin, pmax, pavg = c.execute(
        "SELECT count(*), percentile_cont(ARRAY[0.05, 0.5, 0.95]) WITHIN GROUP (ORDER BY value), "
        "  min(value), max(value), avg(value) FROM telemetry "
        "WHERE point_id = %s AND quality = 'GOOD' AND time >= %s AND time < %s", (pid, t0, t1)).fetchone()
    if not n:
        return PressureAgg()
    iv = c.execute("SELECT expected_interval_s FROM point WHERE id = %s", (pid,)).fetchone()
    good_s = c.execute(
        f"SELECT coalesce(sum(dt) FILTER (WHERE quality = 'GOOD'), 0) FROM (SELECT quality, {DT_SQL} AS dt "
        "FROM telemetry WHERE point_id = %(pid)s AND time >= %(t0)s AND time < %(t1)s) x",
        {"pid": pid, "t0": t0, "t1": t1, "cap": diag.gap_cap_s(iv[0] if iv else sample_s)}).fetchone()[0]
    return PressureAgg(good_s=float(good_s), p5=q[0], p50=q[1], p95=q[2], pmin=pmin, pmax=pmax, pavg=pavg)


def _hour(t: datetime) -> datetime:
    return t.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)


def refresh_hourly(c, ctx: dict, cfg: dict, now: datetime, since: datetime | None = None,
                   until: datetime | None = None, grow_only: bool = False) -> int:
    """重算小时聚合。since 给定时从那一小时起全部重算（口径变更后回填用，见 rebuild_hourly）；until 给定时只算 until 之前开始的小时。
    grow_only（补传重算用）：有效时长比已有的少一成以上就不覆盖。补传只会多出数据，少这么多说明这台机后来换了电表、新表那时没有数据
    或只试采了一会儿，用现在的重算会把已经算好的抹掉。少一点照样覆盖：补来坏质量的样本时，前一个好样本管的时间本来就该变短。"""
    keep = " WHERE EXCLUDED.good_s >= 0.9 * diag_hourly.good_s" if grow_only else ""
    last = c.execute("SELECT max(hour) FROM diag_hourly WHERE station_id = %s", (ctx["id"],)).fetchone()[0]
    if since is not None:
        start = since
    elif last is not None:
        start = max(last - timedelta(hours=1), now - timedelta(days=cfg["assumptions"]["extrapolation_days"]))
    else:
        pids = [m["p_pid"] for m in ctx["machines"] if m["p_pid"]]
        first = first_time(c, pids, now - timedelta(days=cfg["assumptions"]["extrapolation_days"]))
        if first is None:
            return 0
        start = first
    h, n = _hour(start), 0
    p_pid = pt(ctx, cfg.get("pressure_point", "ai8-01:p_tank"))
    while h <= now and (until is None or h < until):
        h1 = h + timedelta(hours=1)
        for m in ctx["machines"]:
            a = machine_window(c, m, h, min(h1, now), cfg)
            # 这台机现在没有功率测点（没配电表，或电表刚被移出项目）：算出来全是 0。已有的行不覆盖——
            # 每轮都会重算「上一小时、当前小时」，覆盖的话电表移出前那一两个小时已经算好的电量会被抹成 0
            conflict = ("DO NOTHING" if m["p_pid"] is None else
                        "DO UPDATE SET good_s = EXCLUDED.good_s, "
                        "  load_s = EXCLUDED.load_s, unload_s = EXCLUDED.unload_s, stop_s = EXCLUDED.stop_s, kwh = EXCLUDED.kwh, "
                        "  unload_kwh = EXCLUDED.unload_kwh, cycles = EXCLUDED.cycles, computed_at = now()" + keep)
            c.execute(
                "INSERT INTO diag_hourly (tenant_id, station_id, subject, hour, good_s, load_s, unload_s, stop_s, "
                "  kwh, unload_kwh, cycles, computed_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now()) "
                f"ON CONFLICT (station_id, subject, hour) {conflict}",
                (ctx["tenant"], ctx["id"], m["code"], h, a.good_s, a.load_s, a.unload_s, a.stop_s,
                 a.kwh, a.unload_kwh, a.cycles))
        p = pressure_window(c, p_pid, h, min(h1, now), cfg.get("sample_s", 1))
        c.execute(
            "INSERT INTO diag_hourly (tenant_id, station_id, subject, hour, good_s, p5, p50, p95, pmin, pmax, pavg, "
            "  computed_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now()) "
            "ON CONFLICT (station_id, subject, hour) DO UPDATE SET good_s = EXCLUDED.good_s, p5 = EXCLUDED.p5, "
            "  p50 = EXCLUDED.p50, p95 = EXCLUDED.p95, pmin = EXCLUDED.pmin, pmax = EXCLUDED.pmax, "
            "  pavg = EXCLUDED.pavg, computed_at = now()" + keep,
            (ctx["tenant"], ctx["id"], PRESSURE, h, p.good_s, p.p5, p.p50, p.p95, p.pmin, p.pmax, p.pavg))
        h, n = h1, n + 1
    return n


def hourly_sum(c, ctx: dict, since: datetime) -> tuple[list[MachineAgg], float | None, datetime | None]:
    """since 之后各机小时聚合之和；压力带 = 各小时 P95−P5 按有效时长加权平均；以及第一个有数据的小时。"""
    rows = {r[0]: r for r in c.execute(
        "SELECT subject, sum(good_s), sum(load_s), sum(unload_s), sum(stop_s), sum(kwh), sum(unload_kwh), sum(cycles), "
        "  sum((p95 - p5) * good_s) FILTER (WHERE p95 IS NOT NULL) / nullif(sum(good_s) FILTER (WHERE p95 IS NOT NULL), 0), "
        "  min(hour) FILTER (WHERE good_s > 0) "
        "FROM diag_hourly WHERE station_id = %s AND hour >= %s GROUP BY subject", (ctx["id"], _hour(since))).fetchall()}
    out = []
    for m in ctx["machines"]:
        a = MachineAgg(code=m["code"], fad_m3min=float(m["rated"].get("fad_m3min", 0)),
                       drive=m["rated"].get("drive", "fixed"))
        if (r := rows.get(m["code"])):
            a.good_s, a.load_s, a.unload_s, a.stop_s = (float(x or 0) for x in r[1:5])
            a.kwh, a.unload_kwh, a.cycles = float(r[5] or 0), float(r[6] or 0), int(r[7] or 0)
            if a.drive == "start_stop":   # 启停机的小时 cycles 存的就是启动次数（machine_window）
                a.starts = a.cycles
        out.append(a)
    p = rows.get(PRESSURE)
    firsts = [r[9] for r in rows.values() if r[9] is not None]
    return out, (float(p[8]) if p and p[8] is not None else None), (min(firsts) if firsts else None)


class SlotCache:
    """已结束的泄漏时间槽结果不会再变，缓存起来不重复查；有补传时把那几个小时的槽丢掉重算（forget）。"""

    def __init__(self):
        self.d: dict[tuple[int, datetime], LeakSlot] = {}

    def prune(self, before: datetime):
        for k in [k for k in self.d if k[1] < before]:
            del self.d[k]

    def forget(self, sid: int, hour: datetime):
        """这个站和 [hour, hour + 1h) 有重叠的槽都丢掉（槽长见 diag.yaml leak.slot_min；按 1 小时算够宽）。"""
        for k in [k for k in self.d if k[0] == sid and hour - timedelta(hours=1) < k[1] < hour + timedelta(hours=1)]:
            del self.d[k]


def run_late(c, ctx: dict, cfg: dict, cache: SlotCache, now: datetime | None = None,
             bad: dict | None = None) -> int:
    """重算有迟到样本的小时，返回算了几个。先算，再按读到的 marked_at 删：算的时候又来了一批，marked_at 变了就删不掉，下一轮再算；
    中途退出也只是多算一遍，结果一样。只管外推用的最近 N 天，更早的不用、直接删。c 必须是 autocommit 连接。
    bad：{小时: 什么时候再试}，调用方留着传进来。某个小时算出错就先记下、隔一会儿再试，不挡后面的。"""
    now = now or datetime.now(timezone.utc)
    bad = {} if bad is None else bad
    oldest = _hour(now - timedelta(days=cfg["assumptions"]["extrapolation_days"]))
    c.execute("DELETE FROM diag_late_hour WHERE station_id = %s AND hour < %s", (ctx["id"], oldest))
    for h in [h for h in bad if h < oldest]:
        del bad[h]
    todo = c.execute("SELECT hour, marked_at FROM diag_late_hour WHERE station_id = %s AND marked_at < now() - make_interval(secs => %s) "
                     "AND hour <> ALL(%s) ORDER BY hour LIMIT %s",
                     (ctx["id"], LATE_SETTLE_S, [h for h, t in bad.items() if _time.monotonic() < t], LATE_HOURS_PER_RUN)).fetchall()
    t0, n = _time.monotonic(), 0
    for h, marked in todo:
        if n and _time.monotonic() - t0 > LATE_BUDGET_S:
            break
        try:
            refresh_hourly(c, ctx, cfg, now, since=h, until=h + timedelta(hours=1), grow_only=True)
        except Exception:  # noqa: BLE001
            if c.closed:
                raise
            bad[h] = _time.monotonic() + LATE_BACKOFF_S
            log.exception("diag station %s late hour %s failed, retry in %d s", ctx["id"], h, LATE_BACKOFF_S)
            if _time.monotonic() - t0 > LATE_BUDGET_S:
                if not n:      # 时间花完一个都没算成：多半整个站的查询都慢，交给外层让这个站整个歇一会儿，不每轮都白等
                    bad[h] += LATE_BACKOFF_S   # 比整站多歇一会儿：到点先试后面的，只是这一个小时慢的话挡不住别的
                    raise
                break
            continue
        bad.pop(h, None)
        cache.forget(ctx["id"], h)
        c.execute("DELETE FROM diag_late_hour WHERE station_id = %s AND hour = %s AND marked_at = %s", (ctx["id"], h, marked))
        n += 1
    return n


def leak_slots(c, ctx: dict, cfg: dict, now: datetime, cache: SlotCache) -> list[LeakSlot]:
    lk = cfg["leak"]
    a, b = lk["no_demand_window"].split("-")
    ta, tb = time.fromisoformat(a), time.fromisoformat(b)
    slot = timedelta(minutes=lk["slot_min"])
    st = cfg["state"]
    p_pid = pt(ctx, cfg.get("pressure_point", "ai8-01:p_tank"))
    local = now.astimezone(ctx["tz"])
    out = []
    for day in (local.date() - timedelta(days=1), local.date()):   # 昨夜和今夜两个时段
        w0 = datetime.combine(day, ta, ctx["tz"])
        w1 = datetime.combine(day if tb > ta else day + timedelta(days=1), tb, ctx["tz"])
        s0 = w0
        while s0 + slot <= min(w1, now):
            key = (ctx["id"], s0)
            if key not in cache.d:
                s1 = s0 + slot
                load, covers = {}, []
                for m in ctx["machines"]:
                    if m["p_pid"] is None:
                        continue
                    rkw = float(m["rated"].get("rated_kw", 37))
                    good, ld = c.execute(
                        f"SELECT coalesce(sum(dt) FILTER (WHERE quality = 'GOOD'), 0), "
                        "  coalesce(sum(dt) FILTER (WHERE quality = 'GOOD' AND value >= %(lk)s), 0) "
                        f"FROM (SELECT value, quality, {DT_SQL} AS dt FROM telemetry "
                        "  WHERE point_id = %(pid)s AND time >= %(t0)s AND time < %(t1)s) x",
                        {"lk": st["load_ratio"] * rkw, "pid": m["p_pid"], "t0": s0, "t1": s1,
                         "cap": diag.gap_cap_s(m.get("iv"))}).fetchone()
                    load[m["code"]] = float(ld)
                    covers.append(float(good) / slot.total_seconds())
                pavg = c.execute("SELECT avg(value) FROM telemetry WHERE point_id = %s AND quality = 'GOOD' "
                                 "AND time >= %s AND time < %s", (p_pid, s0, s1)).fetchone()[0] if p_pid else None
                cache.d[key] = LeakSlot(start=s0.isoformat(), window_s=slot.total_seconds(),
                                        coverage=min(covers, default=0), load_s=load, pavg=pavg)
            out.append(cache.d[key])
            s0 += slot
    cache.prune(now - timedelta(days=3))
    return out


def compute(c, ctx: dict, cfg: dict, cache: SlotCache) -> dict:
    now = datetime.now(timezone.utc)
    refresh_hourly(c, ctx, cfg, now)
    tz = ctx["tz"]
    today = datetime.combine(now.astimezone(tz).date(), time(0), tz)
    p_pid = pt(ctx, cfg.get("pressure_point", "ai8-01:p_tank"))
    out_pid = pt(ctx, cfg.get("outlet_point", "ai8-01:p_outlet"))
    ss = cfg.get("sample_s", 1)

    def outlet_avg(t0):
        if not out_pid:
            return None
        return c.execute("SELECT avg(value) FROM telemetry WHERE point_id = %s AND quality = 'GOOD' AND time >= %s",
                         (out_pid, t0)).fetchone()[0]

    # 近 1 h：原始数据
    h0 = now - timedelta(hours=1)
    m1 = [machine_window(c, m, h0, now, cfg) for m in ctx["machines"]]
    w1h = diag.window_metrics(m1, pressure_window(c, p_pid, h0, now, ss), 3600, outlet_avg(h0))
    # 今日：小时聚合之和（今日 0 点按站时区，整点对齐）+ 今日压力分位数
    mt, _, _ = hourly_sum(c, ctx, today)
    wtd = diag.window_metrics(mt, pressure_window(c, p_pid, today, now, ss), (now - today).total_seconds(), outlet_avg(today))
    wtd["since"] = today.isoformat()
    # 每年浪费：近 N 天小时聚合外推
    days_cfg = cfg["assumptions"]["extrapolation_days"]
    mx, band_typ, first = hourly_sum(c, ctx, now - timedelta(days=days_cfg))
    win_s = (now - first).total_seconds() if first else 0
    leak = diag.leak_no_demand(leak_slots(c, ctx, cfg, now, cache),
                               {m.code: m.fad_m3min for m in mx}, cfg["leak"]["min_slot_coverage"])
    truth = None
    if leak and (k := sim_truth_leak_at_0_7(cfg, ctx["code"])) and leak.get("p_avg_mpa"):
        truth = k * leak["p_avg_mpa"] / 0.7
    waste = diag.waste_estimate(mx, band_typ, win_s, leak, cfg, win_s / 86400, truth) if win_s > 0 else None
    res = {"computed_at": now.astimezone(tz).isoformat(timespec="seconds"), "version": ALGO_VERSION,
           "1h": w1h, "today": wtd, "waste": waste}
    ss = [m for m in ctx["machines"] if m["rated"].get("drive") == "start_stop" and m["p_pid"]]
    if ss:
        res["start_stop"] = start_stop_section(c, ctx, cfg, ss[0], h0, now)
    return res


def start_stop_section(c, ctx: dict, cfg: dict, m: dict, t0: datetime, t1: datetime) -> dict:
    """启停式机（实验台）近 1 h：运行率、启停次数、平均充气时间、比功率估算、停机保压段泄漏、12 L 充气法排气量。"""
    ep = lambda t: t.timestamp()  # noqa: E731
    power = [(ep(t), v if q == "GOOD" else None) for t, v, q in c.execute(
        "SELECT time, value, quality FROM telemetry WHERE point_id = %s AND time >= %s AND time < %s ORDER BY time",
        (m["p_pid"], t0, t1)).fetchall()]
    p_pid = pt(ctx, cfg.get("pressure_point", "ai8-01:p_tank"))
    pressure = [] if not p_pid else [(ep(t), v) for t, v in c.execute(
        "SELECT time, value FROM telemetry WHERE point_id = %s AND quality = 'GOOD' AND time >= %s AND time < %s ORDER BY time",
        (p_pid, t0, t1)).fetchall()]
    patm = None
    if (apid := ctx["by_key"].get("p_atm_kpa")):
        patm = c.execute("SELECT avg(value) FROM telemetry WHERE point_id = %s AND quality = 'GOOD' AND time >= %s",
                         (apid, t0)).fetchone()[0]
    rated = m["rated"]
    ssc = cfg.get("start_stop") or {}
    vol = float(rated.get("tank_l", 12)) / 1000 + float(ssc.get("extra_volume_l", 0.4)) / 1000
    out = diag.start_stop_metrics(power, pressure, rated_kw=float(rated.get("rated_kw", 0.6)),
                                  stop_ratio=cfg["state"]["stop_ratio"], volume_m3=vol,
                                  p_atm_mpa=(patm or 101.325) / 1000, fad_assumed_m3min=rated.get("fad_m3min"),
                                  window_s=(t1 - t0).total_seconds(), hold_min_s=float(ssc.get("hold_min_s", 300)),
                                  sample_s=float(m.get("iv") or 1))
    out["machine"] = m["code"]
    out["p_atm_source"] = "实测（温湿度大气压变送器）" if patm else "标准大气压 101.325 kPa（无实测）"
    sim = site_simulator(ctx["code"])
    if sim:   # 模拟站：附模拟器真值（只用于检验估算误差；真机没有这一项）
        cmp_ = sim["compressor"]
        pavg = (out.get("leak") or {}).get("p_avg_mpa") or 0.65
        out["sim_truth"] = {"leak_lpm": round(sim["leak_lpm_at_0_7"] * pavg / 0.7, 3),
                            "fad_lpm_at_0_65": round(cmp_["fad_lpm_at_0"] * (1 - cmp_["fad_drop_per_mpa"] * 0.65), 1),
                            "volume_l": sim["tank_l"] + sim.get("pipe_l", 0)}
    return out


# ---------------- 告警 ----------------
def alarm_snapshot(c, ctx: dict, rules: dict, last_diag: dict | None) -> dict:
    snap: dict = {"gateways": {g: None for g in ctx["gateways"]}, "stale": {}}
    for gw, age in c.execute(
            "SELECT gateway_id, extract(epoch FROM now() - max(ts_recv)) FROM ingest_batch "
            "WHERE gateway_id = ANY(%s) AND ts_recv > now() - interval '1 hour' GROUP BY 1", (ctx["gateways"],)).fetchall():
        snap["gateways"][gw] = float(age)
    # 登记过周期的低频网关（99zzr，平时没有）：按最近采样时刻、3 倍周期判；它离线只压它自己名下设备的告警
    low = c.execute("SELECT id, extract(epoch FROM now() - live_at), grace_s FROM gateway_live WHERE id = ANY(%s) AND grace_s IS NOT NULL",
                    (ctx["gateways"],)).fetchall()
    if low:
        snap["gateways"].update({gw: None if age is None else float(age) for gw, age, _ in low})
        snap["low_freq"] = {gw: grace for gw, _, grace in low}
        snap["device_gateway"] = dict(c.execute("SELECT code, gateway_id FROM device WHERE station_id = %s AND gateway_id = ANY(%s)",
                                                (ctx["id"], list(snap["low_freq"]))).fetchall())
    # 登记后从未上报过数据的网关 = 接入中，不报「网关离线」（口径同管理平台网关状态，见 NEVER_REPORTED_SQL）
    if never := [g for g, a in snap["gateways"].items() if a is None]:
        for (gw,) in c.execute(f"SELECT g.id FROM gateway g WHERE g.id = ANY(%s) AND {NEVER_REPORTED_SQL}", (never,)).fetchall():
            snap["gateways"].pop(gw, None)
    if (ur := rules.get("unregistered_device")) and ctx["gateways"]:
        # 准入控制拒收（二期第 9 段）：窗口内有设备类拒收的设备；只看 ingest_reject，不看 REGISTRY_ENFORCE
        snap["rejects"] = {r[0]: {"gateway": r[1], "reasons": list(r[2]), "count": int(r[3])} for r in c.execute(
            "SELECT device_code, min(gateway_id), array_agg(DISTINCT reason ORDER BY reason), sum(count) FROM ingest_reject "
            "WHERE gateway_id = ANY(%s) AND point_key = '' AND reason IN ('device_unknown', 'device_wrong_gateway', 'device_unregistered') "
            "AND last_at > now() - make_interval(secs => %s) GROUP BY 1", (ctx["gateways"], ur.get("window_s", 600))).fetchall()}
    if rules.get("point_stale") or rules.get("lora_offline") or rules.get("sensor_open") or rules.get("plug_off"):
        stale_snapshot(c, ctx, rules, snap)
    if (pl := rules.get("pressure_low")) and (pid := pt(ctx, pl["point"])):
        snap["outlet_avg"] = c.execute(
            "SELECT avg(value) FROM telemetry WHERE point_id = %s AND quality = 'GOOD' "
            "AND time > now() - make_interval(secs => %s)", (pid, pl["avg_s"])).fetchone()[0]
        if pl.get("when") == "machine_running":
            snap["machines_running"] = machines_running(c, ctx)
    if last_diag and (h := last_diag.get("1h")):
        names = {m["code"]: m["name"] for m in ctx["machines"]}
        drives = {m["code"]: m["rated"].get("drive", "fixed") for m in ctx["machines"]}
        snap["window_s"] = h["window_s"]
        # 只看现在还在机器清单里的：上一次诊断结果最多旧一分钟，里面可能还有刚被移出的机器，
        # 不筛掉的话它的「加卸载频繁」在移出时刚被关掉，下一轮又会新开一条
        snap["machines"] = [{"id": m["id"], "name": names[m["id"]], "cycles": m["cycles"],
                             "drive": drives.get(m["id"], "fixed"),
                             "good_s": (m["coverage_pct"] or 0) / 100 * h["window_s"]} for m in h["machines"] if m["id"] in names]
        snap["band_mpa"] = h["pressure"]["band_mpa"]
        snap["band_samples"] = (h["pressure"]["coverage_pct"] or 0) / 100 * h["window_s"]
    return snap


def machines_running(c, ctx: dict, stop_ratio: float | None = None) -> bool | None:
    """站内空压机是否有一台在运行（给 pressure_low 的 when: machine_running）。口径同诊断：最近一条 GOOD 的电表功率
    ≥ stop_ratio × 额定（diag.yaml:state.stop_ratio）；新鲜度 = gap_cap_s(预期周期)。
    True = 至少一台运行，或站内没有带功率测点的机器（规则照常判）；False = 全部停机；None = 没有运行的、且有机器功率缺数。"""
    if stop_ratio is None:
        stop_ratio = float(load_yaml("diag.yaml")["state"]["stop_ratio"])
    ms = [m for m in ctx["machines"] if m.get("p_pid")]
    if not ms:
        return True
    unknown = False
    for m in ms:
        row = c.execute("SELECT value FROM telemetry WHERE point_id = %s AND quality = 'GOOD' "
                        "AND time > now() - make_interval(secs => %s) ORDER BY time DESC LIMIT 1",
                        (m["p_pid"], diag.gap_cap_s(m.get("iv")))).fetchone()
        if row is None or row[0] is None:
            unknown = True
        elif float(row[0]) >= stop_ratio * float(m["rated"].get("rated_kw", 37)):
            return True
    return None if unknown else False


_LORA: dict[str, float] | None = None


def stale_snapshot(c, ctx: dict, rules: dict, snap: dict) -> None:
    """测点超时（方案 v3 修订 §3.4）：候选 = 在用设备（没被移出项目）上 status 'active' 的测点（长期断数不会退出告警），
    阈值 = max(60, 3 × expected_interval_s)；最新一条是 BAD_OPEN / BAD_OVER 的算「传感器断线」不算超时；
    LoRa 设备（推送型模板）超时报「LoRa 设备离线」；插座 power_on 最新有效值 = 0 报「插座断电」。"""
    global _LORA
    if _LORA is None:
        _LORA = lora_templates()
    s = rules.get("point_stale") or {}
    min_s = float(s.get("max_age_s", STALE_MIN_S))
    rows = c.execute(
        "SELECT d.code, d.name, d.template, p.key, p.expected_interval_s, "
        "  (SELECT extract(epoch FROM now() - max(t.time)) FROM telemetry t WHERE t.point_id = p.id AND t.quality = 'GOOD' "
        "     AND t.time > now() - make_interval(secs => greatest(86400, 3 * p.expected_interval_s))), "   # 低频测点（阈值 > 24 h）回看到阈值
        "  l.quality, l.value, extract(epoch FROM now() - l.time), m.code, m.name "
        "FROM point p JOIN device d ON d.id = p.device_id LEFT JOIN device m ON m.id = p.measures_device_id "
        "LEFT JOIN LATERAL (SELECT time, quality, value FROM telemetry t WHERE t.point_id = p.id "
        "  AND t.time > now() - interval '10 minutes' ORDER BY time DESC LIMIT 1) l ON true "
        f"WHERE d.station_id = %s AND p.status = 'active' AND {IN_USE.format(d='d')} "
        # 自定义点（x_，P2-32）只显示和画曲线，不参与诊断和告警（超时、传感器断线都不判）
        r"AND p.key NOT LIKE 'x\_%%' "
        # 测点量的那台设备已移出（通道型模块上接着它的传感器）：这一路也不判。传感器断线告警的对象是被测设备，
        # 不排除的话移出时刚关掉的告警下一轮又会开一条
        f"AND (m.id IS NULL OR {IN_USE.format(d='m')}) "
        # 挂在从未上报过的网关（接入中）下的测点不算超时，同 alarm_snapshot 不报网关离线
        f"AND NOT EXISTS (SELECT 1 FROM gateway g WHERE g.id = d.gateway_id AND {NEVER_REPORTED_SQL}) "
        "ORDER BY d.code, p.key", (ctx["id"],)).fetchall()
    for dev, dname, tmpl, key, iv, age, lq, lv, lage, mcode, mname in rows:
        thr = max(min_s, 3 * float(iv or 1))
        age = None if age is None else float(age)
        # 只有上报周期类测点（预期周期 ≤ 模板上报周期）判 LoRa 在线 / 离线；低频测点走下面的「测点无数据」
        cadence = tmpl in _LORA and float(iv or 1) <= _LORA[tmpl]
        if lq in ("BAD_OPEN", "BAD_OVER") and lage is not None and float(lage) <= thr:
            subj = mcode or f"{dev}:{key}"
            snap.setdefault("open", {})[subj] = {"name": mname or dname, "point": f"{dev}:{key}", "q": lq,
                                                "value": lv, "age_s": age}   # 持续时间 ≈ 距最后一条 GOOD
            continue
        if key == "power_on" and lq == "GOOD" and lv is not None and float(lv) < 0.5 and age is not None and age <= thr:
            snap.setdefault("plug_off", {})[dev] = {"name": dname}
        if age is not None and age <= thr:
            continue
        if cadence:
            x = snap.setdefault("lora_stale", {}).setdefault(dev, {"name": dname, "age_s": age, "thr": thr})
            if age is None or (x["age_s"] is not None and age > x["age_s"]):
                x["age_s"] = age
            x["thr"] = max(x["thr"], thr)
            if key == "rssi_dbm" and lv is not None:
                x["rssi"] = float(lv)
            continue
        snap["stale"].setdefault(dev, []).append(key)
        snap.setdefault("stale_thr", {})[dev] = max(snap.get("stale_thr", {}).get(dev, 0), thr)
    if (snap.get("lora_stale")):   # 最后一次 RSSI（可能已超出 10 min 窗口）
        for dev, x in snap["lora_stale"].items():
            if "rssi" not in x:
                r_ = c.execute("SELECT t.value FROM telemetry t JOIN point p ON p.id = t.point_id JOIN device d ON d.id = p.device_id "
                               "WHERE d.station_id = %s AND d.code = %s AND p.key = 'rssi_dbm' AND t.time > now() - interval '24 hours' "
                               "ORDER BY t.time DESC LIMIT 1", (ctx["id"], dev)).fetchone()
                if r_:
                    x["rssi"] = float(r_[0])


# 别的进程开 / 关的规则（configd 的 config_push_failed、ota_failed）：诊断任务不评估它们，也不能按「条件不成立」把它们恢复掉
EXTERNAL_RULES = ("config_push_failed", "gateway_new_ip", "gateway_hw_serial_dup", "ota_failed")


def open_alarms(c, ctx: dict) -> dict[tuple[str, str], int]:
    """本站未恢复的告警。排除别的进程管的 EXTERNAL_RULES，也排除规则线程（自动化 A 期，rule = 'ur_<id>'）的告警：
    它们不在本线程的判定里，不排除会被当成「条件不成立」在 clear_after_s 后恢复掉（设计 §4.3）。"""
    return {(r[1], r[2]): r[0] for r in c.execute(
        "SELECT id, rule, subject FROM alarm WHERE station_id = %s AND ended_at IS NULL AND rule <> ALL(%s) "
        r"AND rule NOT LIKE 'ur\_%%'",
        (ctx["id"], list(EXTERNAL_RULES))).fetchall()}


def apply_alarms(c, ctx: dict, active: dict, open_rows: dict, last_true: dict, now_mono: float,
                 rules: dict | None = None, first_true: dict | None = None, merge_window_s: float = 0) -> list[str]:
    """开 / 更新 / 恢复告警。防抖（审查 E5）：
    - 最短持续时间：条件连续成立 rules[rule].min_duration_s 秒才开（first_true 记录第一次成立的时刻）
    - 恢复：条件连续不成立 rules[rule].clear_after_s 秒（缺省 30 s）才写恢复；恢复阈值的滞回在 diag.eval_alarms 里
    - 合并：恢复后 merge_window_s 秒内同一 规则+对象 再触发 → 重新打开原告警（不新建一条）。只看最近恢复的那一条：
      它未关闭（或是提示级恢复时系统自动关闭的 auto_recovered）才重开；已被人工关闭 / legacy / expired 的 → 新建一条，
      prev_alarm_id 指向它（第 16 段）。FOR UPDATE 与关闭接口的 SELECT … FOR UPDATE 互斥。
    生命周期的其余部分在 99zc 的 alarm 触发器里，不在这里：提示级恢复自动关闭（alarm_level.auto_close）、重开时 repeat_count + 1
    并清空自动关闭字段、suppressed（触发时落在维护窗口内）、device_id（按 subject 匹配本站设备）、alarm_event 时间线。
    返回本轮动作日志（测试用）。"""
    rules, first_true = rules or {}, first_true if first_true is not None else {}
    acts = []
    for k in active:
        last_true[k] = now_mono
    for k in [k for k in first_true if k not in active]:
        first_true.pop(k, None)
    for (rule, subj), a in active.items():
        if (rule, subj) in open_rows:
            c.execute("UPDATE alarm SET severity = %s, title = %s, descr = %s, value = %s, threshold = %s, "
                      "updated_at = now() WHERE id = %s",
                      (a["severity"], a["title"], a["desc"], a["value"], a["threshold"], open_rows[(rule, subj)]))
            continue
        t0 = first_true.setdefault((rule, subj), now_mono)
        if now_mono - t0 < float((rules.get(rule) or {}).get("min_duration_s", 0)):
            continue   # 还没持续够最短时间
        module = (rules.get(rule) or {}).get("_module") or RULE_MODULE.get(rule, "aircomp")
        if alarm_write.open_or_reopen(c, ctx, rule, subj, a, merge_window_s, module) == "reopen":
            acts.append(f"reopen {rule}/{subj}")
            log.info("alarm reopen (merged) %s/%s", rule, subj)
        else:
            acts.append(f"open {rule}/{subj}")
            log.info("alarm open %s/%s: %s %s", rule, subj, a["title"], a["desc"])
    for k, aid in open_rows.items():
        clear_s = float((rules.get(k[0]) or {}).get("clear_after_s", CLEAR_AFTER_S))
        if k not in active and now_mono - last_true.get(k, 0) >= clear_s:
            alarm_write.clear(c, aid)
            last_true.pop(k, None)
            acts.append(f"clear {k[0]}/{k[1]}")
            log.info("alarm clear %s/%s", *k)
    return acts


# ---------------- 线程 ----------------
class Worker:
    """stations=None（默认）：每轮查询所有有数据的站；传入 [(tenant, code), ...] 则只跑这些站（测试用）。"""

    def __init__(self, pool, stations: list[tuple[str, str]] | None = None):
        self.pool, self.fixed = pool, stations
        self.stop = threading.Event()
        self.cfg = load_yaml("diag.yaml")
        self.rules = load_yaml("alarm-rules.yaml")   # eval_interval_s、merge_window_s 仍读 YAML
        from .alarm_rules import Source
        self.rule_source = Source(pool)                # 规则本身：ALARM_RULES_SOURCE = yaml（缺省）| db（第 15 段）
        self.rule_fp: dict[tuple[str, str], dict] = {}  # 每站各规则的生效参数指纹（参数变了 → 防抖清零）
        self.latest: dict[tuple[str, str], dict] = {}
        self.cache = SlotCache()
        self.late_retry: dict[tuple[str, str], float] = {}   # 补传重算出错的站 → 这个时刻（monotonic）之后再试
        self.late_bad: dict = {}   # 站 → {算出错的小时: 什么时候再试}
        self.last_true: dict[tuple[str, str], dict] = {}
        self.first_true: dict[tuple[str, str], dict] = {}
        self.snap_day = None   # 运营概览每日快照：本进程已写过的那天（北京时间）
        self.thread = threading.Thread(target=self.run, name="diag", daemon=True)

    def start(self):
        self.thread.start()

    def shutdown(self):
        self.stop.set()
        self.thread.join(timeout=5)

    def _locked(self, c, key: int) -> bool:
        return c.execute("SELECT pg_try_advisory_xact_lock(%s)", (key,)).fetchone()[0]

    def stations(self) -> list[tuple[str, str]]:
        if self.fixed is not None:
            return self.fixed
        with self.pool.connection() as c:
            return active_stations(c)

    def run_diag(self):
        """每站一个 autocommit 连接：读查询不包长事务（不长期持有 device / gateway 等表的共享锁，部署迁移的 ALTER 能拿到锁）；
        并发互斥用会话级诊断锁（与 rebuild_hourly 的事务级锁同一键，互斥）；只有写 diag_result 两句放一个短事务。"""
        for st in self.stations():
            t0 = _time.monotonic()
            try:
                with self.pool.connection() as c:
                    if not c.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_DIAG,)).fetchone()[0]:
                        return
                    try:
                        c.execute("SELECT set_config('statement_timeout', %s, false)", (DIAG_STATEMENT_TIMEOUT,))
                        ctx = station_ctx(c, *st)
                        module = scene_mod.module_of(ctx["code"])
                        if module == "chiller":   # 场景模块站：模块自己的诊断（不跑空压站口径，Codex 1）
                            from . import scene_chiller
                            res = scene_chiller.compute(c, ctx["id"], scene_mod.load_scene(ctx["code"]))
                        elif module != scene_mod.DEFAULT_MODULE:
                            continue
                        else:
                            res = compute(c, ctx, self.cfg, self.cache)
                        with c.transaction():
                            c.execute("INSERT INTO diag_result (tenant_id, station_id, version, result, module) "
                                      "VALUES (%s, %s, %s, %s, %s)", (ctx["tenant"], ctx["id"], ALGO_VERSION, _json(res), module))
                            c.execute("DELETE FROM diag_result WHERE station_id = %s AND computed_at < now() - interval '7 days'",
                                      (ctx["id"],))
                        self.run_late(c, st, ctx, module)
                    finally:
                        _diag_cleanup(c)
            except psycopg.errors.QueryCanceled:
                log.warning("diag %s/%s 有查询超过 %s，跳过本轮", *st, DIAG_STATEMENT_TIMEOUT)
                continue
            except Exception:  # noqa: BLE001  一个站出错不影响其他站
                log.exception("diag %s/%s failed", *st)
                continue
            self.latest[st] = res
            log.info("diag %s/%s done in %.2fs", *st, _time.monotonic() - t0)

    def run_late(self, c, st: tuple[str, str], ctx: dict, module: str):
        """补传重算放在这一轮的结果写完之后；出错只记日志，这个站隔一会儿再试，不影响正常诊断。"""
        if _time.monotonic() < self.late_retry.get(st, 0.0):
            return
        try:
            if module != scene_mod.DEFAULT_MODULE:   # 场景模块站不用 diag_hourly（直接读 telemetry_1m），清掉就行
                c.execute("DELETE FROM diag_late_hour WHERE station_id = %s", (ctx["id"],))
            elif (n := run_late(c, ctx, self.cfg, self.cache, bad=self.late_bad.setdefault(st, {}))):
                log.info("diag %s/%s: %d late hours recomputed", *st, n)
        except Exception:  # noqa: BLE001
            self.late_retry[st] = _time.monotonic() + LATE_BACKOFF_S
            log.exception("diag %s/%s late hours failed, retry in %d s", *st, LATE_BACKOFF_S)

    def alarm_stations(self) -> list[tuple[str, str]]:
        if self.fixed is not None:
            return self.fixed
        with self.pool.connection() as c:
            return alarm_stations(c)

    def run_alarms(self):
        from .alarm_rules import changed_rules, fingerprint, reset_debounce
        snap, fresh = self.rule_source.snapshot()   # 一轮各站共用一份快照
        for st in self.alarm_stations():
            try:
                with self.pool.connection() as c, c.transaction():
                    if not self._locked(c, LOCK_ALARM):
                        return
                    # 先拿这个站的互斥锁再取数（见 lock_alarm_eval）：拿到之后读到的设备状态，到这一轮写完之前不会被移出接口改掉
                    c.execute("SELECT pg_advisory_xact_lock(%s, id::int) FROM station WHERE tenant_id = %s AND code = %s",
                              (ALARM_STATION_LOCK, *st))
                    ctx = station_ctx(c, *st)
                    lt = self.last_true.setdefault(st, {})
                    open_rows = open_alarms(c, ctx)
                    for k in open_rows:          # 进程重启后，已开的告警也要先满 30 s 不成立才恢复
                        lt.setdefault(k, _time.monotonic())
                    rules = rules_for(snap, ctx["code"])
                    if fresh:   # 回退值（读库失败）不拿来判断参数变了
                        fp = fingerprint(rules)
                        reset_debounce(changed_rules(self.rule_fp.get(st), fp), self.first_true.setdefault(st, {}), lt,
                                       set(open_rows), _time.monotonic())
                        self.rule_fp[st] = fp
                    now_snap = alarm_snapshot(c, ctx, rules, self.latest.get(st))
                    active, low = diag.eval_alarms(now_snap, rules, set(open_rows)), now_snap.get("low_freq") or {}
                    sc = scene_mod.load_scene(ctx["code"]) if scene_mod.module_of(ctx["code"]) != scene_mod.DEFAULT_MODULE else None
                    # 网关离线时不评估模块规则（全是缺数）；低频网关离线只缺它自己那几个点，用到的规则按缺数算「未知」，别的照判
                    if sc and not any(k[0] == "gateway_offline" and k[1] not in low for k in active):
                        env = scene_mod.latest_env(c, ctx["id"], sc)
                        sa, unknown = scene_mod.eval_alarms(sc, env, set(open_rows), scene_mod.staging_recent(c, ctx["id"], sc))
                        active.update(sa)
                        for k in unknown & set(open_rows):   # 三态：缺数 / 不判时已开的保持（不恢复，Codex 7）
                            lt[k] = _time.monotonic()
                    apply_alarms(c, ctx, active, open_rows, lt, _time.monotonic(), rules=rules,
                                 first_true=self.first_true.setdefault(st, {}),
                                 merge_window_s=float(self.rules.get("merge_window_s", 0)))
            except Exception:  # noqa: BLE001
                log.exception("alarms %s/%s failed", *st)

    def run_snapshot(self):
        """运营概览每日快照（newco/overview.py）：每小时检查一次，每天第一次检查时写当天（重启后再写 = DO NOTHING，当天先写的为准）。"""
        if self.fixed is not None:   # 测试用的固定站点模式不写快照
            return
        from . import overview
        day = overview.today()
        if self.snap_day == day:
            return
        with self.pool.connection() as c:
            n = overview.write_snapshot(c, day)
        self.snap_day = day
        log.info("overview snapshot %s: %d stations", day, n)

    def run_lifecycle(self):
        """告警归档 + 维护窗口到期解除屏蔽（newco/alarm_lifecycle.py），每 60 秒一轮；多进程靠事务级锁只跑一个（锁只拿一次）。
        两步各一个嵌套事务（保存点）：一步报错只回滚它自己、记日志，另一步照常执行并随外层事务提交。"""
        if self.fixed is not None:   # 测试用的固定站点模式不跑（同 run_snapshot）
            return
        from . import alarm_lifecycle as AL
        n = m = 0
        with self.pool.connection() as c, c.transaction():
            if not self._locked(c, LOCK_LIFECYCLE):
                return
            try:
                with c.transaction():
                    n = AL.archive_expired(c, AL.archive_days())
            except Exception:  # noqa: BLE001  归档出错不挡解除屏蔽
                log.exception("alarm lifecycle: archive_expired failed")
            try:
                with c.transaction():
                    m = AL.unsuppress_expired(c)
            except Exception:  # noqa: BLE001  解除屏蔽出错不挡归档提交
                log.exception("alarm lifecycle: unsuppress_expired failed")
        if n or m:
            log.info("alarm lifecycle: %d expired, %d unsuppressed", n, m)

    def run(self):
        # 先算诊断（告警里的加卸载频繁/压力带要用它），再评估告警
        jobs = [[0.0, self.run_diag, self.cfg["interval_s"]], [0.0, self.run_alarms, self.rules["eval_interval_s"]],
                [0.0, self.run_snapshot, 3600], [0.0, self.run_lifecycle, 60]]
        while not self.stop.is_set():
            for job in jobs:
                due, fn, every = job
                now = _time.monotonic()
                if now >= due:
                    job[0] = now + every
                    try:
                        fn()
                    except Exception:  # noqa: BLE001  后台任务不能把 api 带崩
                        log.exception("%s failed", fn.__name__)
            self.stop.wait(1)


def _json(obj):
    from psycopg.types.json import Jsonb
    return Jsonb(obj)


def rebuild_hourly(c, tenant: str, code: str, days: float, cfg: dict | None = None, batch_h: int = 24,
                   log_fn=None) -> int:
    """口径变更后回填某站最近 days 天的 diag_hourly（例如 11-14 启停机 cycles 改为 1 s 原始数据的启动次数）。
    分批提交（默认每 24 小时一批、各自一个事务 + 诊断锁）：不长时间占锁 / 锁行，后台诊断任务在批与批之间照常跑。
    c 必须是 autocommit 连接。返回重算的小时数。"""
    cfg = cfg or load_yaml("diag.yaml")
    now = datetime.now(timezone.utc)
    h, total = _hour(now - timedelta(days=days)), 0
    while h <= now:
        h1 = h + timedelta(hours=batch_h)
        with c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_DIAG,))
            ctx = station_ctx(c, tenant, code)
            n = refresh_hourly(c, ctx, cfg, datetime.now(timezone.utc), since=h, until=h1)
        total += n
        if log_fn:
            log_fn(f"  {h.isoformat(timespec='minutes')} 起 {n} 小时已提交")
        h = h1
    return total


if __name__ == "__main__":   # python -m newco.diag_task rehour t-demo st-lab-01 14   （在 api 容器里跑，用 api 库账号）
    import os
    import sys

    from psycopg import connect
    from psycopg.conninfo import make_conninfo

    if len(sys.argv) != 5 or sys.argv[1] != "rehour":
        sys.exit("用法：python -m newco.diag_task rehour <tenant> <station_code> <days>")
    with connect(make_conninfo(host=os.environ.get("DB_HOST", "db"), dbname=os.environ.get("DB_NAME", "newco"),
                               user=os.environ.get("DB_USER", "newco_api"), password=os.environ.get("DB_PASSWORD", "")),
                 autocommit=True) as conn:
        n = rebuild_hourly(conn, sys.argv[2], sys.argv[3], float(sys.argv[4]), log_fn=print)
        print(f"rehour {sys.argv[3]}: {n} 小时")
