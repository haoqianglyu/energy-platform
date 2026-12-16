"""规则的判定核心（自动化 A 期 R3，设计 docs/platform-plan/自动化A期-提醒类.md §4.2、§4.4）。纯函数：不碰库、不取时钟。

线上评估（R5）和回放（R8）用同一份：调用方取数、给出本轮时刻 now（取自库），这里只判。content 必须先过 rule_schema.check。

    needs(content)                                   要取哪些数
    step(content, subject, state, inputs, now)       判一个对象（触发设备的 id；整站规则为 None）一轮 → (新状态, 事件)
    sentence_parts(content, names) / sentence(...)   一句人话

三态：True 成立 / False 不成立 / None 未知（数据不可信）。未知时不开、不恢复、计时冻结（已经攒的时间不清零，也不往前走）。
「并且」里有一个不成立就是不成立，不管别的是不是未知：下班时段外数据断了，规则照样算不成立。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, tzinfo

from . import device_types
from .monitor import KEY_NAME
from .rule_schema import FRESH_S, TARGET, hold_s, leaves, num_text

RESTART_GAP_S = 60   # 两轮之间隔了这么久 = 中间没在判（重启、线程卡住）：空档不能算进「连续」


# ---------------- 取数的约定 ----------------
@dataclass(frozen=True)
class Reading:
    """一个读数此刻的样子。value / quality / age_s = 最新一条；good_age_s = 最近一条 GOOD 距今多久
    （None = Inputs.lookback_s 这么久以内一条也没有，包括从没报过）。
    avg = {窗口秒数: 平均值}，窗口内有效数据不够时给 None。"""
    value: float | None = None
    quality: str = ""
    age_s: float | None = None
    good_age_s: float | None = None
    iv: float = 1
    avg: dict[int, float | None] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.value is not None and self.quality == "GOOD" and self.age_s is not None and self.age_s <= device_types.stale_s(self.iv)


@dataclass(frozen=True)
class Unit:
    """一台设备。online = 它的网关在正常上报（离线时全部未知：「网关离线」另有告警，不重复报）。
    running = 运行 True / 停机 False / 判断不出 None，由取数的一方按 run 读数或电表功率算好。"""
    readings: dict[str, Reading] = field(default_factory=dict)
    online: bool = True
    running: bool | None = None


@dataclass(frozen=True)
class Calendar:
    """工作日 = 周一到周五 − 法定节假日 + 调休上班，再按项目例外日覆盖。"""
    tz: tzinfo
    holidays: dict[date, str] = field(default_factory=dict)    # holiday / workday
    exceptions: dict[date, str] = field(default_factory=dict)  # off / on

    def is_workday(self, d: date, use_calendar: bool = True) -> bool:
        if use_calendar:
            if d in self.exceptions:
                return self.exceptions[d] == "on"
            if d in self.holidays:
                return self.holidays[d] == "workday"
        return d.isoweekday() <= 5


@dataclass(frozen=True)
class Inputs:
    """lookback_s = 取数的一方找「最近一条 GOOD」时往回看了多久，不能少于 needs().lookback_s。看得不够远时「没找到」不等于
    「断了那么久」，按未知处理：「中断 1 小时提醒」不能因为只回看了 10 分钟就在断 10 分钟时报。"""
    units: dict[int, Unit]
    calendar: Calendar
    lookback_s: float = 0


@dataclass(frozen=True)
class Needs:
    readings: frozenset[tuple[int, str]]        # (设备, 读数) 最新值
    averages: frozenset[tuple[int, str, int]]   # (设备, 读数, 窗口秒数)
    running: frozenset[int]                     # 要判断运行 / 停机的设备
    whole: frozenset[int]                       # 要这台设备全部读数的新鲜度
    lookback_s: int                             # good_age_s 至少往回看多久；另外凡是用到的读数都不能少于它的 stale_s(iv)，不然慢读数会被当成没有


def needs(content: dict) -> Needs:
    t = content["trigger"]
    targets = t.get("targets") or []
    rd, av, run, whole, back = set(), set(), set(), set(), 0

    def level(ids, o):
        for i in ids:
            if o.get("agg") == "avg":
                av.add((i, o["key"], o["window_s"]))
            rd.add((i, o["key"]))   # 平均值也要看最新一条：断了的读数，窗口里的旧数据不算数

    def state(ids, want):
        if want == "fault":
            rd.update((i, "fault") for i in ids)
        else:
            (whole if want == "offline" else run).update(ids)

    if t["type"] == "threshold":
        level(targets, t)
    elif t["type"] == "state_change":
        state(targets, t["to"])
    elif t["type"] == "data_gap":
        back = t["gap_s"]
        if t.get("keys"):
            rd.update((i, k) for i in targets for k in t["keys"])
        else:
            whole.update(targets)
    for _, x in leaves(content):
        ids = [i for d in (x.get("devices") or [x.get("device")]) for i in (targets if d == TARGET else [d])]
        if x["type"] == "compare":
            level(ids, x)
        elif x["type"] == "state":
            state(ids, x["is"])
        elif x["type"] == "fresh":
            whole.update(ids)
            back = max(back, x.get("within_s") or FRESH_S)
    return Needs(frozenset(rd), frozenset(av), frozenset(run), frozenset(whole), back)


# ---------------- 判一条 ----------------
def _cmp(v: float, op: str, limit: float) -> bool:
    return v < limit if op == "<" else v <= limit if op == "<=" else v > limit if op == ">" else v >= limit


def _value(u: Unit | None, o: dict) -> float | None:
    """读数（或平均值）；不可信 → None。"""
    r = u.readings.get(o["key"]) if u and u.online else None
    if r is None or not r.ok:
        return None
    return r.avg.get(o["window_s"]) if o.get("agg") == "avg" else r.value


def _silent(r: Reading, limit: float, lookback: float) -> bool | None:
    """这个读数断了至少 limit 秒吗。没找到 GOOD、又没看那么远 → 不知道。"""
    if r.good_age_s is not None:
        return r.good_age_s >= limit
    return True if lookback >= limit else None


def _state(u: Unit | None, want: str, lookback: float) -> bool | None:
    if u is None or not u.online:
        return None
    if want in ("running", "stopped"):
        return None if u.running is None else u.running is (want == "running")
    if want == "fault":
        r = u.readings.get("fault")
        return r.value >= 0.5 if r and r.ok else None
    if not u.readings:
        return None
    # 刚好等于时限的算新鲜，和 Reading.ok 一致
    return _all([_silent(r, lim, lookback) if r.good_age_s is None else r.good_age_s > lim
                 for r in u.readings.values() for lim in (device_types.stale_s(r.iv),)])


def _gap(u: Unit | None, t: dict, lookback: float) -> tuple[bool | None, float | None]:
    """数据中断：没指定读数 = 整台设备都没数据；指定了 = 其中任何一个断了。返回（成立吗，断了多久）。"""
    if u is None or not u.online:
        return None, None
    if t.get("keys"):
        rs = [u.readings.get(k) for k in t["keys"]]   # 已经撤掉的读数 = 不知道，不挡住别的读数
        ages = [r.good_age_s if r else None for r in rs]
        return _any([_silent(r, t["gap_s"], lookback) if r else None for r in rs]), None if None in ages else max(ages)
    rs = list(u.readings.values())
    if not rs:
        return None, None
    return _all([_silent(r, t["gap_s"], lookback) for r in rs]), min((r.good_age_s for r in rs if r.good_age_s is not None), default=None)


def _minutes(s: str) -> int:
    return int(s[:2]) * 60 + int(s[3:])


def in_period(p: dict, now: datetime, cal: Calendar) -> bool:
    """此刻在不在这个时段。跨零点的时段算在开始那一天：周五 20:00 到次日 07:00，周六凌晨仍属于周五。结束时刻不含。"""
    local = now.astimezone(cal.tz)
    day, m = local.date(), local.hour * 60 + local.minute
    if p.get("at"):
        a, b = _minutes(p["at"]), _minutes(p["at"]) + 1   # 「几点」= 那一分钟
    elif p.get("during"):
        a, b = map(_minutes, p["during"])
        if b < a:
            if m < b:
                day, m = day - timedelta(days=1), m + 1440
            b += 1440
    else:
        a, b = 0, 1440
    if not a <= m < b:
        return False
    days = p.get("days", "all")
    if isinstance(days, list):
        return day.isoweekday() in days
    return days == "all" or cal.is_workday(day, p.get("calendar", True)) is (days == "workday")


def _all(xs: list) -> bool | None:
    return False if False in xs else None if None in xs else True


def _any(xs: list) -> bool | None:
    return True if True in xs else None if None in xs else False


def evaluate(content: dict, subject: int | None, inputs: Inputs, now: datetime, is_open: bool) -> tuple[bool | None, dict]:
    """触发和条件合起来成不成立。is_open：告警已经开着 → 触发值换成恢复值（滞回）。detail 记每一条的读数和真假，进运行记录。"""
    t, unit = content["trigger"], inputs.units.get(subject)
    detail: dict = {}
    if t["type"] == "threshold":
        v = _value(unit, t)
        limit = t["clear"] if is_open and t.get("clear") is not None else t["value"]
        # 「低于 0.6、回到 0.62 才恢复」：恢复值本身算恢复，所以开着时一律用严格比较
        ok = None if v is None else _cmp(v, t["op"][0] if limit != t["value"] else t["op"], limit)
        detail = {"value": v, "limit": limit}
    elif t["type"] == "state_change":
        ok = _state(unit, t["to"], inputs.lookback_s)
    elif t["type"] == "data_gap":
        ok, age = _gap(unit, t, inputs.lookback_s)
        detail = {"value": age, "limit": t["gap_s"]}
    else:
        ok = in_period(t, now, inputs.calendar)
    detail["ok"] = ok
    conds, stale = [], False

    def leaf(x: dict) -> bool | None:
        nonlocal stale
        ids = [subject if d == TARGET else d for d in (x.get("devices") or [x.get("device")])]
        u, rec = inputs.units.get(ids[0]), {}
        if x["type"] == "compare":
            rec["value"] = v = _value(u, x)
            r = None if v is None else _cmp(v, x["op"], x["value"])
        elif x["type"] == "state":
            r = _state(u, x["is"], inputs.lookback_s)
        elif x["type"] == "period":
            r = in_period(x, now, inputs.calendar)
        else:   # fresh：有一台不新鲜，整条规则本轮未知，不管它在「并且」还是「或者」里
            lim = x.get("within_s") or FRESH_S
            us = [inputs.units.get(i) for i in ids]
            r = all(w and w.online and any(q.good_age_s is not None and q.good_age_s <= lim for q in w.readings.values()) for w in us) or None
            stale = stale or r is None
        conds.append({**rec, "ok": r})
        return r

    c = content.get("conditions") or {}
    vals = [(_all if x["op"] == "and" else _any)([leaf(y) for y in x["items"]]) if "items" in x else leaf(x) for x in c.get("items") or []]
    if vals:
        ok = _all([ok, (_all if c["op"] == "and" else _any)(vals)])
        detail["conditions"] = conds
    return None if stale else ok, detail


# ---------------- 持续计时 ----------------
@dataclass(frozen=True)
class State:
    """一条规则 × 一个对象的计时（auto_rule_state 一行）。phase：idle 没事 / pending 成立了、还没攒够 / active 告警开着 /
    clearing 告警开着、正在攒恢复。unknown_since 非空 = 此刻判不了，phase 保持判不了之前的样子。"""
    phase: str = "idle"
    cond_since: datetime | None = None
    clear_since: datetime | None = None
    last_eval_at: datetime | None = None
    unknown_since: datetime | None = None
    version_id: int | None = None


@dataclass(frozen=True)
class Event:
    kind: str      # fire 该开告警 / clear 该恢复 / unknown 开始判不了（从判得了变成判不了的那一轮）
    detail: dict


def _shift(t: datetime | None, by: timedelta) -> datetime | None:
    return None if t is None else t + by


def step(content: dict, subject: int | None, st: State, inputs: Inputs, now: datetime, version_id: int | None = None) -> tuple[State, list[Event]]:
    for_s, clear_s = hold_s(content)
    dt = None if st.last_eval_at is None else now - st.last_eval_at
    # 停了一阵没判，或换了版本：攒到一半的从头来；已开的告警保持，恢复计时从现在重新算
    if st.version_id != version_id or (dt is not None and dt.total_seconds() > RESTART_GAP_S):
        st = replace(st, phase={"pending": "idle", "clearing": "active"}.get(st.phase, st.phase), cond_since=None, clear_since=None)
    is_open = st.phase in ("active", "clearing")
    ok, detail = evaluate(content, subject, inputs, now, is_open)
    st = replace(st, last_eval_at=now, version_id=version_id)
    if ok is None:
        by = dt or timedelta(0)
        ev = [Event("unknown", detail)] if st.unknown_since is None else []
        return replace(st, unknown_since=st.unknown_since or now, cond_since=_shift(st.cond_since, by), clear_since=_shift(st.clear_since, by)), ev
    if st.unknown_since is not None:   # 刚恢复判断：上一轮到这一轮之间仍算没判
        by = dt or timedelta(0)
        st = replace(st, unknown_since=None, cond_since=_shift(st.cond_since, by), clear_since=_shift(st.clear_since, by))
    if is_open:
        if ok:
            return replace(st, phase="active", clear_since=None), []
        since = st.clear_since or now
        if (now - since).total_seconds() >= clear_s:
            return replace(st, phase="idle", cond_since=None, clear_since=None), [Event("clear", detail)]
        return replace(st, phase="clearing", clear_since=since), []
    if not ok:
        return replace(st, phase="idle", cond_since=None), []
    since = st.cond_since or now
    if (now - since).total_seconds() >= for_s:
        return replace(st, phase="active", cond_since=since, clear_since=None), [Event("fire", {**detail, "since": since.isoformat()})]
    return replace(st, phase="pending", cond_since=since), []


# ---------------- 一句人话 ----------------
SEVERITY_NAME = {"critical": "严重", "warning": "警告", "info": "提示"}
STATE_NAME = {"running": "正在运行", "stopped": "停着", "fault": "有故障", "offline": "离线"}
OP_NAME = {"<": "低于", "<=": "不高于", ">": "高于", ">=": "不低于"}
DAY_NAME = {"workday": "工作日", "offday": "休息日", "all": "每天"}
PLAIN_DAY_NAME = {"workday": "周一到周五", "offday": "周六、周日", "all": "每天"}   # 不看节假日
Part = tuple[str, str]   # (文字, 样式)：'' 普通 / 'b' 重点 / 严重级别的代码（界面按级别上色）


@dataclass(frozen=True)
class Names:
    """设备名、读数名。solo = 本项目只有一台设备有的读数：说「出口压力低于 0.6」就够，不用带设备名。"""
    devices: dict[int, str]
    solo: frozenset[str] = frozenset()


def duration(s: int) -> str:
    for n, unit in ((86400, "天"), (3600, "小时"), (60, "分钟")):
        if s >= n and s % n == 0:
            return f"{s // n} {unit}"
    return f"{s} 秒"


SIGNAL_NAME = {"run": "运行信号", "fault": "故障信号", "power_on": "通电状态"}   # 字典里写的是「运行 1 / 停 0」，接上「高于 0.5」不成话


def key_name(key: str) -> str:
    """读数的中文名。说明文字里的括号（「电压（单相表）」）不念；去掉后和别的读数重名的保留（「出口压力（水泵）」）。"""
    if key in SIGNAL_NAME:
        return SIGNAL_NAME[key]
    labels = {k: v[1] for k, v in device_types.keys().items()}

    def short(s: str) -> str:
        return re.split(r"[（(]", s)[0].strip()
    label = labels.get(key) or ""
    clash = any(k != key and v and short(v) == short(label) for k, v in labels.items())
    return (label if clash else short(label)) or KEY_NAME.get(key) or key


def sentence_parts(content: dict, names: Names, action: bool = True) -> list[Part]:
    """工作日 08:00 到 20:00，出口压力低于 0.6 MPa，并且（1# 空压机正在运行，或者储气罐压力低于 0.65 MPa），连续 5 分钟，就产生一条严重级告警。"""
    t = content["trigger"]
    targets = t.get("targets") or []

    def dev(i: int) -> str:
        return names.devices.get(i, f"设备 {i}（已移出）")

    def subjects(ids: list[int]) -> str:
        if len(ids) == 1:
            return dev(ids[0])
        return ("、".join(map(dev, ids)) if len(ids) <= 3 else f"{dev(ids[0])}等 {len(ids)} 台设备") + "其中任意一台"

    def who(ref) -> str:
        return subjects(targets) if ref == TARGET and len(targets) == 1 else "这台设备" if ref == TARGET else dev(ref)

    def level(o: dict, owner: str, one: bool) -> list[Part]:
        unit = device_types.keys().get(o["key"], ("", ""))[0]
        avg = f" {duration(o['window_s'])}平均值" if o.get("agg") == "avg" else ""
        owner = "" if one and o["key"] in names.solo else owner + "的"
        return [(f"{owner}{key_name(o['key'])}{avg}{OP_NAME[o['op']]} {num_text(o['value'])}{' ' + unit if unit else ''}", "b")]

    def when(p: dict) -> list[Part]:
        d = p.get("days", "all")
        if isinstance(d, list):
            day = "每" + "、".join("周" + "一二三四五六日"[x - 1] for x in sorted(d))
        else:
            day = DAY_NAME[d] if p.get("calendar", True) else PLAIN_DAY_NAME[d]
        if p.get("at"):
            return [(f"{day} ", ""), (p["at"], "b")]
        if not p.get("during"):
            return [(day, "b")]
        a, b = p["during"]
        return [(f"{day} ", ""), (f"{a} 到{'次日' if b < a else ''} {b}", "b")]

    def cond(x: dict) -> list[Part]:
        if x["type"] == "compare":
            return level(x, who(x["device"]), x["device"] != TARGET or len(targets) == 1)
        if x["type"] == "state":
            return [(f"{who(x['device'])}{STATE_NAME[x['is']]}", "b")]
        if x["type"] == "period":
            return when(x)
        ds = list(dict.fromkeys(who(d) for d in x["devices"]))
        return [(f"{'、'.join(ds)} {duration(x.get('within_s') or FRESH_S)}内有数据", "b")]

    def group(op: str, items: list[list[Part]]) -> list[Part]:
        out: list[Part] = []
        for i, ps in enumerate(items):
            out += ([("，并且" if op == "and" else "，或者", "")] if i else []) + ps
        return out

    c = content.get("conditions") or {"op": "and", "items": []}
    lead = [x for x in c["items"] if x.get("type") == "period" and "items" not in x] if c["op"] == "and" else []
    rest = [group(x["op"], [cond(y) for y in x["items"]]) if "items" in x else cond(x) for x in c["items"] if x not in lead]
    wrap = [c["op"] == "and" and "items" in x and len(x["items"]) > 1 for x in c["items"] if x not in lead]
    out: list[Part] = []
    for x in lead:
        out += when(x) + [("，", "")]
    if t["type"] == "threshold":
        out += level(t, subjects(targets), len(targets) == 1)
    elif t["type"] == "state_change":
        out.append((subjects(targets) + STATE_NAME[t["to"]], "b"))
    elif t["type"] == "data_gap":
        what = "的" + "、".join(map(key_name, t["keys"])) + ("其中任意一个" if len(t["keys"]) > 1 else "") if t.get("keys") else ""
        out.append((f"{subjects(targets)}{what}超过 {duration(t['gap_s'])}没有数据", "b"))
    else:
        out += when(t)
    if c["op"] == "and":
        for ps, w in zip(rest, wrap):
            out += [("，并且（", "")] + ps + [("）", "")] if w else [("，并且", "")] + ps
    elif rest:
        many = len(rest) > 1
        inner = ["items" in x and x["op"] == "and" and len(x["items"]) > 1 for x in c["items"]]   # 「或者」里的「并且」组加括号，不然读不出谁和谁一组
        rest = [[("（", "")] + ps + [("）", "")] if many and w else ps for ps, w in zip(rest, inner)]
        out += [("，并且（" if many else "，并且", "")] + group("or", rest) + ([("）", "")] if many else [])
    if for_s := hold_s(content)[0]:
        out += [("，连续 ", ""), (duration(for_s), "b")]
    if action:
        sev = next(a["severity"] for a in content["actions"] if a["type"] == "alarm")
        out += [("，就产生一条", ""), (f"{SEVERITY_NAME[sev]}级告警", sev), ("。", "")]
    return out


