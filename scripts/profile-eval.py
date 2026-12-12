#!/usr/bin/env python3
"""点表 AI 导入评测（P2-29b-2，规划 phase2-model-ai.md P2-29b、问题 N11）：对 tests/fixtures/profile-import/eval/ 里每份公开点表
跑 抽取（28b）→ AI 整理（29a）→ 程序检查（29b-1），和同名 .gold.json 的人工标准答案逐格比，按格子类型算准确率。

  python scripts/profile-eval.py            假模型：照标准答案应答，只验证整条流程和打分（CI 里 tests/test_profile_eval.py 跑这一遍）
  python scripts/profile-eval.py --real     真模型：config/agent.yaml 的 model 段（密钥读 api_key_env），花钱，只手工跑；--only 只跑几份

标准答案：每行一个测点 {"addr", "name", "key", "type", "scale", "unit", "rw", "fc", "order", "range"?}；值写成列表 = 几种都算对，
"*" = 这格不评，null = 原文没有、应当给空（模型写了但认不出的值不算空，只有空白的算空）。key 的口径：不在标准字典里的建议点名
（程序检查会转成 x_ 自定义点）一律按「没对上」算，等于 null。
配行和模型输出的顺序无关：先按名称配，同名的所有候选对放在一起按 地址差 → 类型是否一致 → 整行内容 排序后贪心选；剩下的标准行
再按地址配（这时 name 记错）。地址另外单独评分，整体错位时 addr 记 0。配不上的标准行每格都算错。全表地址写法（十进制 / 十六进制 /
40001）只用按名称配上的行判断，多出的行不带偏；配上的行判断不了时，每格按自己的写法解析（纯数字按十进制），报告里标出来。
格子准确率 = 对的格数 / 参评的标准行数（召回口径）；另报多出的行数和行精确率（配上的行 / 模型出的行，名称是 RESERVED / 保留 / 预留的行不算）。
比之前先用程序检查的同一套归一（地址写法、类型别名、单位大小写、倍率写法、功能码写法）。公开点表比客户现场的规整，准确率会偏乐观。退出码：跑完 0（不设及格线），配置或夹具不对 2。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from newco import profile_checks as PC, profile_extract as PE, profile_import as PI  # noqa: E402
from newco.agent import profile_organize as PO  # noqa: E402
from newco.agent.llm import ModelReply  # noqa: E402
from newco.device_types import keys  # noqa: E402

EVAL = ROOT / "tests" / "fixtures" / "profile-import" / "eval"
SCORED = ("addr", "name", "key", "type", "scale", "unit", "rw", "fc", "order", "range")
RW = {"r": "r", "ro": "r", "read": "r", "readonly": "r", "只读": "r", "读": "r", "no": "r",
      "rw": "rw", "r/w": "rw", "readwrite": "rw", "读写": "rw", "yes": "rw", "w": "w", "wo": "w", "write": "w", "只写": "w", "写": "w"}


def load_gold(only: set[str] | None = None) -> list[dict]:
    out = []
    for p in sorted(EVAL.glob("*.gold.json")):
        g = json.loads(p.read_text(encoding="utf-8"))
        if not only or p.name.removesuffix(".gold.json") in only:
            out.append({**g, "id": p.name.removesuffix(".gold.json")})
    return out


def validate(golds: list[dict]) -> list[str]:
    errs = []
    for g in golds:
        if not (EVAL / g["file"]).is_file():
            errs.append(f"{g['id']}：文件 {g['file']} 不在 eval/ 里")
        if Path(g["file"]).suffix not in PI.TYPES:
            errs.append(f"{g['id']}：{g['file']} 不是能导入的格式")
        for i, r in enumerate(g["rows"]):
            if set(r) - set(SCORED) or "addr" not in r or not isinstance(r["addr"], int) or not r.get("name"):
                errs.append(f"{g['id']} 第 {i + 1} 行：字段不对、addr 不是整数或没有 name")
        if len({r["addr"] for r in g["rows"]}) != len(g["rows"]):
            errs.append(f"{g['id']}：标准答案里有重复地址")
    return errs


# ---------- 归一：和程序检查用同一套 ----------

def _squash(v) -> str:
    return re.sub(r"[\s\-_–]", "", str(v)).lower()


RESERVED = re.compile(r"\s*(?:reserved|保留|预留|备用)[\s\d#_\-.()（）]*", re.I)   # 整个名称就是占位词（可带编号）才算保留行


def norm(field: str, v, mode=None, gold: bool = False):
    """gold=True：标准答案的值（地址是整数、直接用）；否则是模型输出，写了但认不出的返回 ("?", 原文)，不会等于 null。"""
    if v is None or isinstance(v, str) and not v.strip():
        return 1.0 if field == "scale" else None
    n = _norm(field, v, mode, gold)
    return ("?", str(v)) if n is None and not gold and field != "key" else n


def _norm(field: str, v, mode, gold: bool):
    if field == "addr":
        if gold or mode is not None:
            return v if gold else PC.resolve_addr(v, mode)[0]   # 整数和字符串地址走同一套解析（40001 写法要减偏移）
        p = PC.parse_addr(v)   # 全表写法判断不了：单格按自己的写法
        return None if not p else int(p[1]) if p[0] == "bare" else p[1]
    if field == "fc":
        return PC.parse_fc(v)
    if field == "type":
        return PC.TYPES.get(_squash(v), _squash(v))
    if field == "order":
        return PC.ORDERS.get(_squash(v).upper(), _squash(v))
    if field == "scale":
        s = PC.parse_scale(v)[0]
        return None if s is None else round(s, 9)
    if field == "unit":
        return PC.norm_unit(v) or None
    if field == "rw":
        return RW.get(_squash(v), _squash(v))
    if field == "key":
        return v if v in keys() else None   # 不在标准字典里的建议点名，程序检查会转成 x_ 自定义点，算「没对上」
    return re.sub(r"~|～|to|至|到", "~", re.sub(r"\s+", "", str(v)).lower()) if field == "range" else _squash(v)   # range 保留负号


def ok(field: str, got, want, mode) -> bool:
    alts = want if isinstance(want, list) else [want]
    return any(norm(field, got, mode) == norm(field, a, gold=True) for a in alts)


# ---------- 打分 ----------

def score(gold: dict, result: dict | None) -> dict:
    """result（None = 整理失败）→ {字段: [对, 参评], "rows": [配上, 标准], "pred": 模型出的行（不含保留行）, "extra", "issues", "addr_unsure"}。"""
    rows = (result or {}).get("rows") or []
    cells = [{f: (r["cells"].get(f) or {}).get("v") for f in SCORED} for r in rows]
    checked = PC.check_result(result, gold.get("category")) if result else {"rows": [], "issues": []}
    issues: dict[str, int] = {}
    for x in checked["issues"] + [i for r in checked["rows"] for i in r["issues"]]:
        issues[x["level"]] = issues.get(x["level"], 0) + 1
    G = gold["rows"]

    def pair(match, mode, pairs=None, used=None) -> tuple[dict, set]:
        """全局贪心：所有符合 match 的（标准行, 模型行）按 地址差 → 类型是否一致 → 整行内容 → 标准行号 排好，从头选，每行只用一次。"""
        pairs, used = dict(pairs or {}), set(used or ())

        def rank(gi, ci):
            n, g, c = norm("addr", cells[ci]["addr"], mode), G[gi], cells[ci]
            return (abs(n - g["addr"]) if isinstance(n, int) else float("inf"), "type" not in g or not ok("type", c["type"], g["type"], mode),
                    json.dumps(c, ensure_ascii=False, sort_keys=True, default=str), gi)
        for _, gi, ci in sorted((rank(gi, ci), gi, ci) for gi in range(len(G)) if gi not in pairs
                                for ci in range(len(cells)) if ci not in used and match(cells[ci], G[gi], mode)):
            if gi not in pairs and ci not in used:
                pairs[gi] = ci
                used.add(ci)
        return pairs, used

    def by_name(c, g, mode):
        return ok("name", c["name"], g["name"], mode)

    # 全表地址写法只用按名称配上的行判断（多出的行不带偏）：先按单格解析配一遍，判出写法后重配
    pairs, _ = pair(by_name, None)
    mode = PC.address_mode([rows[ci] for ci in sorted(pairs.values())])[0] if pairs else None
    pairs, used = pair(by_name, mode)
    pairs, used = pair(lambda c, g, mode: ok("addr", c["addr"], g["addr"], mode), mode, pairs, used)   # 名称对不上的按地址兜底，name 记错
    out = {f: [0, 0] for f in SCORED}
    for gi, g in enumerate(gold["rows"]):
        got = cells[pairs[gi]] if gi in pairs else None
        for f in SCORED:
            if f in g and g[f] != "*":
                out[f][1] += 1
                out[f][0] += got is not None and ok(f, got[f], g[f], mode)
    pred = [ci for ci, c in enumerate(cells) if ci in used or not RESERVED.fullmatch(str(c["name"] or ""))]
    return {**out, "rows": [len(pairs), len(gold["rows"])], "pred": len(pred), "extra": len(pred) - len(pairs), "issues": issues,
            "addr_unsure": mode is None and any(c["addr"] is not None for c in cells)}


# ---------- 假模型：照标准答案应答 ----------

class GoldModel:
    """按本片的块找到标准答案里的行（同一表格行里既有名称又有地址的文字），照答案写格子、出处指向那两块。tweak(行) 可以故意改错。"""
    name = "fake-gold"

    def __init__(self, gold: dict, tweak=None):
        self.gold, self.tweak, self.calls = gold, tweak, 0

    def complete(self, messages, tools, *, timeout_s, tool_choice=None):
        self.calls += 1
        part = messages[1]["content"].split("本片文字：", 1)[1]
        rows: dict = {}
        for m in re.finditer(r'^\[(\d+)\] ("[^"]*") (".*")$', part, re.M):
            pos, text = json.loads(m[2]), json.loads(m[3])
            rows.setdefault(re.sub(r"C\d+$", "", pos), []).append((int(m[1]), text))
        out = []
        for g in self.gold["rows"]:
            names = [str(x) for x in (g["name"] if isinstance(g["name"], list) else [g["name"]])]
            for blocks in rows.values():
                n = next((i for i, t in blocks if t in names), None)
                a = next((i for i, t in blocks if t == str(g["addr"])), None)
                if n is not None and a is not None:
                    row = {f: [None, 0, []] for f in PO.FIELDS}
                    for f in PO.FIELDS:
                        v = g.get(f)
                        v = v[0] if isinstance(v, list) else None if v == "*" else v
                        row[f] = [v, 0.95, [a if f == "addr" else n]] if v is not None else [None, 0, []]
                    out.append(self.tweak(row) if self.tweak else row)
                    break
        return ModelReply(content=json.dumps({"rows": out}, ensure_ascii=False), finish_reason="stop",
                          usage={"prompt_tokens": len(part), "completion_tokens": 100})


def run_one(gold: dict, model, ic, cap: float) -> dict:
    data = (EVAL / gold["file"]).read_bytes()
    extracted, err = PE.extract(data, PI.TYPES[Path(gold["file"]).suffix])
    out = PO.organize(extracted, gold.get("scope"), model, ic, cap) if extracted else None
    res = score(gold, out.result if out else None)
    return {**res, "error": err or (out.error if out else None), "tokens": out.tokens if out else 0, "cost": out.cost if out else 0.0}


def evaluate(golds: list[dict], real: bool = False, tweak=None, cap: float | None = None) -> list[tuple[dict, dict]]:
    from types import SimpleNamespace
    ic, model = SimpleNamespace(price_input_cny_per_m=0.8, price_output_cny_per_m=2.0), None
    if real:
        from newco.agent.config import load
        from newco.agent.llm import OpenAICompatModel
        cfg = load(ROOT / "config" / "agent.yaml")
        ic = cfg.insight
        model = OpenAICompatModel(replace(cfg.model, max_tokens=PO.MAX_OUT_TOKENS, timeout_s=PO.CALL_TIMEOUT_S, max_retries=0))
    cap = cap if cap is not None else PI.caps()["run_cap_cny"]
    return [(g, run_one(g, model or GoldModel(g, tweak), ic, cap)) for g in golds]


def pct(a: int, n: int) -> str:
    return f"{a / n:6.1%}" if n else "    — "


def table(res: list[tuple[dict, dict]]) -> str:
    head = f"{'文件':<22}{'配上/标准':>10}{'多出':>5}{'行精确率':>8}" + "".join(f"{f:>8}" for f in SCORED) + "  检查问题"
    lines, tot = [head], {f: [0, 0] for f in (*SCORED, "rows")}
    for g, r in res:
        for f in tot:
            tot[f] = [tot[f][0] + r[f][0], tot[f][1] + r[f][1]]
        iss = " ".join(f"{k}{v}" for k, v in sorted(r["issues"].items()))
        lines.append(f"{g['id']:<22}{r['rows'][0]:>5}/{r['rows'][1]:<4}{r['extra']:>5}{pct(r['rows'][0], r['pred']):>10}"
                     + "".join(f"{pct(*r[f]):>8}" for f in SCORED) + f"  {iss}" + ("  地址写法判断不了" if r["addr_unsure"] else "")
                     + (f"  失败：{r['error']}" if r["error"] else ""))
    extra, pred = sum(r["extra"] for _, r in res), sum(r["pred"] for _, r in res)
    lines.append(f"{'合计':<22}{tot['rows'][0]:>5}/{tot['rows'][1]:<4}{extra:>5}{pct(tot['rows'][0], pred):>10}"
                 + "".join(f"{pct(*tot[f]):>8}" for f in SCORED))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="点表 AI 导入评测")
    ap.add_argument("--real", action="store_true", help="用 config/agent.yaml 的真模型跑（花钱，只手工跑）")
    ap.add_argument("--only", help="只跑这些（gold 文件名去掉 .gold.json），逗号分隔")
    ap.add_argument("--cap", type=float, help="单份文件的费用上限（元），默认同导入任务")
    a = ap.parse_args(argv)
    golds = load_gold(set(a.only.split(",")) if a.only else None)
    if errs := validate(golds):
        print("\n".join(errs))
        return 2
    if a.real:
        from newco.agent.config import load
        key_env = load(ROOT / "config" / "agent.yaml").model.api_key_env
        if not os.environ.get(key_env):
            print(f"--real 要先设环境变量 {key_env}")
            return 2
    res = evaluate(golds, a.real, cap=a.cap)
    print(table(res))
    print(f"\n{'真' if a.real else '假'}模型：{len(res)} 份，tokens {sum(r['tokens'] for _, r in res)}，"
          f"费用估算 {sum(r['cost'] for _, r in res):.4f} 元；公开点表比客户现场的规整，准确率偏乐观")
    return 0


if __name__ == "__main__":
    sys.exit(main())
