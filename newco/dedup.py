"""项目报备的地址解析、跨区判断、查重（管理平台第 10 段，计划 §1.2 G7 / G8）。纯函数，不碰数据库。

- resolve_city(地址) → 市级区划码（解析不出 → None，由提交人选市）
- normalize_city(码)：重庆「县」（5002xx）并入 500100；区县码（xxxx01 等）收到所在市（xxxx00）；省直辖县级（xx90xx）保持
- cross_region(市码, 代理商 region_codes, 是否直营)：项目所在市不在代理商负责的市里 → True（只提示不拦；直营不判）
- city_flags(所选市, 地址, ...)：以所选为准，解析出的市不同时记「所选与地址不一致」，跨区两个市都判
- normalize_address / dup_level / find_duplicates：信用代码相同 → strong；地址归一化后相同或互相包含 → weak；都不中 → None
"""
from __future__ import annotations

import re
import unicodedata

from .regions import CITIES, MUNICIPALITIES, PROVINCES

STRONG, WEAK = "strong", "weak"
MIN_ADDR_LEN = 6                       # 归一化后太短的地址不参与「包含」判断（防「无锡」这种包含一切）
_PROV_SUFFIX = re.compile(r"^(省|市|壮族自治区|回族自治区|维吾尔自治区|自治区|特别行政区)")
_CITY_SUFFIX = ("市", "州", "地区", "盟")
_STRIP_WORDS = str.maketrans("", "", "省市区")


def normalize_city(code: str | None) -> str | None:
    if not code or not re.fullmatch(r"\d{6}", code):
        return None
    if code[:4] == "5002":             # 重庆的「县」
        return "500100"
    if code[2:4] == "90":              # 省直辖县级行政区划，本身就是市级
        return code
    return code[:4] + "00"


def _cities_in(prov: str | None):
    return [(c, n) for c, (n, p) in CITIES.items() if prov is None or p == prov]


def _match_start(s: str, cands, need_suffix: bool) -> str | None:
    best = None
    for code, name in cands:
        if s.startswith(name) and (not need_suffix or s[len(name):].startswith(_CITY_SUFFIX)):
            if best is None or len(name) > len(CITIES[best][0]):
                best = code
    return best


def resolve_city(address: str | None) -> str | None:
    """地址 → 市级区划码。规则（从前往后，先中先用）：
    ① 开头就是「某市名 + 市/州/地区/盟」（无锡市…、吉林市…）；
    ② 开头是省名（江苏省…、广西壮族自治区…）：直辖市直接取市辖区码，否则在该省的市里找开头匹配，再找「市名 + 后缀」出现在任意位置；
    ③ 没写省：开头是市名（无锡新吴区…）。都不中 → None。"""
    s = re.sub(r"\s+", "", address or "")
    if not s:
        return None
    hit = _match_start(s, _cities_in(None), need_suffix=True)
    if hit:
        return normalize_city(hit)
    prov = max((p for p, n in PROVINCES.items() if s.startswith(n)), key=lambda p: len(PROVINCES[p]), default=None)
    if prov:
        if prov in MUNICIPALITIES:
            return prov + "0100"
        rest = _PROV_SUFFIX.sub("", s[len(PROVINCES[prov]):])
        cands = _cities_in(prov)
        hit = _match_start(rest, cands, need_suffix=False)
        if hit:
            return hit
        for code, name in sorted(cands, key=lambda x: -len(x[1])):
            if any(name + suf in rest for suf in _CITY_SUFFIX):
                return code
        return None
    return _match_start(s, _cities_in(None), need_suffix=False)


def cross_region(city_code: str | None, region_codes, is_direct: bool = False) -> bool:
    if is_direct or not city_code:
        return False
    mine = {normalize_city(c) for c in (region_codes or [])}
    return normalize_city(city_code) not in mine


def city_flags(selected: str, address: str | None, region_codes, is_direct: bool = False) -> dict:
    """报备的市（P1-04，规划第七章问题 21 按建议 A）：以提交人所选的市入库；地址解析得出另一个市时记 city_mismatch，
    address_city 存解析结果，审核页两个都显示；判跨区时两个市都算（任一个不在代理商负责的市里就算跨区）。
    city_source：所选与解析一致 = address，解析不出或不一致 = manual（沿用旧值的含义：这个市是不是地址里看得出来的）。"""
    parsed = resolve_city(address)
    mismatch = bool(parsed) and parsed != selected
    cross = cross_region(selected, region_codes, is_direct) or (mismatch and cross_region(parsed, region_codes, is_direct))
    return {"cross_region": cross, "city_source": "address" if parsed == selected else "manual",
            "address_city": parsed, "city_mismatch": mismatch}


def normalize_address(s: str | None) -> str:
    """去空白、标点和符号，再去掉「省 / 市 / 区」字样；全角转半角。"""
    s = unicodedata.normalize("NFKC", s or "")
    s = "".join(ch for ch in s if not ch.isspace() and unicodedata.category(ch)[0] not in "PS")
    return s.translate(_STRIP_WORDS).lower()


def dup_level(credit_a: str | None, addr_a: str | None, credit_b: str | None, addr_b: str | None) -> str | None:
    if credit_a and credit_b and credit_a.strip().upper() == credit_b.strip().upper():
        return STRONG
    a, b = normalize_address(addr_a), normalize_address(addr_b)
    if a and b:
        if a == b:
            return WEAK
        short, long_ = sorted((a, b), key=len)
        if len(short) >= MIN_ADDR_LEN and short in long_:
            return WEAK
    return None


def find_duplicates(credit: str | None, address: str | None, candidates) -> list[dict]:
    """candidates：[{kind: station | application, id, name, credit_code, address, ...}]。
    返回命中的（去掉 credit_code / address，加 level），strong 在前。"""
    out = []
    for c in candidates:
        lv = dup_level(credit, address, c.get("credit_code"), c.get("address"))
        if lv:
            out.append({k: v for k, v in c.items() if k not in ("credit_code", "address")} | {"level": lv})
    out.sort(key=lambda d: d["level"] != STRONG)
    return out
