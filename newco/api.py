"""api（第 1 周最简版）：查测点和最近 N 分钟原始时序。只读数据库账号，按 tenant 过滤（方案 4.3）。

GET /api/health
GET /api/stations
GET /api/points
GET /api/series?points=meter-c1:p_total,ai8-01:p_tank&minutes=10
GET /api/latest
GET /api/overview                 总览（含 diag 近 1 h / 今日指标、waste 每年浪费估算、今日 alarms）
POST /api/alarms/{id}/ack         告警确认（记确认时间和确认人）
POST /api/auth/login              {"username","password"} → 设置会话 cookie；失败 401，限流 429
POST /api/auth/logout             删除会话、清 cookie
GET  /api/auth/me                 当前用户名、角色、管辖范围

鉴权：除 /api/auth/login 和 /api/health 外，所有 /api/* 都要有效会话 cookie，否则 401（见 newco/auth.py）。

后台任务（newco/diag_task.py，api 进程内的线程）：每 60 s 诊断计算写 diag_result，每 10 s 评估告警写 alarm。
环境变量 DIAG_WORKER=0 可关闭（例如以后 api 起多个副本时只留一个跑）。
"""
from __future__ import annotations

import logging
import os
import threading
import time as _time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import auth
from .diag_task import Worker
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool

TENANT = os.environ.get("TENANT_ID", "t-demo")
STATION = os.environ.get("STATION_CODE", "st-demo-01")

# 测点 = 站 code + 设备 code + key；所有查询都带 tenant 过滤
POINT_SQL = ("SELECT p.id, d.code, p.key, p.unit FROM point p JOIN device d ON d.id = p.device_id "
             "JOIN station s ON s.id = d.station_id WHERE p.tenant_id = %s AND s.code = %s")

pool = ConnectionPool(
    make_conninfo(host=os.environ.get("DB_HOST", "db"), dbname=os.environ.get("DB_NAME", "newco"),
                  user=os.environ.get("DB_USER", "newco_api"), password=os.environ.get("DB_PASSWORD", "")),
    min_size=1, max_size=4, open=False, kwargs={"autocommit": True})


@asynccontextmanager
async def lifespan(_app):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    pool.open()
    worker = Worker(pool, TENANT, [STATION]) if os.environ.get("DIAG_WORKER", "1") != "0" else None
    if worker:
        worker.start()
    yield
    if worker:
        worker.shutdown()
    pool.close()


