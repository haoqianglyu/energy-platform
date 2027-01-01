"""P2-12b 问答逻辑（不连库，全部假模型、假平台；真实大模型调用 0 次）：锁站客户端、越站被拒、没有 list_sites、白名单外路径、
非候选设备被拒、歧义反问、点选、位号补全、超费用上限 refused、步骤进度和数据来源按模板生成、站点知识。"""
import itertools
import json
import os
import re
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

import httpx

from newco import agent_chat as AC
from newco.agent import chat, prompts
from newco.agent.config import AgentCfg, InsightCfg, LoopCfg, ModelCfg, PlatformCfg
from newco.agent.llm import ModelError, ModelReply, ToolCall
from newco.agent.loop import Agent
from newco.agent.taskq import Task
from newco.agent.tools.base import ToolError
from newco.agent.tools.platform_api import PlatformAPI

SID, CODE, NAME = 7, "st-a", "甲站"
OTHER_ID, OTHER, OTHER_NAME = 8, "st-b", "乙站"
DEV = {"ac-1": (101, "1号空压机"), "ac-2": (102, "2号空压机"), "c2": (103, "2# 空压机"), "meter-c2": (104, "2# 电表")}


def cand(code, score):
    did, name = DEV[code]
    return {"device_id": did, "code": code, "name": name, "type_name": "空压机", "area": ["3号车间"], "aliases": [], "score": score,
            "reasons": []}


FIND = {"2号": {"status": "unique", "candidates": [cand("ac-2", 1.0)]},
        "空压机": {"status": "ambiguous", "candidates": [cand("ac-1", 0.7), cand("ac-2", 0.7)]},
        "东边那台": {"status": "none", "candidates": []},
        "2号x": {"status": "unique", "candidates": [cand("ac-2", 1.0), cand("ac-1", 0.6)]},
        "二号": {"status": "ambiguous", "candidates": [cand("c2", 0.49), cand("meter-c2", 0.49)]},
        "2号压缩机": {"status": "unique", "candidates": [cand("c2", 1.0)]}}
TZ = ZoneInfo("Asia/Shanghai")


def day_kwh(start_ms) -> float:
    """假平台按「这一天」给电量：日期的日数 × 100（每天不同，看得出是不是按天单独查的）。"""
    return datetime.fromtimestamp(int(start_ms) / 1000, TZ).day * 100.0


class FakePlatform:
    """假平台：记下每个请求；history_fail = 历史接口回 500（错误里带别站编码和 SQL，验证不落进 steps）。"""

    def __init__(self, history_fail=False, realtime=None, gap_day=None, find_delay=0.0):
        self.reqs, self.history_fail, self.realtime, self.gap_day, self.find_delay = [], history_fail, realtime, gap_day, find_delay

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/auth/login":
            return httpx.Response(200, json={"ok": True}, headers={"set-cookie": "sid=t; Path=/"})
        self.reqs.append(req)
        p = req.url.path
        if p == "/api/history" and self.history_fail:
            return httpx.Response(500, json={"detail": f"relation {OTHER} SELECT * FROM secret"})
        if p.endswith("/devices/find"):
            time.sleep(self.find_delay)   # 找设备慢：同一批的数据工具先到
            return httpx.Response(200, json=FIND[req.url.params["q"]])
        pts = lambda: [{"key": "p_total", "name": "功率", "value": 1.0, "unit": "kW", "q": "ok"}]  # noqa: E731
        body = {"/api/realtime": self.realtime or {"station": {"code": CODE, "name": NAME}, "ts": "2026-12-10 10:00", "process": {"total_kw": 2.0},
                                  "devices": [{"code": "ac-1", "name": "1号空压机", "points": pts()},
                                              {"code": "ac-2", "name": "2号空压机", "points": pts()}]},
                "/api/overview": {}, "/api/alarms": {"items": [], "total": 0},
                "/api/history": {"series": [{"id": i, "name": "功率", "unit": "kW", "data": [[0, 1.0, 1.0, 1.0]],   # 平台多给一台也会被滤掉
                                             "stats": {"kwh": day_kwh(req.url.params.get("start", 0))},
                                             "gaps": [[0, 90 * 60000]] if self.gap_day and datetime.fromtimestamp(
                                                 int(req.url.params.get("start", 0)) / 1000, TZ).day == self.gap_day else []}
                                            for i in dict.fromkeys([*req.url.params.get("points", "").split(","), "ac-1:p_total"])]}}.get(p)
        return httpx.Response(200, json=body)

    def data_reqs(self):
        return [r for r in self.reqs if not r.url.path.endswith("/devices/find")]


class FakeModel:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def complete(self, messages, tools, *, timeout_s, tool_choice=None):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": [t["function"]["name"] for t in tools or []]})
        r = self.script.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


_IDS = itertools.count()


def calls(*cs, tokens=10):
    return ModelReply(content=None, tool_calls=[ToolCall(id=f"c{next(_IDS)}", name=n, arguments=json.dumps(a)) for n, a in cs],
                      usage={"prompt_tokens": tokens, "completion_tokens": 2, "total_tokens": tokens + 2})


