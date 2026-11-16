"""列表分页公共件（列表分页规范 §3，P1）。

两种分页、一套参数名：
- 页码分页：`page` + `page_size`，响应 `{items, page, page_size, total}`，`total` 每次精确 count。
- 游标分页：`cursor` + `page_size`（可选 `with_total`、`anchor`），响应 `{items, page_size, next_cursor}`，
  `with_total=1` 时加 `total` / `total_capped`（数到 10001 为止）。

接口自己负责：可见范围和筛选拼成 WHERE 条件（参数化）、排序表（排序名 → SortKey 列表，末尾必须是唯一键）。
这里负责：参数解析与校验（错误码 invalid_sort / invalid_filter / invalid_cursor / invalid_anchor / invalid_time_range）、
ORDER BY、游标编解码与行比较、`anchor` 换成时间边界、LIMIT n+1、total、facets。用户传的字符串不进 SQL。

P1 只提供能力，不挂到任何现有接口上。
"""
from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Generic, Sequence, TypeVar
from zoneinfo import ZoneInfo

from fastapi import Query
from pydantic import BaseModel, Field

from .errors import ApiError

PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MAX = 100
PAGE_MAX = 10000
TOTAL_CAP = 10000
Q_MAX = 80
MULTI_MAX = 20
CURSOR_MAX = 512
CURSOR_VERSION = 1
BJ = ZoneInfo("Asia/Shanghai")
KINDS = ("int", "str", "time", "bool", "num")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _bad(code: str, detail: str):
    return ApiError(400, detail, code)


# ---------- 参数依赖 ----------

@dataclass(frozen=True)
class PageParams:
    page: int = 1
    page_size: int = PAGE_SIZE_DEFAULT

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


@dataclass(frozen=True)
class CursorParams:
    cursor: str | None = None
    page_size: int = PAGE_SIZE_DEFAULT
    with_total: bool = False
    anchor: str | None = None


def page_params(
    page: int = Query(1, ge=1, le=PAGE_MAX, description="页码，从 1 开始。超过最后一页返回空 items 和正确的 total"),
    page_size: int = Query(PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX, description="每页条数，1–100，默认 20"),
) -> PageParams:
    return PageParams(page, page_size)


def cursor_params(
    cursor: str | None = Query(None, max_length=CURSOR_MAX, description="不透明游标，取上一次响应的 next_cursor 原样传回；不传 = 第一页"),
    page_size: int = Query(PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX, description="每页条数，1–100，默认 20"),
    with_total: bool = Query(False, description="1 = 返回 total（封顶 10000）和 total_capped；只在第一页带"),
    anchor: str | None = Query(None, max_length=40, description="跳到日期的起点（ISO 8601 或 YYYY-MM-DD，北京时间）。只在纯时间排序下可用，和 cursor 互斥"),
) -> CursorParams:
    return CursorParams(cursor or None, page_size, with_total, anchor or None)


# ---------- 排序 ----------

@dataclass(frozen=True)
class SortKey:
    """一个排序键：SQL 表达式（代码里写死，不来自用户）、方向、类型（游标校验用）。表达式不能为 NULL。"""
    expr: str
    desc: bool = False
    kind: str = "int"

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"unknown sort key kind {self.kind!r}")


Sorts = dict[str, Sequence[SortKey]]


def parse_sort(raw: str | None, sorts: Sorts, default: str) -> str:
    """校验 sort 参数，返回排序名。sorts 的值末尾必须是唯一键（服务端补的 id）。"""
    if default not in sorts:
        raise ValueError(f"default sort {default!r} not in table")
    if raw is None or raw.strip() == "":
        return default
    raw = raw.strip()
    if "," in raw:
        raise _bad("invalid_sort", "multi-field sort is not supported")
    if raw not in sorts:
        raise _bad("invalid_sort", f"unknown sort {raw!r}; allowed: {', '.join(sorts)}")
    return raw


