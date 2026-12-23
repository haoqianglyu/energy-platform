"""平台取数工具（只读）：list_sites / get_site_overview / get_realtime / get_history / get_alarms。

原则：结果尽量精简（模型上下文有限），字段名短、带单位；数据质量（正常 / 超时 / 断线）一并给出，让模型别把断线当 0。
"""
from __future__ import annotations

from .base import Tool, ToolError
from .platform_api import PlatformAPI
from . import timeutil as tu

SITE_PROP = {"type": "string", "minLength": 3, "maxLength": 64,
             "description": "站点 code，例如 st-lab-01（实验台空压站）；不确定时先调 list_sites"}
POINT_ID = {"type": "string", "pattern": r"^[A-Za-z0-9_.\-]+:[A-Za-z0-9_.\-]+$",
            "description": "测点 id，格式 '设备code:测点key'，例如 meter-c1:p_total、ai8-lab:p_tank；"
                           "站级虚拟点 site:p_total（全站总功率）、site:p_tank、site:p_outlet"}
Q_TEXT = {"ok": "正常", "stale": "超时", "offline": "断线", "pending": "未接入"}
BUCKETS = {"auto": None, "1min": 60, "5min": 300, "15min": 900, "1h": 3600}


def _num(v, nd=4):
    return None if v is None else round(float(v), nd)


def _pick(d: dict, *keys):
    return {k: d[k] for k in keys if k in d and d[k] is not None}


START_STOP_NOTE = ("启停式机组：平台的 cycles（加卸载次数）和加载率（运行时内加载占比，启停机恒约 100%）是加卸载机口径，"
                   "对启停机没有意义，已从本结果隐藏；启停次数、运行时长、占空比请调用 analyze_compressor_runs，以它为准。"
                   "这里的 duty_pct = 运行时间占总时间的比例")


def sanitize_start_stop(out: dict, ss_ids: set[str]) -> dict:
    """对启停式机组去掉加卸载口径的字段（cycles / 加载率），run_pct 改名 duty_pct，避免和 analyze_compressor_runs 打架。"""
    if not ss_ids:
        return out
    for m in out.get("machines") or []:
        if m.get("id") in ss_ids:
            for k in ("load_rate_1h_pct", "cycles_1h", "role"):    # role 按加载率推断，停机时显示「备用」，误导
                m.pop(k, None)
    all_ss = all(m.get("id") in ss_ids for m in out.get("machines") or [{}])
    if all_ss:
        (out.get("today") or {}).pop("load_rate_pct", None)
        # 平台浪费估算按加卸载机口径（空载、压力带收窄到 0.05 MPa），对启停机不适用；节能量用 estimate_saving
        out.pop("waste_per_year", None)
    for win in ("1h", "today"):
        w = (out.get("diag") or {}).get(win)
        if not w:
            continue
        if all_ss:
            w.pop("cycles", None)
            w.pop("load_rate_pct", None)
            (w.get("pressure_mpa") or {}).pop("band_mpa", None)   # 启停机的 p5–p95 就是压力开关压差，不是「带宽过宽」
        for m in w.get("machines") or []:
            if m.get("id") in ss_ids:
                for k in ("cycles", "starts", "load_unload_pct"):
                    m.pop(k, None)
                if "run_pct" in m:
                    m["duty_pct"] = m.pop("run_pct")
    if out.get("diag"):
        out["diag"]["note"] = "平台诊断（每 60 s 算一次）。" + START_STOP_NOTE
    out["start_stop_note"] = START_STOP_NOTE
    return out


