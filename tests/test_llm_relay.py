"""llm-relay 单元测试：假上游（httpx.MockTransport）+ 内存存储，不需要网络和数据库。

覆盖：鉴权（无令牌 / 错令牌 / 吊销 / 转站 / 未开通站）、字段白名单与 model 映射、非流式计量、流式原样透传（含 tool_calls 增量）
与 usage 计量、上游断流 / 上游 key 问题 → 502、每网关并发 1、每站每日金额上限 429、上游地址校验。
"""
import asyncio
import hashlib
import json
import unittest

import httpx
from fastapi.testclient import TestClient

from newco import llm_relay as R

TOKEN = "gwt_0123456789ab_" + "s" * 43
TOKEN2 = "gwt_ba9876543210_" + "t" * 43


class MemStore(R.Store):
    def __init__(self):
        self.tokens = {}
        self.rows = []
        self.preset_spent = 0.0

    def add(self, token, revoked=False, station_code="st-lab-01", gw_station=7):
        self.tokens[token[:16]] = {"token_id": token[:16], "secret_hash": hashlib.sha256(token.encode()).digest(),
                                   "gateway_id": "gw-lab-01", "tenant_id": "t-demo", "station_id": 7,
                                   "station_code": station_code, "tz": "Asia/Shanghai", "revoked": revoked,
                                   "gw_station_id": gw_station}

    async def lookup_token(self, token_id):
        return self.tokens.get(token_id)

    async def spent_since(self, station_id, since):
        return self.preset_spent

    async def record(self, row):
        self.rows.append(row)


def sse(*objs, done=True):
    out = "".join("data: " + json.dumps(o) + "\n\n" for o in objs)
    return (out + ("data: [DONE]\n\n" if done else "")).encode()


