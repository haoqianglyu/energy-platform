"""命令行：
  python -m newco.agent ask "实验台空压机今天运行怎么样？" [--verbose] [--trace out.json]
  python -m newco.agent chat [--verbose]        # 交互模式，保留上下文；/reset 清空，/quit 退出
  python -m newco.agent patrol --site st-lab-01 --now [--dry-run]     # 立即巡检一次（手动，记 trigger=manual）
  python -m newco.agent daily --site st-lab-01 [--date 2026-11-14] [--dry-run]   # 出某天日报（缺省昨天）
  python -m newco.agent serve                   # 调度（compose 服务 agent）：每小时 :05 巡检（insight.patrol_every_hours）、每天 07:00 日报
环境变量：DASHSCOPE_API_KEY（模型），NEWCO_API_USER / NEWCO_API_PASSWORD（平台只读账号），NEWCO_PLATFORM_URL（覆盖平台地址），
DB_USER / DB_PASSWORD（写 agent_insight，patrol / daily 不带 --dry-run 时）。
"""
from __future__ import annotations

import argparse
import json
import sys

from . import config as config_mod
from .llm import ModelError, OpenAICompatModel
from .loop import Agent, RunResult
from .prompts import system_prompt
from .tools import build_registry


def make_agent(cfg) -> Agent:
    model = OpenAICompatModel(cfg.model)
    reg = build_registry(cfg)
    return Agent(model, reg, cfg.loop, lambda: system_prompt(cfg.platform.default_site, cfg.sites))


def _short(v, n=160):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + "…"


def print_event(ev: dict):
    t = ev["type"]
    if t == "model":
        u = ev.get("usage") or {}
        calls = ", ".join(ev["tool_calls"]) or "→ 最终回答"
        print(f"  [模型 #{ev['turn']}] {ev['ms']} ms  tokens {u.get('prompt_tokens', '?')}+{u.get('completion_tokens', '?')}  {calls}",
              file=sys.stderr)
    elif t == "tool":
        st = "缓存" if ev.get("cached") else ("ok" if ev["ok"] else f"错误：{_short(ev.get('error'), 120)}")
        extra = f"  {ev.get('chars')} 字符" if ev.get("ok") else ""
        print(f"    · {ev['name']}({_short(ev.get('args'))})  {ev.get('ms', 0)} ms  {st}{extra}"
              f"{'（已截断）' if ev.get('truncated') else ''}", file=sys.stderr)
    elif t == "truncate":
        print(f"  [截断] 上下文 {ev['before_chars']} → {ev['after_chars']} 字符", file=sys.stderr)
    else:
        print(f"  [{t}] {_short({k: v for k, v in ev.items() if k != 'type'})}", file=sys.stderr)


def print_summary(r: RunResult):
    u = r.usage
    print(f"  [合计] {r.elapsed_s} s，模型 {r.model_calls} 次，工具 {r.tool_calls} 次，tokens {u['prompt_tokens']}+"
          f"{u['completion_tokens']}={u['total_tokens']}，结束：{r.stop}", file=sys.stderr)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m newco.agent", description="现场能效 agent（只读，只给建议）")
    ap.add_argument("--config", help="配置文件（默认 config/agent.yaml）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask", help="问一个问题")
    a.add_argument("question")
    a.add_argument("--verbose", "-v", action="store_true", help="打印每步工具调用、耗时、token")
    a.add_argument("--trace", help="把完整事件轨迹写到 JSON 文件")
    c = sub.add_parser("chat", help="交互模式")
    c.add_argument("--verbose", "-v", action="store_true")
    for name, hlp in (("patrol", "立即巡检一次"), ("daily", "生成某天日报")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("--site", required=True)
        p.add_argument("--dry-run", action="store_true", help="只打印结果，不写库（不需要 DB 账号）")
        if name == "patrol":
            p.add_argument("--now", action="store_true", help="立即执行（手动触发；不占调度时段）")
        else:
            p.add_argument("--date", help="YYYY-MM-DD，缺省昨天")
    sub.add_parser("serve", help="调度：每 N 小时巡检 + 每天日报")
    args = ap.parse_args(argv)
    cfg = config_mod.load(args.config)
    if args.cmd == "serve":
        from .service import main_serve
        return main_serve(cfg)
    if args.cmd in ("patrol", "daily"):
        return run_insight(cfg, args)
    try:
        agent = make_agent(cfg)
    except ModelError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    cb = print_event if args.verbose else None
    if args.cmd == "ask":
        if not args.verbose:
            print("正在查询平台数据并分析…", file=sys.stderr, flush=True)
        r = agent.ask(args.question, on_event=cb)
        print(r.answer)
        if args.verbose:
            print_summary(r)
        if args.trace:
            with open(args.trace, "w", encoding="utf-8") as f:
                json.dump({"question": args.question, "answer": r.answer, "stop": r.stop, "usage": r.usage,
                           "elapsed_s": r.elapsed_s, "events": r.events}, f, ensure_ascii=False, indent=1, default=str)
        return 0 if r.stop in ("final", "max_turns") else 1
    print("现场能效 agent（只读）。输入问题回车；/reset 清空上下文，/quit 退出。", file=sys.stderr)
    while True:
        try:
            q = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not q:
            continue
        if q in ("/quit", "/exit"):
            return 0
        if q == "/reset":
            agent.reset()
            print("（已清空）", file=sys.stderr)
            continue
        if not args.verbose:
            print("正在查询平台数据并分析…", file=sys.stderr, flush=True)
        r = agent.ask(q, on_event=cb, keep_history=True)
        print(r.answer + "\n")
        if args.verbose:
            print_summary(r)


def run_insight(cfg, args) -> int:
    """手动巡检 / 日报：结果打印成 JSON（stdout），不带 --dry-run 时写 agent_insight（trigger=manual）。"""
    import logging
    from datetime import date, timedelta

    from .service import insight_runner
    from .tools import timeutil as tu
    from .tools.platform_api import PlatformAPI

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stderr)
    if args.cmd == "patrol" and not args.now:
        print("手动巡检要加 --now（定时巡检由 serve 调度）", file=sys.stderr)
        return 2
    from .service import insight_model
    try:
        model = insight_model(cfg)
    except ModelError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    day = date.fromisoformat(args.date) if getattr(args, "date", None) else tu.now().date() - timedelta(days=1)
    if args.dry_run:
        api = PlatformAPI(cfg.platform)   # 只打印、不连库：站 id 按站码从平台的站点列表里找
        sid = next((s["id"] for s in api.get("/api/stations").get("stations", []) if s["code"] == args.site), None)
        if sid is None:
            print(f"错误：没有站码是 {args.site} 的站，或这个账号看不到", file=sys.stderr)
            return 2
        runner = insight_runner(cfg, api, sid, args.site, model)
        out = runner.patrol(args.site) if args.cmd == "patrol" else runner.daily_report(args.site, day)
        iid = None
    else:
        from .service import Service
        from .store import Store

        store = Store(cfg.insight)
        svc = Service(cfg, lambda site: insight_runner(cfg, PlatformAPI(cfg.platform), store.station(site)[0], site, model, store), store)
        iid, out = svc.patrol(args.site, "manual") if args.cmd == "patrol" else svc.daily(args.site, day, "manual")
    print(json.dumps({"id": iid, "status": out.status, "error": out.error, **out.payload}, ensure_ascii=False, indent=1,
                     default=str))
    return 0 if out.status in ("ok", "stale_data") else 1
