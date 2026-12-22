"""P2-11b 找设备：按用户说的词，在一个站的设备清单里打分排序（规划 phase2-model-ai.md 2.4 节；原始规划 4.5）。纯函数，不连库：
取清单在 api_devfind.py，P2-12b 再包成问答工具。一个站几十到几百台设备，直接在程序里比，不给库加扩展。

比什么：每台设备的「词条」——名称、别名（手工 + 学来的）、位号是「认人」的词条，分数照算；类型中文名、型号、区域路径上的
每一级是「描述」词条，打折（同类型、同区域的设备往往不止一台，只凭它们不该排第一）。
怎么比（两种取高的）：
  1. 整句比一个词条：完全一致 1.0；拼音全拼 / 首字母一致 0.9（用户直接打拼音）；同音（拼音相同字不同，输入法打错字最常见）0.88；
     词是词条的一部分（「空压」→「1 号空压机」、拼音只打了一段）0.45–0.6，单凭它不会 unique；错别字（编辑距离，相似度 ≥ FUZZY、长度最多差 1，且两边的数字必须一样）≤ 0.85。
  2. 拼句：词条整段出现在句子里（「3 号车间的空压机」= 区域「3 号车间」+ 类型「空压机」），按词条盖住了句子的多少算分，上限 0.95；
     句子里有没被盖住的数字（「2号总进线电表」「冷却塔2」：站里没有这个编号）时压到 SURE 以下，要反问。
归一（两边都做）：别名的归一（devalias.norm：全角转半角、ASCII 小写）→「#1」当「1号」、其余「#」当「号」→ 去空白、标点和「的」→ 中文数字转阿拉伯数字
（「二号」「两号」→「2号」，「十二」→「12」；只认「十」「百」两级，「三百五」这类省略说法不支持）→ 去掉数字前导零（「02」→「2」）→ 去掉数字后面的「号」（「3号车间」「3车间」一样）。
拼音按原字、数字转换后、阿拉伯数字读成中文各算一份（「一号冷机」打 yhlj 或 1lj，「2号空压机」打 2hkyj、ehkyj 或 erhaokongyaji 都行）；
超过 PY_MAX 个字的词条不算拼音（长别名多时拼音和编辑距离会占满 CPU）。副作用：名称里不当数字用的「一 / 三 / 百」（三通阀、百叶窗）也会转，
两边一起转所以中文照样对得上，只是「3通阀」也会算完全一致。数字两边不能接着别的数字（「3号车间」不算出现在「13号车间」里）。
名称 / 别名带括号说明的（「1# 空压机（75 kW 定频）」），去掉括号那段带编号时另算一个词条，权重 CORE（12/12 线上补）。
同义词（P2-12b 演示补）：「空气压缩机」「压缩机」归一成「空压机」（_base 里换，两边都换；拼音另按原字算一份，原名的拼音 / 首字母不失效）。「N号机」「N#机」（归一后「N机」，
只有编号和「机」）：名称 / 别名归一后以同一编号开头、以「机」结尾的算说中（SERIAL_MACHINE 分，够 unique；1 号空压机和 1 号冷机都在时照样反问）。
认定（pick，问答用）：打分之上再按「说的是哪类设备」过滤、只剩一个时直接认，规则见 pick。
歧义（verdict）：没有候选 → none；第一名不到 SURE，或前两名差不到 CLOSE → ambiguous（问答要反问、列候选让用户点）；否则 unique。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from . import devalias

MIN_SCORE = 0.45      # 低于这个分不算候选
SURE = 0.65           # 第一名低于这个分：不够把握，按歧义处理（高于描述词条完全一致的 0.6：只说「1号楼」「空压机」不算认准了）
CLOSE = 0.1           # 前两名差不到这个数：按歧义处理
LIMIT = 5             # 默认最多返回几个候选
MAX_Q = 40            # 用户的词最多几个字（同别名上限）

# 词条类别 → 权重。identity 三类是「认人」的；其余是描述
WEIGHT = {"name": 1.0, "alias": 1.0, "code": 1.0, "model": 0.7, "type": 0.6, "area": 0.6}
COVER_DESC = 0.85     # 拼句时描述词条盖住的字按这个折算
COVER_MAX = 0.95
PART_MAX = 0.6        # 只说中一部分（contains、拼音片段）的最高分：低于 SURE
UNSURE = 0.6          # 句子里有没盖住的数字时，分数压到这里（低于 SURE）
PY_MAX = 20           # 超过这么多字的词条不算拼音
SERIAL_MACHINE = 0.7  # 「2号机」对「2号空压机」：高于 SURE，低于完全一致
FUZZY = 0.65          # 错别字：相似度（1 - 编辑距离 / 较长的长度）至少这么多，且长度最多差 1 个字（错字、多一个或少一个字）


@dataclass(frozen=True)
class Device:
    """一台设备的可比信息（api_devfind.load_devices 从库里取；测试直接造）。"""
    id: int
    code: str                                   # 位号
    name: str
    aliases: tuple[str, ...] = ()
    type_name: str = ""                         # 类型中文名（device_types.DEVICE_TYPES）
    model: tuple[str, ...] = ()                 # 型号号、型号名、品牌（有几样给几样）
    area_path: tuple[str, ...] = ()             # 所在区域从上到下（station_area），例：("1 号楼", "3 号车间")
    measures: int | None = None                 # 它计量的是哪台设备（电表 → 空压机），device.measures_device_id


@dataclass(frozen=True)
class Candidate:
    device: Device
    score: float
    reasons: tuple[dict, ...] = field(default_factory=tuple)   # [{field, match, text}]：命中了哪个词条、怎么命中的


# ---------- 归一 ----------
_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_RUN = re.compile("[零〇一二两三四五六七八九十百]+")
_DROP = re.compile(r"[\s\W_的]+")             # 空白、标点、下划线和「的」（\W 不含中文和数字）
_LEAD0 = re.compile(r"(?<!\d)0+(?=\d)")
_HAO = re.compile(r"(?<=\d)号")
_SYNONYMS = (("空气压缩机", "空压机"), ("压缩机", "空压机"))
_SERIAL = re.compile(r"(\d+)机")
_HASH_N = re.compile(r"(?<![0-9A-Za-z])#\s*(\d+)")


_CN_OF = "零一二三四五六七八九"


def _num_cn(m: re.Match) -> str:
    """阿拉伯数字 → 中文读法（1 → 一、12 → 十二、20 → 二十、105 → 一百零五）；四位以上逐位读。"""
    n = m.group()
    if len(n) > 3 or (len(n) > 1 and n[0] == "0"):
        return "".join(_CN_OF[int(c)] for c in n)
    v = int(n)
    h, t, u = v // 100, v // 10 % 10, v % 10
    out = (_CN_OF[h] + "百") if h else ""
    if t:
        out += ("" if (t == 1 and not h) else _CN_OF[t]) + "十"
    elif h and u:
        out += "零"
    if u or not out:
        out += _CN_OF[u]
    return out


def _cn_num(run: str) -> str:
    """一段中文数字 → 阿拉伯数字串。带「十 / 百」的按数值算（十二 → 12、二十 → 20、一百零五 → 105）；不带的逐位转（二零二六 → 2026）。"""
    if "十" not in run and "百" not in run:
        return "".join(str(_CN_DIGIT[ch]) for ch in run)
    total = cur = 0
    for ch in run:
        if ch == "十":
            total, cur = total + (cur or 1) * 10, 0
        elif ch == "百":
            total, cur = total + (cur or 1) * 100, 0
        else:
            cur = _CN_DIGIT[ch]
    return str(total + cur)


def _base(s: str, syn: bool = True) -> str:
    """归一的前半段（不转数字）：拼音另按它算一份，「三通阀」「一号冷机」的首字母才是 stf、yhlj。
    syn=False 不换同义词：拼音按原字也算一份（「螺杆压缩机」打 lgysj 照样能找到）。"""
    s = _HASH_N.sub(r"\1号", devalias.norm(s or "")).replace("#", "号")   # 「#1」同「1#」「1号」
    for a, b in _SYNONYMS if syn else ():
        s = s.replace(a, b)
    return _DROP.sub("", s)


@lru_cache(maxsize=16384)
def key_hao(s: str) -> str:
    """归一但保留数字后面的「号」：错别字的编辑距离和首字母（「1号冷机」1hlj）用它，「号」也算一个字。"""
    return _LEAD0.sub("", _CN_RUN.sub(lambda m: _cn_num(m.group()), _base(s)))


@lru_cache(maxsize=16384)
def key(s: str) -> str:
    """比对用的归一形式（见模块说明）。"""
    return _HAO.sub("", key_hao(s))


@lru_cache(maxsize=16384)
def pinyin(k: str) -> tuple[str, str]:
    """归一后的串 → (全拼, 首字母)，都是连写小写；非中文部分（字母、数字）原样保留。"""
    from pypinyin import Style, lazy_pinyin   # 词典较大，用到时才加载
    full = "".join(lazy_pinyin(k)).lower()
    ini = "".join(lazy_pinyin(k, style=Style.FIRST_LETTER, strict=False)).lower()
    return full, ini


_ASCII = re.compile(r"[a-z0-9]+")
_CJK = re.compile(r"[㐀-鿿]")
_DIGITS = re.compile(r"\d+")


def _occurs(t: str, k: str) -> list[int]:
    """t 在 k 里出现的起点；数字开头 / 结尾的不能紧挨别的数字（「3号」不算在「13号」里）。"""
    out, i = [], k.find(t)
    while i >= 0:
        j = i + len(t)
        if not (t[0].isdigit() and i > 0 and k[i - 1].isdigit()) and not (t[-1].isdigit() and j < len(k) and k[j].isdigit()):
            out.append(i)
        i = k.find(t, i + 1)
    return out


def _lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _ratio(a: str, b: str) -> float:
    return 1 - _lev(a, b) / max(len(a), len(b))


_PAREN = re.compile(r"[（(][^（）()]*[)）]")
_MARK = re.compile(r"(?:\d+|[零〇一二两三四五六七八九十百]+)\s*号")   # 编号：「1号 / 1# / 一号 / #1」（_base 已把「#1」换成「1号」）。
# 「三通阀」的「三」、「UPS」「DN50阀门」这类字母 / 规格都不算（Codex r2、r3）：去括号后只剩泛称的不另算词条
CORE = 0.85           # 去掉括号那段的名称 / 别名：够 unique，又比说全名的低一个 CLOSE 以上（「1# 空压机」和「1# 空压机（备用）」都在时全名那台胜出）


def _core(t: str) -> str:
    """去掉括号里的补充说明：「1# 空压机（75 kW 定频）」→「1# 空压机」（12/12 线上：用户说「1号空压机」，名称带规格时只算部分说中、要点选）。"""
    return _PAREN.sub("", t).strip() if t else ""