class Upstream:
    """假百炼：记录收到的请求；按 mode 返回。"""

    def __init__(self):
        self.reqs, self.mode, self.gate = [], "ok", None

    async def handler(self, req: httpx.Request):
        body = json.loads(req.content)
        self.reqs.append({"headers": dict(req.headers), "body": body})
        if self.gate is not None:
            await self.gate.wait()
        if self.mode == "auth":
            return httpx.Response(401, json={"error": {"code": "invalid_api_key", "message": "bad key sk-abcdefgh1234"}})
        if self.mode == "400":
            return httpx.Response(400, json={"error": {"code": "InvalidParameter", "message": "tools schema wrong"}})
        if body.get("stream"):
            chunks = [
                {"id": "c1", "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]},
                {"id": "c1", "choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                                                               "function": {"name": "get_alarms", "arguments": "{\"si"}}]}}]},
                {"id": "c1", "choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "te\":\"st-lab-01\"}"}}]}}]},
                {"id": "c1", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
            ]
            if self.mode == "cut":
                return httpx.Response(200, content=sse(*chunks[:2], done=False), headers={"content-type": "text/event-stream"})
            chunks.append({"id": "c1", "choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}})
            return httpx.Response(200, content=sse(*chunks), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"id": "r1", "model": "qwen-plus", "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "好"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 2000, "completion_tokens": 500, "total_tokens": 2500}},
            headers={"x-request-id": "up-1"})


def make(daily=10.0, **kw):
    store, up = MemStore(), Upstream()
    store.add(TOKEN)
    cfg = R.RelayCfg(daily_cny=daily, **kw)
    app = R.create_app(cfg=cfg, store=store, transport=httpx.MockTransport(up.handler), api_key="sk-serverkey-xyz")
    return app, store, up


H = {"Authorization": f"Bearer {TOKEN}"}
BODY = {"model": "fast", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 100}


class RelayTest(unittest.TestCase):
    def test_auth(self):
        app, store, up = make()
        store.add(TOKEN2, revoked=True)
        with TestClient(app) as c:
            self.assertEqual(c.get("/v1/health").status_code, 200)
            r = c.post("/v1/chat/completions", json=BODY)
            self.assertEqual((r.status_code, r.json()["error"]["code"]), (401, "invalid_token"))
            r = c.post("/v1/chat/completions", json=BODY, headers={"Authorization": "Bearer " + TOKEN[:-1] + "x"})
            self.assertEqual(r.status_code, 401)
            r = c.post("/v1/chat/completions", json=BODY, headers={"Authorization": "Bearer " + TOKEN2})
            self.assertEqual(r.json()["error"]["code"], "token_revoked")
            self.assertEqual(c.get("/v1/models", headers=H).json()["data"][0]["id"], "qwen-plus")
        self.assertEqual(up.reqs, [])

    def test_moved_station_and_disabled(self):
        app, store, _ = make()
        store.add(TOKEN, gw_station=99)
        with TestClient(app) as c:
            self.assertEqual(c.post("/v1/chat/completions", json=BODY, headers=H).status_code, 401)
        app, store, _ = make()
        store.add(TOKEN, station_code="st-demo-01")
        with TestClient(app) as c:
            r = c.post("/v1/chat/completions", json=BODY, headers=H)
            self.assertEqual((r.status_code, r.json()["error"]["code"]), (403, "llm_disabled"))

    def test_auth_fail_limiter(self):
        app, _, _ = make(auth_fail_per_min=3)
        with TestClient(app) as c:
            codes = [c.post("/v1/chat/completions", json=BODY, headers={"Authorization": "Bearer nope"}).status_code
                     for _ in range(5)]
        self.assertEqual(codes, [401, 401, 401, 429, 429])

    def test_nonstream_mapping_and_metering(self):
        app, store, up = make()
        with TestClient(app) as c:
            r = c.post("/v1/chat/completions", json={**BODY, "enable_thinking": True}, headers={**H, "X-Newco-Run": "run-1"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["choices"][0]["message"]["content"], "好")
        sent = up.reqs[0]
        self.assertEqual(sent["body"]["model"], "qwen-plus")
        self.assertIs(sent["body"]["enable_thinking"], False)
        self.assertEqual(sent["headers"]["authorization"], "Bearer sk-serverkey-xyz")   # 网关令牌不转发
        self.assertNotIn(TOKEN, json.dumps(sent))
        row = store.rows[-1]
        self.assertEqual((row["status"], row["prompt_tokens"], row["completion_tokens"], row["run_id"]), ("ok", 2000, 500, "run-1"))
        self.assertAlmostEqual(row["cost_cny"], 2000 * 0.8e-6 + 500 * 2e-6)
        self.assertEqual(row["upstream_request_id"], "up-1")

    def test_whitelist(self):
        app, store, up = make()
        with TestClient(app) as c:
            r = c.post("/v1/chat/completions", json={**BODY, "response_format": {"type": "json_object"}}, headers=H)
            self.assertEqual((r.status_code, r.json()["error"]["code"]), (400, "bad_request"))
            r = c.post("/v1/chat/completions", json={**BODY, "max_tokens": 99999}, headers=H)
            self.assertEqual(r.status_code, 400)
            r = c.post("/v1/chat/completions", content=b"x" * (300 * 1024), headers=H)
            self.assertEqual(r.status_code, 413)
        self.assertEqual(up.reqs, [])
        self.assertTrue(all(r["status"] == "bad_request" for r in store.rows))

    def test_stream_passthrough_with_tool_calls(self):
        app, store, up = make()
        with TestClient(app) as c:
            with c.stream("POST", "/v1/chat/completions", json={**BODY, "stream": True, "tools": [
                    {"type": "function", "function": {"name": "get_alarms", "parameters": {"type": "object"}}}]}, headers=H) as r:
                self.assertEqual(r.status_code, 200)
                text = "".join(r.iter_text())
        self.assertIn('"arguments": "{\\"si"', text)
        self.assertTrue(text.rstrip().endswith("data: [DONE]"))
        self.assertEqual(up.reqs[0]["body"]["stream_options"], {"include_usage": True})
        row = store.rows[-1]
        self.assertEqual((row["status"], row["finish_reason"], row["prompt_tokens"], row["has_tools"]), ("ok", "tool_calls", 1000, True))

    def test_stream_cut_sends_error_no_done(self):
        app, store, up = make()
        up.mode = "cut"
        with TestClient(app) as c:
            with c.stream("POST", "/v1/chat/completions", json={**BODY, "stream": True}, headers=H) as r:
                text = "".join(r.iter_text())
        self.assertNotIn("[DONE]", text)
        self.assertIn('"code": "upstream_error"', text)
        row = store.rows[-1]
        self.assertEqual((row["status"], row["usage_known"]), ("upstream_error", False))
        self.assertGreater(row["cost_cny"], 0)   # usage 未知按预占额记

    def test_upstream_key_problem_is_502_not_401(self):
        app, store, up = make()
        up.mode = "auth"
        with TestClient(app) as c:
            r = c.post("/v1/chat/completions", json=BODY, headers=H)
            self.assertEqual((r.status_code, r.json()["error"]["code"]), (502, "upstream_auth_error"))
            up.mode = "400"
            r = c.post("/v1/chat/completions", json=BODY, headers=H)
            self.assertEqual((r.status_code, r.json()["error"]["code"]), (400, "upstream_bad_request"))
        self.assertNotIn("sk-", json.dumps(store.rows))

    def test_daily_quota(self):
        app, store, up = make(daily=0.001)
        store.preset_spent = 0.0009
        with TestClient(app) as c:
            r = c.post("/v1/chat/completions", json=BODY, headers=H)
            self.assertEqual((r.status_code, r.json()["error"]["code"]), (429, "daily_quota_exceeded"))
            self.assertIn("Retry-After", r.headers)
        self.assertEqual(up.reqs, [])
        self.assertEqual(store.rows[-1]["status"], "quota_exceeded")

    def test_quota_settles_actual_cost(self):
        app, store, up = make(daily=0.0027)   # 第一次实际 0.0026 元（预占只有约 0.0003），第二次预占后超限
        with TestClient(app) as c:
            self.assertEqual(c.post("/v1/chat/completions", json=BODY, headers=H).status_code, 200)
            self.assertEqual(c.post("/v1/chat/completions", json=BODY, headers=H).status_code, 429)

    def test_per_gateway_concurrency(self):
        app, store, up = make()

        async def run():
            up.gate = asyncio.Event()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                async with app.router.lifespan_context(app):
                    t1 = asyncio.create_task(c.post("/v1/chat/completions", json=BODY, headers=H))
                    await asyncio.sleep(0.2)
                    r2 = await c.post("/v1/chat/completions", json=BODY, headers=H)
                    up.gate.set()
                    r1 = await t1
                    r3 = await c.post("/v1/chat/completions", json=BODY, headers=H)
                    return r1.status_code, r2.status_code, r2.json()["error"]["code"], r3.status_code
        self.assertEqual(asyncio.run(run()), (200, 429, "rate_limited", 200))

    def test_upstream_host_check(self):
        R.check_upstream("https://dashscope.aliyuncs.com/compatible-mode/v1")
        for bad in ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "http://dashscope.aliyuncs.com/compatible-mode/v1",
                    "https://dashscope.aliyuncs.com.evil.cn/compatible-mode/v1", "https://dashscope.aliyuncs.com/api/v1"):
            with self.assertRaises(SystemExit):
                R.check_upstream(bad)
        cfg = R.load_cfg(env={"LLM_DAILY_CNY": "0.5"})
        self.assertEqual((cfg.model, cfg.daily_cny, cfg.price_in), ("qwen-plus", 0.5, 0.8))


if __name__ == "__main__":
    unittest.main()
