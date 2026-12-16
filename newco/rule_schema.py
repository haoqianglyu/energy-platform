"""规则内容（newco.rule/1）的校验（自动化 A 期 R3，设计 docs/platform-plan/自动化A期-提醒类.md §3.2）。纯函数：不碰库。

    issues = check(content, ctx)     # [] = 能发布；level = error 拦发布，warn 只提醒

先查形状（check_shape：字段、类型、范围），形状没错才查引用（设备在不在本项目、有没有这个读数、恢复值方向……）：
形状不对的内容后面的代码（rule_core）不认，不能往下走。认不出的字段一律报错，不悄悄忽略——用户填了却不生效最难查。
问题的 path 指到哪一栏（例如 conditions.items.1.items.0.value），界面按它标红。
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from itertools import islice

from . import device_types

SCHEMA = "newco.rule/1"
OPS = ("<", "<=", ">", ">=")
STATES = ("running", "stopped", "fault", "offline")
SEVERITIES = ("critical", "warning", "info")
DAYS = ("workday", "offday", "all")
MAX_TARGETS, MAX_CONDITIONS, MAX_HOLD_S = 50, 10, 86400
MAX_ISSUES = 50    # 问题清单最多这么多条：乱填的大草稿不能让校验和响应跟着变大
AT_HOLD_S = 30     # 「几点」只成立那一分钟、约 10 秒判一轮，连续多久再长就攒不够了
CLEAR_AFTER_S, FRESH_S = 120, 180   # 缺省值：恢复要持续多久、「数据新鲜」的界限
TARGET = "$target"
HHMM = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
LATER = "这一项还没开放"
LATER_A2 = "这一项要到下一期（A+）才开放"
MISSING = "还没填"


@dataclass(frozen=True)
class Point:
    """设备上的一个在用读数。range = 点表量程（没写 = None）；iv = 预期上报周期（秒）。"""
    name: str = ""
    unit: str = ""
    iv: float = 1
    range: tuple[float, float] | None = None


@dataclass(frozen=True)
class Device:
    """本项目一台在用设备。runs = 判断得出运行 / 停机（自己有 run 读数，或有量它的电表且填了额定功率），由取数的一方算好。"""
    code: str
    name: str
    points: dict[str, Point] = field(default_factory=dict)
    runs: bool = False


@dataclass(frozen=True)
class Context:
    devices: dict[int, Device] = field(default_factory=dict)
    calendar_years: frozenset[int] = frozenset()   # 已导入法定节假日的年份
    years: tuple[int, ...] = ()                    # 接下来会用到的年份（今年；年底时加上明年）


def issue(level: str, code: str, msg: str, path: str = "") -> dict:
    """同孪生图的问题清单（api_admin_twin._issue）。"""
    return {"level": level, "code": code, "msg": msg, "path": path}


def has_error(issues: list[dict]) -> bool:
    return any(i["level"] == "error" for i in issues)


def is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) <= sys.float_info.max   # NaN、无穷、转不成浮点的大整数都不过


def is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


# ---------------- 形状 ----------------
class _Shape:
    def __init__(self):
        self.out: list[dict] = []
        self.leaves = 0

    def err(self, path: str, msg: str, code: str = "bad_value") -> None:
        if len(self.out) < MAX_ISSUES:
            self.out.append(issue("error", code, msg, path))

    def obj(self, v, path: str, need: tuple, opt: tuple = ()) -> bool:
        """v 是对象、必填的都在、没有多余的字段。"""
        if not isinstance(v, dict):
            self.err(path, MISSING if v is None else "格式不对", "missing" if v is None else "bad_type")
            return False
        self.unknown(v, path, need + opt)
        missing = [k for k in need if v.get(k) is None]
        for k in missing:
            self.err(f"{path}.{k}" if path else k, MISSING, "missing")
        return not missing

    def unknown(self, v: dict, path: str, allowed: tuple) -> None:
        """没见过的字段名是用户随便写的，可能很长、很多：名字截断，最多报 5 个。"""
        for k in islice((str(k)[:40] for k in v if k not in allowed), 5):
            self.err(f"{path}.{k}" if path else k, f"认不出这一项：{k}", "unknown_field")

    def num(self, v, path: str) -> None:
        if not is_num(v):
            self.err(path, "要填数字")

    def secs(self, v, path: str, lo: int, hi: int) -> None:
        if not is_int(v) or not lo <= v <= hi:
            self.err(path, f"要在 {lo} 到 {hi} 秒之间")

    def choice(self, v, path: str, allowed: tuple) -> None:
        if not isinstance(v, str) or v not in allowed:
            self.err(path, f"只能是 {' / '.join(allowed)}")

    def devices(self, v, path: str) -> None:
        if not isinstance(v, list) or not v:
            self.err(path, "要选设备", "missing")
        elif len(v) > MAX_TARGETS:
            self.err(path, f"最多选 {MAX_TARGETS} 台设备")
        elif not all(is_int(x) for x in v) or len(set(v)) != len(v):
            self.err(path, "设备写得不对或有重复")

    def ref(self, v, path: str, targeted: bool) -> None:
        if v == TARGET:
            if not targeted:
                self.err(path, "按时间开始的规则没有「触发的那台设备」，要选具体设备")
        elif not is_int(v):
            self.err(path, "要选设备")

    def agg(self, o: dict, path: str) -> None:
        a = o.get("agg", "last")
        self.choice(a, f"{path}.agg", ("last", "avg"))
        if a == "avg":
            self.secs(o.get("window_s"), f"{path}.window_s", 60, 3600)
        elif o.get("window_s") is not None:
            self.err(f"{path}.window_s", "按当前读数判断时不用填时间")

    def period(self, o: dict, path: str) -> None:
        """哪些天（days、calendar）+ 一天里的哪一段（during，可跨零点；不写 = 全天）。"""
        d = o.get("days", "all")
        if isinstance(d, list):
            if not 1 <= len(d) <= 7 or not all(is_int(x) and 1 <= x <= 7 for x in d) or len(set(d)) != len(d):
                self.err(f"{path}.days", "星期只能是 1 到 7，不能重复")
        elif d not in DAYS:
            self.err(f"{path}.days", "选哪些天")
        if not isinstance(o.get("calendar", True), bool):
            self.err(f"{path}.calendar", "只能是开或关")
        if (w := o.get("during")) is not None:
            if not isinstance(w, list) or len(w) != 2 or not all(isinstance(x, str) and HHMM.fullmatch(x) for x in w):
                self.err(f"{path}.during", "时间要写成 08:00 这样")
            elif w[0] == w[1]:
                self.err(f"{path}.during", "开始和结束不能一样；要全天就不填时间")

    # ---------- 触发 ----------
    def trigger(self, t) -> bool:
        """返回有没有「触发的那台设备」。"""
        p = "trigger"
        kind = t.get("type") if isinstance(t, dict) else None
        if kind == "alarm":
            self.err(f"{p}.type", LATER_A2, "not_yet")
        elif kind == "threshold":
            if self.obj(t, p, ("type", "targets", "key", "op", "value"), ("clear", "agg", "window_s")):
                self.devices(t["targets"], f"{p}.targets")
                self.key(t["key"], f"{p}.key")
                self.choice(t["op"], f"{p}.op", OPS)
                self.num(t["value"], f"{p}.value")
                if t.get("clear") is not None:
                    self.num(t["clear"], f"{p}.clear")
                self.agg(t, p)
        elif kind == "schedule":
            self.obj(t, p, ("type",), ("at", "during", "days", "calendar"))
            at = t.get("at")
            if at is not None:
                if not isinstance(at, str) or not HHMM.fullmatch(at):
                    self.err(f"{p}.at", "时间要写成 08:00 这样")
                if t.get("during") is not None:
                    self.err(f"{p}.during", "「几点」和「一段时间」只能选一种")
            elif t.get("during") is None:
                self.err(f"{p}.during", MISSING, "missing")
            self.period(t, p)
            return False
        elif kind == "state_change":
            if self.obj(t, p, ("type", "targets", "to")):
                self.devices(t["targets"], f"{p}.targets")
                self.choice(t["to"], f"{p}.to", STATES)
        elif kind == "data_gap":
            if self.obj(t, p, ("type", "targets", "gap_s"), ("keys",)):
                self.devices(t["targets"], f"{p}.targets")
                self.secs(t["gap_s"], f"{p}.gap_s", 60, 7 * 86400)
                ks = t.get("keys")
                if ks is not None and (not isinstance(ks, list) or len(ks) > 20 or not all(isinstance(k, str) for k in ks)
                                       or len(set(ks)) != len(ks)):
                    self.err(f"{p}.keys", "读数写得不对或有重复")
        else:
            self.err(f"{p}.type", "选一种开始方式", "missing")
        return True

    def key(self, v, path: str) -> None:
        if not isinstance(v, str) or not v:
            self.err(path, "要选读数", "missing")

    # ---------- 条件 ----------
    def conditions(self, c, targeted: bool) -> None:
        if c is None:
            return
        if self.group(c, "conditions"):
            for i, x in enumerate(c["items"]):
                p = f"conditions.items.{i}"
                if isinstance(x, dict) and "items" in x:
                    if self.group(x, p):
                        if not x["items"]:
                            self.err(f"{p}.items", "这一组里还没有条件", "missing")
                        for j, y in enumerate(x["items"]):
                            if isinstance(y, dict) and "items" in y:
                                self.err(f"{p}.items.{j}", "条件最多两层，组里不能再放组", "too_deep")
                            else:
                                self.leaf(y, f"{p}.items.{j}", targeted)
                else:
                    self.leaf(x, p, targeted)
        if self.leaves > MAX_CONDITIONS:
            self.err("conditions", f"条件最多 {MAX_CONDITIONS} 条")

    def group(self, g, path: str) -> bool:
        if not self.obj(g, path, ("op", "items")):
            return False
        self.choice(g["op"], f"{path}.op", ("and", "or"))
        if not isinstance(g["items"], list):
            self.err(f"{path}.items", "格式不对", "bad_type")
            return False
        if len(g["items"]) > MAX_CONDITIONS:   # 空组不算条件，光数条件拦不住一长串空组
            self.err(path, f"条件最多 {MAX_CONDITIONS} 条")
            return False
        return True

    def leaf(self, x, p: str, targeted: bool) -> None:
        self.leaves += 1
        if self.leaves > MAX_CONDITIONS:   # 超了只报一次，不逐条展开
            return
        kind = x.get("type") if isinstance(x, dict) else None
        if kind == "count":
            self.err(f"{p}.type", LATER_A2, "not_yet")
        elif kind == "compare":
            if self.obj(x, p, ("type", "device", "key", "op", "value"), ("agg", "window_s")):
                self.ref(x["device"], f"{p}.device", targeted)
                self.key(x["key"], f"{p}.key")
                self.choice(x["op"], f"{p}.op", OPS)
                self.num(x["value"], f"{p}.value")
                self.agg(x, p)
        elif kind == "period":
            self.obj(x, p, ("type",), ("during", "days", "calendar"))
            self.period(x, p)
            if x.get("during") is None and x.get("days", "all") == "all":
                self.err(f"{p}.during", "每天全天等于没有限制，选时间或哪些天", "missing")
        elif kind == "state":
            if self.obj(x, p, ("type", "device", "is")):
                self.ref(x["device"], f"{p}.device", targeted)
                self.choice(x["is"], f"{p}.is", STATES)
        elif kind == "fresh":
            if self.obj(x, p, ("type", "devices"), ("within_s",)):
                ds = x["devices"]
                if not isinstance(ds, list) or not ds or len(ds) > MAX_TARGETS:
                    self.err(f"{p}.devices", "要选设备", "missing")
                else:
                    for d in ds:
                        self.ref(d, f"{p}.devices", targeted)
                if x.get("within_s") is not None:
                    self.secs(x["within_s"], f"{p}.within_s", 30, 86400)
        else:
            self.err(f"{p}.type", "选一种条件", "missing")

    # ---------- 持续、动作 ----------
    def hold(self, h) -> None:
        if h is not None and self.obj(h, "hold", (), ("for_s", "clear_after_s")):
            for k in ("for_s", "clear_after_s"):
                if h.get(k) is not None:
                    self.secs(h[k], f"hold.{k}", 0, MAX_HOLD_S)

    def actions(self, acts) -> None:
        if not isinstance(acts, list) or not acts:
            return self.err("actions", "还没选要做什么", "missing")
        seen: set[str] = set()
        for i, a in enumerate(acts[:10]):
            p = f"actions.{i}"
            kind = a.get("type") if isinstance(a, dict) else None
            if not isinstance(kind, str):
                self.err(f"{p}.type", "选一种动作", "missing")
                continue
            if kind in seen:
                self.err(p, "同一种动作只能有一个")
            seen.add(kind)
            if kind == "alarm":
                if self.obj(a, p, ("type", "severity"), ("title",)):
                    self.choice(a["severity"], f"{p}.severity", SEVERITIES)
                    t = a.get("title")
                    if t is not None and (not isinstance(t, str) or not t.strip() or len(t) > 60):
                        self.err(f"{p}.title", "标题 1 到 60 个字")
            elif kind == "notify":   # 发到哪还没定（2026-12-15）：可以占位，不能选渠道
                if self.obj(a, p, ("type",), ("channel_ids",)) and a.get("channel_ids") not in (None, []):
                    self.err(f"{p}.channel_ids", "通知方式还没确定，先不能选发到哪", "not_yet")
            elif kind in ("assign", "log", "ai_note"):
                self.err(f"{p}.type", LATER_A2 if kind == "ai_note" else LATER, "not_yet")
            else:
                self.err(f"{p}.type", "选一种动作", "missing")
        if len(acts) > 10:
            self.err("actions", "动作太多")
        if "alarm" not in seen:
            self.err("actions", "要有「产生一条告警」", "missing")


def check_shape(content) -> list[dict]:
    s = _Shape()
    if not isinstance(content, dict):
        return [issue("error", "bad_type", "规则内容要是一个对象")]
    if content.get("schema") != SCHEMA:
        return [issue("error", "bad_schema", f"认不出的规则格式（要 {SCHEMA}）", "schema")]
    s.unknown(content, "", ("schema", "trigger", "conditions", "hold", "actions"))
    targeted = s.trigger(content.get("trigger"))
    s.conditions(content.get("conditions"), targeted)
    s.hold(content.get("hold"))
    s.actions(content.get("actions"))
    return s.out


# ---------------- 引用和含义 ----------------
def leaves(content: dict):
    """(路径, 条件) 逐条展开，不含组。"""
    for i, x in enumerate((content.get("conditions") or {}).get("items") or []):
        if "items" in x:
            yield from ((f"conditions.items.{i}.items.{j}", y) for j, y in enumerate(x["items"]))
        else:
            yield f"conditions.items.{i}", x


def hold_s(content: dict) -> tuple[int, int]:
    h = content.get("hold") or {}
    f, c = h.get("for_s"), h.get("clear_after_s")
    return f or 0, CLEAR_AFTER_S if c is None else c


def period_s(p: dict) -> int:
    """一段有多长（秒）；不写时间 = 全天。"""
    if not p.get("during"):
        return 86400
    a, b = (int(x[:2]) * 60 + int(x[3:]) for x in p["during"])
    return (b - a) % 1440 * 60


def spans_days(p: dict) -> bool:
    """全天、而且哪些天里有相邻的两天：能一直成立到第二天。"""
    d = p.get("days", "all")
    return not p.get("during") and (not isinstance(d, list) or any(x % 7 + 1 in d for x in d))


def check(content, ctx: Context) -> list[dict]:
    out = check_shape(content)
    if out:
        return out
    t = content["trigger"]
    targets = t.get("targets") or []
    for_s, _ = hold_s(content)

    def add(level, code, msg, path):
        out.append(issue(level, code, msg, path))

    def resolve(ref, path) -> list[tuple[int, Device]]:
        """设备引用 → 本项目的设备；不在的报一条。$target 的缺失由 trigger.targets 报，不重复。"""
        ids = targets if ref == TARGET else [ref]
        gone = [i for i in ids if i not in ctx.devices]
        if gone and ref != TARGET:
            add("error", "device_gone", "这台设备不在本项目或已移出", path)
        return [(i, ctx.devices[i]) for i in ids if i in ctx.devices]

    def reading(devs, key, path) -> list[Point]:
        if key not in device_types.keys():   # x_ 自定义点不在字典里：只显示和画曲线，不参与告警
            add("error", "bad_key", "这个读数不能用来做规则", path)
            return []
        bad = [d.name for _, d in devs if key not in d.points]
        if bad:
            add("error", "point_gone", f"{'、'.join(bad[:3])}{'等' if len(bad) > 3 else ''}没有这个读数", path)
        return [d.points[key] for _, d in devs if key in d.points]

    def level(o: dict, ps: list[Point], path: str, names=("value",)) -> None:
        for name in names:
            if o.get(name) is not None and any(p.range and not p.range[0] <= o[name] <= p.range[1] for p in ps):
                lo, hi = next(p.range for p in ps if p.range and not p.range[0] <= o[name] <= p.range[1])
                add("error", "out_of_range", f"超出这个读数的量程（{lo:g} 到 {hi:g}）", f"{path}.{name}")
        slow = max((p.iv for p in ps), default=0)
        if slow >= 60 and for_s < 3 * slow:
            add("warn", "slow_point", f"这个读数约 {slow:g} 秒才上报一次，「连续多久」建议不少于 {3 * slow:g} 秒", "hold.for_s")

    def state(devs, want, path) -> None:
        for _, d in devs:
            if want in ("running", "stopped") and not d.runs:
                add("error", "no_run_state", f"{d.name} 判断不出运行还是停机：没有运行信号，也没有电表和额定功率", path)
            elif want == "fault" and "fault" not in d.points:
                add("error", "no_fault_state", f"{d.name} 没有故障信号", path)
            elif want == "offline" and not d.points:
                add("error", "no_points", f"{d.name} 自己没有读数，判断不出离线", path)

    def calendar(o: dict, path: str, must: bool = True) -> None:
        if o.get("calendar", True) and o.get("days") in ("workday", "offday"):
            for y in ctx.years:
                if y not in ctx.calendar_years:
                    add("warn", "no_calendar", f"{y} 年的节假日还没导入，先按周一到周五算工作日", f"{path}.days")
        if must and for_s and period_s(o) <= for_s and not spans_days(o):   # 「满足一条就行」里的时段不一定要成立
            add("warn", "never_fires", "这个时段比「连续多久」还短，规则不会触发", "hold.for_s")

    devs = resolve(TARGET, "trigger.targets")
    if len(devs) < len(targets):
        add("error", "device_gone", f"有 {len(targets) - len(devs)} 台设备不在本项目或已移出", "trigger.targets")
    if t["type"] == "threshold":
        level(t, reading(devs, t["key"], "trigger.key"), "trigger", ("value", "clear"))
        c = t.get("clear")
        if c is not None and not (c > t["value"] if t["op"][0] == "<" else c < t["value"]):
            add("error", "clear_direction", f"恢复值要比 {t['value']:g} {'高' if t['op'][0] == '<' else '低'}", "trigger.clear")
    elif t["type"] == "state_change":
        state(devs, t["to"], "trigger.to")
    elif t["type"] == "data_gap":
        ps = [p for k in t["keys"] for p in reading(devs, k, "trigger.keys")] if t.get("keys") else [p for _, d in devs for p in d.points.values()]
        for _, d in devs:
            if not d.points:
                add("error", "no_points", f"{d.name} 自己没有读数，判断不出数据中断", "trigger.targets")
        if ps and t["gap_s"] < 3 * max(p.iv for p in ps):
            add("error", "gap_too_short", f"这里有读数约 {max(p.iv for p in ps):g} 秒才上报一次，至少要填 {3 * max(p.iv for p in ps):g} 秒", "trigger.gap_s")
    elif t.get("at"):
        calendar({**t, "during": None}, "trigger")
        if for_s > AT_HOLD_S:
            add("error", "at_with_hold", f"「几点」开始的规则，「连续多久」最多 {AT_HOLD_S} 秒", "hold.for_s")
    else:
        calendar(t, "trigger")

    for path, x in leaves(content):
        if x["type"] == "compare":
            level(x, reading(resolve(x["device"], f"{path}.device"), x["key"], f"{path}.key"), path)
        elif x["type"] == "state":
            state(resolve(x["device"], f"{path}.device"), x["is"], f"{path}.is")
        elif x["type"] == "period":
            calendar(x, path, path.count("items") == 1 and content["conditions"]["op"] == "and")
        else:
            for d in x["devices"]:
                for _, dev in resolve(d, f"{path}.devices"):
                    if not dev.points:
                        add("error", "no_points", f"{dev.name} 自己没有读数", f"{path}.devices")
    uniq = {(i["level"], i["code"], i["msg"], i["path"]): i for i in out}.values()        # 同一句只报一次
    return sorted(uniq, key=lambda i: i["level"] != "error")[:MAX_ISSUES]                 # 错误在前，截断时不会只剩提醒