def order_by(keys: Sequence[SortKey]) -> str:
    return ", ".join(f"{k.expr} {'DESC' if k.desc else 'ASC'}" for k in keys)


def time_sort(keys: Sequence[SortKey]) -> bool:
    """纯时间序：时间键 + 唯一键，两者同向。anchor 只在这种排序下可用（规范 §3.4）。"""
    return len(keys) == 2 and keys[0].kind == "time" and keys[0].desc == keys[1].desc


# ---------- 游标 ----------

def _enc_val(v: Any, kind: str):
    if kind == "time":
        if not isinstance(v, datetime) or v.tzinfo is None:
            raise ValueError("time cursor key must be an aware datetime")
        return v.isoformat()
    if kind == "num":
        return float(v)
    return v


def _dec_val(v: Any, kind: str):
    ok = {
        "int": lambda x: isinstance(x, int) and not isinstance(x, bool),
        "str": lambda x: isinstance(x, str),
        "bool": lambda x: isinstance(x, bool),
        "num": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
        "time": lambda x: isinstance(x, str),
    }[kind]
    if not ok(v):
        raise ValueError("type")
    if kind == "time":
        t = datetime.fromisoformat(v)
        if t.tzinfo is None:
            raise ValueError("naive time")
        return t
    return v


def encode_cursor(sort: str, keys: Sequence[SortKey], values: Sequence[Any]) -> str:
    body = {"v": CURSOR_VERSION, "s": sort, "k": [_enc_val(v, k.kind) for v, k in zip(values, keys, strict=True)]}
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def decode_cursor(token: str, sort: str, keys: Sequence[SortKey]) -> list[Any]:
    """严格校验：解不开、版本不对、排序名不一致、键个数或类型不对 → 400 invalid_cursor。"""
    try:
        if len(token) > CURSOR_MAX:
            raise ValueError("too long")
        body = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        if not isinstance(body, dict) or body.get("v") != CURSOR_VERSION:
            raise ValueError("version")
        if body.get("s") != sort:
            raise ValueError("sort mismatch")
        k = body.get("k")
        if not isinstance(k, list) or len(k) != len(keys):
            raise ValueError("arity")
        return [_dec_val(v, key.kind) for v, key in zip(k, keys)]
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError):
        raise _bad("invalid_cursor", "invalid cursor; pass next_cursor back unchanged, or drop it to start over") from None


def after_condition(keys: Sequence[SortKey], args: dict, prefix: str = "_c") -> str:
    """「排在游标那一行之后」的条件。同向时用行比较（能走复合索引），混合方向展开成 OR。"""
    names = [f"{prefix}{i}" for i in range(len(keys))]
    if all(k.desc == keys[0].desc for k in keys):
        op = "<" if keys[0].desc else ">"
        lhs = ", ".join(k.expr for k in keys)
        rhs = ", ".join(f"%({n})s" for n in names)
        return f"({lhs}) {op} ({rhs})"
    ors = []
    for i, k in enumerate(keys):
        eq = [f"{keys[j].expr} = %({names[j]})s" for j in range(i)]
        eq.append(f"{k.expr} {'<' if k.desc else '>'} %({names[i]})s")
        ors.append("(" + " AND ".join(eq) + ")")
    return "(" + " OR ".join(ors) + ")"


# ---------- 时间、anchor ----------

def parse_time(raw: str, code: str = "invalid_time_range") -> tuple[datetime, bool]:
    """ISO 8601（必须带时区偏移）或 YYYY-MM-DD（北京时间当天 00:00）。返回 (时间, 是否只写了日期)。"""
    s = (raw or "").strip()
    try:
        if _DATE_RE.match(s):
            return datetime.combine(date.fromisoformat(s), time(0), BJ), True
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise _bad(code, f"invalid time {raw!r}; use ISO 8601 with offset or YYYY-MM-DD") from None
    if t.tzinfo is None:
        raise _bad(code, f"time {raw!r} needs a UTC offset")
    return t, False