def _terms(d: Device) -> list[tuple[str, str, str, float]]:
    """(类别, 原文, 归一, 权重)；归一后为空的不要。名称、别名带括号说明的，去掉括号的那段另算一个同类词条，权重 CORE；
    只在剩下那段带「N号 / N# / 一号 / #N」编号时算：「空压机（备用）」「UPS（备用）」剩下的是泛称，不能凭它认定一台（Codex r1–r3）。
    取舍（Fable 裁定）：括号里写的是位置（「1号空压机（2号楼）」）、同站另有「3号楼1号空压机」时，问「1号空压机」会选前者。"""
    raw = [("name", d.name), ("code", d.code), *(("alias", a) for a in d.aliases), ("type", d.type_name),
           *(("model", m) for m in d.model), *(("area", a) for a in d.area_path)]
    out, seen = [], set()
    for f, t in raw:
        if t and (k := key(t)) and (f, k) not in seen:
            seen.add((f, k))
            out.append((f, t, k, WEIGHT[f]))
    for f, t in raw:
        if (f in ("name", "alias") and (c := _core(t)) and c != t and (k := key(c)) and _MARK.search(_base(c, syn=False))
                and (f, k) not in seen):
            seen.add((f, k))
            out.append((f, c, k, CORE))
    return out


def _part(n: int, total: int) -> float:
    """只说中一部分：0.45 起、按说中的比例往上加，到不了 PART_MAX（单凭它不判 unique）。"""
    return 0.45 + (PART_MAX - 0.45) * n / total * 0.99


