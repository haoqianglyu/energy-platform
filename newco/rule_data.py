"""规则要用的项目数据（自动化 A 期 R4）：在用设备和读数 → rule_schema.Context / rule_core.Names。接口（校验、搭建页下拉）和评估线程（R5）共用。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from . import device_types
from .diag_task import IN_USE
from .rule_core import Names, key_name
from .rule_schema import Context, Device, Point, is_num

# 读数 = 在用设备上已接入的标准测点（x_ 自定义点不参与告警）。量程：设备自己改过的优先，其次点表里的
POINTS_SQL = f"""
SELECT d.id, d.code, d.name, d.kind, d.rated, p.id, p.key, p.unit, p.expected_interval_s,
       coalesce(d.overrides #> ARRAY['points', p.key, 'range'],
                (SELECT x -> 'range' FROM jsonb_array_elements(CASE WHEN jsonb_typeof(mp.content -> 'points') = 'array' THEN mp.content -> 'points' END) x
                 WHERE x ->> 'key' = p.key LIMIT 1))
FROM device d LEFT JOIN point p ON p.device_id = d.id AND p.status = 'active' LEFT JOIN model_profile mp ON mp.id = d.profile_id
WHERE d.station_id = %s AND {IN_USE.format(d='d')} ORDER BY d.name, d.id, p.key"""
# 量这台设备功率的电表（口径同 diag_task.station_ctx：设备级的计量关联）
METERS_SQL = f"""
SELECT m.measures_device_id, m.id, p.id FROM device m JOIN point p ON p.device_id = m.id AND p.key = 'p_total' AND p.status = 'active'
WHERE m.station_id = %s AND m.measures_device_id IS NOT NULL AND m.kind = 'meter' AND {IN_USE.format(d='m')} ORDER BY m.id"""


@dataclass(frozen=True)
class Site:
    devices: dict[int, Device]
    kinds: dict[int, str]
    point_ids: dict[tuple[int, str], int]     # (设备, 读数) → point.id
    meters: dict[int, tuple[int, float]]      # 靠电表判断运行的设备 → (电表设备 id, 额定功率 kW)

    def names(self) -> Names:
        seen: dict[str, int] = {}
        for d in self.devices.values():
            for k in d.points:
                seen[k] = seen.get(k, 0) + 1
        return Names({i: d.name for i, d in self.devices.items()}, frozenset(k for k, n in seen.items() if n == 1))


def _range(v) -> tuple[float, float] | None:
    return (v[0], v[1]) if isinstance(v, list) and len(v) == 2 and all(map(is_num, v)) and v[0] < v[1] else None


def load_site(c, station_id: int) -> Site:
    meters = {}
    for dev, meter, _pid in c.execute(METERS_SQL, (station_id,)).fetchall():
        meters.setdefault(dev, meter)
    keys, raw, pids = device_types.keys(), {}, {}
    for did, code, name, kind, rated, pid, key, unit, iv, rng in c.execute(POINTS_SQL, (station_id,)).fetchall():
        d = raw.setdefault(did, (code, name or code, kind, rated if isinstance(rated, dict) else {}, {}))
        if key in keys:
            d[4][key] = Point(key_name(key), unit or keys[key][0], float(iv or 1), _range(rng))
            pids[did, key] = pid
    # 比 diag_task.machines_running 严：它没填额定功率时按 37 kW 估，用来算负荷够用；拿来报警，小机器会被一直当成停机，所以这里必须填
    by_meter = {i: (meters[i], float(r["rated_kw"])) for i, (_, _, _, r, ps) in raw.items()
                if "run" not in ps and i in meters and is_num(r.get("rated_kw")) and r["rated_kw"] > 0}
    return Site({i: Device(code, name, ps, "run" in ps or i in by_meter) for i, (code, name, _, _, ps) in raw.items()},
                {i: r[2] for i, r in raw.items()}, pids, by_meter)


def context(c, site: Site, now: datetime) -> Context:
    """now：库里的当前时间（项目时区）。12 月起连明年的节假日一起查，提前提醒。"""
    years = (now.year, now.year + 1) if now.month == 12 else (now.year,)
    have = {int(r[0]) for r in c.execute("SELECT DISTINCT extract(year FROM day) FROM cn_calendar WHERE extract(year FROM day) = ANY(%s)", (list(years),)).fetchall()}
    return Context(site.devices, frozenset(have), years)
