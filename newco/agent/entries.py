"""问 AI 带附件时的「条目」：附件（和平台工具结果）里的每个数切成一条，编号 附1-7 / 平3；模型只写编号，数和单位由这里换上去。
约定见 docs/platform-plan/phase2-model-ai.md「带附件时的数从哪来」。

守住的是：程序摆出来的数和单位一字不差来自解析结果，不会截断，也不会配错。不判断模型自己写的话对不对（那是解释，依据是下面的原文）。
- 行（Row）：表格一行若干格，或一行文字。读的时候按行存，只在行边界截。
- 条目（Entry）：表格一格一条；文字按标点切成短句，带数的一句一条，整句照搬（不去猜单位到哪里为止）。
- 表格里光写了数的格，单位取本列表头括号里的整段（「电费(万元)」），认不出、有歧义就不给单位，不猜。
- 差、合计、比值、百分比、换算：模型只写要算什么和用哪几条，这里算，算式一起写出来。
"""
from __future__ import annotations

import json
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

# ====================================================================== 单位
_BASE = (r"kW·h|kW\.h|[kMG]Wh|KWH|Kwh|kwh|KWh|Wh|k[Vv]arh|k[Vv]ar|Mvar|[kM]W|KW|Kw|kw|W|[kM]VA|VA|MPa\([Gg]\)|MPa|Mpa|mpa|MPA|kPa|KPa|Kpa|hPa|Pa|mbar|bar\([GgAa]\)|bar|Bar|BAR|psi|"
         r"℃|°C|℉|°F|K|kgf/cm²|kgf/cm2|kg/cm²|kg/cm2|%|‰|k?Hz|HZ|r/min|rpm|RPM|N?m³|N?m3|Nm\^3|m\^3|m²|m2|mL|ml|L|kg|mg|g|t|mm|cm|km|m|h|min|s|d|mA|kA|A|mV|kV|V|[kM]?Ω|dBm|dB|ppm|[kMG]J|kcal|"
         r"千瓦时|兆瓦时|千瓦|兆瓦|瓦|度|兆帕|千帕|帕|公斤|吨|千克|克|立方米|立方|平方米|升|摄氏度|元|角|小时|分钟|分|秒钟?|天|日|周|月|年|台次|台|次|个|条|项|件|套|人|转|伏|安|赫兹|毫米|米")
UNIT_RE = re.compile(rf"(?:(?:万|亿|百万)?千瓦时|兆瓦时|千瓦|(?:[万千百亿]|百万)?(?:{_BASE}))(?:[/·](?:{_BASE})){{0,2}}")
COUNT_RE = re.compile(r"台次|[台次个条项件套人天日周月年分]")
_BRACKET = re.compile(r"[(\[【]\s*([^()\[\]【】]{1,16}(?:\([GgAa]\))?)\s*[)\]】]\s*$")
_ALONE = {"A": "流", "V": "压", "W": "功率", "K": "温", "L": "[容油水]", "h": "[时运]", "s": "时", "d": "[天期时]", "m": "[长高深宽距径程]", "t": "[重产质]", "g": "[重质]"}   # 单个字母也常是编号（「产线(A)」）：表头里有对应的词才算单位


def nfkc(s: str) -> str:
    return re.sub(r"[−–—﹣－]", "-", unicodedata.normalize("NFKC", s.replace("℃", "\ue000").replace("℉", "\ue001").replace("³", "\ue002").replace("²", "\ue003").replace("Ω", "\ue004"))
                  ).replace("\ue000", "℃").replace("\ue001", "℉").replace("\ue002", "³").replace("\ue003", "²").replace("\ue004", "Ω")


def is_unit(s: str) -> bool:
    return bool(UNIT_RE.fullmatch(nfkc(s).strip()))


def header_unit(head: str) -> str:
    """表头「用电量(kWh)」→ kWh：只认末尾括号里的整段恰好是一个单位；「(估算)」「(kWh，含税)」「(×10³ kWh)」不认。"""
    m = _BRACKET.search(nfkc(head))
    if not m or not is_unit(m[1]) or re.search(r"\d\s*$", nfkc(head)[:m.start()]):   # 「75（MWh）」是数，不是表头
        return ""
    if (need := _ALONE.get(m[1])) and not re.search(need, head):
        return ""
    raw = re.search(r"[(（\[【]\s*([^()（）\[\]【】]+(?:[(（][GgAa][)）])?)\s*[)）\]】]\s*$", head)
    return raw[1].strip() if raw else ""


# ====================================================================== 数
_NUM = r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_PURE = re.compile(rf"{_NUM}(?:[eE][-+]?\d+)?")


def odd(s: str) -> bool:
    """有上标、下标、带圈的数字（「10⁵」「①」）：归一之后会变成别的数，不能拿来算。"""
    return len(re.findall(r"\d", nfkc(s))) != len(re.findall(r"\d", s)) or bool(re.search(r"\d[²³]", s))


def usable(d: Decimal) -> Decimal | None:
    """能放心算的数：有效数字不超过 15 位、大小在 10 的 15 次方以内；资产编号那种一长串的不算。"""
    return d if d == 0 or abs(d.adjusted()) <= 15 and len("".join(map(str, d.as_tuple().digits)).rstrip("0")) <= 15 else None


def pure(s: str) -> bool:
    return not odd(s) and bool(_PURE.fullmatch(nfkc(s).strip()))


def dec(s: str) -> Decimal:
    return Decimal(nfkc(s).strip().replace(",", ""))