def time_range(since: str | None, until: str | None) -> tuple[datetime | None, datetime | None]:
    """半开区间 [since, until)。"""
    a = parse_time(since)[0] if since else None
    b = parse_time(until)[0] if until else None
    if a and b and b <= a:
        raise _bad("invalid_time_range", "until must be later than since")
    return a, b


def anchor_condition(raw: str, keys: Sequence[SortKey], args: dict, name: str = "_anchor") -> str:
    """跳到日期（规范 §3.4）：倒序 → 该日最晚一条排最前；正序 → 该日 00:00 起。是定位不是筛选。"""
    if not time_sort(keys):
        raise _bad("invalid_anchor", "anchor only works with a pure time sort")
    t, date_only = parse_time(raw, "invalid_anchor")
    col = keys[0].expr
    if keys[0].desc:
        if date_only:
            if t.date() == date.max:
                raise _bad("invalid_anchor", "anchor out of range")
            args[name] = t + timedelta(days=1)
            return f"{col} < %({name})s"
        args[name] = t
        return f"{col} <= %({name})s"
    args[name] = t
    return f"{col} >= %({name})s"


# ---------- 筛选与搜索 ----------

def parse_multi(raw: str | None, name: str, *, allowed: Sequence[str] | None = None,
                cast: Callable[[str], Any] = str) -> list | None:
    """逗号分隔多值：同一参数内「或」。最多 20 个；不在枚举里 / 转换失败 → 400 invalid_filter。空 → None。"""
    if raw is None or raw.strip() == "":
        return None
    vals = [v.strip() for v in raw.split(",")]
    if any(v == "" for v in vals) or len(vals) > MULTI_MAX:
        raise _bad("invalid_filter", f"{name}: 1–{MULTI_MAX} comma-separated values, no empty value")
    if allowed is not None:
        bad = [v for v in vals if v not in allowed]
        if bad:
            raise _bad("invalid_filter", f"{name}: unknown value {bad[0]!r}; allowed: {', '.join(allowed)}")
    try:
        out = [cast(v) for v in vals]
    except (ValueError, TypeError):
        raise _bad("invalid_filter", f"{name}: invalid value") from None
    return list(dict.fromkeys(out))


def multi_condition(expr: str, values: list | None, args: dict, name: str) -> str | None:
    if not values:
        return None
    args[name] = values
    return f"{expr} = ANY(%({name})s)"


def like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def parse_q(raw: str | None) -> str | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    if len(s) > Q_MAX:
        raise _bad("invalid_filter", f"q: at most {Q_MAX} characters")
    return s


def search_condition(cols: Sequence[str], q: str | None, args: dict, name: str = "_q") -> str | None:
    """不分大小写的包含匹配，搜哪几列由接口写死（≤ 4 列）。"""
    if not q:
        return None
    if not 1 <= len(cols) <= 4:
        raise ValueError("search 1–4 columns")
    args[name] = "%" + like_escape(q) + "%"
    return "(" + " OR ".join(f"{c} ILIKE %({name})s" for c in cols) + ")"


def parse_facets(raw: str | None, allowed: Sequence[str]) -> list[str]:
    return parse_multi(raw, "facets", allowed=allowed) or []


# ---------- 取数 ----------

def _where(conds: Sequence[str | None]) -> str:
    c = [x for x in conds if x]
    return (" WHERE " + " AND ".join(c)) if c else ""


def fetch_page(c, *, cols: str, from_sql: str, conds: Sequence[str | None], args: dict,
               keys: Sequence[SortKey], params: PageParams, row: Callable[[tuple], Any] = tuple) -> dict:
    """页码分页：精确 total（同一个 WHERE）+ OFFSET。cols / from_sql / conds 都是代码里写死的 SQL 片段。"""
    where = _where(conds)
    total = c.execute(f"SELECT count(*) FROM {from_sql}{where}", args).fetchone()[0]
    rows = c.execute(f"SELECT {cols} FROM {from_sql}{where} ORDER BY {order_by(keys)} "
                     "LIMIT %(_limit)s OFFSET %(_offset)s",
                     {**args, "_limit": params.page_size, "_offset": params.offset}).fetchall()
    return {"items": [row(r) for r in rows], "page": params.page, "page_size": params.page_size, "total": total}