def _direct(q: str, t: str, q_raw: str, text: str) -> tuple[float, str] | None:
    """整句 q 比一个词条 t（都已归一；q_raw、text 是原文）：返回 (未加权的分, 命中方式)。"""
    if q == t:
        return 1.0, "exact"
    if (m := _SERIAL.fullmatch(q)) and t.endswith("机") and len(t) > len(q) and _occurs(m.group(1), t)[:1] == [0]:
        return SERIAL_MACHINE, "contains"   # 「2号机」：编号在开头、以「机」结尾的名称 / 别名
    best: tuple[float, str] | None = None

    def take(s: float, how: str):
        nonlocal best
        if best is None or s > best[0]:
            best = (s, how)

    short = len(t) <= PY_MAX
    if short and _ASCII.fullmatch(q) and not q.isdigit() and _CJK.search(t):   # 用户直接打的拼音 / 首字母
        # 拼错（pinyin_fuzzy）只比第一份：编号还是阿拉伯数字，能要求两边数字一样（erhao… 不会拼错成 yihao…）
        # 三份拼音：数字转换后（2kyj）、原字（「2号空压机」2hkyj、「一号冷机」yhlj）、阿拉伯数字读成中文（ehkyj / erhaokongyaji）
        base, raw = _base(text), _base(text, syn=False)   # 同义词换过的和原字的拼音都算，取高的
        forms = dict.fromkeys((pinyin(key_hao(text)), pinyin(base), pinyin(_DIGITS.sub(_num_cn, base)),
                               pinyin(raw), pinyin(_DIGITS.sub(_num_cn, raw))))
        for n, (py, ini) in enumerate(forms):
            if q in (py, ini):
                take(0.9, "pinyin" if q == py else "initials")
            elif len(q) >= 2:
                for form, how in ((py, "pinyin"), (ini, "initials")):
                    if (len(q) >= 4 or how == "initials") and _occurs(q, form):
                        take(_part(len(q), len(form)), how)
                if (n == 0 and len(q) >= 5 and abs(len(q) - len(py)) <= 0.25 * max(len(q), len(py))
                        and _DIGITS.findall(q) == _DIGITS.findall(py) and (r := _ratio(q, py)) >= 0.75):
                    take(0.8 * r, "pinyin_fuzzy")
    elif short and _CJK.search(q) and pinyin(q)[0] == pinyin(t)[0]:   # 同音错字
        take(0.88, "homophone")
    if (len(q) >= 2 or q.isdigit()) and _occurs(q, t):
        take(_part(len(q), len(t)), "contains")
    q1, t1 = key_hao(q_raw), key_hao(text)
    if (min(len(q1), len(t1)) >= 2 and abs(len(q1) - len(t1)) <= 1 and _DIGITS.findall(q1) == _DIGITS.findall(t1)
            and (r := _ratio(q1, t1)) >= FUZZY):
        take(0.85 * r, "fuzzy")
    return best


