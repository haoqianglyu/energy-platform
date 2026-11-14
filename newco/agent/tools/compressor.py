"""空压机计算类工具（启停式，按实验台实际可得的点位：电表功率 + 储气罐压力 + 大气压；没有流量计）。

纯函数在前（单元测试覆盖），工具包装在后。算不了的量（例如没有流量计时的真实用气量）不硬算，结果里写明假设。
- runs_from_power：功率 > 阈值 = 运行，找运行段 → 启动次数、运行时长、占空比、每小时启动次数
- decay_segments / leak_from_decay：无用气时段停机保压的掉压速度 → 泄漏（自由空气）Q = V·(−dp/dt)/p_atm（等温近似）
- pumpup：运行段内罐压上升速度 → 有效排气量下限 + 每方气耗电（上限）
"""
from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median

from .base import Tool, ToolError
from . import timeutil as tu


def runs_from_power(rows: list[list], thr_kw: float, step_s: float) -> list[dict]:
    """rows = [[ms, 均值, 最小, 最大]]（最小/最大可为 None）。用每格最大值判运行（1 分钟格里短于 1 分钟的启动也能看到）。"""
    runs, cur = [], None
    for r in rows:
        t, avg = r[0], r[1]
        mx = r[3] if len(r) > 3 and r[3] is not None else avg
        if avg is None and mx is None:
            continue
        on = (mx if mx is not None else avg) > thr_kw
        if on and cur is None:
            cur = {"start": t, "end": t + step_s * 1000, "kw": [avg]}
        elif on:
            cur["end"] = t + step_s * 1000
            cur["kw"].append(avg)
        elif cur is not None:
            runs.append(cur)
            cur = None
    if cur is not None:
        runs.append(cur)
    return runs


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
        step = d.get("bucket_s") or 1
        return {s["id"]: [r for r in s.get("data", [])] for s in d.get("series", [])}, step, d

    # ------------------------------------------------------------------ analyze_compressor_runs
    def analyze_compressor_runs(site: str, hours=None, start=None, end=None):
        c = cfg_for(site)
        t0, t1 = tu.resolve(hours, start, end, max_days=7)
        series, step, _ = hist(site, [c["power_point"], c["pressure_point"]], t0, t1)
        kw = series.get(c["power_point"]) or []
        if not [r for r in kw if r[1] is not None]:
            raise ToolError("该时段没有电表功率数据")
        thr = float(c["run_kw_threshold"])
        runs = runs_from_power(kw, thr, step)
        good = [r for r in kw if r[1] is not None]
        idle = median([r[1] for r in good if (r[3] if len(r) > 3 and r[3] is not None else r[1]) <= thr] or [0.0])
        run_avgs = [r[1] for r in good if (r[2] if len(r) > 2 and r[2] is not None else r[1]) > thr]
        run_kw = median(run_avgs) if run_avgs else float(c["rated_kw"])
        run_s = run_seconds_by_energy(good, idle, run_kw, step)
        covered_s = len(good) * step
        kwh = sum(r[1] for r in good) * step / 3600
        per_hour: dict[str, int] = {}
        for r in runs:
            h = tu.fmt_ms(r["start"])[:-3] + ":00"
            per_hour[h] = per_hour.get(h, 0) + 1
        offs = [(b["start"] - a["end"]) / 60000 for a, b in zip(runs, runs[1:])]
        lim = c["frequent_starts_per_h"]
        n_h = max(covered_s / 3600, 1e-6)
        out = {
            "site": site, "machine": c.get("compressor"), "type": "启停式（压力开关）",
            "window": f"{tu.fmt(t0)} ~ {tu.fmt(t1)}", "data_step_s": step, "data_coverage_pct": round(100 * covered_s / max(1, (t1 - t0).total_seconds()), 1),
            "starts": len(runs), "starts_per_h_avg": round(len(runs) / n_h, 2),
            "starts_per_h_max": max(per_hour.values()) if per_hour else 0,
            "starts_by_hour": per_hour,
            "frequent_threshold_per_h": lim,
            "frequent": bool(per_hour) and max(per_hour.values()) > lim,
            "run_time_min": round(run_s / 60, 1), "duty_pct": round(100 * run_s / max(1, covered_s), 1),
            "avg_run_min": round(run_s / 60 / len(runs), 2) if runs else None,
            "min_off_min": round(min(offs), 1) if offs else None, "median_off_min": round(median(offs), 1) if offs else None,
            "run_kw_median": round(run_kw, 3), "idle_kw": round(idle, 3),
            "energy_kwh": round(kwh, 3), "energy_running_kwh": round(max(0.0, kwh - idle * covered_s / 3600), 3),
            "pressure_switch_mpa": {"start": c.get("start_mpa"), "stop": c.get("stop_mpa")},
            "method": (f"功率 > {thr} kW 记为运行；启动次数 = 运行段个数（数据粒度 {step} s）；运行时长按能量折算"
                       f"（(均值−常驻功率)/(运行功率−常驻功率)×格长）；常驻功率是电表后的 24 V 电源等，不属于空压机"),
        }
        if per_hour and max(per_hour.values()) > lim:
            out["note"] = f"有小时启动次数超过 {lim} 次/h（平台告警 cycles_high 同一阈值）"
        return out

    # ------------------------------------------------------------------ estimate_leak
    def estimate_leak(site: str, date: str | None = None):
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
        runs = runs_from_power(kw_rows, thr, step)
        pumps = []
        pmap = {r[0]: r[1] for r in p_rows if r[1] is not None}
        for r in runs[:6]:
            ts = sorted(t for t in pmap if r["start"] - step * 1000 <= t <= r["end"])
            if len(ts) < 2:
                continue
            dp = pmap[ts[-1]] - pmap[ts[0]]
            dur_min = (r["end"] - r["start"]) / 60000
            if dp <= 0 or dur_min <= 0:
                continue
            fad = V * dp / p_atm / dur_min + q_med
            kw = sum(r["kw"]) / len(r["kw"])
            pumps.append({"start": tu.fmt_ms(r["start"]), "minutes": round(dur_min, 2), "dp_mpa": round(dp, 3),
                          "fad_lpm": round(fad, 1), "kwh_per_m3": round(kw / (fad * 60 / 1000), 3)})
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
                             "method": "打压法：运行段罐压上升 Δp → 排气量 = V×Δp/p_atm/运行时长 + 泄漏；每方气耗电 = 运行平均功率 / 排气量"}
            out["leak_share_of_fad_pct"] = round(100 * q / fad, 1) if fad else None
            out["leak_cost_estimate"] = {"kwh_per_year": round(kwh_y, 1),
                                         "cny_per_year": round(kwh_y * float(c["price_cny_per_kwh"]), 1),
                                         "basis": f"泄漏 {q} L/min × 每方气耗电 {kwh_m3} kWh/m³ × {hours:g} h/年 × "
                                                  f"{c['price_cny_per_kwh']} 元/kWh（只在有压时漏，按年运行小时外推）"}
        return out

    obj = lambda props, req=(): {"type": "object", "properties": props, "required": list(req), "additionalProperties": False}  # noqa: E731
    site = {"type": "string", "minLength": 3, "maxLength": 64,
            "description": "站点 code；目前只有 st-lab-01（实验台空压站）配置了计算参数"}
    return [
        Tool("analyze_compressor_runs",
             "计算类：分析启停式空压机在一段时间内的运行情况——启动次数、每小时启动次数（及是否超过频繁阈值）、运行时长与占空比（加载率）、"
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
    ]
