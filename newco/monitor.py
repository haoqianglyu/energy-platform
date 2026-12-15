"""数据监控（实时监控 / 历史曲线 / 告警页）的纯函数：数据质量判定、越限、聚合粒度、缺数断开。
取数在 api.py；这里不碰数据库，tests/test_monitor.py 覆盖。

数据质量（三页和告警同一口径，见 design/monitoring/fable-review-design.md 第 4、5 条）：
- ok       正常：预期周期内收到有效值（GOOD）
- stale    超时：超过 max(15 s, 3 × 预期周期) 没有新值（和孪生 / 总览的离线判定同一阈值）
- offline  断线：网关离线；或超过 max(60 s, 3 × 预期周期) 没有有效值（= 告警「测点无数据」阈值）；
           或最新读数质量码为 BAD_OPEN（4–20 mA 断线）/ BAD_OVER（超量程）/ BAD_COMM 等通讯失败
           （BAD_COMM 容错：最近 3 个周期——最新这条 BAD_COMM 所在周期和它之前 2 个周期——里有过有效值，按偶发丢帧处理，
           不判「通讯失败」，照常按最近有效值的新旧判 ok / stale；连续 3 次失败当拍就判（网关连续失败 3 次后降频到 30 s，
           容错窗口必须在那之前收口）。只影响显示（实时监控页、AI 巡检 get_realtime），不改数据和告警）
- pending  未接入：测点已建好，网关还没上报过
越限（over = high / low）不是数据质量，是工况：只对 ok / stale 的有效值判，单独计数。
"""
from __future__ import annotations

from .device_types import keys, stale_s

STALE_MIN_S = 15
BAD_COMM_GRACE_CYCLES = 3   # 最近 3 个周期（含最新这条 BAD_COMM 所在周期）里有过有效值：不判「通讯失败」
QUALITY_NAME = {"ok": "正常", "stale": "超时", "offline": "断线", "pending": "未接入"}

# 测点显示名（point.name 为空时用）：DTSU666 三相表的各相量等
KEY_NAME = {
    "p_total": "有功功率", "p_a": "A 相有功", "p_b": "B 相有功", "p_c": "C 相有功", "q_total": "无功功率",
    "pf_total": "功率因数", "u": "电压", "i": "电流", "u_ab": "AB 线电压", "u_bc": "BC 线电压", "u_ca": "CA 线电压",
    "u_a": "A 相电压", "u_b": "B 相电压", "u_c": "C 相电压", "i_a": "A 相电流", "i_b": "B 相电流", "i_c": "C 相电流",
    "freq": "频率", "energy_imp_kwh": "正向有功电能", "energy_exp_kwh": "反向有功电能", "p_tank": "储气罐压力", "p_outlet": "出口压力",
    "temp_c": "温度", "rh_pct": "相对湿度", "p_atm_kpa": "大气压", "battery_pct": "电池电量",
    "rssi_dbm": "信号强度 RSSI", "snr_db": "信噪比 SNR", "power_on": "通电状态",
    "p_suction": "进口压力", "p_discharge": "出口压力",
}
# 卡片里默认展示的主要测点（其余折叠）；顺序即显示顺序
# 冷站键（11-12）：主机看供 / 回水温度 + %RLA，泵 / 塔看频率，流量计看瞬时流量，采集模块看母管温度 / 压差（实时页卡片默认展开这些）
PRIMARY_KEYS = ["p_tank", "p_outlet", "chw_supply_c", "chw_return_c", "cw_supply_c", "cw_return_c", "rla_pct", "dp_kpa", "flow_m3h", "p_total", "freq_hz", "i_a", "i", "u_a", "u", "pf_total", "energy_imp_kwh",
                "temp_c", "rh_pct", "p_atm_kpa", "power_on", "battery_pct", "rssi_dbm"]
BAD_OFFLINE = {"BAD_OPEN": "传感器断线（< 3.8 mA）", "BAD_OVER": "超量程（> 20.5 mA）", "BAD_COMM": "通讯失败",
               "BAD_CONFIG": "配置错误", "BAD": "读数无效"}


def point_name(key: str, name: str | None) -> str:
    if name and name != key:
        return name
    return KEY_NAME.get(key) or (keys().get(key, ("", ""))[1] or key)   # 按开关取：温控器新键开关开时显示字典里的名字


def stale_after_s(expected_interval_s: float | None) -> float:
    return max(STALE_MIN_S, 3 * float(expected_interval_s or 1))