def sentence(content: dict, names: Names, action: bool = True) -> str:
    return "".join(p[0] for p in sentence_parts(content, names, action))


def _same(x):
    """去掉写不写都一样的部分，只用来比两版内容：空值、缺省值、只有一条的组、没有先后的清单。"""
    if isinstance(x, list):
        return [_same(v) for v in x]
    if not isinstance(x, dict):
        return x
    out = {k: _same(v) for k, v in x.items() if v not in (None, [], "") and (k, v) not in (("agg", "last"), ("within_s", FRESH_S))}
    for k in ("targets", "devices", "keys", "days"):
        if isinstance(out.get(k), list):
            out[k] = sorted(out[k], key=str)
    if out.get("days") in ("all", [1, 2, 3, 4, 5, 6, 7]):
        del out["days"]
    if out.get("days") not in ("workday", "offday") or out.get("calendar") is True:   # 节假日只管工作日 / 休息日；不写 = 看
        out.pop("calendar", None)
    if "items" in x:
        flat = (v["items"] if "items" in v and (len(v["items"]) == 1 or v.get("op") == x.get("op")) else [v] for v in out.get("items", []))   # 「且」里套「且」、「或」里套「或」= 没有这个组
        out["items"] = sorted((v for vs in flat for v in vs), key=repr)   # 条件没有先后
        if len(out["items"]) == 1 and "items" in out["items"][0]:   # 全部条件包在一个组里 = 没有这个组
            return out["items"][0]
        if len(out["items"]) < 2:   # 只有一条，「并且 / 或者」没区别
            out.pop("op", None)
    return out


