"""冷站模块诊断（diag_task 每 60 s 一次，写 diag_result module = 'chiller'）：近 24 h 按 1 min 派生量统计「诊断发现」。

一期只读、只给建议（不控制）。节电估算 = 区间 + 假设，年运行小时取场景配置 hours_per_year（缺省 4500 h）。
1. 冷冻水大流量小温差：温差均值 vs 设计 5 K、冷冻泵贴下限频率的时间占比、压差高于设定 → 把下限从 42 Hz 降到 30–35 Hz 的泵节电
2. 冷却塔出水不均（逼近度偏高）：两塔同频时出水温差 → 修复后冷却水供水温度下降 ΔT/2，主机 COP +2.5 %/K
3. 冷凝器趋近温差偏大：两台主机比较 → 清洗后 COP 回升（2.5 %/K）
4. 数据可信度：热平衡偏差
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import scene

DESIGN_DT = 5.0


def _series(c, sid, sc, key, t0, t1):
    """1 min 派生量 / 角色测点：{ms: 值}。"""
    if key in sc["derived"]:
        return {r[0]: r[1] for r in scene.derived_series(c, sid, sc, key, t0, t1, 60)}
    ref = sc["refs"][key]
    rows = c.execute("SELECT (extract(epoch FROM t.bucket) * 1000)::bigint, t.avg FROM telemetry_1m t JOIN point p ON p.id = t.point_id "
                     "JOIN device d ON d.id = p.device_id WHERE d.station_id = %s AND d.code || ':' || p.key = %s "
                     "AND t.bucket >= %s AND t.bucket < %s", (sid, ref, t0, t1)).fetchall()
    return {r[0]: (None if r[1] is None else float(r[1])) for r in rows}


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def compute(c, station_id: int, sc: dict, hours: float = 24) -> dict:
    t1 = datetime.now(timezone.utc)
    t0 = t1 - timedelta(hours=hours)
    H = float(sc.get("hours_per_year", 4500))
    S = {k: _series(c, station_id, sc, k, t0, t1) for k in
         ("dt_chw", "n_run", "f_chwp1", "f_chwp2", "run_chwp1", "run_chwp2", "p_chwp", "dp", "approach_ct1", "approach_ct2",
          "p_ch", "cond_app_ch1", "cond_app_ch2", "p_ch1", "heat_balance", "f_ct1")}
    ts = sorted(S["n_run"])
    run_ts = [t for t in ts if (S["n_run"].get(t) or 0) >= 1]
    items = []
    if len(run_ts) >= 60:
        # ---- 1 大流量小温差 ----
        dts = [S["dt_chw"].get(t) for t in run_ts]
        dt_mean = _mean(dts)
        low = sum(1 for x in dts if x is not None and x < 3.5) / max(1, sum(1 for x in dts if x is not None))
        floor_hits, pump_min = [], []
        for t in run_ts:
            for i in (1, 2):
                if (S[f"run_chwp{i}"].get(t) or 0) >= 0.5 and S[f"f_chwp{i}"].get(t) is not None:
                    f = S[f"f_chwp{i}"][t]
                    floor_hits.append(f <= 42.6)
                    pump_min.append(f)
        floor_share = sum(floor_hits) / len(floor_hits) if floor_hits else 0
        p_pump = _mean([S["p_chwp"].get(t) for t in run_ts])
        dp_mean = _mean([S["dp"].get(t) for t in run_ts])
        if dt_mean is not None and dt_mean < 4.0 and floor_share > 0.3 and p_pump:
            # 下限 42 → 30–35 Hz：贴下限时段泵功率 ∝ f³ → 省 1 − (35/42)³ ≈ 42 % 到 1 − (30/42)³ ≈ 64 %
            base = p_pump * floor_share * H
            items.append({
                "key": "chw_low_dt", "severity": "warn", "title": "冷冻水大流量小温差",
                "evidence": [f"近 24 h 冷冻水平均温差 {dt_mean:.1f} K（设计 {DESIGN_DT:.0f} K），{low * 100:.0f} % 的时间 < 3.5 K",
                             f"冷冻泵 {floor_share * 100:.0f} % 的运行时间贴在下限 42 Hz（变频没调下来）",
                             *( [f"供回水压差平均 {dp_mean:.0f} kPa，高于设定 100 kPa（末端阀门在节流）"] if dp_mean and dp_mean > 110 else [])],
                "estimate": {"kwh_yr": [round(base * 0.42 / 1e4, 1), round(base * 0.64 / 1e4, 1)], "unit": "万 kWh/年",
                             "basis": f"冷冻泵贴下限时段平均 {p_pump:.1f} kW × {floor_share * 100:.0f} % × {H:,.0f} h/年；下限降到 35–30 Hz，泵功率 ∝ f³"},
                "suggestion": "冷冻泵下限频率从 42 Hz 调到 30–35 Hz（先核对蒸发器最小流量 ≥ 50–60 % 额定），按末端压差 + 温差双约束控制",
                "chart": ["calc:dt_chw", "chwp-1:freq_hz", "chwp-2:freq_hz", "ai-chw:dp_kpa"]})
        # ---- 2 冷却塔出水不均 ----
        both = [t for t in run_ts if S["approach_ct1"].get(t) is not None and S["approach_ct2"].get(t) is not None]
        if len(both) >= 60:
            a1 = _mean([S["approach_ct1"][t] for t in both])
            a2 = _mean([S["approach_ct2"][t] for t in both])
            diff = a2 - a1
            if abs(diff) >= 1.0:
                bad, good_, worse = ("CT-2", "CT-1", a2) if diff > 0 else ("CT-1", "CT-2", a1)
                p_ch = _mean([S["p_ch"].get(t) for t in run_ts]) or 0
                gain = abs(diff) / 2 * 0.025
                base = p_ch * len(run_ts) / max(1, len(ts)) * H
                items.append({
                    "key": "tower_approach", "severity": "warn", "title": f"{bad} 逼近度偏高（两塔同频，出水差 {abs(diff):.1f} K）",
                    "evidence": [f"近 24 h 两塔同频运行时：{bad} 逼近度 {worse:.1f} K，{good_} {min(a1, a2):.1f} K（设计约 3–4 K）",
                                 f"{bad} 出水比 {good_} 平均高 {abs(diff):.1f} K，冷却水供水母管被抬高约 {abs(diff) / 2:.1f} K"],
                    "estimate": {"kwh_yr": [round(base * gain * 0.7 / 1e4, 1), round(base * gain * 1.1 / 1e4, 1)], "unit": "万 kWh/年",
                                 "basis": f"修复后冷却水供水降约 {abs(diff) / 2:.1f} K，主机 COP 约 +2.5 %/K × 主机平均 {p_ch:.0f} kW × {H:,.0f} h/年（±30 %）"},
                    "suggestion": f"检查 {bad} 填料结垢 / 布水盘堵塞 / 风机皮带与叶片角度；修复前可提高 {good_} 的分水比例",
                    "chart": ["calc:approach_ct1", "calc:approach_ct2", "calc:t_wb", "ai-chw:cw_supply_c"]})
        # ---- 3 冷凝器趋近温差 ----
        c1 = _mean([S["cond_app_ch1"].get(t) for t in run_ts])
        c2 = _mean([S["cond_app_ch2"].get(t) for t in run_ts])
        if c1 is not None and c2 is not None and abs(c1 - c2) >= 1.0 and max(c1, c2) > 2.5:
            bad, v, ok = ("CH-1", c1, c2) if c1 > c2 else ("CH-2", c2, c1)
            p1 = _mean([S["p_ch1"].get(t) for t in run_ts]) or 0
            base = p1 * H * (abs(c1 - c2) * 0.025)
            items.append({
                "key": "cond_approach", "severity": "info", "title": f"{bad} 冷凝器趋近温差偏大（{v:.1f} K）",
                "evidence": [f"近 24 h {bad} 冷凝器趋近温差平均 {v:.1f} K，另一台 {ok:.1f} K（新机一般 1–2 K）",
                             "趋近温差大 = 冷凝器换热变差（结垢 / 不凝性气体），压缩机多耗功"],
                "estimate": {"kwh_yr": [round(base * 0.6 / 1e4, 1), round(base / 1e4, 1)], "unit": "万 kWh/年",
                             "basis": f"每 1 K 趋近温差约 2.5 % 主机电耗 × {bad} 平均 {p1:.0f} kW × {H:,.0f} h/年（运行时间按实际比例偏少，取下限 60 %）"},
                "suggestion": f"{bad} 冷凝器通炮清洗或加装在线胶球清洗；查冷却水水质（浊度、硬度）和排污",
                "chart": ["calc:cond_app_ch1", "calc:cond_app_ch2"]})
        hb = _mean([S["heat_balance"].get(t) for t in run_ts])
        if hb is not None:
            items.append({"key": "heat_balance", "severity": "ok" if abs(hb) <= 10 else "warn", "title": "数据可信度：热平衡",
                          "evidence": [f"近 24 h 热平衡偏差平均 {hb:+.1f} %（±10 % 内可信）"],
                          "suggestion": None if abs(hb) <= 10 else "核对流量计和温度变送器（零点 / 安装位置）",
                          "chart": ["calc:heat_balance"]})
    return {"module": "chiller", "computed_at": t1.isoformat(timespec="seconds"), "version": 1,
            "findings": {"items": items, "window_h": hours,
                         "note": f"近 {hours:g} h 每分钟数据统计；节电为估算区间（年运行 {H:,.0f} h，假设见每条依据）；一期只给建议，不做控制"}}
