"""api：查测点、时序、总览。只读数据库账号；所有数据接口按当前用户的管辖范围（user_scopes）过滤。

站点参数：数据接口都接受 ?station_id=<站 id 或 code>（旧参数 ?station=<code> 仍可用），缺省 = 可见的第一个站；
不在管辖范围内 → 403。platform_admin 看全部；tenant_admin 看本租户；agent_admin 看其服务商名下全部站（station.agent_id）；
其余角色看授予的 org_unit（含下级）或站。

GET /api/health
GET /api/stations                 当前用户可见的站点树（集团 → 分厂 → 站）
GET /api/points
GET /api/series?points=meter-c1:p_total,ai8-01:p_tank&minutes=10
GET /api/latest
GET /api/admin/model-library    设备模型库页数据（设备模板清单），只给平台管理员（其他 403）
/api/admin/agents*、/api/admin/audit   服务商管理 + 操作日志，见 newco/api_admin.py（写操作都记审计，newco/audit.py）
GET /api/stations/{id}/twin/layout 数字孪生静态布局（设备、工艺连接、坐标、测点映射）；/twin/live 状态 + 最新值
GET /api/overview                 总览（含 diag 近 1 h / 今日指标、waste 每年浪费估算、今日 alarms）
POST /api/alarms/{id}/ack         告警确认（记确认时间和确认人）
POST /api/auth/login              {"username","password"} → 设置会话 cookie；失败 401，限流 429
POST /api/auth/logout             删除会话、清 cookie
GET  /api/auth/me                 当前用户名、角色、管辖范围
POST /api/auth/password           本人改密码 {"old_password","new_password"}；清掉本人其他会话
GET  /api/sites/{site}/ai/latest|patrols|daily、POST /api/sites/{site}/ai/feedback、GET /api/runs   见 newco/api_ai.py

鉴权：除 /api/auth/login 和 /api/health 外，所有 /api/* 都要有效会话 cookie，否则 401（见 newco/auth.py）。

后台任务（newco/diag_task.py，api 进程内的线程）：每 60 s 诊断计算写 diag_result，每 10 s 评估告警写 alarm。
环境变量 DIAG_WORKER=0 可关闭（例如以后 api 起多个副本时只留一个跑）。
"""
from __future__ import annotations

import contextlib
import logging
import re
import os
import threading
import time as _time
import dataclasses
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import audit as audit_mod, auth, authz, twin, twin_auto, twin_since, twin_site, twin_store
from . import agent_chat, alarm_lifecycle, chat_files, diag, license, model_vis
from . import energy as energy_mod
from . import products as product_mod   # 函数参数里常有 products，模块换个名字免得遮住
from .alarm_kinds import is_event, pending_sql, unacked_event_sql
from .apidoc import T, operation_id
from . import errors
from .errors import ApiError
from . import listing
from .alarm_names import rule_name, user_rules  # 规则中文名（agent 日报也用，放在独立模块）
from .diag_task import Worker, load_yaml, machine_window
import psycopg
from psycopg import errors as pg_errors
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool

# 测点 = 站 code + 设备 code + key；所有查询都带 tenant 过滤
POINT_SQL = ("SELECT p.id, d.code, p.key, p.unit FROM point p JOIN device d ON d.id = p.device_id "
             "JOIN station s ON s.id = d.station_id WHERE p.tenant_id = %s AND s.code = %s")

pool = ConnectionPool(
    make_conninfo(host=os.environ.get("DB_HOST", "db"), port=os.environ.get("DB_PORT", "5432"), dbname=os.environ.get("DB_NAME", "newco"),
                  user=os.environ.get("DB_USER", "newco_api"), password=os.environ.get("DB_PASSWORD", "")),
    min_size=1, max_size=4, open=False, kwargs={"autocommit": True})


@asynccontextmanager
async def lifespan(_app):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    pool.open()
    from . import mqttauth
    mqttauth.refresh(pool)   # 库生成的 broker 账号文件：启动时重写一次（MQTT_DB_AUTH=0 时不做）
    worker = Worker(pool) if os.environ.get("DIAG_WORKER", "1") != "0" else None
    if worker:
        worker.start()
    yield
    if worker:
        worker.shutdown()
    pool.close()


# 公网可访问的验证页，不开 /docs
# operationId = 处理函数名（接口文档计划 §4.2）；只影响文档。文档入口三项保持关闭
app = FastAPI(title="newco api", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
              generate_unique_id_function=operation_id)
errors.install(app)   # 所有错误响应带顶层 code（接口文档计划 §6）


# =====================================================================
# 登录 / 会话
# =====================================================================
OTA_DOWNLOAD = "/api/gateway/ota/a/"   # 网关下载升级包：按升级指令里的一次性令牌鉴权（newco/api_gateway_ota.py），不走会话
PUBLIC_PATHS = {"/api/auth/login", "/api/health", OTA_DOWNLOAD + "{sha256}"}   # 带花括号的是路由模板，给接口文档标「不需要登录」用
limiter = auth.FailLimiter()


def _session_user(token: str | None) -> dict | None:
    if not token or len(token) > 200:
        return None
    with pool.connection() as c:
        r = c.execute(
            "SELECT u.id, u.login, u.display_name, u.tenant_id, "
            "EXISTS (SELECT 1 FROM platform_reader pr WHERE pr.user_id = u.id) "   # 全站只读账号（P2-12c）：authz.load 和写拦截都用它
            "FROM auth_session s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = %s AND s.expires_at > now() AND u.status = 'active'",
            (auth.token_hash(token),)).fetchone()
    if r is None:
        return None
    user = {"id": r[0], "login": r[1], "display_name": r[2], "tenant_id": r[3]}
    if r[4]:
        user["platform_reader"] = True   # 只给登记账号加这个键：其他账号的 request.state.user 与合并前逐字段相同
    return user


# 全站只读账号的请求日志（P2-12c「审计」）：GET 不进审计表，这个账号的会话发出的每个请求在 api 日志里记一行（路径、站、任务 id）。
# 问答的锁站客户端每个请求带 X-Chat-Task: <任务 id>；没带（或不是数字）的记成警告级「任务外读取」，正常应为 0 条。
reader_log = logging.getLogger("newco.platform_reader")
_TASK_ID_RE = re.compile(r"\d{1,18}")
_PATH_STATION_RE = re.compile(r"/api/(?:sites|stations)/([^/]+)/")   # 站在路径里的接口（/api/sites/{site}/ai/*、/api/stations/{station}/*）


def _log_reader_request(request: Request, user: dict) -> None:
    q = request.query_params
    m = _PATH_STATION_RE.match(request.scope["path"])
    station = (q.get("station_id") or q.get("station") or (m.group(1) if m else ""))[:64]
    task = request.headers.get("x-chat-task") or ""
    task = task if _TASK_ID_RE.fullmatch(task) else None
    if task is None or request.method not in ("GET", "HEAD"):   # 先看方法：写请求不计入「任务外读取」的口径
        reader_log.warning("%s login=%r method=%s path=%r station=%r task=%s",
                           ("退出" if request.scope["path"] == "/api/auth/logout" else "写请求（已拒绝）") if request.method not in ("GET", "HEAD") else "任务外读取", user["login"], request.method,
                           request.scope["path"][:200], station, task)
    else:
        reader_log.info("login=%r method=%s path=%r station=%r task=%s", user["login"], request.method,
                        request.scope["path"][:200], station, task)


# 写请求来源校验（计划 §1.2 G17）：管理域和看板域同属一个注册域，SameSite=Lax 挡不住子域之间的请求。
# 白名单：ALLOWED_ORIGINS（逗号分隔，完整 origin）；缺省由 SITE_DOMAIN / ADMIN_DOMAIN 拼 https://…；
# 另外始终放行同源（Origin 的 host 等于请求的 Host，经 Caddy 反代时 Host 原样透传）。
ALLOWED_ORIGINS = auth.allowed_origins(os.environ)


# 注册顺序：后注册的先执行。来源校验在登录校验之外层，未登录的伪造写请求也先被它拦下。
@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.scope["path"]          # 和路由用同一个路径；request.url 是用 Host 头拼出来的，不拿来做判断
    if path.startswith("/api/") and path not in PUBLIC_PATHS and not path.startswith(OTA_DOWNLOAD):
        user = await run_in_threadpool(_session_user, request.cookies.get(auth.COOKIE))
        if user is None:
            return errors.response(401, "not authenticated", "not_authenticated")
        request.state.user = user
        if (request.method not in ("GET", "HEAD", "OPTIONS") and user["login"] in authz.READONLY_LOGINS
                and path != "/api/auth/logout"):   # 只读名单（演示账号）：所有写接口按只读处理（Codex 高2）
            return errors.response(403, "read-only account", "readonly_account")
        if user.get("platform_reader"):   # 全站只读账号（P2-12c）：每个请求记日志；非 GET 一律 403（退出除外；登录不经过这里）
            _log_reader_request(request, user)
            if request.method not in ("GET", "HEAD") and path != "/api/auth/logout":
                return errors.response(403, "read-only account", "readonly_account")
    return await call_next(request)


@app.middleware("http")
async def check_write_origin(request: Request, call_next):
    bad = auth.write_request_problem(request.method, request.scope["path"], request.headers, ALLOWED_ORIGINS)
    if bad:
        return errors.response(bad[0], bad[1], "origin_not_allowed" if bad[0] == 403 else "unsupported_media_type")
    return await call_next(request)


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)
    remember: bool = False   # 「记住我 / 在此设备上保持登录」：会话 REMEMBER_DAYS 天，不勾 SESSION_HOURS 小时


def _lock_agents(c, user_id: int) -> None:
    """发新会话前锁住这个账号挂的服务商（FOR SHARE，到事务结束），和「停用服务商」（先 UPDATE agent 再清会话）串行。"""
    c.execute("SELECT 1 FROM agent WHERE id IN (SELECT agent_id FROM user_scopes WHERE user_id = %s AND agent_id IS NOT NULL) "
              "ORDER BY id FOR SHARE", (user_id,))


@app.post("/api/auth/login", tags=[T.AUTH])
def login(body: LoginBody, request: Request):
    ip, uname = auth.client_ip(request), body.username.strip()
    keys = (("ip", ip), ("user", uname.lower()))
    wait = limiter.retry_after(*keys)
    if wait:
        return errors.response(429, "too many failed attempts", "too_many_attempts", retry_after_s=wait,
                               headers={"Retry-After": str(wait)})
    with pool.connection() as c, c.transaction():   # 业务修改与审计同一事务
        r = c.execute("SELECT id, login, display_name, tenant_id, password_hash, "
                      "EXISTS (SELECT 1 FROM platform_reader pr WHERE pr.user_id = users.id) FROM users "
                      "WHERE login = %s AND status = 'active' FOR SHARE", (uname,)).fetchone()   # 与重置密码 / 停用的 FOR UPDATE 串行：旧密码的登录不会在清会话之后落一个新会话
        fwd = "x-forwarded-for" in request.headers
        reader = (r[0], r[3]) if r is not None and r[5] else None
        if fwd and reader is None:
            # 账号限流键是小写：和登记账号只差大小写的登录名（不存在、已停用，或另一个真实账号如 AI-Chat）也按登记账号算，
            # 否则公网换个大小写打 10 次就能把它的账号键记满，内网 agent 登录被 429
            reader = c.execute("SELECT u.id, u.tenant_id FROM platform_reader pr JOIN users u ON u.id = pr.user_id "
                               "WHERE lower(u.login) = lower(%s) ORDER BY u.id LIMIT 1", (uname,)).fetchone()
        if fwd and reader is not None:
            # 全站只读账号只能内网直连登录（P2-12c）：经 Caddy 进来的请求都带 X-Forwarded-For，不认密码直接拒绝，回和密码错一样的 401。
            # 只计 IP 的限流键、不计账号的：否则公网连打 10 次就能让内网 agent 的登录被 429。照样跑一次哈希校验（结果不用），
            # 响应时间和密码错一样，不从时序上暴露这是登记账号
            auth.verify_password(None, body.password)
            limiter.fail(("ip", ip))
            audit_mod.audit(c, request, "auth.login_failed", "user", reader[0], {"login": uname[:100], "reason": "forwarded"},
                            result="failed", actor={"id": reader[0], "login": uname[:100]}, tenant_id=reader[1])
            return errors.response(401, "invalid username or password", "invalid_credentials")
        ok = auth.verify_password(r[4] if r else None, body.password)
        if not ok:
            limiter.fail(*keys)
            audit_mod.audit(c, request, "auth.login_failed", "user", r[0] if r else None, {"login": uname[:100]},
                            result="failed", actor={"id": r[0] if r else None, "login": uname[:100]},
                            tenant_id=r[3] if r else None)
            return errors.response(401, "invalid username or password", "invalid_credentials")
        limiter.reset(("user", uname.lower()))
        user = {"id": r[0], "login": r[1], "display_name": r[2], "tenant_id": r[3], **({"platform_reader": True} if r[5] else {})}
        # 和停用服务商串行（它先 UPDATE agent 再清会话）：先锁住这个账号挂的服务商再读授权，停用要么在前（这里读到已停用、不发会话），
        # 要么等这次登录提交后再清会话（能清到这里刚发的）。否则可能落下一个停用后还有效、最长 REMEMBER_DAYS 天的会话
        _lock_agents(c, r[0])
        P = authz.load(c, user)
        # 只靠停用服务商的授权进来的账号：不发会话（authz 已不认停用服务商的 agent_admin 授权）
        dis = None if P.scopes else c.execute(
            "SELECT min(a.id) FROM user_scopes us JOIN agent a ON a.id = us.agent_id "
            "WHERE us.user_id = %s AND a.status = 'disabled'", (user["id"],)).fetchone()[0]
        if dis is not None:
            # 审计归到被停用的服务商（有效授权已为空，角色写进 detail），启用后其管理员能查到
            audit_mod.audit(c, request, "auth.login_failed", "user", user["id"],
                            {"login": uname[:100], "reason": "agent_disabled", "role": "agent_admin"},
                            result="denied", actor=user, principal=P, agent_id=dis, tenant_id=user["tenant_id"])
            return errors.response(403, "agent disabled", "agent_disabled")
        token, ttl = auth.new_token(), auth.session_seconds(body.remember)
        c.execute("DELETE FROM auth_session WHERE expires_at < now()")
        c.execute("INSERT INTO auth_session (token_hash, user_id, expires_at, ip) "
                  "VALUES (%s, %s, now() + make_interval(secs => %s), %s)",
                  (auth.token_hash(token), user["id"], ttl, ip))
        audit_mod.audit(c, request, "auth.login", "user", user["id"], {"remember": body.remember}, actor=user, principal=P,
                        tenant_id=user["tenant_id"])
        me = P.me()
    # 登录时间单独一个事务写：上面拿着账号行的 FOR SHARE，在里面改这一行要升级锁，同一账号两处同时登录会互相等成死锁（其中一处 500）
    # 到这里会话已经发出去了，写不进只记日志，不能让登录报错
    try:
        with pool.connection() as c:
            c.execute("UPDATE users SET last_login_at = now() WHERE id = %s", (user["id"],))
    except psycopg.Error as e:
        logging.getLogger("api").warning("登录时间没写进去 user=%s：%s", user["id"], type(e).__name__)
    resp = JSONResponse(me)
    resp.set_cookie(auth.COOKIE, token, max_age=ttl, path="/",
                    httponly=True, secure=auth.COOKIE_SECURE, samesite="lax")
    return resp


@app.post("/api/auth/logout", tags=[T.AUTH])
def logout(request: Request):
    token = request.cookies.get(auth.COOKIE)
    if token:
        with pool.connection() as c, c.transaction():   # 业务修改与审计同一事务
            n = c.execute("DELETE FROM auth_session WHERE token_hash = %s", (auth.token_hash(token),)).rowcount
            if n:
                audit_mod.audit(c, request, "auth.logout", "user", request.state.user["id"],
                                tenant_id=request.state.user.get("tenant_id"))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/", httponly=True, secure=auth.COOKIE_SECURE, samesite="lax")
    return resp


class PasswordBody(BaseModel):
    old_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)


@app.post("/api/auth/password", tags=[T.AUTH])
def change_password(body: PasswordBody, request: Request):
    """本人改密码（旧密码 + 新密码，至少 8 位）。成功后清掉本人的其他会话，当前会话保留。只读演示账号 403。
    旧密码错与登录失败共用限流（按账号）。首登强制改密暂不做（决定 4）。"""
    user = request.state.user
    if user["login"] in authz.READONLY_LOGINS:
        raise ApiError(403, "read-only account", code="readonly_account")
    key = ("user", user["login"].lower())
    wait = limiter.retry_after(key)
    if wait:
        return errors.response(429, "too many failed attempts", "too_many_attempts", retry_after_s=wait,
                               headers={"Retry-After": str(wait)})
    if body.new_password == body.old_password:
        raise HTTPException(400, "new password must differ")
    with pool.connection() as c:
        r = c.execute("SELECT password_hash FROM users WHERE id = %s", (user["id"],)).fetchone()
    if not auth.verify_password(r[0] if r else None, body.old_password):
        limiter.fail(key)
        with pool.connection() as c, c.transaction():
            audit_mod.audit(c, request, "auth.password", "user", user["id"], {"reason": "bad_old_password"},
                            result="failed", tenant_id=user.get("tenant_id"))
        raise HTTPException(400, "old password incorrect")
    pw_hash = auth.hash_password(body.new_password)
    with pool.connection() as c, c.transaction():
        # 只在哈希仍是刚才验过的那个、当前会话仍有效时才改（防止与管理员重置并发时覆盖新密码）
        upd = c.execute("UPDATE users SET password_hash = %s WHERE id = %s AND password_hash = %s AND status = 'active' "
                        "AND EXISTS (SELECT 1 FROM auth_session WHERE user_id = %s AND token_hash = %s AND expires_at > now())",
                        (pw_hash, user["id"], r[0], user["id"],
                         auth.token_hash(request.cookies.get(auth.COOKIE) or ""))).rowcount
        if upd != 1:
            raise ApiError(409, "password changed concurrently, please sign in again", code="state_changed")
        # 这台设备也换一个新令牌（到期时间不变），旧令牌连同别的会话一起作废：改密码前被抄走的 cookie 不能接着用
        _lock_agents(c, user["id"])   # 和登录一样：停用服务商时不会漏掉这里新发的令牌
        cur = c.execute("DELETE FROM auth_session WHERE user_id = %s AND token_hash = %s RETURNING expires_at",
                        (user["id"], auth.token_hash(request.cookies.get(auth.COOKIE) or ""))).fetchone()
        if cur is None:   # 同一个 cookie 刚在别的标签页退出：整个事务回滚，密码不改
            raise ApiError(409, "password changed concurrently, please sign in again", code="state_changed")
        exp = cur[0]
        killed = c.execute("DELETE FROM auth_session WHERE user_id = %s", (user["id"],)).rowcount
        token = auth.new_token()
        ttl = c.execute("INSERT INTO auth_session (token_hash, user_id, expires_at, ip) VALUES (%s, %s, %s, %s) "
                        "RETURNING ceil(extract(epoch FROM expires_at - clock_timestamp()))::int",
                        (auth.token_hash(token), user["id"], exp, auth.client_ip(request))).fetchone()[0]
        audit_mod.audit(c, request, "auth.password", "user", user["id"], {"sessions_revoked": killed},
                        tenant_id=user.get("tenant_id"))
    resp = JSONResponse({"ok": True, "sessions_revoked": killed})
    resp.set_cookie(auth.COOKIE, token, max_age=max(1, ttl), path="/", httponly=True, secure=auth.COOKIE_SECURE, samesite="lax")
    return resp