# 换算只走这张表；表外的单位不同就不算
_KINDS = [{"W": 1, "瓦": 1, "kW": 1000, "KW": 1000, "Kw": 1000, "kw": 1000, "千瓦": 1000, "MW": 10 ** 6, "兆瓦": 10 ** 6},
          {"Wh": 1, **dict.fromkeys(("kWh", "KWH", "KWh", "Kwh", "kwh", "kW·h", "kW.h", "千瓦时"), 1000), "万kWh": 10 ** 7, "万千瓦时": 10 ** 7, "MWh": 10 ** 6, "兆瓦时": 10 ** 6, "GWh": 10 ** 9},
          {"Pa": 1, "帕": 1, "kPa": 1000, "KPa": 1000, "Kpa": 1000, "千帕": 1000, "bar": 10 ** 5, "Bar": 10 ** 5, "BAR": 10 ** 5, "MPa": 10 ** 6, "Mpa": 10 ** 6, "mpa": 10 ** 6, "MPA": 10 ** 6, "兆帕": 10 ** 6, **dict.fromkeys(("kgf/cm²", "kgf/cm2", "kg/cm²", "kg/cm2"), Decimal("98066.5"))},
          {"元": 1, "万元": 10 ** 4, "亿元": 10 ** 8},
          {"h": 1, "小时": 1}, {"min": 1, "分钟": 1}, {"s": 1, "秒": 1}, {"℃": 1, "°C": 1, "摄氏度": 1}]


def factor(src: str, dst: str) -> Decimal | None:
    """src 换成 dst 乘多少；不能换 → None。"""
    a, b = nfkc(src).strip(), nfkc(dst).strip()
    if a == b:
        return Decimal(1)
    return next((Decimal(k[a]) / Decimal(k[b]) for k in _KINDS if a in k and b in k), None)


def show(d: Decimal, dp: int | None = None) -> str:
    """Decimal → 不带指数、不留多余的 0。dp = 最多几位小数（四舍五入）。"""
    if dp is not None:
        d = d.quantize(Decimal(1).scaleb(-dp if not d or abs(d) >= Decimal(1).scaleb(-dp) else d.adjusted() - 2), ROUND_HALF_UP)   # 很小的留 3 位有效数字，不写成 0
    s = format(d, "f")
    s = s.rstrip("0").rstrip(".") if "." in s else s
    return "0" if s in ("-0", "") else s


def join(num: str, unit: str) -> str:
    return num + unit if not unit or unit[0] in "%‰℃°" else f"{num} {unit}"


# ====================================================================== 行和条目
@dataclass
class Row:
    part: str = ""                                                  # 工作表 xx / 表 1 / 第 2 页 / 空
    no: int = 0                                                     # 原文件里第几行
    text: str | None = None                                         # 一行文字；表格行是 None
    cells: list[tuple[int, str, bool]] = field(default_factory=list)   # (第几列, 原文, 单位藏在格式里)

    wide: int = 0                                                   # 图片里抄的表格：这一行切出几格（空的也算）；文件里的表格是 0

    def plain(self) -> str:
        return self.text if self.text is not None else " | ".join(c[1] for c in self.cells)


@dataclass
class Entry:
    id: str
    text: str                  # 摆出来的样子
    row: int = -1              # 第几个 Row；平台条目 -1
    file: int = -1             # 第几个附件（从 0 数）
    col: int = 0               # 表格第几列 / 这一行第几个短句
    head: str = ""             # 列名
    num: Decimal | None = None   # 能拿来算的数；None = 不能算（「约 37 kW」「37/45 kW」、报警代码）
    unit: str = ""


_VALUE_KEYS = frozenset({"value", "avg", "min", "max", "last", "first", "diff", "stats", "rows", "than", "sum"})
MAX_ENTRY = 60    # 一条最长这么多字；再长的不往句子里放，只在下面摆原文
_SPLIT = re.compile(r"[。；;、！？!?\t|]|，(?!\d{3}(?!\d))|(?<!\d)，|,(?!\d)|(?<!\d),")   # 逗号在数字中间可能是千分位，不切
_QUAL = re.compile(r"(?:零下|负|约|近|超|超过|大于|小于|高于|低于|不足|不到|至少|至多|最多|多于|少于|以上|以下|大概|大致|估计|预计|估算|等于|左右|[≤≥<>~～±/×*xX.\-])[是为:：=\s]*$")
_VALUE_COL = re.compile(r"(?:数值|数量|读数|数据|参数值|[设计实测额定标铭牌]*值)")
_ROW_UNIT_COL = re.compile(r"\d|[年月日周]$|值$|^数[值据]$|^读数$")


def spans(text: str) -> list[tuple[int, int]]:
    """一行文字切成短句：每句在原文里的起止（去掉两头空格）。"""
    out, at = [], 0
    for end, nxt in [*((m.start(), m.end()) for m in _SPLIT.finditer(text)), (len(text), 0)]:
        if part := text[at:end].strip():
            a = text.index(part, at)
            out.append((a, a + len(part)))
        at = nxt
    return out


def pieces_of(text: str) -> list[str]:
    return [text[a:b] for a, b in spans(text)]


def number_in(clause: str) -> tuple[Decimal | None, str]:
    """「额定功率：37 kW」→ (37, kW)。只有一个数、前面没有「约」「零下」这类字、后面整段是单位（或没有）才能算，否则 (None, "")。"""
    s = nfkc(clause).strip()
    if odd(clause) or re.search(r"\d，\d", clause):
        return None, ""
    m = re.fullmatch(rf"(.*?)({_NUM})\s*(\([^()]+\)|[^\d]*)", re.sub(r"\d+\s*[号#]", "", s), re.S)
    if not m or re.search(r"\d", m[1]) or m[2][0] in "+-" and m[1] and m[1][-1] not in " :：=":   # 「功率-75」里的横线不一定是负号
        return None, ""
    label, tail = m[1].rstrip(), m[3].strip()
    if label and (_QUAL.search(label) or not re.search(r"[:：=是为\s]$|[一-鿿]$", m[1])):
        return None, ""
    tail = tail[1:-1].strip() if tail[:1] == "(" and tail[-1:] == ")" else tail
    if tail and not is_unit(tail):
        return None, ""
    num = usable(dec(m[2]))
    return (None, "") if num is None else (num, tail)


