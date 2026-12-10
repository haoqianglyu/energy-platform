"""空压机计算类工具（启停式，按实验台实际可得的点位：电表功率 + 储气罐压力 + 大气压；没有流量计）。

纯函数在前（单元测试覆盖），工具包装在后。算不了的量（例如没有流量计时的真实用气量）不硬算，结果里写明假设。
- runs_from_power：功率 > 阈值 = 运行，找运行段 → 启动次数、运行时长、占空比、每小时启动次数
- decay_segments / leak_from_decay：无用气时段停机保压的掉压速度 → 泄漏（自由空气）Q = V·(−dp/dt)/p_atm（等温近似）
- pumpup：运行段内罐压上升速度 → 有效排气量下限 + 每方气耗电（上限）
- saving_lower_stop_pressure / annual_from_actual：节能量一律按实测耗电（已含占空比）折算，不用额定功率 × 小时
"""
from __future__ import annotations

import copy
import threading
import time as _time
from datetime import datetime, timedelta
from statistics import median

from ..saving_rule import saving_negligible
from .base import Tool, ToolError
from . import timeutil as tu


def runs_from_power(rows: list[list], thr_kw: float, step_s: float) -> list[dict]:
    """rows = [[ms, 均值, 最小, 最大]]（最小/最大可为 None）。用每格最大值判运行（1 分钟格里短于 1 分钟的启动也能看到）。
    缺数（均值为空）会切断运行段，不跨缺数连起来；窗口第一格就在运行的段标 in_progress（不是本窗口内的启动）。"""
    runs, cur = [], None
    for i, r in enumerate(rows):
        t, avg = r[0], r[1]
        mx = r[3] if len(r) > 3 and r[3] is not None else avg
        if avg is None and mx is None:
            if cur is not None:
                cur["gap_after"] = True
                runs.append(cur)
                cur = None
            continue
        on = (mx if mx is not None else avg) > thr_kw
        if on and cur is None:
            cur = {"start": t, "end": t + step_s * 1000, "kw": [avg], "rows": [r], "in_progress": i == 0}
        elif on:
            cur["end"] = t + step_s * 1000
            cur["kw"].append(avg)
            cur["rows"].append(r)
        elif cur is not None:
            runs.append(cur)
            cur = None
    if cur is not None:
        runs.append(cur)
    return runs


def step_seconds(bucket_s, rows) -> float:
    """数据粒度：聚合时用 bucket_s；原始值（bucket_s = 0）按时间戳间隔中位数（实验台 1 s，历史预灌数据可能 10 s）。"""
    if bucket_s:
        return float(bucket_s)
    ts = [r[0] for r in rows if r[1] is not None]
    d = [b - a for a, b in zip(ts, ts[1:]) if b > a]
    return median(d) / 1000 if d else 1.0


def run_seconds_by_energy(rows, idle_kw: float, run_kw: float, step_s: float) -> float:
    """按能量折算运行时长（1 分钟格里只运行了几十秒时比数格子准）：Σ max(0, 均值−常驻)/(运行功率−常驻)·格长。"""
    span = max(1e-6, run_kw - idle_kw)
    return sum(min(1.0, max(0.0, (r[1] - idle_kw) / span)) * step_s for r in rows if r[1] is not None)


def decay_segments(p_rows, kw_rows, thr_kw: float, min_len: int = 8, skip: int = 2) -> list[dict]:
    """停机段（功率最大值 ≤ 阈值）里罐压的线性拟合斜率（MPa/min）。去掉停机后最初 skip 个点（温度回落）。"""
    kw_on = {r[0]: ((r[3] if len(r) > 3 and r[3] is not None else r[1]) or 0) > thr_kw for r in kw_rows if r[1] is not None}
    segs, cur = [], []
    for r in p_rows:
        if r[1] is None or kw_on.get(r[0], True):
            if len(cur) >= min_len + skip:
                segs.append(cur[skip:])
            cur = []
            continue
        cur.append((r[0], r[1]))
    if len(cur) >= min_len + skip:
        segs.append(cur[skip:])
    out = []
    for s in segs:
        ts = [(t - s[0][0]) / 60000 for t, _ in s]
        ps = [p for _, p in s]
        n, mt, mp = len(s), sum(ts) / len(s), sum(ps) / len(s)
        var = sum((x - mt) ** 2 for x in ts)
        if var <= 0:
            continue
        slope = sum((x - mt) * (y - mp) for x, y in zip(ts, ps)) / var
        out.append({"start": s[0][0], "end": s[-1][0], "minutes": round(ts[-1], 1), "p_from": round(ps[0], 4),
                    "p_to": round(ps[-1], 4), "p_avg": round(mp, 4), "slope_mpa_per_min": slope, "n": n})
    return out


