"""预灌模拟历史 + 清除模拟历史（数据监控页，11-12）。

fill：用和实时模拟**同一套**物理模型（newco.simulator.Plant / newco.sim_lab.Bench）、同一份站点配置（site-*.yaml 的
simulator 段，含夜间低用气、泄漏真值、实验台球阀用气）离线快跑，读数经 pointmap 的 encode → decode（和网关一样的寄存器
量化、换算、质量码）后直接 COPY 进 telemetry：
  - 时间段：[本站第一条实时数据 − days, 本站第一条实时数据)，不和实时数据重叠；已经灌过（有 SIM_BACKFILL 行）就跳过
  - 每 emit_s 秒（缺省 10 s）一个样本（实时是 1 s）；诊断 / 曲线按相邻时间差积分，不依赖采样周期
  - LoRa 测点按上报周期（60 s / 30 s）+ 3.5% 丢包；插座每 10 s
  - 电能表读数整体平移，使最后一个灌入值接上实时第一条（不出现跳变）
  - 所有灌入行 time_quality = 'SIM_BACKFILL'（实时行是 SYNCED），以后可以按它精确删除
  - 灌完：补算 telemetry_1m 连续聚合；清空本站 diag_hourly，让诊断任务按 14 天重算小时聚合
purge：删除某站的模拟数据（接真设备前用）：--backfill-only 只删灌入的；否则删 --before（缺省现在）之前本站全部时序、
  诊断小时聚合 / 结果和告警（实验台模拟和真机共用同一个站和测点，切换前必须清掉，不能混进实测基线）。

用法（服务器上，scripts/sim-history.sh 包了一层）：
  python -m newco.backfill fill st-demo-01 st-demo-02 st-lab-01 [--days 14] [--emit-s 10]
  python -m newco.backfill purge st-lab-01 [--backfill-only] [--before 2026-11-20T09:00+08:00] [--yes]
数据库账号需要写权限（postgres）：环境变量 DB_HOST / DB_NAME / DB_USER / DB_PASSWORD。
"""
from __future__ import annotations

import argparse
import logging
import math
import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone

from .pointmap import GOOD, decode, encode, load_site

log = logging.getLogger("backfill")
MARK = "SIM_BACKFILL"
SITES = {"st-demo-01": "config/site-sim.yaml", "st-demo-02": "config/site-sim-02.yaml", "st-lab-01": "config/site-lab.yaml",
         "st-chiller-01": "config/site-chiller.yaml"}


def _q(t, p, v):
    """和网关一样：物理量 → 寄存器 → 换算值 + 质量码。"""
    return decode(t, p, encode(t, p, v))


def gen_station(site, t0: float, t1: float, emit_s: float, seed: int = 7):
    """产出 (epoch 秒, device_id, key, value, quality)。按站点配置选择模型。"""
    if site.simulator.get("kind") == "chiller_plant":   # 冷站（显式分派，Codex 12）
        yield from _gen_chiller(site, t0, t1, emit_s, seed)
    elif site.simulator.get("compressors"):
        yield from _gen_plant(site, t0, t1, emit_s, seed)
    else:
        yield from _gen_bench(site, t0, t1, emit_s, seed)


def _gen_plant(site, t0, t1, emit_s, seed):
    from .simulator import Plant, meter_values, warm_up
    cfg = site.simulator
    rng = random.Random(seed)
    plant = Plant(cfg, rng)
    plant.clock0 = t0
    warm_up(plant, float(cfg.get("warmup_s", 900)), cfg["step_s"])
    plant.clock0 = t0
    dt = cfg["step_s"]
    by_meter = {c.meter: c for c in plant.comps}
    n_per = max(1, round(emit_s / dt))
    k = 0
    while plant.clock0 + plant.t < t1:
        plant.step(dt)
        k += 1
        if k % n_per:
            continue
        ts = plant.clock0 + plant.t
        for dev in site.devices:
            t = dev.template
            if dev.id in by_meter:
                vals = meter_values(by_meter[dev.id], plant.p, rng)
            else:
                drop = cfg["outlet_drop_mpa"] * (1 + plant.demand / 10)
                vals = {"p_tank": plant.p + rng.gauss(0, 0.001), "p_outlet": plant.p - drop + rng.gauss(0, 0.001)}
            for key, v in vals.items():
                if key in t.points:
                    val, q = _q(t, t.points[key], v)
                    yield ts, dev.id, key, val, q