_BLANK = re.compile(r"[-—–－/\\\s*]+|无|空|正常|异常|停机|停用|停运|关机|待机|备用|检修|维修|大修|调试|故障|报废|退役|离线|断线|缺数|无数据|未\w{1,3}|N/?A", re.I)   # 数据列里代替数字的字
_RATIO = re.compile(r"(?<![功频])率|占比|同比|环比|单价|电价|系数|因数|单耗|需量|负荷|容量|[天台次人]数|小时数|运行小时|时长")   # 行名是这些的，数多半不是这一列的单位（表下面的「平均负荷率 0.6」「功率因数 0.92」）
_TOTAL = re.compile(r"(?:本[页月年表])?(?:合计|小计|总计|累计|平均值?|最[大小高低]值?)")   # 只填了一格也照用表头的行名


def _same_kind(name: str, head: str) -> bool:
    """行名和列头说的是同一种量（「平均单价」对「单价(元/kWh)」），或都是百分数（「同比」对「负载率(%)」）。"""
    words = set(_RATIO.findall(name))
    return bool(words & set(_RATIO.findall(head))) or header_unit(head) == "%" and bool(words & {"率", "占比", "同比", "环比"})


def headers(rows: list[Row]) -> list[dict[int, str]]:
    """每一行对应的表头（列 → 表头文字）。认不准就当没有表头（单位留空），宁可少给单位也不给错。
    一段里第一个「两格以上、没有纯数字」的行是表头；中间隔了空行、插了只有一格文字的行、换了工作表，都重新找。
    后面又来一行全是文字的：第 2 列以后带单位就换成新表头，不带就当没有表头了（第二张表、标题行）；写着「停机」「未投用」这类、
    或几格都一样、或格里自带单位（「37 kW」）的是数据，不算。带单位的列里写着别的文字的行（表下面的说明）、只有「名字 + 一个数」的行，不用表头；
    行名是比率、单价、天数这类的行，只用说同一种量的那几列。"""
    out, head, part, last, fresh, wide = [], {}, None, 0, True, 0   # fresh = 还没找到表头
    for r in rows:
        if r.text is not None:
            out.append({})
            head, part, fresh = {}, None, True
            continue
        if r.part != part or r.no > last + 1 or len(r.cells) == 1 and not pure(r.cells[0][1]):
            head, fresh = {}, True
        part, last = r.part, r.no
        rest = [t for _, t, _ in r.cells[1:]]
        measured = any(re.match(r"[-+≤≥<>~～约]?\s*\d", nfkc(t)) and not header_unit(t) and not re.search(r"[年月日周号#季相级]", nfkc(t)) for t in rest)   # 「37 kW」「0.5-0.6」是数据，「10月」「1#(kW)」可以是表头
        if rest and not measured and not any(pure(t) for _, t, _ in r.cells):
            if fresh or any(header_unit(t) for t in rest):
                head, wide, fresh = {c: t for c, t, _ in r.cells}, r.wide, False
                out.append({})
                continue
            off = any(_BLANK.fullmatch(t) and header_unit(head.get(c, "")) for c, t, _ in r.cells[1:])   # 「8:00 | 2# | 停机 | 停机」
            if not off and not all(_BLANK.fullmatch(t) for t in rest) and not (len(rest) > 1 and len(set(rest)) == 1):
                head = {}
        fresh = False
        mixed = any(header_unit(head.get(c, "")) and not re.search(r"\d", t) and not _BLANK.fullmatch(t) for c, t, _ in r.cells[1:]) and not (len(rest) > 1 and len(set(rest)) == 1)
        name = re.sub(r"\s", "", r.cells[0][1])
        lone = not wide and len(r.cells) == 2 and sum(bool(header_unit(h)) for h in head.values()) > 1 and not _TOTAL.fullmatch(name)   # 好几列带单位，这行只有「名字 + 一个数」：是表下面的说明
        if mixed or r.wide != wide:
            out.append({})
        elif _RATIO.search(name):
            out.append({c: h for c, h in head.items() if not header_unit(h) or _same_kind(name, h)})
        else:
            out.append({} if lone else head)
    return out


def cell_unit(row: Row, col: int, head: dict[int, str]) -> str:
    """光写了数的格用什么单位：本列表头 → 「单位」那一列 → 行名括号里的。认不出 → 空。"""
    h = head.get(col, "")
    if u := header_unit(h):
        other = header_unit(row.cells[0][1]) if row.cells[0][0] != col else ""
        return u if not other or factor(other, u) == 1 else ""   # 行名写着 MPa、列头写着 kW：不知道听谁的
    if re.search(r"[(（\[【]", h):   # 表头有括号但不是认得的单位（「(×10³ kWh)」）：可能有倍数，不去别处找
        return ""
    name = re.sub(r"\s", "", nfkc(h))
    if _VALUE_COL.fullmatch(name):
        got = {t.strip() for c, t, _ in row.cells if re.sub(r"\s", "", head.get(c, "")) in ("单位", "计量单位")}
        if got:
            return u if len(got) == 1 and is_unit(u := next(iter(got))) else ""
    if row.cells and row.cells[0][0] != col and not pure(row.cells[0][1]) and (_ROW_UNIT_COL.search(name) if name else len(row.cells) == 2):
        return header_unit(row.cells[0][1])
    return ""


def pack(rows: list[Row], cut: bool) -> str:
    return json.dumps({"v": 1, "cut": cut, "rows": [[r.part, r.no, r.text] if r.text is not None else [r.part, r.no, None, [[c, t, int(f)] for c, t, f in r.cells], r.wide] for r in rows]},
                      ensure_ascii=False, separators=(",", ":"))


