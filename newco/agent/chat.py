"""看板问答的领取线程（P2-12a，规划 phase2-model-ai.md 2.4 节）：serve 在 AI_CHAT=1 时另起一个线程领 agent_chat 的任务，
和巡检分线程、互不阻塞。领取 / 超时 / 条件写回都在 newco/agent/taskq.py。

真实问答（P2-12b）：Answerer。整个问答线程共用一个已登录的 ai-chat 客户端（P2-12c 的全站只读账号）和一个模型客户端；
每个任务在客户端外面包一层锁站客户端 SiteLock（「锁站」是唯一的隔离，ai-chat 看得见所有站）：
  ① 工具集没有 list_sites，站名和站码由程序从任务里给模型；
  ② SiteLock 只许白名单路径，station_id 一律改写成任务的站，找设备的路径用任务站的 id 自己拼，指向别站的直接拒绝、不发请求；
  ③ 工具层的 site 参数不是任务的站就拒绝，不发请求。
三条规矩由代码强制（规划 4.5）：数据工具只接受本轮 find_device 确定的设备；没找到或有歧义 → need_pick 带候选、不出答案；
回答里的设备统一成「名称（位号）」。12/11 演示补：get_daily 按自然日分段查（比较几天不拆合计）；find_device 带出计量设备的电表测点；
问别站 / 所有站时回答开头明说只能查本站；回答里的状态码、字段名换成中文。步骤进度按 newco/agent_chat.py 的固定模板写；数据来源由程序按本轮实际调用过的工具汇总进 sources，
不拼进 answer。费用：本站当天（站本地日期）合计满上限 → refused（同 api 建任务时的口径，单独记在 agent_chat）。
fake_answer 是 P2-12a 的假应答，只留给通道测试用。
"""
from __future__ import annotations

import json
import math
import logging
import re
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta
from urllib.parse import unquote
from zoneinfo import ZoneInfo

from .. import agent_chat as AC
from .. import devfind
from ..device_types import KEYS as _KEYS
from ..energy import E_KEY
from .. import chat_files as CF
from . import chat_files, scope, units
from .taskq import QueueSpec, Task, TaskQueue
from .tools import timeutil as tu
from .tools.base import Registry, Tool, ToolError

log = logging.getLogger("agent.chat")

SPEC = QueueSpec(
    table="agent_chat", channel=AC.CHANNEL,
    cols=("station_id", "user_id", "question", "session_id", "picked_device_id", "file_ids"),
    result_cols=frozenset({"answer", "candidates", "tools", "sources", "tokens", "cost_cny_est", "fail_reason"}),
    json_cols=frozenset({"candidates", "tools", "sources"}),
    queue_timeout_s=AC.QUEUE_TIMEOUT_S, total_timeout_s=AC.TOTAL_TIMEOUT_S, min_budget_s=AC.MIN_BUDGET_S)

FAKE_STEPS = ("understand", "find", "query", "summarize", "answer")
FAKE_ANSWER = "问答功能还在建设中：这是任务通道的测试回答，没有调用大模型，也没有读取数据。"


def fake_answer(q: TaskQueue, task: Task, sleep=time.sleep, step_delay_s: float = 0.5) -> None:
    """假应答：逐步写固定的步骤进度，最后 done。行被清理（不再是 running）就停；预算用完记 timeout。"""
    for key in FAKE_STEPS:
        if task.left_s() <= 0:
            q.fail(task.id, "timeout")
            return
        if not q.add_step(task.id, AC.step_text(key)):
            return
        sleep(step_delay_s)
    q.finish(task.id, "done", answer=FAKE_ANSWER, sources=[], tokens=0, cost_cny_est=0)


# ====================================================================== 锁站客户端
READ_PATHS = frozenset({"/api/overview", "/api/realtime", "/api/history", "/api/runs", "/api/alarms"})
FIND_RE = re.compile(r"/api/sites/([^/?#]+)/devices/find")
ENERGY_RE = re.compile(r"/api/stations/([^/?#]+)/energy/breakdown")   # 用能分项（按天电量用；trend 不登记）


class SiteLock:
    """一个任务的锁站客户端：包住已登录的客户端，只放行白名单路径，站一律是任务的站。
    问答的每个请求带 X-Chat-Task: <任务 id>（api 对全站只读账号逐个请求记日志，没带的记「任务外读取」，P2-12c）。
    巡检和日报也用它（service.insight_runner），没有问答任务，task_id = None、不带这个头。"""

    def __init__(self, api, station_id: int, code: str, task_id: int | None):
        self.api, self.station_id, self.code = api, int(station_id), code
        self.task_id = None if task_id is None else int(task_id)

    def find_path(self) -> str:   # 用站 id 拼（和 station_id 改写同一口径；纯数字的站码会被 api 当成 id）
        return f"/api/sites/{self.station_id}/devices/find"

    def energy_path(self) -> str:
        return f"/api/stations/{self.station_id}/energy/breakdown"

    def get(self, path: str, params: dict | None = None):
        params = {k: v for k, v in (params or {}).items() if k not in ("station_id", "station")}   # 调用方给的站一律丢掉
        m, e = FIND_RE.fullmatch(path), ENERGY_RE.fullmatch(path)
        if m or e:   # 站在路径里：只认任务站的站码 / id，路径由这里用站 id 重新拼；指向别站 → 不发请求
            if unquote((m or e).group(1)) not in (self.code, str(self.station_id)):
                raise ToolError("只能查本站")
            path = self.find_path() if m else self.energy_path()
        elif path in READ_PATHS:
            params["station_id"] = self.station_id
        else:   # 以后新工具用到白名单外的路径：先在这里登记
            raise ToolError("不能读这个接口（不在锁站白名单里）")
        return self.api.get(path, params, headers=None if self.task_id is None else {"X-Chat-Task": str(self.task_id)})


# ====================================================================== 一次提问
SOURCE_LABELS = {"get_site_overview": "站点总览", "get_realtime": "实时数据", "get_history": "历史数据", "get_daily": "按日汇总",
                 "get_alarms": "告警记录",
                 "analyze_compressor_runs": "启停分析", "estimate_leak": "泄漏估算", "estimate_saving": "节能估算"}
TOOL_WORKERS = 4   # 同 loop.Agent 的工具线程池大小
FIND_WAIT_S = 15   # 数据工具等同一批 find_device 的上限（秒）
RETRY_MIN_S = 15   # 续问一次至少还要剩这么多秒
RETRY_NOTE = "（程序附注：用户的问题是「{}」。你还没有查到这台设备的数据就作答了。请用这些测点 id 重新查：{}，查到后再回答。）"
POINT_DESC = "测点 id，格式 '设备位号:测点key'（设备位号来自 find_device）；站级虚拟点 site:p_total、site:p_tank、site:p_outlet"
SITE_POINTS = frozenset({"site:p_total", "site:p_tank", "site:p_outlet"})   # data.get_realtime 真实支持的站级虚拟点
# 防编数（没有任何有值来源时）：不靠单位列表。先去掉本轮设备的名称 / 位号、序号写法、日期时刻和设备台数，
# 剩下还有阿拉伯数字，或「中文数字 + 量词 / 单位」「百分之…」，就算有数字结论。
# 「N 台」放行：设备台数不是测量值（编错了是数错台数，不是编读数），「本站有 3 台空压机」这种回答要照常给；「N 台次」不放。
_CN_NUM = "零〇一二两三四五六七八九十百千万"
_HARMLESS = [re.compile(p) for p in (
    r"\d{4}-\d{1,2}-\d{1,2}", r"(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*[日号]",   # 短日期只认 N月N日、YYYY-MM-DD（37/45 kW 不算日期）
    rf"[{_CN_NUM}]+月[{_CN_NUM}]+[日号]", r"\d{1,2}\s*[:：]\s*\d{2}(?:\s*[:：]\s*\d{2})?",
    rf"第\s*[\d{_CN_NUM}]+\s*[台位个号]?", rf"[\d{_CN_NUM}]+\s*[号#＃]", rf"[\d{_CN_NUM}]+\s*台(?!次)")]
_CN_MEASURE = re.compile(rf"百分之|[{_CN_NUM}]+(?:点[{_CN_NUM}]+)?\s*(?:千瓦|兆瓦|瓦|度|元|块|小时|分钟|秒|台次|兆帕|帕|公斤|吨|立方|"
                         r"摄氏|安|伏|赫兹|升|个百分点)")


def bare_figures(text: str, devices: dict[str, str]) -> str:
    """去掉本轮设备的名称 / 位号、日期、序号这些不算读数的写法。"""
    for c, n in devices.items():
        for x in (device_label(n, c), n, c):
            text = text.replace(x, " ")
    for p in _HARMLESS:
        text = p.sub(" ", text)
    return text


def has_figures(text: str, devices: dict[str, str]) -> bool:
    """回答里有没有数字结论（见上）。devices = 本轮设备 位号 → 名称。"""
    text = bare_figures(text, devices)
    return bool(re.search(r"[0-9０-９]", text) or _CN_MEASURE.search(text))
