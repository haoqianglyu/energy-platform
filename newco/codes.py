"""平台编号：新网关编号的生成，和网关编号 / 资产编码的输入归一化（P1-09，按产品决策「网关编号与设备库页面」）。

- 新网关编号：`kd-gw-` + 6 位 Crockford base32 随机（去掉 i l o u；不用流水号、不加校验位）。库里、MQTT 账号名、主题、接口路径一律小写；
  接口另给只读的 display_code（大写），前端不自己拼。登记网关时台账的资产编码 = upper(网关编号)，两者是同一个号。
- 老网关（gw-lab-01、gw-sim-01 这类）编号不改，搜索 / 查找时原样匹配。
- 输入容错（搜索、详情查找）：去空格和横杠、不分大小写、o → 0、i / l → 1，可省略 `KD-GW-` 前缀，后 4 位以上就能搜到。
"""
from __future__ import annotations

import re
import secrets

ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"   # 小写 Crockford base32：不含 i l o u（同库里 asset_code_new 的字母表，那边是大写）
GW_PREFIX = "kd-gw-"
TAIL_LEN = 6
MIN_TAIL = 4          # 模糊搜至少给后 4 位
_FIX = str.maketrans({"o": "0", "i": "1", "l": "1"})
_SEP = re.compile(r"[\s\-]+")
_PREFIXED = re.compile(r"kd([a-z]{2})([0-9a-z]+)")


def new_gateway_id() -> str:
    return GW_PREFIX + "".join(secrets.choice(ALPHABET) for _ in range(TAIL_LEN))


def display_code(gid: str) -> str:
    """界面、标签、开通包上显示的编号：平台编号（kd-*）显示大写；老网关原样（它们的编号已经写在现场配置和历史数据里）。"""
    return gid.upper() if gid.startswith("kd-") else gid


def candidates(raw: str | None) -> list[tuple[str | None, str]]:
    """把用户输入归一成 [(类别前缀或 None, 尾号)]。尾号 4–6 位、全在字母表里才算；都不成立返回 []。
    「kdgw1234」这种既可能是带前缀、也可能整串是尾号的，两种都给（后一种多半长度不对自然落选）。"""
    if not raw:
        return []
    s = _SEP.sub("", raw).lower()
    out: list[tuple[str | None, str]] = []
    m = _PREFIXED.fullmatch(s)
    for prefix, tail in ([(m[1], m[2])] if m else []) + [(None, s)]:
        tail = tail.translate(_FIX)
        if MIN_TAIL <= len(tail) <= TAIL_LEN and all(ch in ALPHABET for ch in tail) and (prefix, tail) not in out:
            out.append((prefix, tail))
    return out


def _like(prefix: str | None, tail: str) -> str:
    # 编号定长 kd-xx-xxxxxx：尾号不足 6 位时前面补 _ 占位，就是「以这几位结尾」；尾号只含字母表里的字符，不用转义
    return f"kd-{prefix or '__'}-" + "_" * (TAIL_LEN - len(tail)) + tail


def code_condition(col: str, raw: str | None, args: dict, name: str, prefix: str | None = None) -> str | None:
    """col（资产编码或网关编号列，大小写都行）按归一化后的输入匹配。prefix 限定类别（网关传 "gw"：输入里写了别的类别前缀就不算）。
    没有能用的候选返回 None（调用方只用原来的包含匹配）。"""
    pats = []
    for p, tail in candidates(raw):
        if prefix and p not in (None, prefix):
            continue
        pats.append(_like(prefix or p, tail))
    if not pats:
        return None
    args[name] = pats
    return f"lower({col}) LIKE ANY(%({name})s)"


def compact(raw: str) -> str:
    """铭牌序列号的比较口径：去空格和横杠、不分大小写（序列号里的 o / i / l 不改，它们可能就是字母）。"""
    return _SEP.sub("", raw).lower()


def hardware_condition(code_col: str, sn_col: str, raw: str | None, args: dict, name: str = "_hw") -> str | None:
    """资产编码 / 铭牌序列号的搜索条件：原样包含匹配（不分大小写），或序列号去掉空格横杠后包含，或资产编码按归一化匹配。"""
    if not raw:
        return None
    from .listing import like_escape
    args[name] = "%" + like_escape(raw) + "%"
    conds = [f"{code_col} ILIKE %({name})s", f"{sn_col} ILIKE %({name})s"]
    if (cq := compact(raw)):
        args[name + "_sn"] = "%" + like_escape(cq) + "%"
        conds.append(f"lower(regexp_replace({sn_col}, '[[:space:]-]+', '', 'g')) LIKE %({name}_sn)s")
    if (cc := code_condition(code_col, raw, args, name + "_code")):
        conds.append(cc)
    return "(" + " OR ".join(conds) + ")"


def gateway_lookup(raw: str) -> list[str]:
    """详情查找用：按顺序给出可能的网关编号。原样（老 gw-* 编号原样匹配）→ 小写 → 归一化后的完整平台编号（kd-gw- + 6 位）。"""
    out = [raw, raw.lower()]
    out += [GW_PREFIX + tail for p, tail in candidates(raw) if p in (None, "gw") and len(tail) == TAIL_LEN]
    return list(dict.fromkeys(out))