def score(q_raw: str, d: Device) -> tuple[float, tuple[dict, ...]]:
    """一台设备的分（0–1）和命中原因。"""
    q = key(q_raw)
    if not q:
        return 0.0, ()
    terms = _terms(d)
    best, why = 0.0, ()
    for f, text, t, wt in terms:
        hit = _direct(q, t, q_raw, text)
        if hit and (s := hit[0] * wt) > best:
            best, why = s, ({"field": f, "match": hit[1], "text": text},)
    # 拼句：词条整段出现在句子里，按盖住的字算
    cover = [0.0] * len(q)
    used: list[dict] = []
    for f, text, t, wt in terms:
        if len(t) < 2 or t == q:          # 整句就是这个词条：上面按「完全一致」算过（描述词条打了折，这里不能绕过）
            continue
        w = 1.0 if wt == 1.0 else COVER_DESC
        spots = _occurs(t, q)
        if spots:
            for i in spots:
                for j in range(i, i + len(t)):
                    cover[j] = max(cover[j], w)
            if not any(u["field"] == f and u["text"] == text for u in used):
                used.append({"field": f, "match": "part", "text": text})
    s = COVER_MAX * sum(cover) / len(q)
    if any(ch.isdigit() and not cover[i] for i, ch in enumerate(q)):   # 说了编号但没对上
        s = min(s, UNSURE)
    if s > best + 1e-9:
        best, why = s, tuple(used)
    return round(best, 3), why