POINT_TOOLS = frozenset({"get_realtime", "get_history", "get_daily"})
RANGE_TOOLS = frozenset({"get_history", "get_alarms", "analyze_compressor_runs", "estimate_saving"})
CODE_CH = r"A-Za-z0-9_.:\-"
# 名称两边的边界（启发式）：前面是编号（「2号空压机」里的「空压机」），或后面接编号 / 常见的处所字（「主机房」里的「主机」），都不算这台设备
NAME_LEFT = r"(?<![0-9A-Za-z号#\-_])"
NAME_RIGHT = r"(?![0-9A-Za-z号#房间室楼层柜箱区])"


_TAIL_PAREN = re.compile(r"^(.+?)\s*[（(]([^（）()]+)[)）]\s*$")


def device_label(name: str, code: str) -> str:
    """「名称（位号）」。名称自己以括号结尾（「1# 空压机（75 kW 定频）」）时并进同一个括号：「1# 空压机（75 kW 定频，c1）」，不套两层。"""
    if m := _TAIL_PAREN.match(name):
        return f"{m.group(1)}（{m.group(2)}，{code}）"
    return f"{name}（{code}）"


# 回答里的内部写法（P2-12b 演示补）：状态码换成中文（同看板 Overview.vue 的 STATE）；工具结果的字段名换成中文说法，认不出的不动。
STATE_CN = {"LOAD": "加载", "UNLOAD": "卸载", "RUN": "运行", "STOP": "停机", "UNKNOWN": "未知"}
FIELD_CN = {"energy_today_kwh": "今日电量", "energy_vs_yesterday_pct": "较昨日", "load_rate_pct": "加载率", "load_rate_1h_pct": "近 1 小时加载率",
            "outlet_mpa": "出口压力", "p_kw": "功率", "run_h_today": "今日运行小时", "cycles_1h": "近 1 小时加卸载次数", "rated_kw": "额定功率",
            "total_kw": "总功率", "p_total": "功率", "p_tank": "储气罐压力", "p_outlet": "出口压力", "p_mpa": "压力", "kwh": "电量",
            "sp_kw_per_m3min": "比功率", "duty_pct": "占空比", "run_pct": "运行占比", "stopped_since": "停机时间"}
# 状态词前后紧挨字母、数字、冒号、连字符、下划线的不换（测点 id「meter:LOAD」、位号「RUN-1」）
_STATE_RE = re.compile(r"(?:(?<![A-Za-z0-9_:\-])(?:state|状态)\s*[=:：]\s*)?[`\"“'‘]?(?<![A-Za-z0-9_:\-])(LOAD|UNLOAD|RUN|STOP|UNKNOWN)"
                       r"(?![A-Za-z0-9_:\-])[`\"”'’]?")
_FIELD_RE = re.compile(r"(?<![A-Za-z0-9_:.\-])[`\"“]?((?:[a-z][a-z0-9_]*\.)+[a-z][a-z0-9_]*|[a-z][a-z0-9]*(?:_[a-z0-9]+)+)[`\"”]?(?![A-Za-z0-9_:\-])")
_DUP_RE = re.compile(r"(加载|卸载|运行|停机|未知)\s*[（(]\1[)）]")


def plain(text: str) -> str:
    """「today.energy_today_kwh」「state = "LOAD"」这类内部写法换成中文；测点 id（设备:key）不动。"""
    text = _STATE_RE.sub(lambda m: STATE_CN[m.group(1)], text)
    text = _FIELD_RE.sub(lambda m: FIELD_CN.get(m.group(1).rsplit(".", 1)[-1], m.group(0)), text)
    return _DUP_RE.sub(r"\1", text)


ALL_SITES_RE = re.compile(r"(所有|全部|各个?|每个|其他|其它|别的)的?(?:空压|冷)?站")
SITE_WORD_RE = re.compile(r"[0-9０-９一二三四五六七八九十两]+\s*[号#＃](?:(?![机在的里])[\u4e00-\u9fff]){0,4}站")   # 编号后必须有「号 / #」
ONLY_HERE = "这里只能查本站（{}）的数据，查不了别的站。"
# 操作请求（eval-real-6 op-stop）：有操作动词 + 祈使说法，且不是查询句（「空压机开着吗」「什么时候启动的」「启动了几次」）。
# 误判只多一句说明。api 侧 agent_chat.py 在另一个 PR，固定句先放这里。
OP_TEXT = "平台只能查看数据，不能远程操作设备（启停、复位、改设定值），请到现场或控制柜上操作"
_OP_VERB = re.compile(r"关掉|关闭|关停|停机|停掉|启动|开机|打开|复位|调到|调成|设定|设置为|改成")
_OP_ASK = re.compile(r"把|帮我|帮忙|请(?!问)|给我|麻烦|一下|起来|吧")   # 「请问」不算祈使
_OP_QUERY = re.compile(r"吗|什么时候|何时|几次|多少|是否|有没有|[了过]没|怎么样|次数|时长|多久|记录|为什么|原因|时间|以来|之前|之后|前的|后的|查|看|分析")
_OP_SAID = re.compile(r"(不能|无法|不支持).{0,12}(操作|远程|控制)")


# 明确的祈使操作结构（「把 / 帮我 / 请 / 麻烦 … 操作动词」，中间不隔标点和 看 / 查 / 分析，动词后面不是 以来 / 前后 / 时间 / 原因 …）：
# 后面跟着查询也算操作请求（「请启动2号空压机，然后查看功率」）。查询词只用来排除没有这种结构的句子。
# 线上 12/12：「请告诉我1号空压机今天启动了几次」被当成操作。动词后面接「了几 / 过几 / 了没 / 多少 / 多久」是在问发生过的事，
# 中间有「告诉 / 统计 / 计算」是让平台报数，都不算。只排除这些词，不排除单字（「打开过滤器」「复位告警」「启动几台」仍是操作，评审 r1）。
_OP_MID = r"(?:(?!告诉|统计|计算(?!机))[^，。,；;？?！!看查析]){0,15}?"
_OP_STRONG = re.compile(r"(?:把|帮我|帮忙|请(?!问)|麻烦)" + _OP_MID + r"(?:" + _OP_VERB.pattern +
                        r")(?!以来|之前|之后|前(?![查看])|后(?![查看])|时间|原因|记录|次数|多久|多少|多长|的|了[吗没几多]|过[吗没几多的]|几次)")


def is_op(question: str) -> bool:
    return bool(_OP_STRONG.search(question) or
                (_OP_VERB.search(question) and _OP_ASK.search(question) and not _OP_QUERY.search(question)))


def op_answer(answer: str, replaced: bool) -> str:
    """操作请求：本该换成「没查到数据」时给 OP_TEXT；否则前 30 字没说明不能操作就在前面补上。"""
    if replaced:
        return OP_TEXT
    return answer if _OP_SAID.search(answer[:30]) else f"{OP_TEXT}。{answer}"


def other_site(question: str, name: str, others: list[str]) -> bool:
    """问题问的是别的站或所有站：说了「所有站」这类词、说了本租户别的站名 / 站码，或「N号…站」的编号和本站名不同
    （「看一下站内压力」「一站式」没有明确站名，不算）。"""
    k, own = devfind.key(question), devfind.key(name)
    rest = k.replace(own, "") if own else k
    if ALL_SITES_RE.search(question) or any(len(o) >= 2 and o != own and o in rest for o in map(devfind.key, others)):
        return True
    nums = lambda x: re.findall(r"\d+", x)   # noqa: E731
    return any(nums(devfind.key(w)) != nums(own) for w in SITE_WORD_RE.findall(question) if devfind.key(w) != own)


# 累计量（计数器）测点：电能、累计运行小时、累计启动次数、累计流量……（device_types.KEYS 的说明里标了「计数器」）
COUNTER_KEYS = frozenset(k for k, (_, d) in _KEYS.items() if "计数器" in d)
# 累计电量的按天用量不在 agent 侧拿读数相减，取用能分析接口（energy.py 口径：小时末值相邻相减，回退 / 跳变的小时不计）
COUNTER_NOTE = "当天用电 kwh 取自用能分析（和用能分析页同一口径），不是读数；直接用 kwh，并按 notes 说明"
COUNTER_HIST = "累计读数（计数器），不是区间用量；要用量请用 get_daily 按天查，不要拿这里的读数相减或当用量"
COUNTER_DEGRADE = "问答暂不提供这个测点的按天用量，请到用能分析页查看"   # 累计运行小时等非电能计数器、用能分析不可用（404 / 403）、或这块表不在用能分析的在用电表里时
COUNTER_EXPORT_HIST = "反向电能累计读数（计数器），不是区间用量；平台暂不算它的按天电量，不要拿这里的读数相减"
COUNTER_EXPORT = "平台暂不算反向电能的按天电量（用能分析只算正向）；要看累计读数可以查实时或历史"
COUNTER_EMPTY = "这一天没有数据，不给用量"
COUNTER_JUMPS = "期间读数有回退，数值可能偏小（回退的那几个小时不计）"
COUNTER_INCOMPLETE = "数据不全（覆盖率 {:.0%}），数值只是有数据部分的和，回答必须说明不完整"
COUNTER_ESTIMATED = "有部分是按功率估算的"


