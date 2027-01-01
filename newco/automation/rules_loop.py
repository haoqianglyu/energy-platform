"""规则判定循环（自动化 A 期 R5b，docs/platform-plan/自动化A期-提醒类.md §4）：每 10 秒把启用的规则判一轮，在平台里开 / 恢复告警。

每站一个事务：拿站锁 7202（和现有告警评估、设备移出、规则发布 / 停用互斥）→ 读规则、设备、读数 → rule_core.step → 写告警、运行记录、计时状态。
- 只管 rule = 'ur_<id>' 的告警；开、重开、恢复的 SQL 和现有评估是同一份（newco/alarm_write.py）。不发通知。
- 时刻一律用库的 now()，不用容器时钟。
- 计时状态只存库，进程里不留：停用、发布、重启都不会和内存里的旧状态打架。正在攒时间（pending / clearing）的每轮写，
  别的有变化或满 60 秒才写——它们的 last_eval_at 旧一点不影响判定（tests/test_rules_loop.py 有随机对跑）。
- 以告警表为准：状态说开着、告警却已经在别处结束（设备移出）→ 从头判，不重开；反过来，告警开着而没有状态 → 接着管。
- 单副本靠会话锁 LOCK_RULES；锁和干活用同一条连接。一条规则、一个站出错只记日志，不影响别的。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from datetime import timedelta
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from .. import alarm_write, device_types, rule_core, rule_data
from ..diag_task import load_yaml, lock_alarm_eval
from ..rule_core import State, num_text
from ..rule_schema import is_num

log = logging.getLogger("automation.rules")
LOCK_RULES = 0x6E6463_06   # 接 notify_loop.LOCK_NOTIFY_SEND（_05）
ROUND_S, LOCK_RETRY_S, RECONNECT_S = 10, 30, 5
GATEWAY_S = 30             # 网关最近一批超过这么久 = 离线（同 alarm-rules.yaml gateway_offline）
LOOKBACK_S = 600           # 最新值至少往回看这么久
SAVE_S = 60                # 没变化的状态多久写一次
UNKNOWN_EVERY = "10 minutes"
KEEP, PURGE_BATCH = "180 days", 5000


@dataclass(frozen=True)
class Rule:
    id: int
    name: str
    version_id: int
    content: dict
    needs: rule_core.Needs


# ---------------- 取数 ----------------
def load_rules(c, sid: int) -> list[Rule]:
    out = []
    for rid, name, vid, content in c.execute(
            "SELECT r.id, r.name, v.id, v.content FROM auto_rule r JOIN auto_rule_version v ON v.id = r.published_id "
            "WHERE r.station_id = %s AND r.status = 'enabled' ORDER BY r.id", (sid,)).fetchall():
        try:
            out.append(Rule(rid, name, vid, content, rule_core.needs(content)))
        except Exception:  # noqa: BLE001  发布时校验过，到不了这里；真坏了一条也不能拖住一个站
            log.exception("rules: 规则 %s 读不懂，跳过", rid)
    return out


def _wanted(site: rule_data.Site, n: rule_core.Needs) -> set[tuple[int, str]]:
    """这条规则要看的（设备, 读数）：指定的、整台设备的、判断运行 / 停机用的（自己的 run，没有就看电表功率）。"""
    out = set(n.readings) | {(d, k) for d, k, _ in n.averages}
    out |= {(d, k) for d in n.whole if d in site.devices for k in site.devices[d].points}
    out |= {(site.meters[d][0], "p_total") if d in site.meters else (d, "run") for d in n.running}
    return {x for x in out if x in site.point_ids}


def load_inputs(c, sid: int, site: rule_data.Site, rules: list[Rule], cal: rule_core.Calendar, stop_ratio: float) -> dict[int, rule_core.Inputs]:
    """每条规则的输入。读数合并去重后一起查；每条规则至少往回看到它用得上的最远处（中断时长、慢读数的新鲜时限）。"""
    wants, back, far = {}, {}, {}
    for r in rules:
        wants[r.id] = w = _wanted(site, r.needs)
        back[r.id] = b = max([LOOKBACK_S, r.needs.lookback_s, *(device_types.stale_s(site.devices[d].points[k].iv) for d, k in w)])
        for x in w:
            far[x] = max(far.get(x, 0), b)
    at = {site.point_ids[x]: x for x in far}
    by_back: dict[float, list[int]] = {}
    for pid, x in at.items():
        by_back.setdefault(far[x], []).append(pid)
    latest, avgs = {}, {}
    for b, pids in by_back.items():   # 回看多久写成常量，库才能跳过更早的分片
        for pid, *row in c.execute(
                "SELECT x.id, l.value, l.quality, extract(epoch FROM now() - l.time), extract(epoch FROM now() - g.time) FROM unnest(%(p)s::int[]) x(id) "
                "LEFT JOIN LATERAL (SELECT value, quality, time FROM telemetry WHERE point_id = x.id AND time > now() - make_interval(secs => %(b)s) "
                "  ORDER BY time DESC LIMIT 1) l ON true "
                "LEFT JOIN LATERAL (SELECT time FROM telemetry WHERE point_id = x.id AND quality = 'GOOD' AND time > now() - make_interval(secs => %(b)s) "
                "  ORDER BY time DESC LIMIT 1) g ON true", {"p": pids, "b": b}).fetchall():
            latest[at[pid]] = row
    windows: dict[int, set[int]] = {}
    for r in rules:
        for d, k, w in r.needs.averages:
            if (d, k) in site.point_ids:
                windows.setdefault(w, set()).add(site.point_ids[d, k])
    for w, pids in windows.items():
        for pid, v, n in c.execute("SELECT point_id, avg(value), count(value) FROM telemetry WHERE point_id = ANY(%s) AND quality = 'GOOD' "
                                   "AND time > now() - make_interval(secs => %s) GROUP BY 1", (list(pids), w)).fetchall():
            d, k = at[pid]
            enough = n * site.devices[d].points[k].iv >= w / 2   # 窗口里有效数据不到一半：不给平均值，按判不了
            avgs.setdefault((d, k), {})[w] = float(f"{v:.12g}") if enough and is_num(v) else None   # 一串 0.6 求平均会得 0.5999999999999966，去掉尾数再比大小
    offline = {r[0] for r in c.execute(
        "SELECT d.id FROM device d JOIN gateway_live gl ON gl.id = d.gateway_id WHERE d.station_id = %s "   # 登记过周期的低频网关按 3 倍周期（99zzr）
        "AND NOT coalesce(gl.live_at > now() - make_interval(secs => greatest(%s, gl.grace_s)), false)", (sid, GATEWAY_S)).fetchall()}

    def reading(x) -> rule_core.Reading:
        v, q, age, good = latest[x]
        return rule_core.Reading(float(v) if is_num(v) else None, q or "", None if age is None else float(age), None if good is None else float(good),
                                 site.devices[x[0]].points[x[1]].iv, avgs.get(x, {}))

    def running(d: int) -> bool | None:
        dev, key = (site.meters[d][0], "p_total") if d in site.meters else (d, "run")
        if dev in offline or (dev, key) not in latest or not (r := reading((dev, key))).ok:
            return None
        return r.value >= (stop_ratio * site.meters[d][1] if d in site.meters else 0.5)

    out = {}
    for r in rules:
        n, rd = r.needs, {}
        for d, k in wants[r.id]:
            rd.setdefault(d, {})[k] = reading((d, k))
        ids = {d for d, _ in n.readings} | n.whole | n.running
        out[r.id] = rule_core.Inputs({d: rule_core.Unit(rd.get(d, {}), d not in offline, running(d) if d in n.running else None)
                                      for d in ids if d in site.devices}, cal, back[r.id])
    return out


def load_calendar(c, sid: int, tz: ZoneInfo) -> rule_core.Calendar:
    """只要昨天、今天、明天：跨零点的时段算在开始那天。"""
    sql = "SELECT day, kind FROM {} WHERE {} day BETWEEN (now() AT TIME ZONE %s)::date - 1 AND (now() AT TIME ZONE %s)::date + 1"
    return rule_core.Calendar(tz, dict(c.execute(sql.format("cn_calendar", ""), (tz.key, tz.key)).fetchall()),
                              dict(c.execute(sql.format("auto_calendar_day", "station_id = %s AND"), (sid, tz.key, tz.key)).fetchall()))


# ---------------- 判和写 ----------------
def load_states(c, rules: list[Rule]) -> dict[tuple[int, str], tuple[State, int | None]]:
    return {(r[0], r[1]): (State(r[2], r[3], r[4], r[5], r[6], r[7]), r[8]) for r in c.execute(
        "SELECT rule_id, subject, phase, cond_since, clear_since, last_eval_at, unknown_since, version_id, alarm_id FROM auto_rule_state WHERE rule_id = ANY(%s)",
        ([r.id for r in rules],)).fetchall()}


def reconcile(st: State, open_id: int | None) -> State:
    """以告警表为准。"""
    is_open = st.phase in ("active", "clearing")
    if is_open and open_id is None:
        return replace(st, phase="idle", cond_since=None, clear_since=None)
    return replace(st, phase="active", cond_since=None, clear_since=None) if open_id is not None and not is_open else st


def due(old: State | None, new: State, alarm_changed: bool) -> bool:
    """这一轮要不要写状态（见文件头）。"""
    return (old is None or alarm_changed or new.phase in ("pending", "clearing") or replace(old, last_eval_at=new.last_eval_at) != new
            or new.last_eval_at - old.last_eval_at >= timedelta(seconds=SAVE_S))


def _run(c, sid: int, r: Rule, subj: str, kind: str, alarm_id: int | None, detail: dict) -> None:
    c.execute("INSERT INTO auto_rule_run (rule_id, version_id, station_id, subject, kind, alarm_id, detail, at) VALUES (%s, %s, %s, %s, %s, %s, %s, now())",
              (r.id, r.version_id, sid, subj, kind, alarm_id, Jsonb(detail)))


def alarm_body(r: Rule, site: rule_data.Site, names: rule_core.Names, dev: int | None, detail: dict) -> dict:
    """告警的标题、说明、级别、值。标题缺省 = 规则名；说明 = 哪台设备、当时多少 + 规则的一句人话。"""
    t = r.content["trigger"]
    act = next(a for a in r.content["actions"] if a["type"] == "alarm")
    v, limit = detail.get("value"), detail.get("limit")
    who = site.devices[dev].name if dev is not None else ""
    now = ""
    if t["type"] == "threshold" and v is not None:
        p = site.devices[dev].points.get(t["key"])
        now = f"{rule_core.key_name(t['key'])} {num_text(round(v, 4))}{' ' + p.unit if p and p.unit else ''}"
    elif t["type"] == "data_gap" and v is not None:   # None = 往回看的这段里一条都没有，断了多久说不准，规则那句已经说了「超过多久」
        now = f"已经 {rule_core.duration(int(v) // 60 * 60)}没有数据"
    head = "，".join(x for x in (who, now) if x)
    return {"severity": act["severity"], "title": act.get("title") or r.name, "value": v, "threshold": limit,
            "desc": (f"{head}。" if head else "") + f"规则：{rule_core.sentence(r.content, names, action=False)}"}


def eval_rule(c, st_row: dict, r: Rule, site: rule_data.Site, names, inputs, now, states: dict, opened: dict, merge_s: float) -> None:
    """判一条规则的全部对象并写库。调用方给它包一个保存点。"""
    sid, code = st_row["id"], f"ur_{r.id}"
    targets = r.content["trigger"].get("targets")
    subjects = {"": None} if targets is None else {site.devices[d].code: d for d in targets if d in site.devices}
    for subj in {s for i, s in (*states, *opened) if i == r.id} - subjects.keys():   # 设备移出了，或新版本不再管它
        if (aid := opened.get((r.id, subj))) is not None:
            alarm_write.clear(c, aid)
            _run(c, sid, r, subj, "cleared", aid, {"reason": "target_removed"})
        c.execute("DELETE FROM auto_rule_state WHERE rule_id = %s AND subject = %s", (r.id, subj))
    for subj, dev in subjects.items():
        old, old_aid = states.get((r.id, subj), (None, None))
        aid = opened.get((r.id, subj))
        st, events = rule_core.step(r.content, dev, reconcile(old or State(version_id=r.version_id), aid), inputs, now, r.version_id)
        detail: dict = {}
        if aid is not None and (old is None or old.version_id != r.version_id) and not any(e.kind == "clear" for e in events):   # 换了版本，告警还开着：级别、标题、说明跟上新版
            a = alarm_body(r, site, names, dev, {})
            c.execute("UPDATE alarm SET severity = %s, title = %s, descr = %s, updated_at = now() WHERE id = %s", (a["severity"], a["title"], a["desc"], aid))
        for e in events:
            detail = e.detail
            if e.kind == "fire":
                alarm_write.open_or_reopen(c, st_row, code, subj, alarm_body(r, site, names, dev, e.detail), merge_s, "automation")
                aid, hidden = c.execute("SELECT id, suppressed FROM alarm WHERE station_id = %s AND rule = %s AND subject = %s AND ended_at IS NULL",
                                        (sid, code, subj)).fetchone()
                _run(c, sid, r, subj, "suppressed" if hidden else "fired", aid, e.detail)
            elif e.kind == "clear":
                alarm_write.clear(c, aid)
                _run(c, sid, r, subj, "cleared", aid, e.detail)
                aid = None
            elif c.execute("SELECT NOT EXISTS (SELECT 1 FROM auto_rule_run WHERE rule_id = %s AND subject = %s AND kind = 'skipped_unknown' AND at > now() - %s::interval)",
                           (r.id, subj, UNKNOWN_EVERY)).fetchone()[0]:   # 一会儿判得了一会儿判不了：10 分钟记一条
                _run(c, sid, r, subj, "skipped_unknown", aid, e.detail)
        if due(old, st, old_aid != aid):
            c.execute("INSERT INTO auto_rule_state (rule_id, subject, version_id, phase, cond_since, clear_since, unknown_since, last_eval_at, last_values, alarm_id) "
                      "VALUES (%(r)s, %(s)s, %(v)s, %(p)s, %(cond)s, %(clr)s, %(unk)s, %(at)s, %(d)s, %(a)s) ON CONFLICT (rule_id, subject) DO UPDATE SET "
                      "version_id = excluded.version_id, phase = excluded.phase, cond_since = excluded.cond_since, clear_since = excluded.clear_since, "
                      "unknown_since = excluded.unknown_since, last_eval_at = excluded.last_eval_at, alarm_id = excluded.alarm_id, "
                      "last_values = CASE WHEN %(has)s THEN excluded.last_values ELSE auto_rule_state.last_values END",
                      {"r": r.id, "s": subj, "v": r.version_id, "p": st.phase, "cond": st.cond_since, "clr": st.clear_since, "unk": st.unknown_since,
                       "at": st.last_eval_at, "d": Jsonb(detail), "a": aid, "has": bool(detail)})


def eval_station(c, sid: int, merge_s: float, stop_ratio: float) -> tuple[int, int]:
    """判一个站，返回（判成几条，共几条）。自己开事务。"""
    with c.transaction():
        lock_alarm_eval(c, sid)   # 先拿锁再读：读到的规则和设备，到写完之前不会被停用、移出改掉
        tenant, tz, now = c.execute("SELECT tenant_id, timezone, now() FROM station WHERE id = %s", (sid,)).fetchone()
        rules = load_rules(c, sid)
        if not rules:
            return 0, 0
        site = rule_data.load_site(c, sid)
        inputs = load_inputs(c, sid, site, rules, load_calendar(c, sid, ZoneInfo(tz)), stop_ratio)
        states, names = load_states(c, rules), site.names()
        opened = {(int(r[0][3:]), r[1]): r[2] for r in c.execute(
            "SELECT rule, subject, id FROM alarm WHERE station_id = %s AND ended_at IS NULL AND rule = ANY(%s)", (sid, [f"ur_{r.id}" for r in rules])).fetchall()}
        done = 0
        for r in rules:
            try:
                with c.transaction():
                    eval_rule(c, {"id": sid, "tenant": tenant}, r, site, names, inputs[r.id], now, states, opened, merge_s)
                done += 1
            except Exception:  # noqa: BLE001  一条规则出错不影响别的
                if c.closed:
                    raise
                log.exception("rules: 规则 %s 这一轮没判成", r.id)
        return done, len(rules)


def tick(c, merge_s: float, stop_ratio: float, stop=None) -> int:
    n, stuck = 0, False   # stuck：有规则没判成
    for (sid,) in c.execute("SELECT DISTINCT station_id FROM auto_rule WHERE status = 'enabled' ORDER BY 1").fetchall():
        if stop is not None and stop.is_set():
            return n
        try:
            done, total = eval_station(c, sid, merge_s, stop_ratio)
            n, stuck = n + done, stuck or done < total
        except Exception:  # noqa: BLE001  一个站出错不影响别的站
            if c.closed:
                raise
            stuck = True
            log.exception("rules: 站 %s 这一轮没判成", sid)
    if stuck and not n:   # 全都没判成（例如授权没跑上）：不写心跳，页面才会说「没有在判断」
        return 0
    c.execute("INSERT INTO auto_heartbeat (thread, at) VALUES ('rules', now()) ON CONFLICT (thread) DO UPDATE SET at = excluded.at")
    return n


def purge_daily(c, last):
    """每天（库的日期）清一次 180 天前的运行记录，每次删一批；删完返回今天，没删完返回 last（下一轮接着删）。"""
    today = c.execute("SELECT now()::date").fetchone()[0]
    if today == last:
        return last
    n = c.execute("DELETE FROM auto_rule_run WHERE id = ANY(ARRAY(SELECT id FROM auto_rule_run WHERE at < now() - %s::interval ORDER BY at LIMIT %s))",
                  (KEEP, PURGE_BATCH)).rowcount
    return today if n < PURGE_BATCH else last


def run(stop, connect) -> None:
    """线程主体，写法同 notify_loop.run：拿会话锁 → 每 10 秒一轮；连接断了重连、重新抢锁。"""
    merge_s = float(load_yaml("alarm-rules.yaml").get("merge_window_s", 0))
    stop_ratio, purged = float(load_yaml("diag.yaml")["state"]["stop_ratio"]), None
    while not stop.is_set():
        try:
            with connect() as c:
                while not c.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_RULES,)).fetchone()[0]:
                    log.warning("rules: 另一个进程在判规则，%d 秒后再试", LOCK_RETRY_S)
                    if stop.wait(LOCK_RETRY_S):
                        return
                log.info("rules: 拿到判定锁")
                while not stop.is_set():
                    t0 = time.monotonic()
                    try:
                        tick(c, merge_s, stop_ratio, stop)
                        purged = purge_daily(c, purged)
                    except Exception:   # noqa: BLE001
                        if c.closed:
                            raise
                        log.exception("rules: 本轮失败")
                    stop.wait(max(1.0, ROUND_S - (time.monotonic() - t0)))
        except Exception:   # noqa: BLE001  库重启 / 网络断：不退出线程，过几秒重连
            log.exception("rules: 库连接出错，%d 秒后重连", RECONNECT_S)
            stop.wait(RECONNECT_S)