def unpack(s: str | None) -> tuple[list[Row], bool] | None:
    """不是 pack 写的（空的、坏的）→ None，当没读过。"""
    try:
        return _unpack(s) if s else None
    except (ValueError, KeyError, IndexError, TypeError):
        return None


def _unpack(s: str) -> tuple[list[Row], bool]:
    d = json.loads(s)
    return [Row(r[0], r[1], None, [(c, t, bool(f)) for c, t, f in r[3]], r[4]) if r[2] is None else Row(*r) for r in d["rows"]], d["cut"]


def from_text(text: str) -> list[Row]:
    """图片转写的文字 → 行：带竖线的当表格行，其余一行一条；去掉加粗、标题、列表这些排版符号。"""
    out = []
    for n, line in enumerate(text.replace("\0", "").splitlines(), 1):
        line = re.sub(r"\*\*|__|`", "", re.sub(r"\s+", " ", line)).strip()
        line = re.sub(r"^(?:(?:#{1,6}|[*•]) +|- +(?!\d))", "", line)   # 「- 5 ℃」可能是负号，留着
        if not line or re.fullmatch(r"[|\s:\-]+", line):
            if out and not line:
                continue
            if out and out[-1].text is None:   # 表头下面那条横线：不占行号，免得被当成隔了空行
                out[-1].no = n
            continue
        cells = [c.strip() for c in (line[1:-1] if len(line) > 1 and line[0] == line[-1] == "|" else line).split("|")]   # 只有一头有竖线：那头是个空格子
        out.append(Row(no=n, cells=[(i, c, False) for i, c in enumerate(cells, 1) if c], wide=len(cells)) if len(cells) > 1 else Row(no=n, text=cells[0]))
    return out


# ====================================================================== 一问的全部条目
MISSING = "（见下方附件原文）"
APART = "（原文）"
CALC = {"差": "-", "合计": "+", "比值": "÷", "百分比": "÷", "换算": ""}
_DASH = r"[-‐‑‒–—－﹣]"
_ID = rf"(?:附件?\s*\d+\s*{_DASH}\s*\d+|平\s*\d+|算\s*\d+)"   # 算N：算式套算式时里面那层的结果
_BETWEEN = {"差": r"减去?|[-−–—－]|比", "合计": r"[+＋]|加上?", "比值": r"[÷/]|除以|比", "百分比": r"[÷/]|除以|占"}   # 算式里编号之间可以写的字；写「到」的是范围，不算
_OPEN, _CLOSE = r"[〔\[【｛{〈]", r"[〕\]】｝}〉]"
_SIGN = r"(?:(?<![\d〕])[-−–—－+＋]|零下\s*|(?<!正)负)?"
_HOLE = re.compile(rf"(?P<sign>{_SIGN})(?:{_OPEN}{{1,2}}\s*(?P<in>[^〔〕\n]{{0,8}}?{_ID}[^〔〕\n{{}}]{{0,400}}?|[^〔〕\n]{{0,8}}?{_ID})\s*{_CLOSE}{{1,2}}|(?P<bare>附\s?\d+\s?{_DASH}\s?\d+(?!\d)))")   # 不带括号的只认「附1-7」：「预算 5000 元」「水平 0.7」不是编号
# 编号后面模型自己又写的单位（去掉，以条目为准）。单个字的容易是别的词（「安全」「元件」「A 相」），后面得是标点或结尾才算
_AFTER = re.compile(rf"\s*(?:[（(]\s*)?(?:(?![A-Za-z](?![A-Za-z³²/·%])|[一-鿿](?![一-鿿]))(?:{UNIT_RE.pattern})(?![A-Za-z一-鿿])|(?:千瓦时|兆瓦时|千瓦|兆瓦|兆帕|千帕|[万亿]元|(?=[A-Za-z]{{2}})(?:{UNIT_RE.pattern})(?![A-Za-z]))"
                    rf"|[万亿千百兆]\s*(?:{UNIT_RE.pattern})(?![A-Za-z])|(?:[A-Z]|[元度吨瓦帕万亿千百安伏])(?=\s*(?:[，。,;；、）)\n]|$)))\s*[)）]?")
_ONE = rf"〔\s*({_ID})\s*〕"
_NU = rf"\**\s*{_NUM}\s*(?:%|{UNIT_RE.pattern}(?![A-Za-z]))?\**"
# 模型自己列了算式和结果（「〔附1-1〕+〔附1-2〕= 40430 kWh」）→ 换成让程序算的写法
_SELF = [(re.compile(rf"{_ONE}((?:\s*[+＋]\s*〔\s*{_ID}\s*〕)+)\s*[=＝≈]\s*{_NU}"), lambda m: "〔合计 " + " ".join([m[1], *re.findall(_ID, m[2])]) + "〕"),
         (re.compile(rf"{_ONE}\s*[-−–－]\s*{_ONE}\s*[=＝≈]\s*{_NU}"), lambda m: f"〔差 {m[1]} {m[2]}〕"),
         (re.compile(rf"{_ONE}\s*[÷/]\s*{_ONE}\s*(?:[×*]\s*100\s*%?\s*)?[=＝≈]\s*{_NU}"), lambda m: f"〔{'百分比' if '%' in m[0] else '比值'} {m[1]} {m[2]}〕")]
