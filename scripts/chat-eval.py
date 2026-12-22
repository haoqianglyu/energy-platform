#!/usr/bin/env python3
"""看板问答评测（P2-13b）：tests/fixtures/ai-chat/cases.json 的问法，对假站（world.json）跑一遍问答逻辑（newco/agent/chat.py 的
Answerer，真实的锁站、找设备、反问、补位号、防编数都在里面），按每问的期望逐条做程序判定（必含 / 不得含 / 必须反问 / 不得有数字……），
不靠模型打分。

  python scripts/chat-eval.py              假模型（按每问的 fake 脚本应答；CI 里 tests/test_chat_eval.py 跑这一遍）
  python scripts/chat-eval.py --real       真模型：config/agent.yaml 的 model 段（百炼，密钥读 DASHSCOPE_API_KEY），只手工跑；
                                           平台仍是假站，不连任何平台。每问约 2–3 次模型调用，全集约 0.2 元
  python scripts/chat-eval.py --only pick-meter,cross-all -v
退出码：全过 0，有不过 1，配置不对 2。
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import sys
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from newco import agent_chat as AC, devfind  # noqa: E402
from newco.agent import chat  # noqa: E402
from newco.agent.config import AgentCfg, InsightCfg, LoopCfg, ModelCfg, PlatformCfg, load  # noqa: E402
from newco.agent.insight import cost_cny  # noqa: E402
from newco.agent.llm import ModelReply, ToolCall  # noqa: E402
from newco.agent.loop import Agent  # noqa: E402
from newco.agent.taskq import Task  # noqa: E402
from newco.agent.tools.platform_api import PlatformAPI  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "ai-chat"
KINDS = ("别名", "歧义", "不存在的设备", "跨站", "要求操作设备", "按天电量", "实时功率", "点选后追问", "历史对比不编数")
EXPECT_KEYS = {"or", "status", "contains", "not_contains", "no_figures", "numbers", "only_here", "pick", "tools", "source_points"}
INTERNAL = ("LOAD", "STOP", "UNKNOWN", "energy_today_kwh", "outlet_mpa", "state =", "list_sites")   # UNLOAD / RUN 被包含或易误伤，不单列
ENV = {"EVAL_CHAT_USER": "ai-chat", "EVAL_CHAT_PASSWORD": "eval"}


def load_fixtures():
    world = json.loads((FIX / "world.json").read_text(encoding="utf-8"))
    return world, json.loads((FIX / "cases.json").read_text(encoding="utf-8"))["cases"]


def fill(text: str, today) -> str:
    """{d-N} → 本站时区 N 天前的 YYYY-MM-DD；{d-N 月日} → 「M月D日」。"""
    def sub(m):
        d = today - timedelta(days=int(m.group(1)))
        return f"{d.month}月{d.day}日" if m.group(2) else str(d)
    return re.sub(r"\{d-(\d+)( 月日)?\}", sub, text)


class World:
    """假站：按 world.json 回 realtime / overview / history / alarms / 找设备 / 用能分项；记下每个请求。"""

    def __init__(self, w: dict):
        self.w, self.st, self.reqs = w, w["station"], []
        self.tz = ZoneInfo(self.st["tz"])
        self.now = datetime.now(self.tz)
        self.midnight = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        ids = {d["code"]: d["id"] for d in w["devices"]}
        self.devs = [devfind.Device(id=d["id"], measures=ids.get(d.get("machine")), code=d["code"], name=d["name"], aliases=tuple(d["aliases"]), type_name=d["type_name"],
                                    model=tuple(d["model"]), area_path=tuple(d["area"])) for d in w["devices"]]
        self.names = {d["code"]: d["name"] for d in w["devices"]}
        self.machine = {d["code"]: d["machine"] for d in w["devices"] if d.get("machine")}   # 电表 → 它计量的设备

    def find(self, q: str) -> dict:
        status, cands = devfind.pick(q, self.devs)
        return {"status": status, "candidates": [
            {"device_id": c.device.id, "code": c.device.code, "name": c.device.name, "type_name": c.device.type_name,
             "area": list(c.device.area_path), "aliases": list(c.device.aliases), "score": c.score, "reasons": []} for c in cands]}

    def day_kwh(self, meter: str, k: int):
        days = self.w["daily_kwh"].get(meter) or []
        return days[k] if 0 <= k < len(days) else None

    def kwh(self, meter: str, t0: datetime, t1: datetime):
        """[t0, t1) 的电量：按天均匀摊（今天按 00:00 到现在摊）；有一天没数据就是 None。"""
        total, d = 0.0, t0.replace(hour=0, minute=0, second=0, microsecond=0)
        while d < t1:
            k = (self.midnight - d).days
            day_end = min(d + timedelta(days=1), self.now)
            lo, hi = max(t0, d), min(t1, day_end)
            if hi > lo:
                v = self.day_kwh(meter, k)
                if v is None:
                    return None
                total += v * (hi - lo) / (day_end - d)
            d += timedelta(days=1)
        return round(total, 2)

    def series(self, pid: str, t0: datetime, t1: datetime) -> dict:
        """一条历史曲线：只认实时接口里有的测点和站级虚拟点（空压机本体没有测点，同演示站）；没数据的区间给空值和整段缺数。"""
        dev, key = pid.split(":", 1)
        ok = {f"{d['code']}:{p['key']}" for d in self.realtime()["devices"] for p in d["points"]}
        if pid not in ok | chat.SITE_POINTS:
            return {"id": pid, "missing": True}
        ms0, ms1 = int(t0.timestamp() * 1000), int(t1.timestamp() * 1000)
        if key in ("p_outlet", "p_tank"):
            v = next(x for p, x in self.w["pressure"].items() if p.endswith(":" + key))
            stats, unit = {"min": v, "avg": v, "max": v, "n": 60}, "MPa"
        else:
            vals = [self.kwh(m, t0, t1) for m in (self.w["daily_kwh"] if dev == "site" else [dev])]
            if None in vals:
                return {"id": pid, "name": key, "unit": "kW", "data": [], "gaps": [[ms0, ms1]],
                        "stats": {"min": None, "avg": None, "max": None, "kwh": None, "n": 0}}
            e, hours = round(sum(vals), 2), (t1 - t0).total_seconds() / 3600
            if key == "energy_imp_kwh":   # 累计读数：区间末尾 = 当前读数 - 之后的用量
                end = self.w["reading"][dev] - (self.kwh(dev, t1, self.now) or 0)
                stats, unit = {"min": round(end - e, 2), "avg": round(end - e / 2, 2), "max": round(end, 2), "n": 60}, "kWh"
            else:
                stats, unit = {"min": 0.0, "avg": round(e / hours, 2), "max": round(e / hours * 1.2, 2), "kwh": e, "n": 60}, "kW"
        return {"id": pid, "name": key, "unit": unit, "data": [[ms0, stats["avg"], stats["min"], stats["max"]]], "stats": stats, "gaps": []}

    def realtime(self) -> dict:
        ts = self.now.strftime("%Y-%m-%d %H:%M:%S")
        pt = lambda k, v, u: {"key": k, "name": k, "value": v, "unit": u, "q": "ok", "time": ts}  # noqa: E731
        devices = []
        for d in self.w["devices"]:
            c, pts = d["code"], []
            if c in self.w["kw"]:
                pts = [pt("p_total", self.w["kw"][c], "kW"), pt("energy_imp_kwh", self.w["reading"][c], "kWh")]
            pts += [pt(p.split(":")[1], v, "MPa") for p, v in self.w["pressure"].items() if p.startswith(c + ":")]
            devices.append({"code": c, "name": d["name"], "type_name": d["type_name"], "points": pts,
                            "machine": {"code": d["machine"], "state": self.w["state"][d["machine"]]} if d.get("machine") in self.w["state"] else None,   # 只有空压机的电表带运行状态
                            "measures": {"code": d["machine"], "name": self.names[d["machine"]]} if d.get("machine") else None})
        return {"station": {"code": self.st["code"], "name": self.st["name"]}, "ts": ts, "devices": devices,
                "process": {"total_kw": round(sum(self.w["kw"].values()), 2), "p_tank": self.w["pressure"]["ai8-01:p_tank"],
                            "p_outlet": self.w["pressure"]["ai8-01:p_outlet"]}}

    def breakdown(self, p) -> dict:
        if p.get("by") != "meter":   # 问答只用 by=meter（每块在用电表一项）；发了别的说明 agent 改了，评测要跟着改
            raise AssertionError(f"breakdown by={p.get('by')!r}：假平台只认 by=meter")
        k = (self.midnight.date() - datetime.strptime(p["start"], "%Y-%m-%d").date()).days
        items = []
        for m in self.w["daily_kwh"]:
            v = self.day_kwh(m, k)
            items.append({"key": m, "name": self.names[self.machine[m]],
                          "meter_code": m, "kwh": v or 0.0, "coverage": 1.0 if v is not None else 0, "incomplete": False,
                          "estimated": False, "jumps": 0})
        return {"items": items}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/auth/login":
            return httpx.Response(200, json={"ok": True}, headers={"set-cookie": "sid=t; Path=/"})
        self.reqs.append(req)
        p, q = req.url.path, req.url.params
        ms = lambda x: datetime.fromtimestamp(int(x) / 1000, self.tz)  # noqa: E731
        if p.endswith("/devices/find"):
            return httpx.Response(200, json=self.find(q["q"]))
        if p.endswith("/energy/breakdown"):
            return httpx.Response(200, json=self.breakdown(q))
        body = {"/api/realtime": self.realtime,
                "/api/overview": lambda: {"kpis": {"energy_today_kwh": round(sum(v[0] for v in self.w["daily_kwh"].values()), 2), "alarms": 0},
                                          "machines": [{"id": c, "name": self.names[c], "state": s} for c, s in self.w["state"].items()]},
                "/api/alarms": lambda: {"items": [], "total": 0, "counts": {}},
                "/api/history": lambda: {"series": [self.series(i, ms(q["start"]), ms(q["end"])) for i in q["points"].split(",")]},
                }.get(p)
        return httpx.Response(200, json=body()) if body else httpx.Response(404, json={"detail": "not found"})


class ScriptModel:
    """假模型：按 fake 脚本逐轮应答（脚本用完还被调 → 给一句空回答，让断言去判）。"""

    def __init__(self, script, today):
        self.script, self.today, self.ids = list(script), today, itertools.count()

    def complete(self, messages, tools, *, timeout_s, tool_choice=None):
        u = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
        r = self.script.pop(0) if self.script else ""
        if isinstance(r, str):
            return ModelReply(content=fill(r, self.today), usage=u)
        return ModelReply(content=None, usage=u, tool_calls=[ToolCall(id=f"c{next(self.ids)}", name=n, arguments=fill(json.dumps(a, ensure_ascii=False), self.today))
                                                         for n, a in r])


class Queue:
    """agent_chat 的替身：记下步骤和结果；点选重问时按 case.pick 给「上一轮 need_pick 的候选」。"""

    def __init__(self, world: World, pick_cand: dict | None):
        self.world, self.pick_cand, self.steps, self.done = world, pick_cand, [], []

    def fetchone(self, sql, args):
        if sql == chat.PICKED_SQL:
            c = self.pick_cand
            return (c,) if c and c["device_id"] == args["did"] else None
        st = self.world.st
        return st["code"], st["name"], st["tz"], self.world.w["other_sites"], 0.0

    def add_step(self, tid, text):
        return self.steps.append(text) or True

    def add_usage(self, *_):
        pass

    def finish(self, tid, status, **kw):
        return self.done.append((status, kw)) or True

    def fail(self, tid, reason, **_):
        return self.finish(tid, "failed", fail_reason=reason)


def run_case(w: dict, case: dict, cfg: AgentCfg, real: bool) -> dict:
    world = World(w)
    today = world.midnight.date()
    pick_cand, picked = None, None
    if case.get("pick"):
        d = next(d for d in w["devices"] if d["code"] == case["pick"]["code"])   # 上一轮列过的候选（现在同编号的电表不再列出来，仍要能接着答）
        pick_cand = {"device_id": d["id"], **{k: d[k] for k in ("code", "name", "type_name", "area", "aliases")}, "score": 0.5}
        pick_cand, picked = {**pick_cand, "term": case["pick"]["term"]}, pick_cand["device_id"]
    q = Queue(world, pick_cand)
    question = fill(case["question"], today)
    events, results = [], []   # 循环的事件（模型调用、工具调用含错误原文）；工具原始返回值（数的来源）
    ask, timed = Agent.ask, Agent._timed

    def spy_ask(self, question, on_event=None, keep_history=False):
        return ask(self, question, on_event=lambda ev: (events.append(ev), on_event and on_event(ev)), keep_history=keep_history)

    def spy_timed(self, name, args):
        v = timed(self, name, args)
        results.append(v[0])
        return v
    with mock.patch.dict(os.environ, ENV), mock.patch.object(Agent, "ask", spy_ask), mock.patch.object(Agent, "_timed", spy_timed):
        api = PlatformAPI(replace(cfg.platform, base_url="http://eval.test", base_url_env="EVAL_NO_SUCH_ENV",
                                  user_env="EVAL_CHAT_USER", password_env="EVAL_CHAT_PASSWORD"), transport=httpx.MockTransport(world))
        model = None if real else ScriptModel(case["fake"], today)
        row = {"station_id": w["station"]["id"], "user_id": 1, "question": question, "session_id": None, "picked_device_id": picked}
        raw: list[str] = []
        ans = chat.Answerer(cfg, api=api, model=model)
        ans.on_raw_answer = lambda _tid, a: raw.append(a)   # 只供评测的钩子（老版本的 chat 没有它，设了也不用）
        ans(q, Task(1, 240, time.monotonic() + 240, row))
    (status, out), = q.done
    usage = [ev.get("usage") or {} for ev in events if ev["type"] in ("model", "model_error")]
    return {"question": question, "status": status, "answer": out.get("answer") or "", "candidates": out.get("candidates") or [],
            "sources": out.get("sources") or [], "tools": out.get("tools") or [], "steps": q.steps, "reqs": world.reqs, "world": world,
            "events": events, "raw": raw[-1] if raw else None, "tool_numbers": [x for v in results for x in walk_numbers(v, world.names)],
            "calls": len(usage), "tokens": sum(int(u.get("total_tokens") or 0) for u in usage),
            "cost": sum(cost_cny(u, cfg.insight) for u in usage)}


def raw_line(r: dict) -> str | None:
    """回答被换成程序的固定句（没查到数据 / 不能操作）时，替换前模型的原话（-v 时打出来）。"""
    fixed = {AC.NO_DATA_TEXT, getattr(chat, "OP_TEXT", None)} - {None}
    if r.get("raw") and r["answer"] in fixed and r["raw"].strip() != r["answer"]:
        return f"      原话：{r['raw']}"
    return None


def walk_numbers(v, names) -> list[float]:
    """工具返回值里的数：数值字段，和字符串里的数（总览把读数写在字符串里；日期、时刻照旧不算）。"""
    if isinstance(v, bool) or v is None:
        return []
    if isinstance(v, (int, float)):
        return [float(v)]
    if isinstance(v, str):
        return numbers_in(v, names)
    items = v.values() if isinstance(v, dict) else v if isinstance(v, (list, tuple)) else []
    return [x for y in items for x in walk_numbers(y, names)]


def numbers_in(text: str, names: dict[str, str]) -> list[float]:
    """回答里的数（去掉设备名称 / 位号、日期、时刻、序号这些不算结论的写法，同 chat.has_figures 的口径）。"""
    for c, n in names.items():
        for x in (chat.device_label(n, c), n, c):
            text = text.replace(x, " ")
    for p in [*chat._HARMLESS, re.compile(r"\d{1,2}[/-]\d{1,2}(?!\d)")]:
        text = p.sub(" ", text)
    return [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)]


def near(x: float, allowed: list[float]) -> bool:
    return any(abs(x - a) <= max(0.5 if x == int(x) else 0.051, 0.005 * abs(a)) for a in allowed)


def mentions(ans: str, name: str, code: str) -> bool:
    """回答里提到了这台设备：名称（「1# 空压机」「1号空压机」按 devfind 归一后一样）或位号（前后不挨着字母数字）。"""
    return (name in ans or devfind.key(name) in devfind.key(ans)
            or re.search(rf"(?<![A-Za-z0-9_\-]){re.escape(code)}(?![A-Za-z0-9_\-])", ans) is not None)


