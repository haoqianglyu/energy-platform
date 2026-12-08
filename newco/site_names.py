"""给人看的文字里用项目名，不用站码（规划条目 22）。巡检程序（生成时）和 AI 读接口（读旧记录时）共用，纯函数、不碰库。

站码（station.code，如 st-7k2m9q4d）是工具参数、MQTT 主题和接口路径里的标识，运维对账要用，但写进巡检结论、日报标题里
现场的人看不懂。这里只管「文字」：结构化字段（payload.site、工具参数）一律不动。
"""
from __future__ import annotations

import re

_W = r"A-Za-z0-9_\-"
# 站码前面紧挨着这些 → 它是链接 / 路径 / 参数值（/sites/st-x、?station_id=st-x、site="st-x"、"site": "st-x"），不是在称呼站点
_NOT_PROSE = re.compile(r"""(?:[/=.@#&?%\\]|[=:]\s*["'`])$""")
NAME_MAX = 80


def display_name(code: str, name) -> str:
    """项目名（空白压成一个空格、去掉换行，最长 80 字）；没有名字就退回站码。"""
    return " ".join(str(name or "").split())[:NAME_MAX] or str(code or "")


def replace_codes(text, names: dict | None):
    """把文字里的站码换成项目名。names = {站码: 项目名}，只换表里有的站（本站，或调用方确认可见的站）。

    - 按整词换：前后紧挨着字母、数字、下划线、连字符的不算（gw-st-ab12-01、st-ab12-backup 都不动）。
    - 链接、路径、参数里的不换（前面是 / = . ? & 等，或 key="…" / "key": "…" 的值；后面是 /、「.字母」、「:端口」）。
    - 项目名为空、和站码相同、或项目名里本身就带着站码（再换一遍会越换越长）→ 这个站不换。
    - 项目名原样填进去，不当正则替换串解释（名字里有 \\1、$、* 都没事）。
    """
    if not text or not isinstance(text, str):
        return text
    pairs = {}
    for code, name in (names or {}).items():
        shown = display_name(code, name)
        if code and code in text and shown != code and code not in shown:
            pairs[code] = shown
    if not pairs:
        return text
    rx = re.compile(rf"(?<![{_W}])(" + "|".join(re.escape(c) for c in sorted(pairs, key=len, reverse=True))
                    + rf")(?![{_W}/]|\.[A-Za-z0-9]|:\d)")

    def sub(m):
        return m.group(0) if _NOT_PROSE.search(text[max(0, m.start() - 6):m.start()]) else pairs[m.group(1)]
    return rx.sub(sub, text)


def localize_payload(p: dict, names: dict | None) -> dict:
    """一条巡检 / 日报记录里给人看的文字字段换成项目名，返回新字典（不改入参，也就不回改库）。

    换：summary、error、markdown（含旧日报用站码拼的标题）、findings[].title / cause / suggestion、timeline[].event、
    basis[].error / note。不换：site（站码，前端和调用方按它定位）、key、evidence、kpis、checks 等结构化字段。"""
    def txt(d: dict, keys) -> dict:
        return {**d, **{k: replace_codes(d[k], names) for k in keys if isinstance(d.get(k), str)}}

    def rows(key, keys):
        return {key: [txt(x, keys) if isinstance(x, dict) else x for x in p[key]]} if isinstance(p.get(key), list) else {}
    return {**txt(p, ("summary", "error", "markdown")), **rows("findings", ("title", "cause", "suggestion")),
            **rows("timeline", ("event",)), **rows("basis", ("error", "note"))}
