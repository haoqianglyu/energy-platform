"""孪生图：这个状态从什么时候开始（停机停了多久、断数断了多久 + 上次读数）。规划 T3b，给 api._twin_live 用。

实时包（twin.build_live）只看近 5 分钟，断得久了就没有上次读数，停机也不知道停了多久。这里另查两样，附在设备上：
- 停机的（空压机按 p_kw、泵和主机按 run）：since_s = 离最近一次还在运行的秒数；
- 断数的：since_s = 离最近一个 GOOD 样本的秒数；读数里加 last = {"value", "age_s"}（原来的 value 仍是 null，不会把旧数当新数）。
查不到（超过 LOOK_DAYS、从没运行过）就不给，前端不写。
停机：先查 24 小时内的 1 分钟聚合，没有再查 1 小时聚合（要在一段时间里找最大值，扫原始数据太贵，见 api._machine_stats 的说明）。
上次读数：先按索引取 24 小时内最后一条原始数据（每个测点只读一条），没有再查 1 小时聚合。
查库限时 STATEMENT_MS，查不了也记 30 秒，不会每次刷新都重查。
"""
from __future__ import annotations

import logging

from .twin import EQUIP_TYPES, STOP_RATIO, last_shown

log = logging.getLogger("twin")
LOOK_DAYS = 30
STATEMENT_MS = 1500
RUN_ON = 0.5   # run 测点 ≥ 0.5 = 在运行（同 twin.build_live）


def wanted(layout: dict, live: dict) -> tuple[dict, dict]:
    """哪些要查：({设备 id: (测点 ref, 运行阈值)}, {设备 id: {读数 key: ref}})。纯函数。"""
    stop, lost = {}, {}
    for dev in layout.get("devices") or []:
        d = (live.get("devices") or {}).get(dev["id"]) or {}
        pts = {k: p["point"] for k, p in (dev.get("points") or {}).items() if isinstance(p, dict) and p.get("point") and p.get("status") != "pending"}
        if d.get("state") == "STOP":
            if dev["type"] == "compressor" and pts.get("p_kw") and dev.get("rated_kw"):
                stop[dev["id"]] = (pts["p_kw"], STOP_RATIO * float(dev["rated_kw"]))
            elif pts.get("run"):
                stop[dev["id"]] = (pts["run"], RUN_ON)
        elif d.get("state") in ("OFFLINE", "NO_POINT"):   # NO_POINT：没绑运行点、只绑了功率等读数的泵和主机
            keys = {v["key"]: v["point"] for v in d.get("values") or [] if v.get("point") and v.get("value") is None and v.get("quality") == "STALE"}
            if dev["type"] in EQUIP_TYPES and pts.get("run") and d["state"] == "OFFLINE":
                keys["run"] = pts["run"]   # 运行信号不在读数里；它断了才算断数，断了多久也要算上它
            if keys:
                lost[dev["id"]] = keys
    return stop, lost


def attach(live: dict, stop: dict, lost: dict, ran: dict, last: dict, devs: dict | None = None) -> dict:
    """把查到的附到实时包上（原地改）。ran：{ref: 秒}；last：{ref: (值, 秒)}。devs：{设备 id: 布局里的设备}，换算上次读数用。纯函数，除了改 live。"""
    for dev, (ref, _thr) in stop.items():
        if ran.get(ref) is not None:
            live["devices"][dev]["since_s"] = round(ran[ref])
    for dev, keys in lost.items():
        d = live["devices"][dev]
        got = {k: last[r] for k, r in keys.items() if last.get(r)}
        for v in d["values"]:
            if v["key"] in got:
                v["last"] = {"value": last_shown((devs or {}).get(dev, {}), v["key"], got[v["key"]][0]), "age_s": round(got[v["key"]][1])}
        if got:
            d["since_s"] = round(min(a for _v, a in got.values()))   # 还有别的读数更晚断：按最晚的算
    return live