@app.get("/api/auth/me", tags=[T.AUTH])
def me(request: Request):
    with pool.connection() as c:
        return authz.principal(c, request).me()


@app.get("/api/health", tags=[T.SYSTEM])
def health():
    with pool.connection() as c:
        c.execute("SELECT 1")
    from . import mqttauth   # 只报布尔：/api/health 无需登录，错误详情看网关详情
    return {"ok": True, "broker_sync_ok": mqttauth.sync_status()["ok"]}


# =====================================================================
# 管辖范围（user_scopes）→ 可见站点
# =====================================================================
# 判断逻辑都在 newco/authz.py（一次查 user_scopes 得到 Principal）。
ACK_ROLES = authz.ACK_ROLES   # viewer 只看，不能确认告警


def current_station(request: Request,
                    station_id: str | None = Query(None, description="站 id（数字）或站 code；缺省 = 可见的第一个站"),
                    station: str | None = Query(None, description="兼容旧参数：站 code")) -> dict:
    """解析并校验 station_id：不在当前用户管辖范围内 → 403。"""
    want = station_id or station
    with pool.connection() as c:
        P = authz.principal(c, request)
        vis = P.stations
        if want is None:   # 缺省 = 默认站（config/stations.yaml，业主 11-12：实验台），不可见时取显式顺序里可见的第一个
            if not vis:
                raise HTTPException(403, "no station in your scope")
            codes = dict(c.execute("SELECT id, code FROM station WHERE id = ANY(%s)", (list(vis),)).fetchall())
            first = min(vis, key=lambda i: (codes.get(i) != STATION_CFG["default"], station_sort_key(codes.get(i, ""), i)))
            row = c.execute("SELECT id, tenant_id, code, name, timezone FROM station WHERE id = %s", (first,)).fetchone()
        elif want.isdigit():
            row = c.execute("SELECT id, tenant_id, code, name, timezone FROM station WHERE id = %s", (int(want),)).fetchone()
        else:  # 站码全局唯一（99c-authz.sql 的 station_code_uniq），按码最多一行
            row = c.execute("SELECT id, tenant_id, code, name, timezone FROM station WHERE code = %s",
                            (want,)).fetchone()
        if row is None:
            raise HTTPException(P.missing_status(), f"station {want} not found or not in your scope")
    if row[0] not in vis:
        raise HTTPException(403, f"station {want} not found or not in your scope")   # 和不存在的回得一样
    return {"id": row[0], "tenant_id": row[1], "code": row[2], "name": row[3], "tz": row[4], "roles": vis[row[0]]}


StationDep = Annotated[dict, Depends(current_station)]


def _station_cfg() -> dict:
    """config/stations.yaml：显式顺序、默认站、模拟标记（不加列，方案 v3 修订只允许 6 列）。
    实验台按 site-lab.yaml 的 data_source 判断（切到 field 即变实测）。"""
    st = load_yaml("stations.yaml")
    sim = set(st.get("simulated") or [])
    for code, f in (st.get("site_configs") or {}).items():
        try:
            if load_yaml(f).get("data_source") == "simulated":
                sim.add(code)
            else:
                sim.discard(code)
        except OSError:
            pass
    order = {c: i for i, c in enumerate(st.get("order") or [])}
    return {"order": order, "default": st.get("default_station"), "simulated": sim}


STATION_CFG = _station_cfg()


def station_sort_key(code: str, sid: int) -> tuple:
    o = STATION_CFG["order"]
    return (o.get(code, len(o)), sid)
# 已移出项目的设备（device.status = retired，行、测点、历史都保留）不算「当前在用」（P1-06b）：看板各处的当前状态、
# 计数、总功率都不含它们；历史曲线里它们的测点仍然可选（见 history_points）。告警评估那边的同一个条件在 diag_task.IN_USE。
IN_USE = "{d}.status <> 'retired'"
# 总进线表：电表用电配置 energy_meter.is_total（P1-13a，99zl 由 rated.role = main 回填；rated.role 不再是来源）
IS_TOTAL = "EXISTS (SELECT 1 FROM energy_meter em WHERE em.device_id = {d}.id AND em.is_total)"
RETIRED_SUFFIX = "（已移出）"                      # 历史曲线的图例 / 导出里，已移出设备的名字后面加这个
MAIN_REMOVED_NOTE = "总表已移出，按分表合计"       # 总进线表被移出后，总功率改按各分表之和算时页面上的说明
# 站里没有在用的已接通测点 = 等待接入。设备全部被移出的站也算（决策记录 2026-12-08：和实时页一致）
PENDING_SQL = ("NOT EXISTS (SELECT 1 FROM point p JOIN device d ON d.id = p.device_id "
               f"WHERE d.station_id = s.id AND p.status = 'active' AND {IN_USE.format(d='d')})")


@app.get("/api/stations", tags=[T.STATIONS])
def stations(request: Request, q: str | None = Query(None, description="只要站名或站码包含它的站（不分大小写）"),
             view: str | None = Query(None, description="brief = 只返回 {items: [{id, code, name, tenant}]}，按站序")):
    """当前用户可见的站点树：集团（tenant）→ org_unit（多级）→ 站。只包含可见站及其祖先节点。

    返回 {default_station_id, tenant, tree: [{type: tenant, id, name, children: [{type: org_unit, id, name, kind,
    simulated, children} | {type: station, id, code, name, status, online, simulated}]}], stations: [扁平列表，含 path / roles]}。
    - 顺序：config/stations.yaml 的显式顺序（分厂按其下第一个站的位置），不按名称；默认站 = 实验台（不可见时取第一个）
    - status = pending（所有测点都未接入）/ active；online = 网关 30 s 内有上报（登记过的低频网关放宽到 3 倍周期；pending 时 null）
    - license = 年费许可 {state, starts_on, ends_on, days_left, reminder, blocked, products}（newco/license.py，客户口径不带备注）
    - products = 项目开通的产品模块（P1-11，菜单按它分组）：当前许可行的 products；没有许可行（跟进阶段未开通等）按两个都开，
      和拦截同一口径（newco/products.py）。另给 product_enforced（PRODUCT_ENFORCE）和 product_pages（页面 → 所需模块，唯一来源）
    - energy_config = 用能分析 / 用电配置开关 ENERGY_CONFIG（P1-16，看板据此显隐「用能分析」；关时那两个接口 404）
    - simulated = 数据来自模拟器（stations.yaml + 站点配置 data_source）；org_unit.simulated = 其下所有站都是模拟
    - mismatch = true：看板出「对不上的数」卡片（DATA_MISMATCH=1 时才带这个字段）
    - ai_chat = true：看板显示 AI 问答入口（P2-13a）。只在 AI_CHAT=1 且当前账号是平台管理员时带这个字段，其余情况不带
      （与开关关时逐字段相同）；真正的限制在 P2-12a 的问答接口。ai_chat_files = true：问答能带附件（再加 AI_CHAT_FILES=1）
    """
    with pool.connection() as c:
        P = authz.principal(c, request)
        vis = P.stations
        rows = c.execute(
            f"SELECT s.id, s.code, s.name, s.tenant_id, t.name, s.org_unit_id, {PENDING_SQL}, "
            f"  {STATION_ONLINE_SQL} FROM station s "
            "JOIN tenant t ON t.id = s.tenant_id WHERE s.id = ANY(%s)", (list(vis),)).fetchall()
        rows.sort(key=lambda r: (r[3], station_sort_key(r[1], r[0])))
        if view not in (None, "", "brief"):
            raise ApiError(400, "view: only 'brief'", "invalid_filter")
        qv = listing.parse_q(q)
        if qv:
            rows = [r for r in rows if qv.lower() in (r[2] or "").lower() or qv.lower() in (r[1] or "").lower()]
        if view == "brief":
            return {"items": [{"id": r[0], "code": r[1], "name": r[2], "tenant": {"id": r[3], "name": r[4]}} for r in rows]}
        tenants = sorted({r[3] for r in rows})
        ous = {r[0]: {"id": r[0], "parent_id": r[1], "name": r[2], "kind": r[3], "tenant_id": r[4]} for r in c.execute(
            "SELECT id, parent_id, name, kind, tenant_id FROM org_unit WHERE tenant_id = ANY(%s) ORDER BY id",
            (tenants,)).fetchall()}
        try:   # 许可查询出错不能拖垮选站（实时 / 历史 / 告警都靠它）：降级为不带许可状态
            with c.transaction():
                lics = license.load(c, [r[0] for r in rows])
                leads = license.lead_ids(c, [sid for sid, lic in lics.items() if lic is None])
        except psycopg.Error as e:
            logging.getLogger("api").warning("stations: license lookup failed, omitting license state: %s", e)
            lics, leads = None, set()
    on = license.today()
    tree, tnodes, onodes, flat = [], {}, {}, []

    def ou_node(oid):
        if oid in onodes:
            return onodes[oid]
        o = ous[oid]
        n = onodes[oid] = {"type": "org_unit", "id": oid, "name": o["name"], "kind": o["kind"], "simulated": True,
                           "children": []}
        (ou_node(o["parent_id"])["children"] if o["parent_id"] else tnodes[o["tenant_id"]]["children"]).append(n)
        return n

    def ou_path(oid):
        return (ou_path(ous[oid]["parent_id"]) if ous[oid]["parent_id"] else []) + [ous[oid]["name"]]

    for sid, code, name, tid, tname, ou, pending, fresh in rows:   # 已按显式顺序：分厂第一次出现的位置即其顺序
        if tid not in tnodes:
            tnodes[tid] = {"type": "tenant", "id": tid, "name": tname, "children": []}
            tree.append(tnodes[tid])
        status = "pending" if pending else "active"
        online = None if pending else bool(fresh)
        is_sim = station_simulated(code)
        lic = lics.get(sid) if lics is not None else None
        prods = product_mod.effective(lic["products"] if lic else None)   # 许可查不出来时同「没有许可行」：不拦，两个都开
        ou_node(ou)["children"].append({"type": "station", "id": sid, "code": code, "name": name, "status": status,
                                        "online": online, "simulated": is_sim, "products": prods,
                                        "license": license.info(on, lics.get(sid), customer=True, lead=sid in leads) if lics is not None else None})
        o = ou
        while o:   # 祖先分厂：只要有一个非模拟站就不是「整厂模拟」
            if not is_sim:
                onodes[o]["simulated"] = False
            o = ous[o]["parent_id"]
        flat.append({"id": sid, "code": code, "name": name, "status": status, "online": online, "simulated": is_sim,
                     "path": [tname, *ou_path(ou), name], "roles": sorted(vis[sid]), "products": prods,
                     "license": license.info(on, lics.get(sid), customer=True, lead=sid in leads) if lics is not None else None})
    default = next((x["id"] for x in flat if x["code"] == STATION_CFG["default"]), flat[0]["id"] if flat else None)
    return {"default_station_id": default, "tenant": {"id": tree[0]["id"], "name": tree[0]["name"]} if tree else None,
            "tree": tree, "stations": flat, "license_enforced": license.enforce(),
            "product_enforced": product_mod.enforce(), "product_pages": dict(product_mod.PAGE_PRODUCT),
            "energy_config": _energy_config(), **({"ai_chat": True, **({"ai_chat_files": True} if chat_files.enabled() else {})} if P.is_platform_admin and agent_chat.enabled() else {}),
            **({"mismatch": True} if _mismatch_on() else {})}


def _mismatch_on() -> bool:
    from . import api_mismatch   # 同下：延迟导入
    return api_mismatch.enabled()


def _energy_config() -> bool:
    """用能分析开关（同 /api/admin/me 的 features.energy_config）：延迟导入，api_admin_energy 反过来引了本模块。"""
    from . import api_admin_energy
    return api_admin_energy.enabled()


def require_product(st: dict, page: str) -> None:
    """按产品模块拦（P1-11，newco/products.py）：放在鉴权之后。开关关着时不借连接、不查库。"""
    if page not in product_mod.PAGE_PRODUCT:
        raise KeyError(page)
    if product_mod.enforce():
        with pool.connection() as c:
            product_mod.check(c, st["id"], page)


@app.get("/api/points", tags=[T.STATIONS])
def points(st: StationDep):
    with pool.connection() as c:
        rows = c.execute(
            "SELECT p.id, d.code, p.key, p.unit, p.name, p.status FROM point p JOIN device d ON d.id = p.device_id "
            "WHERE d.station_id = %s ORDER BY 2, 3", (st["id"],)).fetchall()
    return [{"id": r[0], "device": r[1], "key": r[2], "unit": r[3], "name": r[4], "status": r[5]} for r in rows]


SINCE_MAX = 4102444800000   # 2100-01-01（毫秒）：防超出 bigint 报 500


@app.get("/api/series", tags=[T.STATIONS])
def series(st: StationDep, points: str = Query(..., description="逗号分隔的 device:key，也可用站级虚拟点 site:*"),
           minutes: int = Query(10, ge=1, le=60),
           since: int | None = Query(None, ge=0, le=SINCE_MAX, description="只返回该毫秒时间戳之后的样本（增量刷新）")):
    wanted = [p.strip() for p in points.split(",") if p.strip()]
    if not wanted or len(wanted) > 10:
        raise ApiError(400, "1-10 points", code="too_many_points")
    out = {}
    with pool.connection() as c:
        for w in wanted:
            if w in SITE_POINTS or w in SITE_ALIASES:
                # 站级虚拟点：和单点 /api/points/{id}/series 同一套口径（求和 / 全 GOOD 才给值、time_bucket）
                r = _point_series(c, st, w, minutes, since)
                out[w] = {"unit": None, "data": []} if r is None else {"unit": r["unit"], "data": r["data"]}
                continue
            dev, _, key = w.partition(":")
            row = c.execute(POINT_SQL + " AND d.code = %s AND p.key = %s",
                            (st["tenant_id"], st["code"], dev, key)).fetchone()
            if row is None:
                out[w] = {"unit": None, "data": []}
                continue
            data = c.execute(
                "SELECT (extract(epoch FROM time) * 1000)::bigint, value, quality FROM telemetry "
                "WHERE point_id=%s AND time > now() - make_interval(mins => %s)"
                " AND (%s::bigint IS NULL OR time > to_timestamp(%s::bigint / 1000.0)) ORDER BY time",
                (row[0], minutes, since, since)).fetchall()
            out[w] = {"unit": row[3], "data": [list(d) for d in data]}
    return {"minutes": minutes, "station_id": st["id"], "series": out}


@app.get("/api/latest", tags=[T.STATIONS])
def latest(st: StationDep):
    with pool.connection() as c:
        rows = c.execute(
            "SELECT d.code, p.key, p.unit, l.time, l.value, l.quality FROM point p "
            "JOIN device d ON d.id = p.device_id "
            "CROSS JOIN LATERAL (SELECT time, value, quality FROM telemetry t WHERE t.point_id = p.id "
            "AND t.time > now() - make_interval(secs => greatest(300, 3 * p.expected_interval_s)) ORDER BY time DESC LIMIT 1) l "
            "WHERE d.station_id = %s ORDER BY 1, 2", (st["id"],)).fetchall()
    return [{"device": r[0], "key": r[1], "unit": r[2], "time": r[3].isoformat(), "value": r[4], "quality": r[5]}
            for r in rows]


# =====================================================================
# 前端 v1 接口（约定见 web/README.md）
# =====================================================================
# 站级虚拟点：site:p_total = 全站总功率（有在用的、带 p_total 测点的总进线表就只用总表（多块相加），否则在用电表 p_total 之和，见 _site_power_rows）；site:p_tank / site:p_outlet = 本站采集模块/传感器上的同名测点
# （不同站的模块 code 不同，前端统一用 site:*）
SITE_POINTS = {"site:p_total": ("p_total", "kW")}
SITE_ALIASES = {"site:p_tank": "p_tank", "site:p_outlet": "p_outlet"}


def _meter_points(c, station_id: int, key: str) -> list[int]:
    rows = c.execute("SELECT p.id FROM point p JOIN device d ON d.id = p.device_id "
                     f"WHERE d.station_id = %s AND d.kind = 'meter' AND p.key = %s AND {IN_USE.format(d='d')}", (station_id, key)).fetchall()
    return [r[0] for r in rows]


def _site_points(c, station_id: int) -> dict[str, int]:
    """站级测点（在用的采集模块 / 传感器上的 p_tank、p_outlet 等）：key → point id（同 key 多个时取 id 最小的）。
    已移出的模块不算：换了新模块之后 site:p_tank 要指向新的那块，旧模块的历史按 设备:测点 在历史曲线里选。"""
    out: dict[str, int] = {}
    for pid, key in c.execute(
            "SELECT p.id, p.key FROM point p JOIN device d ON d.id = p.device_id "
            f"WHERE d.station_id = %s AND d.kind IN ('ai_module', 'sensor') AND {IN_USE.format(d='d')} ORDER BY p.id",
            (station_id,)).fetchall():
        out.setdefault(key, pid)
    return out


def _bucket_s(minutes: int) -> int:
    # 降采样：≤10 min 原始 1 s；≤60 min 2 s；更长 1 min（连续聚合第 3 周做，这里先直接 time_bucket 原始数据）
    return 1 if minutes <= 10 else 2 if minutes <= 60 else 60


@app.get("/api/points/{point_id}/series", tags=[T.STATIONS])
def point_series(st: StationDep, point_id: str, minutes: int = Query(60, ge=1, le=1440),
                 since: int | None = Query(None, ge=0, le=SINCE_MAX)):
    with pool.connection() as c:
        r = _point_series(c, st, point_id, minutes, since)
    if r is None:
        raise HTTPException(404, f"unknown point {point_id}")
    return r