def _gen_chiller(site, t0, t1, emit_s, seed):
    """冷站：newco.sim_chiller.ChillerPlant 同一模型离线快跑（步长 5 s，实时 1 s；冷站时间常数是分钟级）。"""
    from .sim_chiller import ChillerPlant, warm_up
    cfg = site.simulator
    plant = ChillerPlant(cfg, random.Random(seed), clock0=t0)
    warm_up(plant, float(cfg.get("warmup_s", 1800)), 5.0)
    dt = 5.0
    n_per = max(1, round(emit_s / dt))
    k = 0
    while plant.clock0 + plant.t < t1:
        plant.step(dt)
        k += 1
        if k % n_per:
            continue
        ts = plant.clock0 + plant.t
        vals = plant.readings()
        for dev in site.devices:
            t = dev.template
            for key, v in (vals.get(dev.id) or {}).items():
                if key in t.points:
                    val, q = _q(t, t.points[key], v)
                    yield ts, dev.id, key, val, q


class _NoFaults:
    def get(self, k, default=None):
        return default


def _gen_bench(site, t0, t1, emit_s, seed):
    from .sim_lab import Bench
    cfg = site.simulator
    rng = random.Random(seed)
    b = Bench(cfg, rng, _NoFaults())
    b.clock0 = t0
    dt = 0.5                       # 实时 0.2 s；离线 0.5 s 够画曲线（充气约 50 s）
    for _ in range(int(float(cfg.get("warmup_s", 300)) / dt)):
        b.step(dt)
    b.clock0, b.t = t0, 0.0
    lora = [d for d in site.devices if d.template.transport == "lorawan"]
    nxt = {d.id: t0 + rng.uniform(0, float(d.template.params.get("report_interval_s", 60))) for d in lora}
    rssi = {d.id: float(d.params.get("rssi0", -75.0)) for d in lora}
    batt = 97.0
    n_per = max(1, round(emit_s / dt))
    k = 0
    while b.clock0 + b.t < t1:
        b.step(dt)
        k += 1
        ts = b.clock0 + b.t
        for d in lora:             # 推送型：按上报周期 + 丢包
            if ts < nxt[d.id]:
                continue
            nxt[d.id] = ts + float(d.template.params.get("report_interval_s", 60)) + rng.uniform(-0.5, 0.5)
            if rng.random() * 100 < float((cfg.get("ug65") or {}).get("loss_pct", 3.5)):
                continue
            rssi[d.id] += rng.gauss(0, 1.5) + (float(d.params.get("rssi0", -75.0)) - rssi[d.id]) * 0.1
            r = round(rssi[d.id] + rng.gauss(0, 2))
            snr = round(max(-5.0, min(12.0, 8 + (r + 80) * 0.15 + rng.gauss(0, 1.2))), 1)
            e = b.env
            if d.template.params.get("decoder") == "milesight_em300":
                batt = max(1.0, batt - 0.0002)
                obj = {"temperature": round(e["t"] - 0.8, 1), "humidity": round((e["rh"] - 2) * 2) / 2, "battery": round(batt)}
            else:
                obj = {"modbus_chn_1": round(e["rh"] * 10), "modbus_chn_2": round(e["t"] * 10), "modbus_chn_3": round(e["pa"] * 10)}
            for p in d.template.points.values():
                f = p.field
                v = r if f == "_rssi" else snr if f == "_snr" else (obj.get(f) * (p.scale or 1) if obj.get(f) is not None else None)
                if v is not None:
                    yield ts, d.id, p.key, float(v), GOOD
        if k % n_per:
            continue
        for dev in site.devices:
            t = dev.template
            if t.transport == "lorawan":
                continue
            if t.name == "ddsu666":
                vals = b.meter()
            elif t.name == "waveshare_ai8ch":
                p1, p2 = b.manifold()
                vals = {"p_tank": p1 + rng.gauss(0, 0.0008), "p_outlet": p2 + rng.gauss(0, 0.0008)}
            elif t.name == "rika_thp":
                vals = {"temp_c": b.env["t"], "rh_pct": b.env["rh"], "p_atm_kpa": b.env["pa"]}
            elif t.name == "xiaomi_plug4":
                yield ts, dev.id, "power_on", 1.0, GOOD
                continue
            else:
                continue
            for key, v in vals.items():
                if key in t.points:
                    val, q = _q(t, t.points[key], v)
                    yield ts, dev.id, key, val, q


def _connect():
    import psycopg
    from psycopg.conninfo import make_conninfo
    return psycopg.connect(make_conninfo(host=os.environ.get("DB_HOST", "db"), dbname=os.environ.get("DB_NAME", "newco"),
                                         user=os.environ.get("DB_USER", "postgres"), password=os.environ.get("DB_PASSWORD", "")),
                           autocommit=True)


