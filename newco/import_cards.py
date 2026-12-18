"""点表 AI 导入第 4 步：整表字节序卡（开关 PROFILE_IMPORT_CARDS）。纯函数。

存草稿时一份点表只能有一种字节序（import_draft），没写的行跟着表里别的行走，所以字节序本来就是整表一件事实：人看一次出处，
选一次，代替 32 位行逐格点。只在没有分歧时出卡：全表读到的值（两遍都算、不导入的行也算）至多一种，没有「小端」这类有歧义或认不出的
写法，且至少两格待确认；不然照旧逐格。不预选。带行级标记（一遍才有、AI 漏掉补的占位行等）的行不进卡，照旧逐格。
"""
from __future__ import annotations

import hashlib
import json

from . import profile_checks as PC

CHOICES = ("ABCD", "CDAB", "BADC", "DCBA")
MIN_CELLS = 2


def _order(v) -> str | None:
    """归一后的字节序；空 = None，认不出 / 有歧义 = "?"。"""
    if v is None or isinstance(v, str) and not v.strip():
        return None
    return PC.ORDERS.get(PC._squash(v).upper(), "?")


def _cell(row: dict) -> dict:
    c = (row.get("cells") or {}).get("order")
    return c if isinstance(c, dict) else {}


def _skip(row: dict) -> bool:
    return any(x["level"] == "skip" for x in row["issues"])


def order_card(rows: list[dict], pending: list[dict]) -> dict | None:
    """review_state 的 rows（已套人改的值、跑完检查）和 pending → 卡，没有就是 None。"""
    read = {o for r in rows for c in [_cell(r)] for v in ([c.get("v")] if c.get("edited") else [c.get("v"), c.get("alt")]) if (o := _order(v))}
    target = [i for i, r in enumerate(rows) if PC._typ(r) in PC.WIDE and not _skip(r) and not r.get("flag")]
    sigs = {p["row"]: p["sig"] for p in pending if p["field"] == "order" and p["row"] is not None}
    todo = [i for i in target if i in sigs]
    if len(read) > 1 or "?" in read or len(todo) < MIN_CELLS:
        return None
    val, src = next(iter(read), None), {}
    for c in map(_cell, rows):   # 出处看全部行：值可能只写在 16 位行或不导入的行上
        for x in [*(c.get("src") or []), *(c.get("alt_src") or [])]:
            src.setdefault(x["b"], x)
    by_hand = bool(val) and not any(_order(x) for c in map(_cell, rows) if not c.get("edited") for x in (c.get("v"), c.get("alt")))
    seen = [[i, PC._typ(r), _skip(r), r.get("flag"), *(c.get(k) for k in ("v", "alt", "flag", "edited")),
             *([x["b"] for x in c.get(k) or []] for k in ("src", "alt_src")), sorted(x["code"] for x in r["issues"] if x["field"] == "order"), sigs.get(i)]
            for i, r in enumerate(rows) for c in [_cell(r)] if c.get("v") is not None or c.get("alt") is not None or PC._typ(r) in PC.WIDE]
    return {"id": "order", "kind": "order", "case": "B" if val else "A", "read": val, "by_hand": by_hand, "n": len(todo), "rows": target,
            "agreed": sum(i not in sigs and _order(_cell(rows[i]).get("v")) == val for i in target) if val else 0,
            "one_side": sum("disagree" in (_cell(rows[i]).get("flag") or []) for i in todo),
            "not_in_text": sum("not_in_text" in (_cell(rows[i]).get("flag") or []) for i in todo),
            "src": [src[b] for b in sorted(src)], "choices": list(CHOICES), "allow_blank": not val,
            "gsig": hashlib.sha256(json.dumps([val, seen], ensure_ascii=False, default=str).encode()).hexdigest()[:16]}


def apply(card: dict, rows: list[dict], pending: list[dict], v: str | None, who: dict) -> tuple[dict, int]:
    """人在卡上选了 v（None = 先空着）→ (要写进 review.cells 的格, 改了值的行数)。选的就是读到的值（或先空着）：只确认，不写值——
    但 32 位行自己没有一行写着它（只在另一遍里，或写在 16 位行、不导入的行上）时要写进去：存草稿只看 32 位行的字节序，不写就丢了；
    选了别的：32 位行的字节序格全写成它，连两遍一致、本来不用确认的也写（一份点表只能有一种）。"""
    who = {**who, "via": "card:order"}
    if v == card["read"] and (v is None or any(_order(_cell(rows[i]).get("v")) == v for i in card["rows"])):
        sigs = {p["row"]: p["sig"] for p in pending if p["field"] == "order"}
        return {f"{i}:order": {"sig": sigs[i], **({"v": c["v"]} if (c := _cell(rows[i])).get("edited") else {}), **who} for i in card["rows"] if i in sigs}, 0
    out = {f"{i}:order": {"v": v, **who} for i in card["rows"] if _order(_cell(rows[i]).get("v")) != v}
    return out, len(out)