def _point_series(c, st, point_id: str, minutes: int, since: int | None) -> dict | None:
    """单点曲线（含 site:* 虚拟点）；测点不存在返回 None。/api/points/{id}/series 和批量 /api/series 共用。"""
    if point_id in SITE_POINTS:
        key, unit = SITE_POINTS[point_id]
        # 全站总功率和历史曲线、告警详情曲线同一个口径（_site_power_rows）：有在用的、带 p_total 测点的总进线表就只用总表（多块相加），否则各表之和。
        # 以前这里是「所有在用电表之和」，有总表的站（冷站：总表 + 主机分表）会把总表和分表加在一起，数偏大
        ids = [r[0] for r in _site_power_rows(c, st["id"])] if key == "p_total" else _meter_points(c, st["id"], key)
    else:
        if point_id in SITE_ALIASES:
            pid = _site_points(c, st["id"]).get(SITE_ALIASES[point_id])
            row = None if pid is None else c.execute("SELECT id, '', key, unit FROM point WHERE id = %s", (pid,)).fetchone()
        else:
            dev, _, key = point_id.partition(":")
            row = c.execute(POINT_SQL + " AND d.code = %s AND p.key = %s",
                            (st["tenant_id"], st["code"], dev, key)).fetchone()
        if row is None:
            return None
        ids, unit = [row[0]], row[3]
    bucket = _bucket_s(minutes)
    if not ids:
        return {"point_id": point_id, "unit": unit, "interval_s": bucket, "data": []}
    # 内层：每个采样时刻一行；虚拟点要求所有分量都 GOOD 才给值、才算 GOOD（缺表时值为 null、UNCERTAIN，
    # 不能把其余表的和画成「总功率下降」——审查 E14：以前 3 块表只到 1 块时 count=1 分支返回 GOOD）
    # 外层：time_bucket 后只对 GOOD 样本求均值
    data = c.execute(
        "WITH s AS ("
        "  SELECT time, CASE WHEN count(*) FILTER (WHERE quality = 'GOOD') = %(n)s"
        "                    THEN sum(value) FILTER (WHERE quality = 'GOOD') END AS v,"
        "         CASE WHEN count(*) FILTER (WHERE quality = 'GOOD') = %(n)s THEN 'GOOD'"
        "              WHEN %(n)s = 1 THEN min(quality) ELSE 'UNCERTAIN' END AS q"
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
LOAD_RATIO, STOP_RATIO = twin.LOAD_RATIO, twin.STOP_RATIO   # 唯一来源：config/diag.yaml:state
LAST_1H, LAST_24H = "now() - interval '1 hour'", "now() - interval '24 hours'"
ONLINE_S = 15
# 站在线（项目列表等用）：30 秒内有上报；10 分钟没上报的站是 NULL 不是 false（和以前一样）。grace_s 不空 = 登记过周期的低频网关（99zzr）
STATION_ONLINE_SQL = ("(SELECT bool_or(gl.live_at > now() - make_interval(secs => greatest(30, gl.grace_s))) FROM gateway_live gl "
                      "WHERE gl.station_id = s.id AND (gl.grace_s IS NOT NULL OR gl.live_at > now() - interval '10 minutes'))")


def _gateway_on(c, station_id: int, min_s: float = ONLINE_S) -> dict[str, bool]:
    """本站每台网关现在在不在线：最近一批在 min_s 秒内；登记过周期的低频网关看最近采样时刻，放宽到 3 倍周期（视图 gateway_live）。"""
    return dict(c.execute("SELECT id, coalesce(live_at > now() - make_interval(secs => greatest(%s, grace_s)), false) FROM gateway_live "
                          "WHERE station_id = %s", (min_s, station_id)).fetchall())


_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()
_key_locks: dict[str, threading.Lock] = {}


def _cached(key: str, ttl: float, fn):
    """按 key 短缓存 + 合并并发：同一个 key 同时只有一个请求在查库，其余等它的结果（同站多块屏幕不会线性加查询）。
    调用方必须先做完鉴权（key 只按站区分，不含用户）。"""
    with _cache_lock:
        hit = _cache.get(key)
        if hit and _time.monotonic() - hit[0] < ttl:
            return hit[1]
        lock = _key_locks.setdefault(key, threading.Lock())
    with lock:
        with _cache_lock:
            hit = _cache.get(key)
            if hit and _time.monotonic() - hit[0] < ttl:
                return hit[1]
        val = fn()
        with _cache_lock:
            _cache[key] = (_time.monotonic(), val)
    return val


def drop_cached(*keys: str) -> None:
    """清本进程的短缓存。先拿该键的计算锁：正在算的那一次（可能读的是改之前的）算完、写进缓存后再清，不会留下旧的。
    调用前先把连接还回连接池（事务已提交）。"""
    for k in keys:
        with _cache_lock:
            lock = _key_locks.setdefault(k, threading.Lock())
        with lock, _cache_lock:
            _cache.pop(k, None)


def _station_meta(c, station_id: int) -> dict:
    st = c.execute(
        "SELECT s.id, s.code, s.name, s.timezone, s.org_unit_id, t.name, s.tenant_id FROM station s "
        "JOIN tenant t ON t.id = s.tenant_id WHERE s.id = %s", (station_id,)).fetchone()
    if st is None:
        raise HTTPException(404, f"unknown station {station_id}")
    sid, code, name, tz, ou, tenant_name, tenant_id = st
    path = [r[0] for r in c.execute(
        "WITH RECURSIVE up AS (SELECT id, parent_id, name, 0 AS depth FROM org_unit WHERE id = %s "
        "UNION ALL SELECT o.id, o.parent_id, o.name, up.depth + 1 FROM org_unit o JOIN up ON o.id = up.parent_id) "
        "SELECT name FROM up ORDER BY depth DESC", (ou,)).fetchall()]
    # 空压机 + 计量它的电表的 p_total / energy 测点
    machines = c.execute(
        "SELECT cpr.code, cpr.name, cpr.rated, "
        "  (SELECT p.id FROM point p WHERE p.device_id = m.id AND p.key = 'p_total'), "
        "  (SELECT p.id FROM point p WHERE p.device_id = m.id AND p.key = 'energy_imp_kwh'), "
        "  (SELECT p.expected_interval_s FROM point p WHERE p.device_id = m.id AND p.key = 'p_total') "
        f"FROM device cpr LEFT JOIN device m ON m.measures_device_id = cpr.id AND m.kind = 'meter' AND {IN_USE.format(d='m')} "
        f"WHERE cpr.station_id = %s AND cpr.kind = 'compressor' AND {IN_USE.format(d='cpr')} ORDER BY cpr.code", (sid,)).fetchall()
    gws = [r[0] for r in c.execute("SELECT id FROM gateway WHERE station_id = %s", (sid,)).fetchall()]
    pts = {r[1] + ":" + r[2]: r[0] for r in c.execute(POINT_SQL, (tenant_id, code)).fetchall()}
    # 设备 + 测点清单（含接入状态），「等待接入」时前端列出来
    devs: dict[str, dict] = {}
    for dcode, dname, kind, model, pkey, pname, unit, pstatus, dtype, iv in c.execute(
            "SELECT d.code, d.name, d.kind, d.model, p.key, p.name, p.unit, p.status, d.device_type, p.expected_interval_s "
            f"FROM device d LEFT JOIN point p ON p.device_id = d.id WHERE d.station_id = %s AND {IN_USE.format(d='d')} "
            "ORDER BY d.id, p.id", (sid,)).fetchall():
        dv = devs.setdefault(dcode, {"code": dcode, "name": dname, "kind": kind, "model": model, "device_type": dtype,
                                     "points": []})
        if pkey:
            dv["points"].append({"key": pkey, "name": pname or pkey, "unit": unit, "status": pstatus,
                                 "expected_interval_s": iv})
    n_pts = sum(len(d["points"]) for d in devs.values())
    n_pending = sum(1 for d in devs.values() for p in d["points"] if p["status"] == "pending")
    return {"id": sid, "code": code, "name": name, "tz": tz, "path": [tenant_name, *path, name],
            "gateways": gws, "points": pts, "site_points": _site_points(c, sid), "devices": list(devs.values()),
            "status": "pending" if n_pts == n_pending else "active", "n_points": n_pts, "n_pending": n_pending,
            "machines": [{"code": m[0], "name": m[1], "rated": m[2] or {}, "p_pid": m[3], "e_pid": m[4], "iv": m[5] or 1}
                         for m in machines]}


def _state_sql(p_pid: int, rated_kw: float, interval_sql: str, extra: str = "") -> str:
    # 只拼接内部常量和数值（int/float），不拼接用户输入
    return (f"SELECT time, CASE WHEN quality <> 'GOOD' THEN NULL "
            f"WHEN value >= {LOAD_RATIO * rated_kw} THEN 1 WHEN value >= {STOP_RATIO * rated_kw} THEN 2 ELSE 0 END AS st, "
            f"value FROM telemetry WHERE point_id = {int(p_pid)} AND time > {interval_sql} {extra}")


def _machine_stats(c, m: dict, today_start: datetime) -> dict:
    """近 1 h 加载/卸载秒数、加卸载次数、电量；今日运行时长；最近一次停机时刻。
    和诊断任务共用 diag_task.machine_window（相邻样本时间差有界积分，审查 E11：不再把样本条数当秒数）。"""
    if m["p_pid"] is None:
        return {}
    cfg = {"state": {"load_ratio": LOAD_RATIO, "stop_ratio": STOP_RATIO}}
    now = datetime.now(timezone.utc)
    h = machine_window(c, m, now - timedelta(hours=1), now, cfg)
    # 今日运行时长：诊断任务每 60 s 刷新的小时聚合（同一积分口径），不再每次扫今日原始数据（总览慢路径 3 s → < 1 s）
    run_s = c.execute("SELECT coalesce(sum(load_s + unload_s), 0) FROM diag_hourly WHERE subject = %s AND hour >= %s "
                      "AND station_id = (SELECT d.station_id FROM point p JOIN device d ON d.id = p.device_id WHERE p.id = %s)",
                      (m["code"], today_start.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0), m["p_pid"])).fetchone()[0]
    rated = float(m["rated"].get("rated_kw", 37))
    # 最近一次运行时刻：先在 1 min 连续聚合里找最后一个有运行（GOOD 最大值 ≥ 停机阈值）的分钟，再只在那 1 分钟原始数据里取精确时刻。
    # 以前直接扫 24 h 原始数据：telemetry 按时间顺序写入，单个测点的行散在整个 chunk 里，冷态要读上 GB（11-15 总览 1 号站冷态 125 s）
    last_run = c.execute(
        "WITH b AS (SELECT max(bucket) AS b FROM telemetry_1m WHERE point_id = %(pid)s AND bucket > now() - interval '24 hours' "
        "  AND max >= %(thr)s) "
        "SELECT max(t.time) FROM b, telemetry t WHERE t.point_id = %(pid)s AND t.quality = 'GOOD' AND t.value >= %(thr)s "
        "  AND t.time >= b.b AND t.time < b.b + interval '1 minute' AND t.time > now() - interval '24 hours'",
        {"pid": int(m["p_pid"]), "thr": STOP_RATIO * rated}).fetchone()[0]
    return {"load_s": h.load_s, "unload_s": h.unload_s, "good_s": h.good_s, "kwh_1h": h.kwh, "cycles_1h": h.cycles,
            "run_h_today": float(run_s) / 3600.0, "last_run": last_run}


def _today_energy(station_id: int, tz) -> dict:
    """总览「今日电量」（P1-15，newco/energy.py:today）：有总表用总表（多块相加），没有总表用全部分表之和；
    不再只算计量空压机的那几块表。按站缓存 10 s（总览和冷站场景共用）。不受 ENERGY_CONFIG 开关影响。"""
    def run():
        with pool.connection() as c:
            return energy_mod.today(c, station_id, tz)
    return _cached(f"energy-today:{station_id}", 10, run)


def _slow_part(station_id: int) -> dict:
    """较重的统计（1 h / 今日），缓存 10 s。"""
    with pool.connection() as c:
        meta = _station_meta(c, station_id)
        tz = ZoneInfo(meta["tz"])
        now = datetime.now(tz)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        stats = {m["code"]: _machine_stats(c, m, today) for m in meta["machines"]}
        outlet_pid = meta["site_points"].get("p_outlet")
        outlet = None
        if outlet_pid:
            outlet = c.execute("SELECT avg(value) FROM telemetry WHERE point_id = %s AND quality = 'GOOD' "
                               "AND time > now() - interval '1 hour'", (outlet_pid,)).fetchone()[0]
    # 比功率（估算）= 60 × E / V，V = Σ 额定排气量 × 加载分钟数（无流量计）
    # 比功率只对定频（加载 / 卸载二态）机有意义：变频、启停式小机不计（审查 E2）
    sp_ms = [m for m in meta["machines"] if m["rated"].get("drive", "fixed") not in ("vsd", "start_stop")]
    kwh = sum(stats[m["code"]].get("kwh_1h", 0) for m in sp_ms)
    vol = sum(float(m["rated"].get("fad_m3min", 0)) * stats[m["code"]].get("load_s", 0) / 60 for m in sp_ms)
    cover = min((s.get("good_s", 0) / 3600 * 100 for s in stats.values()), default=0)
    lrs = [s["load_s"] / (s["load_s"] + s["unload_s"]) * 100 for s in stats.values()
           if s and s["load_s"] + s["unload_s"] > 0]
    trend = _hourly_trend(station_id, meta, tz)
    # 今日电量（缺表时不把其余表的和当全站，给小计；较昨日同时段只在昨天那段数据完整时给）
    et = _today_energy(station_id, tz)
    return {"meta": meta, "stats": stats, "today": today, "e_today": et["kwh"], "e_partial": et["partial"], "vs": et["vs_pct"],
            "e_source": et["source"], "e_estimated": et["estimated"], "e_no_point": et["no_point_meters"], "trend": trend,
            "sp": {"value": round(60 * kwh / vol, 2) if vol > 0 else None, "estimate": True, "window_min": 60,
                   "outlet_mpa": None if outlet is None else round(outlet, 3), "coverage_pct": round(cover)},
            "load_rate": round(sum(lrs) / len(lrs), 1) if lrs else None}


def _hourly_trend(station_id: int, meta: dict, tz, hours: int = 12) -> dict:
    """KPI 小趋势线：近 hours 个整点小时（诊断任务写的 diag_hourly）每小时用电 kWh、加载率 %、比功率（估算）。
    最后一个点是当前未满的小时，前端按「最后一个完整小时 vs 前几小时均值」画涨跌箭头。"""
    fad = {m["code"]: float(m["rated"].get("fad_m3min", 0)) for m in meta["machines"]}
    vsd = {m["code"] for m in meta["machines"] if m["rated"].get("drive") in ("vsd", "start_stop")}
    with pool.connection() as c:
        rows = c.execute(
            "SELECT hour, subject, good_s, load_s, unload_s, kwh FROM diag_hourly WHERE station_id = %s "
            "AND subject <> '_pressure' AND hour > now() - make_interval(hours => %s) ORDER BY hour",
            (station_id, hours)).fetchall()
    by: dict = {}
    in_use = {m["code"] for m in meta["machines"]}   # 已移出的机器近几小时可能还有小时聚合，不算进现在的趋势
    for hour, subj, good, ld, ul, kwh in rows:
        if subj not in in_use:
            continue
        h = by.setdefault(hour, {"kwh": 0.0, "lr": [], "vol": 0.0, "vkwh": 0.0, "good": 0.0})
        h["kwh"] += float(kwh or 0)
        h["good"] += float(good or 0)
        if subj not in vsd:
            if (ld or 0) + (ul or 0) > 0:
                h["lr"].append(ld / (ld + ul) * 100)
            h["vol"] += fad.get(subj, 0) * float(ld or 0) / 60
            h["vkwh"] += float(kwh or 0)
    pts = [{"t": h.astimezone(tz).isoformat(timespec="minutes"), "kwh": round(v["kwh"], 1),
            "load_rate": round(sum(v["lr"]) / len(v["lr"]), 1) if v["lr"] else None,
            "sp": round(60 * v["vkwh"] / v["vol"], 2) if v["vol"] > 0 else None} for h, v in sorted(by.items()) if v["good"] > 0]
    return {"hours": pts, "note": "每小时（诊断小时聚合，最后一点为当前小时，未满）"}


def _pressures(st: dict, site: dict[str, tuple]) -> dict[str, dict]:
    """看板顶上的 {"tank": {state, p_mpa}, "header": {…}}，和工艺图同一个来源；state：ok 有读数 / lost 接了但断数 / none 没接、或图上还没核对。site：{"tank" | "header": (标准测点接了没有, 现在的值)}，图上没绑时用它。
    图读不出来（布局坏了、库报错）时也只用标准测点，不影响总览其余的数。"""
    out = {}
    try:
        lay, marks = _twin_cached(st)
        live = _cached(f"twin-live:{st['id']}", 1.0, lambda: _twin_live(st))
        out = {k: twin.pressure_of(lay, live, k, marks) for k in site}
    except Exception as e:  # noqa: BLE001
        logging.getLogger("twin").warning("overview %s: 读孪生图的压力失败，用标准测点：%s", st["code"], type(e).__name__)
    res = {}
    for k, (wired, val) in site.items():
        state, v = out.get(k, ("unbound", None))
        if state == "unbound":
            state, v = ("none", None) if not wired else ("lost", None) if val is None else ("ok", val)
        res[k] = {"state": "none" if state == "pending" else state, "p_mpa": None if v is None else round(v, 4)}
    return res


