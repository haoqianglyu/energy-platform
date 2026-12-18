"""「对不上的数」：一个项目里总表和分表、设备和数据、点表和上报、上报和配置之间对不上的地方，逐条给原因（只读）。

五种条目（kind），前三种「要处理」、后两种「提醒」：
  energy_over     分表之和比总表还多（容差同用能分析：max(2 %, 1 kWh)）
  reject          网关上报了、平台没配（ingest_reject 最近 24 小时有更新，而且到现在还没配上的）
  silent          在用设备配了测点、最近 24 小时一条有效数据都没有；整台网关都没上报时并成一条
  energy_gap      总表比全部分表之和多出一大块（> 30 % 且 > 10 kWh）：多半有回路没装表或没归到本项目
  points          设备有数据，但其中几个测点从来没有过、或 24 小时没有有效数据（上报本来就慢的测点按 3 个周期算）
有效数据 = 质量 GOOD：轮询设备断电、断线、地址配错时采集端照样写空行（BAD_COMM），不能当成有数据。
电量只看昨天整天：今天的数没满，一直在动。总表或分表昨天缺数、读数跳变过的不比（比了也不准），在 checks.energy 里说明没比。
测点数据只往回看 7 天：最近 3 小时查原始数据，更早的查小时聚合（一直坏的测点在原始表里要翻几十万行）。所有时间都由 now 传入，方便测试。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import energy as E

GAP_SHARE, GAP_KWH = 0.30, 10.0     # 没装表的回路占 10–30 % 很常见，低了会常年挂着
MIN_TOTAL_KWH = 10.0                # 总表一天不到 10 度：停产、调试，不比
SILENT_H, NEW_H, LOOKBACK_D, RAW_H = 24, 1, 7, 3
MAX_ITEMS, MAX_NAMES = 200, 5
MAX_REJECT = 20                     # 每台网关最多列这么多条多报的（编号由网关上报，多少不受控），其余并成一条
ACT, NOTE = "act", "note"
KIND_ORDER = ("energy_over", "energy_gap", "silent", "reject", "points")
REJECT_TEXT = {
    "device_unknown": ("网关在上报这台设备，但平台没有配它", "把它配进项目，或者在网关配置里去掉"),
    "device_wrong_gateway": ("这台设备在平台上没有归这台网关采集，数据没有收", "核对设备挂在哪台网关下，改平台或改网关配置"),
    "device_unregistered": ("这台设备没有台账记录，数据没有收", "在项目的设备配置里核对这台设备"),
    "point_unknown": ("网关在上报这些测点，但这台设备的点表里没有", "把测点加进点表重新下发，或者在网关配置里去掉"),
}


def _item(kind: str, level: str, key: str, title: str, reason: str, hint: str, target: dict) -> dict:
    return {"id": f"{kind}:{key}", "kind": kind, "level": level, "title": title, "reason": reason, "hint": hint, "target": target}


def _names(xs: list[str]) -> str:
    return "、".join(xs[:MAX_NAMES]) + (f" 等 {len(xs)} 个" if len(xs) > MAX_NAMES else "")


# ---------- 电量 ----------
def energy_items(meters: list[E.Meter], calcs: dict[int, E.Calc], day: str) -> tuple[list[dict], str]:
    """→ (条目, 没比的原因)。原因：ok 比过了 / no_total / no_sub / incomplete 昨天缺数 / jumps 读数跳变过 / small 用电太少。"""
    totals, subs = E.split(meters)
    if not totals:
        return [], "no_total"
    bare = [m for m in subs if m.e_pid is None and m.p_pid is None]   # 建了还没配点表的分表：不参与，不能让整站都不比
    subs = [m for m in subs if m.e_pid is not None or m.p_pid is not None]
    if not subs:
        return [], "no_sub"
    total, sub = E.agg(totals, calcs), E.agg(subs, calcs)
    if total.incomplete or sub.incomplete or not total.expected:
        return [], "incomplete"
    if total.jumps or sub.jumps:
        return [], "jumps"
    if total.kwh < MIN_TOTAL_KWH:
        return [], "small"
    target = {"type": "energy", "code": totals[0].code, "gateway_id": None}
    # 归了类的才参与用能分析的「超过总表」：挂在别的分表下面、故意不归类的表不会重复算
    cls = [m for m in subs if m.category] or subs
    c = E.agg(cls, calcs)
    if c.kwh - total.kwh > E.over_total_tolerance_kwh(total.kwh):
        return [_item("energy_over", ACT, day, "分表加起来比总表还多",
                      f"{day}：总表 {total.kwh:.1f} kWh，{len(cls)} 块分表合计 {c.kwh:.1f} kWh，多出 {c.kwh - total.kwh:.1f} kWh",
                      "常见原因：分表里有一块其实是另一块的下级、电流互感器变比填错，或者少勾了一块总表", target)], "ok"
    gap = total.kwh - sub.kwh
    if gap > GAP_KWH and gap > GAP_SHARE * total.kwh:
        return [_item("energy_gap", NOTE, day, "总表比分表多出一大块",
                      f"{day}：总表 {total.kwh:.1f} kWh，{len(subs)} 块分表合计 {sub.kwh:.1f} kWh，有 {gap:.1f} kWh（{gap / total.kwh:.0%}）不知道用在哪"
                      + (f"；另有 {len(bare)} 块分表没配测点，没算进来" if bare else ""),
                      "常见原因：有回路没装表，有分表还没接进来，或者互感器变比填错", target)], "ok"
    return [], "ok"


# ---------- 设备和测点 ----------
def _limit(p: dict) -> timedelta:
    """多久没有有效数据算停了：24 小时；上报慢的测点 3 个周期。"""
    return max(timedelta(hours=SILENT_H), timedelta(seconds=3 * (p["interval_s"] or 0)))


def _late(p: dict, now: datetime) -> bool:
    """last 可能只精确到小时，按那一小时的末尾算。"""
    return p["last"] is None or p["last"] + timedelta(hours=1) <= now - _limit(p)


def _never(p: dict, now: datetime) -> bool:
    """从来没有过有效数据。读失败的空行也会让测点不再是 pending，所以配了不到 7 天、7 天里又没有的也算。"""
    return p["pending"] or (p["last"] is None and p["created_at"] > now - timedelta(days=LOOKBACK_D))


def data_items(devices: list[dict], gateways: dict[str, dict], now: datetime, tz) -> list[dict]:
    """devices：{code, name, gateway_id, created_at, points: [{name, pending, last, created_at, interval_s}]}，created_at = 配入或最近一次装上的时间，
    last = 最近一次有效数据（较早的只精确到小时，是那一小时的开始）；
    gateways：{id: {name, last}}，last = 24 小时内最近一次上报（没有 = None）。"""
    since, fresh = now - timedelta(hours=SILENT_H), now - timedelta(hours=NEW_H)
    out, by_gw = [], {}
    for d in devices:
        pts = [p for p in d["points"] if p["created_at"] <= fresh]   # 刚配的给一小时
        if not pts or d["created_at"] > fresh:
            continue
        late = [p for p in pts if _late(p, now)]
        if not late:
            continue
        # 整台没数据：全停了；或者常报的测点停了，只剩电量这种一天一报的还没到期
        stopped = [p for p in late if not _never(p, now) and _limit(p) == timedelta(hours=SILENT_H)]
        if len(late) == len(pts) or (stopped and not any(p["last"] and p["last"] + timedelta(hours=1) > since for p in pts)):
            by_gw.setdefault(d["gateway_id"], []).append((d, pts))
            continue
        never, old = [p for p in late if _never(p, now)], [p for p in late if not _never(p, now)]
        parts = ([f"{len(never)} 个从来没有过有效数据：{_names([p['name'] for p in never])}"] if never else []) \
            + ([f"{len(old)} 个超过 {SILENT_H} 小时没有有效数据：{_names([p['name'] for p in old])}"] if old else [])
        out.append(_item("points", NOTE, d["code"], f"{d['name']}：{len(late)} 个测点没有数据", "；".join(parts),
                         "常见原因：点表里的地址不对，这个型号没有这个测点，或者配置还没下发",
                         {"type": "device", "code": d["code"], "gateway_id": d["gateway_id"]}))
    for gid, ds in by_gw.items():
        gw = gateways.get(gid)
        if gw is not None and gw["last"] is None:
            out.append(_item("silent", ACT, f"gw:{gid}", f"网关 {gw['name'] or gid} 没有数据",
                             f"超过 {SILENT_H} 小时没有上报，下面 {len(ds)} 台设备都没有数据：{_names([d['name'] for d, _ in ds])}",
                             "常见原因：网关断电、断网，或者还没装好", {"type": "gateway", "code": None, "gateway_id": gid}))
            continue
        for d, pts in ds:
            last = max((p["last"] for p in pts if p["last"]), default=None)
            why = (f"最后一次有效数据在 {last.astimezone(tz):%m-%d %H} 点多" if last
                   else "配好以后一次有效数据都没有" if all(_never(p, now) for p in pts) else f"超过 {LOOKBACK_D} 天没有有效数据")
            hint = ("还没有指定由哪台网关采集" if gid is None
                    else "网关这 24 小时有上报，常见原因：设备断电、通信线松了、设备地址或串口参数不对，或者配置还没下发")
            out.append(_item("silent", ACT, d["code"], f"{d['name']} 没有数据", why, hint,
                             {"type": "device", "code": d["code"], "gateway_id": gid}))
    return out


# ---------- 网关多报的 ----------
def reject_items(rows: list[tuple]) -> list[dict]:
    """rows：(gateway_id, device_code, reason, 前几个测点名, 测点个数, 这台网关一共多少条)，每台网关最多 MAX_REJECT 条。
    设备编码和测点名来自网关上报，当普通文字显示。"""
    out, total = [], {}
    for gid, code, reason, keys, n_keys, n in rows:
        total[gid] = n
        text, hint = REJECT_TEXT.get(reason, ("网关上报了，平台没有收", "核对网关配置和平台配置"))
        more = f" 等 {n_keys} 个" if n_keys > len(keys or []) else ""
        out.append(_item("reject", ACT, f"{gid}:{code}:{reason}", f"网关 {gid} 多报了 {code or '（没写编号的设备）'}",
                         text + (f"：{'、'.join(keys)}{more}" if keys else ""), hint, {"type": "gateway", "code": code, "gateway_id": gid}))
    for gid, n in total.items():
        if n > MAX_REJECT:
            out.append(_item("reject", ACT, f"{gid}:more", f"网关 {gid} 还多报了 {n - MAX_REJECT} 条", f"一共 {n} 条，这里只列前 {MAX_REJECT} 条",
                             "多半是网关用错了配置，在管理平台的网关页看全部", {"type": "gateway", "code": None, "gateway_id": gid}))
    return out


# ---------- 取数 ----------
DEVICES_SQL = """
SELECT d.code, d.name, d.gateway_id, greatest(d.created_at, e.at), d.profile_id, d.overrides,
       p.id, p.key, coalesce(nullif(p.name, ''), p.key), p.status = 'pending', p.created_at, p.expected_interval_s, l.time
