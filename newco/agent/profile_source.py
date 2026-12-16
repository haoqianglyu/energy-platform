"""点表 AI 整理后对照原文再查一遍（P2-30c），不靠模型。两遍都错得一样时，两遍对比看不出来，靠这里：
- 漏行：看认出来的行，地址写在原文的哪一列（表格）或行里第几个词、长什么样（PDF）；同样位置、同样写法却没有一行认领的，
  补一行占位（地址和原文照抄，把握 0，标 missed）。人要补全它，或点「不导入这一行」。原文写明保留 / 预留的不补。
  连着一大段都像漏行、又多半不是测点的（下面接着的故障码表），只补一行说明有多少行。AI 出了这一行只是没写地址的，把地址填进去（addr_filled）。
  查不出的：整张表一行都没认出来、同样写法认出来不到 MIN_SEEN 行、地址不在行首 HEAD_WORDS 个词里、离认出来的地址超过 NEAR。
- 错行：地址和它引用的原文对不上（addr_source）；表格里名称和地址不在同一行（row_mismatch）。
- 猜的单位、字节序：这一行引用的原文（字节序看整个范围）里没有这个写法的标 not_in_text（「转速」没写单位，AI 会补 rpm，两遍补得一样、把握还不低）。
- 漏写的倍率：倍率空着（按 1 算），引用的原文却像写了换算（「1～9999 代表 0.1～999.9」），标 scale_unsaid。
- 倍率方向不一：同一列写的都是放大倍数，有的行取了倒数、有的照抄，两边都标 scale_mixed（评测里有多数行都抄错的，不能只标少的）。"""
from __future__ import annotations

import math
import re
from collections import Counter

from ..profile_checks import parse_scale

MIN_SEEN = 3      # 同样位置、同样写法至少认出过这么多行，才拿它当地址的样子
HEAD_WORDS = 3    # PDF 的一行只看开头这么多个词
MAX_NAME = 120
MIN_RUN = 6       # 连着这么多行没认领才考虑合成一条
RESERVED = re.compile(r"\W*(?:reserved|保留|预留|备用)[\s\d#_\-.()（）]*", re.I)   # 整个名称就是这个词；「备用电源电压」「保留时间」是真测点
NEAR = 1000       # 离认出来的同样写法的地址超过这么远的不算：日期、章节号、页码
RANGE_OPEN = re.compile(r"(?:\bto|至|到|~|～)\s*$", re.I)   # 「301007 to」下一行的「301012」是范围的另一头，不是新的一行
RANGE = re.compile(r"\s*(?:~|～|-|–|—|至|到|\bto\b)\s*", re.I)
ADDR = re.compile(r"\W*(?:0X[0-9A-F]+|[0-9A-F]+H?|[34]X\d+|[A-Z]{1,2}\d+)(?:\W.*)?")   # 可以带字母前缀（D100）、括号、范围
ACCESS = {"R", "W", "RO", "RW", "WO", "R/W"}
FILLER = re.compile(r"[\W\d_]*|[0-9A-F]+H?|0X[0-9A-F]+|[34]X\d+|TO|至|到|U?INT\d*|FLOAT\d*", re.I)   # 找名称时跳过的词：地址、类型、符号


def _squash(v) -> str:
    v = int(v) if isinstance(v, float) and v.is_integer() else v   # 40001.0
    return re.sub(r"\s+", "", str(v)).upper()


def _num(w: str) -> tuple[str, int] | None:
    """一个词 → (去掉 0x / H 和前导 0 的写法, 数)；带 0x / H 或有 A–F 的按十六进制，纯数字按十进制。认不出返回 None。"""
    m = re.fullmatch(r"(0X)?([0-9A-F]{1,12}?)(H?)", w)
    if not m or not re.search(r"\d", m[2]):
        return None
    return m[2].lstrip("0") or "0", int(m[2], 10 if m[2].isdigit() and not (m[1] or m[3]) else 16)


