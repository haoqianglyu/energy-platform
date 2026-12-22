"""「问 AI 答得更直接」：固定问法（tests/fixtures/ai-chat/direct.json）走真实的锁站 / 找设备 / 取数 / 出答案，不连库、不调真模型。

    python -m unittest tests.test_chat_direct        断言
    python -m tests.test_chat_direct                 打一张表（改前改后对照用）
"""
import importlib.util
import itertools
import json
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from newco import agent_chat as AC
from newco.agent.llm import ModelReply, ToolCall

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("chat_eval_direct", ROOT / "scripts" / "chat-eval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)
DATA = json.loads((ROOT / "tests/fixtures/ai-chat/direct.json").read_text(encoding="utf-8"))


class RuleModel:
    """假模型：找设备 → 查一个测点 → 工具给什么数就写什么数（看得出数有没有取位数）。"""

    def __init__(self, case, today):
        self.today = today
        self.c, self.day, self.ids, self.name = case, str(today - timedelta(days=case.get("day", 0))), itertools.count(), None

    def call(self, name, **args):
        return ModelReply(content=None, usage={"total_tokens": 1}, tool_calls=[
            ToolCall(id=f"r{next(self.ids)}", name=name, arguments=json.dumps(args, ensure_ascii=False))])

    def say(self, text):
        return ModelReply(content=text, usage={"total_tokens": 1})

    def query(self, site, pid):
        if self.c.get("compare"):
            return self.call("get_daily", site=site, points=[pid], dates=[str(self.today - timedelta(days=n)) for n in (1, 2)])
        if "day" in self.c:
            return self.call("get_daily", site=site, points=[pid], dates=[self.day])
        return self.call("get_realtime", site=site, points=[pid])

    def complete(self, messages, tools, *, timeout_s, tool_choice=None):
        site = DATA["worlds"][self.c["world"]]["station"]["code"]
        last = messages[-1]
        if last["role"] != "tool":
            if p := self.c.get("site_point"):
                self.name = "全站"
                return self.query(site, p)
            return self.call("find_device", q=self.c["q"])
        r = json.loads(last["content"])
        if "device" in r:
            self.name = r["device"]["name"]
            key = ":" + self.c.get("key", "p_total")
            pts = [p for p in [*r["device"]["points"], *(p for m in r.get("measured_by") or [] for p in m["points"])] if p.endswith(key)]
            return self.query(site, pts[0]) if pts else self.say(f"{self.name}在平台上没有功率测点")
        if self.c.get("compare"):   # 旧代码没有 changes：拿两天的数自己减
            a, b = (d["series"][0]["stats"]["kwh"] for d in r["days"])
            return self.say(f"{self.name}昨天比前天多 {r['changes'][0]['diff'] if 'changes' in r else round(b - a, 2)} kWh")
        if "days" in r:
            return self.say(f"{self.name}昨天用电 {r['days'][0]['series'][0]['stats']['kwh']} kWh")
        x = r["points"][0]
        return self.say(f"{self.name}现在 {x['value']} {x['unit']}")


def ask(case):
    w = DATA["worlds"][case["world"]]
    with mock.patch.object(ev, "ScriptModel", lambda _script, today: RuleModel(case, today)):
        return ev.run_case(w, {"question": case["ask"], "fake": []}, ev.fake_cfg(), real=False)


def problems(case, r) -> list[str]:
    if "need_pick" in case:
        bad = [] if (r["status"], [c["code"] for c in r["candidates"]]) == ("need_pick", case["need_pick"]) else ["候选不对"]
        want = AC.NOT_FOUND_TEXT if not case["need_pick"] else getattr(AC, "PICK_NEAR_TEXT", "—") if case.get("near") else AC.PICK_TEXT
        return bad + ([] if r["answer"] == want else ["说明不对"])
    return ([] if r["status"] == "done" else ["没有直接答"]) + [f"缺「{x}」" for x in case["done"] if x not in r["answer"]] + [
        f"多了「{x}」" for x in case.get("not", []) if x in r["answer"]]


class DirectTest(unittest.TestCase):
    def test_cases(self):
        self.assertGreaterEqual(len(DATA["cases"]), 15)
        for case in DATA["cases"]:
            with self.subTest(world=case["world"], ask=case["ask"]):
                r = ask(case)
                self.assertEqual(problems(case, r), [], (r["status"], r["answer"], [c["code"] for c in r["candidates"]]))

    def test_only_own_station(self):
        """跨站那问：发出去的请求都只带任务站。"""
        case = next(c for c in DATA["cases"] if c["kind"] == "跨站")
        r = ask(case)
        for req in r["reqs"]:
            self.assertTrue(req.url.path.startswith("/api/sites/1/") or req.url.params.get_list("station_id") == ["1"], str(req.url))


if __name__ == "__main__":
    for c in DATA["cases"]:
        res = ask(c)
        text = res["answer"].replace("\n", " ") if res["status"] == "done" else "反问：" + ("、".join(x["code"] for x in res["candidates"]) or "没找到")
        print("|".join(["对" if not problems(c, res) else "错", c["kind"], {"one": "单台站", "multi": "多台站", "mixed": "混合站"}[c["world"]], c["ask"], text]))