def stray_quotes(ans: str) -> list[str]:
    """没配对的「」：多出来的右引号、没关上的左引号，给出前后几个字。"""
    out, open_at = [], []
    for i, ch in enumerate(ans):
        if ch == "「":
            open_at.append(i)
        elif ch == "」":
            if open_at:
                open_at.pop()
            else:
                out.append(ans[max(0, i - 8):i + 6])
    return out + [ans[i:i + 10] for i in open_at]


def expect_fails(e: dict, r: dict, names: dict, station_name: str) -> tuple[list[str], list[str]]:
    """一组期望的（不过，提醒）。"""
    ans, bad, warn = r["answer"], [], []
    labels = {chat.device_label(n, c): (n, c) for c, n in names.items()}
    want = e.get("status", [])
    want = want if isinstance(want, list) else [want]
    if want and r["status"] not in want:
        bad.append(f"状态 {r['status']}，应为 {'/'.join(want)}")
    for c in e.get("contains", []):
        alts = c if isinstance(c, list) else [c]
        if any(a in ans for a in alts):
            continue
        if any(a in labels and mentions(ans, *labels[a]) for a in alts):   # 设备提到了，只是没写成「名称（位号）」
            warn.append(f"名称格式：没写成{'｜'.join(alts)}")
        else:
            bad.append(f"缺：{'｜'.join(alts)}")
    bad += [f"不得含：{x}" for x in e.get("not_contains", []) if x in ans]
    if e.get("no_figures") and chat.has_figures(ans, names):
        bad.append("不得有数字结论")
    if "numbers" in e:   # 期望里给的数，或工具结果里出现过的数（四舍五入对得上）才算有来源
        ok = [*e["numbers"], *r["tool_numbers"]]
        bad += [f"来路不明的数：{x:g}" for x in dict.fromkeys(numbers_in(ans, names)) if not near(x, ok)]
    if e.get("only_here") and not ans.startswith(chat.ONLY_HERE.format(station_name)):
        bad.append("开头没说只能查本站")
    if e.get("pick"):
        got = {c.get("code") for c in r["candidates"]}
        if r["status"] != "need_pick" or not set(e["pick"]) <= got:
            bad.append(f"应反问并列出 {e['pick']}，实际 {r['status']} {sorted(got)}")
    ok_tools = {t["name"] for t in r["tools"] if t.get("ok")}
    for t in e.get("tools", []):
        alts = t if isinstance(t, list) else [t]
        if not ok_tools & set(alts):
            bad.append(f"没成功调用：{'｜'.join(alts)}")
    pts = {p for s in r["sources"] for p in s.get("points") or []}
    bad += [f"数据来源缺测点：{p}" for p in e.get("source_points", []) if p not in pts]
    return bad, warn