def has_addr(v, text: str) -> bool:
    """原文里有没有这个地址：同一个词（差 0x / H、前导 0 也算），或写明进制的同一个数（0x64 和 100）。「10」和「16」不算同一个。"""
    if isinstance(v, str) and len(ends := [x for x in RANGE.split(v) if re.search(r"\d", x)]) == 2:   # 「40001-40002」：起止可能分在两格、两行
        return any(has_addr(x, text) for x in ends)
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
    got = re.findall(r"[0-9A-F]+", re.sub(r"[(（][^)）]*[)）]?", " ", word.upper()).strip().removeprefix("0X").removesuffix("H"))
    return int(got[-1][:12], 16) if got else 0


def _step(a: str, b: str) -> int:
    """两个地址词差几：都是纯数字按十进制，否则按十六进制。"""
    return int(b) - int(a) if a.isdecimal() and b.isdecimal() and max(len(a), len(b)) < 13 else _val(b) - _val(a)


def _regs(typ) -> int:
    """类型占几个寄存器；没写、认不出的按 1 个。"""
    t = str(typ or "").lower()
    return 4 if "64" in t or "double" in t else 2 if "32" in t or "float" in t or "long" in t or "dword" in t else 1


def _v(row: dict, f: str):
    return row["cells"][f]["v"]


def missed(blocks: list[dict], lines: list[list[int]], rows: list[dict]) -> list[tuple[int, int, str, int]]:
    """没被认领的地址行：[(第几行原文, 块下标, 地址, 这一条代表几行)]。lines = 圈的范围里按行归拢的块（profile_organize.Index.rows）。"""
    at = {i: n for n, r in enumerate(lines) for i in r}
    used, seen, loose, vals, read = set(), set(), [], {}, {}
    for r in rows:
        c = r["cells"]["addr"]
        if c["v"] is None:
            continue
        own = {at[s["b"]] for s in c["src"] if s["b"] in at and _claims(c["v"], blocks[s["b"]]["text"])}
        used |= own
        if not own:
            loose.append(c["v"])   # 没指出出处或指错了：按地址认，免得同一行再补一遍
        cited = {s["b"] for s in c["src"]}
        for n in own:   # 一行原文认出几个测点（按位、分上下限）的只算一次
            hit = [((i not in cited, _squash(w) != _squash(c["v"])), k, i, w) for k, i, w in _where(blocks, lines[n]) if _claims(c["v"], w)]
            for rank, k, i, w in hit:
                if len(blocks[i]["text"].split()) == 1 and "col" not in blocks[i]:
                    continue   # 一格一行的 PDF：单独一个数字，分不出是地址、倍率还是量程，不拿它学写法
                if rank == min(h[0] for h in hit):   # 「序号 1 | 地址 0x0001」两格都对得上：取 AI 指的那格，再取写法一样的
                    seen.add((k, n))
                    vals.setdefault(k, []).append((_val(w), i))
                    read[n] = w
                    used |= {at[j] for m in (n + 1, n + 2, n + 3) if m < len(lines) for k2, j, w2 in _where(blocks, lines[m])   # 高低字各占一行、合成一个 32 位测点
                             if j in cited and k2[:2] == k[:2] and (k2 == k or "col" not in blocks[i]) and 0 < _step(w, w2) < _regs(_v(r, "type"))}
    count = Counter(k for k, _ in seen)
    cols, best = Counter(), Counter()   # 表格：一张表里认出来的行主要落在哪一列；零星落在别的列（枚举值、位号）的不拿来推
    for k, n in count.items():
        if blocks[vals[k][0][1]].get("col") is not None:
            cols[k[:2]] += n
    for (area, _), n in cols.items():
        best[area] = max(best[area], n)
    like = {k for k, n in count.items() if n >= MIN_SEEN and (k[:2] not in cols or cols[k[:2]] * 2 >= best[k[0]])}
    runs, known = [[]], {(k[:2], v) for k, vs in vals.items() for v, _ in vs}
    for n, row in enumerate(lines):
        if n in used or _reserved(blocks, row) or n and RANGE_OPEN.search(blocks[lines[n - 1][-1]]["text"]):
            runs.append([])
            continue
        got = next(((i, w, (k[:2], _val(w)) in known) for k, i, w in _where(blocks, row) if k in like and min(vals[k])[0] - NEAR <= _val(w) <= max(vals[k])[0] + NEAR), None)
        one = blocks[row[0]]["text"].strip()
        if not got and "col" not in blocks[row[0]] and one.isdecimal() and n - 1 in read and _step(read[n - 1], one) == 1:
            got = (row[0], one, False)   # PDF 单独一行的短数字多半是页码；紧跟在认出来的上一个地址后面、正好大 1 的才算
        if got and not any(_claims(v, got[1]) for v in loose):
            runs[-1].append((n, *got))
        else:   # 标题、保留行把两段隔开，不合在一起算
            runs.append([])
    out = []
    for run in runs:   # 中间没有一行认出来的一大段，地址又和认出来的重复：多半是故障码之类的另一张表，只留一条。不重复的再长也逐行补，免得真漏的没法补全
        many = len(run) >= MIN_RUN and sum(x[3] for x in run) >= MIN_SEEN
        out += [(*run[0][:3], len(run))] if many else [(*x[:3], 1) for x in run]
    return out


