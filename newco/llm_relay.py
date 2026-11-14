"""大模型中转 llm-relay（薄版）：网关 → 平台 OpenAI 兼容接口 → 百炼 qwen-plus。

方案：docs/platform-plan/大模型中转方案.md v1.1；技术负责人 11-14 审定只做薄版：
  - 只一个模型（config/llm.yaml 的 model），请求里的 model 一律映射过去；无代号路由 / 降级 / 站点覆盖。
  - 每网关独立令牌 `gwt_<12 位 hex>_<secret>`，库里（gateway_token）只存整串的 SHA-256，可吊销；管理用 scripts/llm-token.sh。
  - 百炼 key 只在服务器 .env 的 DASHSCOPE_API_KEY，只注入本容器；上游请求头重新构造，网关令牌不转发。
  - 每次调用记一行 llm_call（站、网关、模型、token、估算费用、耗时、状态）；不存提示词 / 回复。
  - 每站每日金额软上限（进程内预占 + 结算，启动后按库里当日已花初始化）+ 每网关并发 1；超限 429。
  - 流式：等到上游第一个事件才回 200（之前的失败还能给正常错误码）；之后按 SSE 事件原样转发（含 tool_calls 增量），
    从尾块取 usage；上游中途出错 / 超时发一个 data: {"error":…} 事件后关闭，不发 [DONE]。网关断开 → 立即关上游。

接口：
  GET  /v1/health                 不鉴权
  GET  /v1/models                 鉴权；只返回一个模型
  POST /v1/chat/completions       鉴权；OpenAI 兼容子集（字段白名单，未知字段 400）

错误一律 {"error": {"type", "code", "message"}}：
  401 invalid_token / token_revoked（网关令牌问题）      403 llm_disabled（站未开通）
  400 bad_request / request_too_large / upstream_bad_request
  429 rate_limited（并发 / 鉴权失败过多，带 Retry-After） / daily_quota_exceeded（带 Retry-After 到次日 0 点）
  502 upstream_auth_error（服务器百炼 key 无效 / 欠费，不是网关的问题） / upstream_error / upstream_unavailable / upstream_rate_limited
  504 upstream_timeout

单进程运行（uvicorn 不加 --workers）：并发 / 限额计数在进程内存里。
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
import yaml
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

log = logging.getLogger("llm-relay")

CFG_PATH = Path(__file__).resolve().parents[1] / "config" / "llm.yaml"
UPSTREAM_HOST = "dashscope.aliyuncs.com"
UPSTREAM_PATH = "/compatible-mode/v1"
TOKEN_RE = re.compile(r"^(gwt_[0-9a-f]{12})_([A-Za-z0-9_\-]{32,128})$")

# 请求字段白名单（OpenAI Chat Completions 子集）。enable_thinking 是百炼的厂商参数：接受，但一律强制 false
ALLOWED_FIELDS = {"model", "messages", "tools", "tool_choice", "parallel_tool_calls", "stream", "stream_options",
                  "temperature", "top_p", "max_tokens", "max_completion_tokens", "stop", "seed", "enable_thinking"}


# =====================================================================
# 配置
# =====================================================================
@dataclass
class RelayCfg:
    base_url: str = f"https://{UPSTREAM_HOST}{UPSTREAM_PATH}"
    model: str = "qwen-plus"
    price_in: float = 0.8           # 元 / 百万 token
    price_out: float = 2.0
    max_out: int = 2000
    default_max_tokens: int = 1500
    daily_cny: float = 10.0
    enabled_stations: set = field(default_factory=lambda: {"st-lab-01"})
    connect_s: float = 5
    first_event_s: float = 40
    idle_s: float = 30
    total_s: float = 90
    max_body: int = 256 * 1024
    max_messages: int = 80
    global_concurrency: int = 8
    per_gateway_concurrency: int = 1
    auth_fail_per_min: int = 20


def check_upstream(url: str) -> None:
    """数据不出境：只允许百炼北京地域的精确主机名 + 预期路径（国际站 dashscope-intl 也是 .aliyuncs.com，不能只看后缀）。"""
    u = urlsplit(url)
    if u.scheme != "https" or u.hostname != UPSTREAM_HOST or u.port not in (None, 443) \
            or u.path.rstrip("/") != UPSTREAM_PATH or u.query or u.username:
        raise SystemExit(f"llm-relay: 上游地址不允许：{url}（只允许 https://{UPSTREAM_HOST}{UPSTREAM_PATH}）")


def load_cfg(path: str | os.PathLike | None = None, env: dict | None = None) -> RelayCfg:
    env = os.environ if env is None else env
    raw = yaml.safe_load(Path(path or env.get("LLM_CONFIG") or CFG_PATH).read_text(encoding="utf-8")) or {}
    t, lim, pr = raw.get("timeouts") or {}, raw.get("limits") or {}, raw.get("price_cny_per_mtok") or {}
    if "in" not in pr or "out" not in pr:
        raise SystemExit("llm-relay: llm.yaml 缺少 price_cny_per_mtok.in / out（缺价格不允许启用）")
    cfg = RelayCfg(
        base_url=(raw.get("upstream") or {}).get("base_url", RelayCfg.base_url), model=raw.get("model", "qwen-plus"),
        price_in=float(pr["in"]), price_out=float(pr["out"]), max_out=int(raw.get("max_out", 2000)),
        default_max_tokens=int(raw.get("default_max_tokens", 1500)),
        daily_cny=float((raw.get("quota") or {}).get("daily_cny", 10)),
        enabled_stations=set(raw.get("enabled_stations") or []),
        connect_s=float(t.get("connect_s", 5)), first_event_s=float(t.get("first_event_s", 40)),
        idle_s=float(t.get("idle_s", 30)), total_s=float(t.get("total_s", 90)),
        max_body=int(lim.get("max_body_kb", 256)) * 1024, max_messages=int(lim.get("max_messages", 80)),
        global_concurrency=int(lim.get("global_concurrency", 8)),
        per_gateway_concurrency=int(lim.get("per_gateway_concurrency", 1)),
        auth_fail_per_min=int(lim.get("auth_fail_per_min", 20)))
    if env.get("LLM_DAILY_CNY"):            # 临时调整（例如验收时调极低测 429），不改镜像里的 yaml
        cfg.daily_cny = float(env["LLM_DAILY_CNY"])
    if env.get("LLM_UPSTREAM_BASE_URL") and env.get("LLM_ALLOW_TEST_UPSTREAM") == "1":   # 只给本地端到端测试（假上游）
        cfg.base_url = env["LLM_UPSTREAM_BASE_URL"]
    else:
        check_upstream(cfg.base_url)
    if cfg.default_max_tokens > cfg.max_out:
        raise SystemExit("llm-relay: default_max_tokens 不能大于 max_out")
    return cfg


# =====================================================================
# 存储：令牌校验、当日花费、调用记录（PgStore；测试用内存实现）
# =====================================================================
def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


class Store:
    async def open(self): ...

    async def close(self): ...

    async def lookup_token(self, token_id: str) -> dict | None:
        """→ {token_id, secret_hash, gateway_id, tenant_id, station_id, station_code, tz, revoked, gw_station_id}"""
        raise NotImplementedError

    async def spent_since(self, station_id: int, since: datetime) -> float:
        raise NotImplementedError

    async def record(self, row: dict) -> None:
        raise NotImplementedError


class PgStore(Store):
    """newco_llm 账号：读 gateway / station / gateway_token，写 llm_call、令牌的 last_used_at / last_ip。
    只在请求开始（校验、当日花费）和结束（写记录）时短暂取连接，流式期间不占连接。"""

    def __init__(self, conninfo: str):
        from psycopg_pool import AsyncConnectionPool
        self.pool = AsyncConnectionPool(conninfo, min_size=1, max_size=4, open=False, kwargs={"autocommit": True})

    async def open(self):
        await self.pool.open()

    async def close(self):
        await self.pool.close()

    async def lookup_token(self, token_id):
        async with self.pool.connection() as c:
            cur = await c.execute(
                "SELECT t.token_id, t.secret_hash, t.gateway_id, t.tenant_id, t.station_id, s.code, s.timezone, "
                "       t.revoked_at IS NOT NULL, g.station_id "
                "FROM gateway_token t JOIN station s ON s.id = t.station_id LEFT JOIN gateway g ON g.id = t.gateway_id "
                "WHERE t.token_id = %s", (token_id,))
            r = await cur.fetchone()
        if r is None:
            return None
        return {"token_id": r[0], "secret_hash": bytes(r[1]), "gateway_id": r[2], "tenant_id": r[3], "station_id": r[4],
                "station_code": r[5], "tz": r[6], "revoked": r[7], "gw_station_id": r[8]}

    async def spent_since(self, station_id, since):
        async with self.pool.connection() as c:
            cur = await c.execute("SELECT coalesce(sum(cost_cny), 0) FROM llm_call WHERE station_id = %s AND ts >= %s",
                                  (station_id, since))
            return float((await cur.fetchone())[0])

    async def record(self, row):
        cols = list(row)
        async with self.pool.connection() as c:
            await c.execute(f"INSERT INTO llm_call ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                            [row[k] for k in cols])
            if row.get("token_id"):
                await c.execute("UPDATE gateway_token SET last_used_at = now(), last_ip = %s WHERE token_id = %s",
                                (row.get("client_ip"), row["token_id"]))


# =====================================================================
# 限额 / 并发（进程内）
# =====================================================================
class Quota:
    """每站每日金额软上限：请求前按最坏花费原子预占，完成后按实际结算。首次用到某站某日时从库里汇总已花。"""

    def __init__(self, store: Store):
        self.store = store
        self.spent: dict[tuple[int, str], float] = {}
        self.reserved: dict[tuple[int, str], float] = {}
        self._locks: dict[tuple[int, str], asyncio.Lock] = {}

    @staticmethod
    def day(tz: str) -> tuple[str, datetime, datetime]:
        z = ZoneInfo(tz or "Asia/Shanghai")
        now = datetime.now(z)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return start.date().isoformat(), start, start + timedelta(days=1)

    async def reserve(self, station_id: int, tz: str, worst: float, limit: float):
        """→ (ok, key, 已花 + 已预占, 次日 0 点)。"""
        d, start, reset = self.day(tz)
        key = (station_id, d)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            if key not in self.spent:
                self.spent[key] = await self.store.spent_since(station_id, start)
                for k in [k for k in self.spent if k[0] == station_id and k[1] != d]:   # 丢掉旧日期
                    self.spent.pop(k, None)
                    self.reserved.pop(k, None)
            used = self.spent[key] + self.reserved.get(key, 0.0)
            if used + worst > limit:
                return False, key, used, reset
            self.reserved[key] = self.reserved.get(key, 0.0) + worst
            return True, key, used, reset

    def settle(self, key, worst: float, actual: float) -> None:
        self.reserved[key] = max(0.0, self.reserved.get(key, 0.0) - worst)
        self.spent[key] = self.spent.get(key, 0.0) + actual


class FailLimiter:
    """同一 IP 鉴权失败计数（1 分钟滑动窗口），超限直接 429、不查库。"""

    def __init__(self, max_per_min: int, clock=time.monotonic):
        self.max, self.clock = max_per_min, clock
        self.fails: dict[str, deque] = {}

    def blocked(self, ip: str) -> bool:
        q = self.fails.get(ip)
        if not q:
            return False
        now = self.clock()
        while q and now - q[0] > 60:
            q.popleft()
        if not q:
            self.fails.pop(ip, None)
        return len(q) >= self.max

    def fail(self, ip: str) -> None:
        if len(self.fails) > 10000:   # 防止被刷爆内存
            self.fails.clear()
        self.fails.setdefault(ip, deque()).append(self.clock())


# =====================================================================
# 工具函数
# =====================================================================
class RelayError(Exception):
    def __init__(self, http: int, code: str, message: str, headers: dict | None = None, status: str = "error"):
        super().__init__(message)
        self.http, self.code, self.message, self.headers, self.status = http, code, message, headers or {}, status

    def response(self) -> JSONResponse:
        typ = {400: "invalid_request_error", 401: "authentication_error", 403: "permission_error", 413: "invalid_request_error",
               429: "rate_limit_error"}.get(self.http, "api_error")
        return JSONResponse({"error": {"type": typ, "code": self.code, "message": self.message}}, status_code=self.http,
                            headers=self.headers)


def sse_error(code: str, message: str) -> bytes:
    return ("data: " + json.dumps({"error": {"type": "api_error", "code": code, "message": message}}, ensure_ascii=False)
            + "\n\n").encode()


def client_ip(req: Request) -> str:
    """Caddy 把真实客户端追加在 X-Forwarded-For 最后一跳；直连（本地测试）时用对端地址。"""
    xff = req.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[-1].strip()[:64]
    return (req.client.host if req.client else "")[:64]


_SECRETS_RE = re.compile(r"sk-[A-Za-z0-9_\-]{6,}|gwt_[0-9a-f]{12}_[A-Za-z0-9_\-]+")


def scrub(s: str, key: str | None, n: int = 300) -> str:
    s = str(s)
    if key:
        s = s.replace(key, "***")
    s = _SECRETS_RE.sub("***", s)
    return s[:n]


def cost(cfg: RelayCfg, pt: int, ct: int) -> float:
    return round(pt * cfg.price_in / 1e6 + ct * cfg.price_out / 1e6, 6)


def normalize(cfg: RelayCfg, body) -> tuple[dict, dict]:
    """校验请求体并改写成上游请求。→ (上游 body, 元信息)。不合规抛 RelayError 400。"""
    if not isinstance(body, dict):
        raise RelayError(400, "bad_request", "请求体必须是 JSON 对象")
    unknown = sorted(set(body) - ALLOWED_FIELDS)
    if unknown:
        raise RelayError(400, "bad_request", f"不支持的字段：{', '.join(unknown)}（中转只开放 OpenAI 兼容子集）")
    msgs = body.get("messages")
    if not isinstance(msgs, list) or not msgs or not all(isinstance(m, dict) and "role" in m for m in msgs):
        raise RelayError(400, "bad_request", "messages 必须是非空的消息数组")
    if len(msgs) > cfg.max_messages:
        raise RelayError(400, "bad_request", f"messages 最多 {cfg.max_messages} 条")
    tools = body.get("tools")
    if tools is not None and (not isinstance(tools, list) or
                              not all(isinstance(t, dict) and t.get("type") == "function" for t in tools)):
        raise RelayError(400, "bad_request", "tools 只接受 type=function 的数组")
    mt = body.get("max_completion_tokens", body.get("max_tokens"))
    if "max_completion_tokens" in body and "max_tokens" in body and body["max_tokens"] != body["max_completion_tokens"]:
        raise RelayError(400, "bad_request", "max_tokens 与 max_completion_tokens 不一致")
    if mt is None:
        mt = cfg.default_max_tokens
    if not isinstance(mt, int) or isinstance(mt, bool) or mt < 1:
        raise RelayError(400, "bad_request", "max_tokens 必须是正整数")
    if mt > cfg.max_out:
        raise RelayError(400, "bad_request", f"max_tokens 不能超过 {cfg.max_out}")
    stream = body.get("stream", False)
    if not isinstance(stream, bool):
        raise RelayError(400, "bad_request", "stream 必须是布尔值")
    if body.get("stream_options") is not None and not isinstance(body["stream_options"], dict):
        raise RelayError(400, "bad_request", "stream_options 必须是对象")
    up = {k: v for k, v in body.items() if k not in ("max_completion_tokens", "stream_options", "enable_thinking")}
    up["model"] = cfg.model                 # 薄版：只一个模型
    up["max_tokens"] = mt
    up["enable_thinking"] = False           # 百炼：直接 HTTP 调用时放请求体顶层
    if stream:
        up["stream_options"] = {"include_usage": True}   # 尾块带 usage，计量用
    return up, {"requested_model": body.get("model"), "stream": stream, "has_tools": bool(tools), "max_tokens": mt}


def upstream_error(cfg: RelayCfg, status: int, text: str, key: str | None) -> RelayError:
    """上游 HTTP 错误 → 网关看到的错误。服务器 key 问题（401/403、欠费、key 无效）归 502，和网关令牌的 401 区分开。"""
    msg, code = "", ""
    try:
        j = json.loads(text)
        e = j.get("error") if isinstance(j.get("error"), dict) else j
        msg, code = str(e.get("message") or ""), str(e.get("code") or "")
    except (ValueError, AttributeError):
        msg = text
    auth_like = status in (401, 403) or any(s in code for s in ("InvalidApiKey", "Arrearage", "AccessDenied"))
    if auth_like:
        log.error("upstream auth problem (server key / account): HTTP %s code=%s", status, code)
        return RelayError(502, "upstream_auth_error",
                          "平台服务器侧的大模型 key 无效、无权限或欠费（不是网关令牌问题），请联系平台管理员")
    if status == 429:
        return RelayError(502, "upstream_rate_limited", "上游限流：" + scrub(msg, key))
    if 400 <= status < 500:
        return RelayError(400, "upstream_bad_request", f"上游拒绝请求（HTTP {status} {code}）：" + scrub(msg, key))
    return RelayError(502, "upstream_error", f"上游错误 HTTP {status}")


async def sse_events(chunks):
    """按 SSE 事件（空行分隔）切分字节流；跨块拼接，统一成 \\n 行尾。yield 每个完整事件（含结尾空行）。"""
    buf = b""
    async for chunk in chunks:
        buf += chunk.replace(b"\r\n", b"\n")
        while b"\n\n" in buf:
            ev, buf = buf.split(b"\n\n", 1)
            if ev.strip():
                yield ev + b"\n\n"
    if buf.strip():
        yield buf + b"\n\n"


def event_data(ev: bytes) -> str | None:
    lines = [ln[5:].lstrip() for ln in ev.decode("utf-8", errors="replace").split("\n") if ln.startswith("data:")]
    return "\n".join(lines) if lines else None


# =====================================================================
# 应用
# =====================================================================
def create_app(cfg: RelayCfg | None = None, store: Store | None = None, transport: httpx.AsyncBaseTransport | None = None,
               api_key: str | None = None) -> FastAPI:
    state: dict = {}

    @asynccontextmanager
    async def lifespan(_app):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
        c = cfg or load_cfg()
        st = store
        if st is None:
            from psycopg.conninfo import make_conninfo
            st = PgStore(make_conninfo(host=os.environ.get("DB_HOST", "db"), port=os.environ.get("DB_PORT", "5432"),
                                       dbname=os.environ.get("DB_NAME", "newco"), user=os.environ.get("DB_USER", "newco_llm"),
                                       password=os.environ.get("DB_PASSWORD", "")))
        await st.open()
        key = api_key if api_key is not None else os.environ.get("DASHSCOPE_API_KEY", "")
        if not key:
            log.error("DASHSCOPE_API_KEY 未设置：所有调用会回 502 upstream_auth_error")
        state.update(cfg=c, store=st, key=key, quota=Quota(st), fails=FailLimiter(c.auth_fail_per_min),
                     active={}, sem=asyncio.Semaphore(c.global_concurrency), tasks=set(),
                     client=httpx.AsyncClient(base_url=c.base_url.rstrip("/"), transport=transport, follow_redirects=False,
                                              timeout=httpx.Timeout(c.total_s, connect=c.connect_s),
                                              limits=httpx.Limits(max_connections=c.global_concurrency + 2)))
        log.info("llm-relay up: model=%s upstream=%s daily_cny=%s stations=%s", c.model, c.base_url, c.daily_cny,
                 sorted(c.enabled_stations))
        yield
        await state["client"].aclose()
        if state["tasks"]:
            await asyncio.gather(*state["tasks"], return_exceptions=True)
        await st.close()

    app = FastAPI(title="newco llm-relay", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.relay = state

    # ------------------------------------------------------------ 记录
    def record_later(row: dict) -> None:
        """后台写 llm_call（流被取消时也能写，不阻塞响应）。"""
        async def _w():
            try:
                await state["store"].record(row)
            except Exception:  # noqa: BLE001
                log.exception("write llm_call failed")
        t = asyncio.create_task(_w())
        state["tasks"].add(t)
        t.add_done_callback(state["tasks"].discard)

    def log_line(row: dict) -> None:
        log.info("call gw=%s st=%s stream=%s status=%s http=%s tok=%s+%s cost=%.6f ms=%s%s", row.get("gateway_id"),
                 row.get("station_id"), row.get("stream"), row.get("status"), row.get("http_status"),
                 row.get("prompt_tokens"), row.get("completion_tokens"), float(row.get("cost_cny") or 0),
                 row.get("latency_ms"), f" err={row['error_code']}" if row.get("error_code") else "")

    # ------------------------------------------------------------ 鉴权
    async def authenticate(req: Request, ip: str) -> dict:
        fails: FailLimiter = state["fails"]
        if fails.blocked(ip):
            raise RelayError(429, "rate_limited", "鉴权失败次数过多，请稍后再试", {"Retry-After": "60"})
        h = req.headers.get("authorization", "")
        m = TOKEN_RE.match(h[7:].strip()) if h[:7].lower() == "bearer " else None
        if not m:
            fails.fail(ip)
            raise RelayError(401, "invalid_token", "缺少或无效的网关令牌（Authorization: Bearer gwt_…）")
        tok = await state["store"].lookup_token(m.group(1))
        if tok is None or not hmac.compare_digest(tok["secret_hash"], token_hash(m.group(0))):
            fails.fail(ip)
            raise RelayError(401, "invalid_token", "网关令牌无效")
        if tok["revoked"]:
            fails.fail(ip)
            raise RelayError(401, "token_revoked", "网关令牌已吊销")
        if tok["gw_station_id"] != tok["station_id"]:
            raise RelayError(401, "invalid_token", "网关已不在令牌绑定的站（转站后需重新签发）")
        if tok["station_code"] not in state["cfg"].enabled_stations:
            raise RelayError(403, "llm_disabled", f"站 {tok['station_code']} 未开通云端大模型")
        return tok

    @app.exception_handler(RelayError)
    async def _relay_err(_req, e: RelayError):
        return e.response()

    @app.get("/v1/health")
    async def health():
        return {"ok": True, "model": state["cfg"].model}

    @app.get("/v1/models")
    async def models(req: Request):
        await authenticate(req, client_ip(req))
        return {"object": "list", "data": [{"id": state["cfg"].model, "object": "model", "owned_by": "newco-relay"}]}

    # ------------------------------------------------------------ chat/completions
    @app.post("/v1/chat/completions")
    async def chat(req: Request):
        c: RelayCfg = state["cfg"]
        t0 = time.monotonic()
        ip = client_ip(req)
        tok = await authenticate(req, ip)
        row = {"request_id": str(uuid.uuid4()), "tenant_id": tok["tenant_id"], "station_id": tok["station_id"],
               "gateway_id": tok["gateway_id"], "token_id": tok["token_id"],
               "run_id": (req.headers.get("x-newco-run") or "")[:64] or None, "model": c.model, "stream": False,
               "has_tools": False, "prompt_tokens": None, "completion_tokens": None, "usage_known": False,
               "cost_cny": 0, "latency_ms": None, "first_event_ms": None, "finish_reason": None, "status": "bad_request",
               "http_status": None, "error_code": None, "client_ip": ip, "upstream_request_id": None}

        def fail(e: RelayError):
            row.update(status=e.status if e.status != "error" else row["status"], http_status=e.http, error_code=e.code,
                       latency_ms=round((time.monotonic() - t0) * 1000))
            log_line(row)
            record_later(dict(row))
            return e.response()

        raw = await req.body()
        if len(raw) > c.max_body:
            return fail(RelayError(413, "request_too_large", f"请求体超过 {c.max_body // 1024} KB"))
        try:
            body = json.loads(raw)
        except ValueError:
            return fail(RelayError(400, "bad_request", "请求体不是合法 JSON"))
        try:
            up, meta = normalize(c, body)
        except RelayError as e:
            return fail(e)
        row.update(stream=meta["stream"], has_tools=meta["has_tools"])

        # 每网关并发
        gw = tok["gateway_id"]
        if state["active"].get(gw, 0) >= c.per_gateway_concurrency:
            return fail(RelayError(429, "rate_limited", "该网关已有调用在进行（每网关并发 1）", {"Retry-After": "5"},
                                   status="rate_limited"))
        # 每站每日金额：按「输入估算 + 输出封顶」预占最坏花费
        worst = cost(c, len(raw) // 2 + 50, meta["max_tokens"])
        ok, qkey, used, reset = await state["quota"].reserve(tok["station_id"], tok["tz"], worst, c.daily_cny)
        if not ok:
            wait = max(1, int((reset - datetime.now(reset.tzinfo)).total_seconds()))
            return fail(RelayError(429, "daily_quota_exceeded",
                                   f"站 {tok['station_code']} 今日大模型额度已用完（已花约 {used:.4f} / {c.daily_cny:g} 元），"
                                   f"{reset.strftime('%Y-%m-%d %H:%M')} 恢复", {"Retry-After": str(wait)},
                                   status="quota_exceeded"))
        state["active"][gw] = state["active"].get(gw, 0) + 1
        flags = {"settled": False, "sem": False}

        def done(actual: float):
            """释放网关并发名额和全局并发、结算预占（幂等：正常路径和看门狗都可能调用）。"""
            if flags["settled"]:
                return
            flags["settled"] = True
            state["active"][gw] = max(0, state["active"].get(gw, 1) - 1)
            state["quota"].settle(qkey, worst, actual)
            if flags["sem"]:
                state["sem"].release()

        try:
            await asyncio.wait_for(state["sem"].acquire(), 5)
            flags["sem"] = True
        except asyncio.TimeoutError:
            done(0.0)
            return fail(RelayError(429, "rate_limited", "平台大模型并发已满，请稍后再试", {"Retry-After": "5"},
                                   status="rate_limited"))
        headers = {"Authorization": f"Bearer {state['key']}", "Content-Type": "application/json"}
        client: httpx.AsyncClient = state["client"]

        if not meta["stream"]:
            try:
                r = await asyncio.wait_for(client.post("/chat/completions", content=json.dumps(up), headers=headers), c.total_s)
            except (asyncio.TimeoutError, httpx.TimeoutException):
                done(worst)   # 上游可能已计费：按预占额记，宁多勿少
                row["cost_cny"] = worst
                return fail(RelayError(504, "upstream_timeout", "上游超时", status="timeout"))
            except httpx.HTTPError as e:
                done(0.0)
                log.warning("upstream connect failed: %s", type(e).__name__)
                return fail(RelayError(502, "upstream_unavailable", "连不上上游大模型服务", status="upstream_error"))
            row["upstream_request_id"] = (r.headers.get("x-request-id") or "")[:80] or None
            if r.status_code != 200:
                done(0.0)
                e = upstream_error(c, r.status_code, r.text, state["key"])
                e.status = "upstream_error"
                return fail(e)
            try:
                j = r.json()
                u = j.get("usage") or {}
                pt, ct = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
                known = bool(u)
                fr = ((j.get("choices") or [{}])[0] or {}).get("finish_reason")
                row["upstream_request_id"] = row["upstream_request_id"] or (str(j.get("id") or "")[:80] or None)
            except (ValueError, AttributeError, IndexError, TypeError):
                pt = ct = 0
                known, fr = False, None
            actual = cost(c, pt, ct) if known else worst
            done(actual)
            row.update(prompt_tokens=pt if known else None, completion_tokens=ct if known else None, usage_known=known,
                       cost_cny=actual, finish_reason=fr, status="ok", http_status=200,
                       latency_ms=round((time.monotonic() - t0) * 1000))
            log_line(row)
            record_later(dict(row))
            return Response(content=r.content, media_type="application/json")

        # ---------------- 流式：先拿到第一个事件再回 200
        resp = None
        try:
            resp = await asyncio.wait_for(client.send(client.build_request(
                "POST", "/chat/completions", content=json.dumps(up), headers=headers), stream=True), c.first_event_s)
            row["upstream_request_id"] = (resp.headers.get("x-request-id") or "")[:80] or None
            if resp.status_code != 200:
                text = (await resp.aread()).decode("utf-8", errors="replace")
                await resp.aclose()
                done(0.0)
                e = upstream_error(c, resp.status_code, text, state["key"])
                e.status = "upstream_error"
                return fail(e)
            events = sse_events(resp.aiter_bytes())
            remaining = c.first_event_s - (time.monotonic() - t0)
            first = await asyncio.wait_for(events.__anext__(), max(1.0, remaining))
        except (asyncio.TimeoutError, httpx.TimeoutException):
            if resp is not None:
                await resp.aclose()
            done(worst)
            row["cost_cny"] = worst
            return fail(RelayError(504, "upstream_timeout", "上游超时（未收到首个事件）", status="timeout"))
        except StopAsyncIteration:
            await resp.aclose()
            done(0.0)
            return fail(RelayError(502, "upstream_error", "上游返回空流", status="upstream_error"))
        except httpx.HTTPError as e:
            if resp is not None:
                await resp.aclose()
            done(0.0)
            log.warning("upstream stream failed: %s", type(e).__name__)
            return fail(RelayError(502, "upstream_unavailable", "连不上上游大模型服务", status="upstream_error"))
        row["first_event_ms"] = round((time.monotonic() - t0) * 1000)

        def watchdog():
            # 网关在响应开始前就断开时生成器可能根本不会被迭代（finally 不执行）：超时后兜底关上游、释放名额、按预占额记账
            if flags["settled"]:
                return
            log.warning("stream watchdog: gw=%s request %s never finished, releasing", gw, row["request_id"])
            done(worst)
            asyncio.ensure_future(resp.aclose())
            row.update(cost_cny=worst, status="client_abort", http_status=200, error_code="client_abort",
                       latency_ms=round((time.monotonic() - t0) * 1000))
            record_later(dict(row))

        asyncio.get_running_loop().call_later(c.total_s + 15, watchdog)

        async def gen():
            usage, fr, got_done, status, err = None, None, False, "client_abort", None
            try:
                ev = first
                while True:
                    data = event_data(ev)
                    if data == "[DONE]":
                        got_done = True
                        status = "ok"
                        yield ev
                        break
                    if data:
                        try:
                            j = json.loads(data)
                            if j.get("usage"):
                                usage = j["usage"]
                            for ch in j.get("choices") or []:
                                if ch.get("finish_reason"):
                                    fr = ch["finish_reason"]
                            if not row["upstream_request_id"] and j.get("id"):
                                row["upstream_request_id"] = str(j["id"])[:80]
                        except (ValueError, AttributeError, TypeError):
                            pass
                    yield ev
                    left = c.total_s - (time.monotonic() - t0)
                    if left <= 0:
                        status, err = "timeout", "upstream_timeout"
                        yield sse_error(err, "上游超时（整次调用超过时限）")
                        break
                    try:
                        ev = await asyncio.wait_for(events.__anext__(), min(c.idle_s, left))
                    except StopAsyncIteration:
                        status, err = "upstream_error", "upstream_error"
                        yield sse_error(err, "上游流异常结束（没有结束标记），本次结果不完整")
                        break
                    except (asyncio.TimeoutError, httpx.TimeoutException):
                        status, err = "timeout", "upstream_timeout"
                        yield sse_error(err, "上游超时（事件间隔过长）")
                        break
                    except httpx.HTTPError as e:
                        status, err = "upstream_error", "upstream_error"
                        log.warning("upstream stream broken: %s", type(e).__name__)
                        yield sse_error(err, "上游连接中断，本次结果不完整")
                        break
            finally:
                # 正常结束、上游出错、网关断开（生成器被取消）都走这里：关上游、释放名额、结算、记账
                already = flags["settled"]   # 看门狗已兜底记过账
                try:
                    await asyncio.shield(resp.aclose())
                except BaseException:  # noqa: BLE001
                    pass
                known = bool(usage)
                pt = int((usage or {}).get("prompt_tokens") or 0)
                ct = int((usage or {}).get("completion_tokens") or 0)
                actual = cost(c, pt, ct) if known else worst
                done(actual)
                if not already:
                    row.update(prompt_tokens=pt if known else None, completion_tokens=ct if known else None,
                               usage_known=known, cost_cny=actual, finish_reason=fr, status=status,
                               http_status=200, error_code=err, latency_ms=round((time.monotonic() - t0) * 1000))
                    if not got_done and status == "client_abort":
                        row["error_code"] = "client_abort"
                    log_line(row)
                    record_later(dict(row))

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app


app = create_app()
