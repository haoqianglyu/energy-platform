"""给人看的文字里用项目名，不用站码（规划条目 22）。巡检程序（生成时）和 AI 读接口（读旧记录时）共用，纯函数、不碰库。

站码（station.code，如 st-7k2m9q4d）是工具参数、MQTT 主题和接口路径里的标识，运维对账要用，但写进巡检结论、日报标题里
现场的人看不懂。这里只管「文字」：结构化字段（payload.site、工具参数）一律不动。
原则：宁可漏换（只是难看），不要多换（运维照着报错去对账时，看到的必须是真正的参数值）。
"""
from __future__ import annotations

import re

_W = r"A-Za-z0-9_\-"
_ID = "A-Za-z0-9_"
# 站码前面是这些 → 它是给机器读的写法，不是在称呼站点：
#   紧挨着 / = . @ # & ? % \ 或 ASCII 引号、反引号（路径、参数值、"st-x"、'st-x'、`st-x`、转义过的 \"st-x\"）；
#   ](  （Markdown 链接地址）；  = 后面带空格（site = st-x）；
#   参数里的半角括号：= 或标识符后面跟着 ( [ {（中间可以有空格、可以套几层），站码前面还可以隔着同一个括号里的前几项——
#   site=(st-x)、site=( st-x)、site=((st-x))、site=[st-x]、site={st-x}、sites=(st-zz, st-x)、get_alarms(st-x)、get_alarms(st-zz, st-x)。
#   前几项只认「字母数字、下划线、连字符，可带半角引号」加半角逗号，碰到右括号、中文、全角标点就不算，所以
#   「a=(1+2), st-x 正常」「共两个站（st-zz, st-x）」「压力=0.7（st-x 实测）」照常换；
#   ASCII 标识符加冒号（site: st-x，中文「站点：」「站点:」不算）；  命令行选项（--site st-x、-s st-x）。
_ITEM = rf"""["'`]?[{_W}]+["'`]?\s*,\s*"""
_NOT_PROSE = re.compile(rf"""(?:[/=.@#&?%\\"'`]|\]\(|(?:=\s*|[{_ID}])[(\[{{][\s(\[{{]*(?:{_ITEM})*|=\s+|[{_ID}]\s*:\s*"""
                        rf"""|(?:^|\s)--?[A-Za-z][{_W}]*\s+)$""")
_LOOKBACK = 160   # 往前看多少字来判断上下文：要够得着一个括号里排在前面的几个站码
NAME_MAX = 80


def display_name(code: str, name) -> str:
    """项目名（空白压成一个空格、去掉换行，最长 80 字）；没有名字就退回站码。"""
    return " ".join(str(name or "").split())[:NAME_MAX] or str(code or "")


def replace_codes(text, names: dict | None):
    """把文字里的站码换成项目名。names = {站码: 项目名}，只换表里有的站。现在的调用方只传本站一个；
    要传多个站时，得先处理「一个站的项目名里带着另一个站的站码」的情况（生成时换一遍、读接口再换一遍，名字里那个会被换掉）。

    - 按整词换：前后紧挨着字母、数字、下划线、连字符的不算（gw-st-ab12-01、st-ab12-backup 都不动）。
    - 给机器读的写法不换：前面的情况见 _NOT_PROSE；后面紧挨着 /、ASCII 引号、反引号、反斜杠、「.字母」、「:端口」的也不换。
      所以被 ASCII 引号 / 反引号包住的站码一律不换（JSON 数组、元组、位置参数都是这种）；中文引号「」“”里的照常换。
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
                    + rf")(?![{_W}/\"'`\\]|\.[A-Za-z0-9]|:\d)")

    def sub(m):
        return m.group(0) if _NOT_PROSE.search(text[max(0, m.start() - _LOOKBACK):m.start()]) else pairs[m.group(1)]
    return rx.sub(sub, text)


def localize_payload(p: dict, names: dict | None) -> dict:
    """一条巡检 / 日报记录里给人看的文字字段换成项目名，返回新字典（不改入参，也就不回改库）。

    换：summary、error、markdown（含旧日报用站码拼的标题）、findings[].title / cause / suggestion（模型写的）、
    timeline[].event（里面有巡检标题）、basis[].label / range / error / note（补查那几行的工具名、时段来自模型写的调用，
    error 是报错原文）。
    不换：site（站码，前端和调用方按它定位）、key、checks 等结构化字段；alarm_review、kpis[].sub、findings[].evidence[].label
    也不换——这三样全由代码按规则名、事实表、工具数值拼出来，里面是网关号 / 设备名 / 数字，没有站码。以后往这几项里放
    站码或模型写的文字，要回来把它加进上面那一行。"""
    def txt(d: dict, keys) -> dict:
        return {**d, **{k: replace_codes(d[k], names) for k in keys if isinstance(d.get(k), str)}}

    def rows(key, keys):
        return {key: [txt(x, keys) if isinstance(x, dict) else x for x in p[key]]} if isinstance(p.get(key), list) else {}
    return {**txt(p, ("summary", "error", "markdown")), **rows("findings", ("title", "cause", "suggestion")),
            **rows("timeline", ("event",)), **rows("basis", ("label", "range", "error", "note"))}