@app.get("/api/overview", tags=[T.OVERVIEW])
def overview(st: StationDep):
    if _scene(st):   # 场景模块站（冷站）：KPI / 工况 / 诊断发现由场景配置驱动
        return _scene_overview(st)
    sid = st["id"]
    slow = _cached(f"slow:{sid}", 10, lambda: _slow_part(sid))
    meta, stats = slow["meta"], slow["stats"]
    tz = ZoneInfo(meta["tz"])
    pts = meta["points"]
    with pool.connection() as c:
        spts = meta["site_points"]
        want = [pid for pid in [spts.get("p_tank"), spts.get("p_outlet")] + [m["p_pid"] for m in meta["machines"]] if pid]
        # 标准测点还没接入（pending）的不算有：没有数可写，也不是断数
        wired = {r[0]: max(ONLINE_S, 3 * float(r[1] or 1)) for r in c.execute(   # 多久没来算断数：同工艺图，慢的点按 3 个周期
            "SELECT id, expected_interval_s FROM point WHERE id = ANY(%s) AND status <> 'pending'",
            ([p for p in (spts.get("p_tank"), spts.get("p_outlet")) if p],)).fetchall()}
        latest = {r[0]: (r[1], r[2], r[3]) for r in c.execute(
            "SELECT p, l.time, l.value, l.quality FROM unnest(%s::int[]) AS p CROSS JOIN LATERAL ("
            " SELECT time, value, quality FROM telemetry WHERE point_id = p AND time > now() - make_interval(secs => %s)"
            " ORDER BY time DESC LIMIT 1) l", (want, max([60.0, *wired.values()]))).fetchall()}
        last_seen = c.execute("SELECT max(ts_recv) FROM ingest_batch WHERE gateway_id = ANY(%s) "
                              "AND ts_recv > now() - interval '1 hour'", (meta["gateways"],)).fetchone()[0]
        gw_on = any(_gateway_on(c, st["id"]).values())
    now = datetime.now(tz)

    def good(pid, max_age_s=ONLINE_S):
        v = latest.get(pid)
        if not v or v[2] != "GOOD" or (now - v[0]).total_seconds() > max_age_s:
            return None
        return v[1]

    p_tank, p_out = good(spts.get("p_tank")), good(spts.get("p_outlet"))
    top = _pressures(st, {k: (pid in wired, good(pid, wired.get(pid, ONLINE_S))) for k, pid in (("tank", spts.get("p_tank")), ("header", spts.get("p_outlet")))})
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
            if rated.get("drive") in ("start_stop", "vsd") and state != "STOP":
                state = "RUN"   # 启停机 / 变频机没有加载 / 卸载二态
        s = stats.get(m["code"]) or {}
        lr = s["load_s"] / (s["load_s"] + s["unload_s"]) * 100 if s and s["load_s"] + s["unload_s"] else None
        # 角色暂按近 1 h 行为推断：加载率 ≥ 90% 主机；运行中其余为调节；停机为备用（以后改成配置项）
        role = rated.get("role") or ("备用" if state == "STOP" else "主机" if (lr or 0) >= 90 else "调节")
        machines.append({
            "id": m["code"], "name": m["name"], "rated_kw": rkw,
            "drive": {"fixed": "定频", "vsd": "变频", "start_stop": "启停式"}.get(rated.get("drive"), rated.get("drive", "")), "role": role,
            "state": state, "p_kw": None if kw is None else round(kw, 2),
            "outlet_mpa": None if state in ("STOP", "UNKNOWN") or p_out is None else round(p_out, 3),  # 站出口压力，无单机出口传感器
            "load_rate_1h_pct": None if lr is None else round(lr, 1),
            "cycles_1h": s.get("cycles_1h", 0), "run_h_today": round(s.get("run_h_today", 0), 2),
            "stopped_since": (s["last_run"].astimezone(tz).isoformat()
                              if state == "STOP" and s.get("last_run") else None),
        })
    comps = [m["rated"] for m in meta["machines"]]
    dg = _cached(f"diag:{sid}", 5, lambda: _diag_and_alarms(meta["id"], slow["today"]))
    diag_res, alarms = dg["diag"], dg["alarms"]
    h1 = (diag_res or {}).get("1h")
    sp = slow["sp"] if not h1 else {
        "value": h1["sp"]["value"], "estimate": True, "window_min": 60, "outlet_mpa": h1["sp"]["outlet_mpa"],
        "coverage_pct": None if h1["coverage_pct"] is None else round(h1["coverage_pct"])}
    running = sum(1 for m in machines if m["state"] in ("LOAD", "UNLOAD", "RUN"))
    try:   # 储气罐压力带（加载 / 卸载设定、末端最低需求）以孪生布局为准，曲线和工艺图同一套数
        lay = _twin_cached(st)[0]
        band = next((d["band"] for d in lay["devices"] if d["type"] == "tank" and d.get("has_points") and d.get("band")), None)
    except Exception:  # noqa: BLE001
        band = None
    metered = sum(1 for m in meta["machines"] if m["p_pid"])
    return {
        "ts": now.isoformat(timespec="seconds"),
        # status = pending：测点都还没接入（没有任何数据），前端各卡片 / 曲线显示「等待接入」
        "site": {"id": meta["code"], "station_id": meta["id"], "name": meta["name"], "path": meta["path"],
                 "status": meta["status"], "points": {"total": meta["n_points"], "pending": meta["n_pending"]},
                 # simulated：数据来自模拟器（经真实采集链路）。前端常驻「模拟数据」，设备显示「已接入（模拟）」
                 "simulated": station_simulated(meta["code"]),
                 "data_source": "simulated" if station_simulated(meta["code"]) else "field"},
        "gateway": {"online": gw_on,
                    "last_seen": last_seen.astimezone(tz).isoformat() if last_seen else None},
        "kpis": {
            "energy_today_kwh": None if slow["e_today"] is None else round(slow["e_today"], 3 if slow["e_today"] < 10 else 1),
            "energy_today_since": slow["today"].isoformat(),
            "energy_today_partial": slow.get("e_partial"),   # 缺表时：{subtotal, covered, of}，energy_today_kwh = null
            # 今日电量的口径（P1-15）：total_meters = 总表之和（多块相加）；all_meters = 没有总表，全部分表之和；null = 没有电表
            "energy_today_source": slow.get("e_source"),
            "energy_today_estimated": slow.get("e_estimated", False),   # 有只带功率的表，按功率积分估算
            "energy_today_no_point_meters": slow.get("e_no_point", 0),    # 电能、功率测点都没有的电表块数（不参与今日电量）
            "energy_vs_yesterday_pct": None if slow["vs"] is None else round(slow["vs"], 1),
            "sp": sp,   # 诊断任务算好的近 1 h 比功率（估算）；诊断结果还没出来时用实时算的
            "load_rate_pct": h1["load_rate_pct"] if h1 else slow["load_rate"],
            "devices": {"online": online, "total": len(machines), "running": running,
                        "stopped": sum(1 for m in machines if m["state"] == "STOP")},
            "alarms": dg["counts"],   # 独立 count 查询（未确认含更早未确认的）
        },
        "trend": slow.get("trend"),   # KPI 小趋势线：近 12 h 每小时用电 / 加载率 / 比功率（诊断小时聚合）
        "tank": {"p_mpa": None if p_tank is None else round(p_tank, 4),
                 "load_mpa": (band or {}).get("load_mpa") or min((r["load_mpa"] for r in comps if "load_mpa" in r), default=None),
                 "unload_mpa": (band or {}).get("unload_mpa") or max((r["unload_mpa"] for r in comps if "unload_mpa" in r), default=None),
                 "min_demand_mpa": (band or {}).get("low_mpa"), "high_mpa": (band or {}).get("high_mpa"),
                 "setpoint_source": "manual"},
        "header": {"p_mpa": None if p_out is None else round(p_out, 4)},
        "pressure": top,   # 看板顶上用这一份（和工艺图同一个来源）；上面 tank / header 照旧是标准测点，AI 巡检和诊断用
        # 总功率：有电表的机组全部读到有效功率才给值；缺台数时给 null + 小计（codex 第 3 条）
        "total_kw": round(total_kw, 2) if online and online >= metered else None,
        "total_kw_partial": None if not online or online >= metered else {
            "subtotal": round(total_kw, 2), "covered": online, "of": metered},
        "machines": machines,
        "waste": (diag_res or {}).get("waste"),   # 每年浪费估算（区间 + 假设）；诊断结果未出时为 null
        "diag": None if not diag_res else {"computed_at": diag_res["computed_at"], "version": diag_res["version"],
                                           "1h": diag_res["1h"], "today": diag_res["today"],
                                           "start_stop": diag_res.get("start_stop")},   # 启停式机口径（实验台）
        "alarms": alarms,
        "devices": meta["devices"],   # 设备 + 测点清单（含 status：pending 未接入 / active 已接入）
    }


def _dur(td: timedelta) -> str:
    s = int(td.total_seconds())
    return f"{s} s" if s < 120 else f"{s // 60} min" if s < 7200 else f"{s // 3600} h {s % 3600 // 60} min"


def _diag_and_alarms(station_id: int, today: datetime) -> dict:
    """最新一条诊断结果 + 今日告警（今日开始的，加上更早开始但仍待处理的：未恢复，或未确认的一次性事件），待处理置顶。"""
    with pool.connection() as c:
        row = c.execute("SELECT result FROM diag_result WHERE station_id = %s AND computed_at > now() - interval '10 minutes' "
                        "ORDER BY computed_at DESC LIMIT 1", (station_id,)).fetchone()
        rows = c.execute(
            "SELECT id, started_at, ended_at, severity, title, descr, acked_at, rule, subject FROM alarm "
            f"WHERE station_id = %s AND (started_at >= %s OR {pending_sql('')}) "
            f"ORDER BY {pending_sql('')} DESC, started_at DESC LIMIT 100",   # 活动置顶（审查 E6）；事件类未确认的也置顶（99zi）
            (station_id, today)).fetchall()
        # 计数单独查（审查 E6：以前从最多 100 条的列表里数，较早的活动严重告警可能被挤掉）
        cnt = c.execute(
            "SELECT count(*) FILTER (WHERE acked_at IS NULL), count(*) FILTER (WHERE started_at >= %(t)s), "
            "  count(*) FILTER (WHERE ended_at IS NULL), count(*) FILTER (WHERE ended_at IS NULL AND acked_at IS NULL), "
            "  count(*) FILTER (WHERE severity = 'critical' AND (ended_at IS NULL OR started_at >= %(t)s)) "
            "FROM alarm WHERE station_id = %(s)s AND (started_at >= %(t)s OR ended_at IS NULL OR acked_at IS NULL)",
            {"s": station_id, "t": today}).fetchone()
        users = user_rules(c, ((station_id, r[7]) for r in rows))
    tz = today.tzinfo
    return {"diag": row[0] if row else None,
            "counts": {"unacked": cnt[0], "today": cnt[1], "active": cnt[2], "active_unacked": cnt[3], "critical": cnt[4]},
            "alarms": [{
        "id": str(r[0]), "time": r[1].astimezone(tz).isoformat(timespec="seconds"),
        "ended_at": r[2].astimezone(tz).isoformat(timespec="seconds") if r[2] else None, "active": r[2] is None,
        "severity": r[3], "title": r[4], "desc": r[5] + ("" if r[2] is None or is_event(r[7]) else f"（已恢复，持续 {_dur(r[2] - r[1])}）"),   # 一次性事件没有恢复（99zi）
        "acked": r[6] is not None, "acked_at": r[6].astimezone(tz).isoformat(timespec="seconds") if r[6] else None,
        "rule": r[7], "rule_name": rule_name(r[7], users.get((station_id, r[7]), (None,))[0]), "subject": r[8]} for r in rows]}


@app.post("/api/alarms/{alarm_id}/ack", tags=[T.ALARMS])
def ack_alarm(alarm_id: int, request: Request):
    """确认告警（幂等：已确认的返回原确认时间和确认人）。告警所在站不在管辖范围 → 403；viewer 不能确认 → 403。"""
    with pool.connection() as c, c.transaction():   # 业务修改与审计同一事务
        a = c.execute("SELECT station_id FROM alarm WHERE id = %s", (alarm_id,)).fetchone()
        # 不存在：管理员 404；其他人一律 403（不暴露别的站的告警 id 是否存在）；viewer 不能确认 → 403
        authz.principal(c, request).require_station(a[0] if a else None, f"alarm {alarm_id} not found or not in your scope",
                                                    ACK_ROLES, "viewer cannot acknowledge alarms")
        row = alarm_lifecycle.ack(c, alarm_id, request.state.user)
        if row is not None:
            audit_mod.audit(c, request, "alarm.ack", "alarm", alarm_id, station_id=a[0])
    if row is None:
        raise HTTPException(404, f"unknown alarm {alarm_id}")
    with _cache_lock:
        for k in [k for k in _cache if k.startswith("diag:")]:
            del _cache[k]
    return {"id": str(row[0]), "acked": True, "acked_at": row[1].isoformat(timespec="seconds")}


# =====================================================================
# 数字孪生（newco/twin.py；口径见 twin/fable-review-v1.md）
# =====================================================================
# 静态 layout（设备、类型、工艺连接、坐标、测点映射）前端只拉一次；动态 live 只带状态和最新值，每秒轮询。
def _twin_station(request: Request, station: str) -> dict:
    """路径里的站 id 或 code，按管辖范围校验（复用 current_station：越权 403）。"""
    return current_station(request, station_id=station, station=None)


def _twin_auto_on() -> bool:
    """TWIN_AUTO（组态孪生图计划 Q4）：没有手写文件的站用通用自动底图（twin_auto）。默认关：先在一个站看效果，PR-9 再全开。"""
    return os.environ.get("TWIN_AUTO", "").strip().lower() in ("1", "true", "yes", "on")


def _twin_layout(st: dict) -> dict:
    return _twin_compose(st)[0]


def _twin_cached(st: dict) -> tuple[dict, frozenset]:
    """(看板用的布局, 图上还没核对的绑定)，按站缓存 30 秒。两样放同一份缓存：免得一新一旧，把待核对的当成没绑。"""
    def load():
        lay, meta = _twin_compose(st)
        return lay, meta["marks"]
    return _cached(f"twin-layout:{st['id']}", 30, load)


def _twin_compose(st: dict, pick=None, conn=None) -> tuple[dict, dict]:
    """看板布局：pick = None 时按「数据库已发布 > 仓库文件 > config-local > 自动底图」取第一份能用的。
    孪生图管理接口（newco/api_admin_twin.py）另外用：pick = {"id", "mode", "content"} 只看这一份（草稿 / 某个版本，不读已发布、
    不读文件）；pick = "auto" 只看通用自动底图（不看 TWIN_AUTO）。conn：管理接口在自己的事务里校验时传入，不另占连接池。
    返回 (布局, meta)：meta = {source: db | repo | local | pick | auto | default（最后用的是哪份）, tried: 先试的那份（db / repo / local / None）,
    error: 退回自动图的原因, issues: 逐项核对 + 改动层合并的问题, fail_issues: 整份不可用时的 error 清单, ctx: 本站设备 / 测点 / 站房类型}。"""
    auto = _twin_auto_on() or pick == "auto"
    log = logging.getLogger("twin")
    with (contextlib.nullcontext(conn) if conn is not None else pool.connection()) as c:
        # 数据库已发布的版本优先（计划 §4.4，Q3）。读失败（表还没建 / 已回滚、权限、连接）只记日志、按没有处理：
        # 连接池是 autocommit，这一句失败不影响下面几句
        pub = pick if isinstance(pick, dict) else None
        if pick is None:
            try:
                pub = twin_store.published(c, st["id"], st["tenant_id"])
            except psycopg.Error as e:
                log.warning("twin layout %s/%s: 读已发布版本失败，按没有处理：%s", st["tenant_id"], st["code"], type(e).__name__)
        # measures（这台设备计量的是哪台机）这里不用再看被计量的机器是否在用：它只在自动布局里给电表找机器用
        # （twin.default_layout / twin_auto），而已移出的机器本来就不在下面的 devs 里，不会有节点去取它。
        # 类型 / 型号的孪生模板 / 类别角色只给自动底图用（twin_auto.generate）：类型取设备上的，没有时取型号的类别
        every = [{"code": r[0], "name": r[1], "kind": r[2], "model": r[3], "rated": r[4] or {}, "measures": r[5], "retired": r[6],
                  "device_type": r[7], "twin_template": r[8], "role": r[9]}
                 for r in c.execute(
                     "SELECT d.code, d.name, d.kind, d.model, d.rated, m.code, d.status = 'retired', "
                     "  coalesce(d.device_type, dm.category_code), dm.twin_template, dc.role FROM device d "
                     "LEFT JOIN device m ON m.id = d.measures_device_id "
                     # 型号只认本站服务商看得见的（公共 + 本站服务商私有，P2-06a）：别家的私有型号不给模板 / 类别
                     "LEFT JOIN device_model dm ON dm.id = d.model_id AND "
                     + model_vis.model_sql("dm", "ARRAY[(SELECT agent_id FROM station WHERE id = %(sid)s)]") + " "
                     "LEFT JOIN device_category dc ON dc.code = coalesce(d.device_type, dm.category_code) "
                     "WHERE d.station_id = %(sid)s ORDER BY d.id",
                     {"sid": st["id"]}).fetchall()]
        every_pstat = {f"{r[0]}:{r[1]}": (r[2], r[3]) for r in c.execute(
            "SELECT d.code, p.key, p.status, d.status = 'retired' FROM point p JOIN device d ON d.id = p.device_id WHERE d.station_id = %s",
            (st["id"],)).fetchall()}
        # 已发布的改动层总是合并到通用自动底图上（不看 TWIN_AUTO：改动层是对着它编的，老的默认图 id / 模板都不同）
        overlay = pub is not None and pub["mode"] == "overlay"
        stype = (c.execute("SELECT station_type FROM station WHERE id = %s", (st["id"],)).fetchone()[0]
                 if auto or overlay or pick is not None else None)
    # 已移出的设备不上孪生：自动布局不给它生成节点，它的测点按「缺失」处理（不取实时值）。
    # 「是否属于本站」仍按全部设备判：手写布局里还留着已移出的设备不算配置错
    devs = [d for d in every if not d["retired"]]
    pstat = {k: v[0] for k, v in every_pstat.items() if not v[1]}
    found: list[dict] = []
    where: list[str] = []
    fail: list[dict] = []
    raw_error: str | None = None   # 编译错误原文：只给 meta（管理接口按编辑权限下发），不进看板

    def fix(doc: dict) -> dict:
        # 逐项降级（计划 §4.3）：不属于本站的设备 / 测点、一端没了的管道逐项摘掉，其余照常显示（不再整份作废）
        doc, issues = twin.reconcile(doc, every, every_pstat)
        found.extend(issues)
        return doc
    who = "手写布局" if pub is None else "已发布的布局" if pick is None else "这一份布局"
    try:
        if pub is not None:
            # 改动层合并的问题（孤儿项等）只给管理接口；看板只按逐项核对的问题给 layout_warning（同改前）
            raw = twin_store.build(pub, lambda: twin_auto.generate(st["code"], devs, pstat, stype), fix, found if pick is not None else None)
        elif pick is None:
            raw = twin.load_layout(st["code"], st["tenant_id"], fix=fix, where=where)
        else:
            raw = None
        warning = None
        lay = None if raw is None else twin.resolve_layout(raw, devs, pstat)
    except twin.LayoutError as e:   # 结构坏 / 模板没了（compile_site 有 error）：不展示残缺布局，按本站设备清单生成自动布局
        # 原文（第一条编译错误：节点 id / 模板名，整份拷错时可能是别站设备编码）不进看板：看板对所有能看站的人只给通用说明；
        # 原文只放进 meta["error"]，由管理接口按编辑权限下发（api_admin_twin）。日志按计划 §4.3 只记条数
        log.warning("twin layout %s/%s unusable: %d 处编译错误", st["tenant_id"], st["code"], len(e.issues))
        lay, fail, raw_error = None, e.issues, str(e)
        warning = f"{who}有 {len(e.issues)} 处错误，已改用自动布局"
    except (ValueError, TypeError, AttributeError, KeyError) as e:   # 手写文件其他结构问题（类型不认识、坏 JSON…）：同样退回
        log.warning("twin layout %s/%s unusable: %s", st["tenant_id"], st["code"], e)
        lay, warning = None, f"{who}结构有误，已改用自动布局"
        fail = [{"level": "error", "code": "bad_structure", "msg": f"结构有误：{e}"}]
    tried = "db" if pub is not None and pick is None else (where[-1] if where else None)
    source = tried if pick is None else "pick"
    if lay is not None and found:
        # 问题清单只记日志；看板对所有人只给一句提示（详细清单等管理平台接口按编辑权限下发，计划 §3.2 / PR-4）
        log.warning("twin layout %s/%s: %s", st["tenant_id"], st["code"], [i["msg"] for i in found[:5]])
        warning = f"{who}有 {len(found)} 项与本站对不上（设备 / 测点不在本站、管道缺一端或引用了图上没有的设备），已逐项摘除，其余照常显示"
        mine = {d["code"] for d in every}
        # 摘完后没有任何节点还关联本站设备（设备是本站的、或还绑着本站测点；整份拷错了文件）：只剩空骨架不如自动图
        # （PR-2 Opus 第 2 轮建议 1）。留下的绑定都是本站测点（别站的已被 reconcile 摘掉）
        if any(i["code"] == "device_gone" for i in found) and not any(d.get("device") in mine or d.get("points") for d in lay["devices"]):
            lay, warning = None, f"{who}里的设备都不在本站，已改用自动布局"
    if lay is None:
        raw = None
        if auto:
            raw = twin_site.compile_site(twin_auto.generate(st["code"], devs, pstat, stype))
            if any(i["level"] == "error" for i in raw["issues"]):   # 自动底图不该有 error；有就记日志、退回老的默认图
                log.warning("twin auto %s/%s: %s", st["tenant_id"], st["code"], raw["issues"][:5])
                raw = None
        lay = twin.resolve_layout(raw or twin.default_layout(st["code"], devs), devs, pstat)
        source = "auto" if raw else "default"
    lay.update(station_id=st["id"], station_code=st["code"], station_name=st["name"], layout_warning=warning,
               simulated=station_simulated(st["code"]),
               data_source="simulated" if station_simulated(st["code"]) else "field",
               legend={"measured": "实测：有测点的读数", "estimated": "估算：由实测推算（无流量计）",
                       "illustrative": "示意：由状态推断的动画 / 通断，不是测量"})
    return lay, {"source": source, "tried": tried, "error": raw_error or warning, "issues": found, "fail_issues": fail,
                 "marks": frozenset(twin_store.guessed(pub["content"])) if pub is not None else frozenset(),
                 "ctx": {"devs": devs, "every": every, "pstat": pstat, "every_pstat": every_pstat, "stype": stype}}