def leak_lpm(volume_l: float, slope_mpa_per_min: float, p_atm_mpa: float) -> float:
    """等温近似：自由空气泄漏量 L/min = V × (−dp/dt) / p_atm。"""
    return max(0.0, -slope_mpa_per_min) * volume_l / p_atm_mpa


def annual_from_actual(energy_kwh: float, covered_h: float, hours_per_year: float) -> dict:
    """实测电量 → 平均功率 → 年电量（按年运行小时）。平均功率已含占空比（停机时间算 0）。"""
    avg_kw = energy_kwh / max(covered_h, 1e-6)
    return {"avg_kw": avg_kw, "kwh_per_year": avg_kw * hours_per_year}


def cost_fields(kwh_per_year, price: float) -> dict:
    """年节电（数或 [下限, 上限]，未取整）→ 取整后的 kWh / 元，外加「可忽略」判定（产品决策 A1：用取整前的原值判）。"""
    kwh = list(kwh_per_year) if isinstance(kwh_per_year, (list, tuple)) else kwh_per_year
    cny = [x * price for x in kwh] if isinstance(kwh, list) else kwh * price
    def r1(v):
        return [round(x, 1) for x in v] if isinstance(v, list) else round(v, 1)
    return {"kwh_per_year": r1(kwh), "cny_per_year": r1(cny), "negligible": saving_negligible(kwh, cny)}


def saving_lower_stop_pressure(annual_kwh: float, drop_mpa: float, start_mpa: float, stop_mpa: float,
                               pct_per_0_1: tuple[float, float]) -> dict:
    """启停机只降停机压力 Δ：平均压力约降 Δ/2 → 节电 (Δ/2)/0.1 × (6–8)%；压差从 (stop−start) 缩到 (stop−Δ−start)，
    同样用气下每次启停的充 / 放气量按压差变小 → 启停次数约 × 旧压差/新压差。"""
    band0, band1 = stop_mpa - start_mpa, stop_mpa - drop_mpa - start_mpa
    if band1 <= 0.05:
        raise ToolError(f"停机压力降 {drop_mpa} MPa 后压差只剩 {band1:.2f} MPa（启动 {start_mpa} MPa），会频繁启停，不可行")
    k = (drop_mpa / 2) / 0.1
    lo, hi = k * pct_per_0_1[0] / 100, k * pct_per_0_1[1] / 100
    return {"pct": [round(100 * lo, 1), round(100 * hi, 1)], "kwh_per_year": [annual_kwh * lo, annual_kwh * hi],
            "starts_factor": band0 / band1, "new_stop_mpa": round(stop_mpa - drop_mpa, 3), "band_mpa": [round(band0, 3), round(band1, 3)]}


ANALYZE_TTL_S = 60