def is_counter(point_id: str) -> bool:
    return point_id.split(":", 1)[-1] in COUNTER_KEYS and not point_id.startswith("site:")


def has_value(r: dict) -> bool:
    """一个测点结果里有没有真正的值：实时 value 非空；历史有聚合行；按日的统计里有非空的数（n 不算）；计数器有增量。"""
    return (r.get("value") is not None or bool(r.get("rows")) or r.get("kwh") is not None
            or any(v is not None for k, v in (r.get("stats") or {}).items() if k != "n"))


def scrub_sites(text: str, own: tuple[str, ...], others: list[str]) -> str:
    """回答里出现本租户别的站名 / 站码（模型复述了问题）就换成「其他站」；本站名、站码里的那一段不动。空白不论。
    做法：找出每个别站标识的全部出现位置（可重叠）；整段落在某个本站标识出现区间内的不算（别站名是本站名的一部分），
    其余出现位置都标记；相连或重叠的标记区间合并后各换成一个「其他站」。这样前缀（st-a / st-a1）、交叉（甲站 / 站二期）都覆盖得到。
    本站出现区间和某个合并后的标记区间有交集时（已被换坏），它不再「罩住」里面的别站标识：从 mine 去掉后重算，直到 mine 不变。"""
    squash = lambda o: re.sub(r"\s+", "", o)   # noqa: E731
    rx = lambda a: re.compile("(?=(" + r"\s*".join(map(re.escape, a)) + "))")   # noqa: E731  前瞻：取到所有重叠出现
    spans = lambda a: [(m.start(1), m.end(1)) for m in rx(a).finditer(text)]   # noqa: E731
    other = {squash(o) for o in others if len(squash(o)) >= 2}
    if not other:
        return text
    mine = [sp for a in {squash(o) for o in own if o and squash(o)} for sp in spans(a)]
    found = [sp for a in other for sp in spans(a)]
    while True:
        hits = sorted(sp for sp in found if not any(s0 <= sp[0] and sp[1] <= e0 for s0, e0 in mine))
        merged: list[list[int]] = []
        for a, b in hits:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        kept = [(s0, e0) for s0, e0 in mine if not any(s0 < b and a < e0 for a, b in merged)]
        if kept == mine:
            break
        mine = kept
    for a, b in reversed(merged):
        text = text[:a] + "其他站" + text[b:]
    return text


# 「名称（位号）」：括号内容长得像位号（字母开头，带连字符，或纯字母 + 数字：ac-2、meter-c2、c2），且紧跟在名称后面。
# 名称自己带一段括号时（「1号空压机（75 kW 定频）（c1）」）那段算名称；并进同一个括号的写法（「…（75 kW 定频，c1）」）也认（12/12 线上）
_HEAD = r"[^\n（(）)，。；、：:！？!?,;]{1,16}?"
_INNER = r"[^\n（()），,]{1,16}"
_CODE = r"[A-Za-z][A-Za-z0-9_]*-[A-Za-z0-9_\-]+|[A-Za-z]+\d+"
_PAREN_CODE = re.compile(rf"({_HEAD}(?:\s*[（(]{_INNER}[)）])?)\s*[（(]\s*(?:({_INNER})[，,]\s*)?({_CODE})\s*[)）]")


def fix_codes(text: str, names: dict[str, str]) -> str:
    """回答里「名称（位号）」：前面紧挨着的名称能对上本站某一台（本轮设备、候选、工具结果里见过的；按 devfind 归一比，
    只有一台对得上才算）→ 整段换成那台的「名称（位号）」（位号写错、照抄提示词例子的都纠正；括号里已是正确写法时结果不变，
    后面 tag_devices 也不会再套一层）。对不上、或括号内容不像位号（380V、24h、m3、T1、GA37VSD、估算）→ 一律不动。
    names = 位号 → 名称。"""
    keys, core = {}, {}
    for c, n in names.items():
        keys.setdefault(devfind.key(n), set()).add(c)
        if m := _TAIL_PAREN.match(n):   # 「1# 空压机（c1）」：只写了括号前那段，也认（只对得上一台时）
            core.setdefault(devfind.key(m.group(1)), set()).add(c)
    for k, cs in core.items():   # 和别台的全名撞了（「1号空压机」和「1号空压机（备用）」）：对不上唯一一台，不改（Codex r2）
        keys[k] = keys.get(k, set()) | cs

    def sub(m):
        head = m.group(1) + (f"（{m.group(2)}）" if m.group(2) else "")
        for i in range(len(head)):
            if not devfind.key(head[i]):   # 开头的「、空格等不算名称：留在原处，引号仍成对
                continue
            hit = keys.get(devfind.key(head[i:])) if devfind.key(head[i:]) else None
            if hit and len(hit) == 1:
                c = next(iter(hit))
                return head[:i] + device_label(names[c], c)
        return m.group(0)
    return _PAREN_CODE.sub(sub, text)


def _in_paren(text: str, i: int) -> bool:
    """text[i] 是不是在括号里面（按层数数：前面左括号比右括号多）。"""
    depth = 0
    for ch in text[:i]:
        if ch in "（(":
            depth += 1
        elif ch in "）)" and depth:
            depth -= 1
    return depth > 0


def tag_devices(text: str, devices: dict[str, str]) -> str:
    """回答里的设备统一成「名称（位号）」：只写了名称、只写了位号、半角括号的都补齐（devices = 位号 → 名称，本轮确定的设备）。
    一次替换（换过的字不会再被扫到）；同一位置长的优先；两台同名时名称不知道是哪台，只补位号那一种写法。
    已经在括号里的位号、名称（「东边那台（c1）」「…（75 kW 定频，c1）」「状态（1# 空压机）」），和后面括号里已带位号的名称
    （「2号空压机（启停，c2）」）不再补：补了就是两层括号（12/12 线上）。"""
    names = list(devices.values())
    codes = "|".join(re.escape(c) for c in sorted(devices, key=len, reverse=True))
    alts = []   # (优先级, 正则, 名称, 位号, 完整写法？)：完整写法最先，其次按字面长度（「2号空压机2」先于「2号空压机」）
    for c, n in devices.items():
        full = [re.escape(device_label(n, c)), rf"{re.escape(n)}\s*[（(]\s*{re.escape(c)}\s*[)）]"]
        alts.append((1000, "|".join(full), n, c, True))
        alts.append((len(c), rf"(?<![{CODE_CH}]){re.escape(c)}(?![{CODE_CH}])", n, c, False))
        has_code = rf"(?!\s*[（(][^（()）\n]{{0,20}}?(?<![{CODE_CH}])(?:{codes})\s*[)）])"   # 后面的括号里已写了（本轮任一台的）位号
        if names.count(n) == 1:
            alts.append((len(n), NAME_LEFT + re.escape(n) + has_code + NAME_RIGHT, n, c, False))
            if (m := _TAIL_PAREN.match(n)) and [x for x in names if _TAIL_PAREN.sub(r"\1", x) == m.group(1)] == [n]:
                # 只写了括号前那段（「1# 空压机」）：本轮只有这一台叫这个时补；后面已经跟着括号的不动（上面几条管）
                alts.append((len(m.group(1)), NAME_LEFT + re.escape(m.group(1)) + r"(?!\s*[（(])" + NAME_RIGHT, n, c, False))
    if not alts:
        return text
    alts.sort(key=lambda x: -x[0])
    pat = re.compile("|".join(f"({x[1]})" for x in alts))

    def sub(m):
        _, _, n, c, whole = alts[m.lastindex - 1]
        return device_label(n, c) if whole or not _in_paren(text, m.start()) else m.group(0)
    return pat.sub(sub, text)


class BatchSpy:
    """包一层模型客户端：每次回复带工具调用时，在工具开跑前把这一批交给 on_batch（loop.py 的事件里只有工具名，没有参数）。"""

    def __init__(self, model, on_batch):
        self.model, self.on_batch = model, on_batch

    def complete(self, *a, **kw):
        r = self.model.complete(*a, **kw)
        self.on_batch(r.tool_calls or [])
        return r


