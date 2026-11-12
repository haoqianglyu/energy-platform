"""数字孪生：布局（静态）+ 实时状态（动态）的数据契约和状态映射。纯函数，api.py 负责取数。

口径（twin/fable-review-v1.md 第 2–4 条）：
- 每个量带 kind：measured（实测，有测点）/ estimated（估算，由实测推算，例如按标定 FAD 的产气量）/
  illustrative（示意，由状态推断，例如支路通断、风扇转动），以及 quality、单位。
- 定频螺杆机：运行加载 / 运行卸载 / 停机 / 离线（数据超时）/ UNKNOWN；变频机：运行（按功率比例显示负载）/ 停机；
  启停机（实验台）：运行 / 停机。卸载时主机转速不变、该机支路无气流。故障只在有故障信号时显示（一期没有）。
- 储气罐按压力带着色：低于下限 LOW（红）、带内 NORMAL、超上限 HIGH（警示）；另给加载 / 卸载两条设定线。
- 无测点设备（冷干机、过滤器、联控柜）state = NO_POINT，静态显示。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config" / "twin"
LAYOUT_VERSION = 1

# 和 /api/overview 一致：P ≥ 60% 额定 → 加载；5% ≤ P < 60% → 卸载；< 5% → 停机（第 3 周换正式状态判定，加滞回）
LOAD_RATIO, STOP_RATIO = 0.60, 0.05
STALE_S = 15          # 最新有效数据超过 15 s → 离线（数据超时）

STATE_LABEL = {
    "LOAD": "运行加载", "UNLOAD": "运行卸载", "RUN": "运行", "STOP": "停机", "OFFLINE": "离线",
    "UNKNOWN": "UNKNOWN", "FAULT": "故障", "NO_POINT": "无测点",
    "NORMAL": "压力正常", "LOW": "低于下限", "HIGH": "超上限", "MEASURED": "实测", "NONE": "",
}
DRIVES = {"fixed": "定频", "vsd": "变频", "start_stop": "启停式"}
TYPES = {"compressor", "tank", "filter", "dryer", "header", "workshop", "controller", "sensor"}
SEV_RANK = {"critical": 3, "warning": 2, "info": 1}


def _r(v, dp=3):
    return None if v is None else round(float(v), dp)


# ---------------------------------------------------------------- 布局
def load_layout(code: str, config_dir: Path = CONFIG_DIR) -> dict | None:
    """读 config/twin/{station code}.json；没有返回 None（api 会按设备清单生成一份默认布局）。"""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code or ""):
        return None
    f = config_dir / f"{code}.json"
    if not f.is_file():
        return None
    return json.loads(f.read_text(encoding="utf-8"))


def default_layout(code: str, db_devices: list[dict]) -> dict:
    """没有手写布局的站：按设备清单生成「空压机 → 储气罐 → 总管 → 车间」的最简布局（无坐标，前端自动排）。"""
    meters = {d["measures"]: d["code"] for d in db_devices if d["kind"] == "meter" and d.get("measures")}
    ai = next((d["code"] for d in db_devices if d["kind"] == "ai_module"), None)
    devs = [{"id": d["code"], "type": "compressor", "device": d["code"],
             "points": {"p_kw": f"{meters[d['code']]}:p_total"} if d["code"] in meters else {}}
            for d in db_devices if d["kind"] == "compressor"]
    devs += [{"id": "v1", "type": "tank", "name": "储气罐", "tag": "V-01", "points": {"p": f"{ai}:p_tank"} if ai else {}},
             {"id": "hdr", "type": "header", "name": "总管", "tag": "PT-101", "points": {"p": f"{ai}:p_outlet"} if ai else {}},
             {"id": "ws", "type": "workshop", "name": "用气车间"}]
    links = [[d["id"], "v1"] for d in devs if d["type"] == "compressor"] + [["v1", "hdr"], ["hdr", "ws"]]
    return {"version": LAYOUT_VERSION, "station": code, "generated": True, "devices": devs, "links": links}


def resolve_layout(raw: dict, db_devices: list[dict], point_status: dict[str, str]) -> dict:
    """合并数据库里的设备信息（名称、型号、额定参数），校验测点映射，补齐告警关联。

    db_devices: [{code, name, kind, model, rated, measures}]；point_status: "device:key" → pending / active。
    返回给前端的 layout（静态，前端只加载一次）。
    """
    db = {d["code"]: d for d in db_devices}
    ids = set()
    out_devs = []
    for d in raw.get("devices", []):
        if d.get("type") not in TYPES:
            raise ValueError(f"unknown twin device type {d.get('type')!r}")
        if d["id"] in ids:
            raise ValueError(f"duplicate twin device id {d['id']!r}")
        ids.add(d["id"])
        dev = dict(d)
        src = db.get(d.get("device") or "")
        if src:
            dev.setdefault("name", src["name"])
            dev.setdefault("model", src.get("model"))
            rated = src.get("rated") or {}
            if d["type"] == "compressor":
                dev["drive"] = d.get("drive") or rated.get("drive", "fixed")
                for k in ("rated_kw", "fad_m3min", "load_mpa", "unload_mpa", "target_mpa"):
                    if k in rated and k not in dev:
                        dev[k] = rated[k]
        dev.setdefault("name", d["id"])
        if d["type"] == "compressor":
            dev.setdefault("drive", "fixed")
            dev["drive_name"] = DRIVES.get(dev["drive"], dev["drive"])
        pts = {}
        for key, ref in (d.get("points") or {}).items():
            pts[key] = {"point": ref, "status": point_status.get(ref, "missing")}
        dev["points"] = pts
        dev["has_points"] = bool(pts)
        # 告警关联：设备本身 + 测点所在设备（电表 / 采集模块）；压力规则按测点 key 关联
        subj = {d.get("device") or d["id"]} | {p.split(":", 1)[0] for p in (d.get("points") or {}).values()}
        dev["alarm_subjects"] = sorted(set(d.get("alarm_subjects") or []) | subj)
        rules = set(d.get("alarm_rules") or [])
        refs = list((d.get("points") or {}).values())
        if any(r.endswith(":p_tank") for r in refs):
            rules.add("band_wide")
        if any(r.endswith(":p_outlet") for r in refs):
            rules.add("pressure_low")
        dev["alarm_rules"] = sorted(rules)
        out_devs.append(dev)
    for a, b in raw.get("links", []):
        if a not in ids or b not in ids:
            raise ValueError(f"twin link {a}->{b} refers to unknown device")
    return {**{k: v for k, v in raw.items() if k != "devices"}, "version": raw.get("version", LAYOUT_VERSION),
            "devices": out_devs, "links": raw.get("links", [])}


# ---------------------------------------------------------------- 状态映射
def compressor_state(drive: str, rated_kw: float, p_kw: float | None, quality: str | None, age_s: float | None,
                     *, pending: bool = False, gateway_online: bool | None = True, fault: bool | None = None,
                     stale_s: float = STALE_S) -> dict:
    """空压机状态。返回 {state, label, reason?, load_pct?, delivering, running, basis}。

    - delivering：该机支路是否有气流（只有加载 / 运行时为 True；卸载时进气阀关闭，支路无气流）
    - running：主电机是否在转（加载、卸载、运行）；三维里风扇转动只作「运行」示意，不代表转速
    """
    drive = drive if drive in DRIVES else "fixed"
    base = {"delivering": False, "running": False, "load_pct": None}

    def res(state, **kw):
        return {**base, "state": state, "label": STATE_LABEL[state], **kw}

    if pending:
        return res("OFFLINE", reason="pending", label="离线（未接入）", basis="电表测点尚未接入")
    if gateway_online is False:
        return res("OFFLINE", reason="gateway", basis="网关离线")
    if age_s is None or age_s > stale_s:
        return res("OFFLINE", reason="timeout", basis=f"电表超过 {stale_s:g} s 无数据")
    if quality != "GOOD" or p_kw is None or not rated_kw:
        return res("UNKNOWN", basis="电表数据质量不是 GOOD，判不出状态")
    if fault:   # 一期没有故障信号；接入后才可能走到这里
        return res("FAULT", basis="故障信号")
    ratio = max(0.0, p_kw / rated_kw)
    if ratio < STOP_RATIO:
        return res("STOP", basis=f"功率 < {STOP_RATIO:.0%} 额定")
    if drive == "vsd":
        return res("RUN", delivering=True, running=True, load_pct=round(min(ratio, 1.2) * 100, 1),
                   basis="变频机：负载按功率 / 额定功率显示，不代表实际转速或流量")
    if drive == "start_stop":
        return res("RUN", delivering=True, running=True, basis=f"启停机：功率 ≥ {STOP_RATIO:.0%} 额定为运行")
    if ratio >= LOAD_RATIO:
        return res("LOAD", delivering=True, running=True, basis=f"功率 ≥ {LOAD_RATIO:.0%} 额定为加载")
    return res("UNLOAD", running=True, basis=f"功率在 {STOP_RATIO:.0%}–{LOAD_RATIO:.0%} 额定为卸载（主机转速不变，进气阀关闭）")


def tank_band(p_mpa: float | None, band: dict | None) -> str:
    """储气罐压力带：LOW（< 下限，红）/ NORMAL / HIGH（> 上限，警示）/ UNKNOWN（无有效数据或没配压力带）。
    到加载 / 卸载设定线是正常循环，不变色。"""
    if p_mpa is None:
        return "UNKNOWN"
    if not band:
        return "MEASURED"   # 没配压力带：只显示读数，不着色
    lo, hi = band.get("low_mpa"), band.get("high_mpa")
    if lo is not None and p_mpa < lo:
        return "LOW"
    if hi is not None and p_mpa > hi:
        return "HIGH"
    return "NORMAL"


def flow_estimate(c: dict, st: dict) -> dict | None:
    """单机产气量估算（无流量计）：定频机加载时 = 标定 FAD × [0.9, 1.0]；卸载 / 停机 = 0；变频机不可估。"""
    fad = c.get("fad_m3min")
    if not fad:
        return None
    if c.get("drive") == "vsd":
        if st["state"] != "RUN":
            return {"value": 0.0, "range": [0.0, 0.0], "note": "停机"} if st["state"] == "STOP" else None
        return {"value": None, "range": None, "note": "变频机：没有性能曲线或流量计，不可估"}
    if st["state"] in ("LOAD", "RUN"):
        return {"value": round(fad, 2), "range": [round(fad * 0.9, 2), round(fad, 2)],
                "note": "按标定 FAD，未做排气压力 / 磨损修正"}
    if st["state"] in ("UNLOAD", "STOP"):
        return {"value": 0.0, "range": [0.0, 0.0], "note": "卸载 / 停机不产气"}
    return None


def _val(key, label, value, unit, kind, *, quality=None, age_s=None, point=None, dp=3, **extra):
    v = {"key": key, "label": label, "value": value if isinstance(value, str) else _r(value, dp), "unit": unit,
         "kind": kind, "quality": quality, "age_s": _r(age_s, 1), "point": point}
    v.update({k: x for k, x in extra.items() if x is not None})
    return v


def device_alarms(dev: dict, alarms: list[dict]) -> list[dict]:
    """当前未恢复的告警里和这台设备相关的（按 subject 或规则），严重的排前面。"""
    out = [a for a in alarms if a.get("active") and (
        (a.get("subject") and a["subject"] in dev.get("alarm_subjects", [])) or
        (not a.get("subject") and a.get("rule") in dev.get("alarm_rules", [])))]
    return sorted(out, key=lambda a: -SEV_RANK.get(a.get("severity"), 0))


def build_live(layout: dict, latest: dict[str, tuple], *, gateway_online: bool | None, gateway_age_s: float | None,
               diag_1h: dict | None, alarms: list[dict], stale_s: float = STALE_S) -> dict:
    """动态部分。latest: "device:key" → (value, quality, age_s, status)；status = pending / active。"""
    mdiag = {m["id"]: m for m in (diag_1h or {}).get("machines", [])}
    devices: dict[str, dict] = {}
    total_kw, n_kw, supply, supply_ok, flows = 0.0, 0, 0.0, True, []
    states = []

    def pt(dev, key):
        p = dev["points"].get(key)
        if not p:
            return None, None, None, None, None
        v = latest.get(p["point"])
        if v is None:
            return p["point"], None, None, None, p["status"]
        return p["point"], v[0], v[1], v[2], v[3] if len(v) > 3 else p["status"]

    def mval(dev, key, label, unit, dp=3):
        ref, value, q, age, status = pt(dev, key)
        if ref is None:
            return None
        fresh = age is not None and age <= stale_s
        return _val(key, label, value if fresh else None, unit, "measured", point=ref, dp=dp,
                    quality=q if fresh else ("PENDING" if status == "pending" else "STALE"), age_s=age)

    for dev in layout["devices"]:
        t, alist = dev["type"], device_alarms(dev, alarms)
        d = {"values": [], "alarm": None}
        if alist:
            a = alist[0]
            d["alarm"] = {"severity": a["severity"], "title": a["title"], "desc": a.get("desc"), "count": len(alist)}
            d["alarms"] = [{"id": x.get("id"), "severity": x["severity"], "title": x["title"], "desc": x.get("desc"),
                            "time": x.get("time"), "acked": x.get("acked")} for x in alist]
        if t == "compressor":
            ref, p, q, age, status = pt(dev, "p_kw")
            st = compressor_state(dev.get("drive", "fixed"), float(dev.get("rated_kw") or 0), p, q, age,
                                  pending=status == "pending", gateway_online=gateway_online, stale_s=stale_s)
            d.update(st)
            if ref:
                d["values"].append(mval(dev, "p_kw", "有功功率", "kW", 2))
            if st["state"] in ("LOAD", "UNLOAD", "RUN", "STOP"):
                total_kw += p
                n_kw += 1
            if st["load_pct"] is not None:
                d["values"].append(_val("load_pct", "负载（功率 / 额定）", st["load_pct"], "%", "estimated", dp=1,
                                        basis="按功率比例，不代表转速或流量"))
            fe = flow_estimate(dev, st)
            if fe is not None:
                d["values"].append(_val("flow_est", "产气量", fe["value"], "m³/min", "estimated", dp=2,
                                        range=fe["range"], basis=fe["note"]))
                if fe["value"] is None:
                    supply_ok = False
                else:
                    supply += fe["value"]
            elif st["state"] not in ("STOP",):
                supply_ok = False
            d["values"].append(_val("airflow", "支路气流", "通" if st["delivering"] else "断", None, "illustrative",
                                    basis="由运行状态推断（卸载 / 停机时支路无气流），不是流量测量"))
            md = mdiag.get(dev.get("device") or dev["id"])
            if md:
                d["diag"] = {"load_rate_pct": md.get("load_unload_pct"), "load_total_pct": md.get("load_total_pct"),
                             "cycles_per_h": md.get("cycles_per_h"), "kwh": md.get("kwh"),
                             "unload_kwh": md.get("unload_kwh"), "sp": md.get("sp"), "sp_note": md.get("sp_note"),
                             "coverage_pct": md.get("coverage_pct")}
            states.append(st["state"])
            if st["delivering"]:
                flows.append(dev["id"])
        elif t in ("tank", "header"):
            v = mval(dev, "p", "压力", "MPa(G)", 3)
            if v is None:
                d.update(state="NO_POINT", label=STATE_LABEL["NO_POINT"])
            else:
                d["values"].append(v)
                good = v["value"] if v["quality"] == "GOOD" else None
                if v["quality"] in ("STALE", "PENDING"):
                    s, label = "OFFLINE", "离线（未接入）" if v["quality"] == "PENDING" else "离线"
                elif good is None:
                    s, label = "UNKNOWN", STATE_LABEL["UNKNOWN"]
                elif t == "tank":
                    s = tank_band(good, dev.get("band"))
                    label = STATE_LABEL.get(s, s)
                else:
                    s, label = "MEASURED", "实测"
                d.update(state=s, label=label)
            if t == "header":
                d["_needs_supply"] = True
        elif t == "sensor":
            for key, meta in (dev.get("values_meta") or {}).items():
                v = mval(dev, key, meta.get("label", key), meta.get("unit"), meta.get("dp", 1))
                if v:
                    d["values"].append(v)
            ok = any(v["value"] is not None for v in d["values"])
            d.update(state="MEASURED" if ok else "OFFLINE", label="实测" if ok else "离线")
        else:   # filter / dryer / controller / workshop：一期没有测点
            d.update(state="NO_POINT" if t != "workshop" else "NONE",
                     label=STATE_LABEL["NO_POINT"] if t != "workshop" else "")
        devices[dev["id"]] = d

    supply_v = round(supply, 2) if supply_ok and states else None
    for dev_id, d in devices.items():
        if d.pop("_needs_supply", False) and states:
            d["values"].append(_val("flow_est", "供气量（各机估算之和）", supply_v, "m³/min", "estimated", dp=2,
                                    range=None if supply_v is None else [round(supply_v * 0.9, 2), supply_v],
                                    basis="无流量计：加载机组标定 FAD 之和" if supply_v is not None
                                    else "含运行中的变频机或状态未知的机组，不可估"))
    for d in devices.values():
        d["values"] = [v for v in d["values"] if v is not None]
    worst = max((SEV_RANK.get(a["severity"], 0) for a in alarms if a.get("active")), default=0)
    return {
        "gateway": {"online": gateway_online, "age_s": _r(gateway_age_s, 1)},
        "summary": {
            "total_kw": _val("total_kw", "总功率", total_kw if n_kw else None, "kW", "measured", dp=2),
            "supply_est": _val("supply_est", "供气量", supply_v, "m³/min", "estimated", dp=2),
            "running": sum(1 for s in states if s in ("LOAD", "UNLOAD", "RUN")),
            "delivering": len(flows), "compressors": len(states),
            "alarms_active": sum(1 for a in alarms if a.get("active")),
            "worst_severity": next((k for k, v in SEV_RANK.items() if v == worst), None),
        },
        "devices": devices,
    }