def _condition_text(content: dict, item: dict, names: Names) -> str:
    """单独念一条（一组）条件：放进只有它一条的规则里念，再去掉开始那一段。"""
    if item.get("type") == "period":   # 时间段会念到最前面去，直接当成「到点或时段」念
        return sentence({"trigger": {**item, "type": "schedule"}}, names, action=False)
    base = {"trigger": content["trigger"]}
    head, full = (sentence(x, names, action=False) for x in (base, {**base, "conditions": {"op": "and", "items": [item]}}))
    text = full[len(head):].removeprefix("，并且")
    return text[1:-1] if text.startswith("（") and text.endswith("）") else text


def _unit(key: str) -> str:
    return f" {u}" if (u := device_types.keys().get(key, ("", ""))[0]) else ""


def extras(content: dict, names: Names) -> list[tuple[str, str]]:
    """一句人话里没说到的设置：（哪一项, 内容）。看旧版本时和那句话放在一起，这一版就说全了。"""
    t, (_, clear_s) = content["trigger"], hold_s(content)
    targets, out = t.get("targets") or [], []
    if len(targets) > 3:   # 那句话里只说「等 5 台设备」
        out.append(("设备", "、".join(names.devices.get(i, f"设备 {i}（已移出）") for i in targets)))
    if t["type"] == "threshold":
        v = t["value"] if t.get("clear") is None else t["clear"]
        gone = {"<": "不再低于", "<=": "高于", ">": "不再高于", ">=": "低于"}[t["op"]]   # 不说「不再不高于」
        avg = f" {duration(t['window_s'])}平均值" if t.get("agg") == "avg" else ""
        back = f"{key_name(t['key'])}{avg}{'回到' if t.get('clear') is not None else gone} {num_text(v)}{_unit(t['key'])}"
        back += (" 以上" if t["op"][0] == "<" else " 以下") if t.get("clear") is not None else ""
        back += "，或者别的条件不满足了" if (content.get("conditions") or {}).get("items") else ""
    else:
        back = "上面说的情况没有了"
    out.append(("怎样算恢复", back + (f"，持续 {duration(clear_s)}" if clear_s else "")))
    out.append(("告警标题", next(a for a in content["actions"] if a["type"] == "alarm").get("title") or "用规则名"))
    return out