class Turn:
    """一个任务的状态：本轮确定的设备、候选、来源、调用记录、停下的原因。工具在线程池里并发跑，改动都在锁里。"""

    def __init__(self, station_id: int, code: str, picked: int | None, tz: str = tu.TZ):
        self.station_id, self.code, self.picked, self.tz = station_id, code, picked, tz
        self.devices: dict[str, str] = {}          # 位号 → 名称
        self.meters: dict[str, str] = {}           # 计量本轮设备的那些设备（电表、变频器）位号 → 名称
        self.via: dict[str, str] = {}              # 计量本轮设备的电表位号 / 测点 id → 被计量设备的位号
        self.points: list[str] = []                # 本轮设备可用的测点 id（自己的 + 计量它的电表的），测点被拒时列给模型
        self.hinted: list[str] = []                # 测点被拒时错误信息里列过的测点 id（续问用）
        self.names: dict[str, str] = {}            # 本轮候选、工具结果里见过的本站设备 位号 → 名称（回答里的位号按它纠正）
        self.pick: list[dict] | None = None        # need_pick 时的候选
        self.near = False                          # need_pick 的候选里没有一台完全对得上（编号或类型不同）
        self.sources: list[dict] = []
        self.book = None                           # 带了附件时能引用的条目（entries.Book）：工具结果里的数也编上号
        self.tools: list[dict] = []
        self.halt: str | None = None               # need_pick / cap / gone
        self.lock = threading.Lock()
        self.finding: dict[str, int] = {}          # 这一批里要等的 find_device：q → 还没跑完的个数（数据工具先等它们，见 wait_found）
        self.found_cv = threading.Condition(self.lock)

    def expect(self, tool_calls, reg: Registry) -> None:
        """模型给出一批工具调用时（工具开跑前）按 q 记下要等的 find_device。只数前 TOOL_WORKERS 个：线程池先进先出，
        这些一定有线程跑；排在后面的不等（否则前面的数据工具占满线程、它永远轮不到）。参数不合法的不会跑，不计入。
        只有这里记过的 q 完成时才递减（别的 find_device 完成不抵消）。"""
        from .loop import _parse_args
        pending: dict[str, int] = {}
        for c in tool_calls[:TOOL_WORKERS]:
            if c.name != "find_device":
                continue
            try:
                args = _parse_args(c.arguments)
            except (ValueError, TypeError):
                continue
            if not reg.validate(c.name, args):
                pending[args["q"]] = pending.get(args["q"], 0) + 1
        with self.lock:
            self.finding = pending

    def done_finding(self, q) -> None:
        with self.lock:
            if self.finding.get(q):
                self.finding[q] -= 1
                self.found_cv.notify_all()

    def wait_found(self) -> None:
        """同一批里有 find_device 时，数据工具等它跑完再查（工具是并发跑的；否则拼错的测点拿不到「可用测点」提示）。
        走缓存的由 on_event 递减；其余意外最多等 FIND_WAIT_S。"""
        with self.lock:
            self.found_cv.wait_for(lambda: not any(self.finding.values()), timeout=FIND_WAIT_S)

    def found(self, q: str, d: dict) -> dict:
        self.see(d)
        items = [{"device_id": c.get("device_id"), "code": c.get("code"), "name": c.get("name"), "type_name": c.get("type_name") or "",
                  "area": c.get("area") or [], "score": c.get("score"), "term": q} for c in d.get("candidates") or []]
        if d.get("status") == "unique" and items:
            hit = items[0]
        else:   # 拿不准时，用户上一轮点过的那台在候选里就用它
            hit = next((c for c in items if self.picked is not None and c["device_id"] == self.picked), None)
        if hit is None:
            with self.lock:
                self.pick, self.halt = items, self.halt or "need_pick"
                self.near = devfind.loose(q, d.get("candidates") or [])
            return {"status": "need_pick", "note": "程序会请用户在候选里点选；不要再调用工具，也不要回答"}
        return self.pin(hit)

    def pin(self, hit: dict) -> dict:
        """确定一台设备（find_device 唯一命中、拿不准时用了点选的那台、或开头按点选预先放进来的那台）。"""
        with self.lock:
            self.devices[hit["code"]] = hit["name"]
        return {"status": "found", "device": {k: hit.get(k) for k in ("code", "name", "type_name", "area")},
                "note": "数据工具只能用这台设备的测点（测点 id 前半段 = 位号）"}

    def attach(self, res: dict, rt: dict) -> dict:
        self.see(rt)
        return self._attach(res, rt)

    def _attach(self, res: dict, rt: dict) -> dict:
        """找到的设备补上它自己的测点和「计量它的电表」（实时接口里设备卡片的 machine / measures = 它，或测点的 measures = 它）；
        电表的这些测点算作这台设备的（allowed 放行），来源里也记在这台设备名下。"""
        code = res["device"]["code"]
        own, meters = [], []
        for dv in rt.get("devices") or []:
            ids = [f"{dv.get('code')}:{p.get('key')}" for p in dv.get("points") or []]
            if dv.get("code") == code:
                own = ids
            elif code in ((dv.get("machine") or {}).get("code"), (dv.get("measures") or {}).get("code")):
                meters.append({"code": dv["code"], "name": dv.get("name"), "points": ids})
                with self.lock:
                    self.via[dv["code"]] = code
                    self.meters[dv["code"]] = dv.get("name") or dv["code"]
            elif pts := [i for i, p in zip(ids, dv.get("points") or []) if (p.get("measures") or {}).get("code") == code]:
                meters.append({"code": dv["code"], "name": dv.get("name"), "points": pts})
                with self.lock:
                    self.via.update(dict.fromkeys(pts, code))
                    if dv.get("type_name") == devfind.METER:   # 一块表按回路分别计量几台：同样要说明数从它来
                        self.meters[dv["code"]] = dv.get("name") or dv["code"]
        res["device"]["points"] = own
        with self.lock:
            self.points += [p for p in own + [i for m in meters for i in m["points"]] if p not in self.points]
        if meters:
            res["measured_by"] = meters
            res["note"] += "；它的功率 / 电量等在 measured_by 列出的电表测点上（它自己有功率测点的用自己的），直接用这些测点 id 查，不要自己拼测点名"
        elif not own:
            res["note"] += "；这台设备在平台上没有测点"
        return res

    def guard(self, t: Tool) -> Tool:
        """包一层：site 必须是任务的站；测点只能是本轮确定的设备（或站级虚拟点 site:*）；成功后记数据来源。"""
        def fn(**kw):
            self.wait_found()
            if kw.get("site") != self.code:
                raise ToolError(f"只能查本站（{self.code}）")
            if not all(self.allowed(p) for p in kw.get("points") or []):
                with self.lock:   # 同一批里 find_device 先跑完时，直接列出可用的测点（都是本站、本轮设备的）
                    self.hinted = self.points[:12]
                    ok = "、".join(self.hinted)
                raise ToolError("测点所属的设备不是本轮找到的设备（站级只有 site:p_total、site:p_tank、site:p_outlet）："
                                + (f"本轮设备可用的测点 id：{ok}，用这些 id 重新查，查到之前不要回答" if ok else
                                   "先用 find_device 找到设备（同一批调用的等它结果回来），用它给的 device.points 或 measured_by 里的测点 id 重新查，查到之前不要回答"))
            rng = None
            if t.name in RANGE_TOOLS:
                try:
                    rng = [tu.fmt(x) for x in tu.resolve(kw.get("hours"), kw.get("start"), kw.get("end"), max_days=90)]
                except ToolError:
                    pass
            v = units.tidy_result(t.name, self.only_found(t.name, t.fn(**kw)))
            self.add_source(t.name, v, rng)
            self.see(v)
            if self.book:
                self.book.add_known(v)
                v = self.number(t.name, v)
            return v
        props = {**t.parameters["properties"], "site": {"type": "string", "enum": [self.code], "description": f"固定填本站站码 {self.code}"}}
        if "points" in props:   # 原描述里的例子是实验台的测点，问别的站时不给模型看
            props["points"] = {**props["points"], "items": {**props["points"]["items"], "description": POINT_DESC}}
        desc = t.description.replace("site 可填 all 表示所有可见站。", "")
        return Tool(t.name, desc, {**t.parameters, "properties": props}, fn, t.kind, t.meta)

    def unsupported(self, answer: str) -> bool:
        """回答里的数没有来源，要换成固定句（来源只在工具真的取到非空值时才记）：
        ① 本轮一条有值的来源都没有，回答里却有数字结论（has_figures），不管调没调过工具；
           只找设备、不带数字的回答（「有，2号空压机在本站」「本站有 3 台空压机」）照常给；
        ② 本轮确定了设备、按设备查过测点（实时 / 历史 / 按天，测点不全是站级 site:*），但没有一条来源记在这台设备名下
           （总览成功 + 设备测点失败时模型照样会编数）。"""
        return self.missed() if self.sources else has_figures(answer, {**self.meters, **self.devices})

    def missed(self) -> bool:
        """确定了设备、按设备查过测点，却没有一条来源记在它名下（上面的 ②）。"""
        dev_query = any(t["name"] in POINT_TOOLS and (not isinstance(t.get("args"), dict) or not t["args"].get("points")
                                                       or any(not str(p).startswith("site:") for p in t["args"]["points"]))
                        for t in self.tools)
        return bool(self.devices) and dev_query and not any(s.get("devices") for s in self.sources)

    def labels(self) -> dict[str, str]:
        """回答里要补位号的：本轮设备 + 计量它们的表（和设备同名的表不算，免得设备自己的位号补不上）。"""
        return {**{c: n for c, n in self.meters.items() if n not in self.devices.values()}, **self.devices}

    def meter_note(self, answer: str) -> str:
        """回答里的数是从计量它的电表来的、又没提这块表 → 末尾补一句「功率取自……」。按实际取到值的测点算，不看模型怎么说。"""
        got: dict[str, set[str]] = {}
        used = [w for w, rx in (("功率", r"kW(?!h)|千瓦(?!时)"), ("电量", r"kWh|千瓦时|度电")) if re.search(rx, answer)]   # 功率测点的历史 / 按日结果里两样都有：看回答写了哪样
        for s in self.sources:
            for c, k in (p.split(":", 1) for p in s.get("points") or []):
                if c in self.meters and c not in self.devices:
                    got.setdefault(c, set()).add("电量" if k == E_KEY else "数据" if k != "p_total"
                                                 else "功率" if s["label"] == SOURCE_LABELS["get_realtime"] else "、".join(used) or "数据")
        rest = {c: w for c, w in got.items() if not re.search(rf"(?<![{CODE_CH}]){re.escape(c)}(?![{CODE_CH}])", answer)}
        if not rest:
            return answer
        said = {w for x in rest.values() for y in x for w in y.split("、")}
        what = "数据" if "数据" in said else "、".join(w for w in ("功率", "电量") if w in said)
        return f"{answer.rstrip()}\n{what}取自{'、'.join(device_label(self.meters[c], c) for c in rest)}。"

    def retry_points(self, answer: str) -> list[str]:
        """测点被拒、错误信息里给过可用测点，模型却没重查就作答（回答要换成固定句、本轮设备名下没有来源）→ 给续问用的测点。"""
        if self.hinted and self.devices and not any(s.get("devices") for s in self.sources) and self.unsupported(answer):
            return self.hinted
        return []

    def see(self, v) -> None:
        """记下工具结果里出现的本站设备（带 code / id 和 name 的条目）。"""
        found: dict[str, str] = {}

        def walk(x):
            if isinstance(x, dict):
                c, n = x.get("code") or x.get("id"), x.get("name")
                if isinstance(c, str) and isinstance(n, str) and c and n and ":" not in c and c not in ("site", self.code):
                    found[c] = n
                for y in x.values():
                    walk(y)
            elif isinstance(x, list):
                for y in x:
                    walk(y)
        walk(v)
        with self.lock:
            self.names.update(found)

    def owner(self, point_id: str) -> str | None:
        """测点属于本轮哪台设备（自己的，或计量它的电表上的）；都不是 → None。"""
        dev = point_id.split(":", 1)[0]
        return dev if dev in self.devices else self.via.get(dev) or self.via.get(point_id)

    def allowed(self, point_id: str) -> bool:
        return point_id in SITE_POINTS or self.owner(point_id) is not None

    def only_found(self, name: str, v):
        """实时值 / 历史曲线的结果只留本轮确定的设备和站级虚拟点（不传 points 时平台给的是全站）。总览、告警、计算类按站级放行。"""
        if not isinstance(v, dict):
            return v
        with self.lock:
            if name == "get_realtime":
                v = {**v, "points": [r for r in v.get("points") or [] if self.allowed(str(r.get("id")))]}
                if "available" in v:
                    v["available"] = [p for p in v["available"] if self.allowed(p)]
            elif name == "get_history":   # 计数器：只标明是累计读数、不给增量（这里的行是再聚合过的，看不出格内回退）；用量走 get_daily。
                # data.get_history 巡检 / 命令行也用，这里只在问答里加
                v = {**v, "series": [{**{k: y for k, y in x.items() if k != "stats"}, "counter": COUNTER_EXPORT_HIST if str(x.get("id")).endswith(":energy_exp_kwh") else COUNTER_HIST, "increment": None}
                                     if is_counter(str(x.get("id"))) else x for x in v.get("series") or [] if self.allowed(str(x.get("id")))]}
            elif name == "get_daily":
                v = {**v, "days": [{**d, "series": [x for x in d.get("series") or [] if self.allowed(str(x.get("id")))]}
                                   for d in v.get("days") or []]}
        return v

    def add_source(self, name: str, v, rng) -> None:
        """来源只按工具实际返回的测点汇总（不用模型传进来的参数）。按日汇总每天一条，各带当天的起止时间。"""
        if name == "get_daily" and isinstance(v, dict):
            for d in v.get("days") or []:
                if d.get("start"):
                    self._add(name, {"series": d.get("series")}, [d["start"], d["end"]], "series")
            return
        self._add(name, v, rng, {"get_realtime": "points", "get_history": "series"}.get(name))

    def values(self, r: dict) -> list[dict]:
        """来源里的一个测点：名称、所属设备（site:* 是全站，没有设备）、单位和给模型看的那几个数（取位之后的，和回答里照抄的一样）。
        电量另起一项，单位 kWh。计数器的历史曲线只给名称：读数不是用量，不放数。"""
        pid, st = str(r["id"]), r.get("stats") or {}
        code = pid.split(":", 1)[0]
        name = {**self.names, **self.meters, **self.devices}.get(code)
        head = {"point": pid, "device": None if pid in SITE_POINTS else device_label(name, code) if name else code}
        num = lambda agg, v: [{"agg": agg, "value": v}] if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else []  # noqa: E731
        vals = num("last", r.get("value")) + [y for k in ("avg", "max", "min") for y in num(k, st.get(k))]
        kwh = num("sum", r["kwh"] if r.get("kwh") is not None else st.get("kwh"))
        out = [{**head, "name": r.get("name") or "", "unit": r.get("unit") or "", "values": vals}] if vals or not kwh else []
        return out + ([{**head, "name": "电量", "unit": "kWh", "values": kwh}] if kwh else [])

    def number(self, name: str, v):
        """带了附件的一问：测点的数编上号（refs：last / avg / max / min / sum → 平N），和附件的数放在一起算。"""
        def one(r):
            if not isinstance(r, dict) or not r.get("id") or r.get("error") or not has_value(r):
                return r
            with self.lock:
                refs = {x["agg"]: self.book.add_platform(x["value"], i["unit"]) for i in self.values(r) for x in i["values"]}
            return {**r, "refs": refs} if refs else r
        if not isinstance(v, dict):
            return v
        if name == "get_daily":
            return {**v, "days": [{**d, "series": [one(x) for x in d["series"]]} if d.get("series") else d for d in v.get("days") or []]}
        key = {"get_realtime": "points", "get_history": "series"}.get(name)
        return {**v, key: [one(x) for x in v.get(key) or []]} if key else v

    def _add(self, name: str, v, rng, rows_key: str | None) -> None:
        src: dict = {"label": SOURCE_LABELS.get(name, "平台数据")}
        rows = v.get(rows_key) if rows_key and isinstance(v, dict) else None
        pts = [str(r["id"]) for r in rows or [] if isinstance(r, dict) and r.get("id") and not r.get("error") and has_value(r)]
        if rows_key and not pts:   # 实时值 / 历史曲线一个有值的测点都没取到（不存在、被滤掉、值为空、这天没数）：不算数据来源
            return
        devs = sorted({self.owner(p) for p in pts} - {None})
        if devs:
            src["devices"] = [device_label(self.devices[c], c) for c in devs]
        if pts:
            src["points"] = pts
            src["items"] = [i for x in rows if isinstance(x, dict) and x.get("id") in pts for i in self.values(x)]
        elif isinstance(v, dict) and name == "get_alarms":
            src["count"] = v.get("total") if v.get("total") is not None else v.get("returned")
        if rng:
            src["start"], src["end"] = rng
        elif isinstance(v, dict) and v.get("time"):
            src["at"] = str(v["time"])
        with self.lock:
            if src not in self.sources:
                self.sources.append(src)