def build(api: PlatformAPI, sites: dict | None = None, num=None) -> list[Tool]:
    """num(值, 单位)：总览里拼成字符串的读数先过它（问答用来取位数）；不给就写原值。"""
    sites = sites or {}
    # ------------------------------------------------------------------ list_sites
    def list_sites():
        d = api.get("/api/stations")
        return {"sites": [{"code": s["code"], "name": s["name"], "path": " / ".join(s.get("path") or []),
                           "status": {"active": "已接入", "pending": "未接入"}.get(s["status"], s["status"]),
                           "online": s.get("online"), "simulated": s.get("simulated")} for s in d.get("stations", [])],
                "default_site": next((s["code"] for s in d.get("stations", []) if s["id"] == d.get("default_station_id")), None)}

    # ------------------------------------------------------------------ get_site_overview
    def get_site_overview(site: str):
        rt = api.get("/api/realtime", {"station_id": site})
        ov = api.get("/api/overview", {"station_id": site})
        devices = []
        for dv in rt.get("devices", []):
            pts = []
            for p in dv.get("points", []):
                q = Q_TEXT.get(p.get("q"), p.get("q"))
                val = num(p.get("value"), p.get("unit")) if num else p.get("value")
                s = f"{dv['code']}:{p['key']} {p.get('name')} = {val if val is not None else '无'}{(' ' + p['unit']) if p.get('unit') else ''}"
                if q != "正常":
                    s += f"（{q}{('：' + p['reason']) if p.get('reason') else ''}）"
                if p.get("over"):
                    s += f"（越限 {p['over']}）"
                pts.append(s)
            devices.append({"code": dv["code"], "name": dv.get("name"), "type": dv.get("type_name"), "model": dv.get("model"),
                            "status": dv.get("status_text"), **({"gateway": dv["gateway"]} if dv.get("gateway") else {}),
                            **({"measures_machine": dv["machine"]} if dv.get("machine") else {}),
                            "points": pts})
        out = {"site": _pick(rt.get("station") or {}, "code", "name", "simulated"), "time": rt.get("ts"),
               "gateways": rt.get("gateways"), "summary": rt.get("summary"), "process": {k: v for k, v in (rt.get("process") or {}).items() if k != "pressure"},   # pressure 是看板顶上用的（跟工艺图走），这里照旧只给标准测点
               "devices": devices}
        if ov.get("machines"):
            out["machines"] = ov["machines"]
        if ov.get("tank"):
            out["pressure_settings"] = ov["tank"]
        k = ov.get("kpis") or {}
        out["today"] = _pick(k, "energy_today_kwh", "energy_vs_yesterday_pct", "load_rate_pct", "alarms")
        dg = ov.get("diag") or {}
        for win in ("1h", "today"):
            w = dg.get(win)
            if w:
                out.setdefault("diag", {})[win] = {
                    "kwh": w.get("kwh"), "cycles": w.get("cycles"), "load_rate_pct": w.get("load_rate_pct"),
                    "pressure_mpa": _pick(w.get("pressure") or {}, "p5", "p50", "p95", "pmin", "pmax", "band_mpa"),
                    "sp_kw_per_m3min": (w.get("sp") or {}).get("value"),
                    "machines": [_pick(m, "id", "kwh", "cycles", "starts", "run_pct", "load_unload_pct", "sp", "sp_note")
                                 for m in w.get("machines") or []]}
        if dg:
            out.setdefault("diag", {})["note"] = "平台诊断（每 60 s 算一次）：cycles = 加卸载次数（启停机 = 1 s 原始数据的启动次数，同启停分析）；比功率无流量计时为估算"
        wa = ov.get("waste")
        if wa and wa.get("items"):
            out["waste_per_year"] = {"items": [{"name": i["name"], "method": i.get("method"), "kwh_wan": i.get("kwh_wan"),
                                                "cny_wan": i.get("cny_wan")} for i in wa["items"]],
                                     "notes": (wa.get("assumptions") or {}).get("notes")}
        sc = ov.get("scene")
        if sc:
            out["scene_kpis"] = [_pick(x, "label", "value", "unit", "sub", "basis") for x in sc.get("kpis") or []]
            if sc.get("notice"):
                out["notice"] = sc["notice"]
        sc_cfg = sites.get(site) or {}
        ss_ids = {m.get("id") for m in ov.get("machines") or [] if m.get("drive") == "启停式"}
        if sc_cfg.get("kind") == "start_stop_compressor" and sc_cfg.get("compressor"):
            ss_ids.add(sc_cfg["compressor"])
        sanitize_start_stop(out, ss_ids)
        if sc_cfg.get("site_notes"):
            out["site_notes"] = sc_cfg["site_notes"]
        return out

    # ------------------------------------------------------------------ get_realtime
    def get_realtime(site: str, points: list[str] | None = None):
        rt = api.get("/api/realtime", {"station_id": site})
        rows, index = [], {}
        for dv in rt.get("devices", []):
            for p in dv.get("points", []):
                pid = f"{dv['code']}:{p['key']}"
                index[pid] = index.get(p["key"]) or pid
                index.setdefault(p["key"], pid)   # 只给 key 时取第一个同名测点
                rows.append({"id": pid, "name": p.get("name"), "value": p.get("value"), "unit": p.get("unit"),
                             "time": p.get("time"), "quality": Q_TEXT.get(p.get("q"), p.get("q")),
                             **({"reason": p["reason"]} if p.get("reason") else {}),
                             **({"over_limit": p["over"], "limit": p.get("limit")} if p.get("over") else {})})
        proc = rt.get("process") or {}
        site_virtual = {"site:p_total": ("全站总功率", proc.get("total_kw"), "kW"), "site:p_tank": ("储气罐压力", proc.get("p_tank"), "MPa"),
                        "site:p_outlet": ("出口压力", proc.get("p_outlet"), "MPa")}
        if points:
            by_id = {r["id"]: r for r in rows}
            picked, missing = [], []
            for w in points:
                if w in site_virtual:
                    n, v, u = site_virtual[w]
                    picked.append({"id": w, "name": n, "value": v, "unit": u, "time": rt.get("ts")})
                elif w in by_id:
                    picked.append(by_id[w])
                else:
                    missing.append(w)
            rows = picked
        else:
            missing = []
        out = {"site": site, "time": rt.get("ts"), "gateways": rt.get("gateways"), "points": rows}
        if missing:
            out["not_found"] = missing
            out["available"] = sorted(r for r in index if ":" in r)
        return out

    # ------------------------------------------------------------------ get_history
    def get_history(site: str, points: list[str], hours=None, start=None, end=None, bucket: str = "auto",
                    max_rows: int = 48):
        t0, t1 = tu.resolve(hours, start, end, max_days=30)
        params = {"station_id": site, "points": ",".join(points), "start": tu.ms(t0), "end": tu.ms(t1)}
        if BUCKETS.get(bucket):
            params["bucket"] = BUCKETS[bucket]
        d = api.get("/api/history", params)
        out = {"site": site, "start": d.get("start"), "end": d.get("end"),
               "platform_bucket": d.get("bucket_label"), "series": []}
        span_s = (t1 - t0).total_seconds()
        with_date = span_s > 86400
        for s in d.get("series", []):
            if s.get("missing"):
                out["series"].append({"id": s["id"], "error": "测点不存在（用 get_site_overview 查测点 id）"})
                continue
            rows = [r for r in s.get("data", []) if r[1] is not None]
            # 客户端再聚合到 ≤ max_rows 行：每组取 均值 / 最小 / 最大
            g = max(1, -(-len(rows) // max_rows))
            agg = []
            for i in range(0, len(rows), g):
                chunk = rows[i:i + g]
                avgs = [r[1] for r in chunk]
                mins = [r[2] if r[2] is not None else r[1] for r in chunk]
                maxs = [r[3] if r[3] is not None else r[1] for r in chunk]
                agg.append([tu.fmt_ms(chunk[0][0], with_date=with_date), _num(sum(avgs) / len(avgs)), _num(min(mins)),
                            _num(max(maxs))])
            gaps = s.get("gaps") or []
            gap_min = sum((g2[1] - g2[0]) for g2 in gaps if isinstance(g2, (list, tuple)) and len(g2) >= 2) / 60000
            out["series"].append({
                "id": s["id"], "name": s.get("name"), "unit": s.get("unit"), "stats": s.get("stats"),
                "row_step_min": round(span_s / 60 / max(1, len(agg)), 1) if agg else None,
                "rows_format": "[开始时间, 均值, 最小, 最大]", "rows": agg,
                "missing_data_min": round(gap_min, 1), "n_gaps": len(gaps)})
        return out

    # ------------------------------------------------------------------ get_alarms
    def get_alarms(site: str, status: str = "all", hours: float | None = None, severity: list[str] | None = None,
                   limit: int = 30, start: str | None = None, end: str | None = None):
        t0, t1 = tu.resolve(hours=hours if start is None else None, start=start, end=end, max_days=90)
        params = {"station_id": site, "status": status, "since": tu.ms(t0), "page_size": max(1, min(int(limit), 100))}
        if start is not None:   # 指定时段：与该时段有重叠的告警（开始 ≤ end，且结束 ≥ start 或仍未恢复）
            params["until"] = tu.ms(t1)
        if severity:
            params["severity"] = ",".join(severity)
        d = api.get("/api/alarms", params)
        sev = {"critical": "严重", "warning": "警告", "info": "提示"}
        items, by_rule, labels = [], {}, {}
        for a in d.get("items", []):
            # 统计、日报都按名字归类：两条规则显示成同一个名字时，后一条带上编号；带了编号还撞上别的规则名，就再带一次
            code, name = a.get("rule"), a.get("rule_name")
            if code not in labels:
                while name in labels.values():
                    name = f"{name} #{str(code).removeprefix('ur_')}"
                labels[code] = name
            items.append({"title": a.get("title"), "rule": labels[code], "rule_id": a.get("rule"), "severity": sev.get(a.get("severity"), a.get("severity")),
                          "site": a.get("station_name"), "subject": a.get("subject"),
                          "start": a.get("started_at"), "end": a.get("ended_at"),
                          "active": a.get("active"), "duration_s": a.get("duration_s"), "desc": a.get("desc"),
                          "trigger_rule": a.get("rule_text"), "acked": a.get("acked")})
            b = by_rule.setdefault(labels[code], {"count": 0, "total_duration_s": 0})
            b["count"] += 1
            b["total_duration_s"] += a.get("duration_s") or 0
        return {"site": site, "since": tu.fmt(t0), **({"until": tu.fmt(t1)} if start is not None else {}),
                "status_filter": status, "total": d.get("total"),
                "returned": len(items), "counts": d.get("counts"), "by_rule": by_rule, "items": items}

    obj = lambda props, req=(): {"type": "object", "properties": props, "required": list(req), "additionalProperties": False}  # noqa: E731
    return [
        Tool("list_sites", "列出当前账号能看到的所有站点（code、名称、所属工厂、是否在线、是否模拟数据）。不知道站点 code 时先调用。",
             obj({}), list_sites),
        Tool("get_site_overview",
             "某站点总览：网关在线、每台设备及其全部测点的最新值和数据质量（测点 id 格式 设备:key，可直接用于 get_realtime / get_history）、"
             "空压机状态（STOP/LOAD/UNLOAD）和今日运行小时、压力设定（启停 / 加卸载压力）、今日电量、平台诊断（近 1 h / 今日的加卸载次数、"
             "加载率、压力分布、比功率估算；启停式机组不给次数 / 加载率，用 analyze_compressor_runs）、平台每年浪费估算、今日告警计数。回答「现在状态如何」类问题先调这个。",
             obj({"site": SITE_PROP}, ["site"]), get_site_overview),
        Tool("get_realtime", "取指定测点的最新值（含时间、数据质量、是否越限）。points 不填返回本站全部测点。",
             obj({"site": SITE_PROP, "points": {"type": "array", "items": POINT_ID, "minItems": 1, "maxItems": 20,
                                                "description": "测点 id 列表"}}, ["site"]), get_realtime),
        Tool("get_history",
             "取测点历史曲线（1–4 个测点），返回统计（最小 / 均值 / 最大 / 样本数；功率测点另给区间电量 kwh）和按时间聚合后的行"
             "[开始时间, 均值, 最小, 最大]，以及缺数时长。平台按跨度自动选原始粒度：≤2 h 原始 1 s，≤2 天 1 分钟，更长 15 分钟 / 1 小时。"
             "时间用 hours 或 start/end（北京时间）。只需要统计值时把 max_rows 设小。",
             obj({"site": SITE_PROP,
                  "points": {"type": "array", "items": POINT_ID, "minItems": 1, "maxItems": 4, "description": "测点 id 列表"},
                  **tu.TIME_PROPS,
                  "bucket": {"type": "string", "enum": list(BUCKETS),
                             "description": "平台聚合粒度下限：auto（默认）/1min/5min/15min/1h；只会变粗不会变细"},
                  "max_rows": {"type": "integer", "minimum": 1, "maximum": 120,
                               "description": "返回的最多行数（客户端再聚合），默认 48"}},
                 ["site", "points"]), get_history),
        Tool("get_alarms",
             "查告警：每条含标题、类型、级别、对象（subject：设备位号或 位号:测点，网关类告警是网关编号，空 = 站级告警、没有具体设备）、"
             "开始 / 恢复时间、持续时长、"
             "描述（触发时的数值）、触发规则（即告警原因的判定条件）；"
             "另给按类型汇总的条数和总时长。site 可填 all 表示所有可见站。",
             obj({"site": {**SITE_PROP, "description": SITE_PROP["description"] + "；或 all = 全部可见站"},
                  "status": {"type": "string", "enum": ["active", "history", "all", "unacked"],
                             "description": "active = 进行中的告警，加上未确认的一次性事件（网关来源 IP 变化：已结束、active 为 false）；"
                                            "history = 其余（已恢复的，不含未确认的一次性事件）；all = 全部（默认）；unacked = 未确认"},
                  "hours": {"type": "number", "minimum": 0.1, "maximum": 2160, "description": "往前看多少小时，默认 24；与 start/end 二选一"},
                  "start": tu.TIME_PROPS["start"], "end": tu.TIME_PROPS["end"],
                  "severity": {"type": "array", "items": {"type": "string", "enum": ["critical", "warning", "info"]},
                               "description": "级别过滤：critical 严重 / warning 警告 / info 提示；不填 = 全部"},
                  "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "最多返回条数，默认 30"}},
                 ["site"]), get_alarms),
    ]


def require_site(api_sites: dict, site: str) -> dict:
    if site not in api_sites:
        raise ToolError(f"站点 {site} 未配置计算参数（目前只支持：{', '.join(api_sites) or '无'}）；可以用 get_history 自己看数据")
    return api_sites[site]