def fetch_cursor(c, *, cols: str, from_sql: str, conds: Sequence[str | None], args: dict,
                 sort: str, keys: Sequence[SortKey], params: CursorParams,
                 row: Callable[[tuple], Any] = tuple) -> dict:
    """游标分页：LIMIT n+1，多取的一行只用来判断有没有下一页；next_cursor 取本页最后一行的排序键。"""
    if params.cursor and params.anchor:
        raise _bad("invalid_anchor", "anchor and cursor are mutually exclusive")
    args = dict(args)
    pos = []
    if params.cursor:
        for i, v in enumerate(decode_cursor(params.cursor, sort, keys)):
            args[f"_c{i}"] = v
        pos.append(after_condition(keys, args))
    elif params.anchor:
        pos.append(anchor_condition(params.anchor, keys, args))
    n = params.page_size
    key_cols = ", ".join(f"{k.expr} AS _k{i}" for i, k in enumerate(keys))
    rows = c.execute(f"SELECT {cols}, {key_cols} FROM {from_sql}{_where([*conds, *pos])} "
                     f"ORDER BY {order_by(keys)} LIMIT %(_limit)s", {**args, "_limit": n + 1}).fetchall()
    more = len(rows) > n
    rows = rows[:n]
    nk = len(keys)
    out = {"items": [row(r[:-nk]) for r in rows], "page_size": n,
           "next_cursor": encode_cursor(sort, keys, rows[-1][-nk:]) if more and rows else None}
    if params.with_total:
        out.update(count_capped(c, from_sql=from_sql, conds=conds, args=args))
    return out


def count_capped(c, *, from_sql: str, conds: Sequence[str | None], args: dict, cap: int = TOTAL_CAP) -> dict:
    """数到 cap+1 为止；不应用游标和 anchor（anchor 是定位，不改变 total）。"""
    n = c.execute(f"SELECT count(*) FROM (SELECT 1 FROM {from_sql}{_where(conds)} LIMIT %(_cap)s) x",
                  {**args, "_cap": cap + 1}).fetchone()[0]
    return {"total": min(n, cap), "total_capped": n > cap}


def facet_counts(c, *, from_sql: str, base: Sequence[str | None], filters: dict[str, str | None],
                 dims: dict[str, str], wanted: Sequence[str], args: dict) -> dict[str, dict[str, int]]:
    """每个维度的计数应用可见范围（base）和其他维度的筛选，不应用本维度自己的筛选（规范 §3.6）。
    filters: 维度名 → 该维度的筛选条件（没筛就是 None）；dims: 维度名 → 分组表达式。"""
    out = {}
    for d in wanted:
        others = [cond for k, cond in filters.items() if k != d]
        rows = c.execute(f"SELECT {dims[d]}, count(*) FROM {from_sql}{_where([*base, *others])} GROUP BY 1",
                         args).fetchall()
        out[d] = {str(k): n for k, n in rows if k is not None}
    return out


# ---------- 响应模型 ----------

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T] = Field(description="本页的行")
    page: int = Field(description="当前页码，从 1 开始")
    page_size: int = Field(description="每页条数")
    total: int = Field(description="符合条件的总条数（精确）")


class CursorPage(BaseModel, Generic[T]):
    items: list[T] = Field(description="本页的行")
    page_size: int = Field(description="每页条数")
    next_cursor: str | None = Field(description="下一页的游标，原样传回；null = 没有下一页")
    total: int | None = Field(None, description="只在 with_total=1 时出现；封顶 10000")
    total_capped: bool | None = Field(None, description="只在 with_total=1 时出现；true = 实际超过 10000 条")