def find(q: str, devices: list[Device], limit: int | None = LIMIT) -> list[Candidate]:
    """候选：分数 ≥ MIN_SCORE，按分数从高到低，同分按名称、位号、id；最多 limit 个（None = 全部）。"""
    out = []
    for d in devices:
        s, why = score(q, d)
        if s >= MIN_SCORE:
            out.append(Candidate(d, s, why))
    out.sort(key=lambda c: (-c.score, c.device.name, c.device.code, c.device.id))
    return out[:limit]


def verdict(cands: list[Candidate]) -> str:
    """none = 没找到；ambiguous = 第一名不够把握或前两名接近（要反问）；unique = 可以直接用第一名。"""
    if not cands:
        return "none"
    if cands[0].score < SURE or (len(cands) > 1 and cands[0].score - cands[1].score < CLOSE):
        return "ambiguous"
    return "unique"


def is_ambiguous(cands: list[Candidate]) -> bool:
    """P2-12b 用：没找到或拿不准都不出答案，把候选列给用户点。"""
    return verdict(cands) != "unique"


# ---------- 按类型认定（问答用）----------
METER = "电表"
# 类型中文名 → 用户的说法（都已是归一后的写法）。「泵」只在整句就是它（可带编号）时算，「热泵」「真空泵」不是水泵
_TYPE_WORDS = {"空压机": ("空压机",), "冷机": ("冷机", "冷机组", "冷水机", "冷水机组", "冷冻机", "冷冻机组"), "水泵": ("水泵",),
               "冷却塔": ("冷却塔", "冷塔", "凉水塔"), METER: (METER, "电能表", "电度表"), "流量计": ("流量计",),
               "压力变送器": ("压力变送器",), "温湿度传感器": ("温湿度传感器",)}
_WORD_TYPE = {w: t for t, ws in _TYPE_WORDS.items() for w in ws}
_TYPE_RE = re.compile("(" + "|".join(sorted(_WORD_TYPE, key=len, reverse=True)) + r")\d*$")   # 类型词要在最后（后面最多跟编号）：「空压机冷却泵」「空压机出口压力」「空压机房」问的都不是空压机
_TYPE_INITIALS = {"kyj": "空压机", "lqt": "冷却塔", "llj": "流量计"}   # 三个字母以上、只对应一种类型的才认
# 口头语：不帮着认设备，拿不准时去掉再比一次
_FILLER = re.compile(r"请问|本站|站里|我们|咱们|[这那哪](?:一?[台个块])?|现在|当前|目前|今天|昨天|前天|的?(?:功率|电量|用电量?|耗电量?|电流|电压|读数)(?!表)|的?(?:运行)?(?:状态|情况)|用了|是?多少(?:度?电|度)?|怎么样|[吗呢啊呀？?]")


def _strip(q: str) -> str:
    return _FILLER.sub("", q).strip()