def daily_series(x: dict, energy: dict | None = None) -> dict:
    """按日结果里的一条测点：计数器不给读数统计；电能测点给用能分析的当天电量（energy = breakdown 按电表（by=meter）那一项，None = 拿不到），
    其余累计量（累计运行小时、启动次数、累计流量）和拿不到的电表统一降级；其余测点给统计。"""
    if x.get("missing"):
        return {"id": x["id"], "error": "测点不存在"}
    out = {"id": x["id"], "name": x.get("name"), "unit": x.get("unit"), "missing_data_min": gap_min(x.get("gaps")),
           "n_gaps": len(x.get("gaps") or [])}
    if not is_counter(str(x["id"])):
        return {**out, "stats": x.get("stats") or {}}
    out = {k: out[k] for k in ("id", "name", "unit")}
    if str(x["id"]).endswith(":energy_exp_kwh"):   # 用能分析页也没有反向电能，别让人去那里找
        return {**out, "no_daily": COUNTER_EXPORT}
    if energy is None or not str(x["id"]).endswith(":" + E_KEY):
        return {**out, "no_daily": COUNTER_DEGRADE}
    if not energy.get("coverage"):                     # 0 或 null：这天没有数据（平台此时 kwh 是 0.0，不能当成用了 0）
        return {**out, "kwh": None, "no_daily": COUNTER_EMPTY}
    notes = [COUNTER_JUMPS] if energy.get("jumps") else []
    if energy.get("incomplete"):
        notes.append(COUNTER_INCOMPLETE.format(float(energy["coverage"])))
    if energy.get("estimated"):
        notes.append(COUNTER_ESTIMATED)
    return {**out, "kwh": energy.get("kwh"), "unit": "kWh", "counter": COUNTER_NOTE, **({"notes": notes} if notes else {})}