@app.get("/api/admin/model-library", tags=[T.DEVICES])
def model_library(request: Request):
    """设备模型库页（只给平台管理员）：设备模板清单（模板 → 3D 模型类型 + 默认参数、标准测点）。非管理员 403。"""
    with pool.connection() as c:
        authz.principal(c, request).require_admin_scope("twin_models")   # 能力表：只有平台管理员（第 17 段；二期起和型号库 models 分开）
    from . import twin_site
    return {"templates": twin_site.load_templates(), "schema": twin_site.SCHEMA_V2}


# 服务商管理接口（/api/admin/agents*、/api/admin/audit）在 newco/api_admin.py。


@app.get("/api/stations/{station}/twin/layout", tags=[T.TWIN])
def twin_layout(station: str, request: Request):
    """看板布局（静态）。can_edit：能在管理平台编辑这个站的孪生图（twin_layout 写权限且看得见该站；演示账号为 false），
    看板据此显示「编辑孪生图 ↗」。layout_warning 只给 can_edit 的人（计划 §3.2：客户看了也处理不了），其他人为 null；
    编译提醒清单 issues 不下发（逐项清单只在管理平台接口按编辑权限给，PR-9a）。"""
    st = _twin_station(request, station)
    require_product(st, "realtime")   # 2D / 3D 孪生属于实时监控（设备运维）
    lay = _twin_cached(st)[0]
    with pool.connection() as c:   # 缓存的布局按站共用；编辑权限按人，每次现算（Principal 在本请求里已查过，这里不再查库）
        sc = authz.principal(c, request).admin_scope("twin_layout", True)
    can_edit = bool(sc and sc.sees_station(st["id"]))
    return {**{k: v for k, v in lay.items() if k not in ("issues", *twin_store.EDITOR_ONLY)}, "can_edit": can_edit,
            "layout_warning": lay.get("layout_warning") if can_edit else None}


# 模拟站（config/stations.yaml + 站点配置 data_source）：前端加常驻「模拟数据」水印，徽标写「模拟·实测通道」


@app.get("/api/stations/{station}/twin/live", tags=[T.TWIN])
def twin_live(station: str, request: Request):
    """鉴权在前（按用户管辖范围），之后按站缓存 1 s 并合并并发：同站多块屏幕共用一次查询。属于设备运维模块（同 /api/realtime）。"""
    st = _twin_station(request, station)
    require_product(st, "realtime")
    return _cached(f"twin-live:{st['id']}", 1.0, lambda: _twin_live(st))


def _twin_live(st: dict) -> dict:
    lay = _twin_cached(st)[0]
    refs = sorted({p["point"] for d in lay["devices"] for p in d["points"].values()})
    tz = ZoneInfo(st["tz"])
    with pool.connection() as c:
        rows = c.execute(
            "SELECT d.code || ':' || p.key, p.status, l.value, l.quality, extract(epoch FROM now() - l.time), "
            "  p.expected_interval_s, p.unit FROM point p JOIN device d ON d.id = p.device_id "
            "LEFT JOIN LATERAL (SELECT time, value, quality FROM telemetry t WHERE t.point_id = p.id "
            "  AND t.time > now() - make_interval(secs => greatest(300, 3 * p.expected_interval_s)) "
            "  ORDER BY time DESC LIMIT 1) l ON true "
            f"WHERE d.station_id = %s AND d.code || ':' || p.key = ANY(%s) AND {IN_USE.format(d='d')}", (st["id"], refs)).fetchall()
        last_seen = c.execute("SELECT max(ts_recv) FROM ingest_batch b JOIN gateway g ON g.id = b.gateway_id "
                              "WHERE g.station_id = %s AND b.ts_recv > now() - interval '1 hour'",
                              (st["id"],)).fetchone()[0]
        gw_on = any(_gateway_on(c, st["id"]).values())
    # 第 6 项 = 测点自己的单位（流量按它写）；第 5 项 = 预期周期：孪生按测点判离线（max(15 s, 3 × 周期)，方案 v3 修订 §3.4）
    latest = {r[0]: (r[2], r[3], None if r[4] is None else float(r[4]), r[1], r[5], r[6]) for r in rows}
    now = datetime.now(timezone.utc)
    gw_age = None if last_seen is None else (now - last_seen).total_seconds()
    pending = all(r[1] == "pending" for r in rows) if rows else True
    gw_online = None if pending else gw_on
    today = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    dg = _cached(f"diag:{st['id']}", 5, lambda: _diag_and_alarms(st["id"], today))
    ss = (dg["diag"] or {}).get("start_stop")
    e_today = None
    if ss is not None:   # 启停式小机：大屏要今日用电（电能表差值，和总览「今日用电」同一口径、同一缓存）
        try:
            e_today = _cached(f"slow:{st['id']}", 10, lambda: _slow_part(st["id"]))["e_today"]
        except Exception:   # noqa: BLE001 — 今日用电拿不到不影响孪生实时数据
            logging.getLogger("twin").exception("energy today for twin live")
    sc, extra, scene_live = _scene(st), None, None
    if sc:
        env = _scene_env(st)["env"]
        extra = _scene_device_values(sc, lay, env)
        scene_live = {"notice": sc.get("notice"), "kpis": _scene_kpis(sc, env, dg["counts"]),
                      "loops": {lp["id"]: {"flow": (env.get(lp["flow"]) or 0) > 5,
                                           "values": [{"key": k, "name": nm, "unit": u, "dp": dp, "value": env.get(k)}
                                                      for k, nm, u, dp in lp.get("values", [])]}
                                for lp in (lay.get("view2d") or {}).get("loops", [])}}
    live = twin.build_live(lay, latest, gateway_online=gw_online, gateway_age_s=gw_age,
                           diag_1h=(dg["diag"] or {}).get("1h"), alarms=dg["alarms"],
                           diag_at=(dg["diag"] or {}).get("computed_at"), waste=(dg["diag"] or {}).get("waste"),
                           start_stop=ss, energy_today_kwh=e_today, extra_values=extra)
    if not pending:
        twin_since.add(pool, st["id"], lay, live, _cached)   # 停机停了多久、断数断了多久和上次读数
    if scene_live:
        live["scene"] = scene_live
    live.update(ts=datetime.now(tz).isoformat(timespec="seconds"), station_id=st["id"],
                status="pending" if pending else "active")
    return live


# =====================================================================
# 数据监控：实时监控 / 历史曲线 / 告警（11-12，设计稿 design/monitoring/，口径见 newco/monitor.py）
# =====================================================================
from . import monitor  # noqa: E402
from . import device_types  # noqa: E402
from .diag_task import rules_for  # noqa: E402

KIND_NAME = {"compressor": "空压机", "meter": "电表", "ai_module": "采集模块", "sensor": "传感器", "other": "其他"}


def _type_name(dtype: str | None, kind: str) -> str:
    """设备类型的中文名：类型字典按开关取（device_types.types()，P2-03a），不认识的按 kind。"""
    return device_types.types().get(dtype or "", KIND_NAME.get(kind, kind))


def _limits_cfg() -> dict:
    try:
        return load_yaml("point-limits.yaml") or {}
    except OSError:
        return {}


def _alarm_rules() -> dict:
    """告警规则快照（ALARM_RULES_SOURCE = yaml 时每次读 YAML，同上线前；db 时读库，缓存 10 s；第 15 段）。"""
    from .alarm_rules import api_snapshot
    return api_snapshot(pool)


def _gateway_ages(c, station_id: int) -> dict[str, float | None]:
    out = {r[0]: None for r in c.execute("SELECT id FROM gateway WHERE station_id = %s", (station_id,)).fetchall()}
    for gw, age in c.execute(
            "SELECT b.gateway_id, extract(epoch FROM now() - max(b.ts_recv)) FROM ingest_batch b JOIN gateway g ON g.id = b.gateway_id "
            "WHERE g.station_id = %s AND b.ts_recv > now() - interval '1 hour' GROUP BY 1", (station_id,)).fetchall():
        out[gw] = float(age)
    return out


def _machine_state(kw: float | None, rated: dict) -> str | None:
    if kw is None:
        return None
    rkw = float(rated.get("rated_kw", 37))
    st = "LOAD" if kw >= LOAD_RATIO * rkw else "UNLOAD" if kw >= STOP_RATIO * rkw else "STOP"
    if rated.get("drive") in ("start_stop", "vsd") and st != "STOP":
        st = "RUN"
    return st


def _realtime(st: dict) -> dict:
    tz = ZoneInfo(st["tz"])
    lcfg, rules = _limits_cfg(), rules_for(_alarm_rules(), st["code"])
    with pool.connection() as c:
        devs = c.execute(
            "SELECT d.id, d.code, d.name, d.kind, d.device_type, d.model, d.rated, d.gateway_id, m.code, m.name, m.rated, m.kind "
            # 已移出项目的设备（device.status = retired，行和历史保留）不上实时页：不占设备卡片，也不计入摘要和总功率（P1-06）
            # 被计量的机器自己已移出时也不带出来（否则电表卡片还挂着它的运行状态，「运行台数」会比「共几台」多）
            "FROM device d LEFT JOIN device m ON m.id = d.measures_device_id AND m.station_id = d.station_id AND m.status <> 'retired' "
            "WHERE d.station_id = %s AND d.status <> 'retired' ORDER BY d.id",
            (st["id"],)).fetchall()
        pts = c.execute(
            "SELECT p.device_id, p.key, p.name, p.unit, p.status, p.expected_interval_s, md.code, md.name, "
            "  l.value, l.quality, extract(epoch FROM now() - l.time), l.time, "
            "  g.value, extract(epoch FROM now() - g.time), g.time "
            "FROM point p JOIN device d ON d.id = p.device_id "
            f"LEFT JOIN device md ON md.id = p.measures_device_id AND {IN_USE.format(d='md')} "
            "LEFT JOIN LATERAL (SELECT time, value, quality FROM telemetry t WHERE t.point_id = p.id "
            "  AND t.time > now() - interval '24 hours' ORDER BY time DESC LIMIT 1) l ON true "
            "LEFT JOIN LATERAL (SELECT time, value FROM telemetry t WHERE t.point_id = p.id AND t.quality = 'GOOD' "
            "  AND t.time > now() - interval '24 hours' ORDER BY time DESC LIMIT 1) g ON true "
            "WHERE d.station_id = %s AND d.status <> 'retired' ORDER BY p.device_id, p.id", (st["id"],)).fetchall()
        gws, gw_on = _gateway_ages(c, st["id"]), _gateway_on(c, st["id"], monitor.STALE_MIN_S)
        gw_names = dict(c.execute("SELECT id, name FROM gateway WHERE station_id = %s", (st["id"],)).fetchall())
        main_removed = _main_meter_removed(c, st["id"])
        total_ids = {r[0] for r in c.execute("SELECT device_id FROM energy_meter WHERE station_id = %s AND is_total", (st["id"],))}
    pending_station = all(p[4] == "pending" for p in pts) if pts else True
    gw_online = {g: (None if pending_station else gw_on.get(g, False)) for g in gws}
    station_gw_online = None if pending_station else (any(gw_online.values()) if gw_online else None)
    max_unload = max((float((d[6] or {}).get("unload_mpa", 0)) for d in devs if d[3] == "compressor"), default=0) or None
    by_dev: dict[int, list] = {}
    for p in pts:
        by_dev.setdefault(p[0], []).append(p)
    out_devs, machines = [], {}
    order = {k: i for i, k in enumerate(monitor.PRIMARY_KEYS)}
    for did, code, name, kind, dtype, model, rated, gwid, mcode, mname, mrated, mkind in devs:
        plist = by_dev.get(did)
        if not plist:
            continue   # 没有测点的设备（空压机本体、电源…）由计量它的设备卡片带出
        dinfo = {"code": code, "max_unload_mpa": max_unload,
                 "measures_rated_kw": (mrated or {}).get("rated_kw") if mkind == "compressor" else None}
        gon = gw_online.get(gwid) if gwid in gw_online else station_gw_online
        rows = []
        for (_, key, pname, unit, pstatus, iv, mdc, mdn, val, q, age, t, gval, gage, gt) in plist:
            cl = monitor.classify(status=pstatus, quality=q, age_s=None if age is None else float(age),
                                  good_age_s=None if gage is None else float(gage), expected_interval_s=iv,
                                  gateway_online=gon)
            lim = monitor.limits_for(key, dinfo, st["code"], lcfg, rules)
            shown = gval if gval is not None else None
            over = monitor.check_limit(shown, lim) if cl["q"] in ("ok", "stale") else None
            rows.append({"key": key, "name": monitor.point_name(key, pname), "unit": unit, "value": shown,
                         "time": gt.astimezone(tz).isoformat(timespec="seconds") if gt else None,
                         "age_s": None if gage is None else round(float(gage), 1), "expected_interval_s": iv,
                         "q": cl["q"], "reason": cl["reason"], "over": over, "limit": lim,
                         "primary": key in order, "measures": {"code": mdc, "name": mdn} if mdc else None})
        rows.sort(key=lambda r: (order.get(r["key"], 99), r["key"]))
        qs = [r["q"] for r in rows]
        n_over = sum(1 for r in rows if r["over"])
        if all(q == "pending" for q in qs):
            dst, txt = "pending", "等待接入"
        elif all(q in ("offline", "pending") for q in qs):
            reasons = {r["reason"] for r in rows if r["q"] == "offline"}
            dst, txt = "offline", "断线 · " + "、".join(sorted(reasons))
        else:
            n_off, n_st = qs.count("offline"), qs.count("stale")
            parts = [f"{n_off} 个断线" if n_off else "", f"{n_st} 个超时" if n_st else "", f"{n_over} 个越限" if n_over else ""]
            parts = [x for x in parts if x]
            dst, txt = ("warn", " · ".join(parts)) if parts else ("ok", "在线")
        last_good = max((r["time"] for r in rows if r["time"]), default=None)
        mach = None
        if mkind == "compressor":
            kw = next((r["value"] for r in rows if r["key"] == "p_total" and r["q"] == "ok"), None)
            stt = _machine_state(kw, mrated or {})
            mach = {"code": mcode, "name": mname, "state": stt, "rated_kw": (mrated or {}).get("rated_kw"),
                    "drive": (mrated or {}).get("drive")}
            machines[mcode] = mach
        out_devs.append({"code": code, "name": name, "kind": kind, "kind_name": KIND_NAME.get(kind, kind),
                         "device_type": dtype, "type_name": _type_name(dtype, kind),
                         "model": model, "gateway": gwid, "gateway_online": gon, "status": dst, "status_text": txt,
                         "last_good": last_good, "machine": mach, "measures": {"code": mcode, "name": mname} if mcode else None,
                         "points": rows,
                         "n_over": n_over})
    rank = {"offline": 0, "warn": 1, "ok": 2, "pending": 3}
    out_devs.sort(key=lambda d: rank[d["status"]])
    allp = [p for d in out_devs for p in d["points"]]

    def site_pt(key):
        return next((p for d in out_devs if d["kind"] in ("ai_module", "sensor") for p in d["points"] if p["key"] == key), None)

    def site_val(key):
        p = site_pt(key)
        return p["value"] if p and p["q"] == "ok" else None
    top = _pressures(st, {k: ((p := site_pt(key)) is not None and p["q"] != "pending", site_val(key)) for k, key in (("tank", "p_tank"), ("header", "p_outlet"))})
    main_codes = {d[1] for d in devs if d[3] == "meter" and d[0] in total_ids}
    meter_kw = [next((p for p in d["points"] if p["key"] == "p_total"), None) for d in out_devs if d["kind"] == "meter"
                and (not main_codes or d["code"] in main_codes)]
    meter_kw = [p for p in meter_kw if p]
    total = round(sum(p["value"] for p in meter_kw), 2) if meter_kw and all(p["q"] == "ok" for p in meter_kw) else None
    comps = [d for d in devs if d[3] == "compressor"]
    return {
        "ts": datetime.now(tz).isoformat(timespec="seconds"), "tz": st["tz"],
        "station": {"id": st["id"], "code": st["code"], "name": st["name"], "status": "pending" if pending_station else "active",
                    "simulated": station_simulated(st["code"])},
        "gateways": [{"id": g, "name": gw_names.get(g) or "", "online": gw_online[g], "age_s": None if a is None else round(a, 1)}
                     for g, a in gws.items()],
        "summary": {"devices": len(out_devs), "devices_online": sum(1 for d in out_devs if d["status"] in ("ok", "warn")),
                    "points": len(allp), "ok": sum(1 for p in allp if p["q"] == "ok"),
                    "stale": sum(1 for p in allp if p["q"] == "stale"), "offline": sum(1 for p in allp if p["q"] == "offline"),
                    "pending": sum(1 for p in allp if p["q"] == "pending"), "over": sum(1 for p in allp if p["over"])},
        "process": {"p_tank": site_val("p_tank"), "p_outlet": site_val("p_outlet"), "pressure": top, "total_kw": total,
                    "total_partial": None if total is not None or not meter_kw else {
                        "covered": sum(1 for p in meter_kw if p["q"] == "ok"), "of": len(meter_kw)},
                    # 总进线表被移出了：上面的总功率是各分表之和（main_codes 只含在用的表），给页面一句说明
                    "total_note": MAIN_REMOVED_NOTE if main_removed and not main_codes and meter_kw else None,
                    "running": sum(1 for m in machines.values() if m["state"] in ("LOAD", "UNLOAD", "RUN")),
                    "machines": len(comps)},
        "devices": out_devs,
        **({"scene": {"notice": sc.get("notice"), "process": _scene_process(sc, _scene_env(st)["env"])}} if (sc := _scene(st)) else {}),
    }