def asked_type(q: str) -> tuple[str | None, bool]:
    """(说的是哪类设备, 是不是只说了类型)。类型要是最后说的那个词：「空压机电表」问的是电表，「空压机冷却泵」不按类型过滤。
    同音字、拼音全拼 / 首字母只在整句就是类型时认；一个字的错别字不认（「空调机」和「空压机」只差一个字）。"""
    k = key(_strip(q))
    if k in _WORD_TYPE:
        return _WORD_TYPE[k], True
    if k in _TYPE_INITIALS:
        return _TYPE_INITIALS[k], True
    if 2 <= len(k) <= PY_MAX and not _DIGITS.search(k):
        for w, t in _WORD_TYPE.items():
            if pinyin(k)[0] == pinyin(w)[0]:
                return t, True
    if re.fullmatch(r"\d*泵", k):
        return "水泵", k == "泵"
    said = _TYPE_RE.search(k)
    return (_WORD_TYPE[said.group(1)], False) if said else (None, False)


_METER_TAIL = re.compile("(?:" + "|".join(_TYPE_WORDS[METER]) + r")\d*$")


def _named_in(q: str, d: Device) -> bool:
    """q 说到最后就是它的名称、别名或位号（「1号空压机水泵」里的「1号空压机」是修饰，不算）。"""
    k = key(_strip(q))
    return any(f in ("name", "alias", "code") and len(k) - len(t) in _occurs(t, k) for f, _, t, _ in _terms(d))


_PLACE = re.compile(r"(?:车间|楼|层|房|室|站|区|厂|栋|座|期)$")


def _rest_is_type(q: str, d: Device) -> bool:
    """q 是名称 / 别名的一段，去掉它只剩这台设备的类型（「1号」→「1# 空压机」、「总进线」→「总进线电表」）；
    说全了类型的，剩下的只是编号也算（「空压机电表」→「1# 空压机电表」）。
    「主机」→「主机房照明箱」、「空压」→「1号空压机」这种不算说清了是哪台。"""
    k = key(q)
    words = _TYPE_WORDS.get(d.type_name, (d.type_name,))
    typed = any(k.endswith(w) for w in words if w)

    def ok(rest):
        return rest in words or (typed and rest.isdigit())
    if _PLACE.search(k) or any(key(a) == k for a in d.area_path):   # 「3号车间」说的是地方，不是「3号车间空压机」
        return False
    return bool(k) and any(f in ("name", "alias") and any(ok(t[:i] + t[i + len(k):]) for i in _occurs(k, t)) for f, _, t, _ in _terms(d))


def _meters_of(q: str, devices: list[Device]) -> tuple[str, list[Candidate]]:
    """「空压机电表」「2号空压机的电表」：先认前面说的那台，再按计量关系找它的电表（电表名称里常常没有「空压机」：「2# 电表」）。
    那台没有登记电表 → 列出那台让用户点。"""
    host = _METER_TAIL.sub("", key(_strip(q)))
    if not host:
        return "none", []
    status, hosts = pick(host, devices)
    if status == "unique":
        hosts = hosts[:1]
    ids = {c.device.id for c in hosts}
    why = ({"field": "type", "match": "part", "text": METER},)
    ms = [Candidate(d, SURE, why) for d in devices if d.type_name == METER and d.measures in ids]
    if not ms:
        return ("ambiguous" if hosts else "none"), hosts
    return ("unique" if status == "unique" and len(ms) == 1 else "ambiguous"), ms