def _slots(c: dict) -> list[tuple[dict, int | None, int | None]]:
    """条件按 evaluate 的顺序摊平：（哪一条, 「或者」第几处, 那一处里的第几组）。非满足不可的两个都是 None；「或者」的每一边都只有一条时不分组。"""
    items, out = c.get("items") or [], []

    def either(sides: list[list[dict]], n: int) -> None:
        many = any(len(s) > 1 for s in sides)
        out.extend((x, n if len(sides) > 1 else None, k if many and len(sides) > 1 else None) for k, s in enumerate(sides, 1) for x in s)
    if c.get("op") == "or":
        sides: list[list[dict]] = []
        for x in items:
            sides += [[y] for y in x["items"]] if x.get("op") == "or" and "items" in x else [x["items"] if "items" in x else [x]]
        either(sides, 1)
    else:
        for n, x in enumerate(items, 1):
            if "items" in x and x["op"] == "or":
                either([[y] for y in x["items"]], n)
            else:
                out.extend((y, None, None) for y in (x["items"] if "items" in x else [x]))
    return out


def _num(x) -> float | int | None:
    """运行记录里的数：不是数、大得离谱的当没有（表上只保证 detail 是个对象，一条坏的不能让整页打不开）。"""
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and abs(x) < 1e12 else None