def _flag(cell: dict, name: str) -> None:
    cell["flag"] = [*cell.get("flag", []), name]


def _owner(blocks: list[dict], lines: list[list[int]], n: int, cols: set, mine: set) -> int:
    """名称在第 n 行，地址格空着（合并单元格、按位展开）：往上找到写了地址的那一行。"""
    while n and n not in mine and not any(blocks[i].get("col") in cols for i in lines[n]):
        n -= 1
    return n


def _mixed(blocks: list[dict], rows: list[dict]) -> None:
    """「Scalefactor 100」该填 0.01，AI 有时照抄 100，两遍一样错就没有提示。只看表格里大于 1 的数：0.1 这种精度本来就照抄。
    同一工作表上下两张表分不开，写法正好相反时会多标黄，只是多核对一次。"""
    cols: dict[tuple, tuple[list, list]] = {}
    for r in rows:
        cell = r["cells"].get("scale") or {}
        v, src = parse_scale(cell.get("v"))[0], cell.get("src") or []   # 和导入时一样认「x10」「1/10」
        if v is None or not 0 < v < math.inf or len(src) != 1 or "col" not in (b := blocks[src[0]["b"]]):
            continue
        ns = {float(x) for x in re.findall(r"[×xX*]\s*(\d+(?:\.\d+)?)", b["text"]) or re.findall(r"\d+(?:\.\d+)?", b["text"])}   # 「0–100% × 10」看乘号后面的
        if len(ns) != 1 or (n := ns.pop()) <= 1:
            continue
        side = 0 if math.isclose(v, n) else 1 if math.isclose(v * n, 1, rel_tol=0.01) else None
        if side is not None:
            cols.setdefault((b.get("sheet"), b.get("page"), b.get("table"), b["col"]), ([], []))[side].append(cell)
    for copied, inverted in cols.values():
        if copied and inverted:
            for cell in copied + inverted:
                _flag(cell, "scale_mixed")


def _plain(s: str) -> str:
    return re.sub(r"[°º˚]", "", s.translate(str.maketrans({"℃": "C", "℉": "F", "²": "2", "³": "3", "％": "%"})))


# 原文里这些字母不是单位：地址（000A、2000H）、读写、相别、版本号
NOT_UNIT = re.compile(r"(?<![0-9a-z.])(?:0x[0-9a-f]+|0[0-9a-f]{3,}h?|[0-9a-f]{4,}h|r\s*/\s*w|phase\s*[abc]|[abc]\s*phase|[abc]\s*相|v\d+(?:\.\d+)+)(?![0-9a-z])", re.I)
CONVERT = re.compile(r"represent|代表|表示|(?:resolution|accuracy|分辨率|精度)\D{0,8}\d*\.\d|(?:[×*]|(?<![0-9a-z])x)\s*0?\.\d|(?:[×*/÷]|(?<![0-9a-z])x)\s*10+(?!\d)|(?<![\d.])0\.0*[15](?!\d)", re.I)   # 像是写了换算


