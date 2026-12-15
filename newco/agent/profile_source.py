"""点表 AI 整理后对照原文再查一遍（P2-30c），不靠模型。两遍都错得一样时，两遍对比看不出来，靠这里：
- 漏行：看认出来的行，地址写在原文的哪一列（表格）或行里第几个词、长什么样（PDF）；同样位置、同样写法却没有一行认领的，
  补一行占位（地址和原文照抄，把握 0，标 missed）。人要补全它，或点「不导入这一行」。原文写明保留 / 预留的不补。
  查不出的：整张表一行都没认出来、同样写法认出来不到 MIN_SEEN 行、地址不在行首 HEAD_WORDS 个词里、离认出来的地址超过 NEAR。
- 错行：地址和它引用的原文对不上（addr_source）；表格里名称和地址不在同一行（row_mismatch）。"""
from __future__ import annotations

import re
from collections import Counter

MIN_SEEN = 3      # 同样位置、同样写法至少认出过这么多行，才拿它当地址的样子
HEAD_WORDS = 3    # PDF 的一行只看开头这么多个词
MAX_NAME = 120
RESERVED = re.compile(r"\W*(?:reserved|保留|预留|备用)[\s\d#_\-.()（）]*", re.I)   # 整个名称就是这个词；「备用电源电压」「保留时间」是真测点
NEAR = 1000       # 离认出来的同样写法的地址超过这么远的不算：日期、章节号、页码
RANGE_OPEN = re.compile(r"(?:\bto|至|到|~|～)\s*$", re.I)   # 「301007 to」下一行的「301012」是范围的另一头，不是新的一行
ADDR = re.compile(r"\W*(?:0X[0-9A-F]+|[0-9A-F]+H?|[34]X\d+|[A-Z]{1,2}\d+)(?:\W.*)?")   # 可以带字母前缀（D100）、括号、范围
ACCESS = {"R", "W", "RO", "RW", "WO", "R/W"}
FILLER = re.compile(r"[\W\d_]*|[0-9A-F]+H?|0X[0-9A-F]+|[34]X\d+|TO|至|到|U?INT\d*|FLOAT\d*", re.I)   # 找名称时跳过的词：地址、类型、符号


def _squash(v) -> str:
    return re.sub(r"\s+", "", str(v)).upper()


def _num(w: str) -> tuple[str, int] | None:
    """一个词 → (去掉 0x / H 和前导 0 的写法, 数)；带 0x / H 或有 A–F 的按十六进制，纯数字按十进制。认不出返回 None。"""
    m = re.fullmatch(r"(0X)?([0-9A-F]+?)(H?)", w)
    if not m or not re.search(r"\d", m[2]):
        return None
    return m[2].lstrip("0") or "0", int(m[2], 10 if m[2].isdigit() and not (m[1] or m[3]) else 16)


def has_addr(v, text: str) -> bool:
    """原文里有没有这个地址：同一个词（差 0x / H、前导 0 也算），或写明进制的同一个数（0x64 和 100）。「10」和「16」不算同一个。"""
    v, text = _squash(v), text.upper()
    words, n = re.findall(r"[0-9A-Z]+", text), _num(v)
    if v in words or any((m := _num(w)) and n and (m[0] == n[0] or m[1] == n[1]) for w in words):
        return True
    return len(v) > 3 and bool(re.search(rf"(?<![0-9A-Z]){re.escape(v)}(?![0-9A-Z])", re.sub(r"\s+", "", text)))   # 「300101(0064)」这种带符号的


def _claims(v, text: str) -> bool:
    """这一行原文是不是这个地址的：除了照抄，AI 把「5」写成 40005 的也算（另标 addr_source，但不再当漏行）。"""
    m = re.fullmatch(r"[34]0?(\d{4})", _squash(v))
    return has_addr(v, text) or bool(m) and str(int(m[1])) in re.findall(r"\d+", text)


def shape(word: str) -> str | None:
    """一个词的写法：四位以上的数字记位数，短的只记是数字，括号里的不管；不像地址的（「状态1」「CH1_SP」）返回 None。"""
    w = re.sub(r"[(（][^)）]*[)）]?", "()", word.upper())
    if not re.search(r"\d", w) or not ADDR.fullmatch(w):
        return None
    if re.fullmatch(r"0X[0-9A-F]+", w):
        return "0x#"
    if re.fullmatch(r"[0-9A-F]{4,}H?", w):   # 十六进制的 03E9 和 0410 是同一种写法
        return "#" * len(w)
    return re.sub(r"\d+", lambda m: "#" * len(m[0]) if len(m[0]) > 3 else "n", w)


def _where(blocks: list[dict], row: list[int]):
    """一行原文里可能是地址的词：(位置和写法, 块下标, 词)。表格每格看第一个词；PDF 看行首几个词，短数字还要看后面跟的是什么，免得把说明里的数字当地址。"""
    for i in row:
        words = blocks[i]["text"].split()
        if "col" in blocks[i]:
            if words and (s := shape(words[0])):
                yield (blocks[i].get("sheet", blocks[i].get("table")), blocks[i]["col"], s), i, words[0]
            continue
        for n, w in enumerate(words[:HEAD_WORDS]):
            if s := shape(w):
                after = words[n + 1].upper() if n + 1 < len(words) else ""
                yield (n, s, None if "####" in s or s == "0x#" else "rw" if after in ACCESS else after), i, w