def fetch(c, station_id: int, stop: dict, lost: dict) -> tuple[dict, dict]:
    """查库：最近一次运行离现在多少秒、最近一个 GOOD 样本和它离现在多少秒。只认本站设备的测点。"""
    refs = sorted({r for r, _ in stop.values()} | {r for ks in lost.values() for r in ks.values()})
    if not refs:
        return {}, {}
    pid = dict(c.execute("SELECT d.code || ':' || p.key, p.id FROM point p JOIN device d ON d.id = p.device_id "
                         "WHERE d.station_id = %s AND d.code || ':' || p.key = ANY(%s)", (station_id, refs)).fetchall())
    ran, last = {}, {}
    todo = [(r, pid[r], thr) for r, thr in sorted(set(stop.values())) if r in pid]
    for tbl, step, back in (("telemetry_1m", "1 minute", "24 hours"), ("telemetry_1h", "1 hour", f"{LOOK_DAYS} days")):
        todo = [t for t in todo if t[0] not in ran]
        if todo:   # 不在 SQL 里用 greatest：它忽略 NULL，查不到会变成 0
            for ref, age in c.execute(f"SELECT q.ref, extract(epoch FROM now() - (m.b + interval '{step}')) FROM unnest(%s::text[], %s::bigint[], %s::float8[]) AS q(ref, id, thr) "
                                      f"CROSS JOIN LATERAL (SELECT max(bucket) AS b FROM {tbl} WHERE point_id = q.id AND bucket > now() - interval '{back}' AND max >= q.thr) m "
                                      "WHERE m.b IS NOT NULL", ([t[0] for t in todo], [t[1] for t in todo], [t[2] for t in todo])).fetchall():
                ran[ref] = max(0.0, float(age))
    need = sorted({r for ks in lost.values() for r in ks.values() if r in pid})
    for sql in ("SELECT value, extract(epoch FROM now() - time) AS age FROM telemetry WHERE point_id = q.id AND quality = 'GOOD' "
                "AND time > now() - interval '24 hours' ORDER BY time DESC LIMIT 1",
                # 断了一天以上：小时聚合里最后一个有 GOOD 样本的小时
                "SELECT last_v AS value, extract(epoch FROM now() - (bucket + interval '1 hour')) AS age FROM telemetry_1h WHERE point_id = q.id "
                f"AND n_good > 0 AND bucket > now() - interval '{LOOK_DAYS} days' ORDER BY bucket DESC LIMIT 1"):
        need = [r for r in need if r not in last]
        if need:
            for ref, v, age in c.execute(f"SELECT q.ref, m.value, m.age FROM unnest(%s::text[], %s::bigint[]) AS q(ref, id) CROSS JOIN LATERAL ({sql}) m",
                                         (need, [pid[r] for r in need])).fetchall():
                if v is not None:
                    last[ref] = (float(v), max(0.0, float(age)))
    return ran, last


def add(pool, station_id: int, layout: dict, live: dict, cached) -> dict:
    """api._twin_live 用。cached(key, ttl, fn)：同一批停机 / 断数的设备 30 秒内只查一次库；查不了只记日志，不影响实时数据。"""
    stop, lost = wanted(layout, live)
    if not stop and not lost:
        return live
    sig = (tuple(sorted((k, *v) for k, v in stop.items())), tuple(sorted((k, *sorted(v.items())) for k, v in lost.items())))

    def load():
        try:
            with pool.connection() as c, c.transaction():
                c.execute(f"SET LOCAL statement_timeout = {STATEMENT_MS}")
                return sig, fetch(c, station_id, stop, lost)
        except Exception:   # noqa: BLE001 — 查不了只是少写「多久、上次读数」；空结果同样记 30 秒，不反复查
            log.exception("twin since")
            return sig, ({}, {})
    try:
        key = f"twin-since:{station_id}"
        got_sig, got = cached(key, 30, load)
        if got_sig != sig:   # 停机 / 断数的设备变了：马上重查（ttl 0 = 不用旧的）
            got_sig, got = cached(key, 0, load)
        if got_sig == sig:
            attach(live, stop, lost, *got, devs={d["id"]: d for d in layout.get("devices") or []})
    except Exception:   # noqa: BLE001
        log.exception("twin since")
    return live
