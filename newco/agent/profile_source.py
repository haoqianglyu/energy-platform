"""点表 AI 整理后对照原文再查一遍（P2-30c），不靠模型。两遍都错得一样时，两遍对比看不出来，靠这里：
- 漏行：看认出来的行，地址写在原文的哪一列（表格）或行里第几个词、长什么样（PDF）；同样位置、同样写法却没有一行认领的，
  补一行占位（地址和原文照抄，把握 0，标 missed）。人要补全它，或点「不导入这一行」。原文写明保留 / 预留的不补。
  查不出的：整张表一行都没认出来、同样写法认出来不到 MIN_SEEN 行、地址不在行首 HEAD_WORDS 个词里。
- 错行：地址和它引用的原文对不上（addr_source）；表格里名称和地址不在同一行（row_mismatch）。"""
from __future__ import annotations

import re
from collections import Counter

MIN_SEEN = 3      # 同样位置、同样写法至少认出过这么多行，才拿它当地址的样子
HEAD_WORDS = 3    # PDF 的一行只看开头这么多个词
MAX_NAME = 120
RESERVED = re.compile(r"\breserved\b|保留|预留|备用", re.I)
RANGE_OPEN = re.compile(r"(?:\bto|至|到|~|～)\s*$", re.I)   # 「301007 to」下一行的「301012」是范围的另一头，不是新的一行
ACCESS = {"R", "W", "RO", "RW", "WO", "R/W"}


def _squash(v) -> str:
    return re.sub(r"\s+", "", str(v)).upper()


def _ints(w: str) -> set[int]:
    """一个词按十进制、十六进制读出来的数（「0x64」「64H」「100」）。"""
    m = re.fullmatch(r"(0X)?([0-9A-F]+?)(H?)", w)
    return set() if not m else ({int(m[2], 16)} | ({int(m[2])} if m[2].isdigit() and not (m[1] or m[3]) else set()))


def has_addr(v, text: str) -> bool:
    """原文里有没有这个地址：整个词相同、同一个数的另一种写法，或够长的一段照抄。"""
    v, words = _squash(v), re.findall(r"[0-9A-Z]+", text.upper())
    return v in words or len(v) > 3 and v in _squash(text) or any(_ints(v) & _ints(w) for w in words)


def _claims(v, text: str) -> bool:
    """这一行原文是不是这个地址的：除了照抄，AI 把「5」写成 40005 的也算（另标 addr_source，但不再当漏行）。"""
    m = re.fullmatch(r"[34]0?(\d{4})", _squash(v))
    return has_addr(v, text) or bool(m) and str(int(m[1])) in re.findall(r"\d+", text)


def shape(word: str) -> str | None:
    """一个词的写法：四位以上的数字记位数，短的只记是数字，括号里的不管；没有数字返回 None。"""
    w = re.sub(r"[(（][^)）]*[)）]?", "()", word.upper())
    if not re.search(r"\d", w):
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


def missed(blocks: list[dict], lines: list[list[int]], rows: list[dict]) -> list[tuple[int, int, str]]:
    """没被认领的地址行：[(第几行原文, 块下标, 地址)]。lines = 圈的范围里按行归拢的块（profile_organize.Index.rows）。"""
    at = {i: n for n, r in enumerate(lines) for i in r}
    used, seen, loose = set(), set(), []
    for r in rows:
        c = r["cells"]["addr"]
        if c["v"] is None:
            continue
        own = {at[s["b"]] for s in c["src"] if s["b"] in at and _claims(c["v"], blocks[s["b"]]["text"])}
        used |= own
        if not own:
            loose.append(c["v"])   # 没指出出处或指错了：按地址认，免得同一行再补一遍
        for n in own:   # 一行原文认出几个测点（按位、分上下限）的只算一次
            seen |= {(k, n) for k, _, w in _where(blocks, lines[n]) if _claims(c["v"], w)}
    like = {k for k, n in Counter(k for k, _ in seen).items() if n >= MIN_SEEN}
    out = []
    for n, row in enumerate(lines):
        if n in used or RESERVED.search(" ".join(blocks[i]["text"] for i in row)) or n and RANGE_OPEN.search(blocks[lines[n - 1][-1]]["text"]):
            continue
        got = next(((i, w) for k, i, w in _where(blocks, row) if k in like), None)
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
