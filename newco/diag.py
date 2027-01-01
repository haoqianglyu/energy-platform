"""诊断公式（方案第 5、6 节）。这里只放纯函数：输入是数据库聚合好的数，输出指标 / 浪费估算 / 告警条件。
取数和调度在 newco/diag_task.py。所有结果都是「估算」（无流量计），附覆盖率和区间。

单位约定：时间 s，电量 kWh，功率 kW，流量 m³/min（自由空气），压力 MPa（表压）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

WAN = 1e4


@dataclass
class MachineAgg:
    """一台机在一个统计窗口内的聚合（来自 1 s 样本：每个 GOOD 样本按 sample_s 计）。"""
    code: str
    fad_m3min: float               # 标定加载流量 Q_load（铭牌 FAD）
    drive: str = "fixed"           # fixed / vsd
    good_s: float = 0
    load_s: float = 0
    unload_s: float = 0
    stop_s: float = 0
    kwh: float = 0                 # 只计这台机的电表
    unload_kwh: float = 0
    cycles: int = 0                # 加载 → 卸载 次数
    starts: int = 0                # 停机 → 运行（加载或卸载）次数；启停机看这个（只在原始数据窗口里算，小时聚合不存）


@dataclass
class PressureAgg:
    good_s: float = 0
    p5: float | None = None
    p50: float | None = None
    p95: float | None = None
    pmin: float | None = None
    pmax: float | None = None
    pavg: float | None = None


@dataclass
class LeakSlot:
    """无用气时段内的一个时间槽：各机加载秒数 + 有效覆盖率。"""
    start: str
    window_s: float
    coverage: float                        # 所有机都有有效数据的比例（取各机最小）
    load_s: dict[str, float] = field(default_factory=dict)
    pavg: float | None = None


def durations(ts: list[float], t_end: float, cap_s: float) -> list[float]:
    """每个样本代表的时长 = 到下一个样本的间隔（最后一个到 t_end），上限 cap_s（断数不外推）。

    审查 E11：以前「1 个样本 = sample_s 秒」，真机 5 s / 60 s 周期时时长、电量、覆盖率全错；改为按相邻时间差有界积分。"""
    out = []
    for i, t in enumerate(ts):
        nxt = ts[i + 1] if i + 1 < len(ts) else t_end
        out.append(max(0.0, min(nxt - t, cap_s)))
    return out


def gap_cap_s(expected_interval_s: float | None) -> float:
    """一个样本最多代表多久：max(15 s, 3 × 预期周期)（和测点离线判定同一阈值）。"""
    return max(15.0, 3.0 * float(expected_interval_s or 1))


def r(v, nd=2):
    return None if v is None else round(v, nd)


# ---------------- 单项公式 ----------------
def load_rate(load_s: float, unload_s: float, total_s: float) -> dict:
    """加载/卸载机：t_load / (t_load + t_unload)，另给 t_load / 总时间（%）。"""
    lu = load_s + unload_s
    return {"load_unload_pct": None if lu <= 0 else load_s / lu * 100,
            "load_total_pct": None if total_s <= 0 else load_s / total_s * 100}


def produced_m3(fad_m3min: float, load_s: float) -> float:
    """产气体积 V = Q_load_标定 × t_load(min)。"""
    return fad_m3min * load_s / 60


def specific_power(kwh: float, volume_m3: float) -> float | None:
    """SP = 60 × E_T(kWh) / V(m³)，单位 kW/(m³/min)。"""
    return None if volume_m3 <= 0 else 60 * kwh / volume_m3


def cycles_per_h(cycles: int, good_s: float) -> float | None:
    return None if good_s <= 0 else cycles * 3600 / good_s


def band(p: PressureAgg) -> float | None:
    """压力带宽 = P95 − P5。"""
    return None if p.p95 is None or p.p5 is None else p.p95 - p.p5


def annualize(value: float, covered_s: float, hours_per_year: float) -> float | None:
    """按有效数据时长外推到全年：value / 有效小时 × 年运行小时。"""
    return None if covered_s <= 0 else value / (covered_s / 3600) * hours_per_year


def leak_no_demand(slots: list[LeakSlot], fad: dict[str, float], min_coverage: float) -> dict | None:
    """泄漏 B：无用气时段法。加载/卸载机 Q_leak ≈ Q_load × t_load / (t_load + t_unload)。

    多台机时按槽算 Σ(Q_load_i × t_load_i) / T_槽；方案写明多机并联不适用，所以只用「只有一台机在加载」的槽。
    取产气率最低的有效槽：残余用气只会让结果偏大，最低槽最接近纯泄漏。
    """
    ok = []
    for s in slots:
        loading = [k for k, v in s.load_s.items() if v > 0]
        if s.coverage < min_coverage or len(loading) > 1 or s.window_s <= 0:
            continue
        # 槽是按当时的机器清单缓存的（diag_task.SlotCache，跨到第二天）：机器被移出项目后 fad 里就没有它了。
        # 它在这个槽里加载过 → 这个槽算不了，不用；没加载 → 不影响产气量，忽略它
        if any(k not in fad for k in loading):
            continue
        q = sum(fad[k] * v for k, v in s.load_s.items() if k in fad) / s.window_s
        ok.append((q, s))
    if not ok:
        return None
    q, s = min(ok, key=lambda x: x[0])
    return {"q_leak_m3min": q, "slot_start": s.start, "slot_min": s.window_s / 60, "slots_valid": len(ok),
            "slots_total": len(slots), "p_avg_mpa": s.pavg}


def band_saving_fraction(band_mpa: float | None, target_mpa: float, per_0_1: tuple[float, float],
                         mean_drop_ratio: float) -> tuple[float, float] | None:
    """压力带过宽：带宽收窄到 target，平均排气压力降 (band − target) × mean_drop_ratio，每 0.1 MPa 节能 6–8%。"""
    if band_mpa is None:
        return None
    drop = max(0.0, band_mpa - target_mpa) * mean_drop_ratio
    return (drop / 0.1 * per_0_1[0], drop / 0.1 * per_0_1[1])


def _rng(point: float, u: float) -> list[float]:
    return [point * (1 - u), point * (1 + u)]


def _item(key, name, method, kwh_range, price, extra=None):
    kwh_range = [max(0.0, x) for x in kwh_range]
    out = {"key": key, "name": name, "method": method,
           "kwh_wan": [round(x / WAN, 2) for x in kwh_range],
           "cny_wan": [round(x * price / WAN, 2) for x in kwh_range]}
    if extra:
        out.update(extra)
    return out


# ---------------- 窗口指标 ----------------
def window_metrics(machines: list[MachineAgg], p: PressureAgg, window_s: float, outlet_mpa: float | None) -> dict:
    """近 1 h / 今日 指标：加载率、空载电耗、比功率（估算）、压力带宽、加卸载频次。"""
    per = []
    kwh = unload_kwh = vol = vol_kwh = 0.0
    sp_excluded = []
    for m in machines:
        lr = load_rate(m.load_s, m.unload_s, m.good_s)
        v = produced_m3(m.fad_m3min, m.load_s)
        sp_ok = m.drive not in ("vsd", "start_stop")   # 启停式小机比功率没有对标意义（审查 E2），看启停机诊断
        per.append({"id": m.code, "coverage_pct": r(m.good_s / window_s * 100 if window_s else None, 1),
                    "load_unload_pct": r(lr["load_unload_pct"], 1), "load_total_pct": r(lr["load_total_pct"], 1),
                    "kwh": r(m.kwh, 2), "unload_kwh": r(m.unload_kwh, 2),
                    "sp": r(specific_power(m.kwh, v), 2) if sp_ok else None,
                    "sp_note": None if sp_ok else ("变频机不能用二态加载率估算，不可估" if m.drive == "vsd" else "启停式小机不计比功率"),
                    "cycles": m.cycles, "cycles_per_h": r(cycles_per_h(m.cycles, m.good_s), 1),
                    "run_pct": r((m.load_s + m.unload_s) / m.good_s * 100 if m.good_s > 0 else None, 1),
                    "starts": m.starts, "starts_per_h": r(cycles_per_h(m.starts, m.good_s), 1)})
        kwh += m.kwh
        unload_kwh += m.unload_kwh
        if sp_ok:
            vol += v
            vol_kwh += m.kwh
        else:
            sp_excluded.append(m.code)
    running = [x for x in per if x["load_unload_pct"] is not None]
    cover = min((m.good_s for m in machines), default=0) / window_s * 100 if window_s else 0
    b = band(p)
    return {
        "window_s": round(window_s),
        "coverage_pct": r(cover, 1),
        "load_rate_pct": r(sum(x["load_unload_pct"] for x in running) / len(running), 1) if running else None,
        "load_rate_note": "运行机组 t_load/(t_load+t_unload) 的平均；各机另给 t_load/总时间",
        "kwh": r(kwh, 2),
        "unload_kwh": r(unload_kwh, 2),
        "unload_share_pct": r(unload_kwh / kwh * 100 if kwh > 0 else None, 1),
        "sp": {"value": r(specific_power(vol_kwh, vol), 2), "estimate": True, "outlet_mpa": r(outlet_mpa, 3),
               "excluded": sp_excluded,
               "note": "无流量计：V = 标定加载流量 × 加载时长，SP = 60·E/V；电量取各机自己的电表"},
        "pressure": {"band_mpa": r(b, 3), "p5": r(p.p5, 3), "p50": r(p.p50, 3), "p95": r(p.p95, 3),
                     "pmin": r(p.pmin, 3), "pmax": r(p.pmax, 3), "coverage_pct": r(p.good_s / window_s * 100 if window_s else None, 1)},
        "cycles": sum(m.cycles for m in machines),
        "cycles_per_h_max": max((x["cycles_per_h"] for x in per if x["cycles_per_h"] is not None), default=None),
        "machines": per,
    }


# ---------------- 每年浪费估算 ----------------
def waste_estimate(machines: list[MachineAgg], p_band_mpa: float | None, window_s: float,
                   leak: dict | None, cfg: dict, days: float, sim_truth_leak: float | None = None) -> dict:
    """首屏：每年浪费电量/金额（区间），拆成空载、泄漏、压力带过宽三项。

    machines：外推窗口（近 N 天）的各机聚合；p_band_mpa：外推窗口内的典型压力带（小时 P95−P5 的加权平均）。
    """
    a, lk, bd = cfg["assumptions"], cfg["leak"], cfg["band"]
    price, hours, u = a["price_cny_per_kwh"], a["hours_per_year"], a["extrapolation_uncertainty"]
    covered = sum(m.good_s for m in machines)
    cover_pct = covered / (window_s * len(machines)) * 100 if window_s and machines else 0
    # 各机按自己的有效时长外推，再求和
    e_year = sum(annualize(m.kwh, m.good_s, hours) or 0 for m in machines)
    unload_year = sum(annualize(m.unload_kwh, m.good_s, hours) or 0 for m in machines)
    items = [_item("unload", "空载电耗", "卸载区间功率积分", _rng(unload_year, u), price)]
    # 泄漏：Q_leak × 加载比功率（只计加载电量 / 产气量，即边际比功率）× 年运行小时
    load_kwh = sum(m.kwh - m.unload_kwh for m in machines if m.drive != "vsd")
    vol = sum(produced_m3(m.fad_m3min, m.load_s) for m in machines if m.drive != "vsd")
    sp_load = specific_power(load_kwh, vol)
    leak_info = None
    if leak and sp_load:
        leak_year = leak["q_leak_m3min"] * sp_load * hours
        avg_flow = vol / (window_s / 60) if window_s else None
        leak_info = {"q_leak_m3min": r(leak["q_leak_m3min"], 3), "sp_load": r(sp_load, 2),
                     "share_of_production_pct": r(leak["q_leak_m3min"] / avg_flow * 100 if avg_flow else None, 1),
                     "slot_start": leak["slot_start"], "slot_min": leak["slot_min"],
                     "slots_valid": leak["slots_valid"], "p_avg_mpa": r(leak.get("p_avg_mpa"), 3)}
        if sim_truth_leak is not None:
            leak_info["sim_truth_m3min"] = r(sim_truth_leak, 3)
            leak_info["error_pct"] = r((leak["q_leak_m3min"] - sim_truth_leak) / sim_truth_leak * 100, 1)
        items.append(_item("leak", "泄漏", lk["method"], _rng(leak_year, lk["uncertainty"]), price,
                           {"detail": leak_info}))
    else:
        items.append(_item("leak", "泄漏", lk["method"] + "（暂无有效时段）", [0, 0], price, {"unavailable": True}))
    frac = band_saving_fraction(p_band_mpa, bd["target_band_mpa"], tuple(bd["saving_per_0_1mpa"]), bd["mean_drop_ratio"])
    if frac:
        lo, hi = e_year * frac[0] * (1 - u), e_year * frac[1] * (1 + u)
        items.append(_item("band", "压力带过宽", "每降 0.1 MPa 约 6–8%", [lo, hi], price,
                           {"detail": {"band_mpa": r(p_band_mpa, 3), "target_band_mpa": bd["target_band_mpa"]}}))
    else:
        items.append(_item("band", "压力带过宽", "每降 0.1 MPa 约 6–8%（无压力数据）", [0, 0], price, {"unavailable": True}))
    lo = sum(i["kwh_wan"][0] for i in items)
    hi = sum(i["kwh_wan"][1] for i in items)
    return {
        "estimate": True,
        "sample_days": round(days, 2),   # 外推用的数据天数；前端不足 7 天时降级显示「样本不足，仅示意」
        "kwh_wan": [round(lo, 2), round(hi, 2)],
        "cny_wan": [round(lo * price, 2), round(hi * price, 2)],
        "items": items,
        "annual_kwh_wan": round(e_year / WAN, 2),
        "assumptions": {
            "price_cny_per_kwh": price, "price_note": a["price_note"], "hours_per_year": hours,
            "extrapolation": f"按近 {days:.1f} 天数据外推" if days >= 1 else f"按已有 {days * 24:.1f} h 数据外推",
            "extrapolation_uncertainty_pct": round(u * 100),
            "coverage_pct": round(cover_pct), "flowmeter": False,
            "notes": ["无流量计：产气量 = 标定加载流量 × 加载时长",
                      f"泄漏取 {lk['no_demand_window']} 无用气时段内最低的 {lk['slot_min']} min 产气率，"
                      f"按加载比功率折算，区间 ±{round(lk['uncertainty'] * 100)}%",
                      f"压力带：收窄到 {bd['target_band_mpa']} MPa、平均压力降 Δ×{bd['mean_drop_ratio']}，"
                      "每 0.1 MPa 约 6–8%（行业经验值）",
                      "三项直接相加，未扣除相互重叠（如降压同时减少泄漏）"],
        },
    }


# ---------------- 启停机（实验台无油机）口径 ----------------
def _segments(samples: list[tuple[float, bool | None]], max_gap_s: float = 3.0) -> list[dict]:
    """[(t, running|None)] 按时间升序 → 连续段 [{run, t0, t1, complete_start, complete_end}]；None / 空洞 > max_gap 断段。"""
    segs: list[dict] = []
    cur = None
    for t, st in samples:
        if st is None:
            if cur:
                cur["open_end"] = True
                segs.append(cur)
            cur = None
            continue
        if cur and (st != cur["run"] or t - cur["t1"] > max_gap_s):
            gap = t - cur["t1"] > max_gap_s
            cur["open_end"] = gap
            segs.append(cur)
            cur = {"run": st, "t0": t, "t1": t, "open_start": gap}
        elif cur is None:
            cur = {"run": st, "t0": t, "t1": t, "open_start": True}
        else:
            cur["t1"] = t
    if cur:
        cur["open_end"] = True
        segs.append(cur)
    return segs


def _p_at(pressure: list[tuple[float, float]], t: float, tol: float = 3.0) -> float | None:
    """t 附近（±tol）最近的有效压力。pressure 按时间升序。"""
    import bisect
    if not pressure:
        return None
    ts = [x[0] for x in pressure]
    i = bisect.bisect_left(ts, t)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(pressure) and abs(pressure[j][0] - t) <= tol:
            if best is None or abs(pressure[j][0] - t) < abs(best[0] - t):
                best = pressure[j]
    return None if best is None else best[1]


def _slope(pts: list[tuple[float, float]]) -> float | None:
    n = len(pts)
    if n < 10:
        return None
    mt = sum(t for t, _ in pts) / n
    mp = sum(v for _, v in pts) / n
    den = sum((t - mt) ** 2 for t, _ in pts)
    return None if den <= 0 else sum((t - mt) * (v - mp) for t, v in pts) / den


def start_stop_metrics(power: list[tuple[float, float | None]], pressure: list[tuple[float, float]], *,
                       rated_kw: float, stop_ratio: float, volume_m3: float, p_atm_mpa: float,
                       fad_assumed_m3min: float | None, window_s: float, sample_s: float = 1.0,
                       hold_min_s: float = 300) -> dict:
    """启停式空压机（无加卸载）近 1 h 指标。power：[(t 秒, kW | None)]（电表，含 24 V 电源常驻负载）；
    pressure：[(t 秒, 罐压 MPa(G))]（只含 GOOD）。

    - 运行 = P ≥ stop_ratio × 额定（电源 10–20 W 低于阈值）；运行率、启停次数、平均充气时间（完整运行段的平均时长）
    - 充气法排气量：每个完整运行段 Q = V × (P_停 − P_启) / P_atm / t；段内同时有用气 / 泄漏会让它偏小 → 取最大的一半的中位数，仍是下限
    - 泄漏（停机保压段压降法）：停机段 ≥ hold_min_s 的压降斜率，Q_leak = V × (−dP/dt) / P_atm；取最平缓的一段
      （段内有用气只会更陡 → 是上限）；按平均压力给出
    - 比功率（估算）= 运行平均功率 / 排气量（优先用充气法，没有就用假设 FAD）
    """
    thr = stop_ratio * rated_kw
    cap = gap_cap_s(sample_s)
    t_end = (power[-1][0] + sample_s) if power else 0.0
    dts = durations([t for t, _ in power], t_end, cap)
    samples = [(t, None if v is None else v >= thr) for t, v in power]
    good = [(t, v, dt) for (t, v), dt in zip(power, dts) if v is not None]
    good_s = sum(dt for _, _, dt in good)
    run_pts = [v for _, v, _ in good if v >= thr]
    run_s = sum(dt for _, v, dt in good if v >= thr)
    kwh = sum(v * dt for _, v, dt in good) / 3600
    segs = _segments(samples, max_gap_s=cap)
    starts = sum(1 for i, s in enumerate(segs) if s["run"] and i > 0 and not segs[i - 1]["run"] and not s["open_start"])
    runs = [s for s in segs if s["run"] and not s["open_start"] and not s["open_end"]]
    fills = []
    for s in runs:
        dur = s["t1"] - s["t0"] + sample_s
        p0, p1 = _p_at(pressure, s["t0"]), _p_at(pressure, s["t1"])
        if p0 is None or p1 is None or dur < 10 or p1 <= p0:
            continue
        fills.append({"t0": s["t0"], "dur_s": dur, "dp": p1 - p0,
                      "q_m3min": volume_m3 * (p1 - p0) / p_atm_mpa / (dur / 60), "p_avg": (p0 + p1) / 2})
    q_fill = None
    if fills:
        qs = sorted(f["q_m3min"] for f in fills)
        top = qs[len(qs) // 2:]
        q_fill = top[len(top) // 2]
    holds = []   # 停机段内滑动窗口（长 hold_min_s，步长 1/4）：用气事件只会让窗口更陡，取全窗口里最平缓的
    for s in segs:
        if s["run"] or s["t1"] - s["t0"] < hold_min_s + 10:
            continue
        seg = [x for x in pressure if s["t0"] + 5 <= x[0] <= s["t1"] - 5]
        w0 = s["t0"] + 5
        while w0 + hold_min_s <= s["t1"] - 5:
            pts = [x for x in seg if w0 <= x[0] <= w0 + hold_min_s]
            k = _slope(pts)
            if k is not None and len(pts) >= hold_min_s * 0.8 / sample_s:
                pavg = sum(v for _, v in pts) / len(pts)
                holds.append({"t0": w0, "dur_s": hold_min_s, "dpdt_mpa_per_min": k * 60, "p_avg": pavg,
                              "q_m3min": max(0.0, -k * 60) * volume_m3 / p_atm_mpa})
            w0 += hold_min_s / 4
    leak = min(holds, key=lambda h: h["q_m3min"]) if holds else None
    run_kw = sum(run_pts) / len(run_pts) if run_pts else None
    fad = q_fill or fad_assumed_m3min
    sp = run_kw / fad if run_kw and fad else None
    peak = max((v for _, v, _ in good), default=None)
    avg_fill = sum(f["dur_s"] for f in fills) / len(fills) if fills else (
        sum(s["t1"] - s["t0"] + sample_s for s in runs) / len(runs) if runs else None)
    return {
        "window_s": round(window_s), "coverage_pct": r(good_s / window_s * 100 if window_s else None, 1),
        "run_pct": r(run_s / good_s * 100 if good_s else None, 1), "run_s": round(run_s),
        "starts": starts, "starts_per_h": r(cycles_per_h(starts, good_s), 1),
        "avg_fill_s": r(avg_fill, 0), "fills": len(fills),
        "kwh": r(kwh, 4), "run_kw_avg": r(run_kw, 3), "peak_kw": r(peak, 3),
        "base_kw": r(sum(v for _, v, _ in good if v < thr) / max(1, sum(1 for _, v, _ in good if v < thr)), 4),
        "fad_fill_m3min": r(q_fill, 4), "fad_fill_lpm": r(q_fill * 1000 if q_fill else None, 1),
        "fad_assumed_m3min": fad_assumed_m3min,
        "sp": {"value": r(sp, 1), "estimate": True, "basis": "充气法排气量" if q_fill else "假设排气量"},
        "leak": None if not leak else {
            "q_m3min": r(leak["q_m3min"], 5), "q_lpm": r(leak["q_m3min"] * 1000, 2),
            "dpdt_mpa_per_min": r(leak["dpdt_mpa_per_min"], 5), "p_avg_mpa": r(leak["p_avg"], 3),
            "hold_s": round(leak["dur_s"]), "windows": len(holds),
            "share_of_fad_pct": r(leak["q_m3min"] / fad * 100 if fad else None, 1)},
        "assumptions": [
            f"容积 V = {volume_m3 * 1000:.1f} L（12 L 罐 + 气管 / 调压阀 / 分气块，估算），等温，P_atm = {p_atm_mpa * 1000:.1f} kPa",
            f"运行判定：电表功率 ≥ {stop_ratio:.0%} 额定（{thr * 1000:.0f} W）；电表含 24 V 电源常驻负载",
            "充气法：完整运行段 V·ΔP/P_atm/t，段内用气 / 泄漏未扣除 → 排气量下限",
            f"泄漏：停机段内 {hold_min_s / 60:.0f} min 滑动窗口压降斜率，取最平缓的一段（保压段）；窗口内若有用气则偏大 → 上限",
            "比功率 = 运行平均功率 / 排气量（无流量计，估算）",
        ],
    }


# ---------------- 告警条件 ----------------
def eval_alarms(snap: dict, rules: dict, open_keys: set[tuple[str, str]] = frozenset()) -> dict[tuple[str, str], dict]:
    """根据一次快照算出当前应处于告警状态的 (rule, subject) → {severity,title,desc,value,threshold}。

    snap = {"gateways": {gw: age_s|None}, "machines": [{"id","name","cycles","good_s"}], "window_s",
            "band_mpa", "band_samples", "outlet_avg", "stale": {device: [keys]}}
    open_keys：当前未恢复的告警，用于滞回（压力低）。
    """
    out: dict[tuple[str, str], dict] = {}
    R = rules
    any_offline, quiet = False, set()   # quiet = 离线的低频网关（只压它自己名下的设备）
    low = snap.get("low_freq") or {}
    if (g := R.get("gateway_offline")):
        for gw, age in snap.get("gateways", {}).items():
            limit = max(g["max_age_s"], low.get(gw, 0))
            if age is None or age > limit:
                if gw in low:
                    quiet.add(gw)
                else:
                    any_offline = True
                out[("gateway_offline", gw)] = {
                    "severity": g["severity"], "title": f"网关 {gw} 离线",
                    "desc": "超过 1 h 无上报" if age is None else f"已 {int(age)} s 无上报，阈值 {limit} s",
                    "value": age, "threshold": limit}
    under = {d for d, gw in (snap.get("device_gateway") or {}).items() if gw in quiet}   # 平时是空的
    if (u := R.get("unregistered_device")):
        names = {"device_unknown": "未建档", "device_wrong_gateway": "不归本网关采", "device_unregistered": "未在设备库登记"}
        for dev, x in snap.get("rejects", {}).items():
            out[("unregistered_device", dev)] = {
                "severity": u["severity"], "title": f"未登记设备上报：{dev}",
                "desc": f"网关 {x['gateway']} 上报的设备 {dev}（{'、'.join(names.get(r, r) for r in x['reasons'])}），"
                        f"近 {u.get('window_s', 600):g} s 内被拒收；累计 {x['count']} 个点",
                "value": x["count"], "threshold": u.get("window_s", 600)}
    if (s := R.get("point_stale")) and not any_offline:
        for dev, keys in snap.get("stale", {}).items():
            if dev in under:
                continue
            shown = "、".join(keys[:4]) + (f" 等 {len(keys)} 个" if len(keys) > 4 else "")
            thr = (snap.get("stale_thr") or {}).get(dev, s["max_age_s"])
            out[("point_stale", dev)] = {"severity": s["severity"], "title": f"{dev} 测点无数据",
                                         "desc": f"{shown} 超过 {thr:g} s 无有效数据（阈值 = max(60, 3 × 预期周期)）",
                                         "value": len(keys), "threshold": thr}
    if (lo := R.get("lora_offline")) and not any_offline:
        for dev, x in snap.get("lora_stale", {}).items():
            if dev in under:
                continue
            age = x.get("age_s")
            out[("lora_offline", dev)] = {
                "severity": lo["severity"], "title": f"LoRa 离线：{dev}",
                "desc": f"{x.get('name') or dev}：" + ("24 h 内没有上行" if age is None else f"已 {int(age)} s 无上行，阈值 {x['thr']:g} s（3 × 上报周期）") +
                        (f"；最后 RSSI {x['rssi']:.0f} dBm" if x.get("rssi") is not None else ""),
                "value": age, "threshold": x["thr"]}
    if (so := R.get("sensor_open")) and not any_offline:
        for subj, x in snap.get("open", {}).items():
            if x["point"].rsplit(":", 1)[0] in under:
                continue
            what = "断线（电流 < 3.8 mA）" if x["q"] == "BAD_OPEN" else "超量程（电流 > 20.5 mA）"
            out[("sensor_open", subj)] = {
                "severity": so["severity"], "title": f"{x.get('name') or subj} {what.split('（')[0]}",
                "desc": f"{x['point']} 质量码 {x['q']}：{what}，读数无效" + (f"，持续 {int(x['age_s'])} s" if x.get("age_s") else ""),
                "value": x.get("value"), "threshold": 3.8 if x["q"] == "BAD_OPEN" else 20.5}
    if (po := R.get("plug_off")) and not any_offline:
        for dev, x in snap.get("plug_off", {}).items():
            if dev in under:
                continue
            out[("plug_off", dev)] = {"severity": po["severity"], "title": "空压机插座断电",
                                      "desc": f"{x.get('name') or dev} 状态 = 断电，空压机失电（平台一期只读，不能远程合闸）",
                                      "value": 0, "threshold": 1}
    if (c := R.get("cycles_high")):
        win = snap.get("window_s", 0)
        for m in snap.get("machines", []):
            if win <= 0 or m["good_s"] < c["min_coverage"] * win or m.get("drive") in ("vsd", "start_stop"):
                continue   # 变频机 / 启停机没有加/卸载，功率阈值判出的「次数」没有意义
            per_h = cycles_per_h(m["cycles"], m["good_s"])
            # 滞回：已开的告警要降到 clear_below_per_h 以下才算不成立（审查 E5：2# 在阈值附近反复开关）
            lim = c.get("clear_below_per_h", c["threshold_per_h"]) if ("cycles_high", m["id"]) in open_keys else c["threshold_per_h"]
            if per_h is not None and per_h > lim:
                out[("cycles_high", m["id"])] = {
                    "severity": c["severity"], "title": f"{m['name']} 加卸载频繁",
                    "desc": f"近 1 h {per_h:.0f} 次，阈值 {c['threshold_per_h']} 次/h"
                            + (f"（恢复 < {c['clear_below_per_h']}）" if c.get("clear_below_per_h") is not None else ""),
                    "value": round(per_h, 1), "threshold": c["threshold_per_h"]}
    if (b := R.get("band_wide")) and snap.get("band_mpa") is not None and snap.get("band_samples", 0) >= b["min_samples"]:
        lim = b.get("clear_below_mpa", b["threshold_mpa"]) if ("band_wide", "") in open_keys else b["threshold_mpa"]
        if snap["band_mpa"] > lim:
            out[("band_wide", "")] = {"severity": b["severity"], "title": "储气罐压力带偏宽",
                                      "desc": f"近 1 h P95−P5 = {snap['band_mpa']:.3f} MPa，阈值 {b['threshold_mpa']} MPa"
                                              + (f"（恢复 < {b['clear_below_mpa']}）" if b.get("clear_below_mpa") is not None else ""),
                                      "value": round(snap["band_mpa"], 4), "threshold": b["threshold_mpa"]}
    if (pl := R.get("pressure_low")) and snap.get("outlet_avg") is not None:
        v = snap["outlet_avg"]
        is_open = ("pressure_low", "") in open_keys
        limit = pl["min_mpa"] + (pl["clear_hysteresis_mpa"] if is_open else 0)
        # when: machine_running（11-27，实验台）：全部停机 → 不成立（已开的按 clear_after_s 恢复）；
        # 功率缺数 → 未知（不新开；已开的照常按压力判，不因缺数恢复）。站内没有带功率测点的机器 → 照常判
        running = snap.get("machines_running", True) if pl.get("when") == "machine_running" else True
        judge = running is True or (running is None and is_open)
        if judge and v < limit:
            out[("pressure_low", "")] = {"severity": pl["severity"], "title": "出口压力低于下限",
                                         "desc": f"近 {pl['avg_s']} s 均值 {v:.3f} MPa，下限 {pl['min_mpa']} MPa"
                                                 + ("（空压机运行中才判）" if pl.get("when") == "machine_running" else ""),
                                         "value": round(v, 4), "threshold": pl["min_mpa"]}
    return out