def pick(q: str, devices: list[Device], limit: int = LIMIT) -> tuple[str, list[Candidate]]:
    """问答认设备：(unique / ambiguous / none, 候选)。打分照 find，再加几条（规则由 Fable 定，2026-12-22）：
    1. 整句认不准时去掉「那台」「现在功率多少」这类口头语再比一次；
    2. 说了类型：已知是别的类型的不要，说到最后就是它名称 / 别名 / 位号的留着；
    3. 没说「表」时，电表和它计量的那台都在候选里 → 不列电表（要的数从那台带出来）；
    4. 说了类型但站里没有对得上的：只列名称带这个类型、编号对得上的电表，要反问；
    5. 说了某台的电表、按名称认不出哪块 → 按计量关系找（_meters_of）；
    6. 只剩一个，且说的就是类型（全站该类型只有它）、或说中名称的一段而其余只是类型 → 直接用它。
    没对上编号的（「5号空压机」）、错别字分数不够的照旧反问。"""
    typ, only_type = asked_type(q)
    said = typ if only_type else q
    cands = find(q, devices, limit=None)
    core = typ if only_type else _strip(q)
    if verdict(cands) != "unique" and core and key(core) != key(q):
        again = find(core, devices, limit=None)
        if again and (not cands or again[0].score > cands[0].score):
            cands, said = again, core
    if typ:
        whole = {c.device.id for c in cands if (key(c.device.name) == key(typ) if only_type else _named_in(q, c.device))}
        kept = [c for c in cands if c.device.type_name in (typ, "") or c.device.id in whole]
    else:
        kept = cands
    if typ != METER and "表" not in q:
        score_of = {c.device.id: c.score for c in kept}
        kept = [c for c in kept if c.device.type_name != METER or c.device.measures not in score_of
                or (c.score >= SURE and c.score > score_of[c.device.measures])]
    if typ == METER and not only_type and verdict(kept) != "unique":
        st, ms = _meters_of(q, devices)
        if st == "unique" or (ms and not kept):
            return st, ms[:limit]
    if typ and not kept:
        nums = set(_DIGITS.findall(key(q)))
        kept = [c for c in cands if c.device.type_name == METER and any(w in key(c.device.name) for w in _TYPE_WORDS[typ])
                and nums <= set(_DIGITS.findall(key(c.device.name)))]
        if not kept and not only_type:   # 「1号空压机水泵」：这类设备里名称带那台的（「1# 空压机冷却水泵」）；没有就列那台，都要反问
            hosts = [(c, t) for c in cands if c.device.type_name != METER for f, _, t, _ in _terms(c.device)
                     if f in ("name", "alias") and len(t) > 1 and _occurs(t, key(q))]
            kept = [Candidate(d, MIN_SCORE, ({"field": "type", "match": "part", "text": typ},)) for d in devices
                    if d.type_name == typ and any(_occurs(t, key(d.name)) for _, t in hosts)]
            kept = kept or list({c.device.id: c for c, _ in hosts}.values())
        return ("ambiguous" if kept else "none"), kept[:limit]
    if typ and not only_type:   # 滤掉的（电表除外）反而更像：说不准，一起列出来问
        ids = {c.device.id for c in kept}
        better = [c for c in cands if c.device.id not in ids and c.device.type_name != METER and c.score > kept[0].score]
        if better:
            return "ambiguous", (better + kept)[:limit]
    status = verdict(kept)
    if status == "unique" and not typ and verdict(cands) != "unique" and any(w in key(said) for w in _WORD_TYPE):
        return "ambiguous", kept[:limit]   # 「1号空压机风机」：后面说的是别的东西，不能因为去掉了电表就认定是空压机
    if status == "ambiguous" and len(kept) == 1:
        d = kept[0].device
        if only_type:
            same = [x for x in devices if x.type_name == typ or (not x.type_name and any(w in key(x.name) for w in _TYPE_WORDS[typ]))]
            sure = [x.id for x in same] == [d.id]
        else:
            sure = _rest_is_type(said, d)
        status = "unique" if sure else status
    return status, kept[:limit]


def loose(q: str, cands: list[dict]) -> bool:
    """反问时：说的编号或类型，候选里一台都对不上（「5号空压机」只有 1 号；「2号水泵」只有它的电表）→ 要告诉用户没有完全对得上的。"""
    typ, _ = asked_type(q)
    nums = set(_DIGITS.findall(key(q)))

    def fits(c):
        text = " ".join(key(x) for x in (c.get("name") or "", c.get("code") or "", *(c.get("aliases") or []), *(c.get("area") or [])))
        return nums <= set(_DIGITS.findall(text)) and (not typ or c.get("type_name") in (typ, "", None))
    return bool(cands) and not any(map(fits, cands))