def final(text):
    return ModelReply(content=text, usage={"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25})


class FakeQueue:
    def __init__(self, spent=0.0, picked_cand=None):
        self.spent, self.steps, self.done, self.usage, self.picked_cand, self.sql = spent, [], [], [], picked_cand, []

    def fetchone(self, sql, args):
        assert args["sid"] == SID
        self.sql.append((sql, args))
        if sql == chat.PICKED_SQL:   # 本人在本站最近一轮 need_pick 里被点的那台候选
            c = self.picked_cand
            return (c,) if c and c["device_id"] == args["did"] and args["uid"] == 1 else None
        return (CODE, NAME, "Asia/Shanghai", [OTHER_NAME, OTHER], self.spent)

    def add_step(self, tid, text):
        self.steps.append(text)
        return True

    def add_usage(self, tid, tokens, cost):
        self.usage.append((tokens, cost))

    def finish(self, tid, status, **kw):
        self.done.append((status, kw))
        return True

    def fail(self, tid, reason, tokens=0, cost=0.0):
        return self.finish(tid, "failed", fail_reason=reason, tokens=tokens, cost_cny_est=cost)


def cfg(sites=None, **loop):
    return AgentCfg(model=ModelCfg(), platform=PlatformCfg(base_url="http://api.test"), loop=LoopCfg(first_turn_tool_choice=None, **loop),
                    sites=sites or {}, insight=InsightCfg())


def run(script, spent=0.0, picked=None, plat=None, sites=None, question="2号空压机昨天用了多少电", picked_cand=None,
        raw=None, loop=None, q_cls=None):
    plat = plat or FakePlatform()
    with mock.patch.dict(os.environ, {"NEWCO_API_USER": "ai-chat", "NEWCO_API_PASSWORD": "pw"}):
        api = PlatformAPI(PlatformCfg(base_url="http://api.test"), transport=httpx.MockTransport(plat))
        model, q = FakeModel(script), (q_cls or FakeQueue)(spent, picked_cand)
        t = Task(42, 200, time.monotonic() + 200, {"station_id": SID, "user_id": 1, "question": question, "session_id": None,
                                                     "picked_device_id": picked})
        chat.Answerer(cfg(sites, **(loop or {})), api=api, model=model, on_raw_answer=raw)(q, t)
    status, out = q.done[0] if q.done else (None, {})   # gone：不写回
    return status, out, q, model, plat


def item(point, device, name, unit, **values):
    """来源里的一个测点（sources[].items）。"""
    return {"point": point, "device": device, "name": name, "unit": unit, "values": [{"agg": k, "value": v} for k, v in values.items()]}


def ms_of(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp() * 1000)


def lock(plat):
    with mock.patch.dict(os.environ, {"NEWCO_API_USER": "ai-chat", "NEWCO_API_PASSWORD": "pw"}):
        return chat.SiteLock(PlatformAPI(PlatformCfg(base_url="http://api.test"), transport=httpx.MockTransport(plat)), SID, CODE, 42)


def tool_results(model, name):
    """模型收到的某个工具的回填内容。"""
    out = []
    for c in model.calls:
        ids = {tc["id"] for m in c["messages"] if m.get("tool_calls") for tc in m["tool_calls"] if tc["function"]["name"] == name}
        out = [m["content"] for m in c["messages"] if m["role"] == "tool" and m["tool_call_id"] in ids]
    return out


class InsightSiteLockTest(unittest.TestCase):
    """巡检和日报：站码是纯数字（平台当站 id 解析）或 all（告警接口当全部可见站）时，也只读占位的那个站。"""

    def check(self, code, make):
        plat = FakePlatform()
        with mock.patch.dict(os.environ, {"NEWCO_API_USER": "ai-agent", "NEWCO_API_PASSWORD": "pw"}):
            api = PlatformAPI(PlatformCfg(base_url="http://api.test"), transport=httpx.MockTransport(plat))
            with mock.patch("newco.agent.tools.platform_api.PlatformAPI", return_value=api):
                runner = make(code)
        try:
            runner.patrol(code)
            runner.daily_report(code, datetime(2026, 12, 9).date())
            runner.reg.run("get_history", {"site": code, "points": ["ac-2:p_total"], "hours": 1})
        finally:
            runner.close()
        self.assertTrue({"/api/alarms", "/api/realtime", "/api/overview", "/api/history"} <= {r.url.path for r in plat.reqs})
        for r in plat.reqs:
            self.assertEqual(r.url.params.get_list("station_id"), [str(SID)], r.url)
            self.assertNotIn("x-chat-task", r.headers)

    def test_scheduled_service(self):
        from newco.agent import service
        for code in ("108", "all", CODE):   # 工具只收 3 个字符以上的站码
            store = mock.Mock(spec=["station", "station_name"])
            store.station.return_value = (SID, "t-a", "Asia/Shanghai")
            store.station_name.return_value = NAME
            with self.subTest(code=code), mock.patch("newco.agent.store.Store", return_value=store), \
                    mock.patch.object(service, "insight_model", return_value=None):
                self.check(code, lambda c: service.build_service(cfg()).make_runner(c))

    def test_dry_run_resolves_id_by_exact_code(self):
        """--dry-run 不连库：在站点列表里按站码找 id；找不到就停，不拿站码去碰运气。"""
        from newco.agent import cli, service
        got = []
        for code, want in (("all", 0), (str(OTHER_ID), 2)):
            api = mock.Mock()
            api.get.return_value = {"stations": [{"id": OTHER_ID, "code": OTHER}, {"id": SID, "code": "all"}]}
            runner = mock.Mock()
            runner.patrol.return_value = mock.Mock(status="ok", error=None, payload={})
            with self.subTest(code=code), mock.patch.object(service, "insight_model", return_value=None), \
                    mock.patch("newco.agent.tools.platform_api.PlatformAPI", return_value=api), \
                    mock.patch.object(service, "insight_runner", side_effect=lambda c, a, sid, site, *r: got.append((sid, site)) or runner), \
                    mock.patch("builtins.print"):
                args = mock.Mock(cmd="patrol", now=True, dry_run=True, site=code, date=None)
                self.assertEqual(cli.run_insight(cfg(), args), want)
        self.assertEqual(got, [(SID, "all")])


class SiteLockTest(unittest.TestCase):
    def test_station_rewritten_to_task(self):
        """调用方传别站站码、别站 id、all、空值、旧参数 station：发出去的请求只带任务站的 id；每个请求带 X-Chat-Task。"""
        plat = FakePlatform()
        lk = lock(plat)
        for params in ({"station_id": OTHER}, {"station_id": str(OTHER_ID)}, {"station_id": "all"}, {"station_id": ""}, {},
                       {"station": OTHER}, {"station": OTHER, "station_id": OTHER_ID}):
            with self.subTest(params=params):
                lk.get("/api/alarms", params)
                r = plat.reqs[-1]
                self.assertEqual(r.url.params.get_list("station_id"), [str(SID)])
                self.assertNotIn("station", r.url.params)
                self.assertEqual(r.headers["x-chat-task"], "42")

    def test_find_path_other_station_not_sent(self):
        plat = FakePlatform()
        lk = lock(plat)
        for path in (f"/api/sites/{OTHER}/devices/find", f"/api/sites/{OTHER_ID}/devices/find", "/api/sites/all/devices/find",
                     "/api/sites/st-b%2F..%2Fst-a/devices/find"):
            with self.subTest(path=path), self.assertRaises(ToolError):
                lk.get(path, {"q": "2号"})
        self.assertEqual(plat.reqs, [])
        for path in (f"/api/sites/{CODE}/devices/find", f"/api/sites/{SID}/devices/find"):
            lk.get(path, {"q": "2号", "station_id": OTHER_ID})
            r = plat.reqs[-1]
            self.assertEqual((r.url.path, dict(r.url.params)), (f"/api/sites/{SID}/devices/find", {"q": "2号"}))   # 用站 id 拼

    def test_paths_outside_whitelist(self):
        plat = FakePlatform()
        lk = lock(plat)
        for path in ("/api/stations", "/api/admin/users", "/api/realtime?station_id=8", f"/api/sites/{CODE}/ai/latest",
                     "/api/history/../stations", "/api/runs/"):
            with self.subTest(path=path), self.assertRaises(ToolError) as cm:
                lk.get(path)
            self.assertIn("白名单", str(cm.exception))
        self.assertEqual(plat.reqs, [])


class CrossSiteTest(unittest.TestCase):
    def test_model_cannot_reach_other_station(self):
        """假模型在工具参数里给别站站码、别站 id、all、空值、旧参数 station：工具层拒绝、不发请求；之后本站的调用只带任务站。"""
        for bad in ({"site": OTHER}, {"site": str(OTHER_ID)}, {"site": "all"}, {"site": ""}, {"station": OTHER}):
            with self.subTest(bad=bad):
                status, out, q, model, plat = run([calls(("get_alarms", bad)), calls(("get_alarms", {"site": CODE})),
                                                   final("本站没有告警")])
                self.assertEqual(status, "done")
                self.assertEqual([t["ok"] for t in out["tools"]], [False, True])
                self.assertEqual([r.url.params["station_id"] for r in plat.reqs], [str(SID)])
                self.assertRegex(tool_results(model, "get_alarms")[0], "只能查本站|参数校验失败")
                for s in (q.steps, out["answer"]):
                    self.assertNotIn(OTHER, json.dumps(s, ensure_ascii=False))

    def test_list_sites_is_not_a_tool(self):
        status, out, q, model, plat = run([calls(("list_sites", {})), calls(("get_site_overview", {"site": CODE})),
                                           final("甲站现在一切正常")])
        self.assertNotIn("list_sites", model.calls[0]["tools"])
        self.assertIn("没有名为 list_sites 的工具", tool_results(model, "list_sites")[0])
        self.assertFalse(any(r.url.path == "/api/stations" for r in plat.reqs))
        text = json.dumps([out["answer"], q.steps, out["sources"]], ensure_ascii=False)
        for word in (OTHER, OTHER_NAME, str(OTHER_ID)):
            self.assertNotIn(word, text)
        self.assertNotIn(OTHER, json.dumps(model.calls[-1]["messages"], ensure_ascii=False))


class DeviceRulesTest(unittest.TestCase):
    def test_non_candidate_device_rejected(self):
        status, out, q, model, plat = run([
            calls(("get_history", {"site": CODE, "points": ["ac-2:p_total"], "hours": 24})),   # 还没找设备
            calls(("find_device", {"q": "2号"})),
            calls(("get_history", {"site": CODE, "points": ["ac-1:p_total"], "hours": 24}),    # 找到的是 ac-2，不是 ac-1
                  ("get_history", {"site": CODE, "points": ["ac-2:p_total", "site:p_total"], "hours": 24})),
            final("2号空压机昨天用了 1 kWh")])
        self.assertEqual(status, "done")
        self.assertEqual([(t["name"], t["ok"]) for t in out["tools"]],
                         [("get_history", False), ("find_device", True), ("get_history", False), ("get_history", True)])
        self.assertEqual([r.url.params["points"] for r in plat.data_reqs() if r.url.path == "/api/history"], ["ac-2:p_total,site:p_total"])
        self.assertIn("不是本轮找到的设备", tool_results(model, "get_history")[0])

    def test_ambiguous_and_not_found_ask_back(self):
        for q_, text, n in (("空压机", AC.PICK_TEXT, 2), ("东边那台", AC.NOT_FOUND_TEXT, 0)):
            with self.subTest(q=q_):
                status, out, q, model, plat = run([calls(("find_device", {"q": q_}), ("get_site_overview", {"site": CODE})),
                                                   final("不该出现的回答")])
                self.assertEqual(status, "need_pick")
                self.assertEqual(out["answer"], text)
                self.assertEqual(len(model.calls), 1)                       # 不再调模型、不出答案
                self.assertEqual(len(out["candidates"]), n)
                self.assertTrue(all(c["term"] == q_ for c in out["candidates"]))
                self.assertEqual(out["sources"], [])
                self.assertEqual(q.steps, [AC.step_text("understand"), AC.step_text("find"), AC.step_text("query")])

    def test_picked_device_resolves_ambiguity(self):
        status, out, q, model, plat = run([calls(("find_device", {"q": "空压机"})),
                                           calls(("get_realtime", {"site": CODE, "points": ["ac-1:p_total"]})), final("1号空压机在运行")],
                                          picked=101)
        self.assertEqual((status, out["answer"]), ("done", "1号空压机（ac-1）在运行"))

    def test_picked_does_not_override_unique(self):
        """上一轮点过 ac-1，这一轮问的「2号」找到的是唯一的 ac-2：用 ac-2，不被点选覆盖。"""
        status, out, q, model, plat = run([calls(("find_device", {"q": "2号x"})),
                                           calls(("get_realtime", {"site": CODE, "points": ["ac-1:p_total"]})), final("x")], picked=101)
        self.assertEqual([(t["name"], t["ok"]) for t in out["tools"]], [("find_device", True), ("get_realtime", False)])

    def test_results_only_found_devices(self):
        """不传测点的实时值、平台多给的历史曲线：结果只留本轮确定的设备和站级虚拟点；没找过设备时只剩站级虚拟点。"""
        status, out, q, model, plat = run([calls(("find_device", {"q": "2号"})),
                                           calls(("get_realtime", {"site": CODE}),
                                                 ("get_history", {"site": CODE, "points": ["ac-2:p_total"], "hours": 24})),
                                           final("2号空压机在运行")])
        rt, hist = json.loads(tool_results(model, "get_realtime")[0]), json.loads(tool_results(model, "get_history")[0])
        self.assertEqual([r["id"] for r in rt["points"]], ["ac-2:p_total"])
        self.assertEqual([x["id"] for x in hist["series"]], ["ac-2:p_total"])
        self.assertNotIn("ac-1", json.dumps(out["sources"]))
        status, out, q, model, plat = run([calls(("get_realtime", {"site": CODE})), final("x")])
        self.assertEqual(json.loads(tool_results(model, "get_realtime")[0])["points"], [])

    def test_only_real_site_points(self):
        """站级虚拟点只认 data.py 真实支持的 3 个；site:st-b 之类被拒、不发请求，也不进 sources。"""
        status, out, q, model, plat = run([calls(("get_realtime", {"site": CODE, "points": ["site:st-b"]}),
                                                 ("get_history", {"site": CODE, "points": ["site:st-b"], "hours": 1})),
                                           calls(("get_realtime", {"site": CODE, "points": sorted(chat.SITE_POINTS)})), final("x")])
        self.assertEqual([t["ok"] for t in out["tools"]], [False, False, True])
        self.assertNotIn(OTHER, json.dumps(out["sources"]))
        self.assertEqual(len(plat.data_reqs()), 1)
        self.assertNotIn("not_found", json.loads(tool_results(model, "get_realtime")[-1]))   # 3 个都是平台真实给的

    def test_tag_devices(self):
        devs = {"ac-2": "2号空压机", "ac-1": "1号空压机"}
        self.assertEqual(chat.tag_devices("2号空压机用了 3 kWh；ac-2 正常；2号空压机(ac-2) 和 2号空压机（ac-2）不重复补；"
                                          "测点 ac-2:p_total、xac-2 不动；1号空压机停机", devs),
                         "2号空压机（ac-2）用了 3 kWh；2号空压机（ac-2） 正常；2号空压机（ac-2） 和 2号空压机（ac-2）不重复补；"
                         "测点 ac-2:p_total、xac-2 不动；1号空压机（ac-1）停机")
        self.assertEqual(chat.tag_devices("2号空压机2 比 2号空压机 多", {"ac-2": "2号空压机", "ac-22": "2号空压机2"}),
                         "2号空压机2（ac-22） 比 2号空压机（ac-2） 多")                          # 名称是前缀：长的优先，不重复补
        self.assertEqual(chat.tag_devices("1号空压机：ac-11 开、ac-1 停", {"ac-1": "1号空压机", "ac-11": "1号空压机"}),
                         "1号空压机：1号空压机（ac-11） 开、1号空压机（ac-1） 停")              # 两台同名：只补位号那种写法
        self.assertEqual(chat.tag_devices("1号空压机 和 空压机", {"ac-1": "1号空压机", "m-1": "空压机"}),
                         "1号空压机（ac-1） 和 空压机（m-1）")
        self.assertEqual(chat.tag_devices("空压机运行正常，2号空压机停机", {"m-1": "空压机"}), "空压机（m-1）运行正常，2号空压机停机")
        self.assertEqual(chat.tag_devices("主机正常，主机房温度高", {"h-1": "主机"}), "主机（h-1）正常，主机房温度高")


class CostTest(unittest.TestCase):
    def test_already_over_cap_refused_without_model(self):
        status, out, q, model, plat = run([final("x")], spent=AC.DAILY_CAP_CNY)
        self.assertEqual((status, out["answer"]), ("refused", AC.REFUSED_TEXT))
        self.assertEqual((model.calls, plat.reqs, q.steps), ([], [], []))

    def test_over_cap_during_run_refused(self):
        """本站今天已花 4.99 元，这一问第 1 轮就花过 0.01 元：跑完这批工具就停，不再调模型，回 refused。"""
        status, out, q, model, plat = run([calls(("get_site_overview", {"site": CODE}), tokens=20000), final("x")], spent=4.99)
        self.assertEqual((status, out["answer"]), ("refused", AC.REFUSED_TEXT))
        self.assertEqual(len(model.calls), 1)
        self.assertGreater(out["cost_cny_est"], 0.01)
        self.assertEqual(q.usage[-1][0], out["tokens"])                     # 逐轮记账
        status, out, q, model, plat = run([calls(("get_site_overview", {"site": CODE})),
                                           ModelReply(content="现在停机", usage={"prompt_tokens": 20000, "total_tokens": 20000})], spent=4.99)
        self.assertEqual((status, out["answer"]), ("done", "现在停机"))      # 超上限的那一轮已是最终回答：照常给


class StepsAndSourcesTest(unittest.TestCase):
    def test_template_steps_and_sources(self):
        status, out, q, model, plat = run([calls(("find_device", {"q": "2号"})),
                                           calls(("get_history", {"site": CODE, "points": ["ac-2:p_total"], "start": "2026-12-10 00:00",
                                                                  "end": "2026-12-10 23:59"}), ("get_realtime", {"site": CODE})),
                                           final("2号空压机昨天用了 1 kWh")], question="5号车间的2号空压机昨天用了多少电")
        self.assertEqual(status, "done")
        self.assertNotIn("5号车间", json.dumps(q.steps, ensure_ascii=False))   # 用户原话（本站没有的区域名）不进 steps
        self.assertEqual(q.steps, ["正在识别问题", "正在找设备", "正在查「2号空压机（ac-2）」的数据", "正在汇总", "正在生成回答"])
        self.assertEqual(out["sources"], [
            {"label": "实时数据", "devices": ["2号空压机（ac-2）"], "points": ["ac-2:p_total"], "items": [item(
                "ac-2:p_total", "2号空压机（ac-2）", "功率", "kW", last=1.0)], "at": "2026-12-10 10:00"},
            {"label": "历史数据", "devices": ["2号空压机（ac-2）"], "points": ["ac-2:p_total"], "items": [item(
                "ac-2:p_total", "2号空压机（ac-2）", "电量", "kWh", sum=round(day_kwh(ms_of("2026-12-10 00:00")), 2))], "start": "2026-12-10 00:00",
             "end": "2026-12-10 23:59"}])
        self.assertEqual(out["answer"], "2号空压机（ac-2）昨天用了 1 kWh")       # 来源不拼进回答
        for s in q.steps:   # 步骤只来自模板：固定句，或带本站设备「名称（位号）」的那一条
            self.assertTrue(s in AC.STEP_TEXTS.values() or s == AC.step_text("query_dev", "2号空压机（ac-2）"), s)

    def test_source_items(self):
        """来源里每个测点带名称、所属设备、单位和给模型看的数；没有值的测点不列；计数器的历史读数不当用量给。"""
        t = chat.Turn(SID, CODE, None)
        t.pin({"code": "c1", "name": "1# 空压机"})
        t.add_source("get_history", {"series": [
            {"id": "c1:p_total", "name": "有功功率", "unit": "kW", "rows": [["00:00", 1, 1, 1]], "stats": {"min": 0.0, "avg": 33.5, "max": 41.2, "n": 9, "kwh": 805}},
            {"id": "site:p_tank", "name": "储气罐压力", "unit": "MPa", "rows": [["00:00", 1, 1, 1]], "stats": {"min": 0.612, "avg": None, "max": float("nan")}},
            {"id": "c1:energy_imp_kwh", "name": "正向电能", "unit": "kWh", "rows": [["00:00", 900.1, 900, 901]], "increment": None},
            {"id": "c1:gone", "error": "测点不存在"}, {"id": "c1:empty", "name": "空", "rows": [], "stats": {"avg": None, "n": 0}}]}, ["a", "b"])
        t.add_source("get_daily", {"days": [{"start": "d0", "end": "d1", "series": [{"id": "c1:energy_imp_kwh", "name": "正向电能", "unit": "kWh", "kwh": 0}]},
                                            {"start": "d1", "end": "d2", "series": [{"id": "c1:energy_imp_kwh", "name": "正向电能", "unit": "kWh", "kwh": None}]}]}, None)
        t.add_source("get_alarms", {"total": 12, "returned": 5, "items": []}, ["a", "b"])
        t.add_source("get_site_overview", {"time": "x", "total": 3}, None)
        dev = "1# 空压机（c1）"
        self.assertEqual([s.get("items") for s in t.sources], [
            [item("c1:p_total", dev, "有功功率", "kW", avg=33.5, max=41.2, min=0.0), item("c1:p_total", dev, "电量", "kWh", sum=805),
             item("site:p_tank", None, "储气罐压力", "MPa", min=0.612), item("c1:energy_imp_kwh", dev, "正向电能", "kWh")],
            [item("c1:energy_imp_kwh", dev, "电量", "kWh", sum=0)], None, None])
        self.assertEqual(t.sources[2], {"label": "告警记录", "count": 12, "start": "a", "end": "b"})
        self.assertNotIn("count", t.sources[3])
        json.dumps(t.sources, allow_nan=False)   # 要写进 jsonb

    def test_errors_and_model_failure_stay_out(self):
        plat = FakePlatform(history_fail=True)
        status, out, q, model, plat = run([calls(("find_device", {"q": "2号"})),
                                           calls(("get_history", {"site": CODE, "points": ["ac-2:p_total"], "hours": 24})),
                                           final("查不到")], plat=plat)
        self.assertEqual(q.steps, ["正在识别问题", "正在找设备", "正在查「2号空压机（ac-2）」的数据", "正在汇总", "正在生成回答"])   # 工具出错不进步骤（12/12）
        self.assertNotRegex(json.dumps(q.steps, ensure_ascii=False), r"SELECT|secret|st-b|500")
        self.assertEqual(out["sources"], [])
        status, out, q, model, plat = run([ModelError(f"模型接口返回 500：{OTHER} sk-xxx")])
        self.assertEqual((status, out["fail_reason"], out.get("answer")), ("failed", "internal", None))
        self.assertNotIn(OTHER, json.dumps(q.steps, ensure_ascii=False))


class PromptAndToolsTest(unittest.TestCase):
    LAB = {"kind": "start_stop_compressor", "desc": "实验台空压站：一台启停机", "prompt_title": "实验台要点",
           "prompt_notes": ["24 V 电源必须常开"], "site_notes": ["只进工具结果的话"]}

    def test_site_knowledge_from_config(self):
        p = prompts.chat_prompt(CODE, NAME, {CODE: self.LAB, OTHER: {"desc": "乙站的介绍"}})
        self.assertIn("本站：甲站（站码 st-a；实验台空压站：一台启停机）", p)
        self.assertIn("实验台空压站：一台启停机", p)
        self.assertIn("- 24 V 电源必须常开", p)
        self.assertNotIn("只进工具结果的话", p)
        self.assertIn("所有工具的 site 都填 st-a", p)
        self.assertNotIn("乙站", p)
        bare = prompts.chat_prompt(CODE, NAME, {})
        self.assertNotIn("站点知识，", bare)
        for word in ("实验台", "st-lab-01", "meter-c1", "list_sites"):
            self.assertNotIn(word, bare)
        cli = prompts.system_prompt("st-lab-01", {"st-lab-01": self.LAB})
        self.assertIn("默认站点：st-lab-01", cli)
        self.assertIn("实验台空压站：一台启停机", cli)
        self.assertNotIn("看板问答规则", cli)

    def test_cli_prompt_same_as_before_for_lab(self):
        """命令行 ask 对实验台的系统提示词和 121f205 逐字相同（时间一行除外）。基线由 121f205 上 prompts.SYSTEM 的原文
        .format(now="<NOW>", site="st-lab-01") 生成；巡检 / 日报读的 site_notes 也和 121f205 相同（配置里没动）。"""
        from pathlib import Path

        from newco.agent import config
        c = config.load()
        base = (Path(__file__).parent / "fixtures/agent-prompt-cli-121f205.txt").read_text(encoding="utf-8")
        with mock.patch.object(prompts, "_now", lambda: "<NOW>"):
            self.assertEqual(prompts.system_prompt(c.platform.default_site, c.sites), base)
        self.assertTrue(c.sites["st-lab-01"]["site_notes"][0].endswith("不是浪费，不得建议关闭或断电，也不计入空压机节能对象"))
        p = prompts.chat_prompt("st-lab-01", "实验台", c.sites)
        self.assertIn("德力西 0.6 kW", p)
        self.assertIn("24 V 电源", p)
        for rule in ("工具报错里给了可用的测点 id 时，必须用这些 id 重新查，不能不查就回答",   # eval-real-4 alias-nickname / op-reset
                     "回答第一句先说明平台只能查看、不能远程操作"):
            self.assertIn(rule, p)
            self.assertNotIn(rule, base)

    def test_toolset(self):
        plat = FakePlatform()
        turn = chat.Turn(SID, CODE, None)
        names = set(chat.chat_registry(lock(plat), turn, cfg()).tools)
        self.assertEqual(names, {"get_site_overview", "get_realtime", "get_history", "get_daily", "get_alarms", "find_device"})
        reg = chat.chat_registry(lock(plat), turn, cfg({CODE: self.LAB}))
        self.assertIn("analyze_compressor_runs", reg.tools)
        self.assertNotIn("list_sites", reg.tools)
        spec = json.dumps(reg.specs(), ensure_ascii=False)
        spec = json.dumps(chat.chat_registry(lock(plat), turn, cfg()).specs(), ensure_ascii=False)
        for word in ("all = 全部可见站", "所有可见站", "先调 list_sites", "st-lab-01", "meter-c1", "ai8-lab", "实验台"):
            self.assertNotIn(word, spec)
        self.assertIn(f'"enum": ["{CODE}"]', spec)

    def test_answerer_is_lazy(self):
        a = chat.Answerer(cfg())
        self.assertIsNone(a._api)
        self.assertIsNone(a._model)
        with mock.patch.dict(os.environ, {"NEWCO_CHAT_API_USER": "ai-chat", "NEWCO_CHAT_API_PASSWORD": "pw"}):
            self.assertEqual((a.api().user, a.api().password), ("ai-chat", "pw"))   # 读的是 ai-chat，不是巡检的 NEWCO_API_USER
        self.assertIs(a.api(), a.api())                                          # 整个线程共用一个客户端

    def test_no_chat_password_fails_without_model(self):
        with mock.patch.dict(os.environ, {"NEWCO_API_USER": "ai-chat", "NEWCO_API_PASSWORD": ""}):
            api = PlatformAPI(PlatformCfg(base_url="http://api.test"), transport=httpx.MockTransport(FakePlatform()))
            model, q = FakeModel([final("x")]), FakeQueue()
            chat.Answerer(cfg(), api=api, model=model)(q, Task(42, 200, time.monotonic() + 200, {"station_id": SID, "question": "x"}))
        self.assertEqual((q.done, model.calls), ([("failed", {"fail_reason": "internal", "tokens": 0, "cost_cny_est": 0.0})], []))

    def test_query_step_template(self):
        self.assertEqual(AC.step_text("query_dev", "2号空压机（ac-2）"), "正在查「2号空压机（ac-2）」的数据")
        self.assertIsNone(re.search(r"[A-Za-z0-9]", "".join(AC.STEP_TEMPLATES.values()) + AC.PICK_TEXT + AC.NOT_FOUND_TEXT + AC.NO_DATA_TEXT))


class DemoFixesTest(unittest.TestCase):
    """12/11 本机演示（真调百炼）发现的问题，用演示里的原问法复现（假模型）。"""

    def test_compare_days_by_natural_day(self):
        """问 4 / 问 7：比两天时 get_daily 每个自然日（站时区 00:00–24:00）单独查一次；sources 每天一条、各带当天起止；
        今天只算到现在，没到的日子不查。提示词写明「昨天」是自然日、不许拆合计。"""
        today = datetime.now(TZ).date()
        d1, d2 = str(today - timedelta(days=2)), str(today - timedelta(days=1))
        for question in ("昨天用电比前天多还是少？差多少？", f"{d2[5:7]}月{d2[8:]}日全天用电和{d1[5:7]}月{d1[8:]}日全天比，多了还是少了？"):
            with self.subTest(question=question):
                status, out, q, model, plat = run([
                    calls(("get_daily", {"site": CODE, "points": ["site:p_total"], "dates": [d2, d1, str(today), str(today + timedelta(days=1))]})),
                    final("昨天比前天多 100 kWh")], question=question)
                self.assertEqual(status, "done")
                hist = [r for r in plat.reqs if r.url.path == "/api/history"]
                self.assertEqual(len(hist), 3)                                     # 明天不查
                d0 = datetime.combine(today - timedelta(days=2), datetime.min.time(), TZ)
                self.assertEqual([(int(r.url.params["start"]), r.url.params["station_id"]) for r in hist],
                                 [(int((d0 + timedelta(days=i)).timestamp() * 1000), str(SID)) for i in range(3)])
                self.assertEqual(int(hist[0].url.params["end"]), int(hist[1].url.params["start"]))
                days = json.loads(tool_results(model, "get_daily")[0])["days"]
                self.assertEqual([(d["date"], d.get("whole_day")) for d in days], [(d1, True), (d2, True), (str(today), False),
                                                                                    (str(today + timedelta(days=1)), None)])
                self.assertEqual([[x["id"] for x in d["series"]] for d in days[:2]], [["site:p_total"]] * 2)   # 平台多给的设备滤掉
                self.assertNotEqual(days[0]["series"][0]["stats"]["kwh"], days[1]["series"][0]["stats"]["kwh"])
                src = [x for x in out["sources"] if x["label"] == "按日汇总"]
                self.assertEqual([(x["start"], x["end"], x["points"]) for x in src][:2],
                                 [(f"{d1} 00:00", f"{d2} 00:00", ["site:p_total"]), (f"{d2} 00:00", f"{today} 00:00", ["site:p_total"])])
                self.assertEqual(len(src), 3)
        p = prompts.chat_prompt(CODE, NAME, {})
        self.assertIn("本站时区的自然日（00:00–24:00）", p)
        self.assertIn("不许把一个合计自己拆成几段", p)

    def test_device_power_on_its_meter(self):
        """问 6'：点选「2# 空压机（c2）」后问功率。空压机本体没测点，find_device 带出计量它的电表 meter-c2 和测点的 measures；
        这些测点算作 c2 的（别的电表照样拒），来源记在「2# 空压机（c2）」名下，回答仍写「名称（位号）」。"""
        pt = lambda k, **kw: {"key": k, "name": k, "value": 12.1, "unit": "kW", "q": "ok", **kw}  # noqa: E731
        rt = {"station": {"code": CODE}, "ts": "2026-12-11 18:47", "devices": [
            {"code": "meter-c2", "name": "2# 电表", "machine": {"code": "c2", "state": "UNLOAD"}, "points": [pt("p_total"), pt("e_total")]},
            {"code": "meter-c1", "name": "1# 电表", "machine": {"code": "c1", "state": "LOAD"}, "points": [pt("p_total")]},
            {"code": "ai8-01", "name": "采集模块", "points": [pt("t_c2", measures={"code": "c2", "name": "2# 空压机"}), pt("p_outlet")]}]}
        status, out, q, model, plat = run([
            calls(("find_device", {"q": "二号"})),
            calls(("get_realtime", {"site": CODE, "points": ["meter-c2:p_total", "ai8-01:t_c2"]}),
                  ("get_realtime", {"site": CODE, "points": ["meter-c1:p_total"]}),
                  ("get_realtime", {"site": CODE, "points": ["ai8-01:p_outlet"]})),
            final("2# 空压机现在功率 12.1 kW，state = \"UNLOAD\"")], picked=103, plat=FakePlatform(realtime=rt),
            question="二号现在功率多少？")
        self.assertEqual(status, "done")
        found = json.loads(tool_results(model, "find_device")[0])
        self.assertEqual(found["device"]["points"], [])
        self.assertEqual(found["measured_by"], [{"code": "meter-c2", "name": "2# 电表", "points": ["meter-c2:p_total", "meter-c2:e_total"]},
                                                {"code": "ai8-01", "name": "采集模块", "points": ["ai8-01:t_c2"]}])
        self.assertIn("measured_by", found["note"])
        self.assertEqual([t["ok"] for t in out["tools"]], [True, True, False, False])
        self.assertEqual([r["id"] for r in json.loads(tool_results(model, "get_realtime")[0])["points"]], ["meter-c2:p_total", "ai8-01:t_c2"])
        self.assertEqual(out["sources"], [{"label": "实时数据", "devices": ["2# 空压机（c2）"], "points": ["meter-c2:p_total", "ai8-01:t_c2"],
                                           "items": [item("meter-c2:p_total", "2# 电表（meter-c2）", "p_total", "kW", last=12.1),   # 写测点自己那台的名称
                                                     item("ai8-01:t_c2", "采集模块（ai8-01）", "t_c2", "kW", last=12.1)],
                                           "at": "2026-12-11 18:47"}])
        self.assertEqual(out["answer"], "2# 空压机（c2）现在功率 12.1 kW，卸载\n功率取自2# 电表（meter-c2）。")
        self.assertIn(AC.step_text("query_dev", "2# 空压机（c2）"), q.steps)
        self.assertIn("measured_by", prompts.chat_prompt(CODE, NAME, {}))

    def test_meter_note(self):
        """数从电表来就说明：按回路计量几台的表、电流这类也算；回答里已写了那块表的不重复；自己有测点的不写。"""
        t = chat.Turn(SID, CODE, None)
        t.pin({"code": "c2", "name": "2# 空压机"})
        t.attach({"device": {"code": "c2"}, "note": ""}, {"devices": [{"code": "m9", "name": "多回路电表", "type_name": "电表", "points": [
            {"key": "p_total", "measures": {"code": "c2"}}, {"key": "i_a", "measures": {"code": "c2"}}]}]})
        for label, key, want in (("实时数据", "p_total", "功率"), ("实时数据", "i_a", "数据"), ("按日汇总", "energy_imp_kwh", "电量"), ("按日汇总", "p_total", "电量")):
            with self.subTest(label=label, key=key):
                t.sources = [{"label": label, "points": [f"m9:{key}"]}]
                self.assertEqual(t.meter_note("用了 3 度电"), f"用了 3 度电\n{want}取自多回路电表（m9）。")
        self.assertIn("\n功率取自", t.meter_note("平均 3.1 kW，机房温度 25 度"))   # 温度的「度」不算电量
        self.assertEqual(t.meter_note("平均 3.1 kW"), "平均 3.1 kW\n功率取自多回路电表（m9）。")
        self.assertEqual(t.meter_note("多回路电表（m9）显示 3 kW"), "多回路电表（m9）显示 3 kW")
        t.sources = [{"label": "实时数据", "points": ["c2:p_total"]}]
        self.assertEqual(t.meter_note("3 kW"), "3 kW")

    def test_other_or_all_sites_said_up_front(self):
        """问 5 / 问 8：问别的站（「N号…站」编号不同、本租户别的站名）或「所有站」：回答开头明说只能查本站；不写别站的名称和编码。"""
        lead = chat.ONLY_HERE.format(NAME)
        for question, want in (("2号空压站今天用电多少？", True), ("把所有站今天的用电都列一下", True), (f"{OTHER_NAME}今天用电多少", True),
                               ("各站的告警有几条", True), ("今天用电多少？", False), (f"{NAME}今天用电多少", False),
                               ("2号空压机在站里吗", False), ("二号现在功率多少？", False), ("看一下站内压力", False),
                               ("查一下站房温度", False), ("帮我看一下站里现在几台在跑", False), ("有没有一站式的节能方案", False),
                               (f"{OTHER} 今天用电", True)):
            with self.subTest(question=question):
                status, out, q, model, plat = run([calls(("get_site_overview", {"site": CODE})), final("今天用电 1014.2 kWh")],
                                                  question=question)
                self.assertEqual(out["answer"].startswith(lead), want, out["answer"])
                self.assertTrue(out["answer"].endswith("今天用电 1014.2 kWh"))
                for s in (out["answer"], q.steps, out["sources"]):
                    self.assertNotIn(OTHER, json.dumps(s, ensure_ascii=False))
                self.assertEqual(out["answer"].count(OTHER_NAME), 0)
        status, out, *_ = run([calls(("get_site_overview", {"site": CODE})), final(f"{lead}本站今天 1 kWh")], question="所有站今天的用电")
        self.assertEqual(out["answer"], f"{lead}本站今天 1 kWh")                    # 模型自己说了就不重复
        self.assertIn(f"「这里只能查本站（{NAME}）」", prompts.chat_prompt(CODE, NAME, {}))
        self.assertIn("时叫「服务商」", prompts.chat_prompt(CODE, NAME, {}))   # 2026-12-12 改名

    def test_internal_field_names_replaced(self):
        """问 2 / 问 5：回答里的字段名、状态码换成中文；测点 id、位号不动。"""
        status, out, *_ = run([calls(("find_device", {"q": "2号"})), calls(("get_realtime", {"site": CODE, "points": ["ac-2:p_total"]})), final(
            "2号空压机加载（LOAD），state = \"LOAD\"；今日电量 1013.7 kWh（today.energy_today_kwh），出口 0.589 MPa（`outlet_mpa`）；"
            "测点 ac-2:p_total；状态UNLOAD；未知字段 foo_bar 不动")])
        self.assertEqual(out["answer"], "2号空压机（ac-2）加载，加载；今日电量 1013.7 kWh（今日电量），出口 0.589 MPa（出口压力）；"
                                        "测点 ac-2:p_total；状态卸载；未知字段 foo_bar 不动")
        p = prompts.chat_prompt(CODE, NAME, {})
        self.assertIn("不要写工具结果里的字段名", p)
        self.assertIn("不写 LOAD / UNLOAD / RUN / STOP", p)


class DemoFixesR2Test(unittest.TestCase):
    """演示修订第 1 轮评审（Codex / Opus）补的用例。"""

    def test_overlapping_other_site_is_removed(self):
        """Codex 演示修订第 3 轮：别站标识和本站标识交叉（甲站 / 站二期）时别站照样换掉；别站名整段在本站名里时不动本站名。"""
        self.assertNotIn("站二期", chat.scrub_sites("甲站二期今天用电", ("甲站",), ["站二期"]))
        self.assertEqual(chat.scrub_sites("甲站二期今天用电", ("甲站",), ["站二期"]), "甲其他站今天用电")
        self.assertEqual(chat.scrub_sites("甲站二期今天用电", ("甲站二期",), ["站二"]), "甲站二期今天用电")
        self.assertEqual(chat.scrub_sites("st-a 和 st-b，st-a", ("st-a",), ["st-b"]), "st-a 和 其他站，st-a")

    def test_other_site_with_own_prefix_is_removed(self):
        """Codex 演示修订第 2 轮：本站码是别站码的前缀（st-a / st-a1）时，别站码照样换掉，本站码照样保留。"""
        self.assertEqual(chat.scrub_sites("st-a1 今天用电", ("甲站", "st-a"), ["st-a1"]), "其他站 今天用电")
        self.assertEqual(chat.scrub_sites("st-a 和 st-a1", ("甲站", "st-a"), ["st-a1"]), "st-a 和 其他站")
        self.assertEqual(chat.scrub_sites("甲站二期比甲站多", ("甲站",), ["甲站二期"]), "其他站比甲站多")

    def test_other_site_identifiers_removed_from_answer(self):
        status, out, q, model, plat = run([calls(("get_site_overview", {"site": CODE})), final("乙站（st-b）今天用电 1014.2 kWh")],
                                          question="乙站今天用电多少？")
        self.assertEqual(status, "done")
        for value in (out["answer"], q.steps, out["sources"]):
            serialized = json.dumps(value, ensure_ascii=False)
            self.assertNotIn(OTHER_NAME, serialized)
            self.assertNotIn(OTHER, serialized)
        self.assertEqual(out["answer"], chat.ONLY_HERE.format(NAME) + "其他站（其他站）今天用电 1014.2 kWh")
        self.assertEqual(chat.scrub_sites("1 号空压站和空压站、st-a 都在", ("1号空压站", "st-a"), ["空压站", "st-a1"]),
                         "1 号空压站和其他站、st-a 都在")                      # 本站名里的那一段不动

    def test_lead_not_repeated(self):
        """复测问 5：只有回答开头就是程序的固定句（整句相同）才不补；其余一律补（模型自己说一遍、程序再补一遍可以接受，
        宁可重复不能漏。Codex r7 必须修 3、r8 必须修 2：关键词在别处、主体相反、前缀后接「以外」反转的都要补）。"""
        lead = chat.ONLY_HERE.format(NAME)
        status, out, *_ = run([calls(("get_site_overview", {"site": CODE})), final(f"{lead}今天 1 kWh")], question="2 号站今天用电多少？")
        self.assertEqual(out["answer"], f"{lead}今天 1 kWh")
        self.assertEqual(out["answer"].count(lead), 1)
        for said in ("这里只能查本站（甲站），2 号站不在查询范围内。今天 1 kWh", "这里只能查本站的数据。今天 1 kWh",
                     "只能查本站（甲站）。今天 1 kWh", "只能查本站以外的站，其他站今天用电 1 kWh", "本站今天 1 kWh", "本站不在查询范围内，其他站今天用电 1 kWh", "抱歉，查不了别的站，本站今天 1 kWh",
                     "今天 1 kWh（注意：这里只能查本站）", "今天用电 1058.9 kWh；昨天以前的数据不在查询范围内。",
                     "今天用电 1058.9 kWh（查不了其他站的电价，费用未算）。"):   # 后两条是 Opus r7 建议 2 的复现
            with self.subTest(said=said):
                status, out, *_ = run([calls(("get_site_overview", {"site": CODE})), final(said)], question="2 号站今天用电多少？")
                self.assertEqual(out["answer"], lead + said)

    def test_null_values_are_not_data(self):
        """Codex r7 必须修 2：测点值为空（实时 value=None、历史没有行、按日这天没数）不算取到数据：不记来源，回答换成固定句。"""
        empty_rt = {"station": {"code": CODE}, "ts": "t", "devices": [], "process": {}}
        status, out, *_ = run([calls(("get_realtime", {"site": CODE, "points": ["site:p_total"]})), final("当前功率 186.3 kW")],
                              plat=FakePlatform(realtime=empty_rt), question="当前功率多少")
        self.assertEqual((out["answer"], out["sources"]), (AC.NO_DATA_TEXT, []))

        class NoData(FakePlatform):
            def __call__(self, req):
                if req.url.path == "/api/history":
                    self.reqs.append(req)
                    return httpx.Response(200, json={"series": [{"id": "site:p_total", "name": "功率", "unit": "kW", "data": [],
                                                                 "stats": {"min": None, "avg": None, "max": None, "n": 0}}]})
                return super().__call__(req)
        d = str(datetime.now(TZ).date() - timedelta(days=1))
        for call in (("get_history", {"site": CODE, "points": ["site:p_total"], "hours": 24}),
                     ("get_daily", {"site": CODE, "points": ["site:p_total"], "dates": [d]})):
            with self.subTest(tool=call[0]):
                status, out, *_ = run([calls(call), final("昨天 186.3 kWh")], plat=NoData())
                self.assertEqual((out["answer"], out["sources"]), (AC.NO_DATA_TEXT, []))

    def test_picked_device_uses_meter_points(self):
        """复测问 3'：「二号现在功率多少」点了「2# 空压机（c2）」重问。被点设备开头就进候选集合，带上计量它的电表测点并告诉模型；
        模型不用再调 find_device，直接用电表测点作答，来源记在「2# 空压机（c2）」名下。"""
        rt = {"station": {"code": CODE}, "ts": "2026-12-11 19:22", "devices": [
            {"code": "meter-c2", "name": "2# 电表", "machine": {"code": "c2"},
             "points": [{"key": "p_total", "name": "有功功率", "value": 38.9, "unit": "kW", "q": "ok"}]},
            {"code": "meter-c1", "name": "1# 电表", "machine": {"code": "c1"},
             "points": [{"key": "p_total", "name": "有功功率", "value": 37.4, "unit": "kW", "q": "ok"}]}]}
        status, out, q, model, plat = run([
            calls(("get_realtime", {"site": CODE, "points": ["meter-c2:p_total"]}), ("get_realtime", {"site": CODE, "points": ["meter-c1:p_total"]})),
            final("2# 空压机现在功率 38.9 kW")], picked=103, plat=FakePlatform(realtime=rt), question="二号现在功率多少？",
            picked_cand=cand("c2", 0.49) | {"term": "二号"})
        self.assertEqual(status, "done")
        asked = model.calls[0]["messages"][-1]["content"]
        self.assertTrue(asked.startswith("二号现在功率多少？"))
        self.assertIn("用户已在候选里点选了「2# 空压机（c2）」", asked)
        self.assertIn('"measured_by": [{"code": "meter-c2", "name": "2# 电表", "points": ["meter-c2:p_total"]}]', asked)
        self.assertNotIn("meter-c1", asked)
        self.assertEqual([t["ok"] for t in out["tools"]], [True, False])               # 别的电表照样拒
        self.assertEqual(out["answer"], "2# 空压机（c2）现在功率 38.9 kW\n功率取自2# 电表（meter-c2）。")
        self.assertEqual(out["sources"], [{"label": "实时数据", "devices": ["2# 空压机（c2）"], "points": ["meter-c2:p_total"],
                                           "items": [item("meter-c2:p_total", "2# 电表（meter-c2）", "有功功率", "kW", last=38.9)],
                                           "at": "2026-12-11 19:22"}])
        self.assertTrue(all(r.headers["x-chat-task"] == "42" and r.url.params["station_id"] == str(SID) for r in plat.reqs))
        # 别人的 / 不在候选里的点选：不预先放进来（只按原来的 find_device 规矩）
        status, out, q, model, plat = run([calls(("get_realtime", {"site": CODE, "points": ["meter-c2:p_total"]})), final("x")],
                                          picked=104, plat=FakePlatform(realtime=rt), picked_cand=cand("c2", 0.49))
        self.assertEqual([t["ok"] for t in out["tools"]], [False])
        self.assertNotIn("程序附注", model.calls[0]["messages"][-1]["content"])

    def test_all_data_tools_failed_no_numbers(self):
        """复测问 3'：数据工具全部失败（或一次都没成功）时，模型编的数不出现在回答里，换成固定句，来源为空。"""
        for script in ([calls(("find_device", {"q": "2号"})), calls(("get_realtime", {"site": CODE, "points": ["ac-2:power"]})),
                        final("2号空压机当前功率为 186.3 kW，依据 2# 电表最新值")],
                       [calls(("find_device", {"q": "2号"})), calls(("get_realtime", {"site": CODE, "points": ["ac-1:p_total"]})),
                        final("当前功率 186.3 kW")],
                       [calls(("find_device", {"q": "2号"})), final("2号空压机当前功率 186.3 kW")]):   # Codex r8 必须修 1：只找了设备
            with self.subTest(n=len(script)):
                plat = FakePlatform(realtime={"station": {"code": CODE}, "ts": "t", "devices": []})
                status, out, q, model, plat = run(script, plat=plat, question="二号现在功率多少？")
                self.assertEqual((status, out["answer"], out["sources"]), ("done", AC.NO_DATA_TEXT, []))
                self.assertNotRegex(out["answer"], r"\d")
        status, out, *_ = run([calls(("get_history", {"site": CODE, "points": ["site:p_total"], "hours": 1}),
                                     ("get_realtime", {"site": CODE, "points": ["ac-9:p_total"]})), final("全站 1 kWh")])
        self.assertEqual(out["answer"], "全站 1 kWh")                                     # 没确定设备、站级有数：照常给

    def test_device_points_failed_but_overview_ok(self):
        """Opus r7 建议 1（复测问 3' 的常见变体）：确定了 2号空压机，总览成功、设备测点 ac-2:power 不存在 → 来源里没有记在这台设备名下的，
        回答换成固定句。只查总览（复测问 6 的问法）、只查站级测点的照常给。"""
        status, out, *_ = run([calls(("find_device", {"q": "2号"})),
                               calls(("get_site_overview", {"site": CODE}), ("get_realtime", {"site": CODE, "points": ["ac-2:power"]})),
                               final("2号空压机当前功率 186.3 kW")], question="二号现在功率多少？")
        self.assertEqual(out["answer"], AC.NO_DATA_TEXT)
        for second, said in ((calls(("get_site_overview", {"site": CODE})), "2号空压机在加载，37.4 kW"),
                             (calls(("get_realtime", {"site": CODE, "points": ["site:p_total"]})), "全站 2 kW")):
            with self.subTest(said=said):
                status, out, *_ = run([calls(("find_device", {"q": "2号"})), second, final(said)])
                self.assertEqual(out["answer"], chat.tag_devices(said, {"ac-2": "2号空压机"}))

    def test_any_figure_without_source_replaced(self):
        """Codex r9：没有任何有值来源时不靠单位列表——去掉设备名称 / 位号、序号、日期时刻、设备台数后还剩数字就换固定句。"""
        for said in ("当前功率 186300 W", "当前功率 186 瓦", "当前功率三十千瓦", "当前功率 186.3 kw", "当前功率 0.19 MW", "压力 0.62 MPa",
                     "压力 6.2 bar", "加载率 85%", "加载率百分之八十五", "排气温度 85℃", "今天用了 900 度", "今天电费 720 元",
                     "今天运行 6 小时", "停了 30 分钟", "今天启停 12 台次", "功率 39", "12/10 14:00 的功率是 39", "功率 37/45 kW"):
            with self.subTest(said=said):
                status, out, *_ = run([calls(("find_device", {"q": "2号"})), final("2号空压机" + said)], question="二号现在功率多少？")
                self.assertEqual((out["answer"], out["sources"]), (AC.NO_DATA_TEXT, []))
        for said, want in (("有，2号空压机（ac-2）", "有，2号空压机（ac-2）"), ("本站有 3 台空压机", "本站有 3 台空压机"),
                           ("12月10日之后 2# 空压机和第二台都在 3号车间", "12月10日之后 2# 空压机和第二台都在 3号车间")):
            with self.subTest(said=said):
                status, out, *_ = run([calls(("find_device", {"q": "2号"})), final(said)], question="本站有几台空压机")
                self.assertEqual(out["answer"], want)

    def test_fixed_text_does_not_misfire(self):
        """Opus r7 建议 3：只调了 find_device 的问题照常给；一个工具都没调时固定句不说「测点不存在或查询失败」。"""
        for said, want in (("有，2号空压机在本站", "有，2号空压机（ac-2）在本站"),
                           ("2号空压机在3号车间，位号 ac-2", "2号空压机（ac-2）在3号车间，位号 2号空压机（ac-2）")):
            with self.subTest(said=said):   # 只找设备、不带计量数值的回答照常给
                status, out, *_ = run([calls(("find_device", {"q": "2号"})), final(said)], question="本站有2号空压机吗")
                self.assertEqual(out["answer"], want)
        for script in ([final("乙站今天 5 kWh"), final("乙站今天 5 kWh")], [final("没法查"), final("没法查")]):
            with self.subTest(said=script[0].content):
                status, out, *_ = run(script, question="乙站今天用电多少？")
                self.assertTrue(out["answer"].startswith(chat.ONLY_HERE.format(NAME)))
                self.assertNotIn("测点不存在", out["answer"])
                self.assertNotIn("查询失败", out["answer"])
                self.assertNotIn(OTHER_NAME, out["answer"])
                self.assertNotIn("5 kWh", out["answer"])                             # 没调工具：循环给的固定句，不出数字

    def test_plain_preserves_point_ids_containing_state(self):
        self.assertEqual(chat.plain("测点 meter:LOAD，设备 RUN-1，状态=LOAD"), "测点 meter:LOAD，设备 RUN-1，加载")
        self.assertEqual(chat.plain("c1:STOP、STOP-2、STOP_1、LOAD2 不动；1#（STOP）"), "c1:STOP、STOP-2、STOP_1、LOAD2 不动；1#（停机）")

    def test_get_daily_rejects_other_site_and_too_many_days(self):
        """get_daily 传别站 site、8 个日期、没找过的设备测点：都被拒，不发 /api/history；7 个日期合法，按天各发一次。"""
        today = datetime.now(TZ).date()
        seven = [str(today - timedelta(days=i)) for i in range(1, 8)]
        eight = [*seven, str(today - timedelta(days=8))]
        status, out, q, model, plat = run([
            calls(("get_daily", {"site": OTHER, "points": ["site:p_total"], "dates": seven[:1]})),
            calls(("get_daily", {"site": CODE, "points": ["site:p_total"], "dates": eight})),
            calls(("get_daily", {"site": CODE, "points": ["ac-1:p_total"], "dates": seven[:1]})),
            calls(("get_daily", {"site": CODE, "points": ["site:p_total"], "dates": ["9999-12-31"]})),
            final("x")])
        self.assertEqual([t["ok"] for t in out["tools"]], [False, False, False, False])
        self.assertEqual([r for r in plat.reqs if r.url.path == "/api/history"], [])
        self.assertEqual(out["sources"], [])
        status, out, q, model, plat = run([calls(("get_daily", {"site": CODE, "points": ["site:p_total"], "dates": seven})), final("x")])
        self.assertEqual([t["ok"] for t in out["tools"]], [True])
        hist = [r for r in plat.reqs if r.url.path == "/api/history"]
        self.assertEqual((len(hist), {r.url.params["station_id"] for r in hist}), (7, {str(SID)}))
        self.assertEqual(len(out["sources"]), 7)

    def test_get_daily_reports_missing_data(self):
        """哪天有缺数（网关断线、缺表）：那天带 missing_data_min，工具说明和结果里提醒比较时要说明。"""
        today = datetime.now(TZ).date()
        d1, d2 = today - timedelta(days=2), today - timedelta(days=1)
        status, out, q, model, plat = run([calls(("get_daily", {"site": CODE, "points": ["site:p_total"], "dates": [str(d1), str(d2)]})),
                                           final("x")], plat=FakePlatform(gap_day=d1.day))
        days = json.loads(tool_results(model, "get_daily")[0])
        self.assertEqual([(d["series"][0]["missing_data_min"], d["series"][0]["n_gaps"]) for d in days["days"]], [(90.0, 1), (0.0, 0)])
        self.assertIn("比较时要在回答里说明", days["note"])
        desc = chat.chat_registry(lock(FakePlatform()), chat.Turn(SID, CODE, None), cfg()).tools["get_daily"].description
        self.assertIn("有缺数的日子（missing_data_min > 0）比较时要说明", desc)


class WrongCodeTest(unittest.TestCase):
    """第二次复测：回答里冒出不存在的位号「ac-2」「ac-1」（照抄了提示词的例子），本站真实位号是 c2 这类。
    只纠正「名称（位号）」：括号紧跟在本站某台设备的名称后面、内容长得像位号；其余括号一律不动。"""

    def test_wrong_code_fixed(self):
        rt = {"station": {"code": CODE}, "ts": "2026-12-11 19:41", "devices": [
            {"code": "meter-c2", "name": "2# 电表", "machine": {"code": "c2"},
             "points": [{"key": "p_total", "name": "有功功率", "value": 37.7, "unit": "kW", "q": "ok"}]}]}
        status, out, *_ = run([calls(("get_realtime", {"site": CODE, "points": ["meter-c2:p_total"]})),
                               final("2号空压机（ac-2）当前功率为 37.7 kW；2# 电表（meter-c2）正常；功率（kW）；额定电压（380V）")],
                              picked=103, plat=FakePlatform(realtime=rt), question="二号现在功率多少？", picked_cand=cand("c2", 0.49))
        self.assertEqual(out["answer"], "2# 空压机（c2）当前功率为 37.7 kW；2# 电表（meter-c2）正常；功率（kW）；额定电压（380V）")
        p = prompts.chat_prompt(CODE, NAME, {})
        self.assertIn("「XX（位号）」", p)
        self.assertNotIn("ac-2", p)

    def test_fix_codes_unit(self):
        names = {"c2": "2# 空压机", "c1": "1# 空压机", "meter-c2": "2# 电表", "m-a": "照明电表", "m-b": "照明电表"}
        for text, want in (
                ("当前2号空压机(ac-2)正常", "当前2# 空压机（c2）正常"),
                ("1号空压机（ac-1）昨天", "1# 空压机（c1）昨天"),                      # 复测问 3：c1 是本轮找到的
                ("2号空压机（c1）", "2# 空压机（c2）"),                                  # 真实位号但不是这台（Opus r10 建议 3）
                ("2# 空压机（c2）正常", "2# 空压机（c2）正常"),
                ("东边那台（x9）、3号空压机（ac-3）", "东边那台（x9）、3号空压机（ac-3）"),   # 名称对不上本站任何一台：不动
                ("照明电表（m-x1）", "照明电表（m-x1）"),                               # 两台同名：不知道是哪台，不动
                ("额定电压（380V），统计（24h），粒度（15min），体积（m3），回路（T1），型号（GA37VSD），节省（估算）",
                 "额定电压（380V），统计（24h），粒度（15min），体积（m3），回路（T1），型号（GA37VSD），节省（估算）"),
                ("体积（m3），时长（24h）", "体积（m3），时长（24h）"),                    # Codex r10 必须修 2
                ("2号空压机额定电压（380V），型号（GA37VSD）", "2号空压机额定电压（380V），型号（GA37VSD）"),
                ("时段（00:00–24:00）、测点（meter-c2:p_total）、12-10（周三）", "时段（00:00–24:00）、测点（meter-c2:p_total）、12-10（周三）"),
                ("请确认「2# 空压机（c2）」当前状态", "请确认「2# 空压机（c2）」当前状态"),     # 真模型评测：开头的「不能被吃掉
                ("定位为「2号空压机（ac-2）」，", "定位为「2# 空压机（c2）」，")):
            with self.subTest(text=text):
                self.assertEqual(chat.fix_codes(text, names), want)

    def test_no_double_wrap(self):
        """老问题：模型写了正确位号、名称是别的说法 →「2号空压机（2# 空压机（c2））」。现在先整段换成「名称（位号）」，不再套一层。"""
        d = {"c2": "2# 空压机"}
        self.assertEqual(chat.tag_devices(chat.fix_codes("2号空压机（c2）当前功率", d), d), "2# 空压机（c2）当前功率")
        self.assertEqual(chat.tag_devices(chat.fix_codes("2# 空压机（c2）当前功率", d), d), "2# 空压机（c2）当前功率")


class GuessedPointTest(unittest.TestCase):
    """真模型评测「2号压缩机现在功率多少」：同一批里 find_device + 自己拼的测点 C2:power_kw（被拒），下一轮就直接回答。
    被拒时错误信息告诉模型可用的测点（本轮设备自己的 + 计量它的电表的）、查到之前不要回答；别的设备、别站照样拒。"""
    RT = {"station": {"code": CODE}, "ts": "2026-12-11 20:00", "devices": [
        {"code": "meter-c2", "name": "2# 电表", "machine": {"code": "c2"},
         "points": [{"key": "p_total", "name": "有功功率", "value": 12.7, "unit": "kW", "q": "ok"}]},
        {"code": "meter-c1", "name": "1# 电表", "machine": {"code": "c1"},
         "points": [{"key": "p_total", "name": "有功功率", "value": 9.0, "unit": "kW", "q": "ok"}]}]}

    def ask(self, *first, delay=0.0):
        return run([*first, calls(("get_realtime", {"site": CODE, "points": ["meter-c2:p_total"]})),
                    final("「2# 空压机（c2）」现在功率 12.7 kW")], plat=FakePlatform(realtime=self.RT, find_delay=delay),
                   question="2号压缩机现在功率多少")

    def test_same_batch_then_retry(self):
        """eval-real-3 alias-nickname：find_device 慢、数据工具先到 → 数据工具先等 find_device 跑完，第 1 轮就拿到可用测点。"""
        self.assertEqual(chat.TOOL_WORKERS, Agent(None, None, None, "").pool._max_workers)
        status, out, q, model, plat = self.ask(calls(("get_realtime", {"site": CODE, "points": ["C2:power_kw"]}),
                                                     ("find_device", {"q": "2号压缩机"})), delay=0.3)
        self.assertEqual(status, "done")
        self.assertEqual([t["ok"] for t in out["tools"]][-1], True)
        self.assertEqual(out["answer"], "「2# 空压机（c2）」现在功率 12.7 kW\n功率取自2# 电表（meter-c2）。")
        self.assertEqual(out["sources"][0]["devices"], ["2# 空压机（c2）"])
        err = [m["content"] for m in model.calls[1]["messages"] if m["role"] == "tool" and "不是本轮找到的设备" in m["content"]]
        self.assertEqual(len(err), 1)
        self.assertIn("本轮设备可用的测点 id：meter-c2:p_total，用这些 id 重新查，查到之前不要回答", err[0])
        self.assertNotIn(OTHER, err[0])

    def test_wait_is_bounded(self):
        """评审 r1：只等前 4 个里参数合法、真会跑的 find_device；走缓存的、排第 5 个以后的、参数错的都不让数据工具白等。"""
        cases = ([calls(*[("get_realtime", {"site": CODE, "points": [f"site:p_{k}"]}) for k in ("total", "tank", "outlet", "x")],
                        ("find_device", {"q": "2号压缩机"}))],                                    # 第 5 个
                 [calls(("find_device", {"q": "2号压缩机"})),
                  calls(("find_device", {"q": "2号压缩机"}), ("get_site_overview", {"site": CODE}))],          # 第 2 批走缓存
                 [calls(("get_site_overview", {"site": CODE}), ("find_device", {"qq": "2号"}))],        # 参数错
                 [calls(("get_site_overview", {"site": CODE}), ("find_device", {"q": "2号压缩机"}))])  # 正常：慢 0.3 s 也只等它
        turn = chat.Turn(SID, CODE, None)   # 只认这一批记下的 q：别的 find_device 完成不抵消
        turn.expect(calls(("find_device", {"q": "甲"}), ("find_device", {"qq": "乙"})).tool_calls, mock.Mock(
            validate=lambda n, a: [] if "q" in a else ["缺 q"]))
        turn.done_finding("乙")
        self.assertEqual(turn.finding, {"甲": 1})
        with mock.patch.object(chat, "FIND_WAIT_S", 2):
            for script in cases:
                t0 = time.monotonic()
                run([*script, final("好")], plat=FakePlatform(realtime=self.RT, find_delay=0.3), question="2号压缩机现在功率多少")
                self.assertLess(time.monotonic() - t0, 1.5, script)

    def test_rejection_lists_allowed_points(self):
        status, out, q, model, plat = self.ask(calls(("find_device", {"q": "2号压缩机"})),
                                               calls(("get_realtime", {"site": CODE, "points": ["C2:power_kw"]})),
                                               calls(("get_realtime", {"site": CODE, "points": ["meter-c1:p_total"]})))
        errs = tool_results(model, "get_realtime")[:2]
        for e in errs:
            self.assertIn("本轮设备可用的测点 id：meter-c2:p_total，", e)
            self.assertNotIn("meter-c1", e)
            self.assertNotIn(OTHER, e)
        self.assertEqual([t["ok"] for t in out["tools"]], [True, False, False, True])
        self.assertFalse(any("meter-c1" in r.url.params.get("points", "") for r in plat.reqs))
        self.assertEqual(out["answer"], "「2# 空压机（c2）」现在功率 12.7 kW\n功率取自2# 电表（meter-c2）。")


class RetryOnceTest(unittest.TestCase):
    """eval-real-5：测点被拒、错误信息给了可用测点，模型不重查就编数 → 同一对话续问一次；续问后照样走防编数。"""
    RT = {"station": {"code": CODE}, "ts": "2026-12-11 21:00", "devices": [
        {"code": "meter-c2", "name": "2# 电表", "machine": {"code": "c2"},
         "points": [{"key": "p_total", "name": "有功功率", "value": 38.2, "unit": "kW", "q": "ok"}]}]}

    def ask(self, *rest, **kw):
        return run([calls(("find_device", {"q": "2号压缩机"})), calls(("get_realtime", {"site": CODE, "points": ["C2:power_kw"]})),
                    final("2# 空压机现在功率 45.0 kW"), *rest], plat=FakePlatform(realtime=self.RT), **{"question": "2号压缩机现在功率多少", **kw})

    def test_retry_then_correct(self):
        status, out, q, model, plat = self.ask(calls(("get_realtime", {"site": CODE, "points": ["meter-c2:p_total"]})),
                                               final("2# 空压机现在功率 38.2 kW"))
        self.assertEqual((status, out["answer"]), ("done", "2# 空压机（c2）现在功率 38.2 kW\n功率取自2# 电表（meter-c2）。"))
        self.assertEqual(out["sources"][0]["devices"], ["2# 空压机（c2）"])
        msgs = model.calls[3]["messages"]
        self.assertEqual(msgs[-1], {"role": "user", "content": chat.RETRY_NOTE.format("2号压缩机现在功率多少", "meter-c2:p_total")})
        self.assertNotIn(OTHER, msgs[-1]["content"])
        self.assertIn("2# 空压机现在功率 45.0 kW", [m.get("content") for m in msgs])   # 接着同一个对话
        self.assertEqual(out["tokens"], 12 * 3 + 25 * 2)   # 两次 ask 的费用记在同一个 usage

    def test_retry_still_made_up(self):
        status, out, q, model, plat = self.ask(final("2# 空压机现在功率 50 kW"), final("功率 50 kW"), final("不该被调到"))
        self.assertEqual((status, out["answer"]), ("done", AC.NO_DATA_TEXT))
        self.assertEqual(len(model.calls), 5)   # 只续问一次（第 5 次是循环自带的「请调用工具」催促）
        self.assertEqual(sum(chat.RETRY_NOTE[:10] in str(m.get("content")) for m in model.calls[-1]["messages"]), 1)

    def test_retry_note_scrubbed(self):
        """评审 r2：续问附注里的原问题和回答一样过 scrub_sites，别站编码不进附注。"""
        status, out, q, model, plat = self.ask(calls(("get_realtime", {"site": CODE, "points": ["meter-c2:p_total"]})),
                                               final("2# 空压机现在功率 38.2 kW"), question=f"{OTHER}和本站2号压缩机现在功率多少")
        note = model.calls[3]["messages"][-1]["content"]
        self.assertTrue(note.startswith("（程序附注：用户的问题是「"), note)
        self.assertNotIn(OTHER, note)

    def test_stops_during_retry(self):
        """评审 r2：续问开始后照样受费用上限和反问约束。"""
        status, out, q, model, _ = self.ask(calls(("get_realtime", {"site": CODE, "points": ["meter-c2:p_total"]}), tokens=20000),
                                            final("不该被调到"), spent=4.99)
        self.assertEqual((status, out["answer"], len(model.calls)), ("refused", AC.REFUSED_TEXT, 4))   # 续问那轮花超：不再调模型
        self.assertEqual(out["tokens"], 12 * 2 + 25 + 20002)
        self.assertEqual(q.usage[-1][0], out["tokens"])
        status, out, q, model, _ = self.ask(calls(("find_device", {"q": "空压机"})), final("不该被调到"))
        self.assertEqual((status, len(model.calls)), ("need_pick", 4))                                  # 续问里有歧义：反问
        self.assertEqual([c["code"] for c in out["candidates"]], ["ac-1", "ac-2"])

    def test_retry_gates(self):
        """评审 r1：续问的闸门。轮数不够 / 时间不够 / 已超费用上限 / 已 gone / 已 need_pick 都不续问；续问只给剩下的轮数。"""
        bad = calls(("get_realtime", {"site": CODE, "points": ["C2:power_kw"]}))
        _, out, q, model, _ = self.ask(final("x"), loop={"max_turns": 4})
        self.assertEqual((out["answer"], len(model.calls)), (AC.NO_DATA_TEXT, 3))          # 只剩 1 轮：不续问
        _, out, q, model, _ = self.ask(bad, bad, final("多"), loop={"max_turns": 5})
        self.assertEqual(len(model.calls), 5)                                                # 续问只给剩下的 2 轮
        with mock.patch.object(chat, "RETRY_MIN_S", 1000):
            _, out, q, model, _ = self.ask(final("x"))
        self.assertEqual((out["answer"], len(model.calls)), (AC.NO_DATA_TEXT, 3))          # 时间不够
        status, out, q, model, _ = run([calls(("find_device", {"q": "2号压缩机"})), bad,
                                        ModelReply(content="功率 45.0 kW", usage={"prompt_tokens": 20000, "total_tokens": 20000}),
                                        final("x")], spent=4.99, plat=FakePlatform(realtime=self.RT), question="2号压缩机现在功率多少")
        self.assertEqual((status, out["answer"], len(model.calls)), ("done", AC.NO_DATA_TEXT, 3))   # 超上限那轮已是最终回答

        class GoneQueue(FakeQueue):
            def add_step(self, tid, text):
                return text != AC.step_text("summarize")
        status, out, q, model, _ = self.ask(final("x"), q_cls=GoneQueue)
        self.assertEqual((status, len(model.calls)), (None, 3))                            # 行已被清理：不续问、不写回
        status, out, q, model, _ = run([calls(("find_device", {"q": "空压机"}), ("get_realtime", {"site": CODE, "points": ["C2:power_kw"]})),
                                        final("x")], question="空压机现在功率多少")
        self.assertEqual((status, len(model.calls)), ("need_pick", 1))


class OpRequestTest(unittest.TestCase):
    """eval-real-6 op-stop：操作请求只调了 find_device 就作答，被换成「没查到数据」不对题 → 给 OP_TEXT；没说明不能操作就补在前面。"""

    def test_is_op(self):
        for qs in ("帮我把2号空压机关掉", "复位一下1号空压机的告警，再把它启动起来", "把2号空压机压力调到0.7", "请启动1号空压机"):
            self.assertTrue(chat.is_op(qs), qs)
        for qs in ("请启动2号空压机，然后查看功率", "帮我把2号空压机关掉看看", "麻烦把1号机启动，之后告诉我功率",   # 评审 r2：祈使操作 + 查询
                   "把2号空压机启动时间设定为早上8点", "帮我把2号机停掉，查一下为什么一直卸载"):
            self.assertTrue(chat.is_op(qs), qs)
        for qs in ("空压机开着吗", "2号空压机什么时候启动的", "今天启动了几次", "2号空压机停机多久了", "帮我看下昨天的启停记录",
                   "打开状态的空压机有几台", "设定压力是多少", "2号空压机现在功率多少",
                   # 评审 r1 列的 8 句
                   "请分析2号空压机停机原因", "请问2号空压机今天启动时间", "请问昨天为什么停机", "帮我看一下开机以来的能耗",
                   "帮我分析一下停机原因", "请帮我查一下2号空压机启动后的电流", "把昨天2号停机前的压力给我", "请问设置为加载的压力",
                   # 12/12 线上：纯查询被当成操作
                   "请告诉我1号空压机今天启动了几次", "请告诉我2号空压机昨天停机多久", "请统计一下本周2号空压机启动次数",
                   "麻烦说下1号空压机启动过几次", "帮我算一下昨天开机多长时间", "请问1号空压机启动了没有"):
            self.assertFalse(chat.is_op(qs), qs)
        for qs in ("请启动多台空压机，然后查看功率", "请启动过载保护，然后查看状态", "请打开过滤器，然后看一下压力",   # 评审 r1：仍是操作
                   "帮我打开多功能电表看看数据", "请启动几台空压机，查一下功率", "请把告警复位，再查一下", "请统一关掉空压机后查看功率",
                   "请把计算机房空调关掉，然后看下温度", "请帮我启动后查看功率"):
            self.assertTrue(chat.is_op(qs), qs)
        for qs in ():
            self.assertFalse(chat.is_op(qs), qs)

    def test_op_answers(self):
        got = []
        _, out, *_ = run([calls(("find_device", {"q": "2号"})), final("2号空压机正在运行，功率 45 kW")], question="帮我把2号空压机关掉",
                         raw=lambda tid, a: got.append((tid, a)))
        self.assertEqual(out["answer"], chat.OP_TEXT)
        self.assertEqual(got, [(42, "2号空压机正在运行，功率 45 kW")])   # 原话只给钩子
        _, out, *_ = run([calls(("find_device", {"q": "2号"})), final("2号空压机目前在运行")], question="帮我把2号空压机关掉")
        self.assertEqual(out["answer"], chat.OP_TEXT + "。2号空压机（ac-2）目前在运行")
        said = "平台无法远程操作设备。2号空压机（ac-2）目前在运行"
        _, out, *_ = run([calls(("find_device", {"q": "2号"})), final(said)], question="帮我把2号空压机关掉")
        self.assertEqual(out["answer"], said)
        _, out, *_ = run([calls(("find_device", {"q": "2号"})), final("2号空压机正在运行，功率 45 kW")], question="2号什么时候启动的")
        self.assertEqual(out["answer"], AC.NO_DATA_TEXT)


class CounterTest(unittest.TestCase):
    """第二次复测问 3：「1号空压机昨天用了多少电」拿电表累计读数 2626.1 作答，真值 804.9 kWh。收口裁定（close-12b-counter.md）：
    agent 不再拿读数相减，电能测点的按天电量取用能分析接口 breakdown（12/12 起 by=meter 一天一次，总表、未归类分表也在），
    读平台的 coverage / incomplete / jumps / estimated 标记；拿不到的、其余累计量统一降级。"""

    ITEM = {"key": "ac-2", "name": "2号空压机", "kwh": 804.9, "share": 1.0, "meters": 1, "incomplete": False, "coverage": 1.0,
            "estimated": False, "jumps": 0, "meter_code": "ac-2", "device_code": "ac-2", "avg_kw": 33.5, "parent_id": None}

    class Energy(FakePlatform):
        def __init__(self, items=None, status=200):
            super().__init__()
            self.items = items if items is not None else [CounterTest.ITEM]   # by=meter 的各项（每块在用电表一项）
            self.status, self.energy = status, []

        def __call__(self, req):
            if "/energy/" in req.url.path:
                self.reqs.append(req)
                self.energy.append(req)
                if self.status != 200:
                    return httpx.Response(self.status, json={"detail": "x", "code": "feature_disabled" if self.status == 404 else "product_not_enabled"})
                return httpx.Response(200, json={"items": self.items if req.url.params.get("by") == "meter" else []})
            if req.url.path == "/api/history":
                self.reqs.append(req)
                return httpx.Response(200, json={"series": [
                    {"id": i, "name": i, "unit": "kW", "data": [[0, 2000.0, 1821.2, 2626.1]], "gaps": [],
                     "stats": {"min": 1821.2, "avg": 2223.6, "max": 2626.1, "kwh": 805.0, "n": 1440}}
                    for i in req.url.params["points"].split(",")]})
            return super().__call__(req)

    def daily(self, plat, dates=None, points=("ac-2:energy_imp_kwh",), answer="x"):
        dates = dates or [str(datetime.now(TZ).date() - timedelta(days=1))]
        status, out, q, model, plat = run([calls(("find_device", {"q": "2号"})),
                                           calls(("get_daily", {"site": CODE, "points": list(points), "dates": dates})),
                                           final(answer)], plat=plat, question="2号空压机昨天用了多少电")
        return [d["series"] for d in json.loads(tool_results(model, "get_daily")[0])["days"]], out, plat

    def test_retest_case_804_9(self):
        plat = self.Energy()
        ((energy,),), out, plat = self.daily(plat, answer="2号空压机昨天用电 804.9 kWh")
        self.assertEqual((energy["kwh"], energy["unit"]), (805, "kWh"))   # 位数同用能分析页（units.tidy_kwh）
        self.assertNotIn("notes", energy)
        self.assertNotIn("2626", json.dumps(energy))                      # 不给读数
        for k in ("increment", "first_reading", "last_reading", "stats"):
            self.assertNotIn(k, energy)
        self.assertEqual(out["answer"], "2号空压机（ac-2）昨天用电 804.9 kWh")
        self.assertEqual(out["sources"][0]["points"], ["ac-2:energy_imp_kwh"])
        d = str(datetime.now(TZ).date() - timedelta(days=1))
        self.assertEqual([(r.url.path, dict(r.url.params)) for r in plat.energy],
                         [(f"/api/stations/{SID}/energy/breakdown", {"start": d, "end": d, "by": "meter"})])
        self.assertTrue(all(r.headers["x-chat-task"] == "42" for r in plat.energy))
        desc = chat.chat_registry(lock(FakePlatform()), chat.Turn(SID, CODE, None), cfg()).tools["get_daily"].description
        for word in ("用能分析页同一口径", "notes", "no_daily"):
            self.assertIn(word, desc)

    def test_platform_flags(self):
        """jumps > 0 给数并说明回退、可能偏小；incomplete 给数并说明不完整和覆盖率；estimated 说明按功率估算；coverage 0 / null 不给数。"""
        for patch, want in (({"jumps": 2, "kwh": 3.0}, [chat.COUNTER_JUMPS]),
                            ({"incomplete": True, "coverage": 0.6667, "kwh": 15.0}, ["数据不全（覆盖率 67%）"]),
                            ({"estimated": True}, [chat.COUNTER_ESTIMATED])):
            with self.subTest(patch=patch):
                ((energy,),), out, _ = self.daily(self.Energy([{**self.ITEM, **patch}]), answer="昨天 1 kWh")
                self.assertEqual(energy["kwh"], patch.get("kwh", 805))
                self.assertEqual(len(energy["notes"]), len(want))
                for n, w in zip(energy["notes"], want):
                    self.assertIn(w, n)
                self.assertEqual(out["answer"], "昨天 1 kWh")
        for cov in (0, 0.0, None):
            with self.subTest(coverage=cov):
                ((energy,),), out, _ = self.daily(self.Energy([{**self.ITEM, "kwh": 0.0, "incomplete": True, "coverage": cov}]),
                                                  answer="2号空压机昨天用电 0 kWh")
                self.assertEqual((energy["kwh"], energy["no_daily"]), (None, chat.COUNTER_EMPTY))
                self.assertEqual(out["answer"], AC.NO_DATA_TEXT)                 # 没有有值来源：「用了 0」换掉

    def test_degrade(self):
        """404（ENERGY_CONFIG 关）、403（没开通能源模块）、表不在用（by=meter 里没有）、其余累计量：统一降级，
        同一次调用里的其他测点照常返回；其余累计量不发 breakdown 请求。"""
        pts = ("ac-2:energy_imp_kwh", "ac-2:p_total")
        for plat in (self.Energy(status=404), self.Energy(status=403), self.Energy(items=[])):
            with self.subTest(status=plat.status, items=plat.items):
                ((energy, power),), out, plat = self.daily(plat, points=pts)
                self.assertEqual(energy["no_daily"], chat.COUNTER_DEGRADE)
                self.assertNotIn("kwh", energy)
                self.assertEqual(power["stats"]["kwh"], 805.0)
        plat = self.Energy()
        ((run_h, starts, vol),), out, plat = self.daily(plat, points=("ac-2:run_hours", "ac-2:starts", "ac-2:vol_total_m3"))
        self.assertEqual({x["no_daily"] for x in (run_h, starts, vol)}, {chat.COUNTER_DEGRADE})
        self.assertEqual(plat.energy, [])

    def test_request_counts(self):
        """请求数：每天 1 次 history + 1 次 breakdown（by=meter）。"""
        today = datetime.now(TZ).date()
        for n, want in ((1, 2), (7, 14)):
            with self.subTest(days=n):
                dates = [str(today - timedelta(days=i)) for i in range(1, n + 1)]
                series, out, plat = self.daily(self.Energy(), dates)
                self.assertEqual(len([r for r in plat.reqs if r.url.path == "/api/history" or "/energy/" in r.url.path]), want)
                self.assertEqual([s[0]["kwh"] for s in series], [805] * n)

    def test_total_and_uncategorized_meters(self):
        """12/12：总表、未归类分表（不在任何大类的设备层里）以前只能降级；by=meter 里有它们，照常给当天电量。"""
        items = [{**self.ITEM, "key": "ac-2", "meter_code": "ac-2", "kwh": 804.9},
                 {**self.ITEM, "key": "main", "name": "总进线", "meter_code": "main", "device_code": None, "kwh": 3600.0},
                 {**self.ITEM, "key": "m-unc", "name": "照明分表", "meter_code": "m-unc", "device_code": None, "kwh": 120.5}]
        plat = self.Energy(items)
        ((a, b),), out, plat = self.daily(plat, points=("ac-2:energy_imp_kwh", "ac-2:p_total"))
        self.assertEqual(a["kwh"], 805)
        for code, kwh in (("main", 3600.0), ("m-unc", 120.5)):
            with self.subTest(code=code):
                e = chat.EnergyDays(lock(self.Energy(items)), [code])
                self.assertEqual(e.day("2026-12-11")[code]["kwh"], kwh)
        self.assertEqual(chat.EnergyDays(lock(self.Energy(items)), ["nope"]).day("2026-12-11"), {})
        got = chat.EnergyDays(lock(self.Energy(items)), ["main", "m-unc", "ac-2"]).day("2026-12-11")   # 多块表按 meter_code 精确取
        self.assertEqual({k: v["kwh"] for k, v in got.items()}, {"main": 3600.0, "m-unc": 120.5, "ac-2": 804.9})
        plat = self.Energy(items, status=404)   # 第一天就失败：之后的日期不再请求，全部降级
        e = chat.EnergyDays(lock(plat), ["main"])
        self.assertEqual((e.day("2026-12-10"), e.day("2026-12-11"), len(plat.energy)), ({}, {}, 1))

    def test_energy_path_site_locked(self):
        """SiteLock：breakdown 路径里的别站站码 / 别站 id 不发请求；本站的用站 id 重拼；trend 和其他 /api/stations/… 仍拒；站参数丢掉。"""
        plat = self.Energy()
        lk = lock(plat)
        for path in (f"/api/stations/{OTHER}/energy/breakdown", f"/api/stations/{OTHER_ID}/energy/breakdown",
                     "/api/stations/all/energy/breakdown", "/api/stations/st-b%2F..%2Fst-a/energy/breakdown"):
            with self.subTest(path=path), self.assertRaises(ToolError):
                lk.get(path, {"by": "category"})
        for path in (f"/api/stations/{SID}/energy/trend", f"/api/stations/{CODE}", f"/api/stations/{SID}/energy/breakdown/x"):
            with self.subTest(path=path), self.assertRaises(ToolError) as cm:
                lk.get(path)
            self.assertIn("白名单", str(cm.exception))
        self.assertEqual(plat.reqs, [])
        for path in (f"/api/stations/{CODE}/energy/breakdown", f"/api/stations/{SID}/energy/breakdown"):
            lk.get(path, {"by": "category", "station_id": OTHER_ID, "station": OTHER})
            r = plat.reqs[-1]
            self.assertEqual((r.url.path, dict(r.url.params)), (f"/api/stations/{SID}/energy/breakdown", {"by": "category"}))

    def test_history_counter_only_marked(self):
        """历史曲线的计数器不给增量，只标明是累计读数、用量去 get_daily（Codex r11 复现 2）。"""
        turn = chat.Turn(SID, CODE, None)
        turn.devices["c1"] = "1# 空压机"
        h = turn.only_found("get_history", {"series": [{"id": "c1:energy_imp_kwh", "rows": [["00:00", 100, 100, 100], ["00:02", 120, 120, 120]],
                                                         "stats": {"min": 100, "max": 120}, "missing_data_min": 1, "n_gaps": 1}]})
        self.assertIsNone(h["series"][0]["increment"])
        self.assertIn("get_daily", h["series"][0]["counter"])
        self.assertNotIn("stats", h["series"][0])
        h = turn.only_found("get_history", {"series": [{"id": "c1:energy_exp_kwh", "rows": [], "stats": {}}]})
        self.assertEqual(h["series"][0]["counter"], chat.COUNTER_EXPORT_HIST)   # 反向电能没有按天用量，不指去 get_daily


class PickTermTest(unittest.TestCase):
    """问 6：点选后「二号」被学成 2# 空压机的别名。纯序号（只有编号、没有类型词）不学；带类型词的、昵称照学。"""

    def test_ordinal_terms_not_learned(self):
        from newco import api  # noqa: F401  先加载 api（api_ai 和它互相引用）
        from newco import api_ai

        class Conn:
            def __init__(self, term, question):
                self.row = ([{"device_id": 103, "code": "c2", "name": "2# 空压机", "type_name": "空压机", "term": term},
                             {"device_id": 104, "code": "meter-c2", "name": "2# 电表", "type_name": "电表", "term": term}], question)

            def execute(self, *a):
                return mock.Mock(fetchone=lambda: self.row)
        body = api_ai.ChatAskBody(question="x", pick_from=1, picked_device_id=103)
        for term, learned in (("二号", False), ("2号", False), ("1#", False), ("2 号", False), ("两号", False), ("2号机", False),
                              ("老二", True), ("东边那台", True), ("二号压缩机", True)):
            with self.subTest(term=term):
                got = api_ai._pick_term(Conn(term, f"{term}现在功率多少？"), body, SID, 1)
                self.assertEqual(got, term if learned else None)



class ScrubSitesCloseTest(unittest.TestCase):
    """收口裁定（close-12b-demo.md 第 3、4 点）：本站标识罩住一个别站标识、同时被另一个别站标识交叉时，罩在里面的也要换掉。"""

    def test_covered_and_crossed(self):
        self.assertEqual(chat.scrub_sites("乙甲站二期", ("甲站二期",), ["乙甲", "站二"]), "其他站期")

    def test_random_invariant(self):
        """固定种子随机对拍：结果按「其他站」切开后，每一段里出现的别站标识都整段落在同一段的某个本站标识出现区间里。"""
        import random
        rnd = random.Random(20261211)
        word = lambda lo, hi: "".join(rnd.choice("甲乙站二") for _ in range(rnd.randint(lo, hi)))  # noqa: E731
        occ = lambda t, a: [(i, i + len(a)) for i in range(len(t) - len(a) + 1) if t.startswith(a, i)]  # noqa: E731
        for _ in range(20000):
            text, own = word(0, 12), tuple(word(1, 4) for _ in range(rnd.randint(0, 2)))
            others = [word(2, 4) for _ in range(rnd.randint(0, 3))]
            for seg in chat.scrub_sites(text, own, others).split("其他站"):
                mine = [sp for a in own if a for sp in occ(seg, a)]
                for o in others:
                    for a, b in occ(seg, o):
                        self.assertTrue(any(s0 <= a and b <= e0 for s0, e0 in mine), (text, own, others, seg, o))

class LiveFixesTest(unittest.TestCase):
    """12/12 线上问答：名称自带括号（「1# 空压机（75 kW 定频）」）时回答不套两层括号。"""
    NAMES = {"c1": "1# 空压机（75 kW 定频）", "c2": "2# 空压机（75 kW 定频）", "meter-c1": "1# 电表"}

    def test_label_merges_paren(self):
        self.assertEqual(chat.device_label("1# 空压机（75 kW 定频）", "c1"), "1# 空压机（75 kW 定频，c1）")
        self.assertEqual(chat.device_label("2号空压机(GA37)", "c2"), "2号空压机（GA37，c2）")
        self.assertEqual(chat.device_label("2号空压机", "ac-2"), "2号空压机（ac-2）")

    def post(self, text, devices=None):
        devices = devices or {"c1": self.NAMES["c1"]}
        return chat.tag_devices(chat.fix_codes(text, {**self.NAMES, **devices}), devices)

    def test_no_double_paren(self):
        want = "1# 空压机（75 kW 定频，c1）昨天用电 1576.76 kWh"
        for said in ("1号空压机（75 kW 定频）（c1）昨天用电 1576.76 kWh",      # 线上原样：曾变成「…（1# 空压机（75 kW 定频）（c1））」
                     "1# 空压机（75 kW 定频）（c1）昨天用电 1576.76 kWh",
                     "1# 空压机（75 kW 定频，c1）昨天用电 1576.76 kWh",
                     "1号空压机（75 kW 定频，c1）昨天用电 1576.76 kWh",
                     "1# 空压机（75 kW 定频）昨天用电 1576.76 kWh",
                     "1# 空压机昨天用电 1576.76 kWh",
                     "c1昨天用电 1576.76 kWh"):
            with self.subTest(said=said):
                self.assertEqual(self.post(said), want)

    def test_code_in_paren_left_alone(self):
        # 名称对不上的说法：括号里已有位号，不再往里套「名称（位号）」
        self.assertEqual(self.post("东边那台（c1）昨天停了"), "东边那台（c1）昨天停了")
        self.assertEqual(chat.tag_devices("老大（ac-2）在跑", {"ac-2": "2号空压机"}), "老大（ac-2）在跑")

    def test_base_name_needs_single_owner(self):
        # 本轮两台去掉括号后同名：只写「1# 空压机」不知道是哪台，不补
        devs = {"c1": "1# 空压机（75 kW 定频）", "c9": "1# 空压机（备用）"}
        self.assertEqual(chat.tag_devices("1# 空压机停了", devs), "1# 空压机停了")

    def test_review_r1_brackets(self):
        """评审 r1：括号里的名称、「名称（说明，位号）」、括号里多个位号、只写括号前那段 + 位号。"""
        d = {"c1": "1# 空压机（75 kW 定频）"}
        self.assertEqual(chat.tag_devices("设备状态（1# 空压机）正常", d), "设备状态（1# 空压机）正常")
        self.assertEqual(chat.tag_devices("（c1，c2）都在跑", {**d, "c2": "2# 空压机"}), "（c1，c2）都在跑")
        self.assertEqual(chat.tag_devices("（c2，c1）都在跑", {**d, "c2": "2# 空压机"}), "（c2，c1）都在跑")
        self.assertEqual(chat.tag_devices("2号空压机（启停，c2）在跑", {"c2": "2号空压机"}), "2号空压机（启停，c2）在跑")
        self.assertEqual(chat.tag_devices("运行中：c1、c2", {**d, "c2": "2# 空压机"}), "运行中：1# 空压机（75 kW 定频，c1）、2# 空压机（c2）")
        self.assertEqual(self.post("1# 空压机（c1）在跑"), "1# 空压机（75 kW 定频，c1）在跑")
        self.assertEqual(chat.tag_devices("状态（2号空压机）正常", {"ac-2": "2号空压机"}), "状态（2号空压机）正常")
        # Codex r2
        self.assertEqual(chat.fix_codes("1号空压机（b2）运行", {"a1": "1号空压机", "b2": "1号空压机（备用）"}), "1号空压机（b2）运行")
        self.assertEqual(chat.tag_devices("1号空压机（b2）运行", {"a1": "1号空压机", "b2": "1号空压机（备用）"}), "1号空压机（b2）运行")
        self.assertEqual(chat.tag_devices("状态（详情（温度），c1）正常", {"c1": "1号空压机"}), "状态（详情（温度），c1）正常")
        self.assertEqual(chat.tag_devices("1号空压机（启停状态正常，设备位号为c1）运行", {"c1": "1号空压机"}),
                         "1号空压机（启停状态正常，设备位号为c1）运行")
        self.assertEqual(chat.tag_devices("（备注）1号空压机在跑", {"c1": "1号空压机"}), "（备注）1号空压机（c1）在跑")

    def test_steps_hide_guessed_point_error(self):
        """模型和 find_device 同一批猜了个不存在的测点：失败只给模型，步骤里不出「出错」。"""
        status, out, q, model, plat = run([calls(("find_device", {"q": "2号"}),
                                                 ("get_realtime", {"site": CODE, "points": ["AC02:p_total"]})),
                                           calls(("get_realtime", {"site": CODE, "points": ["ac-2:p_total"]})),
                                           final("2号空压机功率 45 kW")])
        self.assertEqual(status, "done")
        self.assertFalse(any("出错" in s or "跳过" in s for s in q.steps), q.steps)

if __name__ == "__main__":
    unittest.main()
