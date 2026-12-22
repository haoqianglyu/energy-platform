"""核心循环：模型返回 tool_calls → 校验参数 → 执行（单工具超时）→ 结果回填 → 直到模型给出最终回答。

护栏：
- 最大轮数（最后一轮强制 tool_choice=none，要求只基于已拿到的数据作答）
- 单工具超时、整体超时（剩余时间同时约束模型请求超时）
- 工具出错 / 参数 JSON 坏 / 参数不符合 schema / 未知工具 → 把错误信息作为工具结果回给模型，不崩
- 同一轮对话里完全相同的调用（同名同参）直接复用结果，防止模型原地打转
- 单个工具结果超长截断；对话总长超限时把较早的工具结果替换成占位（保留最近 N 个原文），再不够就丢最早的历史问答
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
from dataclasses import dataclass, field
from typing import Callable

from .llm import ChatModel, ModelError
from .tools.base import Registry, ToolError

FINAL_NOTE = ("【系统】工具调用轮数已用完。请不要再调用工具，只基于上面已经拿到的工具结果给出最终回答；"
              "没查到的内容明确写「未查到」，不要估计或编造数字。")
TRUNC_MARK = "[较早的工具结果已截断以控制上下文长度"
NO_TOOL_NOTE = ("【系统】你还没有调用任何工具，回答里的数字没有来源，不能作为最终回答。"
                "请先调用工具查询（例如 get_site_overview / analyze_compressor_runs / estimate_leak / get_alarms），再基于工具结果回答。")
NO_DATA_ANSWER = "未能查询到数据：模型没有调用任何查询工具，为避免给出没有依据的数字，本次不作答，请重试或换个问法。"
LENGTH_NOTE = "【系统】上一条输出超过长度上限被截断，工具调用没有执行。请一次少调几个工具、参数写短一些重新调用。"
FAKE_CITE_NOTE = "【系统】你的回答引用了本轮没有调用过的工具：{names}。请真正调用这些工具拿到数据后再回答，或删掉没有来源的内容。"


@dataclass
class RunResult:
    answer: str
    stop: str                       # final | max_turns | length | no_tool | timeout | model_error | halt
    events: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=lambda: {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
    elapsed_s: float = 0.0
    model_calls: int = 0
    tool_calls: int = 0


def _parse_args(raw: str):
    """模型给的参数字符串 → dict。空串当 {}；千问偶尔把 JSON 再包一层字符串，解一次。"""
    s = (raw or "").strip()
    if not s:
        return {}
    v = json.loads(s)
    if isinstance(v, str):
        v = json.loads(v)
    return v


CODE_ONLY = ("rule_id",)   # 工具结果里只给程序用的字段（巡检按它判断告警对象是不是网关），不给模型看，也不占问答的篇幅


def _for_model(v):
    """去掉列表条目里只给程序用的字段。"""
    if isinstance(v, dict) and isinstance(v.get("items"), list):
        return {**v, "items": [{k: x for k, x in it.items() if k not in CODE_ONLY} if isinstance(it, dict) else it for it in v["items"]]}
    return v


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _msg_chars(m: dict) -> int:
    n = len(m.get("content") or "")
    for tc in m.get("tool_calls") or []:
        n += len(tc["function"]["arguments"]) + len(tc["function"]["name"])
    return n


class Agent:
    def __init__(self, model: ChatModel, registry: Registry, loop_cfg, system_prompt: str | Callable[[], str],
                 clock: Callable[[], float] = time.monotonic, halt: Callable[[], bool] | None = None):
        self.model, self.reg, self.cfg = model, registry, loop_cfg
        self.halt = halt                    # 每轮调模型前问一次：真 → 停（stop = halt；看板问答的反问 / 超费用用）
        self.system_prompt = system_prompt
        self.clock = clock
        self.history: list[dict] = []       # 交互模式：之前几问的 user / assistant / tool 消息
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-tool")

    # ------------------------------------------------------------------ 主入口
    def ask(self, question: str, on_event: Callable[[dict], None] | None = None, keep_history: bool = False) -> RunResult:
        t0 = self.clock()
        deadline = t0 + self.cfg.total_timeout_s
        sp = self.system_prompt() if callable(self.system_prompt) else self.system_prompt
        msgs: list[dict] = [{"role": "system", "content": sp}, *self.history, {"role": "user", "content": question}]
        n_fixed = 1   # system
        res = RunResult(answer="", stop="final")
        cache: dict[str, str] = {}
        tools = self.reg.specs()
        nudges = 0

        def emit(ev: dict):
            res.events.append(ev)
            if on_event:
                on_event(ev)

        for turn in range(1, self.cfg.max_turns + 1):
            if self.halt is not None and self.halt():
                res.stop = "halt"
                break
            remaining = deadline - self.clock()
            if remaining < 3:
                res.stop = "timeout"
                res.answer = self._timeout_answer(res)
                emit({"type": "timeout", "turn": turn, "elapsed_s": round(self.clock() - t0, 1)})
                break
            last = turn == self.cfg.max_turns
            if last:
                msgs.append({"role": "user", "content": FINAL_NOTE})
            self._truncate(msgs, n_fixed, emit)
            tm = self.clock()
            try:
                # 第 1 轮强制调工具（千问常先编数字再被打回，白等 10 s+）；cfg.first_turn_tool_choice = None 关闭
                choice = "none" if last else (self.cfg.first_turn_tool_choice if turn == 1 else None)
                reply = self.model.complete(msgs, tools, timeout_s=remaining, tool_choice=choice)
            except ModelError as e:
                res.stop = "model_error"
                res.answer = f"模型调用失败，未能完成分析：{e}"
                emit({"type": "model_error", "turn": turn, "error": str(e), "ms": round((self.clock() - tm) * 1000)})
                break
            res.model_calls += 1
            for k in res.usage:
                res.usage[k] += int(reply.usage.get(k) or 0)
            emit({"type": "model", "turn": turn, "ms": round((self.clock() - tm) * 1000), "usage": reply.usage,
                  "finish_reason": reply.finish_reason, "tool_calls": [c.name for c in reply.tool_calls],
                  "content": reply.content if reply.tool_calls else None})
            if reply.finish_reason == "length":
                # 输出被 max_tokens 截断：工具参数可能残缺，不执行；回答照给但标明不完整
                emit({"type": "length", "turn": turn, "had_tool_calls": bool(reply.tool_calls)})
                if reply.tool_calls and not last:
                    msgs += [{"role": "assistant", "content": reply.content or ""}, {"role": "user", "content": LENGTH_NOTE}]
                    continue
                res.answer = ((reply.content or "").strip() + "\n\n（回答超出长度上限被截断，内容不完整）").strip()
                res.stop = "length"
                msgs.append({"role": "assistant", "content": res.answer})
                break
            if not reply.tool_calls and not last and nudges < 1:
                # 千问常见失败：不调工具直接编数字，还在回答里写「（get_xxx）」假装查过。打回一次。
                called = {e["name"] for e in res.events if e.get("type") == "tool"}
                cited = {n for n in self.reg.tools if n in (reply.content or "")} - called
                note = NO_TOOL_NOTE if not called and self.cfg.require_tool else (FAKE_CITE_NOTE.format(names="、".join(sorted(cited))) if cited else None)
                if note:
                    nudges += 1
                    emit({"type": "nudge", "turn": turn, "reason": "no_tool" if not called else "fake_citation",
                          "draft": (reply.content or "")[:300]})
                    msgs += [{"role": "assistant", "content": reply.content or ""}, {"role": "user", "content": note}]
                    continue
            if not reply.tool_calls and not last and nudges >= 1 and not any(e.get("type") == "tool" for e in res.events):
                # 打回后还是一个工具都不调：不输出没有来源的草稿
                res.answer = NO_DATA_ANSWER
                res.stop = "no_tool"
                emit({"type": "no_tool_refused", "turn": turn, "draft": (reply.content or "")[:300]})
                msgs.append({"role": "assistant", "content": res.answer})
                break
            if not reply.tool_calls or last:
                res.answer = (reply.content or "").strip() or "（模型没有给出回答）"
                res.stop = "max_turns" if last else "final"
                msgs.append({"role": "assistant", "content": res.answer})
                break
            msgs.append({"role": "assistant", "content": reply.content or "",
                         "tool_calls": [{"id": c.id, "type": "function",
                                         "function": {"name": c.name, "arguments": c.arguments or "{}"}}
                                        for c in reply.tool_calls]})
            for c, content in zip(reply.tool_calls, self._run_tools(reply.tool_calls, cache, deadline, emit)):
                msgs.append({"role": "tool", "tool_call_id": c.id, "content": content})
                res.tool_calls += 1
        res.elapsed_s = round(self.clock() - t0, 2)
        if keep_history:
            # 历史只保留到本问的最终回答；去掉 FINAL_NOTE（它是给本轮的指令）
            drop = {i for i, m in enumerate(msgs) if m.get("content") in (FINAL_NOTE, NO_TOOL_NOTE, LENGTH_NOTE)
                    or (m["role"] == "user" and (m.get("content") or "").startswith("【系统】你的回答引用了"))}
            drop |= {i - 1 for i in drop if i > 0 and msgs[i - 1]["role"] == "assistant" and not msgs[i - 1].get("tool_calls")}
            self.history = [m for i, m in enumerate(msgs) if i >= n_fixed and i not in drop]
            if res.stop != "final" and (not self.history or self.history[-1].get("role") != "assistant"):
                self.history.append({"role": "assistant", "content": res.answer})
        return res

    def reset(self):
        self.history = []

    # ------------------------------------------------------------------ 工具执行
    def _run_tools(self, calls, cache: dict, deadline: float, emit) -> list[str]:
        """并发执行一批 tool_calls，按原顺序返回回填内容（字符串）。"""
        jobs = []
        for c in calls:
            try:
                args = _parse_args(c.arguments)
            except (json.JSONDecodeError, TypeError) as e:
                jobs.append((c, None, None, _dumps({"error": f"参数不是合法 JSON：{e}",
                                                    "hint": "请按工具的参数 schema 重新生成 JSON 对象"})))
                continue
            errs = self.reg.validate(c.name, args)
            if errs:
                jobs.append((c, args, None, _dumps({"error": "参数校验失败：" + "；".join(errs),
                                                    "hint": "请按工具的参数 schema 修正后重试"})))
                continue
            key = c.name + _dumps(args)
            if key in cache:
                emit({"type": "tool", "name": c.name, "args": args, "ms": 0, "ok": True, "cached": True,
                      "chars": len(cache[key])})
                jobs.append((c, args, "cached", cache[key]))
                continue
            jobs.append((c, args, self.pool.submit(self._timed, c.name, args), self.clock()))
        out = []
        for c, args, fut, ready in jobs:
            submitted = ready if isinstance(ready, float) else None
            if fut == "cached":
                out.append(ready)
                continue
            if fut is None:   # 参数错误
                emit({"type": "tool", "name": c.name, "args": args if args is not None else c.arguments, "ms": 0,
                      "ok": False, "error": json.loads(ready)["error"]})
                out.append(ready)
                continue
            # 单工具超时从提交时刻算（并发执行，排在后面的结果不能多等）
            t = submitted if submitted is not None else self.clock()
            budget = max(0.5, min(self.cfg.tool_timeout_s - (self.clock() - t), deadline - self.clock()))
            try:
                val, ms = fut.result(timeout=budget)
                content, truncated = self._clip(_dumps(_for_model(val)))
                emit({"type": "tool", "name": c.name, "args": args, "ms": ms, "ok": True, "chars": len(content),
                      "truncated": truncated})
                cache[c.name + _dumps(args)] = content
            except FutTimeout:
                fut.cancel()
                content = _dumps({"error": f"工具执行超时（>{self.cfg.tool_timeout_s:.0f} s），未拿到数据",
                                  "hint": "可缩小时间范围 / 减少测点后重试一次；仍失败就如实告诉用户查不到"})
                emit({"type": "tool", "name": c.name, "args": args, "ms": round((self.clock() - t) * 1000),
                      "ok": False, "error": "timeout"})
            except ToolError as e:
                content = _dumps({"error": str(e)})
                emit({"type": "tool", "name": c.name, "args": args, "ok": False, "error": str(e),
                      "ms": round((self.clock() - t) * 1000)})
            except Exception as e:   # noqa: BLE001 — 任何工具异常都回填给模型，不让循环崩
                content = _dumps({"error": f"工具内部错误：{type(e).__name__}: {e}"})
                emit({"type": "tool", "name": c.name, "args": args, "ok": False,
                      "error": f"{type(e).__name__}: {e}", "ms": round((self.clock() - t) * 1000)})
            out.append(content)
        return out

    def _timed(self, name, args):
        t = time.monotonic()
        v = self.reg.run(name, args)
        return v, round((time.monotonic() - t) * 1000)

    def _clip(self, s: str) -> tuple[str, bool]:
        n = self.cfg.max_tool_result_chars
        if len(s) <= n:
            return s, False
        return s[:n] + f"…[结果过长已截断：原 {len(s)} 字符，只保留前 {n}；请缩小时间范围或减少测点]", True

    # ------------------------------------------------------------------ 上下文截断
    def _truncate(self, msgs: list[dict], n_fixed: int, emit):
        limit = self.cfg.max_context_chars
        total = sum(_msg_chars(m) for m in msgs)
        if total <= limit:
            return
        before = total
        tool_idx = [i for i, m in enumerate(msgs) if m["role"] == "tool"]
        keep = set(tool_idx[-self.cfg.keep_recent_tool_results:]) if self.cfg.keep_recent_tool_results else set()
        n_cut = 0
        for i in tool_idx:
            if total <= limit:
                break
            if i in keep or msgs[i]["content"].startswith(TRUNC_MARK):
                continue
            old = msgs[i]["content"]
            new = f"{TRUNC_MARK}（原 {len(old)} 字符）。开头：{old[:160]}…如还需要请重新调用该工具]"
            msgs[i] = {**msgs[i], "content": new}
            total += len(new) - len(old)
            n_cut += 1
        # 还不够：丢最早的历史问答（交互模式），整段丢到下一个 user 消息为止；本次问题及其后的消息不丢
        while total > limit:
            users = [i for i, m in enumerate(msgs) if m["role"] == "user" and i >= n_fixed]
            q = self._current_q(msgs)
            if len(users) < 2 or users[1] > q:
                break
            dropped = msgs[users[0]:users[1]]
            del msgs[users[0]:users[1]]
            total -= sum(_msg_chars(m) for m in dropped)
            n_cut += len(dropped)
        emit({"type": "truncate", "before_chars": before, "after_chars": total, "n": n_cut})

    @staticmethod
    def _current_q(msgs: list[dict]) -> int:
        """本次问题的位置 = 最后一个不是【系统】提示的 user 消息。"""
        return max(i for i, m in enumerate(msgs) if m["role"] == "user" and not (m.get("content") or "").startswith("【系统】"))

    @staticmethod
    def _timeout_answer(res: RunResult) -> str:
        names = [e["name"] for e in res.events if e.get("type") == "tool" and e.get("ok")]
        got = "、".join(dict.fromkeys(names)) or "无"
        return f"本次分析超时，未能给出完整结论（已成功调用的工具：{got}）。请缩小问题范围后重试。"
