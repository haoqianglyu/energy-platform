"""孪生图：这个状态从什么时候开始（停机停了多久、断数断了多久 + 上次读数）。规划 T3b，给 api._twin_live 用。

实时包（twin.build_live）只看近 5 分钟，断得久了就没有上次读数，停机也不知道停了多久。这里另查两样，附在设备上：
- 停机的（空压机按 p_kw、泵和主机按 run）：since_s = 离最近一次还在运行的秒数；
- 断数的：since_s = 离最近一个 GOOD 样本的秒数；读数里加 last = {"value", "age_s"}（原来的 value 仍是 null，不会把旧数当新数）。
查不到（超过 LOOK_DAYS、从没运行过）就不给，前端不写。
先查 1 分钟聚合、再查 1 小时聚合：原始数据按时间写入，单个测点往回扫 24 小时冷态要读上 GB（见 api._machine_stats 的说明）。
"""
from __future__ import annotations

import logging

from .twin import STOP_RATIO

log = logging.getLogger("twin")
LOOK_DAYS = 30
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
            if keys:
                lost[dev["id"]] = keys
    return stop, lost


def attach(live: dict, stop: dict, lost: dict, ran: dict, last: dict) -> dict:
    """把查到的附到实时包上（原地改）。ran：{ref: 秒}；last：{ref: (值, 秒)}。纯函数，除了改 live。"""
    for dev, (ref, _thr) in stop.items():
        if ran.get(ref) is not None:
            live["devices"][dev]["since_s"] = round(ran[ref])
    for dev, keys in lost.items():
        d = live["devices"][dev]
        got = {k: last[r] for k, r in keys.items() if last.get(r)}
        for v in d["values"]:
            if v["key"] in got:
                v["last"] = {"value": round(got[v["key"]][0], 3), "age_s": round(got[v["key"]][1])}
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
    for ref, thr in set(stop.values()):
        if ref not in pid:
            continue
        for tbl, step, back in (("telemetry_1m", "1 minute", "24 hours"), ("telemetry_1h", "1 hour", f"{LOOK_DAYS} days")):
            r = c.execute(f"SELECT extract(epoch FROM now() - (max(bucket) + interval '{step}')) FROM {tbl} "
                          f"WHERE point_id = %s AND bucket > now() - interval '{back}' AND max >= %s", (pid[ref], thr)).fetchone()[0]
            if r is not None:
                ran[ref] = max(0.0, float(r))   # 不在 SQL 里用 greatest：它忽略 NULL，查不到会变成 0
                break
    for ref in {r for ks in lost.values() for r in ks.values()}:
        if ref not in pid:
            continue
        r = c.execute("SELECT value, extract(epoch FROM now() - time) FROM telemetry WHERE point_id = %s AND quality = 'GOOD' "
                      "AND time > now() - interval '24 hours' ORDER BY time DESC LIMIT 1", (pid[ref],)).fetchone()
        if r is None:   # 断了一天以上：小时聚合里最后一个有 GOOD 样本的小时
            r = c.execute("SELECT last_v, extract(epoch FROM now() - (bucket + interval '1 hour')) FROM telemetry_1h WHERE point_id = %s "
                          f"AND n_good > 0 AND bucket > now() - interval '{LOOK_DAYS} days' ORDER BY bucket DESC LIMIT 1", (pid[ref],)).fetchone()
        if r is not None and r[0] is not None:
            last[ref] = (float(r[0]), max(0.0, float(r[1])))
    return ran, last


def add(pool, station_id: int, layout: dict, live: dict, cached) -> dict:
    """api._twin_live 用。cached(key, ttl, fn)：同一批停机 / 断数的设备 30 秒内只查一次库；查不了只记日志，不影响实时数据。"""
    stop, lost = wanted(layout, live)
    if not stop and not lost:
        return live
    sig = (tuple(sorted((k, *v) for k, v in stop.items())), tuple(sorted((k, *sorted(v.items())) for k, v in lost.items())))

    def load():
        with pool.connection() as c:
            return sig, fetch(c, station_id, stop, lost)
    try:
        key = f"twin-since:{station_id}"
        got_sig, got = cached(key, 30, load)
        if got_sig != sig:   # 停机 / 断数的设备变了：马上重查（ttl 0 = 不用旧的）
            got_sig, got = cached(key, 0, load)
        if got_sig == sig:
            attach(live, stop, lost, *got)
    except Exception:   # noqa: BLE001
        log.exception("twin since")
    return live