def build(api, sites: dict) -> list[Tool]:
    def cfg_for(site):
        c = sites.get(site)
        if not c:
            raise ToolError(f"站点 {site} 没有配置空压机计算参数（目前只支持：{', '.join(sites) or '无'}）；"
                            "其他站请用 get_site_overview 里的平台诊断结果")
        return c

    def hist(site, pts, t0, t1, bucket=None):
        p = {"station_id": site, "points": ",".join(pts), "start": tu.ms(t0), "end": tu.ms(t1)}
        if bucket:
            p["bucket"] = bucket
        d = api.get("/api/history", p)
        series = {s["id"]: [r for r in s.get("data", [])] for s in d.get("series", [])}
        step = step_seconds(d.get("bucket_s"), series.get(pts[0]) or [])
        return series, step, d

    # ------------------------------------------------------------------ analyze_compressor_runs
    def analyze_compressor_runs(site: str, hours=None, start=None, end=None):
        out, _ = _analyze(site, hours, start, end)
        return out

    # 同一次巡检里 analyze_compressor_runs / estimate_leak / estimate_saving 会并发各算一遍同一窗口（estimate_saving 内部还算两遍），
    # 每遍都要平台 /api/runs 扫 24 h 的 1 s 原始数据（冷态约 10 s，11-15 节能估算超时的根因）。
    # 相对窗口（只给 hours）按 (site, hours) 合并：60 s 内复用，并发时只有一个在查，其余等结果。绝对窗口照常各算各的。
    memo: dict = {}
    memo_lock = threading.Lock()
    key_locks: dict = {}

    def _analyze(site, hours, start, end):
        if start is not None or end is not None or hours is None:
            return _analyze_raw(site, hours, start, end)
        key = (site, float(hours))
        with memo_lock:
            lk = key_locks.setdefault(key, threading.Lock())
        with lk:
            hit = memo.get(key)
            if hit and _time.monotonic() - hit[0] < ANALYZE_TTL_S:
                return copy.deepcopy(hit[1])
            val = _analyze_raw(site, hours, start, end)
            memo[key] = (_time.monotonic(), val)
            return copy.deepcopy(val)

    def _analyze_raw(site, hours, start, end):
        c = cfg_for(site)
        t0, t1 = tu.resolve(hours, start, end, max_days=7)
        series, step, _ = hist(site, [c["power_point"], c["pressure_point"]], t0, t1)
        kw = series.get(c["power_point"]) or []
        if not [r for r in kw if r[1] is not None]:
            raise ToolError("该时段没有电表功率数据")
        thr = float(c["run_kw_threshold"])
        good = [r for r in kw if r[1] is not None]
        idle = median([r[1] for r in good if (r[3] if len(r) > 3 and r[3] is not None else r[1]) <= thr] or [0.0])
        run_avgs = [r[1] for r in good if (r[2] if len(r) > 2 and r[2] is not None else r[1]) > thr]
        run_kw = median(run_avgs) if run_avgs else float(c["rated_kw"])
        # 启停次数 / 运行时长 / 电量：平台 /api/runs（1 s 原始数据，和平台诊断、总览「今日启停」同一口径，11-14 统一）。
        # 平台不支持（旧版本）或出错时退回按分钟格估（结果里标 basis）。
        try:
            rr = api.get("/api/runs", {"station_id": site, "start": tu.ms(t0), "end": tu.ms(t1),
                                       "machine": c.get("compressor")})
        except ToolError as e:
            rr, rr_err = None, str(e)
        if rr is not None:
            runs = [{"start": r["start_ms"], "end": r["end_ms"]} for r in rr.get("runs") or []
                    if not r.get("in_progress") and not r.get("after_gap")]
            starts_n, per_hour = int(rr["starts"]), dict(rr.get("starts_by_hour") or {})
            run_s, covered_s, kwh = float(rr["run_s"]), float(rr["good_s"]), float(rr["kwh"])
            in_progress = any(r.get("in_progress") for r in rr.get("runs") or [])
            basis = (f"1 s 原始数据（平台 /api/runs）：功率 ≥ {rr['threshold_kw'] * 1000:.0f} W 为运行，启动 = 停机 → 运行跳变；"
                     "与平台诊断 / 总览「今日启停」同一口径")
            step_note = 1.0
        else:
            runs_all = runs_from_power(kw, thr, step)
            runs = [r for r in runs_all if not r["in_progress"]]
            in_progress = bool(runs_all and runs_all[0]["in_progress"])
            run_s = run_seconds_by_energy(good, idle, run_kw, step)
            covered_s = len(good) * step
            kwh = sum(r[1] for r in good) * step / 3600
            per_hour = {}
            for r in runs:
                h = tu.fmt_ms(r["start"])[:-3] + ":00"
                per_hour[h] = per_hour.get(h, 0) + 1
            starts_n = len(runs)
            basis = f"按 {step:g} s 格估算（平台 /api/runs 不可用：{rr_err}），同一分钟内两次启动会算成一次"
            step_note = step
        offs = [(b["start"] - a["end"]) / 60000 for a, b in zip(runs, runs[1:]) if a.get("end") and b.get("start")]
        lim = c["frequent_starts_per_h"]
        n_h = max(covered_s / 3600, 1e-6)
        out = {
            "site": site, "machine": c.get("compressor"), "type": "启停式（压力开关）",
            "window": f"{tu.fmt(t0)} ~ {tu.fmt(t1)}", "data_step_s": step_note,
            "data_coverage_pct": round(100 * covered_s / max(1, (t1 - t0).total_seconds()), 1),
            "starts": starts_n, **({"running_at_window_start": True} if in_progress else {}),
            "starts_per_h_avg": round(starts_n / n_h, 2),
            "starts_per_h_max": max(per_hour.values()) if per_hour else 0,
            "starts_by_hour": per_hour,
            "frequent_threshold_per_h": lim, "threshold_note": "agent 自用的建议阈值（实验台的平台告警 cycles_high 已停用，不会报警）",
            "frequent": bool(per_hour) and max(per_hour.values()) > lim,
            "run_time_min": round(run_s / 60, 1), "duty_pct": round(100 * run_s / max(1, covered_s), 1),
            "avg_run_min": round(run_s / 60 / starts_n, 2) if starts_n else None,
            "min_off_min": round(min(offs), 1) if offs else None, "median_off_min": round(median(offs), 1) if offs else None,
            "run_kw_median": round(run_kw, 3), "idle_kw": round(idle, 3),
            "idle_kw_note": "常驻功率 = 采集模块 / 传感器 / 仪表的 24 V 电源，必须常开，不属于空压机，不得建议关闭",
            "energy_kwh": round(kwh, 3), "energy_running_kwh": round(max(0.0, kwh - idle * covered_s / 3600), 3),
            "pressure_switch_mpa": {"start": c.get("start_mpa"), "stop": c.get("stop_mpa")},
            "method": basis + "；常驻功率（中位数）是电表后的 24 V 电源等，不属于空压机",
        }
        if per_hour and max(per_hour.values()) > lim:
            out["note"] = f"有小时启动次数超过建议阈值 {lim} 次/h"
        if c.get("site_notes"):
            out["site_notes"] = c["site_notes"]
        return out, {"covered_h": covered_s / 3600, "compressor_kwh": max(0.0, kwh - idle * covered_s / 3600),
                     "per_hour": per_hour}

    # ------------------------------------------------------------------ estimate_leak
    def estimate_leak(site: str, date: str | None = None):
        return _leak(site, date)

    def _leak(site, date=None):
        c = cfg_for(site)
        w0, w1 = c["no_use_window"].split("-")
        today = tu.now().date()
        day = datetime.strptime(date, "%Y-%m-%d").date() if date else today
        t0 = tu.parse_local(f"{day} {w0}")
        t1 = tu.parse_local(f"{day} {w1}")
        if t0 >= tu.now():
            if date:
                raise ToolError(f"{day} 的无用气时段 {c['no_use_window']} 还没开始")
            day -= timedelta(days=1)
            t0, t1 = tu.parse_local(f"{day} {w0}"), tu.parse_local(f"{day} {w1}")
        t1 = min(t1, tu.now())
        series, step, _ = hist(site, [c["power_point"], c["pressure_point"], c["atm_point"]], t0, t1)
        p_rows, kw_rows = series.get(c["pressure_point"]) or [], series.get(c["power_point"]) or []
        atm = [r[1] for r in series.get(c["atm_point"]) or [] if r[1] is not None]
        p_atm = (sum(atm) / len(atm) / 1000) if atm else 0.101325
        thr = float(c["run_kw_threshold"])
        segs = decay_segments(p_rows, kw_rows, thr, min_len=max(5, int(300 / step)), skip=max(1, int(120 / step)))
        if not segs:
            raise ToolError(f"{day} {c['no_use_window']} 没有足够长的停机保压段（需要 ≥ 5 min 不运行），算不了泄漏")
        V = float(c["volume_l"])
        for s in segs:
            s["leak_lpm"] = round(leak_lpm(V, s["slope_mpa_per_min"], p_atm), 3)
            s["slope_mpa_per_min"] = round(s["slope_mpa_per_min"], 5)
            s["start"], s["end"] = tu.fmt_ms(s["start"]), tu.fmt_ms(s["end"])
        leaks = [s["leak_lpm"] for s in segs]
        q_min, q_med = min(leaks), median(leaks)
        # 打压法：同一时段的运行段 → 有效排气量（加泄漏补偿）、每方气耗电
        runs = [r for r in runs_from_power(kw_rows, thr, step) if not r["in_progress"] and not r.get("gap_after")]
        good_kw = [r for r in kw_rows if r[1] is not None]
        idle = median([r[1] for r in good_kw if (r[3] if len(r) > 3 and r[3] is not None else r[1]) <= thr] or [0.0])
        full = [r[1] for r in good_kw if (r[2] if len(r) > 2 and r[2] is not None else r[1]) > thr]
        run_kw = median(full) if full else float(c["rated_kw"])
        pumps = []
        prow = {r[0]: r for r in p_rows if r[1] is not None}
        for r in runs[:6]:
            # 运行时长按能量折算（1 分钟格里只跑了几十秒时，按格数算会偏长 → 排气量偏低）
            run_s = run_seconds_by_energy(r["rows"], idle, run_kw, step)
            e_kwh = sum(max(0.0, x[1] - idle) for x in r["rows"]) * step / 3600   # 扣掉常驻电源
            t_first, t_last = r["rows"][0][0], r["rows"][-1][0]
            a = prow.get(t_first - step * 1000) or prow.get(t_first)
            b = prow.get(t_last)
            if not a or not b or run_s <= 0:
                continue
            p_lo = a[2] if len(a) > 2 and a[2] is not None else a[1]    # 起点取格内最小、终点取格内最大（≈ 启 / 停压力）
            p_hi = b[3] if len(b) > 3 and b[3] is not None else b[1]
            dp = p_hi - p_lo
            if dp <= 0:
                continue
            v_m3 = (V * dp / p_atm + q_med * run_s / 60) / 1000
            fad = v_m3 * 1000 / (run_s / 60)
            pumps.append({"start": tu.fmt_ms(r["start"]), "run_s": round(run_s), "dp_mpa": round(dp, 3),
                          "fad_lpm": round(fad, 1), "kwh_per_m3": round(e_kwh / v_m3, 3)})
        out = {"site": site, "window": f"{day} {c['no_use_window']}（无用气时段，站本地时间）", "data_step_s": step,
               "volume_l": V, "p_atm_kpa": round(p_atm * 1000, 2), "decay_segments": segs[:8], "n_segments": len(segs),
               "leak_lpm_min": q_min, "leak_lpm_median": q_med,
               "method": "保压掉压法：无用气时段停机后罐压线性掉压，Q泄漏(自由空气 L/min) = V × (−dp/dt) / p_atm（等温近似，"
                         "V = 储气罐 + 管路容积）。取最小值作为泄漏估计（假设该时段确实无人用气），中位数作参考。",
               "caveats": ["温度变化会影响掉压（停机后最初 2 分钟已剔除）", "V 来自铭牌 + 管路估算，误差直接按比例传到结果",
                           "若该时段有人用气，掉压偏快，泄漏会被高估"]}
        if pumps:
            kwh_m3 = median(p["kwh_per_m3"] for p in pumps)
            fad = median(p["fad_lpm"] for p in pumps)
            q = q_min
            hours = float(c["hours_per_year"])
            kwh_y = q * 60 / 1000 * kwh_m3 * hours
            out["pumpup"] = {"runs": pumps, "fad_lpm_median": fad, "kwh_per_m3_median": kwh_m3,
                             "method": "打压法：运行段罐压上升 Δp（起点格内最小 → 终点格内最大）→ 排气量 = V×Δp/p_atm/运行时长 + 泄漏，"
                                       "运行时长按能量折算；每方气耗电 = 运行段电量（扣常驻电源）/ 产气量"}
            out["leak_vs_capacity_pct"] = round(100 * q / fad, 1) if fad else None
            out["leak_vs_capacity_note"] = "泄漏 / 运行时排气能力，不是泄漏占实际用气或耗电的比例（实际占比见 leak_share_of_compressor_energy_pct）"
            out["leak_cost_estimate"] = {**cost_fields(kwh_y, float(c["price_cny_per_kwh"])),
                                         "basis": f"泄漏 {q} L/min × 每方气耗电 {kwh_m3} kWh/m³ × {hours:g} h/年 × "
                                                  f"{c['price_cny_per_kwh']} 元/kWh（只在有压时漏，按年运行小时外推）"}
            try:   # 泄漏耗电占空压机实际耗电的比例（最近 24 h 实测电量年化，同一年运行小时口径）
                _, raw = _analyze(site, 24, None, None)
                ann = annual_from_actual(raw["compressor_kwh"], raw["covered_h"], hours)
                if ann["kwh_per_year"] > 0:
                    out["leak_share_of_compressor_energy_pct"] = round(100 * kwh_y / ann["kwh_per_year"], 1)
                    out["compressor_kwh_per_year_actual"] = round(ann["kwh_per_year"], 1)
            except ToolError:
                pass
        return out

    # ------------------------------------------------------------------ estimate_saving
    def estimate_saving(site: str, hours=None, start=None, end=None, pressure_drop_mpa: float = 0.1):
        c = cfg_for(site)
        if hours is None and start is None:
            hours = 24          # 默认最近 24 h（含夜间，占空比有代表性）
        base, raw = _analyze(site, hours, start, end)
        H, price = float(c["hours_per_year"]), float(c["price_cny_per_kwh"])
        ann = annual_from_actual(raw["compressor_kwh"], raw["covered_h"], H)
        rated_kwh = float(c["rated_kw"]) * H
        out = {"site": site, "window": base["window"],
               "baseline": {"compressor_kwh_in_window": round(raw["compressor_kwh"], 3),
                            "covered_h": round(raw["covered_h"], 2), "duty_pct": base["duty_pct"],
                            "avg_compressor_kw": round(ann["avg_kw"], 4),
                            "compressor_kwh_per_year": round(ann["kwh_per_year"], 1),
                            "compressor_cny_per_year": round(ann["kwh_per_year"] * price, 1),
                            "formula": f"年电量 = 窗口内空压机电量（已扣常驻 {base['idle_kw']} kW）/ 覆盖小时 × {H:g} h/年 "
                                       f"= {raw['compressor_kwh']:.3f} kWh / {raw['covered_h']:.2f} h × {H:g} h",
                            "do_not_use": f"不要用额定功率 × 年小时数（{c['rated_kw']} kW × {H:g} h = {rated_kwh:.0f} kWh）："
                                          f"实际占空比 {base['duty_pct']}%，那样会高估约 {rated_kwh / max(ann['kwh_per_year'], 1e-6):.0f} 倍"},
               "measures": [], "price_cny_per_kwh": price}
        pct = tuple(c.get("pct_per_0_1mpa") or (6, 8))
        try:
            m = saving_lower_stop_pressure(ann["kwh_per_year"], float(pressure_drop_mpa), float(c["start_mpa"]),
                                           float(c["stop_mpa"]), pct)
            starts_max = max(raw["per_hour"].values()) if raw["per_hour"] else 0
            out["measures"].append({
                "name": f"压力开关停机压力 {c['stop_mpa']} → {m['new_stop_mpa']} MPa（启动压力不变）",
                "saving_pct": m["pct"], **cost_fields(m["kwh_per_year"], price),
                "formula": f"平均压力约降 {pressure_drop_mpa}/2 MPa × 每 0.1 MPa {pct[0]}–{pct[1]}% → {m['pct'][0]}–{m['pct'][1]}%；"
                           f"× 年电量 {ann['kwh_per_year']:.1f} kWh",
                "side_effect": f"压差 {m['band_mpa'][0]} → {m['band_mpa'][1]} MPa，启停次数约 × {m['starts_factor']:.2f}"
                               f"（最多 {starts_max} → 约 {starts_max * m['starts_factor']:.0f} 次/h，频繁阈值 {c['frequent_starts_per_h']} 次/h）；"
                               "需确认最远用气点在 0.5 MPa 下限时仍够用"})
        except ToolError as e:
            out["measures"].append({"name": "降低停机压力", "error": str(e)})
        try:
            lk = _leak(site)
            cost = lk.get("leak_cost_estimate")
            if cost:
                out["measures"].append({
                    "name": "查漏堵漏（夜间保压掉压法测得的泄漏）", "leak_lpm": lk["leak_lpm_min"],
                    # 与 estimate_leak 的 leak_share_of_compressor_energy_pct 同一个数（避免两处 18.1% / 18.2% 对不上）
                    "saving_pct_of_compressor_energy": lk.get("leak_share_of_compressor_energy_pct")
                    or (round(100 * cost["kwh_per_year"] / ann["kwh_per_year"], 1) if ann["kwh_per_year"] > 0 else None),
                    "kwh_per_year": cost["kwh_per_year"], "cny_per_year": cost["cny_per_year"], "formula": cost["basis"],
                    "negligible": cost.get("negligible")})
        except ToolError as e:
            out["measures"].append({"name": "查漏堵漏", "error": str(e)})
        out["not_a_measure"] = "常驻约 14 W 是传感器 / 仪表电源，必须常开，不是节能措施"
        out["note"] = "金额很小是因为实验台只有 0.6 kW 且占空比低；照实报告，先报占空压机耗电的百分比、再报 kWh / 元，不要放大"
        return out

    obj = lambda props, req=(): {"type": "object", "properties": props, "required": list(req), "additionalProperties": False}  # noqa: E731
    site = {"type": "string", "minLength": 3, "maxLength": 64,
            "description": "站点 code；目前只有 st-lab-01（实验台空压站）配置了计算参数"}
    return [
        Tool("analyze_compressor_runs",
             "计算类：分析启停式空压机在一段时间内的运行情况——启动次数、每小时启动次数（及是否超过频繁阈值）、运行时长与占空比（运行时间 / 总时间）、"
             "平均每次运行时长、最短 / 中位停机间隔、运行功率、电量（总电量与扣除常驻负载后的空压机电量）。"
             "回答「今天启停了几次」「是否频繁」「运行怎么样」时用。今天 = start 填当天 00:00。",
             obj({"site": site, **tu.TIME_PROPS}, ["site"]), analyze_compressor_runs),
        Tool("estimate_leak",
             "计算类：用夜间无用气时段（实验台 00:30–05:30）的停机保压掉压速度估算漏气量（自由空气 L/min），"
             "同时用打压法估算排气量和每方气耗电（kWh/m³），并给出泄漏占排气量比例和每年泄漏电费估算（附公式与假设）。"
             "date 不填 = 最近一个已开始的无用气时段。",
             obj({"site": site, "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$",
                                         "description": "哪一天凌晨的无用气时段，格式 YYYY-MM-DD；不填 = 最近一次"}}, ["site"]),
             estimate_leak),
        Tool("estimate_saving",
             "计算类：按实测耗电估算节能量（给节能建议时必须用它算节省的 kWh / 元，不要自己用额定功率 × 小时）。"
             "先由一段时间的实测空压机电量（已扣常驻负载、已含占空比）折算年电量，再给出：降低压力开关停机压力的节电范围"
             "和对启停次数的影响、查漏堵漏的年节电；附公式。默认看最近 24 h。",
             obj({"site": site, **tu.TIME_PROPS,
                  "pressure_drop_mpa": {"type": "number", "minimum": 0.02, "maximum": 0.2,
                                        "description": "停机压力打算降低多少 MPa，默认 0.1"}}, ["site"]),
             estimate_saving),
    ]