def classify(*, status: str, quality: str | None, age_s: float | None, good_age_s: float | None,
             expected_interval_s: float | None, gateway_online: bool | None) -> dict:
    """一个测点的数据质量。age_s = 最新一条（任何质量）距今；good_age_s = 最新一条 GOOD 距今。"""
    if status == "pending":
        return {"q": "pending", "reason": "未接入"}
    off_s = stale_s(expected_interval_s)   # max(60, 3×周期)：和告警「测点无数据」同一阈值
    if gateway_online is False:
        return {"q": "offline", "reason": "网关离线"}
    if quality in BAD_OFFLINE and age_s is not None and age_s <= off_s and not _comm_blip(quality, age_s, good_age_s, expected_interval_s):
        return {"q": "offline", "reason": BAD_OFFLINE[quality]}
    if good_age_s is None or good_age_s > off_s:
        return {"q": "offline", "reason": "设备无应答" if age_s is None or age_s > off_s else BAD_OFFLINE.get(quality, "读数无效")}
    if good_age_s > stale_after_s(expected_interval_s):
        return {"q": "stale", "reason": f"未更新 {fmt_age(good_age_s)}"}
    return {"q": "ok", "reason": ""}


def _comm_blip(quality: str | None, age_s: float, good_age_s: float | None, expected_interval_s: float | None) -> bool:
    """偶发通讯失败：最新一条是 BAD_COMM，且最近 3 个周期里有过有效值——有效值比这条 BAD_COMM 早不到 2.5 个周期
    （两条的时间差 = good_age_s - age_s，和页面多久刷新、入库延迟无关；取 2.5 而不是 2，留出采样时间戳的毫秒抖动）。
    即容忍连续 1–2 次失败，第 3 次连续失败当拍就判——和网关 collector.FAIL_BACKOFF_N = 3（之后降频、失败不再每拍上报）对齐。
    只对 BAD_COMM：BAD_OPEN / BAD_OVER 是传感器真实状态、BAD_CONFIG 是配置错，照旧立即显示。"""
    if quality != "BAD_COMM" or good_age_s is None:
        return False
    return good_age_s - age_s < (BAD_COMM_GRACE_CYCLES - 0.5) * float(expected_interval_s or 1)


def fmt_age(s: float) -> str:
    s = int(s)
    return f"{s} s" if s < 120 else f"{s // 60} min" if s < 7200 else f"{s // 3600} h {s % 3600 // 60} min"


def check_limit(value: float | None, lim: dict | None) -> str | None:
    """越限：high / low / None。lim = {low?, high?}。"""
    if value is None or not lim:
        return None
    if lim.get("high") is not None and value > lim["high"]:
        return "high"
    if lim.get("low") is not None and value < lim["low"]:
        return "low"
    return None


def limits_for(key: str, device: dict, station_code: str, cfg: dict, rules: dict) -> dict | None:
    """测点上下限：config/point-limits.yaml 的 defaults（按 key）→ 推导项 → 站级覆盖（stations.{code}.{device:key 或 key}）。

    推导：压力 p_tank / p_outlet 下限 = 告警规则 pressure_low.min_mpa（含站级覆盖），上限 = 本站最高卸载设定 + margin；
    电表 p_total 上限 = 所计量空压机额定功率 × ratio。"""
    lim = dict((cfg.get("defaults") or {}).get(key) or {})
    der = cfg.get("derived") or {}
    if key in ("p_tank", "p_outlet"):
        pl = rules.get("pressure_low") or {}
        if pl.get("min_mpa") is not None and lim.get("low") is None:
            lim["low"] = float(pl["min_mpa"])
        if device.get("max_unload_mpa") and lim.get("high") is None:
            lim["high"] = round(float(device["max_unload_mpa"]) + float(der.get("pressure_high_margin_mpa", 0.05)), 3)
    if key == "p_total" and device.get("measures_rated_kw"):
        lim["high"] = round(float(device["measures_rated_kw"]) * float(der.get("power_high_ratio", 1.15)), 3)
    st = (cfg.get("stations") or {}).get(station_code) or {}
    for k in (key, f"{device.get('code')}:{key}"):
        if k in st:
            if st[k] is None:
                return None
            lim.update(st[k])
    return lim or None


# ---------------- 历史曲线 ----------------
# 粒度：≤ 2 h 原始（1 s 级）；≤ 2 天 1 min；≤ 10 天 15 min（telemetry_1m）；≤ 180 天 1 h（telemetry_1h）；更长 1 天（telemetry_1d）。
# 大范围一律走连续聚合，不拉原始。保留：原始 90 天、1m 25 个月、1h / 1d 永久（99i-telemetry-retention.sql）
BUCKETS = [(2 * 3600, 0), (2 * 86400, 60), (10 * 86400, 900), (180 * 86400, 3600), (None, 86400)]
MAX_RANGE_S = 3 * 366 * 86400     # 1h / 1d 聚合永久保留；曲线最长 3 年


def pick_bucket(span_s: float) -> int:
    """0 = 原始值；其余为秒。"""
    for lim, b in BUCKETS:
        if lim is None or span_s <= lim:
            return b
    return 86400


COARSE_BUCKETS = (60, 300, 900, 3600)


def coarsen_bucket(auto: int, want: int | None) -> int:
    """客户端可要求更粗的粒度（手机 24 h 用 5 分钟平均）；不在白名单或比自动粒度细时忽略。"""
    return want if want in COARSE_BUCKETS and want > auto else auto