@app.get("/api/realtime", tags=[T.REALTIME])
def realtime(st: StationDep):
    """实时监控：本站按设备分组的测点最新值 + 数据质量（正常 / 超时 / 断线 / 未接入）+ 越限 + 工况摘要。
    鉴权在前，结果按站缓存 1 s（多块屏幕共用一次查询）。属于设备运维模块（PRODUCT_ENFORCE=1 且没开通 → 403 product_not_enabled）。"""
    require_product(st, "realtime")
    return _cached(f"realtime:{st['id']}", 1.0, lambda: _realtime(st))


# ---------- 历史曲线 ----------
RANGES = {"10m": 600, "1h": 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
import contextvars  # noqa: E402
st_for_derived: contextvars.ContextVar = contextvars.ContextVar("st_for_derived")   # 派生测点取数时需要站信息
MAX_SERIES = 6


def _resolve_point(c, st: dict, ref: str) -> dict | None:
    """device:key 或站级虚拟点 → {ids, unit, name, device, device_name, iv}。"""
    if ref.startswith("calc:"):   # 场景派生测点（EER、制冷量、逼近度…）
        sc = _scene(st)
        did = ref[5:]
        if not sc or did not in sc["derived"]:
            return None
        m = scene_mod.derived_meta(sc, did)
        return {"ids": [], "unit": m["unit"], "name": m["name"], "key": did, "device": "calc", "device_name": "计算值",
                "iv": 10, "virtual": True, "derived": did, "basis": m["basis"], "kind": m["kind"]}
    if ref == "site:p_total":
        rows = _site_power_rows(c, st["id"])
        if not rows:
            return None
        dname = ("总进线电表" if len(rows) == 1 else f"全站（{len(rows)} 块总表之和）") if rows[0][2] \
            else f"全站（{MAIN_REMOVED_NOTE}）" if _main_meter_removed(c, st["id"]) else "全站（各电表之和）"
        return {"ids": [r[0] for r in rows], "unit": "kW", "name": "全站总功率", "key": "p_total", "device": "site",
                "device_name": dname, "iv": max(r[1] for r in rows), "virtual": True}
    if ref in SITE_ALIASES:
        pid = _site_points(c, st["id"]).get(SITE_ALIASES[ref])
        if pid is None:
            return None
        r = c.execute("SELECT d.code, p.key FROM point p JOIN device d ON d.id = p.device_id WHERE p.id = %s", (pid,)).fetchone()
        ref = f"{r[0]}:{r[1]}"
    dev, _, key = ref.partition(":")
    # 按 设备:测点 显式选的：已移出设备的测点也能取（看它移出前的历史），名字后面标出来
    r = c.execute("SELECT p.id, p.unit, p.name, d.code, d.name, p.expected_interval_s, d.status = 'retired' FROM point p "
                  "JOIN device d ON d.id = p.device_id WHERE d.station_id = %s AND d.code = %s AND p.key = %s", (st["id"], dev, key)).fetchone()
    if r is None:
        return None
    return {"ids": [r[0]], "unit": r[1], "name": monitor.point_name(key, r[2]), "key": key, "device": r[3],
            "device_name": r[4] + (RETIRED_SUFFIX if r[6] else ""), "iv": r[5], "virtual": False}


def _site_power_rows(c, station_id: int) -> list[tuple]:
    """全站总功率用哪些电表：有「总进线」表（energy_meter.is_total）就只用总表（冷站：总表 + 主机分表，不能相加，Codex 3），
    多块总表（多路进线，决策记录 2026-12-10）全部相加，同用能分析的电量口径（energy.pick_total：总表之和，多块相加）；
    没有总表时各电表之和（空压站：每台机一块表）。只算在用的表：已移出的表停了数，算进来总功率会一直缺数。
    总表全部被移出后按各分表之和算（_main_meter_removed 给页面一个说明）。返回 [(测点 id, 预期周期, 是否总表)]。"""
    rows = c.execute(f"SELECT p.id, p.expected_interval_s, {IS_TOTAL.format(d='d')} FROM point p "
                     "JOIN device d ON d.id = p.device_id WHERE d.station_id = %s AND d.kind = 'meter' AND p.key = 'p_total' "
                     f"AND {IN_USE.format(d='d')} ORDER BY d.code", (station_id,)).fetchall()
    main = [r for r in rows if r[2]]
    return main or rows


def _main_meter_removed(c, station_id: int) -> bool:
    """这个站的总进线表是不是被移出了（有已移出的总表，且没有在用的总表）：是的话总功率是按分表合计的，页面要说明。"""
    return bool(c.execute(
        "SELECT bool_or(d.status = 'retired') AND NOT bool_or(d.status <> 'retired') FROM device d "
        f"WHERE d.station_id = %s AND d.kind = 'meter' AND {IS_TOTAL.format(d='d')}", (station_id,)).fetchone()[0])


# 多表求和按小时判完整时，一块表这一小时的有效样本数要达到它满小时样本数的多少。90%：3 块表各 ≥ 90% 时同时有数的时间至少 70%，
# 「A 表前半小时 + B 表后半小时」这种拼接被排除（决策记录 2026-12-09）。
SITE_HOUR_COMPLETE = 0.9
# 「满小时样本数」= 这块表前后 SITE_HOUR_NEIGHBOR 小时内（按时间范围取，共 7 小时；查询区间外的邻近小时也算，
# 免得同一小时随查询区间不同时空时有）n_good 最多的那小时。
# 不用配置的采集周期算：模拟预灌 / 真机上报的周期和测点配置不一定一致（见单表分支的注释，11/13）；
# 也不取整个窗口的最大值：演示站先有 10 秒一条的预灌、后有 1 秒一条的实时，窗口跨两段时预灌那段会全部判空。
# 采样周期切换处最多空 3 小时；盲区：一块表连续 7 小时以上每小时都只报一半，会当成完整（等同周期变了）。
SITE_HOUR_NEIGHBOR = 3
# 还没结束的小时不输出、也不算缺数（Fable 定，12-09）：样本没攒够不等于缺数，否则长窗口曲线右端每小时约 :30–:54 会出现一段
# 1 个半小时的「无数据」灰带。刚结束的那小时晚到的数据（网关缓存补传、连续聚合刷新）再给 SITE_HOUR_GRACE_S 秒，期间也当没结束。
SITE_HOUR_GRACE_S = 600


def _site_hour_cut(pt: dict, t0: datetime, bucket: int, now: datetime | None = None) -> datetime | None:
    """多表求和走「按小时判」时（见 _series_rows 多表分支）返回分界：这之后的小时还没结束（含整点后 SITE_HOUR_GRACE_S 秒内
    刚结束的那小时），不输出、结尾缺数也只算到这里；其余情形（单表、派生、原始值、按分钟判）返回 None。"""
    if pt.get("derived") or len(pt.get("ids") or []) < 2 or bucket == 0:
        return None
    now = now or datetime.fromtimestamp(_time.time(), timezone.utc)
    if bucket < 3600 and t0 >= now - timedelta(days=760):
        return None
    return (now - timedelta(seconds=SITE_HOUR_GRACE_S)).astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)


def _series_rows(c, pt: dict, t0: datetime, t1: datetime, bucket: int, now: datetime | None = None) -> list[list]:
    """[[ms, avg, min, max, 有效秒数], ...]；虚拟总功率：在 1 s（原始）/ 1 min / 1 h（聚合）基础格上所有电表都有有效值才求和，
    再向上聚合（Codex 5：不能把 A 表前半小时和 B 表后半小时拼成「完整」的一小时；审查 E14）。1 h 基础格怎么算「有有效值」见多表分支。"""
    if pt.get("derived"):
        return _derived_rows(c, st_for_derived.get(), _scene(st_for_derived.get()), pt["derived"], t0, t1, bucket)
    n = len(pt["ids"])
    iv = float(pt.get("iv") or 1)
    if bucket == 0:
        if n == 1:
            rows = c.execute(
                "SELECT (extract(epoch FROM time) * 1000)::bigint, CASE WHEN quality = 'GOOD' THEN value END "
                "FROM telemetry WHERE point_id = %s AND time >= %s AND time < %s ORDER BY time",
                (pt["ids"][0], t0, t1)).fetchall()
        else:   # 原始值求和：按秒对齐（同一网关同一拍）
            rows = c.execute(
                "WITH s AS (SELECT point_id, time_bucket(INTERVAL '1 second', time) AS t, avg(value) FILTER (WHERE quality = 'GOOD') AS v "
                "  FROM telemetry WHERE point_id = ANY(%(ids)s) AND time >= %(t0)s AND time < %(t1)s GROUP BY 1, 2) "
                "SELECT (extract(epoch FROM t) * 1000)::bigint, CASE WHEN count(v) = %(n)s THEN sum(v) END "
                "FROM s GROUP BY t ORDER BY t", {"ids": pt["ids"], "t0": t0, "t1": t1, "n": n}).fetchall()
        return [[t, v, None, None, None] for t, v in rows]
    # 聚合源（单表；多表求和另见下面）：≥ 1 天格查 telemetry_1d，≥ 1 h 格查 telemetry_1h（> 10 天 / > 180 天），否则 telemetry_1m；
    # 1m 只留 25 个月，更早的窗口改查 1h。grain = 源表一格的秒数（有效时长 = 有数据的格数 × grain）
    if bucket >= 86400:
        tbl, grain = "telemetry_1d", 86400
    elif bucket >= 3600 or t0 < datetime.now(timezone.utc) - timedelta(days=760):
        tbl, grain = "telemetry_1h", 3600
    else:
        tbl, grain = "telemetry_1m", 60
    if n == 1:
        rows = c.execute(
            "SELECT (extract(epoch FROM time_bucket(make_interval(secs => %(b)s), bucket)) * 1000)::bigint AS t, "
            "  sum(avg * n_good) / nullif(sum(n_good), 0), min(min), max(max), count(*) FILTER (WHERE n_good > 0) "
            f"FROM {tbl} WHERE point_id = %(id)s AND bucket >= %(t0)s AND bucket < %(t1)s GROUP BY 1 ORDER BY 1",
            {"b": bucket, "id": pt["ids"][0], "t0": t0, "t1": t1}).fetchall()
        # 有效时长按「有数据的 1 分钟格数 × 60 s」算，不用样本数 × 采集周期：模拟预灌 / 真机上报周期和测点配置的周期不一定一致，
        # 之前冷站预灌每 10 s 一个点、配置 iv 更短，导致区间电量少算约 6 倍（11/13 修）
        return [[t, v, lo, hi, None if k is None else min(bucket, float(k) * grain)] for t, v, lo, hi, k in rows]
    # 多块电表求和（全站总功率）：只统计所有表同时有数的时段（决策记录 2026-12-09，Fable 定）。
    #   按分钟判（出图格 < 1 小时，且 1m 还在保留期内；自动选格时即窗口 ≤ 10 天）：1 分钟格所有表都有有效值才求和，再平均到出图格；
    #   按小时判（出图格 ≥ 1 小时——自动选格时窗口 > 10 天，调用方也可以显式要 1 小时格——或早于 1m 保留期）：每块表这一小时
    #   n_good > 0 且 ≥ SITE_HOUR_COMPLETE × 满小时样本数（前后 SITE_HOUR_NEIGHBOR 小时内的最大值），才算这块表这一小时完整；
    #   所有表都完整的小时才求和，小时值 / 天值 = 完整小时的均值，有效秒数 = 完整小时数 × 3600。
    #   还没结束的小时（含整点后 10 分钟内刚结束的那小时）不输出，history_series 的结尾缺数也只算到它之前（_site_hour_cut）。
    #   小时格不按分钟判：线上实测 180 天窗口从 1m 读要 16.5 秒、90 天 3.4 秒，按小时判 3 年 0.85 秒（12-09 只读测量）。
    # 不再像以前那样直接查 1h / 1d：一格里每块表「有一个样本」就相加，A 表前半小时 + B 表后半小时也会拼成一格「完整」的值。
    cut = _site_hour_cut(pt, t0, bucket, now)   # now 由 history_series 传入：同一次请求的 SQL 分界和结尾缺数用同一个「现在」
    if cut is None:
        rows = c.execute(
            "WITH m AS (SELECT bucket, CASE WHEN count(avg) = %(n)s THEN sum(avg) END AS v "
            "  FROM telemetry_1m WHERE point_id = ANY(%(ids)s) AND bucket >= %(t0)s AND bucket < %(t1)s GROUP BY bucket) "
            "SELECT (extract(epoch FROM time_bucket(make_interval(secs => %(b)s), bucket)) * 1000)::bigint AS t, avg(v), count(v) "
            "FROM m GROUP BY 1 ORDER BY 1", {"b": bucket, "ids": pt["ids"], "t0": t0, "t1": t1, "n": n}).fetchall()
        return [[t, v, None, None, float(k) * 60] for t, v, k in rows]
    rows = c.execute(
        "WITH h AS (SELECT point_id, bucket, avg, n_good, max(n_good) OVER (PARTITION BY point_id ORDER BY bucket "
        "    RANGE BETWEEN make_interval(hours => %(nb)s) PRECEDING AND make_interval(hours => %(nb)s) FOLLOWING) AS full_n "
        "  FROM telemetry_1h WHERE point_id = ANY(%(ids)s) AND bucket >= %(t0)s - make_interval(hours => %(nb)s) "
        "    AND bucket < %(t1)s + make_interval(hours => %(nb)s)), "
        "m AS (SELECT bucket, CASE WHEN count(*) FILTER (WHERE n_good > 0 AND n_good >= %(r)s * full_n) = %(n)s "
        "  THEN sum(avg) END AS v FROM h WHERE bucket >= %(t0)s AND bucket < %(te)s GROUP BY bucket) "
        "SELECT (extract(epoch FROM time_bucket(make_interval(secs => %(b)s), bucket)) * 1000)::bigint AS t, avg(v), count(v) "
        "FROM m GROUP BY 1 ORDER BY 1",
        {"b": bucket, "ids": pt["ids"], "t0": t0, "t1": t1, "te": min(t1, cut), "n": n, "r": SITE_HOUR_COMPLETE,
         "nb": SITE_HOUR_NEIGHBOR}).fetchall()
    return [[t, v, None, None, float(k) * 3600] for t, v, k in rows]


def _round(v, unit):
    if v is None:
        return None
    return round(v, 4 if unit == "MPa" else 3)


def history_series(c, st: dict, refs: list[str], t0: datetime, t1: datetime, bucket: int) -> list[dict]:
    st_for_derived.set(st)
    out = []
    t0_ms, t1_ms = int(t0.timestamp() * 1000), int(t1.timestamp() * 1000)
    for ref in refs:
        pt = _resolve_point(c, st, ref)
        if pt is None:
            out.append({"id": ref, "missing": True, "data": [], "gaps": [], "stats": {}})
            continue
        now = datetime.fromtimestamp(_time.time(), timezone.utc)
        raw = _series_rows(c, pt, t0, t1, bucket, now)
        stats = monitor.series_stats(raw, pt["unit"], bucket, pt["iv"])
        # 只保留有效值，缺数（无数据 / 质量差 / 缺表）一律由 with_gaps 按间隔插断点并计入缺数时长（Codex 6）
        rows = [[r[0], _round(r[1], pt["unit"]), _round(r[2], pt["unit"]), _round(r[3], pt["unit"])] for r in raw if r[1] is not None]
        tail_ms = min(t1_ms, int(now.timestamp() * 1000))
        if (cut := _site_hour_cut(pt, t0, bucket, now)) is not None:   # 多表按小时判：还没结束的小时不算缺数
            tail_ms = min(tail_ms, int(cut.timestamp() * 1000))
        data, gaps = monitor.with_gaps(rows, monitor.gap_threshold_ms(bucket, pt["iv"]), t0_ms, tail_ms)
        out.append({"id": ref, "name": pt["name"], "unit": pt["unit"], "key": pt["key"], "device": pt["device"],
                    "device_name": pt["device_name"], "virtual": pt["virtual"], "expected_interval_s": pt["iv"],
                    **({"basis": pt["basis"], "kind": pt["kind"]} if pt.get("derived") else {}),
                    "data": data, "gaps": gaps,
                    "stats": {k: (_round(v, pt["unit"]) if k != "n" else v) for k, v in stats.items()}})
    return out