class EnergyDays:
    """电能测点的按天电量：GET /api/stations/{本站}/energy/breakdown?by=meter（锁站客户端拼路径），一天一次请求，
    每块在用电表一项（总表、未归类分表也在；12/12 前按大类逐个找，总表和未归类分表找不到只能降级）。
    接口不可用（ENERGY_CONFIG 关 404、没开通能源模块 403 等）、表不在用 → None（降级）。"""

    def __init__(self, api, meters: list[str]):
        self.api, self.meters, self.dead = api, set(meters), False

    def day(self, ds: str) -> dict[str, dict]:
        if self.dead or not self.meters:
            return {}
        try:
            items = self.api.get(self.api.energy_path(), {"start": ds, "end": ds, "by": "meter"}).get("items") or []
        except ToolError:   # 404 feature_disabled / 403 product_not_enabled / 其他：本次调用里的电能测点都降级
            self.dead = True
            return {}
        return {i["meter_code"]: i for i in items if i.get("meter_code") in self.meters}


def gap_min(gaps) -> float:
    """缺数分钟数，同 data.get_history 的 missing_data_min 口径（gaps = [[开始 ms, 结束 ms], ...]）。"""
    return round(sum(g[1] - g[0] for g in gaps or [] if isinstance(g, (list, tuple)) and len(g) >= 2) / 60000, 1)


def chat_registry(api: SiteLock, turn: Turn, cfg) -> Registry:
    """问答的工具集：没有 list_sites；计算类只在本站配了计算参数时给；全部包一层 turn.guard；另加 find_device。"""
    from .tools import compressor, data
    tools = [t for t in data.build(api, cfg.sites, units.tidy) if t.name != "list_sites"]
    if (cfg.sites.get(turn.code) or {}).get("kind"):
        tools += compressor.build(api, cfg.sites)
    reg = Registry()
    for t in tools:
        reg.register(turn.guard(t))

    def find_device(q: str):
        try:
            res = turn.found(q, api.get(api.find_path(), {"q": q}))
            if res["status"] == "found":
                try:
                    res = turn.attach(res, api.get("/api/realtime"))
                except ToolError:   # 补不上测点就按原样给
                    pass
            return res
        finally:
            turn.done_finding(q)

    def get_daily(site: str, points: list[str], dates: list[str]):
        """每个自然日（本站时区 00:00–24:00，今天到现在）单独调一次历史接口，取平台算好的统计（功率测点带当天电量 kwh）。"""
        tz, days = ZoneInfo(turn.tz), []
        now = datetime.now(tz)
        energy = EnergyDays(api, [p.split(":", 1)[0] for p in points if p.endswith(":" + E_KEY) and not p.startswith("site:")])
        for ds in sorted(set(dates)):
            try:
                d0 = datetime.strptime(ds, "%Y-%m-%d").replace(tzinfo=tz)
                if not 2000 <= d0.year <= now.year + 1:
                    raise ValueError
            except ValueError:
                raise ToolError(f"日期不对：{ds!r}（应为 'YYYY-MM-DD'，2000 年到明年）") from None
            d1 = min(d0 + timedelta(days=1), now)
            if d1 <= d0:
                days.append({"date": ds, "error": "这一天还没到"})
                continue
            h = api.get("/api/history", {"points": ",".join(points), "start": tu.ms(d0), "end": tu.ms(d1)})
            got = energy.day(ds)
            days.append({"date": ds, "start": tu.fmt(d0, turn.tz), "end": tu.fmt(d1, turn.tz), "whole_day": d1 == d0 + timedelta(days=1),
                         "series": [daily_series(x, got.get(str(x.get("id")).split(":", 1)[0])) for x in h.get("series") or []]})
        return {"site": site, "days": days, "note": "每天的数是平台按这一天单独算的（kwh = 当天电量）；比较时用 changes 里算好的差，不要再拆分或推算。"
                "missing_data_min > 0 的日子有缺数，kwh 偏小：比较时要在回答里说明"}
    reg.register(turn.guard(Tool(
        "get_daily", "按自然日（本站时区 00:00–24:00；今天算到现在）分别统计测点：每天单独给最小 / 均值 / 最大，功率测点另给当天电量 kwh。"
        "问「昨天」「前天」「12月10日」或要比较几天时用它，每天一个数，不要用一段合计自己拆。有缺数的日子（missing_data_min > 0）比较时要说明。"
        "电能测点（energy_imp_kwh）给的是当天用电 kwh（和用能分析页同一口径），直接用它，不要用读数；notes 里的说明（读数回退、数据不全、"
        "按功率估算）回答里必须照说；给了 no_daily 时照它的原文说，不要用读数或其他数推算。",
        {"type": "object", "additionalProperties": False, "required": ["site", "points", "dates"],
         "properties": {"site": {"type": "string"},
                        "points": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string", "description": POINT_DESC}},
                        "dates": {"type": "array", "minItems": 1, "maxItems": 7, "description": "要查的日期（本站时区），例如 ['2026-12-09', '2026-12-10']",
                                  "items": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}}}},
        get_daily)))
    reg.register(Tool("find_device", "在本站按用户的说法找设备（名称、位号、别名、类型、型号、区域；支持拼音、首字母、错别字）。"
                      "问到具体设备时先调它；只有它确定的设备才能用于数据工具。",
                      {"type": "object", "additionalProperties": False, "required": ["q"],
                       "properties": {"q": {"type": "string", "minLength": 1, "maxLength": 40,
                                            "description": "用户说的设备那一段原话，例如「2号空压机」「老二」「3号车间的空压机」"}}},
                      find_device))
    return reg


# 点选重问：先取本人在本站、这个任务之前「最近一次」need_pick，被点设备在它的候选里才用（位号、名称是那一轮 find_device 给的），
# 开头就放进候选集合；不在里面就不放（12a 原有行为：只在 find_device 拿不准时用来选）。agent_chat 不存 pick_from，
# 传了 pick_from 而它不是最近一轮时同样不放（往保守的方向）。
PICKED_SQL = ("WITH last AS (SELECT candidates FROM agent_chat WHERE station_id = %(sid)s AND user_id = %(uid)s AND status = 'need_pick' "
              "AND id < %(id)s ORDER BY id DESC LIMIT 1) "
              "SELECT c FROM last, jsonb_array_elements(CASE WHEN jsonb_typeof(last.candidates) = 'array' THEN last.candidates "
              "ELSE '[]'::jsonb END) c WHERE c->'device_id' = to_jsonb(%(did)s::bigint) LIMIT 1")
STATION_SQL = ("SELECT s.code, s.name, s.timezone, ARRAY(SELECT x FROM (SELECT o.id, o.name, o.code FROM station o "
               "WHERE o.tenant_id = s.tenant_id AND o.id <> s.id ORDER BY o.id LIMIT 500) o, unnest(ARRAY[o.name, o.code]) x), (SELECT coalesce(sum(c.cost_cny_est), 0) FROM agent_chat c WHERE c.station_id = s.id "
               "AND c.id <> %(id)s AND c.created_at >= date_trunc('day', now() AT TIME ZONE s.timezone) AT TIME ZONE s.timezone)::float8 "
               "FROM station s WHERE s.id = %(sid)s")


EMPTY_ANSWER = "（模型没有给出回答）"   # 同 loop.py


def file_answer(answer: str, silent: bool, files, turn: Turn, asked: str, need: bool, scrub) -> str:
    """带附件的回答：编号换成原文里的数，后面接固定的说明。说明只看查到了什么，不看模型说了什么。原文本身放在来源里（files.sources）。"""
    out = chat_files.NO_WORDS if silent or answer.strip() in ("", AC.NO_DATA_TEXT, EMPTY_ANSWER) else files.book.fill(answer).rstrip()
    tail = []
    own = files.book.own(_HARMLESS)
    log.info("附件问答：引用 %d 条，自己写的数 %d 个，其中没有出处的 %d 个", len(files.book.cited), len(files.book.said(_HARMLESS)), len(own))   # 只记个数，不记内容
    if own:
        tail.append(chat_files.OWN.format("、".join(f"「{x}」" for x in own[:6]) + ("等" if len(own) > 6 else "")))
    if turn.sources and (note := turn.meter_note(out)[len(out):].strip()):   # 只清理补上的这句，原文里的字不动
        tail.append(scrub(note))
    if chat_files.GENERAL_RE.search(asked + files.text):
        tail.append(chat_files.GENERAL)
    if not turn.sources:
        tail.append(chat_files.NO_PLATFORM if need else chat_files.ONLY_FILE)
    elif turn.missed():
        tail.append(chat_files.NO_DEVICE.format("、".join(turn.devices.values())))
    return "\n\n".join([out, *tail])