def bucket_label(b: int) -> str:
    """图上标的聚合粒度：原始值 / 每 1 分钟平均 / 每 5 分钟平均 / 每 15 分钟平均 / 每 1 小时平均。"""
    return "原始值" if b == 0 else {60: "每 1 分钟平均", 300: "每 5 分钟平均", 900: "每 15 分钟平均", 3600: "每 1 小时平均", 86400: "每 1 天平均"}.get(b, f"每 {b} 秒平均")


def gap_threshold_ms(bucket_s: int, expected_interval_s: float | None) -> float:
    """相邻两个有效点间隔超过它就断开：原始值按测点超时阈值 max(15 s, 3×周期)；聚合按 1.5 个格（缺一个格就断开，Codex 6）。"""
    if bucket_s == 0:
        return stale_after_s(expected_interval_s) * 1000
    return max(1.5 * bucket_s, stale_after_s(expected_interval_s)) * 1000


def with_gaps(rows: list[list], gap_ms: float, t0_ms: int | None = None, t1_ms: int | None = None) -> tuple[list[list], list[list]]:
    """在间隔 > gap_ms 处插入 [t, None...] 断点（前端 connectNulls=false 就不会连线），并返回缺数区间 [[from, to], ...]
    （含开头 / 结尾缺数：t0_ms / t1_ms 给出时）。rows 按时间升序，每行第一个元素是 ms 时间戳。"""
    out, gaps = [], []
    width = len(rows[0]) if rows else 2
    prev = t0_ms
    for i, r in enumerate(rows):
        if prev is not None and r[0] - prev > gap_ms:
            gaps.append([prev, r[0]])
            if i > 0:
                out.append([prev + 1] + [None] * (width - 1))
        out.append(r)
        prev = r[0]
    if t1_ms is not None and prev is not None and t1_ms - prev > gap_ms:
        gaps.append([prev, t1_ms])
    if t1_ms is not None and prev is None and t0_ms is not None:
        gaps.append([t0_ms, t1_ms])
    return out, gaps


def series_stats(rows: list[list], unit: str | None, bucket_s: int, expected_interval_s: float | None = 1) -> dict:
    """统计行：最小 / 均值 / 最大（聚合时 min / max 用聚合里的最小 / 最大列）；功率（kW）另给区间电量：
    聚合 = Σ 均值 × 该格有效时长（第 5 列，缺省整格）；原始 = 相邻有效样本间隔积分，上限 = 测点超时阈值，遇到无效值断开（Codex 7）。"""
    vals = [r for r in rows if r[1] is not None]
    if not vals:
        return {"min": None, "avg": None, "max": None, "n": 0}
    lo = min((r[2] if len(r) > 2 and r[2] is not None else r[1]) for r in vals)
    hi = max((r[3] if len(r) > 3 and r[3] is not None else r[1]) for r in vals)
    avg = sum(r[1] for r in vals) / len(vals)
    out = {"min": lo, "avg": avg, "max": hi, "n": len(vals)}
    if unit == "kW":
        if bucket_s:
            out["kwh"] = sum(r[1] * (r[4] if len(r) > 4 and r[4] is not None else bucket_s) for r in vals) / 3600
        else:
            cap = stale_after_s(expected_interval_s)
            kwh = 0.0
            for i in range(len(rows) - 1):
                if rows[i][1] is None:
                    continue
                kwh += rows[i][1] * min((rows[i + 1][0] - rows[i][0]) / 1000, cap)
            out["kwh"] = kwh / 3600
    return out


# ---------------- 告警 ----------------
# 告警 → 详情里画哪条曲线（device:key；site: 开头是站级虚拟点）
def alarm_points(rule: str, subject: str, ctx: dict) -> list[str]:
    """ctx = {"machines": {code: meter_code}, "pressure": "dev:key", "outlet": "dev:key", "devices": {code: [keys]}}"""
    if rule == "pressure_low":
        return [ctx.get("outlet") or "site:p_outlet"]
    if rule == "band_wide":
        return [ctx.get("pressure") or "site:p_tank"]
    if rule == "cycles_high":
        m = (ctx.get("machines") or {}).get(subject)
        return [f"{m}:p_total"] if m else ["site:p_total"]
    if rule == "sensor_open":
        if ":" in subject:
            return [subject]
        for dev, keys in (ctx.get("measured_by") or {}).items():
            if dev == subject:
                return keys[:1]
        return []
    if rule in ("point_stale", "lora_offline"):
        keys = (ctx.get("devices") or {}).get(subject) or []
        for k in ("p_total", "p_tank", "temp_c", "power_on", "rssi_dbm"):
            if k in keys:
                return [f"{subject}:{k}"]
        return [f"{subject}:{keys[0]}"] if keys else []
    if rule == "plug_off":
        return [f"{subject}:power_on"]
    if rule == "gateway_offline":
        return ["site:p_total"]
    return []