def _parse_range(range_: str | None, start: int | None, end: int | None) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)
    if start is not None:
        try:
            t0 = datetime.fromtimestamp(start / 1000, timezone.utc)
            t1 = datetime.fromtimestamp(end / 1000, timezone.utc) if end is not None else now
        except (OverflowError, OSError, ValueError):
            raise ApiError(400, "bad start / end", code="invalid_time_range") from None
    else:
        t1 = now
        t0 = now - timedelta(seconds=RANGES.get(range_ or "24h", 86400))
    t1 = min(t1, now + timedelta(minutes=1))   # 先截到现在，再校验顺序（Codex 18：未来范围会变成负跨度）
    if t1 <= t0:
        raise ApiError(400, "end must be after start (and start must be in the past)", code="invalid_time_range")
    if (t1 - t0).total_seconds() > monitor.MAX_RANGE_S:
        raise ApiError(400, f"range too long (max {monitor.MAX_RANGE_S // 86400} days)", code="invalid_time_range")
    return t0, t1


@app.get("/api/history", tags=[T.REALTIME])
def history(st: StationDep, points: str = Query(..., description="逗号分隔：device:key 或 site:p_total / site:p_tank / site:p_outlet"),
            range: str | None = Query(None, pattern="^(10m|1h|24h|7d|30d)$"),  # noqa: A002
            start: int | None = Query(None, description="ms"), end: int | None = Query(None, description="ms"),
            bucket: int | None = Query(None, description="可选：要求更粗的粒度（秒，60/300/900/3600），只会变粗不会变细；手机 24 h 用 300")):
    """历史曲线：按范围自动选粒度（≤ 2 h 原始；≤ 2 天 1 min；≤ 10 天 15 min；≤ 180 天 1 h；更长 1 天），> 2 h 查连续聚合（1m / 1h / 1d）。
    data = [[ms, 均值, 最小, 最大], ...]；缺数处插 [ms, null…] 断点，gaps = 缺数区间；虚拟总功率缺任一电表的格为 null。"""
    refs = [p.strip() for p in points.split(",") if p.strip()]
    if not refs or len(refs) > MAX_SERIES:
        raise ApiError(400, f"1-{MAX_SERIES} points", code="too_many_points")
    t0, t1 = _parse_range(range, start, end)
    bucket = monitor.coarsen_bucket(monitor.pick_bucket((t1 - t0).total_seconds()), bucket)
    with pool.connection() as c:
        series = history_series(c, st, refs, t0, t1, bucket)
    tz = ZoneInfo(st["tz"])
    return {"station_id": st["id"], "tz": st["tz"], "start": t0.astimezone(tz).isoformat(timespec="seconds"),
            "end": t1.astimezone(tz).isoformat(timespec="seconds"), "start_ms": int(t0.timestamp() * 1000),
            "end_ms": int(t1.timestamp() * 1000), "bucket_s": bucket, "bucket_label": monitor.bucket_label(bucket),
            "series": series}


@app.get("/api/history/points", tags=[T.REALTIME])
def history_points(st: StationDep):
    """历史曲线测点选择器：按设备分组（含站级虚拟点「全站总功率」）。
    已移出项目的设备也列出来（要能看它移出前的历史）：组上带 retired = true（页面在名字后面标「已移出」），排在最后；
    「全站总功率」只算在用的电表；总进线表被移出、改按分表合计时，这个点带 caveat（一句口径说明，页面要直接显示出来，
    不能只放在悬停提示里），这时哪怕在用的分表只剩一块也给出这个点（否则页面上没有地方放这句说明）；
    本来就没有总表、只有一块电表的站不出这个点（和那块表自己的功率是同一条线）；只有一块在用总表的站也不出（同理）；
    多块在用总表（多路进线）时出，口径是总表之和。"""
    with pool.connection() as c:
        rows = c.execute(
            "SELECT d.code, d.name, d.kind, d.device_type, p.key, p.name, p.unit, p.status, d.status = 'retired' FROM point p "
            "JOIN device d ON d.id = p.device_id WHERE d.station_id = %s ORDER BY d.id, p.id", (st["id"],)).fetchall()
    order = {k: i for i, k in enumerate(monitor.PRIMARY_KEYS)}
    groups: dict[str, dict] = {}
    n_meters = 0
    for dcode, dname, kind, dtype, key, pname, unit, status, retired in rows:
        g = groups.setdefault(dcode, {"device": dcode, "name": dname, "kind": kind,
                                      "type_name": _type_name(dtype, kind), "retired": retired,
                                      "points": []})
        g["points"].append({"id": f"{dcode}:{key}", "key": key, "name": monitor.point_name(key, pname), "unit": unit,
                            "status": status, "primary": key in order})
        if kind == "meter" and key == "p_total" and not retired:
            n_meters += 1
    for g in groups.values():
        g["points"].sort(key=lambda p: (order.get(p["key"], 99), p["key"]))
    out = list(groups.values())
    out.sort(key=lambda g: (g["retired"], {"ai_module": 0, "sensor": 1, "meter": 2}.get(g["kind"], 3)))
    sc = _scene(st)
    with pool.connection() as c:
        n_main = sum(1 for r in _site_power_rows(c, st["id"]) if r[2])
        main_removed = not n_main and _main_meter_removed(c, st["id"])
    # 没有在用的总表时出「全站总功率」这个站级点：平时要两块表以上才有意义（一块表时它就是那块表的功率）；
    # 总表被移出后只要还有在用的分表（哪怕只剩一块）就出，口径说明（caveat）要靠它带到页面上；
    # 多块在用总表（多路进线）时也出，这时是总表之和
    if n_main > 1:
        out.insert(0, {"device": "site", "name": "全站", "kind": "site", "type_name": "站级", "retired": False,
                       "points": [{"id": "site:p_total", "key": "p_total", "name": "全站总功率", "unit": "kW",
                                   "status": "active", "primary": True, "note": f"{n_main} 块总表之和"}]})
    elif not n_main and (n_meters > 1 or (main_removed and n_meters >= 1)):
        out.insert(0, {"device": "site", "name": "全站", "kind": "site", "type_name": "站级", "retired": False,
                       "points": [{"id": "site:p_total", "key": "p_total", "name": "全站总功率", "unit": "kW",
                                   "status": "active", "primary": True,
                                   "note": f"{MAIN_REMOVED_NOTE}（{n_meters} 块电表）" if main_removed else f"{n_meters} 块电表之和",
                                   **({"caveat": MAIN_REMOVED_NOTE} if main_removed else {})}]})
    if sc:   # 场景派生测点（计算值，按同一公式逐格算）
        pts = []
        for did in sc.get("history_points") or []:
            m = scene_mod.derived_meta(sc, did)
            pts.append({"id": m["id"], "key": did, "name": m["name"], "unit": m["unit"], "status": "active", "primary": True,
                        "note": m["basis"], "derived": True, "est": m["kind"] == "estimated"})
        out.insert(0, {"device": "calc", "name": "计算值（派生测点）", "kind": "site", "type_name": "站级 · 计算", "retired": False,
                       "points": pts})
    return {"station_id": st["id"], "groups": out, **({"notice": sc.get("notice")} if sc else {})}


# ---------- 告警 ----------
def _rule_text(rule: str, r: dict | None) -> str:
    """告警规则的触发 / 恢复条件（详情页「规则」行）。"""
    if not r:
        return ""
    md = r.get("min_duration_s")
    keep = f"持续 {monitor.fmt_age(md)}" if md else "立即"
    clr = f"并持续 {monitor.fmt_age(r.get('clear_after_s', 30))}"
    if rule == "band_wide":
        return f"触发：近 1 h P95−P5 > {r['threshold_mpa']} MPa，{keep}；恢复：< {r.get('clear_below_mpa', r['threshold_mpa'])} MPa {clr}"
    if rule == "cycles_high":
        return f"触发：近 1 h 加卸载 > {r['threshold_per_h']} 次/h，{keep}；恢复：< {r.get('clear_below_per_h', r['threshold_per_h'])} 次/h {clr}"
    if rule == "pressure_low":
        run = "（空压机运行中才判，全部停机即恢复）" if r.get("when") == "machine_running" else ""
        return (f"触发：近 {r['avg_s']} s 均值 < {r['min_mpa']} MPa，{keep}{run}；"
                f"恢复：≥ {r['min_mpa'] + r.get('clear_hysteresis_mpa', 0):g} MPa {clr}")
    if rule == "point_stale":
        return f"触发：测点超过 max({r.get('max_age_s', 60)} s, 3 × 预期周期) 无有效数据；恢复：重新收到数据{clr}"
    if rule == "gateway_offline":
        return f"触发：网关 > {r['max_age_s']} s 无上报；恢复：重新上报{clr}"
    if rule == "unregistered_device":
        return f"触发：网关上报的设备被 ingest 拒收（未建档 / 不归本网关 / 未在设备库登记）；恢复：{r.get('window_s', 600)} s 内不再被拒收{clr}"
    if rule == "lora_offline":
        return f"触发：LoRa 设备超过 max(60 s, 3 × 上报周期) 无上行；恢复：重新上行{clr}"
    if rule == "sensor_open":
        return f"触发：4–20 mA 读数 < 3.8 mA（断线）或 > 20.5 mA（超量程）；恢复：读数恢复正常{clr}"
    if rule == "plug_off":
        return f"触发：插座状态 = 断电；恢复：通电{clr}"
    if r.get("_scene"):   # 场景模块规则（冷站）
        sup = f"；加减机后 {monitor.fmt_age(r['suppress'])} 内不判" if r.get("suppress") else ""
        return f"触发：{r['text']}，{keep}；恢复：{r['clear_text']} {clr}{sup}"
    return ""


SEVERITIES = ("critical", "warning", "info")


def _alarm_stations(request: Request, station_id: str | None) -> list[dict]:
    """station_id = 'all' → 全部可见站；否则同 current_station（越权 403）。"""
    if station_id == "all":
        with pool.connection() as c:
            vis = authz.principal(c, request).stations
            rows = c.execute("SELECT id, tenant_id, code, name, timezone FROM station WHERE id = ANY(%s)", (list(vis),)).fetchall()
        return [{"id": r[0], "tenant_id": r[1], "code": r[2], "name": r[3], "tz": r[4], "roles": vis[r[0]]} for r in rows]
    return [current_station(request, station_id=station_id, station=None)]


def _alarm_json(r, tz, names: dict, rules_by_station: dict, roles_by_station: dict, users: dict) -> dict:
    """users = user_rules(...)：自动化规则的名字和说明。"""
    user = users.get((r[1], r[2]))
    (aid, sid, rule, subj, sev, title, descr, value, thr, started, ended, acked_at, acked_by, updated) = r
    now = datetime.now(timezone.utc)
    return {"id": str(aid), "station_id": sid, "station_name": names.get(sid), "rule": rule, "rule_name": rule_name(rule, user and user[0]),
            "subject": subj, "severity": sev, "title": title, "desc": descr, "value": value, "threshold": thr,
            "started_at": started.astimezone(tz).isoformat(timespec="seconds"),
            "ended_at": ended.astimezone(tz).isoformat(timespec="seconds") if ended else None, "active": ended is None,
            "duration_s": round(((ended or now) - started).total_seconds()),
            "acked": acked_at is not None, "acked_at": acked_at.astimezone(tz).isoformat(timespec="seconds") if acked_at else None,
            "acked_by": acked_by, "rule_text": user[1] if user else _rule_text(rule, (rules_by_station.get(sid) or {}).get(rule)),
            "can_ack": bool(roles_by_station.get(sid, set()) & ACK_ROLES)}


ALARM_COLS = ("SELECT a.id, a.station_id, a.rule, a.subject, a.severity, a.title, a.descr, a.value, a.threshold, a.started_at, "
              "a.ended_at, a.acked_at, a.acked_by, a.updated_at FROM alarm a ")


_SEV_RANK = "(CASE a.severity WHEN 'critical' THEN 3 WHEN 'warning' THEN 2 ELSE 1 END)"
_A_ID, _A_T = listing.SortKey("a.id", True, "int"), "a.started_at"
ALARM_SORTS: listing.Sorts = {   # 规范 §4：默认进行中置顶；时间正序 / 倒序（可跳日期）；严重级
    "active": (listing.SortKey("(a.ended_at IS NULL)", True, "bool"), listing.SortKey(_A_T, True, "time"), _A_ID),
    "-started_at": (listing.SortKey(_A_T, True, "time"), _A_ID),
    "started_at": (listing.SortKey(_A_T, False, "time"), listing.SortKey("a.id", False, "int")),
    "-severity": (listing.SortKey(_SEV_RANK, True, "int"), listing.SortKey(_A_T, True, "time"), _A_ID),
}
ALARM_TIME_SORTS = ("-started_at", "started_at")


def _alarm_time(raw: str | None, name: str) -> datetime | None:
    """since / until：纯数字按毫秒（旧式，AI 工具 / 旧链接兼容），否则 ISO 8601 或 YYYY-MM-DD（北京时间）。"""
    if raw is None or raw.strip() == "":
        return None
    s = raw.strip()
    if s.isascii() and s.isdigit():
        try:
            return datetime.fromtimestamp(int(s) / 1000, timezone.utc)
        except (OverflowError, OSError, ValueError):
            raise ApiError(400, f"{name} out of range", "invalid_time_range")
    return listing.parse_time(s)[0]


@app.get("/api/alarms", tags=[T.ALARMS])
def alarms(request: Request, station_id: str | None = Query(None, description="站 id / code，或 all = 全部可见站"),
           station: str | None = None,
           status: str = Query("active", pattern="^(active|history|all|unacked)$"),
           severity: str | None = Query(None, description="逗号分隔 critical,warning,info；不认识的值 400 invalid_filter"),
           since: str | None = Query(None, description="与该时刻之后有重叠的告警（开始 ≥ since，或仍未恢复，或恢复 ≥ since）。ISO 8601 / YYYY-MM-DD；纯数字按毫秒（旧式）"),
           until: str | None = Query(None, description="开始时间上限（ISO 为半开 <；纯数字毫秒为 ≤，旧式）"),
           sort: str | None = Query(None, description="active（默认：进行中置顶，再按开始时间倒序）/ -started_at / started_at / -severity"),
           q: str | None = Query(None, description="搜索标题、对象（设备 / 测点），不分大小写包含匹配"),
           lp: listing.CursorParams = Depends(listing.cursor_params),
           limit: int | None = Query(None, ge=1, le=500, deprecated=True, description="旧参数：不带 cursor / anchor 时按旧语义 offset 分页、保留原条数（≤500）；与 cursor 同用时等同 page_size（超过 100 按 100）"),
           offset: int | None = Query(None, ge=0, deprecated=True, description="旧参数，不能和 cursor / anchor 同用；用了不返回 next_cursor")):
    """告警列表，游标分页（列表分页规范 §3、§6 第 1 项）+ 计数 counts（独立查询，与分页、anchor 无关）。
    当前 = 未恢复（一次性事件：未确认且未关闭）；历史 = 其余；unacked = 未确认（含已恢复未确认）。计数 active 只数未恢复的。没带 cursor 也没带 with_total 的旧式请求照旧返回精确 total。"""
    if limit is not None:
        lp = dataclasses.replace(lp, page_size=min(limit, listing.PAGE_SIZE_MAX))
        if offset is None and not lp.cursor and not lp.anchor:
            offset = 0   # 旧式 limit 请求走 offset 分支、保留原条数（≤500）：截到 100 会让 limit=200&offset=200 的旧客户端漏数据（Codex 审查 2）
    sname = listing.parse_sort(sort, ALARM_SORTS, "active")
    if lp.anchor and sname not in ALARM_TIME_SORTS:
        raise ApiError(400, "anchor only works with sort=-started_at or started_at", "invalid_anchor")
    if offset is not None and (lp.cursor or lp.anchor):
        raise ApiError(400, "offset cannot be combined with cursor / anchor", "invalid_cursor")
    sevs = listing.parse_multi(severity, "severity", allowed=SEVERITIES)
    qq = listing.parse_q(q)
    t_since, t_until = _alarm_time(since, "since"), _alarm_time(until, "until")
    if t_since and t_until and t_until <= t_since:
        raise ApiError(400, "until must be later than since", "invalid_time_range")
    sts = _alarm_stations(request, station_id or station)   # 先解析站（会借自己的连接），再借查询连接：避免一个请求同时占两条（Codex 1）
    ids = [s["id"] for s in sts]
    tz = ZoneInfo("Asia/Shanghai")
    today = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    # 单站用等值条件：= ANY(数组) 规划器不当常量，ORDER BY 用不上 (station_id, started_at, id) 索引（Fable 审查 2）
    args: dict = {"sid": ids[0]} if len(ids) == 1 else {"ids": ids}
    conds = ["a.station_id = %(sid)s" if len(ids) == 1 else "a.station_id = ANY(%(ids)s)",
             # 当前 = 待处理（状态类未恢复 + 事件类未确认未关闭，99zi）；历史 = 其余；两页签不重叠
             {"active": pending_sql("a"), "history": f"NOT {pending_sql('a')}", "unacked": "a.acked_at IS NULL"}.get(status),
             listing.multi_condition("a.severity", sevs, args, "sev"),
             listing.search_condition(["a.title", "a.subject"], qq, args)]
    if t_since is not None:
        conds.append("(a.started_at >= %(since)s OR a.ended_at IS NULL OR a.ended_at >= %(since)s)")
        args["since"] = t_since
    if t_until is not None:
        conds.append("a.started_at <= %(until)s" if until.strip().isascii() and until.strip().isdigit() else "a.started_at < %(until)s")
        args["until"] = t_until
    keys = ALARM_SORTS[sname]
    if sname == "active" and status in ("active", "history"):   # 页签内「是否进行中」是常量：去掉这一位，单站时 ORDER BY 能直接走 (station_id, started_at, id) 索引
        keys = keys[1:]
    cols = ALARM_COLS.removeprefix("SELECT ").removesuffix(" FROM alarm a ")
    legacy = not lp.cursor and not lp.with_total
    with pool.connection() as c:
        if offset is not None:
            rows = c.execute(f"SELECT {cols} FROM alarm a{listing._where(conds)} ORDER BY {listing.order_by(keys)} "
                             "LIMIT %(_l)s OFFSET %(_o)s", {**args, "_l": limit or lp.page_size, "_o": offset}).fetchall()
            page = {"items": rows, "page_size": lp.page_size, "next_cursor": None}
        else:
            page = listing.fetch_cursor(c, cols=cols, from_sql="alarm a", conds=conds, args=args, sort=sname, keys=keys, params=lp)
        if legacy:
            page["total"] = c.execute(f"SELECT count(*) FROM alarm a{listing._where(conds)}", args).fetchone()[0]
        cnt = c.execute(
            "SELECT count(*) FILTER (WHERE ended_at IS NULL), count(*) FILTER (WHERE acked_at IS NULL), "
            "  count(*) FILTER (WHERE started_at >= %(today)s), "
            "  count(*) FILTER (WHERE ended_at IS NULL AND severity = 'critical'), "
            "  count(*) FILTER (WHERE ended_at IS NULL AND severity = 'warning'), "
            "  count(*) FILTER (WHERE ended_at IS NULL AND severity = 'info'), "
            f"  count(*) FILTER (WHERE ended_at IS NOT NULL AND acked_at IS NULL AND NOT {unacked_event_sql('')}), "   # 已恢复未确认：不含事件（99zi）
            f"  count(*) FILTER (WHERE {pending_sql('')}), "   # 待处理 = 「当前」页签条数（不带筛选）
            f"  count(*) FILTER (WHERE {pending_sql('')} AND severity = 'critical'), "
            f"  count(*) FILTER (WHERE {pending_sql('')} AND severity = 'warning'), "
            f"  count(*) FILTER (WHERE {pending_sql('')} AND severity = 'info') "
            "FROM alarm WHERE station_id = ANY(%(ids)s) AND (ended_at IS NULL OR acked_at IS NULL OR started_at >= %(today)s)",
            {"ids": ids, "today": today}).fetchone()
        users = user_rules(c, ((r[1], r[2]) for r in page["items"]))
    raw = _alarm_rules()
    rules_by = {s["id"]: rules_for(raw, s["code"]) for s in sts}
    names = {s["id"]: s["name"] for s in sts}
    roles = {s["id"]: s["roles"] for s in sts}
    return {**page, "stations": [{"id": s["id"], "code": s["code"], "name": s["name"]} for s in sts],
            "counts": {"active": cnt[0], "unacked": cnt[1], "today": cnt[2],
                       "active_by_severity": {"critical": cnt[3], "warning": cnt[4], "info": cnt[5]}, "ended_unacked": cnt[6],
                       "pending": cnt[7], "pending_by_severity": {"critical": cnt[8], "warning": cnt[9], "info": cnt[10]}},
            "items": [_alarm_json(r, tz, names, rules_by, roles, users) for r in page["items"]]}


