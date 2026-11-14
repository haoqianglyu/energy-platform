"""命令行：
  python -m newco.agent ask "实验台空压机今天运行怎么样？" [--verbose] [--trace out.json]
  python -m newco.agent chat [--verbose]        # 交互模式，保留上下文；/reset 清空，/quit 退出
环境变量：DASHSCOPE_API_KEY（模型），NEWCO_API_USER / NEWCO_API_PASSWORD（平台只读账号）。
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
    return Agent(model, reg, cfg.loop, lambda: system_prompt(cfg.platform.default_site))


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
    args = ap.parse_args(argv)
    cfg = config_mod.load(args.config)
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