# 公网可访问的验证页，不开 /docs
app = FastAPI(title="newco api", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


# =====================================================================
# 登录 / 会话
# =====================================================================
PUBLIC_PATHS = {"/api/auth/login", "/api/health"}
limiter = auth.FailLimiter()


def _session_user(token: str | None) -> dict | None:
    if not token or len(token) > 200:
        return None
    with pool.connection() as c:
        r = c.execute(
            "SELECT u.id, u.login, u.display_name, u.tenant_id FROM auth_session s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = %s AND s.expires_at > now() AND u.status = 'active'",
            (auth.token_hash(token),)).fetchone()
    return None if r is None else {"id": r[0], "login": r[1], "display_name": r[2], "tenant_id": r[3]}


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in PUBLIC_PATHS:
        user = await run_in_threadpool(_session_user, request.cookies.get(auth.COOKIE))
        if user is None:
            return JSONResponse({"detail": "not authenticated"}, status_code=401)
        request.state.user = user
    return await call_next(request)


def _me(c, user: dict) -> dict:
    rows = c.execute(
        "SELECT us.role, r.name, us.tenant_id, t.name, o.name, st.code, st.name FROM user_scopes us "
        "JOIN roles r ON r.code = us.role LEFT JOIN tenant t ON t.id = us.tenant_id "
        "LEFT JOIN org_unit o ON o.id = us.org_unit_id LEFT JOIN station st ON st.id = us.station_id "
        "WHERE us.user_id = %s ORDER BY us.id", (user["id"],)).fetchall()
    scopes = []
    for role, role_name, tid, tname, ou, st_code, st_name in rows:
        if role == "platform_admin":
            kind, label = "platform", "全部（整个平台）"
        elif st_code:
            kind, label = "station", f"{tname} / {st_name}"
        elif ou:
            kind, label = "org_unit", f"{tname} / {ou}（含下级）"
        else:
            kind, label = "tenant", f"{tname}（整个租户）"
        scopes.append({"role": role, "role_name": role_name, "kind": kind, "tenant_id": tid,
                       "org_unit": ou, "station": st_code, "label": label})
    return {"username": user["login"], "display_name": user["display_name"], "tenant_id": user["tenant_id"],
            "roles": sorted({s["role"] for s in scopes}), "scopes": scopes}


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


@app.post("/api/auth/login")
def login(body: LoginBody, request: Request):
    ip, uname = auth.client_ip(request), body.username.strip()
    keys = (("ip", ip), ("user", uname.lower()))
    wait = limiter.retry_after(*keys)
    if wait:
        return JSONResponse({"detail": "too many failed attempts", "retry_after_s": wait}, status_code=429,
                            headers={"Retry-After": str(wait)})
    with pool.connection() as c:
        r = c.execute("SELECT id, login, display_name, tenant_id, password_hash FROM users "
                      "WHERE login = %s AND status = 'active'", (uname,)).fetchone()
        ok = auth.verify_password(r[4] if r else None, body.password)
        if not ok:
            limiter.fail(*keys)
            return JSONResponse({"detail": "invalid username or password"}, status_code=401)
        limiter.reset(("user", uname.lower()))
        user = {"id": r[0], "login": r[1], "display_name": r[2], "tenant_id": r[3]}
        token = auth.new_token()
        c.execute("DELETE FROM auth_session WHERE expires_at < now()")
        c.execute("INSERT INTO auth_session (token_hash, user_id, expires_at, ip) "
                  "VALUES (%s, %s, now() + make_interval(secs => %s), %s)",
                  (auth.token_hash(token), user["id"], auth.SESSION_HOURS * 3600, ip))
        c.execute("UPDATE users SET last_login_at = now() WHERE id = %s", (user["id"],))
        me = _me(c, user)
    resp = JSONResponse(me)
    resp.set_cookie(auth.COOKIE, token, max_age=int(auth.SESSION_HOURS * 3600), path="/",
                    httponly=True, secure=auth.COOKIE_SECURE, samesite="lax")
    return resp


@app.post("/api/auth/logout")
def logout(request: Request):
    token = request.cookies.get(auth.COOKIE)
    if token:
        with pool.connection() as c:
            c.execute("DELETE FROM auth_session WHERE token_hash = %s", (auth.token_hash(token),))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/", httponly=True, secure=auth.COOKIE_SECURE, samesite="lax")
    return resp


@app.get("/api/auth/me")
def me(request: Request):
    with pool.connection() as c:
        return _me(c, request.state.user)


@app.get("/api/health")
def health():
    with pool.connection() as c:
        c.execute("SELECT 1")
    return {"ok": True}


@app.get("/api/points")
def points(station: str = STATION):
    with pool.connection() as c:
        rows = c.execute(POINT_SQL + " ORDER BY 2, 3", (TENANT, station)).fetchall()
    return [{"id": r[0], "device": r[1], "key": r[2], "unit": r[3]} for r in rows]


@app.get("/api/stations")
def stations():
    """组织树下的站（含 org_unit 路径），后续看板选站用。"""
    with pool.connection() as c:
        rows = c.execute(
            "WITH RECURSIVE path AS ("
            "  SELECT id, parent_id, name::text AS path FROM org_unit WHERE tenant_id = %s AND parent_id IS NULL"
            "  UNION ALL SELECT o.id, o.parent_id, path.path || ' / ' || o.name FROM org_unit o"
            "  JOIN path ON o.parent_id = path.id WHERE o.tenant_id = %s) "
            "SELECT s.code, s.name, path.path FROM station s JOIN path ON path.id = s.org_unit_id "
            "WHERE s.tenant_id = %s ORDER BY 1", (TENANT, TENANT, TENANT)).fetchall()
    return [{"code": r[0], "name": r[1], "org_path": r[2]} for r in rows]


@app.get("/api/series")
def series(points: str = Query(..., description="逗号分隔的 device:key"),
           minutes: int = Query(10, ge=1, le=60), station: str = STATION):
    wanted = [p.strip() for p in points.split(",") if p.strip()]
    if not wanted or len(wanted) > 10:
        raise HTTPException(400, "1-10 points")
    out = {}
    with pool.connection() as c:
        for w in wanted:
            dev, _, key = w.partition(":")
            row = c.execute(POINT_SQL + " AND d.code = %s AND p.key = %s", (TENANT, station, dev, key)).fetchone()
            if row is None:
                out[w] = {"unit": None, "data": []}
                continue
            data = c.execute(
                "SELECT (extract(epoch FROM time) * 1000)::bigint, value, quality FROM telemetry "
                "WHERE point_id=%s AND time > now() - make_interval(mins => %s) ORDER BY time",
                (row[0], minutes)).fetchall()
            out[w] = {"unit": row[3], "data": [list(d) for d in data]}
    return {"minutes": minutes, "series": out}


@app.get("/api/latest")
def latest(station: str = STATION):
    with pool.connection() as c:
        rows = c.execute(
            "SELECT d.code, p.key, p.unit, l.time, l.value, l.quality FROM point p "
            "JOIN device d ON d.id = p.device_id JOIN station s ON s.id = d.station_id "
            "CROSS JOIN LATERAL (SELECT time, value, quality FROM telemetry t WHERE t.point_id = p.id "
            "AND t.time > now() - interval '5 minutes' ORDER BY time DESC LIMIT 1) l "
            "WHERE p.tenant_id = %s AND s.code = %s ORDER BY 1, 2", (TENANT, station)).fetchall()
    return [{"device": r[0], "key": r[1], "unit": r[2], "time": r[3].isoformat(), "value": r[4], "quality": r[5]}
            for r in rows]


# =====================================================================
# 前端 v1 接口（约定见 web/README.md）
# =====================================================================
SITE_POINTS = {"site:p_total": ("p_total", "kW")}  # 站级虚拟点 = 本站所有电表同名测点之和


def _meter_points(c, station: str, key: str) -> list[int]:
    rows = c.execute(POINT_SQL + " AND d.kind = 'meter' AND p.key = %s", (TENANT, station, key)).fetchall()
    return [r[0] for r in rows]


def _bucket_s(minutes: int) -> int:
    # 降采样：≤10 min 原始 1 s；≤60 min 2 s；更长 1 min（连续聚合第 3 周做，这里先直接 time_bucket 原始数据）
    return 1 if minutes <= 10 else 2 if minutes <= 60 else 60


@app.get("/api/points/{point_id}/series")
def point_series(point_id: str, minutes: int = Query(60, ge=1, le=1440), since: int | None = None,
                 station: str = STATION):
    with pool.connection() as c:
        if point_id in SITE_POINTS:
            key, unit = SITE_POINTS[point_id]
            ids = _meter_points(c, station, key)
        else:
            dev, _, key = point_id.partition(":")
            row = c.execute(POINT_SQL + " AND d.code = %s AND p.key = %s", (TENANT, station, dev, key)).fetchone()
            if row is None:
                raise HTTPException(404, f"unknown point {point_id}")
            ids, unit = [row[0]], row[3]
        bucket = _bucket_s(minutes)
        if not ids:
            return {"point_id": point_id, "unit": unit, "interval_s": bucket, "data": []}
        # 内层：每个采样时刻一行；虚拟点要求所有分量都 GOOD 才算 GOOD（否则缺一台机的和会误导）
        # 外层：time_bucket 后只对 GOOD 样本求均值
        data = c.execute(
            "WITH s AS ("
            "  SELECT time, sum(value) FILTER (WHERE quality = 'GOOD') AS v,"
            "         CASE WHEN count(*) FILTER (WHERE quality = 'GOOD') = %(n)s THEN 'GOOD'"
            "              WHEN count(*) = 1 THEN min(quality) ELSE 'UNCERTAIN' END AS q"
            "  FROM telemetry WHERE point_id = ANY(%(ids)s)"
            "    AND time > now() - make_interval(mins => %(m)s)"
            "    AND (%(since)s::bigint IS NULL OR time > to_timestamp(%(since)s::bigint / 1000.0))"
            "  GROUP BY time) "
            "SELECT (extract(epoch FROM time_bucket(make_interval(secs => %(b)s), time)) * 1000)::bigint AS t,"
            "       avg(v) FILTER (WHERE q = 'GOOD'),"
            "       CASE WHEN bool_or(q = 'GOOD') THEN 'GOOD' ELSE min(q) END "
            "FROM s GROUP BY t ORDER BY t",
            {"n": len(ids), "ids": ids, "m": minutes, "since": since, "b": bucket}).fetchall()
    return {"point_id": point_id, "unit": unit, "interval_s": bucket,
            "data": [[t, None if v is None else round(v, 4), q] for t, v, q in data]}


# ---------- /api/overview ----------
# 机组状态暂按电表功率阈值判定（第 3 周换成正式的状态判定 compressor_state）：
#   P ≥ 60% 额定 → LOAD；5% ≤ P < 60% → UNLOAD；P < 5% → STOP；电表无有效数据 → UNKNOWN
LOAD_RATIO, STOP_RATIO = 0.60, 0.05
LAST_1H, LAST_24H = "now() - interval '1 hour'", "now() - interval '24 hours'"
ONLINE_S = 15
_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()


def _cached(key: str, ttl: float, fn):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and _time.monotonic() - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (_time.monotonic(), val)
    return val


def _station_meta(c, station: str) -> dict:
    st = c.execute(
        "SELECT s.id, s.code, s.name, s.timezone, s.org_unit_id, t.name FROM station s JOIN tenant t ON t.id = s.tenant_id "
        "WHERE s.tenant_id = %s AND s.code = %s", (TENANT, station)).fetchone()
    if st is None:
        raise HTTPException(404, f"unknown station {station}")
    sid, code, name, tz, ou, tenant_name = st
    path = [r[0] for r in c.execute(
        "WITH RECURSIVE up AS (SELECT id, parent_id, name, 0 AS depth FROM org_unit WHERE id = %s "
        "UNION ALL SELECT o.id, o.parent_id, o.name, up.depth + 1 FROM org_unit o JOIN up ON o.id = up.parent_id) "
        "SELECT name FROM up ORDER BY depth DESC", (ou,)).fetchall()]
    # 空压机 + 计量它的电表的 p_total / energy 测点
    machines = c.execute(
        "SELECT cpr.code, cpr.name, cpr.rated, "
        "  (SELECT p.id FROM point p WHERE p.device_id = m.id AND p.key = 'p_total'), "
        "  (SELECT p.id FROM point p WHERE p.device_id = m.id AND p.key = 'energy_imp_kwh') "
        "FROM device cpr LEFT JOIN device m ON m.measures_device_id = cpr.id AND m.kind = 'meter' "
        "WHERE cpr.station_id = %s AND cpr.kind = 'compressor' ORDER BY cpr.code", (sid,)).fetchall()
    gws = [r[0] for r in c.execute("SELECT id FROM gateway WHERE station_id = %s", (sid,)).fetchall()]
    pts = {r[1] + ":" + r[2]: r[0] for r in c.execute(POINT_SQL, (TENANT, station)).fetchall()}
    return {"id": sid, "code": code, "name": name, "tz": tz, "path": [tenant_name, *path, name],
            "gateways": gws, "points": pts,
            "machines": [{"code": m[0], "name": m[1], "rated": m[2], "p_pid": m[3], "e_pid": m[4]} for m in machines]}


def _state_sql(p_pid: int, rated_kw: float, interval_sql: str, extra: str = "") -> str:
    # 只拼接内部常量和数值（int/float），不拼接用户输入
    return (f"SELECT time, CASE WHEN quality <> 'GOOD' THEN NULL "
            f"WHEN value >= {LOAD_RATIO * rated_kw} THEN 1 WHEN value >= {STOP_RATIO * rated_kw} THEN 2 ELSE 0 END AS st, "
            f"value FROM telemetry WHERE point_id = {int(p_pid)} AND time > {interval_sql} {extra}")


def _machine_stats(c, m: dict, today_start: datetime) -> dict:
    """近 1 h 加载/卸载秒数、加卸载次数、电量；今日运行时长；最近一次停机时刻。按 1 s 采样计。"""
    if m["p_pid"] is None:
        return {}
    rated = float(m["rated"].get("rated_kw", 37))
    h = c.execute(
        f"WITH s AS ({_state_sql(m['p_pid'], rated, LAST_1H)}) "
        "SELECT count(*) FILTER (WHERE st = 1), count(*) FILTER (WHERE st = 2), count(st), "
        "  coalesce(sum(value) FILTER (WHERE st IS NOT NULL), 0) / 3600.0, "
        "  (SELECT count(*) FROM (SELECT st, lag(st) OVER (ORDER BY time) AS prev FROM s WHERE st IS NOT NULL) z "
        "   WHERE prev = 1 AND st = 2) FROM s").fetchone()
    run_s = c.execute(
        f"SELECT count(*) FROM ({_state_sql(m['p_pid'], rated, '%s')}) s WHERE st IN (1, 2)",
        (today_start,)).fetchone()[0]
    last_run = c.execute(
        f"SELECT max(time) FROM ({_state_sql(m['p_pid'], rated, LAST_24H)}) s "
        "WHERE st IN (1, 2)").fetchone()[0]
    return {"load_s": h[0], "unload_s": h[1], "good_s": h[2], "kwh_1h": float(h[3]), "cycles_1h": h[4],
            "run_h_today": run_s / 3600.0, "last_run": last_run}


def _energy(c, e_pids: list[int], start, end) -> tuple[float | None, object]:
    """电能计数器分段求差：只累加 0 ≤ Δ < 1 kWh 的相邻差值（回退/跳变视为分段，方案 3.3）。"""
    if not e_pids:
        return None, None
    r = c.execute(
        "SELECT sum(d) FILTER (WHERE d >= 0 AND d < 1), min(first_t) FROM ("
        "  SELECT value - lag(value) OVER (PARTITION BY point_id ORDER BY time) AS d,"
        "         min(time) OVER () AS first_t"
        "  FROM telemetry WHERE point_id = ANY(%s) AND quality = 'GOOD' AND time >= %s AND time <= %s) x",
        (e_pids, start, end)).fetchone()
    return (float(r[0]) if r[0] is not None else None), r[1]


def _slow_part(station: str) -> dict:
    """较重的统计（1 h / 今日），缓存 10 s。"""
    with pool.connection() as c:
        meta = _station_meta(c, station)
        tz = ZoneInfo(meta["tz"])
        now = datetime.now(tz)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        yday = today - timedelta(days=1)
        stats = {m["code"]: _machine_stats(c, m, today) for m in meta["machines"]}
        e_pids = [m["e_pid"] for m in meta["machines"] if m["e_pid"]]
        e_today, _ = _energy(c, e_pids, today, now)
        e_yday, first_t = _energy(c, e_pids, yday, now - timedelta(days=1))
        # 昨日数据要从昨日 0 点附近开始才可比，否则给 null
        vs = None
        if e_today and e_yday and first_t is not None and first_t <= yday + timedelta(minutes=5):
            vs = (e_today - e_yday) / e_yday * 100
        outlet_pid = meta["points"].get("ai8-01:p_outlet")
        outlet = None
        if outlet_pid:
            outlet = c.execute("SELECT avg(value) FROM telemetry WHERE point_id = %s AND quality = 'GOOD' "
                               "AND time > now() - interval '1 hour'", (outlet_pid,)).fetchone()[0]
    # 比功率（估算）= 60 × E / V，V = Σ 额定排气量 × 加载分钟数（无流量计）
    kwh = sum(s.get("kwh_1h", 0) for s in stats.values())
    vol = sum(float(m["rated"].get("fad_m3min", 0)) * stats[m["code"]].get("load_s", 0) / 60 for m in meta["machines"])
    cover = min((s.get("good_s", 0) / 3600 * 100 for s in stats.values()), default=0)
    lrs = [s["load_s"] / (s["load_s"] + s["unload_s"]) * 100 for s in stats.values()
           if s and s["load_s"] + s["unload_s"] > 0]
    return {"meta": meta, "stats": stats, "today": today, "e_today": e_today, "vs": vs,
            "sp": {"value": round(60 * kwh / vol, 2) if vol > 0 else None, "estimate": True, "window_min": 60,
                   "outlet_mpa": None if outlet is None else round(outlet, 3), "coverage_pct": round(cover)},
            "load_rate": round(sum(lrs) / len(lrs), 1) if lrs else None}


@app.get("/api/overview")
def overview(station: str = STATION):
    slow = _cached(f"slow:{station}", 10, lambda: _slow_part(station))
    meta, stats = slow["meta"], slow["stats"]
    tz = ZoneInfo(meta["tz"])
    pts = meta["points"]
    with pool.connection() as c:
        want = [pid for pid in [pts.get("ai8-01:p_tank"), pts.get("ai8-01:p_outlet")] + [m["p_pid"] for m in meta["machines"]] if pid]
        latest = {r[0]: (r[1], r[2], r[3]) for r in c.execute(
            "SELECT p, l.time, l.value, l.quality FROM unnest(%s::int[]) AS p CROSS JOIN LATERAL ("
            " SELECT time, value, quality FROM telemetry WHERE point_id = p AND time > now() - interval '1 minute'"
            " ORDER BY time DESC LIMIT 1) l", (want,)).fetchall()}
        last_seen = c.execute("SELECT max(ts_recv) FROM ingest_batch WHERE gateway_id = ANY(%s) "
                              "AND ts_recv > now() - interval '1 hour'", (meta["gateways"],)).fetchone()[0]
    now = datetime.now(tz)

    def good(pid, max_age_s=ONLINE_S):
        v = latest.get(pid)
        if not v or v[2] != "GOOD" or (now - v[0]).total_seconds() > max_age_s:
            return None
        return v[1]

    p_tank, p_out = good(pts.get("ai8-01:p_tank")), good(pts.get("ai8-01:p_outlet"))
    machines, total_kw, online = [], 0.0, 0
    for m in meta["machines"]:
        rated = m["rated"]
        rkw = float(rated.get("rated_kw", 37))
        kw = good(m["p_pid"]) if m["p_pid"] else None
        if kw is None:
            state = "UNKNOWN"
        else:
            online += 1
            total_kw += kw
            state = "LOAD" if kw >= LOAD_RATIO * rkw else "UNLOAD" if kw >= STOP_RATIO * rkw else "STOP"
        s = stats.get(m["code"]) or {}
        lr = s["load_s"] / (s["load_s"] + s["unload_s"]) * 100 if s and s["load_s"] + s["unload_s"] else None
        # 角色暂按近 1 h 行为推断：加载率 ≥ 90% 主机；运行中其余为调节；停机为备用（以后改成配置项）
        role = rated.get("role") or ("备用" if state == "STOP" else "主机" if (lr or 0) >= 90 else "调节")
        machines.append({
            "id": m["code"], "name": m["name"], "rated_kw": rkw,
            "drive": {"fixed": "定频", "vsd": "变频"}.get(rated.get("drive"), rated.get("drive", "")), "role": role,
            "state": state, "p_kw": None if kw is None else round(kw, 2),
            "outlet_mpa": None if state in ("STOP", "UNKNOWN") or p_out is None else round(p_out, 3),  # 站出口压力，无单机出口传感器
            "load_rate_1h_pct": None if lr is None else round(lr, 1),
            "cycles_1h": s.get("cycles_1h", 0), "run_h_today": round(s.get("run_h_today", 0), 2),
            "stopped_since": (s["last_run"].astimezone(tz).isoformat()
                              if state == "STOP" and s.get("last_run") else None),
        })
    comps = [m["rated"] for m in meta["machines"]]
    dg = _cached(f"diag:{station}", 5, lambda: _diag_and_alarms(meta["id"], slow["today"]))
    diag_res, alarms = dg["diag"], dg["alarms"]
    h1 = (diag_res or {}).get("1h")
    sp = slow["sp"] if not h1 else {
        "value": h1["sp"]["value"], "estimate": True, "window_min": 60, "outlet_mpa": h1["sp"]["outlet_mpa"],
        "coverage_pct": None if h1["coverage_pct"] is None else round(h1["coverage_pct"])}
    running = sum(1 for m in machines if m["state"] in ("LOAD", "UNLOAD"))
    return {
        "ts": now.isoformat(timespec="seconds"),
        "site": {"id": meta["code"], "name": meta["name"], "path": meta["path"]},
        "gateway": {"online": bool(last_seen and (datetime.now(timezone.utc) - last_seen).total_seconds() < ONLINE_S),
                    "last_seen": last_seen.astimezone(tz).isoformat() if last_seen else None},
        "kpis": {
            "energy_today_kwh": None if slow["e_today"] is None else round(slow["e_today"], 1),
            "energy_today_since": slow["today"].isoformat(),
            "energy_vs_yesterday_pct": None if slow["vs"] is None else round(slow["vs"], 1),
            "sp": sp,   # 诊断任务算好的近 1 h 比功率（估算）；诊断结果还没出来时用实时算的
            "load_rate_pct": h1["load_rate_pct"] if h1 else slow["load_rate"],
            "devices": {"online": online, "total": len(machines), "running": running,
                        "stopped": sum(1 for m in machines if m["state"] == "STOP")},
            "alarms": {"unacked": sum(1 for a in alarms if not a["acked"]), "today": len(alarms),
                       "critical": sum(1 for a in alarms if a["severity"] == "critical")},
        },
        "tank": {"p_mpa": None if p_tank is None else round(p_tank, 4),
                 "load_mpa": min((r["load_mpa"] for r in comps if "load_mpa" in r), default=None),
                 "unload_mpa": max((r["unload_mpa"] for r in comps if "unload_mpa" in r), default=None)},
        "total_kw": round(total_kw, 2) if online else None,
        "machines": machines,
        "waste": (diag_res or {}).get("waste"),   # 每年浪费估算（区间 + 假设）；诊断结果未出时为 null
        "diag": None if not diag_res else {"computed_at": diag_res["computed_at"], "version": diag_res["version"],
                                           "1h": diag_res["1h"], "today": diag_res["today"]},
        "alarms": alarms,
    }


def _dur(td: timedelta) -> str:
    s = int(td.total_seconds())
    return f"{s} s" if s < 120 else f"{s // 60} min" if s < 7200 else f"{s // 3600} h {s % 3600 // 60} min"


def _diag_and_alarms(station_id: int, today: datetime) -> dict:
    """最新一条诊断结果 + 今日告警（今日开始的，加上更早开始但仍未恢复的），按开始时间倒序。"""
    with pool.connection() as c:
        row = c.execute("SELECT result FROM diag_result WHERE station_id = %s AND computed_at > now() - interval '10 minutes' "
                        "ORDER BY computed_at DESC LIMIT 1", (station_id,)).fetchone()
        rows = c.execute(
            "SELECT id, started_at, ended_at, severity, title, descr, acked_at, rule, subject FROM alarm "
            "WHERE station_id = %s AND (started_at >= %s OR ended_at IS NULL) ORDER BY started_at DESC LIMIT 100",
            (station_id, today)).fetchall()
    tz = today.tzinfo
    return {"diag": row[0] if row else None, "alarms": [{
        "id": str(r[0]), "time": r[1].astimezone(tz).isoformat(timespec="seconds"),
        "ended_at": r[2].astimezone(tz).isoformat(timespec="seconds") if r[2] else None, "active": r[2] is None,
        "severity": r[3], "title": r[4], "desc": r[5] + ("" if r[2] is None else f"（已恢复，持续 {_dur(r[2] - r[1])}）"),
        "acked": r[6] is not None, "acked_at": r[6].astimezone(tz).isoformat(timespec="seconds") if r[6] else None,
        "rule": r[7], "subject": r[8]} for r in rows]}


@app.post("/api/alarms/{alarm_id}/ack")
def ack_alarm(alarm_id: int, request: Request):
    """确认告警（幂等：已确认的返回原确认时间和确认人）。"""
    with pool.connection() as c:
        row = c.execute("UPDATE alarm SET acked_by = CASE WHEN acked_at IS NULL THEN %s ELSE acked_by END, "
                        "acked_at = coalesce(acked_at, now()), updated_at = now() "
                        "WHERE id = %s AND tenant_id = %s RETURNING id, acked_at",
                        (request.state.user["login"], alarm_id, TENANT)).fetchone()
    if row is None:
        raise HTTPException(404, f"unknown alarm {alarm_id}")
    with _cache_lock:
        for k in [k for k in _cache if k.startswith("diag:")]:
            del _cache[k]
    return {"id": str(row[0]), "acked": True, "acked_at": row[1].isoformat(timespec="seconds")}