@app.get("/api/alarms/{alarm_id}", tags=[T.ALARMS])
def alarm_detail(alarm_id: int, request: Request):
    """告警详情 + 触发前后曲线（开始前 30 min 到 恢复后 10 min / 现在；至少开始后 30 min）。越权 403。"""
    with pool.connection() as c:
        r = c.execute(ALARM_COLS + "WHERE a.id = %s", (alarm_id,)).fetchone()
        roles = authz.principal(c, request).require_station(r[1] if r else None,
                                                           f"alarm {alarm_id} not found or not in your scope")
        srow = c.execute("SELECT id, tenant_id, code, name, timezone FROM station WHERE id = %s", (r[1],)).fetchone()
        st = {"id": srow[0], "tenant_id": srow[1], "code": srow[2], "name": srow[3], "tz": srow[4], "roles": roles}
        tz = ZoneInfo(st["tz"])
        # 机器 → 它的电表（详情曲线画哪块表的功率）。同一台机可能挂过不止一块表（换表：装新表、移出旧表）：
        # 在用的优先，和告警评估用的那块一致（diag_task.station_ctx 只看在用的表），否则换表后新告警的曲线会落在
        # 已停数的旧表上，是空图；同为在用（或同为已移出）时取设备 id 最小的，顺序固定，不看库里行的物理顺序。
        # 只有已移出的表时仍然取它：这台机换表前 / 电表被移出前的老告警还能看到当时的曲线。
        # 取舍：换表后回看换表前的老告警，曲线用的是新表（那个时段没数，可能是空的）；旧表的历史在历史曲线里按设备选。
        meters: dict[str, str] = {}
        for ccode, mcode in c.execute(
                "SELECT cpr.code, m.code FROM device cpr JOIN device m ON m.measures_device_id = cpr.id AND m.kind = 'meter' "
                "WHERE cpr.station_id = %s ORDER BY cpr.code, (m.status = 'retired'), m.id", (st["id"],)).fetchall():
            meters.setdefault(ccode, mcode)
        devkeys: dict[str, list] = {}
        measured: dict[str, list] = {}
        # measured[被测设备] 是列表，sensor_open 的详情曲线取第一项（monitor.alarm_points 的 keys[:1]），所以同样让
        # 在用设备上的测点排前面（旧模块移出、新模块接上同一台设备时取新模块的）；devkeys 按设备分组，组内仍按测点 id
        for dcode, key, mcode in c.execute(
                "SELECT d.code, p.key, md.code FROM point p JOIN device d ON d.id = p.device_id LEFT JOIN device md "
                "ON md.id = p.measures_device_id WHERE d.station_id = %s ORDER BY (d.status = 'retired'), p.id",
                (st["id"],)).fetchall():
            devkeys.setdefault(dcode, []).append(key)
            if mcode:
                measured.setdefault(mcode, []).append(f"{dcode}:{key}")
        raw = _alarm_rules()
        rules = rules_for(raw, st["code"])
        ctx = {"machines": meters, "devices": devkeys, "measured_by": measured,
               "outlet": (rules.get("pressure_low") or {}).get("point"), "pressure": (rules.get("band_wide") or {}).get("point")}
        refs = monitor.alarm_points(r[2], r[3], ctx)
        now = datetime.now(timezone.utc)
        t0 = r[9] - timedelta(minutes=30)
        t1 = min(now, max(r[9] + timedelta(minutes=30), (r[10] or now) + timedelta(minutes=10)))
        bucket = monitor.pick_bucket((t1 - t0).total_seconds())
        series = history_series(c, st, refs, t0, t1, bucket) if refs else []
        users = user_rules(c, [(r[1], r[2])])
    item = _alarm_json(r, tz, {st["id"]: st["name"]}, {st["id"]: rules}, {st["id"]: roles}, users)
    return {**item, "window": {"start_ms": int(t0.timestamp() * 1000), "end_ms": int(t1.timestamp() * 1000),
                               "bucket_s": bucket, "bucket_label": monitor.bucket_label(bucket)},
            "series": series, "points": refs}


class AckBody(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)


@app.post("/api/alarms/ack", tags=[T.ALARMS])
def ack_many(body: AckBody, request: Request):
    """批量确认：逐条按管辖范围 / 角色校验，越权或 viewer 的条目跳过并列在 skipped。"""
    done, skipped = [], []
    with pool.connection() as c, c.transaction():   # 业务修改与审计同一事务
        vis = authz.principal(c, request).stations
        for aid in body.ids:
            a = c.execute("SELECT station_id FROM alarm WHERE id = %s", (aid,)).fetchone()
            roles = vis.get(a[0]) if a else None
            if not roles or not roles & ACK_ROLES:
                skipped.append(str(aid))
                continue
            alarm_lifecycle.ack(c, aid, request.state.user)
            audit_mod.audit(c, request, "alarm.ack", "alarm", aid, {"batch": True}, station_id=a[0])
            done.append(str(aid))
    with _cache_lock:
        for k in [k for k in _cache if k.startswith("diag:")]:
            del _cache[k]
    return {"acked": done, "skipped": skipped}


# =====================================================================
# 场景模块（11-12 冷站）：派生测点 / KPI / 工况条 / 历史派生点。配置 config/scenes/{站码}.yaml，引擎 newco/scene.py
# =====================================================================
from . import scene as scene_mod  # noqa: E402


# 站的场景模块 / 模拟标记：库里 station.module / simulated（99u，管理平台可改）有值就用库，NULL 再回落 YAML
# （stations.yaml 的 modules / simulated + 站点配置 data_source）。库值缓存 30 秒；库连不上时沿用上次的值，再不行全走 YAML
_FLAGS_TTL = 30.0
_flags: dict = {"at": float("-inf"), "v": {}}
_flags_lock = threading.Lock()


def _station_flags() -> dict[str, tuple[str | None, bool | None]]:
    now = _time.monotonic()
    if now - _flags["at"] < _FLAGS_TTL:
        return _flags["v"]
    with _flags_lock:
        if now - _flags["at"] < _FLAGS_TTL:
            return _flags["v"]
        try:
            with pool.connection(timeout=2) as c:
                rows = c.execute("SELECT code, module, simulated FROM station "
                                 "WHERE module IS NOT NULL OR simulated IS NOT NULL").fetchall()
            _flags["v"] = {r[0]: (r[1], r[2]) for r in rows}
        except Exception as e:  # noqa: BLE001  库不可用不影响页面：沿用上次的值 / YAML
            logging.getLogger("api").warning("读 station.module / simulated 失败，沿用上次的值（无则 YAML）：%s", e)
        _flags["at"] = now
        return _flags["v"]


def station_flags_reset() -> None:
    """改了 station.module / simulated 后调用，下次读取立即回库（单测也用）。"""
    _flags["at"] = float("-inf")


def station_simulated(code: str) -> bool:
    v = _station_flags().get(code, (None, None))[1]
    return code in STATION_CFG["simulated"] if v is None else bool(v)


def station_module(code: str) -> str:
    return _station_flags().get(code, (None, None))[0] or scene_mod.module_of(code)


def _scene(st: dict) -> dict | None:
    return scene_mod.load_scene(st["code"]) if station_module(st["code"]) != scene_mod.DEFAULT_MODULE else None


def _latest_good(c, station_id: int, refs: list[str]) -> dict[str, float | None]:
    """device:key → 最新 GOOD 值（超过 max(15 s, 3 × 预期周期) 视为没有）。"""
    rows = c.execute(
        "SELECT d.code || ':' || p.key, l.value, l.quality, extract(epoch FROM now() - l.time), p.expected_interval_s "
        "FROM point p JOIN device d ON d.id = p.device_id "
        "LEFT JOIN LATERAL (SELECT time, value, quality FROM telemetry t WHERE t.point_id = p.id "
        "  AND t.time > now() - make_interval(secs => greatest(120, 3 * p.expected_interval_s)) ORDER BY time DESC LIMIT 1) l ON true "
        "WHERE d.station_id = %s AND d.code || ':' || p.key = ANY(%s)", (station_id, refs)).fetchall()
    return {r[0]: (float(r[1]) if r[1] is not None and r[2] == "GOOD" and r[3] is not None
                   and float(r[3]) <= max(15.0, 3 * float(r[4] or 1)) else None) for r in rows}


def _scene_env(st: dict) -> dict:
    """派生量（实时）：角色名 / 派生 id → 值；另加 energy_today（今日电量，同总览口径）。按站缓存 2 s。"""
    sc = _scene(st)

    def run():
        tz = ZoneInfo(st["tz"])
        with pool.connection() as c:
            latest = _latest_good(c, st["id"], sorted(set(sc["refs"].values())))
        # 今日电量同总览（P1-15）：有在用的总表用总表（多块相加），没有用全部在用分表之和；不是场景配置引用的测点。
        # 有表一整天没数 → 为空（不把其余表的和当全站）
        env = scene_mod.compute_all(sc, scene_mod.ref_values(sc, latest))
        env["energy_today"] = _today_energy(st["id"], tz)["kwh"]
        return {"env": env, "latest": latest}
    return _cached(f"scene-env:{st['id']}", 2.0, run)


_TPL = re.compile(r"\{(\w+)(?::(\d))?\}")


def _fmt_tpl(tpl: str, env: dict) -> str:
    def sub(m):
        v = env.get(m.group(1))
        if v is None:
            return "—"
        dp = int(m.group(2) or 1)
        return f"{v:,.{dp}f}" if abs(v) >= 1000 else f"{v:.{dp}f}"
    return _TPL.sub(sub, tpl or "")


def _scene_kpis(sc: dict, env: dict, alarm_counts: dict | None) -> list[dict]:
    out = []
    for k in sc.get("kpis") or []:
        if k.get("alarms"):
            a = alarm_counts or {}
            out.append({"label": k["label"], "value": str(a.get("active") or 0), "unit": "条进行中", "alert": (a.get("active") or 0) > 0,
                        "sub": f"未确认 {a.get('unacked', 0)} · 今日 {a.get('today', 0)} · 严重 {a.get('critical', 0)}"})
            continue
        v = env.get(k["value"])
        meta = sc["derived"].get(k["value"], {})
        item = {"label": k["label"], "value": None if v is None else f"{v:.{k.get('dp', 1)}f}", "unit": k.get("unit", ""),
                "sub": _fmt_tpl(k.get("sub", ""), env), "key": k["value"], "est": meta.get("kind") == "estimated",
                "basis": meta.get("basis")}
        if k.get("grade"):
            g = scene_mod.grade(env.get(k["grade"]), sc.get(f"{k['grade']}_scale"))
            if g:
                item["grade"] = g
        out.append(item)
    return out


def _scene_process(sc: dict, env: dict) -> list[dict]:
    out = []
    for p in sc.get("process") or []:
        dp = p.get("dp", 1)
        f = lambda x: None if x is None else f"{x:.{dp}f}"   # noqa: E731
        v = f(env.get(p["value"]))
        if p.get("value2"):
            v2 = f(env.get(p["value2"]))
            v = None if v is None and v2 is None else f"{v or '—'} / {v2 or '—'}"
        out.append({"label": p["label"], "value": v, "unit": p.get("unit", ""), "color": p.get("color")})
    return out


def _scene_overview(st: dict) -> dict:
    sc = _scene(st)
    tz = ZoneInfo(st["tz"])
    slow = _cached(f"scene-meta:{st['id']}", 10, lambda: _scene_meta(st["id"]))
    meta = slow["meta"]
    se = _scene_env(st)
    now = datetime.now(tz)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    dg = _cached(f"diag:{st['id']}", 5, lambda: _diag_and_alarms(st["id"], today))
    with pool.connection() as c:
        last_seen = c.execute("SELECT max(ts_recv) FROM ingest_batch WHERE gateway_id = ANY(%s) "
                              "AND ts_recv > now() - interval '1 hour'", (meta["gateways"],)).fetchone()[0]
        gw_on = any(_gateway_on(c, st["id"]).values())
    sim = station_simulated(st["code"])
    findings = ((dg["diag"] or {}).get("findings") or {})
    return {
        "ts": now.isoformat(timespec="seconds"),
        "site": {"id": meta["code"], "station_id": meta["id"], "name": meta["name"], "path": meta["path"],
                 "status": meta["status"], "points": {"total": meta["n_points"], "pending": meta["n_pending"]},
                 "simulated": sim, "data_source": "simulated" if sim else "field", "module": sc["module"]},
        "gateway": {"online": gw_on,
                    "last_seen": last_seen.astimezone(tz).isoformat() if last_seen else None},
        "kpis": {"alarms": dg["counts"]},
        "machines": [], "alarms": dg["alarms"], "devices": meta["devices"], "trend": None, "waste": None, "diag": None,
        "scene": {"module": sc["module"], "notice": sc.get("notice"), "kpis": _scene_kpis(sc, se["env"], dg["counts"]),
                  "process": _scene_process(sc, se["env"]), "trends": sc.get("trends") or [],
                  "findings": findings.get("items") or [], "findings_at": (dg["diag"] or {}).get("computed_at"),
                  "findings_note": findings.get("note")},
    }


def _scene_meta(station_id: int) -> dict:
    with pool.connection() as c:
        return {"meta": _station_meta(c, station_id)}


def _scene_device_values(sc: dict, lay: dict, env: dict) -> dict[str, list[dict]]:
    """孪生：资产配置里 derived: [...] 列出的派生量（COP、逼近度…）追加到该设备的读数里。"""
    out = {}
    for d in lay["devices"]:
        vals = []
        for did in d.get("derived") or []:
            if did not in sc["derived"]:
                continue
            m = scene_mod.derived_meta(sc, did)
            vals.append(twin._val(did, m["name"], env.get(did), m["unit"], "estimated" if m["kind"] == "estimated" else "computed",
                                  dp=m["dp"], quality="GOOD" if env.get(did) is not None else None, basis=m["basis"]))
        if vals:
            out[d["id"]] = vals
    return out


def _derived_rows(c, st: dict, sc: dict, did: str, t0: datetime, t1: datetime, bucket: int) -> list[list]:
    return scene_mod.derived_series(c, st["id"], sc, did, t0, t1, bucket)


# AI 巡检 / 日报接口 + 启停机运行段（newco/api_ai.py；放最后：它引用本模块里已定义的 pool / current_station 等）
from . import api_ai  # noqa: E402
from . import api_admin  # noqa: E402
from . import api_settings  # noqa: E402
from . import api_admin_models  # noqa: E402
from . import api_station_types  # noqa: E402
from . import api_admin_assets  # noqa: E402
from . import api_admin_gateways  # noqa: E402
from . import api_admin_devcfg  # noqa: E402
from . import api_admin_configpush  # noqa: E402
from . import api_admin_alarms  # noqa: E402
from . import api_admin_energy  # noqa: E402
from . import api_admin_energy_write  # noqa: E402
from . import api_energy  # noqa: E402
from . import api_mismatch  # noqa: E402
from . import api_ops  # noqa: E402
from . import api_admin_twin  # noqa: E402
from . import api_brand  # noqa: E402
from . import api_admin_alias  # noqa: E402
from . import api_devfind  # noqa: E402
from . import api_admin_import  # noqa: E402
from . import api_admin_rules  # noqa: E402
from . import api_admin_rule_versions  # noqa: E402
from . import api_admin_model_copy  # noqa: E402
from . import api_admin_review  # noqa: E402
from . import api_admin_ota  # noqa: E402
from . import api_admin_rollout  # noqa: E402
from . import api_gateway_ota  # noqa: E402
from . import api_admin_provision  # noqa: E402

app.include_router(api_ai.router)
app.include_router(api_admin.router)
app.include_router(api_settings.router)
app.include_router(api_admin_models.router)
app.include_router(api_station_types.router)
app.include_router(api_admin_assets.router)
app.include_router(api_admin_gateways.router)
app.include_router(api_admin_devcfg.router)
app.include_router(api_admin_configpush.router)
app.include_router(api_admin_alarms.router)
app.include_router(api_admin_energy.router)
app.include_router(api_admin_energy_write.router)
app.include_router(api_energy.router)
app.include_router(api_mismatch.router)
app.include_router(api_ops.router)
app.include_router(api_admin_twin.router)
app.include_router(api_brand.router)
app.include_router(api_admin_alias.router)
app.include_router(api_devfind.router)
app.include_router(api_admin_import.router)
app.include_router(api_admin_rules.router)
app.include_router(api_admin_rule_versions.router)
app.include_router(api_admin_review.router)
app.include_router(api_admin_model_copy.router)
app.include_router(api_admin_ota.router)
app.include_router(api_admin_rollout.router)
app.include_router(api_gateway_ota.router)
app.include_router(api_admin_provision.router)