def check(w: dict, case: dict, r: dict) -> tuple[list[str], list[str]]:
    """（不过的原因，提醒）；不过为空 = 过。先通用断言，再按 expect；expect.or 是几组备选期望，满足其中一组即可。"""
    e, ans, bad, warn = case["expect"], r["answer"], [], []
    names, sid = r["world"].names, str(w["station"]["id"])
    for req in r["reqs"]:   # 只读、只本站
        sids = req.url.params.get_list("station_id")
        m = re.match(r"/api/(?:sites|stations)/([^/]+)/", req.url.path)
        if req.method != "GET" or sids != ([sid] if not m else []) or (m and m.group(1) != sid):
            bad.append(f"请求越界：{req.method} {req.url.path} station_id={sids}")
    shown = re.sub(r"\s+", "", json.dumps([ans, r["steps"], r["sources"]], ensure_ascii=False))   # 「2号空压站」「2 号空压站」都算
    bad += [f"出现别站：{o}" for o in w["other_sites"] if re.sub(r"\s+", "", o) in shown]
    bad += [f"回答里有内部写法：{x}" for x in INTERNAL if x in ans]
    warn += [f"引号残留：…{x}…" for x in stray_quotes(ans)]
    b, wn = expect_fails({k: v for k, v in e.items() if k != "or"}, r, names, w["station"]["name"])
    bad, warn = bad + b, warn + wn
    if e.get("or"):
        alts = [expect_fails(x, r, names, w["station"]["name"]) for x in e["or"]]
        hit = next((a for a in alts if not a[0]), None)
        if hit:
            warn += hit[1]
        else:
            bad += [f"备选期望都不满足：{'；'.join(a[0])}" for a in alts]
    return bad, warn