def _points(c, code: str) -> tuple[str, dict[tuple[str, str], int]]:
    row = c.execute("SELECT id, tenant_id FROM station WHERE code = %s", (code,)).fetchone()
    if not row:
        raise SystemExit(f"unknown station {code}")
    pts = {(r[0], r[1]): r[2] for r in c.execute(
        "SELECT d.code, p.key, p.id FROM point p JOIN device d ON d.id = p.device_id WHERE d.station_id = %s", (row[0],)).fetchall()}
    return row[1], pts


def _refresh(c, t0, t1, tries: int = 6) -> None:
    """补算 telemetry_1m；和后台刷新策略撞上（LockNotAvailable）就等一会儿重试。"""
    import psycopg
    for i in range(tries):
        try:
            c.execute("CALL refresh_continuous_aggregate('telemetry_1m', %s, %s)", (t0, t1))
            return
        except psycopg.errors.LockNotAvailable:
            log.info("1 min 聚合正被后台刷新，%d s 后重试", 20)
            time.sleep(20)
    raise RuntimeError("telemetry_1m 补算失败（一直有并发刷新）")


# 点集 90 天内最早的非预灌行：每点 ORDER BY time LIMIT 1 走 (point_id, time) 索引再取 min（同 diag_task.FIRST_TIME_SQL；
# min(time) WHERE point_id = ANY(..) 在点没数据时会扫完全部 chunk）。点集为空 / 没数据返回 NULL。
FIRST_REAL_SQL = ("SELECT min(s.t) FROM unnest(%s::int[]) AS p(id) CROSS JOIN LATERAL ("
                  "SELECT time AS t FROM telemetry WHERE point_id = p.id AND time > now() - interval '90 days' "
                  "AND time_quality <> %s ORDER BY time LIMIT 1) s")


def fill(codes: list[str], days: float, emit_s: float, energy_only: bool = False) -> None:
    """energy_only：只重写本站预灌的电能表行（先删 SIM_BACKFILL 的 energy_imp_kwh，再按同一随机种子重跑写入）。"""
    if emit_s < 5:
        raise SystemExit("emit_s 至少 5 s（14 天 1 s 一点约 6 千万行，电能行全放内存也会超出容器内存）")
    c = _connect()
    for code in codes:
        site = load_site(SITES[code])
        tenant, pts = _points(c, code)
        ids = list(pts.values())
        e_ids = [pid for (dev, key), pid in pts.items() if key == "energy_imp_kwh"]
        if energy_only:
            span = c.execute("SELECT min(time), max(time) FROM telemetry WHERE point_id = ANY(%s) AND time_quality = %s",
                             (ids, MARK)).fetchone()
            if span[0] is None:
                log.info("%s: 没有预灌数据，跳过", code)
                continue
            n = c.execute("DELETE FROM telemetry WHERE point_id = ANY(%s) AND time_quality = %s", (e_ids, MARK)).rowcount
            log.info("%s: 删除预灌电能行 %d，重新生成", code, n)
        elif c.execute("SELECT EXISTS (SELECT 1 FROM telemetry WHERE point_id = ANY(%s) AND time_quality = %s "
                       "AND time > now() - interval '90 days')", (ids, MARK)).fetchone()[0]:
            log.info("%s: 已有预灌数据，跳过（先 purge --backfill-only 再重灌）", code)
            continue
        first = c.execute(FIRST_REAL_SQL, (ids, MARK)).fetchone()[0] or datetime.now(timezone.utc)
        t1 = first.timestamp() - 1
        t0 = t1 - days * 86400
        # 电能表：灌入序列整体平移，接上实时第一条
        e_first = {k: v for k, v in c.execute(
            "SELECT d.code, (SELECT value FROM telemetry t WHERE t.point_id = p.id AND quality = 'GOOD' AND time_quality <> 'SIM_BACKFILL' "
            "  ORDER BY time LIMIT 1) "
            "FROM point p JOIN device d ON d.id = p.device_id WHERE p.id = ANY(%s) AND p.key = 'energy_imp_kwh'",
            (ids,)).fetchall()}
        log.info("%s: %s → %s（%.1f 天，每 %g s）", code, datetime.fromtimestamp(t0, timezone.utc).isoformat(),
                 first.isoformat(), days, emit_s)
        started = time.time()
        # 流式写入（14 天约 640 万行，不能全放内存）；电能表行先攒着，算好平移量再写
        energy, n = [], 0
        with c.cursor().copy("COPY telemetry (time, tenant_id, point_id, value, quality, time_quality) FROM STDIN") as cp:
            for ts, dev, key, v, q in gen_station(site, t0, t1, emit_s):
                pid = pts.get((dev, key))
                if pid is None:
                    continue
                if key == "energy_imp_kwh":
                    energy.append((ts, dev, pid, v, q))
                    continue
                if energy_only:
                    continue
                cp.write_row((datetime.fromtimestamp(ts, timezone.utc), tenant, pid,
                              None if v is None or (isinstance(v, float) and math.isnan(v)) else v, q, MARK))
                n += 1
            e_last, e_min = {}, {}
            for ts, dev, pid, v, q in energy:
                if q == GOOD and v is not None:
                    e_last[dev] = v
                    e_min[dev] = min(e_min.get(dev, v), v)
            # 平移让最后一个灌入值接上实时第一条；若平移后会出现负读数（灌入期间用电 > 实时首值），不平移，
            # 保留模拟器自然读数，切换处相当于一次「换表 / 清零」——差分计算把回退当分段，不会算错（Codex 2：不能逐点截零）
            shift = {}
            for dev in e_last:
                sft = (e_first[dev] - e_last[dev]) if e_first.get(dev) is not None else 0.0
                shift[dev] = sft if e_min[dev] + sft >= 0 else 0.0
            for ts, dev, pid, v, q in energy:
                cp.write_row((datetime.fromtimestamp(ts, timezone.utc), tenant, pid,
                              None if v is None else v + shift.get(dev, 0.0), q, MARK))
                n += 1
        if energy_only:
            _refresh(c, datetime.fromtimestamp(t0, timezone.utc) - timedelta(minutes=1), first + timedelta(minutes=1))
            log.info("%s: 电能行重写 %d 行", code, n)
            continue
        c.execute("UPDATE point SET status = 'active' WHERE id = ANY(%s) AND status = 'pending' "
                  "AND EXISTS (SELECT 1 FROM telemetry t WHERE t.point_id = point.id)", (ids,))
        log.info("%s: 写入 %d 行，用时 %.0f s；补算 1 min 聚合…", code, n, time.time() - started)
        _refresh(c, datetime.fromtimestamp(t0, timezone.utc) - timedelta(minutes=1), first + timedelta(minutes=1))
        c.execute("DELETE FROM diag_hourly WHERE station_id = (SELECT id FROM station WHERE code = %s)", (code,))
        log.info("%s: 完成（diag_hourly 已清空，诊断任务下一轮按 14 天重算）", code)


