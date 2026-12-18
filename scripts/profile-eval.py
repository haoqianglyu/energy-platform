#!/usr/bin/env python3
"""点表 AI 导入评测（P2-29b-2，规划 phase2-model-ai.md P2-29b、问题 N11）：对 tests/fixtures/profile-import/eval/ 里每份公开点表
跑 抽取（28b）→ AI 整理（29a）→ 程序检查（29b-1），和同名 .gold.json 的人工标准答案逐格比，按格子类型算准确率。

  python scripts/profile-eval.py            假模型：照标准答案应答，只验证整条流程和打分（CI 里 tests/test_profile_eval.py 跑这一遍）
  python scripts/profile-eval.py --real     真模型：config/agent.yaml 的 model 段（密钥读 api_key_env），花钱，只手工跑；--only 只跑几份

厂家版权文件不进仓库，只提交标准答案（gold 里 "local": true，带 sha256）：按 SOURCES.md 的地址下载，按 "file" 的名字放进
tests/fixtures/profile-import/local/（已 gitignore，--local-dir 可换）。没放的跳过并列出来。它们是 PDF，假模型配不了行，只在 --real 时跑。

标准答案：每行一个测点 {"addr", "name", "key", "type", "scale", "unit", "rw", "fc", "order", "range"?}；值写成列表 = 几种都算对（addr 列表只用于原文没说清减不减 1 的），
"*" = 这格不评，null = 原文没有、应当给空（模型写了但认不出的值不算空，只有空白的算空）。key 的口径：不在标准字典里的建议点名
（程序检查会转成 x_ 自定义点）一律按「没对上」算，等于 null。
配行和模型输出的顺序无关：先按名称配，同名的所有候选对放在一起按 地址差 → 类型是否一致 → 整行内容 排序后贪心选；剩下的标准行
再按地址配（这时 name 记错）。地址另外单独评分，整体错位时 addr 记 0。配不上的标准行每格都算错。全表地址写法（十进制 / 十六进制 /
40001）只用按名称配上的行判断，多出的行不带偏；配上的行判断不了时，每格按自己的写法解析（纯数字按十进制），报告里标出来。
格子准确率 = 对的格数 / 参评的标准行数（召回口径）；另报多出的行数和配行精确率（配上的行 / 模型出的行，名称是 RESERVED / 保留 / 预留的行不算）。
「错没标」= 配上的行里，读数用得上的格（CRITICAL）错了、而核对页不会要人确认或改那一格的格数：人最容易漏看的就是这些，是最要紧的一个数。
只有整表提示（如「按 40001 写法减了偏移」）的也算在内，明细里注明。漏掉的行不在这列里，看「配上/标准」和「漏行有提示」
（漏掉的标准行里，程序照原文补了占位行、核对页会提示的有几行；/ 后面是漏了几行，括号里是一共补了几行占位）。
「要点的次数」= 核对页上要人确认的格数，开关 PROFILE_IMPORT_CARDS 关 → 开各算一次（整表字节序卡算一次）；卡上读到的字节序和答案不一样的标出来，必须没有。
「倍率≠1」只看标准倍率不是 1 的行：留空也算 1，光看倍率列会虚高。
比之前先用程序检查的同一套归一（地址写法、类型别名、单位大小写、倍率写法、功能码写法）。公开点表比客户现场的规整，准确率会偏乐观。退出码：跑完 0（不设及格线），配置或夹具不对 2。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from newco import api  # noqa: E402,F401  先加载 api（api_admin_import 由它挂载）
from newco.api_admin_import import review_state  # noqa: E402
from newco import profile_checks as PC, profile_extract as PE, profile_import as PI  # noqa: E402
from newco.agent import profile_organize as PO  # noqa: E402
from newco.agent import profile_source  # noqa: E402
from newco.agent.llm import ModelReply  # noqa: E402
from newco.device_types import keys  # noqa: E402

EVAL = ROOT / "tests" / "fixtures" / "profile-import" / "eval"
LOCAL = EVAL.parent / "local"
DUMP: Path | None = None
SCORED = ("addr", "name", "key", "type", "scale", "unit", "rw", "fc", "order", "range")
CRITICAL = ("addr", "fc", "type", "order", "scale", "unit", "key")
RW = {"r": "r", "ro": "r", "read": "r", "readonly": "r", "只读": "r", "读": "r", "no": "r",
      "rw": "rw", "r/w": "rw", "readwrite": "rw", "读写": "rw", "yes": "rw", "w": "w", "wo": "w", "write": "w", "只写": "w", "写": "w"}


def load_gold(only: set[str] | None = None) -> list[dict]:
    out = []
    for p in sorted(EVAL.glob("*.gold.json")):
        g = json.loads(p.read_text(encoding="utf-8"))
        if not only or p.name.removesuffix(".gold.json") in only:
            out.append({**g, "id": p.name.removesuffix(".gold.json")})
    return out


def path(g: dict) -> Path:
    return (LOCAL if g.get("local") else EVAL) / g["file"]


def addrs(r: dict) -> list:
    return r["addr"] if isinstance(r["addr"], list) else [r["addr"]]


def validate(golds: list[dict], local_files: bool = True) -> list[str]:
    """local_files=False（假模型）：本地原件不会读，也就不核对是不是同一份。"""
    errs = []
    for g in golds:
        if not path(g).is_file():
            if not g.get("local"):
                errs.append(f"{g['id']}：文件 {g['file']} 不在 eval/ 里")
        elif local_files and g.get("local") and hashlib.sha256(path(g).read_bytes()).hexdigest() != g["sha256"]:
            errs.append(f"{g['id']}：{path(g)} 和做标准答案时的文件不是同一份（sha256 不同）")
        if Path(g["file"]).suffix not in PI.TYPES:
            errs.append(f"{g['id']}：{g['file']} 不是能导入的格式")
        for i, r in enumerate(g["rows"]):
            if set(r) - set(SCORED) or "addr" not in r or not all(type(a) is int for a in addrs(r)) or not addrs(r) or not r.get("name"):
                errs.append(f"{g['id']} 第 {i + 1} 行：字段不对、addr 不是整数或没有 name")
        if len({addrs(r)[0] for r in g["rows"]}) != len(g["rows"]):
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
    """地址有几种可能的（原文没说减不减 1）：整张表按同一种算，各算一遍取对得多的，不许一行一个样。"""
    n = max((len(addrs(r)) for r in gold["rows"]), default=1)
    return max((_score({**gold, "rows": [{**r, "addr": addrs(r)[min(k, len(addrs(r)) - 1)]} for r in gold["rows"]]}, result) for k in range(n)),
               key=lambda r: (r["addr"][0], r["rows"][0]))


def _told(st: dict) -> tuple[set, set, set, set]:
    """review_state → (会要人确认或改的格, 存不了的整列, 不导入的行, 单位里拆出倍率的行)。"""
    def has(**want):
        return {i for i, r in enumerate(st["rows"]) if any(all(x[k] == v for k, v in want.items()) for x in r["issues"])}
    return ({(x["row"], x["field"]) for x in [*st["pending"], *st["errors"]]}, {x["field"] for x in st["errors"] if x["row"] is None},
            has(level="skip"), has(code="scale_from_unit"))   # 「0.1V」：程序拆开并提示过


def _score(gold: dict, result: dict | None) -> dict:
    """result（None = 整理失败）→ {字段: [对, 参评], "rows": [配上, 标准], "pred": 模型出的行（不含保留行）, "extra", "issues", "addr_unsure"}。"""
    whole = result   # 要点的次数按核对页看到的全部行算（含补的占位行）
    told_lost = [r for r in (result or {}).get("rows") or [] if "missed" in r.get("flag", [])]   # 程序照原文补的占位行：不算 AI 认出来的，只看漏的行有没有提示到
    if told_lost:   # 核对页看得到的才算提示到了
        told_lost = [r for r in review_state(result, None, gold.get("category"))["rows"] if "missed" in r.get("flag", []) and not any(x["level"] == "skip" for x in r["issues"])]
    if result:
        result = {**result, "rows": [r for r in result["rows"] if "missed" not in r.get("flag", [])]}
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
    out, scaled, silent = {f: [0, 0] for f in SCORED}, [0, 0], []
    # 哪些格会要人确认或改，和核对页同一套判断（review_state）。整表的提示只说「请核对」，单格抄错看不出来，另数；判断不了写法的整列本来就存不了
    # 开关 PROFILE_IMPORT_CARDS 关、开各判一遍（sides）：同一份结果，开关不该让「错没标」变多
    sides = [_told(review_state(result, None, gold.get("category"), x) if result else {"pending": [], "errors": [], "rows": []}) for x in (False, True)]
    silent2: list = []
    for gi, g in enumerate(gold["rows"]):
        got = cells[pairs[gi]] if gi in pairs else None
        for f in SCORED:
            if f in g and g[f] != "*":
                out[f][1] += 1
                good = got is not None and ok(f, got[f], g[f], mode)
                out[f][0] += good
                if f == "scale" and ok(f, 1, g[f], mode) is False:
                    scaled = [scaled[0] + good, scaled[1] + 1]
                ci = pairs.get(gi)
                for (told, blocked, skipped, split), bad in zip(sides, (silent, silent2)):
                    if ci is not None and not good and f in CRITICAL and (ci, f) not in told and f not in blocked and ci not in skipped and not (f == "unit" and ci in split):
                        bad.append(f"{g['addr']}.{f}" + ("（整表提示过）" if (None, f) in told else ""))
    # 开关开时人要点几下（一张卡算一次），和字节序卡读到的值（没写也算一种）和它管的那些行的标准答案对不对
    page = [review_state(whole, None, gold.get("category"), x) if whole else {"pending": [], "cards": []} for x in (False, True)]
    card = next(iter(page[1]["cards"]), None)
    at = [i for i, r in enumerate((whole or {}).get("rows") or []) if "missed" not in r.get("flag", [])]   # cells 的下标 → 核对页的行号
    card_bad = bool(card) and any("order" in g and g["order"] != "*" and at[pairs[gi]] in card["rows"] and not ok("order", card["read"], g["order"], mode)
                                  for gi, g in enumerate(G) if gi in pairs)
    told, told2 = sides[0][0], sides[1][0]
    more = sorted((i, f) for i, f in told - told2 if i is not None and f in CRITICAL and not (f == "key" and (None, "key") in told2))
    # 点名空着的格合成整表一条「自定义点开关没开」后不再逐格问；其中标准答案其实有标准点名的单列（错没标里看不到：整表提示过）
    folded = [f"{G[gi]['addr']}.key" for gi, ci in sorted(pairs.items()) if (ci, "key") in told - told2 and (None, "key") in told2
              and G[gi].get("key", "*") != "*" and not ok("key", cells[ci]["key"], G[gi]["key"], mode)]
    clicks = [len(page[0]["pending"]), len(page[1]["pending"]) - (card["n"] - 1 if card else 0)]
    lost = [g for gi, g in enumerate(G) if gi not in pairs]
    free, hinted = list(told_lost), 0
    for g in lost:   # 一行占位只抵一行漏的
        if (k := next((k for k, r in enumerate(free) if ok("addr", r["cells"]["addr"]["v"], g["addr"], mode)), None)) is not None:
            free.pop(k)
            hinted += 1
    pred = [ci for ci, c in enumerate(cells) if ci in used or not RESERVED.fullmatch(str(c["name"] or ""))]
    return {**out, "rows": [len(pairs), len(gold["rows"])], "pred": len(pred), "extra": len(pred) - len(pairs), "issues": issues,
            "clicks": clicks, "card": card and {k: card[k] for k in ("case", "read", "n")}, "card_bad": card_bad, "unasked": more, "folded": folded,
            "scaled": scaled, "silent": silent, "silent_on": silent2, "lost": [hinted, len(lost)], "placeholders": len(told_lost), "addr_unsure": mode is None and any(c["addr"] is not None for c in cells)}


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
        for n, line in enumerate(part.splitlines()):
            rows[n] = [(int(i), json.loads(text)) for i, text in re.findall(r'\[(\d+)\](?:列\d+| "[^"]*") ("(?:[^"\\]|\\.)*")', line)]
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
    data = path(gold).read_bytes()
    t0 = time.monotonic()
    extracted, err = PE.extract(data, PI.TYPES[Path(gold["file"]).suffix])
    out = PO.organize(extracted, gold.get("scope"), model, ic, cap) if extracted else None
    res = score(gold, out.result if out else None)
    if DUMP:   # 整理结果留一份，查错在哪一格用
        DUMP.mkdir(parents=True, exist_ok=True)
        (DUMP / f"{gold['id']}.json").write_text(json.dumps(out.result if out else None, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**res, "s": time.monotonic() - t0, "error": err or (out.error if out else None), "tokens": out.tokens if out else 0, "cost": out.cost if out else 0.0}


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
    with ThreadPoolExecutor(4 if real else 1) as pool:   # 真模型一份要几分钟，几份一起跑
        return list(zip(golds, pool.map(lambda g: run_one(g, model or GoldModel(g, tweak), ic, cap), golds)))


def pct(a: int, n: int) -> str:
    return f"{a / n:6.1%}" if n else "    — "


def hint(r: dict) -> str:
    return f"{r['lost'][0]}/{r['lost'][1]}（{r['placeholders']}）"


def table(res: list[tuple[dict, dict]]) -> str:
    head = f"{'文件':<22}{'配上/标准':>10}{'多出':>5}{'配行精确率':>7}" + "".join(f"{f:>8}" for f in SCORED) + f"{'倍率≠1':>7}{'错没标':>5}{'漏行有提示':>7}{'秒':>6}  检查问题"
    lines, tot = [head], {f: [0, 0] for f in (*SCORED, "rows", "scaled")}
    for g, r in res:
        for f in tot:
            tot[f] = [tot[f][0] + r[f][0], tot[f][1] + r[f][1]]
        iss = " ".join(f"{k}{v}" for k, v in sorted(r["issues"].items()))
        lines.append(f"{g['id']:<22}{r['rows'][0]:>5}/{r['rows'][1]:<4}{r['extra']:>5}{pct(r['rows'][0], r['pred']):>10}"
                     + "".join(f"{pct(*r[f]):>8}" for f in SCORED) + f"{pct(*r['scaled']):>8}{len(r['silent']):>7}{hint(r):>12}{r.get('s', 0):>7.0f}  {iss}" + ("  地址写法判断不了" if r["addr_unsure"] else "")
                     + (f"  失败：{r['error']}" if r["error"] else ""))
    extra, pred = sum(r["extra"] for _, r in res), sum(r["pred"] for _, r in res)
    lines.append(f"{'合计':<22}{tot['rows'][0]:>5}/{tot['rows'][1]:<4}{extra:>5}{pct(tot['rows'][0], pred):>10}"
                 + "".join(f"{pct(*tot[f]):>8}" for f in SCORED) + f"{pct(*tot['scaled']):>8}{sum(len(r['silent']) for _, r in res):>7}"
                 + f"{hint({'lost': [sum(r['lost'][k] for _, r in res) for k in (0, 1)], 'placeholders': sum(r['placeholders'] for _, r in res)}):>12}")
    lines.append(f"要点的次数（开关 PROFILE_IMPORT_CARDS 关 → 开）：{sum(r['clicks'][0] for _, r in res)} → {sum(r['clicks'][1] for _, r in res)}；"
                 + "、".join(f"{g['id']} {r['clicks'][0]}→{r['clicks'][1]}" + (f"（字节序卡 {r['card']['case']}：{r['card']['read'] or '没写'}，{r['card']['n']} 格{'，和答案不一样！' if r['card_bad'] else ''}）" if r["card"] else "") for g, r in res))
    lines += [f"开关开了以后不再问的要紧格（应为空）{g['id']}：{r['unasked']}" for g, r in res if r["unasked"]]
    lines += [f"点名错了、开关开后只在整表提示里的格 {g['id']}：" + "、".join(r["folded"]) for g, r in res if r["folded"]]
    lines += [f"错了没标的格（标准地址.字段）{g['id']}：" + "、".join(r["silent"]) for g, r in res if r["silent"]]
    lines += [f"开关开了以后错没标变了（应相同）{g['id']}：关 {len(r['silent'])} → 开 {len(r['silent_on'])}：" + "、".join(r["silent_on"]) for g, r in res if r["silent"] != r["silent_on"]]
    return "\n".join(lines)


def main(argv=None) -> int:
    global LOCAL, DUMP
    ap = argparse.ArgumentParser(description="点表 AI 导入评测")
    ap.add_argument("--real", action="store_true", help="用 config/agent.yaml 的真模型跑（花钱，只手工跑）")
    ap.add_argument("--only", help="只跑这些（gold 文件名去掉 .gold.json），逗号分隔")
    ap.add_argument("--local-dir", type=Path, help=f"版权原件放在哪（默认 {LOCAL.relative_to(ROOT)}）")
    ap.add_argument("--dump", type=Path, help="把每份的整理结果存进这个目录（含原文，别提交）")
    ap.add_argument("--cap", type=float, help="单份文件的费用上限（元），默认同导入任务")
    a = ap.parse_args(argv)
    LOCAL, DUMP = a.local_dir or LOCAL, a.dump
    golds = load_gold(set(a.only.split(",")) if a.only else None)
    if errs := validate(golds, local_files=a.real):
        print("\n".join(errs))
        return 2
    if a.real:
        from newco.agent.config import load
        key_env = load(ROOT / "config" / "agent.yaml").model.api_key_env
        if not os.environ.get(key_env):
            print(f"--real 要先设环境变量 {key_env}")
            return 2
    skip = [g for g in golds if g.get("local") and (not a.real or not path(g).is_file())]
    golds = [g for g in golds if g not in skip]
    if skip:
        print(f"跳过 {len(skip)} 份本地原件（" + ("没放进 " + str(LOCAL) if a.real else "只在 --real 时跑") + "）：" + "、".join(g["id"] for g in skip))
    res = evaluate(golds, a.real, cap=a.cap)
    print(table(res))
    print(f"\n{'真' if a.real else '假'}模型：{len(res)} 份，tokens {sum(r['tokens'] for _, r in res)}，"
          f"费用估算 {sum(r['cost'] for _, r in res):.4f} 元；公开点表比客户现场的规整，准确率偏乐观")
    return 0


if __name__ == "__main__":
    sys.exit(main())
