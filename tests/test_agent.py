"""agent 单元测试：假模型 + 假工具 / 假平台，测循环、超时、错误回填、参数校验、截断、安全门、计算函数。不需要网络和 openai 包。"""
import json
import time
import unittest

import httpx

from newco.agent import schema
from newco.agent.config import LoopCfg, PlatformCfg
from newco.agent.llm import ModelError, ModelReply, ToolCall
from newco.agent.loop import FINAL_NOTE, TRUNC_MARK, Agent
from newco.agent.tools import compressor
from newco.agent.tools.base import Registry, Tool, ToolError
from newco.agent.tools.platform_api import PlatformAPI


class FakeModel:
    """按脚本依次返回回复；记录每次收到的 messages。"""

    def __init__(self, script):
        self.script, self.calls = list(script), []

    def complete(self, messages, tools, *, timeout_s, tool_choice=None):
        self.calls.append({"messages": [dict(m) for m in messages], "tool_choice": tool_choice, "timeout_s": timeout_s})
        r = self.script.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def call(name, args, cid="c1"):
    return ToolCall(id=cid, name=name, arguments=args if isinstance(args, str) else json.dumps(args))


def tool_reply(*calls):
    return ModelReply(content=None, tool_calls=list(calls), usage={"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12})


def final(text="完成"):
    return ModelReply(content=text, usage={"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25})


OBJ = lambda props, req=(): {"type": "object", "properties": props, "required": list(req), "additionalProperties": False}  # noqa: E731


def registry():
    reg = Registry()
    reg.register(Tool("echo", "回显", OBJ({"x": {"type": "integer", "minimum": 0}}, ["x"]), lambda x: {"x": x}))
    reg.register(Tool("slow", "慢", OBJ({}), lambda: time.sleep(2) or {"ok": 1}))
    reg.register(Tool("boom", "炸", OBJ({}), lambda: 1 / 0))
    reg.register(Tool("tool_err", "工具错误", OBJ({}), lambda: (_ for _ in ()).throw(ToolError("平台接口 403"))))
    reg.register(Tool("big", "大结果", OBJ({}), lambda: {"s": "x" * 5000}))
    reg.register(Tool("set_pressure", "写设定值", OBJ({"mpa": {"type": "number"}}), lambda mpa: {"done": True},
                      kind="control"))
    return reg


def agent(script, **cfg):
    base = dict(max_turns=5, tool_timeout_s=0.5, total_timeout_s=30, max_tool_result_chars=2000,
                max_context_chars=100000, keep_recent_tool_results=1)
    base.update(cfg)
    m = FakeModel(script)
    return Agent(m, registry(), LoopCfg(**base), "SYS"), m


def tool_msgs(m, i=-1):
    return [x for x in m.calls[i]["messages"] if x["role"] == "tool"]


class LoopTest(unittest.TestCase):
    def test_basic_tool_then_answer(self):
        a, m = agent([tool_reply(call("echo", {"x": 3})), final("答：3")])
        r = a.ask("q")
        self.assertEqual(r.answer, "答：3")
        self.assertEqual(r.stop, "final")
        self.assertEqual(json.loads(tool_msgs(m)[0]["content"]), {"x": 3})
        self.assertEqual(r.usage["total_tokens"], 37)
        self.assertEqual(m.calls[1]["messages"][2]["role"], "assistant")   # assistant(tool_calls) 在 tool 之前

    def test_nudge_when_no_tool_called(self):
        a, m = agent([final("凭空编的 12 次（analyze_compressor_runs）"), tool_reply(call("echo", {"x": 1})), final("真答")])
        r = a.ask("q")
        self.assertEqual(r.answer, "真答")
        self.assertTrue(any(e["type"] == "nudge" for e in r.events))
        self.assertEqual(len(m.calls), 3)

    def test_nudge_on_fake_citation_only_once(self):
        a, m = agent([tool_reply(call("echo", {"x": 1})), final("见 slow 的结果"), final("还是 slow")])
        r = a.ask("q")
        self.assertEqual(r.answer, "还是 slow")
        self.assertEqual(sum(e["type"] == "nudge" for e in r.events), 1)

    def test_max_turns_forces_final(self):
        a, m = agent([tool_reply(call("echo", {"x": i}, f"c{i}")) for i in range(2)] + [final("总结")], max_turns=3)
        r = a.ask("q")
        self.assertEqual(r.stop, "max_turns")
        self.assertEqual(m.calls[-1]["tool_choice"], "none")
        self.assertEqual(m.calls[-1]["messages"][-1]["content"], FINAL_NOTE)
        self.assertEqual(r.answer, "总结")

    def test_tool_timeout_backfilled(self):
        a, m = agent([tool_reply(call("slow", {})), final()])
        t = time.monotonic()
        r = a.ask("q")
        self.assertLess(time.monotonic() - t, 1.8)
        self.assertIn("超时", json.loads(tool_msgs(m)[0]["content"])["error"])
        self.assertEqual(r.stop, "final")

    def test_exceptions_backfilled_not_crash(self):
        a, m = agent([tool_reply(call("boom", {}, "a"), call("tool_err", {}, "b")), final()])
        r = a.ask("q")
        errs = [json.loads(x["content"])["error"] for x in tool_msgs(m)]
        self.assertIn("ZeroDivisionError", errs[0])
        self.assertEqual(errs[1], "平台接口 403")
        self.assertEqual([x["tool_call_id"] for x in tool_msgs(m)], ["a", "b"])
        self.assertEqual(r.stop, "final")

    def test_bad_json_and_schema(self):
        a, m = agent([tool_reply(call("echo", "{x:1", "a"), call("echo", {"x": -1}, "b"), call("echo", {"y": 1}, "c"),
                                 call("nope", {}, "d")), final()])
        a.ask("q")
        errs = [json.loads(x["content"])["error"] for x in tool_msgs(m)]
        self.assertIn("不是合法 JSON", errs[0])
        self.assertIn("不能小于 0", errs[1])
        self.assertIn("缺少必填参数 x", errs[2])
        self.assertIn("未知参数 y", errs[2])
        self.assertIn("没有名为 nope", errs[3])

    def test_double_encoded_and_empty_args(self):
        a, m = agent([tool_reply(call("echo", json.dumps(json.dumps({"x": 1})), "a"), call("slow", "", "b")), final()],
                     tool_timeout_s=3)
        a.ask("q")
        self.assertEqual(json.loads(tool_msgs(m)[0]["content"]), {"x": 1})
        self.assertEqual(json.loads(tool_msgs(m)[1]["content"]), {"ok": 1})

    def test_duplicate_call_cached(self):
        a, m = agent([tool_reply(call("echo", {"x": 1}, "a")), tool_reply(call("echo", {"x": 1}, "b")), final()])
        r = a.ask("q")
        self.assertTrue(any(e.get("cached") for e in r.events))

    def test_result_clipped(self):
        a, m = agent([tool_reply(call("big", {})), final()], max_tool_result_chars=300)
        a.ask("q")
        c = tool_msgs(m)[0]["content"]
        self.assertIn("结果过长已截断", c)
        self.assertLess(len(c), 400)

    def test_context_truncation_keeps_recent(self):
        script = [tool_reply(call("big", {}, f"c{i}")) for i in range(1)] + \
                 [tool_reply(call("echo", {"x": i}, f"e{i}")) for i in range(1, 3)] + [final()]
        # 每轮换一个调用，big 只出现一次；上限设到装不下 big
        a, m = agent(script, max_context_chars=3000, max_tool_result_chars=6000, keep_recent_tool_results=1)
        r = a.ask("q")
        last = tool_msgs(m)
        self.assertTrue(last[0]["content"].startswith(TRUNC_MARK))
        self.assertFalse(last[-1]["content"].startswith(TRUNC_MARK))
        self.assertTrue(any(e["type"] == "truncate" for e in r.events))

    def test_history_dropped_when_over_limit(self):
        a, m = agent([tool_reply(call("echo", {"x": 1})), final("一"), tool_reply(call("big", {})), final("二")], max_context_chars=4000,
                     keep_recent_tool_results=5, max_tool_result_chars=6000)
        a.ask("第一问", keep_history=True)
        a.ask("第二问", keep_history=True)
        users = [x["content"] for x in m.calls[-1]["messages"] if x["role"] == "user"]
        self.assertEqual(users, ["第二问"])        # 第一问整段被丢掉，本问保留

    def test_total_timeout(self):
        clock = [0.0]
        a, m = agent([tool_reply(call("echo", {"x": 1})), final()], total_timeout_s=10)
        a.clock = lambda: clock[0]
        orig = a.model.complete

        def slow_complete(*args, **kw):
            clock[0] += 9
            return orig(*args, **kw)
        a.model.complete = slow_complete
        r = a.ask("q")
        self.assertEqual(r.stop, "timeout")
        self.assertIn("超时", r.answer)

    def test_model_error(self):
        a, m = agent([ModelError("模型接口返回 401")])
        r = a.ask("q")
        self.assertEqual(r.stop, "model_error")
        self.assertIn("401", r.answer)

    def test_control_tool_blocked_by_default(self):
        a, m = agent([tool_reply(call("set_pressure", {"mpa": 0.7})), final()])
        a.ask("q")
        self.assertIn("安全检查拒绝", json.loads(tool_msgs(m)[0]["content"])["error"])

    def test_registry_requires_strict_schema(self):
        with self.assertRaises(ValueError):
            Registry().register(Tool("x", "x", {"type": "object", "properties": {}}, lambda: 1))


    def test_refuse_when_still_no_tool_after_nudge(self):
        a, m = agent([final("编的 12 次"), final("还是编的 12 次")])
        r = a.ask("q")
        self.assertEqual(r.stop, "no_tool")
        self.assertNotIn("12", r.answer)

    def test_first_turn_tool_choice(self):
        a, m = agent([tool_reply(call("echo", {"x": 1})), final()], first_turn_tool_choice="required")
        a.ask("q")
        self.assertEqual([c["tool_choice"] for c in m.calls], ["required", None])

    def test_length_truncated_not_executed(self):
        cut = ModelReply(content=None, tool_calls=[call("echo", '{"x": 1', "a")], finish_reason="length",
                         usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2})
        a, m = agent([cut, tool_reply(call("echo", {"x": 1})), ModelReply(content="半截", finish_reason="length", usage={})])
        r = a.ask("q")
        self.assertEqual(r.tool_calls, 1)
        self.assertEqual(r.stop, "length")
        self.assertIn("不完整", r.answer)


class OverviewTest(unittest.TestCase):
    def test_start_stop_hides_load_unload_fields(self):
        from newco.agent.tools import data
        out = {"machines": [{"id": "c1", "load_rate_1h_pct": 98, "cycles_1h": 4, "state": "STOP", "role": "备用"}],
               "waste_per_year": {"items": [{"name": "压力带过宽"}]},
               "today": {"energy_today_kwh": 1, "load_rate_pct": 99},
               "diag": {"today": {"cycles": 24, "load_rate_pct": 99.2, "pressure_mpa": {"p50": 0.65, "band_mpa": 0.28},
                                  "machines": [{"id": "c1", "cycles": 24, "starts": 0, "load_unload_pct": 99.2, "run_pct": 5.3}]}}}
        data.sanitize_start_stop(out, {"c1"})
        self.assertEqual(out["machines"][0], {"id": "c1", "state": "STOP"})
        self.assertNotIn("load_rate_pct", out["today"])
        self.assertEqual(out["diag"]["today"]["machines"][0], {"id": "c1", "duty_pct": 5.3})
        self.assertNotIn("cycles", out["diag"]["today"])
        self.assertIn("analyze_compressor_runs", out["start_stop_note"])
        self.assertNotIn("waste_per_year", out)
        self.assertEqual(out["diag"]["today"]["pressure_mpa"], {"p50": 0.65})


class RedactTest(unittest.TestCase):
    def test_redact(self):
        import os
        from newco.agent.tools.base import redact
        os.environ["T_API_KEY"] = "abcdef123456"
        self.assertEqual(redact("bad key abcdef123456 / sk-zzzzzzzzzzzz"), "bad key *** / sk-***")


class SchemaTest(unittest.TestCase):
    def test_types(self):
        s = OBJ({"a": {"type": "array", "items": {"type": "string", "pattern": "^a"}, "maxItems": 2},
                 "n": {"type": "number"}, "e": {"type": "string", "enum": ["x"]}})
        self.assertEqual(schema.validate({"a": ["ab"], "n": 1, "e": "x"}, s), [])
        self.assertTrue(schema.validate({"a": ["b"]}, s))
        self.assertTrue(schema.validate({"a": ["a", "a", "a"]}, s))
        self.assertTrue(schema.validate({"n": True}, s))       # bool 不算数字
        self.assertTrue(schema.validate({"e": "y"}, s))


class PlatformAPITest(unittest.TestCase):
    def test_relogin_on_401_and_error_detail(self):
        state = {"logins": 0, "n": 0}

        def handler(req: httpx.Request):
            if req.url.path == "/api/auth/login":
                state["logins"] += 1
                return httpx.Response(200, json={})
            state["n"] += 1
            if state["n"] == 1:
                return httpx.Response(401, json={"detail": "not authenticated"})
            if req.url.path == "/api/forbidden":
                return httpx.Response(403, json={"detail": "station x not in your scope"})
            return httpx.Response(200, json={"ok": True})
        import os
        os.environ["T_U"], os.environ["T_P"] = "u", "p"
        api = PlatformAPI(PlatformCfg(base_url="http://x", user_env="T_U", password_env="T_P"), transport=httpx.MockTransport(handler))
        self.assertEqual(api.get("/api/a"), {"ok": True})
        self.assertEqual(state["logins"], 2)
        with self.assertRaises(ToolError) as cm:
            api.get("/api/forbidden")
        self.assertIn("not in your scope", str(cm.exception))


class CompressorCalcTest(unittest.TestCase):
    def test_runs_and_energy(self):
        # 1 分钟格：两次运行（第 2–3 格、第 7 格），常驻 0.014 kW
        kw = [0.014, 0.4, 0.6, 0.014, 0.014, 0.014, 0.3, 0.014]
        rows = [[i * 60000, v, 0.014, 0.9 if v > 0.1 else 0.014] for i, v in enumerate(kw)]
        runs = compressor.runs_from_power(rows, 0.2, 60)
        self.assertEqual(len(runs), 2)
        s = compressor.run_seconds_by_energy(rows, 0.014, 0.6, 60)
        self.assertAlmostEqual(s, 60 * ((0.4 - .014) + (0.6 - .014) + (0.3 - .014)) / (0.6 - .014), places=3)

    def test_leak_from_decay(self):
        # 罐压每分钟掉 0.003 MPa，持续 20 min，停机；V = 12.4 L，p_atm = 0.1013 → 0.367 L/min
        p = [[i * 60000, 0.8 - 0.003 * i] for i in range(20)]
        kw = [[i * 60000, 0.014, 0.014, 0.014] for i in range(20)]
        segs = compressor.decay_segments(p, kw, 0.2, min_len=5, skip=2)
        self.assertEqual(len(segs), 1)
        self.assertAlmostEqual(segs[0]["slope_mpa_per_min"], -0.003, places=6)
        self.assertAlmostEqual(compressor.leak_lpm(12.4, segs[0]["slope_mpa_per_min"], 0.1013), 0.367, places=3)

    def test_runs_gap_and_in_progress(self):
        # 第 0 格就在运行（窗口前已启动）、缺数切断运行段
        rows = [[0, 0.6, 0.6, 0.6], [60000, 0.014, 0.014, 0.014], [120000, 0.6, 0.6, 0.6], [180000, None, None, None],
                [240000, 0.6, 0.6, 0.6], [300000, 0.014, 0.014, 0.014]]
        runs = compressor.runs_from_power(rows, 0.2, 60)
        self.assertEqual(len(runs), 3)
        self.assertTrue(runs[0]["in_progress"])
        self.assertTrue(runs[1].get("gap_after"))
        self.assertEqual(sum(not r["in_progress"] for r in runs), 2)

    def test_step_seconds_raw(self):
        rows = [[i * 10000, 0.1] for i in range(10)]
        self.assertEqual(compressor.step_seconds(0, rows), 10.0)
        self.assertEqual(compressor.step_seconds(60, rows), 60.0)

    def test_saving_from_actual_not_rated(self):
        a = compressor.annual_from_actual(0.6, 24, 6000)            # 24 h 空压机 0.6 kWh → 平均 25 W
        self.assertAlmostEqual(a["avg_kw"], 0.025)
        self.assertAlmostEqual(a["kwh_per_year"], 150)
        m = compressor.saving_lower_stop_pressure(150, 0.1, 0.5, 0.8, (6, 8))
        self.assertEqual(m["pct"], [3.0, 4.0])                      # 平均压力降 0.05 MPa → 3–4%
        self.assertAlmostEqual(m["kwh_per_year"][1], 6.0)
        self.assertAlmostEqual(m["starts_factor"], 1.5)
        with self.assertRaises(ToolError):
            compressor.saving_lower_stop_pressure(150, 0.28, 0.5, 0.8, (6, 8))

    def test_decay_split_by_run(self):
        p = [[i * 60000, 0.7] for i in range(30)]
        kw = [[i * 60000, 0.6 if i == 15 else 0.014, None, None] for i in range(30)]
        self.assertEqual(len(compressor.decay_segments(p, kw, 0.2, min_len=5, skip=2)), 2)


if __name__ == "__main__":
    unittest.main()


class AnalyzeMemoTest(unittest.TestCase):
    """同一相对窗口（hours=24）的计算并发 / 60 s 内只查一次平台（11-15 节能估算冷态超时）。"""

    def test_relative_window_fetched_once(self):
        import threading
        from newco.agent.tools import compressor, timeutil as tu
        calls = []

        class Api:
            def get(self, path, params):
                calls.append(path)
                if path == "/api/history":
                    t = tu.ms(tu.now()) - 3600_000
                    return {"bucket_s": 60, "series": [{"id": "m:p", "data": [[t + 60_000 * k, 0.6 if k % 10 else 0.014, 0.014, 0.6]
                                                                                for k in range(60)]},
                                                        {"id": "a:p", "data": [[t, 0.7, 0.6, 0.8]]}]}
                return {"starts": 1, "starts_by_hour": {}, "runs": [], "threshold_kw": 0.03, "run_s": 60, "good_s": 3600,
                        "kwh": 0.01}

        cfg = {"power_point": "m:p", "pressure_point": "a:p", "run_kw_threshold": 0.1, "rated_kw": 0.6, "frequent_starts_per_h": 12}
        tools = {t.name: t for t in compressor.build(Api(), {"s1": cfg})}
        fn = tools["analyze_compressor_runs"].fn
        ths = [threading.Thread(target=fn, args=("s1",), kwargs={"hours": 24}) for _ in range(3)]
        [t.start() for t in ths]
        [t.join() for t in ths]
        n = len(calls)
        a = fn("s1", hours=24)
        a["mutated"] = True
        self.assertNotIn("mutated", fn("s1", hours=24))     # 返回副本，调用方改了不影响缓存
        self.assertEqual(len(calls), n)
        self.assertEqual(calls.count("/api/history"), 1)
        fn("s1", start=tu.fmt(tu.now() - __import__("datetime").timedelta(hours=2)))   # 绝对窗口不走缓存
        self.assertGreater(len(calls), n)