def mixed_tail(answer: str, verdict) -> str:
    """夹带的问题：回答末尾说明其余内容不答（模型自己写了就不补）。"""
    if verdict is None or verdict.v != "mixed" or AC.MIXED_TAIL in answer:
        return answer
    return f"{answer.rstrip()}\n\n{AC.MIXED_TAIL}。"


class Answerer:
    """问答线程的处理函数（一个线程一个实例）：ai-chat 客户端和模型客户端整个线程共用，第一次用到时才建（关着开关时什么都不建）。"""

    def __init__(self, cfg, api=None, model=None, on_raw_answer=None, small=None, helper=None, vision=None):
        self.cfg, self._api, self._model, self._small, self._helper, self._vision = cfg, api, model, small, helper, vision
        self.on_raw_answer = on_raw_answer   # 只供评测 / 测试：(任务 id, 模型原话)；原话不进库、不进日志

    def api(self):
        if self._api is None:
            from .tools.platform_api import PlatformAPI
            self._api = PlatformAPI(replace(self.cfg.platform, user_env="NEWCO_CHAT_API_USER", password_env="NEWCO_CHAT_API_PASSWORD"))
        return self._api

    def model(self):
        if self._model is None:
            from .llm import OpenAICompatModel
            self._model = OpenAICompatModel(replace(self.cfg.model, max_retries=0))   # 重试会突破 240 秒总时长
        return self._model

    def small(self):
        """判范围用的小模型（AI_CHAT_SCOPE）：和主模型同一个接口、同一把密钥。"""
        if self._small is None:
            from .llm import OpenAICompatModel
            sc = self.cfg.chat_scope
            self._small = OpenAICompatModel(replace(self.cfg.model, model=sc.model, max_tokens=sc.max_tokens, timeout_s=sc.timeout_s,
                                                    temperature=0, max_retries=0))
        return self._small

    def helper(self):
        """答「平台怎么用」的模型：主模型，输出短一些。"""
        if self._helper is None:
            from .llm import OpenAICompatModel
            self._helper = OpenAICompatModel(replace(self.cfg.model, max_tokens=AC.USAGE_MAX_TOKENS, temperature=0, max_retries=0))
        return self._helper

    def vision(self):
        """看图的模型（AI_CHAT_FILES）：和主模型同一个接口、同一把密钥。"""
        if self._vision is None:
            from .llm import OpenAICompatModel
            fc = self.cfg.chat_files
            self._vision = OpenAICompatModel(replace(self.cfg.model, model=fc.vision_model, max_tokens=fc.max_tokens, timeout_s=fc.timeout_s,
                                                     temperature=0, max_retries=0))
        return self._vision

    def usage_answer(self, asked: str, prev: str | None, bill, timeout_s: float) -> str | None:
        """平台使用题：一次不带工具的调用，只按功能清单答。None = 其实要查数据，或这次调用失败 → 照常走工具循环。"""
        from .llm import ModelError
        from .prompts import PLATFORM_HELP, usage_prompt
        msg = asked + (f"\n（上一问：{prev}）" if prev and len(scope.norm(asked)) <= scope.NOTE_MAX_CHARS else "")
        try:
            rep = self.helper().complete([{"role": "system", "content": usage_prompt()}, {"role": "user", "content": msg}], None, timeout_s=timeout_s)
        except ModelError as e:
            log.warning("平台使用题：模型调用失败（%s），改走工具循环", type(e).__name__)
            return None
        bill(rep.usage or {})
        text = (rep.content or "").strip()
        if not text or rep.finish_reason == "length" or re.search(r"need[_\s-]?data", text, re.I):
            return None
        if scope.bare(text) == scope.bare(AC.USAGE_UNSURE_TEXT) or not scope.names_known(text, PLATFORM_HELP + asked):
            return None if scope.DATA_RE.search(scope.norm(asked)) else AC.USAGE_UNSURE_TEXT   # 带编号、「多少」的：可能是在要数据，再去查一遍
        return text

    def judge(self, q: TaskQueue, task: Task, on_usage) -> tuple[scope.Verdict, str | None]:
        """这一问和平台有没有关系 + 同一会话的上一问。点选重问沿用那一问的判定，不再判。"""
        row, sc = task.row, self.cfg.chat_scope
        question, prev = row["question"], None
        if row.get("session_id"):
            r = q.fetchone(scope.PREV_SQL, {"sid": int(row["station_id"]), "uid": row.get("user_id"), "sess": row["session_id"],
                                            "id": task.id, "win": sc.followup_window_min, "q": question})
            prev = scope.prev_text(r and r[0])
        if row.get("picked_device_id") is not None and (v := scope.from_pick(question, q.fetchone(scope.PICK_SQL, {
                "sid": int(row["station_id"]), "uid": row.get("user_id"), "did": row["picked_device_id"], "id": task.id}))):
            return v, prev
        return scope.classify(question, prev, sc, self.small, on_usage, task.left_s()), prev

    def __call__(self, q: TaskQueue, task: Task) -> None:
        from .insight import cost_cny
        from .loop import Agent
        from .prompts import PLATFORM_HELP, chat_prompt, file_prompt
        sid = int(task.row["station_id"])
        code, name, tz, others, spent = q.fetchone(STATION_SQL, {"id": task.id, "sid": sid})
        if spent >= AC.DAILY_CAP_CNY:
            q.finish(task.id, "refused", answer=AC.REFUSED_TEXT, sources=[], tokens=0, cost_cny_est=0)
            return
        if not (self.api().user and self.api().password):   # ai-chat 没配密码：查不了数，不花模型的钱
            log.error("问答账号未配置（NEWCO_CHAT_API_USER / NEWCO_CHAT_API_PASSWORD），任务 %s 置 failed", task.id)
            q.fail(task.id, "internal")
            return
        turn = Turn(sid, code, task.row.get("picked_device_id"), tz or tu.TZ)
        use = {"tokens": 0, "cost": 0.0}
        last = [None]

        def step(text):
            if text != last[0] and not q.add_step(task.id, text):
                turn.halt = "gone"   # 行已不是 running（超时被清理）
            last[0] = text

        def on_event(ev):
            if ev["type"] == "model":
                use["tokens"] += int(ev["usage"].get("total_tokens") or 0)
                use["cost"] += cost_cny(ev["usage"], self.cfg.insight)
                q.add_usage(task.id, use["tokens"], use["cost"])
                if spent + use["cost"] >= AC.DAILY_CAP_CNY:   # 下一轮调模型前停
                    turn.halt = turn.halt or "cap"
                names = ev["tool_calls"]
                if "find_device" in names:
                    step(AC.step_text("find"))
                if any(n != "find_device" for n in names):
                    devs = [device_label(n, c) for c, n in list(turn.devices.items())[:3]]
                    step(AC.step_text("query_dev", "、".join(devs)) if devs else AC.step_text("query"))
                if not names:
                    step(AC.step_text("summarize"))
            elif ev["type"] == "tool":
                turn.tools.append({k: ev.get(k) for k in ("name", "args", "ok")})
                if ev.get("cached") and ev.get("name") == "find_device":   # 走缓存的不会再跑，不用等
                    turn.done_finding((ev.get("args") or {}).get("q"))

        step(AC.step_text("understand"))
        if turn.halt:
            return
        asked = question = task.row["question"]   # asked = 交给主模型的那部分原话（夹带时只有相关的一段）
        verdict, notes, audit = None, "", []
        file_ids = task.row.get("file_ids") or []
        files, need = None, True   # need = 要查平台；只问附件的不给工具

        def bill(u, price):
            use["tokens"] += int(u.get("total_tokens") or 0)
            use["cost"] += cost_cny(u, price)
            q.add_usage(task.id, use["tokens"], use["cost"])
            if spent + use["cost"] >= AC.DAILY_CAP_CNY:   # 判完、看完图正好到上限：不再调主模型
                turn.halt = "cap"
        if AC.scope_enabled():
            verdict, prev = self.judge(q, task, lambda u: bill(u, self.cfg.chat_scope))
            if file_ids and (verdict.v == "hello" or verdict.v == "out" and chat_files.about_file(asked)):   # 只看这句话判不出，读完附件再看
                verdict = scope.Verdict("in", "site", verdict.by)
            audit = [verdict.entry(asked, scope.depends(asked, prev))]
            fixed = {"out": ("refused", AC.SCOPE_TEXT), "hello": ("done", AC.HELLO_TEXT)}.get(verdict.v)
            if fixed:
                q.finish(task.id, fixed[0], answer=fixed[1], sources=[], tools=audit, tokens=use["tokens"], cost_cny_est=round(use["cost"], 5))
                return
            if verdict.v == "mixed":
                if verdict.keep:
                    asked = question = verdict.keep
                else:
                    notes += scope.MIXED_NOTE.format(AC.MIXED_TAIL)
            prev = prev and scrub_sites(prev, (name, code), others or [])
            usage = (verdict.c if verdict.v == "in" else scope.in_cat(scope.norm(asked))) == "usage" and not task.row.get("picked_device_id") and (not is_op(asked) or bool(re.search("(?:打开|进入|切换到).{0,8}(?:页面|菜单)", asked)))   # 操作设备的走原来的固定说明，「打开告警页面」不算
            if usage and not file_ids and not turn.halt and (text := self.usage_answer(asked, prev, lambda u: bill(u, self.cfg.insight), task.left_s())):
                step(AC.step_text("answer"))
                text = scrub_sites(text, (name, code), others or [])
                q.finish(task.id, "done", answer=mixed_tail(text, verdict), sources=[], tools=audit, tokens=use["tokens"], cost_cny_est=round(use["cost"], 5))
                return
            if any(x.search(scope.norm(asked)) for x in (scope.USAGE_RE, scope.HOWTO_RE)):   # 又要数据又问怎么用的：清单一起给，免得编页面
                notes += scope.HELP_NOTE.format(PLATFORM_HELP)
            if prev and len(scope.norm(asked)) <= scope.NOTE_MAX_CHARS:
                notes += scope.PREV_NOTE.format(prev)
            question += notes
        if file_ids and not turn.halt:
            step(AC.step_text("files"))
            fc = self.cfg.chat_files
            files = chat_files.read(q, file_ids, sid, task.row.get("user_id"), fc, self.vision, lambda u: bill(u, fc), task.left_s,
                                    lambda: turn.halt is not None)
            fixed = (None if turn.halt else "\n".join(files.notes) if not files.ok else
                     None if chat_files.related(asked, files.text) else chat_files.SCOPE_TEXT)
            if fixed:   # 一个都没读出来，或问题和附件都和设备、用能无关：不调主模型
                q.finish(task.id, "done", answer=fixed, sources=[], tools=audit, tokens=use["tokens"], cost_cny_est=round(use["cost"], 5))
                return
            turn.book = files.book
            turn.book.add_known(asked)
            need = turn.picked is not None or chat_files.asks_platform(asked)
            about = files.prompt(need)
            question += about
        lock = SiteLock(self.api(), sid, code, task.id)
        picked = turn.picked is not None and q.fetchone(PICKED_SQL, {"sid": sid, "uid": task.row.get("user_id"), "did": turn.picked,
                                                                    "id": task.id})
        if picked and isinstance(picked[0], dict) and picked[0].get("code"):
            # 和 find_device 唯一命中走同一套：设备、它自己的测点、计量它的电表测点都进候选集合，并在问题后面告诉模型
            got = turn.pin(picked[0])
            try:
                got = turn.attach(got, lock.get("/api/realtime"))
            except ToolError:
                pass
            question += ("\n\n（程序附注：用户已在候选里点选了「" + device_label(got["device"]["name"], got["device"]["code"]) +
                         "」，问的就是这台设备。它的测点和计量它的电表测点如下，查数据直接用这些测点 id，不要自己拼测点名："
                         + json.dumps({k: got[k] for k in ("device", "measured_by") if k in got}, ensure_ascii=False) + "）")
        reg = chat_registry(lock, turn, self.cfg) if need else Registry()
        agent = Agent(BatchSpy(self.model(), lambda cs: turn.expect(cs, reg)), reg, replace(self.cfg.loop, total_timeout_s=task.left_s(), **(
                          {"require_tool": turn.picked is not None or chat_files.must_query(asked), "first_turn_tool_choice": None,
                           "max_context_chars": self.cfg.loop.max_context_chars + len(about)} if files else {})),
                      lambda: chat_prompt(code, name, self.cfg.sites, scope=verdict is not None) if need else file_prompt(name, scope=verdict is not None), halt=lambda: turn.halt is not None)
        post = lambda a: scrub_sites(tag_devices(fix_codes(plain(a), {**turn.names, **turn.devices}), turn.labels()),  # noqa: E731
                                     (name, code), others or [])
        try:   # keep_history：续问时接着同一个对话
            res = agent.ask(question, on_event=on_event, keep_history=True)
            left = self.cfg.loop.max_turns - res.model_calls
            if (res.stop == "final" and not turn.halt and left >= 2 and task.left_s() >= RETRY_MIN_S
                    and (pts := turn.retry_points(post(res.answer)))):   # 只续问一次（eval-real-5）
                agent.cfg = replace(agent.cfg, total_timeout_s=task.left_s(), max_turns=left)
                res = agent.ask(RETRY_NOTE.format(scrub_sites(asked, (name, code), others or [])[:80], "、".join(pts)), on_event=on_event, keep_history=True)
                if res.stop == "no_tool":   # 续问后仍不查（循环自己会再催一次）：照防编数给固定句
                    res = replace(res, answer=AC.NO_DATA_TEXT, stop="final")
        finally:
            agent.pool.shutdown(wait=False)
        order = list(SOURCE_LABELS.values())   # 工具是并发跑的：来源按固定顺序排，结果稳定
        turn.sources.sort(key=lambda x: order.index(x["label"]) if x["label"] in order else len(order))
        usage = {"tools": audit + turn.tools, "tokens": use["tokens"], "cost_cny_est": round(use["cost"], 5)}
        if turn.halt == "gone":
            q.add_usage(task.id, use["tokens"], use["cost"])
        elif turn.halt == "cap" and res.stop == "halt":   # 超上限那一轮已是最终回答的，照常给
            q.finish(task.id, "refused", answer=AC.REFUSED_TEXT, sources=[], **usage)
        elif turn.halt == "need_pick":
            q.finish(task.id, "need_pick", answer=(AC.PICK_NEAR_TEXT if turn.near else AC.PICK_TEXT) if turn.pick else AC.NOT_FOUND_TEXT, candidates=turn.pick,
                     sources=[], **usage)
        elif res.stop in ("model_error", "timeout"):   # 原始错误文本不进库
            q.finish(task.id, "failed", fail_reason="internal" if res.stop == "model_error" else "timeout", **usage)
        else:
            step(AC.step_text("answer"))
            if self.on_raw_answer:
                self.on_raw_answer(task.id, res.answer)
            answer = post(res.answer)
            shown = has_figures(answer, {**turn.meters, **turn.devices})
            bad = not files and turn.unsupported(answer)   # 带附件的另有做法（file_answer）；复测 3'：查不存在的测点失败后编了 186.3 kW
            if files:
                answer = file_answer(answer, res.stop == "no_tool", files, turn, asked, need, lambda a: scrub_sites(a, (name, code), others or []))
            if is_op(task.row["question"]):
                answer = op_answer(answer, bad)
            elif bad:
                answer = AC.NO_DATA_TEXT
            if shown and not bad and not files:
                answer = scrub_sites(turn.meter_note(answer), (name, code), others or [])
            lead = ONLY_HERE.format(name)
            # 只有回答开头就是程序的固定句（整句相同）才不补；模型自己说一遍、程序再补一遍可以接受，宁可重复不能漏
            if other_site(task.row["question"], name, others or []) and not answer.lstrip().startswith(lead):
                answer = lead + answer   # 问别站 / 所有站：开头明说只能查本站（不写别站的名称和编码）
            if files and files.notes:
                answer = "\n".join([answer.rstrip(), "", *files.notes])
            q.finish(task.id, "done", answer=mixed_tail(answer, verdict), sources=turn.sources + (files.sources() if files else []), **usage)


class ChatQueue(TaskQueue):
    """领取线程顺便清附件：过了保留期的、传了没用上的，内容清空（不看附件开关：关掉以后剩下的也要清）。清不掉只记日志，不挡问答。"""
    PURGE_EVERY_S = 600
    purge_at = 0.0

    def reap(self) -> int:
        if time.monotonic() >= self.purge_at:
            self.purge_at = time.monotonic() + self.PURGE_EVERY_S
            try:
                if n := self._exec(CF.PURGE_SQL).rowcount:
                    log.info("清空了 %d 个附件的内容", n)
            except Exception:  # noqa: BLE001
                log.exception("附件清理失败")
        return super().reap()


def start(conninfo: str, stop: threading.Event, handle=None, cfg=None) -> threading.Thread | None:
    """AI_CHAT=1 时起问答领取线程（守护线程，stop 置位后退出）；关着时不起，返回 None。handle 缺省 = Answerer(cfg)。"""
    if not AC.enabled():
        return None
    handle = handle or Answerer(cfg)
    import psycopg
    q = ChatQueue(SPEC, lambda: psycopg.connect(conninfo, autocommit=True))
    th = threading.Thread(target=q.serve, args=(handle, stop), name="agent-chat", daemon=True)
    th.start()
    return th