def _tri(x) -> bool | None:
    return x if isinstance(x, bool) else None


def facts(content: dict, subject: int | None, detail: dict, names: Names) -> list[dict]:
    """运行记录 detail 里的真假和读数 → 看得懂的一条条：{text 判的是什么, value 当时的读数, ok 成立 / 不成立 / None 没有可信数据,
    any / alt 「或者」第几处、那一处的第几组, blocks 因为它整条规则不成立}。第一条是触发，后面是条件，顺序同 evaluate。
    content 要是判的那一版；subject = 触发的那台设备，None = 已经移出（整站规则也是 None，用不到）。没有判定过程的记录（停用、移出）→ []。"""
    if "ok" not in detail:
        return []
    t = content["trigger"]
    if "targets" in t:   # 只说这一台，不说「其中任意一台」
        t = {**t, "targets": [subject or 0]}
        names = Names({**names.devices, 0: "这台设备"}, names.solo)
    v, limit, conds = _num(detail.get("value")), _num(detail.get("limit")), detail.get("conditions")
    ok, conds = _tri(detail["ok"]), [r if isinstance(r, dict) else {} for r in conds] if isinstance(conds, list) else []
    if t["type"] == "threshold" and limit is not None and limit != t["value"]:   # 告警开着时按恢复值判，话也照恢复值说
        t = {**t, "value": limit, "op": t["op"][0]}

    def num(x, key: str) -> str | None:
        return None if _num(x) is None else f"{num_text(round(x, 4))}{_unit(key)}"
    value = num(v, t["key"]) if t["type"] == "threshold" else f"已经 {duration(int(v) // 60 * 60 or int(v))}没有数据" if t["type"] == "data_gap" and v is not None and ok else None   # 数据回来了，「已经 0 秒没有数据」是废话
    out = [{"text": sentence({"trigger": t}, names, action=False), "value": value, "ok": ok, "any": None, "alt": None, "blocks": ok is False}]
    rows = [(x, n, k, rec, _tri(rec.get("ok"))) for (x, n, k), rec in zip(_slots(content.get("conditions") or {}), conds)]
    sides: dict[int, dict[int, list]] = {}
    for i, (_, n, k, _, r) in enumerate(rows):
        if n is not None:
            sides.setdefault(n, {}).setdefault(i if k is None else -k, []).append(r)
    dead = {n for n, s in sides.items() if all(_all(side) is False for side in s.values())}   # 「或者」每一边都不成立，才怪得着里面的
    for x, n, k, rec, r in rows:
        out.append({"text": _condition_text({"trigger": t}, x, names), "value": num(rec.get("value"), x["key"]) if x["type"] == "compare" else None, "ok": r,
                    "any": n, "alt": k, "blocks": r is False and (n is None or n in dead)})
    return out