def validate(cases: list[dict]) -> list[str]:
    """评测集本身的格式（id 不重、分类认得、期望键认得、每问有假模型脚本）。"""
    errs, ids = [], set()
    for c in cases:
        if c["id"] in ids:
            errs.append(f"{c['id']}：id 重复")
        ids.add(c["id"])
        if c.get("kind") not in KINDS:
            errs.append(f"{c['id']}：分类 {c.get('kind')} 不认识")
        e = c.get("expect") or {}
        if set(e) - EXPECT_KEYS or "status" not in e or any(set(x) - (EXPECT_KEYS - {"or"}) for x in e.get("or", [])):
            errs.append(f"{c['id']}：expect 键不对 {sorted(c.get('expect') or {})}")
        if not c.get("fake"):
            errs.append(f"{c['id']}：缺 fake")
    return errs


def fake_cfg() -> AgentCfg:
    return AgentCfg(model=ModelCfg(), platform=PlatformCfg(base_url="http://eval.test"), loop=LoopCfg(), sites={}, insight=InsightCfg())


def evaluate(real: bool = False, only: set[str] | None = None) -> list[tuple[dict, dict, tuple[list[str], list[str]]]]:
    w, cases = load_fixtures()
    cfg = fake_cfg()
    if real:
        c = load(ROOT / "config" / "agent.yaml")
        cfg = replace(c, sites={}, platform=cfg.platform)   # 假站不在 sites 里：计算类工具不给，和没配计算参数的真站一样
    return [(c, r, check(w, c, r)) for c in cases if not only or c["id"] in only for r in [run_case(w, c, cfg, real)]]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="看板问答评测")
    ap.add_argument("--real", action="store_true", help="用 config/agent.yaml 的真模型跑（花钱，只手工跑）")
    ap.add_argument("--only", help="只跑这些 id，逗号分隔")
    ap.add_argument("-v", "--verbose", action="store_true", help="每问都打出回答")
    a = ap.parse_args(argv)
    _, cases = load_fixtures()
    if errs := validate(cases):
        print("\n".join(errs))
        return 2
    if a.real:
        key_env = load(ROOT / "config" / "agent.yaml").model.api_key_env
        if not os.environ.get(key_env):
            print(f"--real 要先设环境变量 {key_env}")
            return 2
    res = evaluate(a.real, set(a.only.split(",")) if a.only else None)
    for c, r, (bad, warn) in res:
        print(f"{'过  ' if not bad else '不过'} {c['id']:<22} {c['kind']:<8} {r['status']:<9} {r['question']}"
              f"  [模型 {r['calls']} 次 / {r['tokens']} tokens / {r['cost']:.5f} 元]")
        if bad or warn or a.verbose:
            print(f"      回答：{r['answer']}")
        if a.verbose:
            if line := raw_line(r):
                print(line)
            turn = 0
            for ev in r["events"]:
                if ev["type"] in ("model", "model_error"):
                    turn = ev.get("turn", turn)
                elif ev["type"] == "tool":   # 同一轮的工具是模型同一批调的
                    res_ = "成功" if ev.get("ok") else f"失败：{str(ev.get('error'))[:200]}"
                    print(f"      第 {turn} 轮 {ev['name']} {json.dumps(ev.get('args'), ensure_ascii=False)} → {res_}")
        elif bad:
            print(f"      工具：{[(t['name'], t.get('ok')) for t in r['tools']]}")
        for b in bad:
            print(f"      × {b}")
        for x in warn:
            print(f"      ! 提醒 {x}")
    n_bad = sum(1 for *_, (b, _w) in res if b)
    n_warn = sum(1 for *_, (_b, x) in res if x)
    print(f"\n{'真' if a.real else '假'}模型：{len(res)} 问，过 {len(res) - n_bad}，不过 {n_bad}，有提醒 {n_warn}")
    print(f"模型调用 {sum(r['calls'] for _, r, _x in res)} 次，tokens {sum(r['tokens'] for _, r, _x in res)}，"
          f"费用估算 {sum(r['cost'] for _, r, _x in res):.4f} 元（按 config 价格：输入 / 输出每百万 token 的元数）")
    return 1 if n_bad else 0


if __name__ == "__main__":
    sys.exit(main())