_LEFT = re.compile(r"〔[^〔〕\n]*[附平算][^〔〕\n]*\d[^〔〕\n]*〕")   # 样子像编号、但认不出来的
_NEST = re.compile(r"(〔[^〔〕\n]*)〔([^〔〕\n]*)〕(?=[^〔〕\n]*(?:〔[^〔〕\n]*〕[^〔〕\n]*)*〕)")   # 〔百分比 附1-1 〔合计 附1-1 附1-2〕〕
_TAIL_NUM = re.compile(rf"(?<![\d.A-Za-z])({_NUM})\s*(%|{UNIT_RE.pattern})?$")
_AGAIN = re.compile(rf"\s*(?:[=＝]\s*{_NU}|(?:[（(]|为|是|即)\s*({_NUM})\s*(?:%|{UNIT_RE.pattern})?\s*[)）]?)")
_SAID = re.compile(rf"(?<![A-Za-z]-)(?<![A-Za-z\d.])({_NUM})\s*(?:(%|{UNIT_RE.pattern}(?![A-Za-z]))|([A-Za-z]+|[多余几]*[万亿千百兆]\s?[^\s\d，。；、（）]{{0,3}}|马力|匹|倍|成(?!为)|折))?")
_GUESS = re.compile(rf"\s*({UNIT_RE.pattern})(?![A-Za-z])((?<=[A-Za-z³²%℃°/])(?!\s*[相组区座栋段号])|(?<=[一-鿿]{{2}})(?<!\d[一-鿿])|(?=左右|以[上下内]|[的和与、多]))?")
_CHAIN = re.compile(rf"{_NUM}(?:\s*(?:[-~～/、×xX*至到]|\.{{2,}})\s*{_NUM})+\s*({UNIT_RE.pattern})(?![A-Za-z])")   # 「0.7~0.8 MPa」「1200×800 mm」：前面的数也是这个单位
_JOINED, _JOIN = re.compile(r"[-−–－+＋×*÷/\d.)）〕]\s*$"), re.compile(r"\s*[-−–－+＋×*÷/]")   # 算式前后还连着别的：不是完整的一条，不改写
_STICKY = re.compile(r"[A-Za-z\d０-９·/²³%％‰]|[.,．]\d|，\d{3}(?!\d)|\s*[万亿千百兆倍](?![一-鿿])")
_squash = lambda x: re.sub(r"\s+", "", x)   # noqa: E731
QUOTE_ROWS = 8
QUOTE_LINE = 300