def changes(old: dict, new: dict, names: Names) -> list[tuple[str, str, str]]:
    """两版差在哪：（哪一项, 原来, 现在）；没有原来 / 现在的那一边是空串。没有变化 → []。"""
    out: list[tuple[str, str, str]] = []
    old, new = _same(old), _same(new)

    def put(label: str, a: str, b: str) -> None:
        if a != b:
            out.append((label, a, b))

    def text(c: dict) -> str:
        return sentence({"trigger": c["trigger"], "actions": c["actions"]}, names, action=False)

    def alarm(c: dict) -> dict:
        return next(a for a in c["actions"] if a["type"] == "alarm")

    def rest(c: dict) -> list:
        return [x for x in c["actions"] if x["type"] != "alarm"]
    put("开始", text(old), text(new))
    if not out and {k: v for k, v in old["trigger"].items() if k != "clear"} != {k: v for k, v in new["trigger"].items() if k != "clear"}:
        out.append(("开始", "", "改了设备或时间"))   # 说法一样、内容不同：多台设备只念得出台数
    put("恢复值", *("没填" if (v := c["trigger"].get("clear")) is None else num_text(v) for c in (old, new)))
    was, added = ([*((c.get("conditions") or {}).get("items") or [])] for c in (old, new))
    for x in was:
        if x in added:
            added.remove(x)   # 一条抵一条：同样的条件写了两遍也数得清
        else:
            out.append(("去掉条件", _condition_text(old, x, names), ""))
    out += [("新增条件", "", _condition_text(new, x, names)) for x in added]
    put("几个条件", *("满足一条就行" if (c.get("conditions") or {}).get("op") == "or" else "全部满足" for c in (old, new)))   # 只有一条时 _same 已去掉 op
    for i, label in enumerate(("连续多久", "恢复要持续")):
        put(label, duration(hold_s(old)[i]), duration(hold_s(new)[i]))
    put("级别", SEVERITY_NAME[alarm(old)["severity"]], SEVERITY_NAME[alarm(new)["severity"]])
    put("告警标题", alarm(old).get("title") or "自动", alarm(new).get("title") or "自动")
    if rest(old) != rest(new):
        out.append(("通知", "", "有改动"))
    return out


def summary(old: dict | None, new: dict, names: Names) -> str:
    """和上一版比改了什么，给版本列表看。"""
    if old is None:
        return "第一版"
    return clip("；".join(f"{label}：{f'{a} → {b}' if a and b else a or b}" for label, a, b in changes(old, new, names)) or "内容没有变化", 1000)


def clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"