FROM device d JOIN point p ON p.device_id = d.id
LEFT JOIN (SELECT device_id, max(at) AS at FROM device_asset_event WHERE station_id = %(sid)s AND to_status = 'installed' GROUP BY device_id) e ON e.device_id = d.id
LEFT JOIN LATERAL (SELECT t.time FROM telemetry t WHERE t.point_id = p.id AND p.status <> 'pending' AND t.quality = 'GOOD'
                   AND t.time > %(raw)s AND t.time <= %(now)s ORDER BY t.time DESC LIMIT 1) l ON true
WHERE d.station_id = %(sid)s AND d.status <> 'retired'
  AND NOT (d.managed_by = 'yaml' AND d.bus_id IS NULL AND EXISTS (SELECT 1 FROM gateway_bus b WHERE b.gateway_id = d.gateway_id))
ORDER BY d.code, p.id"""   # 最后一个条件：网关的站点 YAML 里去掉了的设备只清总线、还是在用
HOURLY_SQL = """
SELECT point_id, max(bucket) FROM telemetry_1h
WHERE point_id = ANY(%(ids)s) AND bucket > %(old)s AND bucket <= %(raw_end)s AND n_good > 0 GROUP BY point_id"""
GATEWAYS_SQL = """
SELECT g.id, g.name, (SELECT max(b.ts_recv) FROM ingest_batch b WHERE b.gateway_id = g.id AND b.ts_recv > %(since)s AND b.ts_recv <= %(now)s)
FROM gateway g WHERE g.station_id = %(sid)s"""
# 拒收记录留着历史；已经配好的不再列（不用等 24 小时）。d.gateway_id 可能是空的（还没指定网关），比较不能得出 NULL
REJECTS_SQL = """
WITH x AS (
  SELECT r.gateway_id, r.device_code, r.reason,
         (array_agg(r.point_key ORDER BY r.point_key) FILTER (WHERE r.point_key <> ''))[1:%(max_names)s] AS keys,
         count(*) FILTER (WHERE r.point_key <> '') AS n_keys,
         row_number() OVER (PARTITION BY r.gateway_id ORDER BY r.device_code, r.reason) AS nth,
         count(*) OVER (PARTITION BY r.gateway_id) AS total
  FROM ingest_reject r JOIN gateway g ON g.id = r.gateway_id
  LEFT JOIN device d ON d.station_id = g.station_id AND d.code = r.device_code AND d.status <> 'retired'
  WHERE g.station_id = %(sid)s AND r.last_at > %(since)s
    AND NOT (r.reason IN ('device_unknown', 'device_wrong_gateway') AND d.id IS NOT NULL AND d.gateway_id IS NOT DISTINCT FROM r.gateway_id)
    AND NOT (r.reason = 'device_unregistered' AND d.id IS NOT NULL
             AND (d.asset_id IS NOT NULL OR EXISTS (SELECT 1 FROM device_asset a WHERE a.device_id = d.id)))
    AND NOT (r.reason = 'point_unknown' AND EXISTS (SELECT 1 FROM point p WHERE p.device_id = d.id AND p.key = r.point_key))
  GROUP BY r.gateway_id, r.device_code, r.reason
)
SELECT gateway_id, device_code, reason, keys, n_keys, total FROM x WHERE nth <= %(max_reject)s ORDER BY gateway_id, device_code, reason"""
# 接进来过数据没有：看全部在用设备的测点，换点表后的旧测点、站点 YAML 里去掉的设备也算
CONNECTED_SQL = """
SELECT EXISTS (SELECT 1 FROM point p JOIN device d ON d.id = p.device_id WHERE d.station_id = %(sid)s AND d.status <> 'retired' AND p.status <> 'pending')"""


def _table_keys(content: dict | None, overrides: dict | None) -> set[str] | None:
    """设备现在的点表里有哪些测点（去掉这台设备停用的）；没有点表返回 None。"""
    pts = (content or {}).get("points")
    ov = (overrides or {}).get("points") or {}
    return {p["key"] for p in pts if not (ov.get(p["key"]) or {}).get("disabled")} if pts else None


def load_devices(c, args: dict) -> list[dict]:
    rows = c.execute(DEVICES_SQL, args).fetchall()
    tables = dict(c.execute("SELECT id, content FROM model_profile WHERE id = ANY(%s)", (sorted({r[4] for r in rows if r[4]}),)).fetchall())
    rest = [r[6] for r in rows if r[12] is None and not r[9]]
    hourly = dict(c.execute(HOURLY_SQL, {**args, "ids": rest}).fetchall()) if rest else {}
    devs: dict[str, dict] = {}
    for code, name, gid, created, prof, ov, pid, key, pname, pending, pcreated, iv, last in rows:
        p = {"name": pname, "pending": pending, "last": last or hourly.get(pid), "created_at": pcreated, "interval_s": iv}
        keys = _table_keys(tables.get(prof), ov)
        if keys is not None and key not in keys and _late(p, args["now"]):   # 换点表、换型号后留下的旧测点：早就不采了
            continue
        devs.setdefault(code, {"code": code, "name": name, "gateway_id": gid, "created_at": created, "points": []})["points"].append(p)
    return list(devs.values())


def collect(c, station_id: int, tz: ZoneInfo, now: datetime) -> dict:
    """→ {pending, checks: {energy}, items, total, truncated}。pending = 项目还一条数据都没接进来，不列条目。"""
    args = {"sid": station_id, "now": now, "since": now - timedelta(hours=SILENT_H), "old": now - timedelta(days=LOOKBACK_D),
            "raw": now - timedelta(hours=RAW_H), "raw_end": now - timedelta(hours=RAW_H - 1), "max_reject": MAX_REJECT, "max_names": MAX_NAMES}
    if not c.execute(CONNECTED_SQL, args).fetchone()[0]:
        return {"pending": True, "checks": {"energy": "pending"}, "items": [], "total": 0, "truncated": False}
    devs = load_devices(c, args)
    gws = {r[0]: {"name": r[1], "last": r[2]} for r in c.execute(GATEWAYS_SQL, args).fetchall()}
    t0, t1, _, _ = E.resolve("yesterday", None, None, tz, now)
    meters = E.load_meters(c, station_id)
    energy, checked = energy_items(meters, E.compute(c, meters, t0, t1, now, tz), f"{t0:%m-%d}")
    items = energy + reject_items(c.execute(REJECTS_SQL, args).fetchall()) + data_items(devs, gws, now, tz)
    items.sort(key=lambda x: (x["level"] != ACT, KIND_ORDER.index(x["kind"]), x["title"], x["id"]))
    return {"pending": False, "checks": {"energy": checked}, "items": items[:MAX_ITEMS], "total": len(items), "truncated": len(items) > MAX_ITEMS}