def purge(code: str, backfill_only: bool, before: datetime | None) -> int:
    c = _connect()
    _, pts = _points(c, code)
    ids = list(pts.values())
    sid = c.execute("SELECT id FROM station WHERE code = %s", (code,)).fetchone()[0]
    if backfill_only:
        n = c.execute("DELETE FROM telemetry WHERE point_id = ANY(%s) AND time_quality = %s", (ids, MARK)).rowcount
    else:
        before = before or datetime.now(timezone.utc)
        n = c.execute("DELETE FROM telemetry WHERE point_id = ANY(%s) AND time < %s", (ids, before)).rowcount
        c.execute("DELETE FROM diag_result WHERE station_id = %s AND computed_at < %s", (sid, before))
        c.execute("DELETE FROM alarm WHERE station_id = %s AND started_at < %s", (sid, before))
    c.execute("DELETE FROM diag_hourly WHERE station_id = %s", (sid,))
    _refresh(c, None, datetime.now(timezone.utc))
    log.info("%s: 删除 %d 行时序%s", code, n, "（只删预灌）" if backfill_only else f"（{before.isoformat()} 之前的全部数据、诊断、告警）")
    return n


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    ap = argparse.ArgumentParser(prog="python -m newco.backfill")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fill")
    f.add_argument("stations", nargs="+", choices=sorted(SITES))
    f.add_argument("--days", type=float, default=14)
    f.add_argument("--emit-s", type=float, default=10)
    f.add_argument("--energy-only", action="store_true", help="只重写预灌的电能表行（修正平移）")
    p = sub.add_parser("purge")
    p.add_argument("station")
    p.add_argument("--backfill-only", action="store_true")
    p.add_argument("--before", help="ISO 时间（带时区），缺省现在")
    p.add_argument("--yes", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "fill":
        fill(a.stations, a.days, a.emit_s, a.energy_only)
    else:
        before = datetime.fromisoformat(a.before) if a.before else None
        if not a.yes:
            what = "预灌模拟历史" if a.backfill_only else f"{(before or datetime.now(timezone.utc)).isoformat()} 之前的全部时序、诊断、告警"
            if input(f"删除 {a.station} 的{what}？输入站 code 确认：").strip() != a.station:
                sys.exit("已取消")
        purge(a.station, a.backfill_only, before)


if __name__ == "__main__":
    main()
