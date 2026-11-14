"""冒烟：真实模型 + 线上平台 API 跑一组问题，输出 Markdown 记录（问答 + 工具轨迹 + token + 耗时）。
用法（在 platform/ 下）：
  DASHSCOPE_API_KEY=$(security find-generic-password -s chitu-bailian-newco-agent-key -w) \
  NEWCO_API_USER=admin NEWCO_API_PASSWORD=… python scripts/agent-smoke.py out.md
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))   # 未安装项目时也能直接跑

from newco.agent import config
from newco.agent.cli import make_agent

QUESTIONS = [
    "实验台现在状态如何？",
    "今天空压机启停了几次，是否频繁？",
    "过去 24 小时有哪些告警？分别是什么原因？",
    "估算一下实验台的漏气情况。",
    "针对实验台给 3 条节能建议。",
]


def main(out):
    cfg = config.load()
    lines = []
    tot = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    failed = []
    for i, q in enumerate(QUESTIONS, 1):
        agent = make_agent(cfg)   # 每问独立上下文
        r = agent.ask(q)
        for k in tot:
            tot[k] += r.usage[k]
        lines += [f"### Q{i}. {q}", "", f"- 耗时 {r.elapsed_s} s；模型 {r.model_calls} 次；工具 {r.tool_calls} 次；"
                  f"tokens {r.usage['prompt_tokens']}+{r.usage['completion_tokens']}={r.usage['total_tokens']}；结束 {r.stop}",
                  "- 轨迹："]
        for e in r.events:
            if e["type"] == "model":
                u = e.get("usage") or {}
                lines.append(f"  - 模型 #{e['turn']}：{e['ms']} ms，{u.get('prompt_tokens')}+{u.get('completion_tokens')} tokens → "
                             f"{', '.join(e['tool_calls']) or '最终回答'}")
            elif e["type"] == "tool":
                st = "缓存" if e.get("cached") else ("ok" if e["ok"] else "错误：" + str(e.get("error"))[:200])
                lines.append(f"    - `{e['name']}({json.dumps(e.get('args'), ensure_ascii=False)})` {e.get('ms', 0)} ms {st}"
                             + (f"，{e.get('chars')} 字符" if e.get("ok") else ""))
            else:
                lines.append(f"  - {e['type']}：{json.dumps({k: v for k, v in e.items() if k != 'type'}, ensure_ascii=False)[:200]}")
        lines += ["", "**回答：**", "", *[("> " + x) if x else ">" for x in r.answer.splitlines()], ""]
        ok_tools = sum(1 for e in r.events if e["type"] == "tool" and e.get("ok"))
        if r.stop != "final" or ok_tools == 0:
            failed.append(f"Q{i}（stop={r.stop}，成功工具 {ok_tools} 次）")
        print(f"Q{i} done {r.elapsed_s}s {r.stop} tools_ok={ok_tools}", file=sys.stderr)
    lines.insert(0, f"合计 tokens {tot['prompt_tokens']}+{tot['completion_tokens']}={tot['total_tokens']}\n")
    if failed:
        lines.insert(1, "**失败：** " + "；".join(failed) + "\n")
    open(out, "w", encoding="utf-8").write("\n".join(lines))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