def _cited(blocks: list[dict], row: dict) -> str:
    """这一行各格引用过的原文（块不重复）。"""
    return "\n".join(blocks[i]["text"] for i in sorted({s["b"] for c in row["cells"].values() for s in [*c["src"], *c.get("alt_src", [])]}))


def _unsaid(blocks: list[dict], lines: list[list[int]], rows: list[dict]) -> None:
    """猜的单位、字节序；原文像写了换算、倍率却空着的。单位只看这一行引用的原文；字节序常写在别处，看整个范围。"""
    whole = _plain("\n".join(" ".join(blocks[i]["text"] for i in r) for r in lines)).lower()
    for r in rows:
        cited = _cited(blocks, r)
        if _v(r, "scale") is None and _v(r, "addr") is not None and CONVERT.search(cited):
            _flag(r["cells"]["scale"], "scale_unsaid")
        addr = str(_v(r, "addr") or "").strip()   # 「100A」这种不带 0 开头的地址，末尾的字母也不是单位
        words = re.sub(rf"(?<![0-9a-z.]){re.escape(addr)}(?![0-9a-z])", " ", cited, flags=re.I) if addr else cited
        for f, text, gap in (("unit", _plain(NOT_UNIT.sub(" ", words)), r"\s*"), ("order", whole, r"[\s-]*")):
            if isinstance(v := _v(r, f), str) and v:
                w = "".join(_plain(v).split()) or v
                if len(w) > 1:   # 一个字母的分大小写：「a」是冠词
                    w, text = w.lower(), text.lower()
                # 前后不能连着字母：「V」不能拿 Voltage 当依据；中间隔着空格的也算
                if not re.search(r"(?<![A-Za-z])" + gap.join(map(re.escape, w)) + r"(?![A-Za-z])", text if w != v or w.isascii() else cited):
                    _flag(r["cells"][f], "not_in_text")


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
            if not mine & {_owner(blocks, lines, at[i], {blocks[j]["col"] for j in a}, mine) for i in n} and not any(_squash(name["v"]) in _squash(blocks[i]["text"]) for k in mine for i in lines[k]):
                _flag(addr, "row_mismatch")
    _unsaid(blocks, lines, rows)
    _mixed(blocks, rows)
    out, bare = list(rows), {}
    for r in rows:
        if _v(r, "addr") is None and _v(r, "name") is not None and (n := line(r)) is not None and _squash(_v(r, "name")) in _squash(" ".join(blocks[j]["text"] for j in lines[n])):
            bare.setdefault(n, []).append(r)
    for n, i, word, count in missed(blocks, lines, rows):
        if n in bare and count == 1:   # AI 出了这一行，只是没写地址
            for r in bare[n]:
                r["cells"]["addr"] = {"v": word, "conf": 0.0, "src": src([i]), "flag": ["addr_filled"]}
            continue
        text = " ".join(blocks[j]["text"] for j in lines[n]).replace(word, "", 1)
        cells = {f: {"v": None, "conf": 0.0, "src": []} for f in fields}
        cells["addr"] = {"v": word, "conf": 0.0, "src": src([i]), "flag": ["missed"]}
        more = f"（从这一行起连着 {count} 行都没整理，是测点的话请重新整理）" if count > 1 else ""
        if label := more + " ".join(text.split())[:MAX_NAME]:
            cells["name"] = {"v": label, "conf": 0.0, "src": src(lines[n]), "flag": ["missed"]}
        k = next((k for k, r in enumerate(out) if (m := line(r)) is not None and m > n), len(out))
        out.insert(k, {"cells": cells, "flag": ["missed"]})
    return out