class Book:
    """一问里能引用的条目。files = [(附件 id, 文件名, 是不是图片, 行)]。"""

    def __init__(self, files):
        self.files, self.by_id, self.cited, self.heads = files, {}, [], []
        self.plat: list[Entry] = []
        self.lock, self.closed = threading.Lock(), False       # 工具在线程池里跑：开始写回答之后（fill），迟到的结果不再收
        self.done: list[tuple[Decimal, str]] = []              # 程序算出来的结果
        self.known: set[tuple[Decimal, str]] = set()                       # 平台工具结果、用户问题里出现过的数（add_known）
        self.stray = ""                                        # 换完之后，模型自己写的那部分（占位符都去掉）：评测数「占位符之外的数字」用
        for k, (_, _, _, rows) in enumerate(files):
            heads = headers(rows)
            self.heads.append(heads)
            n = 0
            for i, r in enumerate(rows):
                for col, text, num, unit in self._split(r, heads[i]):
                    n += 1
                    e = Entry(f"附{k + 1}-{n}", text, i, k, col, heads[i].get(col, ""), num, unit)
                    self.by_id[e.id] = e
        self.at = {}
        for e in self.by_id.values():
            self.at.setdefault((e.file, e.row), []).append(e)

    @staticmethod
    def _split(r: Row, head) -> list[tuple[int, str, Decimal | None, str]]:
        out = []
        if r.text is not None:
            for c, (a, b) in enumerate(spans(r.text)):
                p = r.text[a:b]
                if re.search(r"\d", nfkc(p)) and len(p) <= MAX_ENTRY:
                    out.append((c, p, *number_in(p)))
            return out or ([(0, r.text, None, "")] if len(r.text) <= MAX_ENTRY else [])
        for col, text, hidden in r.cells:
            if pure(text):
                unit = "" if hidden else cell_unit(r, col, head)
                out.append((col, join(text.strip(), unit), usable(dec(text)), unit))
            elif re.search(r"\d", nfkc(text)) and len(text) <= MAX_ENTRY and "|" not in text:
                out.append((col, text, *number_in(text)))
        return out

    # ------------------------------------------------------------------ 给模型看
    def prompt_text(self, k: int) -> str:
        """第 k 个附件的内容，每个能引用的数后面标编号。内容里仿写的编号、边界换掉。"""
        safe = lambda s: re.sub(r"附件(开始|结束)", r"附件·\1", s).replace("程序附注", "附注").replace("〔", "(").replace("〕", ")")  # noqa: E731
        out, part = [], None
        for i, r in enumerate(self.files[k][3]):
            if r.part != part and r.part:
                out.append(f"[{safe(r.part)}]")
            part, here = r.part, {e.col: e for e in self.at.get((k, i), [])}
            tag = lambda c, s: f"{safe(here[c].text)}〔{here[c].id}〕" if c in here else safe(s)  # noqa: E731
            if r.text is None:
                out.append(" | ".join(tag(c, t) for c, t, _ in r.cells))
            elif len(here) == 1 and 0 in here and here[0].text == r.text:
                out.append(tag(0, r.text))
            else:
                line, at = "", 0
                for c, (_, end) in enumerate(spans(r.text)):
                    if c in here:
                        line, at = line + safe(r.text[at:end]) + f"〔{here[c].id}〕", end
                out.append(line + safe(r.text[at:]))
        return "\n".join(out)

    def add_platform(self, value, unit: str) -> str:
        """平台工具结果里的一个数 → 编号。"""
        num = Decimal(str(value))
        with self.lock:
            e = Entry(f"平{len(self.plat) + 1}", join(show(num), unit), num=usable(num), unit=unit)
            if not self.closed:
                self.plat.append(e)
                self.by_id[e.id] = e
        return e.id

    # ------------------------------------------------------------------ 换占位符
    def fill(self, answer: str) -> str:
        """模型的话里的编号换成条目里的值；算式换成算好的结果；编号不存在、写坏了 → MISSING。只换一遍，换上去的字不再看。"""
        with self.lock:
            self.closed = True
        answer = re.sub(r"(?<=\S)[ \t\u3000\xa0]{2,}", " ", answer)
        answer = re.sub(r"\s*\n\s*\n\s*", "\n\n", answer) if len(answer) < 20000 else answer[:20000]
        answer = re.sub(r"\*\*\s*(〔[^〔〕\n]*〕)\s*\*\*", r"\1", answer)
        for rx, to in _SELF:
            answer = rx.sub(lambda m, to=to: m[0] if _JOINED.search(answer[max(0, m.start() - 3):m.start()]) or _JOIN.match(answer, m.end()) else to(m), answer)
        while _NEST.search(answer):
            answer = _NEST.sub(lambda m: m[1] + self._inner(m[2]), answer, count=1)
        out, stray, at = [], [], 0
        for m in _HOLE.finditer(answer):
            if m.start() < at:
                continue
            before, sign = answer[at:m.start()], (m["sign"] or "").strip()
            got, num, calc = self._value(m["in"] or m["bare"]) or (MISSING, None, False)
            if sign and sign in "-−–—－+＋":
                if re.search(r"(?:^|\n)\s*$", answer[:m.start()]):   # 行首的横线是列表
                    before += "- "
                elif re.search(r"[\d〕]\s*$", answer[:m.start()]):    # 「〔附1-1〕 - 〔附1-2〕」：是减号或范围，留着
                    before += sign
            at = m.end()
            if out and not before:
                before = "、"
            before, wrapped = self._merge(before, got, num, answer[at:at + 1])
            at += wrapped
            before = _LEFT.sub(MISSING, before)
            stray.append(before)
            if re.search(r"(?:^|\n)\s*\d+[.．]$", before):
                before += " "
            elif re.search(r"[\d０-９]$", before) or re.search(r"[\d０-９][.,．]$", before) and got[0].isdigit() or before[-1:] == "，" and re.search(r"\d，$", before) and re.match(r"\d{3}(?!\d)", got):   # 前后紧挨着别的数字、字母：隔开，免得连成另一个数、另一个单位
                before += APART
            if got != MISSING and re.search(r"[\d)）%‰℃³²A-Za-z时瓦帕元度]$", got) and (u := _AFTER.match(answer, at)) and not COUNT_RE.fullmatch(u[0].strip()):
                at = u.end()   # 模型在编号后面自己又写了单位：以条目为准，去掉
            elif num is not None and not calc and got[-1:].isdigit() and (u := _GUESS.match(answer, at)) and not COUNT_RE.fullmatch(u[1]):   # 原文没写单位，模型补了一个
                if u[2] is not None:
                    at = u.end(1)
                else:   # 分不清是单位还是别的词（「68 A 相」）：留着，按它自己写的数去核对
                    stray.append(f"{show(num)} {u[1]}")
            if (u := _AGAIN.match(answer, at)) and (calc if u[1] is None else num is not None and dec(u[1]) == num):
                at = u.end()   # 又写了一遍结果、又在括号里写了一遍数
            if _STICKY.match(answer, at) and not _HOLE.match(answer, at):
                got += APART
            out += [before.translate({ord("〔"): None, ord("〕"): None}), got]
        rest = re.sub(r"〔[^〕\n]*(?=\n|$)", MISSING, answer[at:])   # 被截断的半个编号
        rest = _LEFT.sub(MISSING, rest)
        stray.append(rest)
        self.stray = "\n".join(stray)
        self._link()
        done = "\n".join(x if x.count("**") % 2 == 0 else x.replace("**", "") for x in "".join([*out, rest.translate({ord("〔"): None, ord("〕"): None})]).split("\n"))   # 去掉重复的字时可能只剩半边加粗
        return re.sub(rf"(?:{re.escape(MISSING)}[、，\s]*){{2,}}", MISSING, done)

    def _inner(self, text: str) -> str:
        """算式里套的那一层：先算好，当一个条目用；算不了 → 不存在的编号，外面那层也就不算。"""
        if re.fullmatch(rf"\s*{_ID}\s*", text):
            return text
        had = len(self.done)
        self._value(text)
        if len(self.done) == had:
            return "算0"
        num, unit = self.done[-1]
        e = Entry(f"算{had + 1}", join(show(num), unit), num=num, unit=unit)
        self.by_id[e.id] = e
        return e.id

    @staticmethod
    def _merge(before: str, got: str, num: Decimal | None, nxt: str) -> tuple[str, int]:
        """模型常把数写一遍再跟一个编号（「37 kW〔附1-3〕」「排气温度 112 ℃（〔附1-4〕）」）：去掉它写的那遍，只留条目里的。
        「额定功率是」+「额定功率 37 kW」同样去掉前面重复的字。返回 (前面的话, 要跳过几个字：连括号一起去掉时是 1)。"""
        if got == MISSING:
            return before, 0
        whole = _squash(got)

        def same(text: str, label: bool) -> str | None:
            text = re.sub(r"[\s*]+$", "", text)
            if (m := _TAIL_NUM.search(text)) and num is not None and abs(dec(m[1])) == abs(num) and not COUNT_RE.fullmatch(m[2] or ""):
                text, hit = re.sub(r"(?:(?<!\d)[-−–－+]|零下|(?<!正)负)\s*$", "", text[:m.start()]), True
            else:
                hit = False
            head = re.sub(r"\s*(?:是|为|[:：])?\s*$", "", text) if label else text
            for n in range(min(len(head), MAX_ENTRY + 10), 1, -1):
                x = head[-n:]
                q = _squash(x)
                if len(q) < 2 or x[0].isspace() or "\n" in x or x[0].isdigit() and head[-n - 1:-n] and re.match(r"[\d.,A-Za-z]", head[-n - 1:-n]):
                    continue
                if (whole.startswith(q) and (label or q == whole or hit)) or whole.endswith(q) and re.search(r"\d", q):
                    return head[:-n]
            return text if hit else None
        if before[-1:] in ("（", "(") and nxt in ("）", ")") and (cut := same(before[:-1], False)) is not None:
            return cut, 1
        cut = same(before, True)
        return (before if cut is None else cut), 0

    # ------------------------------------------------------------------ 模型自己写的数
    def add_known(self, v, unit: str = "") -> None:
        """平台工具结果、用户的问题里出现过的数（带单位，不知道单位的记空）：模型照着写不算自己编的。"""
        if self.closed:
            return
        if isinstance(v, dict):
            unit = v["unit"] if isinstance(v.get("unit"), str) else unit
            for k, x in v.items():
                own = next((u for w, u in (("kwh", "kWh"), ("pct", "%"), ("mpa", "MPa"), ("_kw", "kW")) if w in str(k).lower()), None)
                self.add_known(x, own or (unit if k in _VALUE_KEYS else ""))
        elif isinstance(v, (list, tuple)):
            for x in v:
                self.add_known(x, unit)
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf"):
            self.known.add((abs(Decimal(str(v))), unit))
        elif isinstance(v, str):
            v = re.sub(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}:\d{2}(?::\d{2})?", " ", nfkc(v))   # 时间不是读数
            self.known |= {(abs(dec(m[1])), m[2] or m[3] or "") for m in _SAID.finditer(v)}

    def said(self, harmless=()) -> list[tuple[str, Decimal, str, str]]:
        """模型没用编号、自己写的数：[(原话, 数, 单位, 认不出的单位)]。harmless = 不算读数的写法（日期、序号）。计数（3 条、2 台）和不带单位的一位数不算。"""
        text = re.sub(r"(?m)^\s*\d{1,2}\s*[.、)）](?!\d)", " ", nfkc(self.stray))
        for p in harmless:
            text = p.sub(" ", text)
        out = []
        for m in _SAID.finditer(text):
            unit, word = m[2] or "", m[3] or ""
            if COUNT_RE.fullmatch(unit) or not unit and not word and len(m[1].lstrip("+-")) < 2:
                continue
            out.append((m[0].strip(), abs(dec(m[1])), unit, word))
        return out

    def own(self, harmless=()) -> list[str]:
        """其中附件、平台、问题里都没有的（单位对不上也算没有）：回答下面点名说明是 AI 自己写的。"""
        have = {(abs(dec(m[1])), m[2] or m[3] or "") for *_, rows in self.files for r in rows for m in _SAID.finditer(nfkc(r.plain()))}
        for k, (*_, rows) in enumerate(self.files):
            for r, head in zip(rows, self.heads[k]):
                have |= {(abs(dec(x)), m[1]) for m in _CHAIN.finditer(nfkc(r.plain())) for x in re.findall(_NUM, m[0])}
                have |= {(abs(dec(x)), u) for c, t, _ in r.cells if (u := header_unit(head.get(c, ""))) for x in re.findall(_NUM, nfkc(t))}
        have |= {(abs(e.num), e.unit) for e in self.by_id.values() if e.num is not None} | {(abs(n), u) for n, u in self.done}

        def ok(n, unit, word):
            if word:
                return (n, word) in have or (n, word) in self.known
            if not unit:
                return any(n == k for k, _ in have | self.known)
            return any(n == k and factor(unit, u) == 1 for k, u in have) or any(n == k and (not u or factor(unit, u) == 1) for k, u in self.known)
        return list(dict.fromkeys(t for t, n, u, w in self.said(harmless) if not ok(n, u, w)))

    def _link(self) -> None:
        """模型没写编号、但写的数或代码只在附件一行里有：那一行也算用到的，摆出来好对。"""
        rows: dict[tuple[str, str], set] = {}
        text = nfkc(self.stray)
        for t in {*re.findall(r"(?<![A-Za-z\d])(?:[A-Za-z]{1,4}[-_]?\d{2,5}|0\d{1,5})(?![A-Za-z\d.])", text), *(show(n) for _, n, *_ in self.said())}:
            hit = [e for e in self.by_id.values() if e.file >= 0 and re.search(rf"(?<![A-Za-z\d.]){re.escape(t)}(?![A-Za-z\d])" if t[0].isalpha() or t[0] == "0" and t.isdigit() else rf"(?<![A-Za-z\d.]){re.escape(t)}(?!\d|\.\d)", nfkc(e.text).replace(",", ""))]
            if hit and len({(e.file, e.row) for e in hit}) == 1:
                self.cited += [e for e in hit if e not in self.cited]

    def _value(self, inner: str) -> tuple[str, Decimal | None, bool] | None:
        """占位符里的内容 → (换成什么, 其中的数, 是不是算出来的)；不是引用、编号不存在 → None。"""
        ids = [re.sub(_DASH, "-", re.sub(r"\s", "", x)).replace("附件", "附") for x in re.findall(_ID + r"(?!\d)", inner)]
        head = re.split(_ID, inner, maxsplit=1)[0].strip(" :：")
        es = [self.by_id.get(i) for i in ids]
        if not ids or None in es:
            return None
        if head and head not in CALC or head and head != "换算" and (t := re.split(_ID, inner)[-1].strip(" ，,、；;。")) and not is_unit(t):
            return None
        self.cited += [e for e in es if e not in self.cited]
        if not head:
            rest = re.sub(_ID, "", inner)
            return ("、".join(e.text for e in es), es[0].num if len(es) == 1 else None, False) if re.fullmatch(r"[\s、，,和;；]*", rest) else None
        if any(not re.fullmatch(rf"[\s、，,;；和与跟]*(?:{_BETWEEN.get(head, '')})?\s*", x) for x in re.split(_ID, inner)[1:-1]):   # 「合计 附1-2 到 附1-24」：不能只加头尾
            return None
        tail = re.split(_ID, inner)[-1].strip(" ，,到成为换算→>")
        had = len(self.done)
        try:
            text = self.calc(head, es, tail)
        except ArithmeticError:
            text = "、".join(e.text for e in es) + "（不能直接算）"
        return text, self.done[-1][0] if len(self.done) > had else None, True

    def calc(self, op: str, es: list[Entry], to: str = "") -> str:
        """算好并把算式写出来（谁减谁、谁除以谁看得见）。单位不同又换不了、有的数不能算 → 并排摆出，不算。"""
        side = "、".join(e.text for e in es)
        if any(e.num is None for e in es) or len(es) < (1 if op == "换算" else 2) or op != "合计" and op != "换算" and len(es) != 2:
            return f"{side}（不能直接算）"
        if op == "换算":
            to = "kgf/cm²" if re.fullmatch(r"公斤力?(?:/平方厘米)?|kgf?", to) and factor(es[0].unit, "Pa") else to   # 口头说的「几公斤压力」
            if len(es) != 1 or not is_unit(to) or (f := factor(es[0].unit, to)) is None:
                return f"{side}（没有换算）"
            v = es[0].num * f
            res = show(v) if len(show(v)) <= 12 else show(v, 2)
            self.done.append((Decimal(res), to))
            return f"{self._term(es[0])} {'=' if Decimal(res) == v else '≈'} {join(res, to)}（按原文换算）"
        unit = es[0].unit
        fs = [factor(e.unit, unit) for e in es]
        if None in fs:
            return f"{side}（单位不同，没有换算）"
        if not unit and len({(e.file, e.row >= 0 and self.files[e.file][3][e.row].part, e.head, -1 if e.row >= 0 and self.files[e.file][3][e.row].text is not None else e.col) for e in es}) > 1:
            return f"{side}（原文没写单位，没有算）"
        nums = [e.num * f for e, f in zip(es, fs)]
        note = "（按原文算的）"
        if op in ("差", "合计"):
            total = nums[0] - nums[1] if op == "差" else sum(nums)
            self.done.append((total, unit))
            sign = " − " if op == "差" else " + "
            left = sign.join(self._term(e, i > 0) for i, e in enumerate(es)) if len(es) <= 4 else f"{len(es)} 项合计"
            return f"{left} = {join(show(total), unit)}{note}"
        if nums[1] == 0:
            return f"{side}（除数是 0，不能算）"
        q = nums[0] / nums[1] * (100 if op == "百分比" else 1)
        res = show(q, 1 if op == "百分比" else 2)
        self.done.append((Decimal(res), "%" if op == "百分比" else ""))
        eq = "=" if Decimal(res) == q else "≈"
        return f"{self._term(es[0])} ÷ {self._term(es[1], True)} {eq} {res}{'%' if op == '百分比' else ''}{note}"

    @staticmethod
    def _term(e: Entry, inner: bool = False) -> str:
        t = join(show(e.num), e.unit)
        return f"({t})" if inner and e.num < 0 else t

    # ------------------------------------------------------------------ 回答下面的原文
    def quotes(self) -> list[dict | None]:
        """每个附件摆哪几行（和 files 同序）：被引用的整行，表格带列名；一条都没引用就摆各附件的前几行。只在行边界断。"""
        want = [sorted({e.row for e in self.cited if e.file == k}) for k in range(len(self.files))]
        cited = any(want)
        used = sum(1 for w in want if w) if cited else len(self.files)
        most = max(2, QUOTE_ROWS // max(1, used))
        out = []
        for k, (_, _, image, rows) in enumerate(self.files):
            idx = want[k] if cited else [i for i in range(len(rows)) if not self._is_head(k, i)][:most] or list(range(len(rows)))[:most]
            if not idx:
                out.append(None)
                continue
            on = {(e.row, e.col) for e in self.cited if e.file == k}
            total = len(idx) if cited else len(rows)
            out.append({"image": image, "cited": cited, "more": max(0, total - len(idx[:most])), "rows": [self._show(k, i, on) for i in idx[:most]]})
        return out

    def _is_head(self, k: int, i: int) -> bool:
        nxt = self.heads[k][i + 1] if i + 1 < len(self.heads[k]) else {}
        r = self.files[k][3][i]
        return r.text is None and bool(nxt) and not self.heads[k][i] and nxt == {c: t for c, t, _ in r.cells}

    def _show(self, k: int, i: int, on: set) -> dict:
        r, head = self.files[k][3][i], self.heads[k][i]
        base = {"part": r.part, "no": r.no}
        if r.text is None and len(r.plain()) > QUOTE_LINE:   # 列很多、某格很长：摆第一格、用到的那几格和前后各一格，都是整格
            near = {c + d for (j, c) in on if j == i for d in (-1, 0, 1)}
            keep = [x for n, x in enumerate(r.cells) if n == 0 or x[0] in near or not near and n < 6]
            return {**base, "part_of_line": True, "cells": [{"head": head.get(c, ""), "text": t, "on": (i, c) in on} for c, t, _ in keep]}
        if r.text is None:
            return {**base, "cells": [{"head": head.get(c, ""), "text": t, "on": (i, c) in on} for c, t, _ in r.cells]}
        if len(r.text) <= QUOTE_LINE:
            return {**base, "text": r.text}
        ps = pieces_of(r.text)  # 很长的一段：摆引用的短句和前后各一句
        keep = {c + d for j, c in on if j == i for d in (-1, 0, 1)} or {0, 1, 2}
        return {**base, "text": " … ".join(p for c, p in enumerate(ps) if c in keep), "part_of_line": True}