def _reserved(blocks: list[dict], row: list[int]) -> bool:
    """原文写明这一行是保留的：表格有一格只写了「保留」；PDF 里名称（第一个不是地址、类型、读写的词）是「保留」。"""
    if "col" in blocks[row[0]]:
        return any(RESERVED.fullmatch(blocks[i]["text"]) for i in row)
    words = " ".join(blocks[i]["text"] for i in row).split()
    return bool(RESERVED.fullmatch(next((w for w in words if w.upper() not in ACCESS and not FILLER.fullmatch(w)), "")))


def _val(word: str) -> int:
    """词里的地址按十六进制读成数，只用来比远近。"""
    return int(re.findall(r"[0-9A-F]+", re.sub(r"[(（].*", "", word.upper()).removeprefix("0X").removesuffix("H"))[-1], 16)


def missed(blocks: list[dict], lines: list[list[int]], rows: list[dict]) -> list[tuple[int, int, str]]:
    """没被认领的地址行：[(第几行原文, 块下标, 地址)]。lines = 圈的范围里按行归拢的块（profile_organize.Index.rows）。"""
    at = {i: n for n, r in enumerate(lines) for i in r}
    used, seen, loose, vals = set(), set(), [], {}
    for r in rows:
        c = r["cells"]["addr"]
        if c["v"] is None:
            continue
        own = {at[s["b"]] for s in c["src"] if s["b"] in at and _claims(c["v"], blocks[s["b"]]["text"])}
        used |= own
        if not own:
            loose.append(c["v"])   # 没指出出处或指错了：按地址认，免得同一行再补一遍
        for n in own:   # 一行原文认出几个测点（按位、分上下限）的只算一次
            for k, i, w in _where(blocks, lines[n]):
                if _claims(c["v"], w):
                    seen.add((k, n))
                    vals.setdefault(k, []).append((_val(w), i))
    count = Counter(k for k, _ in seen)
    cols, best = Counter(), Counter()   # 表格：一张表里认出来的行主要落在哪一列；零星落在别的列（枚举值、位号）的不拿来推
    for k, n in count.items():
        if blocks[vals[k][0][1]].get("col") is not None:
            cols[k[:2]] += n
    for (area, _), n in cols.items():
        best[area] = max(best[area], n)
    like = {k for k, n in count.items() if n >= MIN_SEEN and (k[:2] not in cols or cols[k[:2]] * 2 >= best[k[0]])}
    out = []
    for n, row in enumerate(lines):
        if n in used or _reserved(blocks, row) or n and RANGE_OPEN.search(blocks[lines[n - 1][-1]]["text"]):
            continue
        got = next(((i, w) for k, i, w in _where(blocks, row) if k in like and min(vals[k])[0] - NEAR <= _val(w) <= max(vals[k])[0] + NEAR), None)
        if got and not any(_claims(v, got[1]) for v in loose):
            out.append((n, *got))
    return out


def _flag(cell: dict, name: str) -> None:
    cell["flag"] = [*cell.get("flag", []), name]


def check(blocks: list[dict], lines: list[list[int]], rows: list[dict], fields: tuple) -> list[dict]:
    """标出对不上原文的格子（就地改），再把漏掉的行按原文顺序插进去，整行标 missed。名称先放这一行的原文，给人对照着改。"""
    at = {i: n for n, r in enumerate(lines) for i in r}

    def src(ids):
        return [{"b": i, **{k: x for k, x in blocks[i].items() if k != "text"}} for i in ids]

    def line(r):
        return min((at[s["b"]] for f in ("addr", "name") for s in r["cells"][f]["src"] if s["b"] in at), default=None)
    for r in rows:
        addr, name = r["cells"]["addr"], r["cells"]["name"]
        a, n = ([s["b"] for s in c["src"] if s["b"] in at] for c in (addr, name))
        if addr["v"] is None or not a:
            continue
        if not any(has_addr(addr["v"], blocks[i]["text"]) for i in a):
            _flag(addr, "addr_source")
        elif name["v"] is not None and n and all("col" in blocks[i] for i in a + n):
            mine = {at[i] for i in a}
            if not mine & {at[i] for i in n} and not any(_squash(name["v"]) in _squash(blocks[i]["text"]) for k in mine for i in lines[k]):
                _flag(addr, "row_mismatch")
    out = list(rows)
    for n, i, word in missed(blocks, lines, rows):
        text = " ".join(blocks[j]["text"] for j in lines[n]).replace(word, "", 1)
        cells = {f: {"v": None, "conf": 0.0, "src": []} for f in fields}
        cells["addr"] = {"v": word, "conf": 0.0, "src": src([i]), "flag": ["missed"]}
        if label := " ".join(text.split())[:MAX_NAME]:
            cells["name"] = {"v": label, "conf": 0.0, "src": src(lines[n]), "flag": ["missed"]}
        k = next((k for k, r in enumerate(out) if (m := line(r)) is not None and m > n), len(out))
        out.insert(k, {"cells": cells, "flag": ["missed"]})
    return out
