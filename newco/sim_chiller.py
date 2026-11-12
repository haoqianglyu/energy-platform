"""冷站模拟器（1 号冷站 st-chiller-01）：2 台螺杆冷水机组 + 冷冻泵 ×2 + 冷却泵 ×2（变频，一机一泵）+ 横流冷却塔 ×2（塔水母管、
风机同频）+ 分集水器 + 末端负荷，Modbus TCP 输出（机组控制器 / 变频器 / 电磁流量计 / 8CH 温度 / 室外温湿度 / 电表，15 个从站）。
方案 docs/platform-plan/冷站模拟方案.md（v2，按 Fable + Codex 审稿改）。参数全在 config/site-chiller.yaml:simulator。

物理（能量闭合，Codex 8）：
  气象      夏季设计日：T = mean + jitter(日期) + amp·sin(2π(h − 9)/24)，RH 反相；湿球按 Stull (2011)
  负荷      工作日小时曲线 × (1 + coef·(T − 30)) × (1 + OU 噪声)，一阶滞后 tau_s；周末 = 基荷 + 35 % × 舒适部分
  台数      1 台 PLR > 90 % 持续 10 min 或供水 > 设定 + 1 K 持续 5 min → 加机；2 台平均 < 40 % 持续 15 min → 减机（停累计运行时间长的）；
            最短运行 / 停机 30 min；新开主机 5 min 内线性加载；故障主机立即停，备机不受最短停机限制
  冷冻水    一机一泵；泵按最不利环路压差 100 kPa 变频，等效需求流量 = Q / (1.163 × 5 K)，频率下限 42 Hz（问题 ①：
            部分负荷时大流量小温差）；压差在贴下限时高于设定（阀门节流）；泵停 → 对应主机断流跳机（故障码 101）
  主机      能力 = 额定 × (1 − 1 %/K × (冷却水供水 − 32))，加载期按 ramp 折减；供水按设定 7 ℃，能力不足时供水上升；
            COP = cop_ref × f(PLR) × (1 − 2.5 %/K × (T_cws − 32) − 2.5 %/K × (冷凝趋近 − 1.6)) × (1 + 3 %/K × (T_chws − 7))
            冷凝散热 = 制冷量 + 主机功率；CH-1 冷凝器结垢（趋近温差 3.6 K，问题 ③）
  冷却水    一机一泵，按冷却水温差 5 K 变频（下限 35 Hz）；母管按流量混温
  冷却塔    任一主机运行 → 两塔都开、风机同频；PI 控制母管供水 = 湿球 + 4 K（下限 24 ℃）；
            逼近度_i = design × (散热比)^0.6 × (风量比)^−0.7 × foul_i（CT-2 foul 1.6：同频下出水比 CT-1 高约 1.5–2 K，问题 ②）
  功率      泵 / 风机 = 50 Hz 输入功率 × (f/50)^3（配置给的已是输入功率，不再除效率，Codex 10）；总进线 = 分项 + 辅助 + 线损
  传感器    总管温度固定偏差 + 噪声；8CH 断线注入 → 0 mA

故障注入（SIM_FAULTS_PATH JSON，每秒重读）：python -m newco.sim_chiller fault chiller_trip=ch-2 | pump_trip=chwp-1 |
  fan_trip=ct-1 | sensor_open=chw_supply_c | silent=1 | clear | show
运行：python -m newco.sim_chiller [config/site-chiller.yaml]；环境 SIM_SPEED、SIM_STATE_PATH、SIM_FAULTS_PATH
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import random
import sys
import time
from datetime import datetime
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo

from .psychro import wet_bulb_stull
from .pointmap import encode, load_site

log = logging.getLogger("sim_chiller")
REG_SPACE = 0x4100
K_W = 1.163           # kW per (m³/h · K)：ρ = 1000 kg/m³、c_p = 4.186 kJ/(kg·K)


def interp(pts, x):
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


class Faults:
    def __init__(self, path: Path | None):
        self.path, self.d, self.mtime = path, {}, None

    def reload(self) -> None:
        if not self.path:
            return
        try:
            m = self.path.stat().st_mtime
        except OSError:
            self.d, self.mtime = {}, None
            return
        if m != self.mtime:
            try:
                self.d, self.mtime = json.loads(self.path.read_text() or "{}"), m
                log.warning("faults now %s", self.d)
            except ValueError:
                pass

    def has(self, k: str, ident: str | None = None) -> bool:
        v = self.d.get(k)
        if ident is None:
            return bool(v)
        return ident in (v if isinstance(v, list) else [v])


class NoFaults(Faults):
    def __init__(self):
        super().__init__(None)


class Unit:
    """可落盘的简单状态对象。"""
    _keys: tuple = ()

    def dump(self):
        return {k: getattr(self, k) for k in self._keys}

    def load(self, d):
        for k in self._keys:
            if k in d:
                setattr(self, k, d[k])


class Chiller(Unit):
    _keys = ("run", "ramp", "since", "runtime_s", "starts", "energy", "fault", "fault_code",
             "t_sup", "t_ret", "t_cws", "t_cwr", "q", "p")

    def __init__(self, c: dict):
        self.cfg = c
        self.id, self.meter, self.chwp, self.cwp = c["id"], c["meter"], c["chwp"], c["cwp"]
        self.cap, self.cop_ref, self.cond_app = float(c["cap_kw"]), float(c["cop_ref"]), float(c.get("cond_approach_k", 1.6))
        self.run, self.ramp, self.since = 0, 0.0, -1e9
        self.runtime_s = 3600.0 * (2052 if self.id.endswith("1") else 2047)
        self.starts, self.energy = 140 if self.id.endswith("1") else 128, 182000.0 if self.id.endswith("1") else 171500.0
        self.fault, self.fault_code = 0, 0
        self.t_sup = self.t_ret = 12.0
        self.t_cws = self.t_cwr = 30.0
        self.q = self.p = 0.0
        self.f_chw = self.f_cw = 0.0      # 本机支路流量（专用泵）
        self.plr = 0.0


class Drive(Unit):
    _keys = ("run", "f", "energy", "fault")

    def __init__(self, did: str, energy0: float):
        self.id, self.run, self.f, self.energy, self.fault, self.p = did, 0, 0.0, energy0, 0, 0.0


class ChillerPlant:
    def __init__(self, cfg: dict, rng: random.Random, faults: Faults | None = None, clock0: float | None = None):
        self.c, self.rng, self.faults = cfg, rng, faults or NoFaults()
        self.tz = ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))
        self.clock0 = time.time() if clock0 is None else clock0
        self.t = 0.0
        self.chillers = [Chiller(x) for x in cfg["chillers"]]
        e0 = {"chwp": 38000.0, "cwp": 35000.0, "ct": 9000.0}
        self.pumps = {}
        for ch in self.chillers:
            self.pumps[ch.chwp] = Drive(ch.chwp, e0["chwp"] + self.rng.uniform(0, 3000))
            self.pumps[ch.cwp] = Drive(ch.cwp, e0["cwp"] + self.rng.uniform(0, 3000))
        tw = cfg["towers"]
        self.towers = [dict(u) for u in tw["units"]]
        self.fans = {u["id"]: Drive(u["id"], e0["ct"] + self.rng.uniform(0, 800)) for u in self.towers}
        self.t_ct = {u["id"]: 28.0 for u in self.towers}
        self.q_load = 600.0
        self.noise = {"load": 0.0, "t": 0.0, "rh": 0.0}
        self.fan_f = 30.0
        self.timers = {"up": 0.0, "up_t": 0.0, "down": 0.0}
        self.vol = {"chw": 1.84e6, "cw": 2.21e6}
        self.e_main = 512000.0
        self.e_meter = {ch.meter: ch.energy for ch in self.chillers}
        # 当前值（读数）
        self.f_chw = self.f_cw = 0.0
        self.t_chws_hdr = self.t_chwr_hdr = 12.0
        self.t_cws_hdr = self.t_cwr_hdr = 30.0
        self.dp = 0.0
        self.p_main = 0.0
        self.wx = {"t": 30.0, "rh": 70.0, "wb": 26.0}

    # ---------------- 时间 / 气象 / 负荷 ----------------
    def now(self) -> datetime:
        return datetime.fromtimestamp(self.clock0 + self.t, self.tz)

    def weather(self, dt: float) -> dict:
        w = self.c["weather"]
        now = self.now()
        h = now.hour + now.minute / 60 + now.second / 3600
        jit = random.Random(now.toordinal() * 7919 + 13).uniform(-1, 1) * float(w.get("day_jitter", 1.5))
        s = math.sin(2 * math.pi * (h - 9) / 24)
        a = math.exp(-dt / 600)   # OU 噪声
        self.noise["t"] = self.noise["t"] * a + self.rng.gauss(0, 0.35) * math.sqrt(1 - a * a)
        self.noise["rh"] = self.noise["rh"] * a + self.rng.gauss(0, 2.0) * math.sqrt(1 - a * a)
        t = w["t_mean"] + jit + w["t_amp"] * s + self.noise["t"]
        rh = clamp(w["rh_mean"] - w["rh_amp"] * s - jit * 1.5 + self.noise["rh"], 35, 98)
        self.wx = {"t": t, "rh": rh, "wb": wet_bulb_stull(t, rh)}
        return self.wx

    def load_target(self) -> float:
        L = self.c["load"]
        now = self.now()
        h = now.hour + now.minute / 60
        q = interp(L["weekday"], h)
        if now.weekday() >= 5:
            q = L["base_kw"] + max(0.0, q - L["base_kw"]) * L.get("weekend_comfort", 0.35)
        return q * (1 + L.get("temp_coef", 0.025) * (self.wx["t"] - 30))

    # ---------------- 一步 ----------------
    def step(self, dt: float) -> None:
        self.t += dt
        self.faults.reload()
        c = self.c
        wx = self.weather(dt)
        L = c["load"]
        a = math.exp(-dt / 300)
        self.noise["load"] = self.noise["load"] * a + self.rng.gauss(0, L.get("noise", 0.03)) * math.sqrt(1 - a * a)
        tgt = self.load_target() * (1 + self.noise["load"])
        self.q_load += (tgt - self.q_load) * min(1.0, dt / float(L.get("tau_s", 900)))
        self._faults()
        self._staging(dt)
        self._water(dt, wx)
        self._counters(dt)

    def _faults(self):
        F = self.faults
        for ch in self.chillers:
            pump_bad = F.has("pump_trip", ch.chwp) or F.has("pump_trip", ch.cwp)
            if F.has("chiller_trip", ch.id):
                ch.fault, ch.fault_code = 1, 103
            elif pump_bad and (ch.run or ch.fault_code == 101):
                ch.fault, ch.fault_code = 1, 101
            elif ch.fault and not F.has("chiller_trip", ch.id) and not pump_bad:
                ch.fault, ch.fault_code = 0, 0     # 故障消除后自动复位（真机要人工复位）
            if ch.fault and ch.run:
                ch.run, ch.ramp, ch.since = 0, 0.0, self.t
        for d in list(self.pumps.values()) + list(self.fans.values()):
            d.fault = 1 if F.has("pump_trip", d.id) or F.has("fan_trip", d.id) else 0

    def _staging(self, dt: float):
        s, sp = self.c["staging"], float(self.c["chw_sp"])
        run = [ch for ch in self.chillers if ch.run]
        avail = [ch for ch in self.chillers if not ch.run and not ch.fault]
        tm = self.timers

        def start(ch):
            ch.run, ch.ramp, ch.since, ch.starts = 1, 0.0, self.t, ch.starts + 1
            log.info("start %s (load %.0f kW)", ch.id, self.q_load)

        if not run and avail:
            start(min(avail, key=lambda x: x.runtime_s))
            return
        if len(run) == 1 and avail:
            ch = run[0]
            tm["up"] = tm["up"] + dt if ch.plr * 100 > s["up_load_pct"] else 0.0
            tm["up_t"] = tm["up_t"] + dt if ch.t_sup > sp + s["up_temp_k"] else 0.0
            nxt = min(avail, key=lambda x: x.runtime_s)
            if (tm["up"] >= s["up_s"] or tm["up_t"] >= s["up_temp_s"]) and self.t - nxt.since >= s["min_off_s"]:
                start(nxt)
                tm["up"] = tm["up_t"] = 0.0
        elif len(run) == 2:
            avg = sum(ch.plr for ch in run) / 2 * 100
            tm["down"] = tm["down"] + dt if avg < s["down_load_pct"] else 0.0
            if tm["down"] >= s["down_s"] and all(self.t - ch.since >= s["min_run_s"] for ch in run):
                off = max(run, key=lambda x: x.runtime_s)
                off.run, off.ramp, off.since = 0, 0.0, self.t
                tm["down"] = 0.0
                log.info("stop %s (load %.0f kW)", off.id, self.q_load)
        for ch in self.chillers:
            if ch.run:
                ch.ramp = min(1.0, ch.ramp + dt / float(s.get("ramp_s", 300)))

    def _water(self, dt: float, wx: dict):
        c, rng = self.c, self.rng
        sp = float(c["chw_sp"])
        P, Wd = c["chwp"], c["cwp"]
        run = [ch for ch in self.chillers if ch.run]
        # ---- 冷冻水：泵（专用泵，随主机）----
        f_need_tot = self.q_load / (K_W * 5.0)
        for ch in self.chillers:
            pu = self.pumps[ch.chwp]
            pu.run = 1 if ch.run and not pu.fault else 0
        n = sum(1 for ch in run if self.pumps[ch.chwp].run)
        f_need_hz = 50 * (f_need_tot / max(n, 1)) / P["flow_50hz_m3h"]
        for ch in self.chillers:
            pu = self.pumps[ch.chwp]
            pu.f = clamp(f_need_hz, P["f_min"], 50) + rng.gauss(0, 0.03) if pu.run else 0.0
            ch.f_chw = P["flow_50hz_m3h"] * pu.f / 50 * (1 + rng.gauss(0, 0.003)) if pu.run else 0.0
            pu.p = P["p_50hz_kw"] * (pu.f / 50) ** 3 + 0.3 if pu.run else 0.0
        self.f_chw = sum(ch.f_chw for ch in self.chillers)
        f_act = clamp(f_need_hz, P["f_min"], 50)
        # 压差控制：泵能调时 = 设定；贴下限时末端阀门关小节流，压差高于设定（≈ 频率比^0.8，上限 1.6 倍）
        dp_tgt = P["dp_sp_kpa"] * min(1.6, (f_act / max(f_need_hz, 1.0)) ** 0.8) if n else 0.0
        self.dp += (dp_tgt - self.dp) * min(1.0, dt / 30) + (rng.gauss(0, 0.6) if n else 0.0)
        self.dp = max(0.0, self.dp)
        # ---- 主机：能力、制冷量、供水温度 ----
        t_cws = self.t_cws_hdr
        caps = {ch.id: ch.cap * (1 - 0.01 * (t_cws - 32)) * max(0.05, ch.ramp) if ch.run and ch.f_chw > 0 else 0.0
                for ch in self.chillers}
        tot_cap = sum(caps.values())
        q_del = min(self.q_load, tot_cap)
        short = max(0.0, self.q_load - tot_cap)
        t_sup_mix = sp
        for ch in self.chillers:
            if caps[ch.id] > 0:
                ch.q = q_del * caps[ch.id] / tot_cap
                ch.plr = ch.q / ch.cap
                rise = short * caps[ch.id] / tot_cap / (K_W * ch.f_chw)
                tgt = sp + rise + rng.gauss(0, 0.04)
                ch.t_sup += (tgt - ch.t_sup) * min(1.0, dt / 60)
            else:
                ch.q, ch.plr = 0.0, 0.0
        if self.f_chw > 0:
            t_sup_mix = sum(ch.t_sup * ch.f_chw for ch in self.chillers) / self.f_chw
            # 回水 = 供水 + 末端吸热（建筑实际得到的冷量 + 不足部分让回水更热）
            t_ret_tgt = t_sup_mix + (q_del + short * 0.5) / (K_W * self.f_chw)
        else:
            t_ret_tgt = self.t_chwr_hdr + (wx["t"] * 0.3 + 18 - self.t_chwr_hdr) * 0.001
        self.t_chwr_hdr += (t_ret_tgt - self.t_chwr_hdr) * min(1.0, dt / 120)
        self.t_chws_hdr = t_sup_mix if self.f_chw > 0 else self.t_chws_hdr + (self.t_chwr_hdr - self.t_chws_hdr) * min(1.0, dt / 1800)
        for ch in self.chillers:
            if ch.f_chw > 0:
                ch.t_ret = self.t_chwr_hdr
                ch.q = max(0.0, K_W * ch.f_chw * (ch.t_ret - ch.t_sup))   # 实际交换量（与读数一致）
                ch.plr = ch.q / ch.cap
            else:   # 停机：水不流动，慢慢回到机房温度附近
                ch.t_sup += (self.t_chwr_hdr + 1.0 - ch.t_sup) * min(1.0, dt / 1800)
                ch.t_ret += (self.t_chwr_hdr + 1.2 - ch.t_ret) * min(1.0, dt / 1800)
        # ---- 主机功率 ----
        cc, cw_coef = c.get("cop_cw_coef", 0.025), c.get("cop_chw_coef", 0.03)
        for ch in self.chillers:
            if ch.run and ch.q > 0:
                cop = ch.cop_ref * interp(c["plr_curve"], ch.plr) * (1 - cc * (t_cws - 32) - cc * (ch.cond_app - 1.6)) * (1 + cw_coef * (ch.t_sup - 7))
                ch.p = ch.q / max(cop, 1.5) + 1.5
            else:
                ch.p = 0.6 if not ch.run else 1.5   # 控制器 / 油加热待机
        # ---- 冷却水：泵、母管、塔 ----
        rej = {}
        for ch in self.chillers:
            pu = self.pumps[ch.cwp]
            pu.run = 1 if ch.run and not pu.fault else 0
            q_rej = ch.q + ch.p - (1.5 if ch.run else 0.6)
            rej[ch.id] = max(0.0, q_rej) if ch.run else 0.0
            need = rej[ch.id] / (K_W * Wd["dt_k"])
            pu.f = clamp(50 * need / Wd["flow_50hz_m3h"], Wd["f_min"], 50) + rng.gauss(0, 0.03) if pu.run else 0.0
            ch.f_cw = Wd["flow_50hz_m3h"] * pu.f / 50 * (1 + rng.gauss(0, 0.003)) if pu.run else 0.0
            pu.p = Wd["p_50hz_kw"] * (pu.f / 50) ** 3 + 0.3 if pu.run else 0.0
            if ch.run and ch.f_cw <= 0:   # 冷却泵故障：高压保护跳机
                ch.fault, ch.fault_code, ch.run = 1, 102, 0
        self.f_cw = sum(ch.f_cw for ch in self.chillers)
        T = c["towers"]
        on = self.f_cw > 0
        q_rej_tot = sum(rej.values())
        sp_cw = max(wx["wb"] + T["approach_sp_k"], T["t_out_min"])
        if on:   # 两塔风机同频，PI 控制母管供水温度
            err = self.t_cws_hdr - sp_cw
            self.fan_f = clamp(self.fan_f + (err * 1.2) * dt / 10, T["f_min"], 50)
        flows = {u["id"]: self.f_cw / len(self.towers) for u in self.towers}
        for u in self.towers:
            fan = self.fans[u["id"]]
            fan.run = 1 if on and not fan.fault else 0
            fan.f = self.fan_f + rng.gauss(0, 0.05) if fan.run else 0.0
            fan.p = T["fan_p_50hz_kw"] * (fan.f / 50) ** 3 + 0.1 if fan.run else 0.0
            if on:
                r = max(0.05, q_rej_tot / len(self.towers) / T["design_q_kw"])
                air = max(0.12, fan.f / 50) if fan.run else 0.12   # 风机停：只剩自然通风
                app = T["design_approach_k"] * r ** 0.6 * air ** -0.7 * float(u.get("foul", 1.0))
                tgt = wx["wb"] + app
            else:
                tgt = wx["wb"] + 1.5 + (wx["t"] - wx["wb"]) * 0.2
            self.t_ct[u["id"]] += (tgt - self.t_ct[u["id"]]) * min(1.0, dt / 150)
        t_mix = sum(self.t_ct[k] * flows[k] for k in flows) / self.f_cw if on else self.t_cws_hdr + (
            sum(self.t_ct.values()) / len(self.t_ct) - self.t_cws_hdr) * min(1.0, dt / 900)
        self.t_cws_hdr = t_mix
        for ch in self.chillers:
            if ch.f_cw > 0:
                ch.t_cws = self.t_cws_hdr
                ch.t_cwr = ch.t_cws + rej[ch.id] / (K_W * ch.f_cw)
            else:
                ch.t_cws += (self.t_cws_hdr - ch.t_cws) * min(1.0, dt / 1800)
                ch.t_cwr += (self.t_cws_hdr + 0.5 - ch.t_cwr) * min(1.0, dt / 1800)
        self.t_cwr_hdr = (sum(ch.t_cwr * ch.f_cw for ch in self.chillers) / self.f_cw) if on else \
            self.t_cwr_hdr + (self.t_cws_hdr + 0.5 - self.t_cwr_hdr) * min(1.0, dt / 900)
        # ---- 总进线 ----
        sub = sum(ch.p for ch in self.chillers) + sum(d.p for d in self.pumps.values()) + sum(d.p for d in self.fans.values())
        self.p_main = (sub + c.get("aux_kw", 3.0)) * (1 + c.get("line_loss", 0.015))

    def _counters(self, dt: float):
        h = dt / 3600
        for ch in self.chillers:
            ch.energy += ch.p * h
            if ch.run:
                ch.runtime_s += dt
        for d in list(self.pumps.values()) + list(self.fans.values()):
            d.energy += d.p * h
        self.vol["chw"] += self.f_chw * h
        self.vol["cw"] += self.f_cw * h
        self.e_main += self.p_main * h

    # ---------------- 读数 ----------------
    def readings(self) -> dict[str, dict[str, float]]:
        rng, c = self.rng, self.c
        n = lambda s: rng.gauss(0, s)   # noqa: E731
        bias = c.get("sensor_bias", {})
        out: dict[str, dict[str, float]] = {}
        for ch in self.chillers:
            plr = ch.plr if ch.run else 0.0
            out[ch.id] = {
                "run": ch.run, "fault": ch.fault, "fault_code": ch.fault_code,
                "rla_pct": (100 * (ch.p / 180.0) ** 0.9 + n(0.3)) if ch.run else 0.0,
                "chw_supply_c": ch.t_sup + n(0.03), "chw_return_c": ch.t_ret + n(0.03),
                "cw_supply_c": ch.t_cws + n(0.03), "cw_return_c": ch.t_cwr + n(0.03),
                "chw_sp_c": float(c["chw_sp"]),
                "evap_sat_c": ch.t_sup - (0.4 + 1.4 * plr) + n(0.05) if ch.run else ch.t_sup - 0.2,
                "cond_sat_c": ch.t_cwr + ch.cond_app * max(0.35, plr) + n(0.05) if ch.run else ch.t_cwr + 0.2,
                "discharge_c": (ch.t_cwr + ch.cond_app * max(0.35, plr) + 18 + 9 * plr + n(0.2)) if ch.run else ch.t_cwr + 2,
                "run_hours": ch.runtime_s / 3600, "starts": float(ch.starts),
            }
        for d in list(self.pumps.values()) + list(self.fans.values()):
            out[d.id] = {"run": d.run, "fault": d.fault, "freq_hz": max(0.0, d.f), "p_total": d.p * (1 + n(0.004)) if d.run else 0.0,
                         "energy_imp_kwh": d.energy}
        out["fm-chw"] = {"flow_m3h": max(0.0, self.f_chw * (1 + n(0.004))), "vol_total_m3": self.vol["chw"]}
        out["fm-cw"] = {"flow_m3h": max(0.0, self.f_cw * (1 + n(0.004))), "vol_total_m3": self.vol["cw"]}
        ai = {"chw_supply_c": self.t_chws_hdr, "chw_return_c": self.t_chwr_hdr, "cw_supply_c": self.t_cws_hdr, "cw_return_c": self.t_cwr_hdr}
        out["ai-chw"] = {k: v + bias.get(k, 0.0) + n(0.04) for k, v in ai.items()}
        for u in self.towers:
            out["ai-chw"][u["t_out"]] = self.t_ct[u["id"]] + n(0.05)
        out["ai-chw"]["dp_kpa"] = self.dp
        if self.faults.d.get("sensor_open"):
            k = self.faults.d["sensor_open"]
            if k in out["ai-chw"]:
                out["ai-chw"][k] = -12.5   # 4–20 mA ↔ 0–50：-12.5 ℃ = 0 mA（断线）
        out["env-out"] = {"temp_c": self.wx["t"] + n(0.05), "rh_pct": self.wx["rh"] + n(0.3)}
        for ch in self.chillers:
            out[ch.meter] = self._meter(ch.p, self.e_meter_of(ch), 0.88 if ch.run else 0.5)
        out["meter-main"] = self._meter(self.p_main, self.e_main, 0.9)
        return out

    def e_meter_of(self, ch: Chiller) -> float:
        return ch.energy

    def _meter(self, p: float, e: float, pf: float) -> dict:
        u = 400 * (1 + self.rng.gauss(0, 0.002))
        pt = max(0.0, p * (1 + self.rng.gauss(0, 0.004)))
        return {"u_ab": u, "i_a": pt * 1000 / (math.sqrt(3) * u * pf), "p_total": pt, "pf_total": pf, "energy_imp_kwh": e}

    # ---------------- 落盘 ----------------
    def dump(self) -> dict:
        return {"saved_at": time.time(), "q_load": self.q_load, "fan_f": self.fan_f, "t_ct": self.t_ct, "vol": self.vol,
                "e_main": self.e_main, "dp": self.dp, "hdr": [self.t_chws_hdr, self.t_chwr_hdr, self.t_cws_hdr, self.t_cwr_hdr],
                "chillers": {ch.id: ch.dump() for ch in self.chillers},
                "drives": {d.id: d.dump() for d in list(self.pumps.values()) + list(self.fans.values())}}

    def load(self, d: dict) -> None:
        self.q_load, self.fan_f, self.t_ct, self.vol, self.e_main, self.dp = (
            d["q_load"], d["fan_f"], d["t_ct"], d["vol"], d["e_main"], d.get("dp", 0.0))
        self.t_chws_hdr, self.t_chwr_hdr, self.t_cws_hdr, self.t_cwr_hdr = d["hdr"]
        for ch in self.chillers:
            ch.load(d["chillers"].get(ch.id, {}))
            ch.since = -1e9   # 恢复后不受最短运行 / 停机限制
        for x in list(self.pumps.values()) + list(self.fans.values()):
            x.load(d["drives"].get(x.id, {}))


def warm_up(plant: ChillerPlant, seconds: float, dt: float = 5.0) -> None:
    """按模拟时间预跑（不推进墙钟：clock0 往前拨，预跑结束正好到「现在」）。"""
    end = plant.clock0
    plant.clock0 = end - seconds
    plant.t = 0.0
    for _ in range(int(seconds / dt)):
        plant.step(dt)
    plant.clock0, plant.t = end, 0.0


def write_registers(site, images, plant: ChillerPlant) -> None:
    vals = plant.readings()
    for dev in site.devices:
        t = dev.template
        img = images[dev.unit_id]
        for key, v in (vals.get(dev.id) or {}).items():
            p = t.points.get(key)
            if p is None:
                continue
            regs = encode(t, p, v)
            img[p.addr:p.addr + len(regs)] = regs


async def physics_loop(site, images, plant: ChillerPlant, state_path: Path | None) -> None:
    speed = float(os.environ.get("SIM_SPEED", "1"))
    dt = float(site.simulator.get("step_s", 1.0))
    n = 0
    while True:
        plant.step(dt)
        write_registers(site, images, plant)
        n += 1
        if state_path and n % max(1, int(5 / dt)) == 0:
            try:
                tmp = state_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(plant.dump()))
                tmp.replace(state_path)
            except OSError as e:
                log.warning("save state failed: %s", e)
        if n % max(1, int(30 / dt)) == 0:
            log.info("load=%.0f kW wx=%.1f/%.0f%%/wb %.1f  %s  chw %.2f/%.2f F=%.0f  cw %.2f/%.2f fan=%.1fHz  Pmain=%.0f",
                     plant.q_load, plant.wx["t"], plant.wx["rh"], plant.wx["wb"],
                     " ".join(f"{ch.id}:{'RUN' if ch.run else 'F' if ch.fault else 'off'}@{ch.plr:.0%}" for ch in plant.chillers),
                     plant.t_chws_hdr, plant.t_chwr_hdr, plant.f_chw, plant.t_cws_hdr, plant.t_cwr_hdr, plant.fan_f, plant.p_main)
        await asyncio.sleep(dt / speed)


async def on_access(image, faults: Faults, func_code, start_address, address, count, registers, set_values):
    from pymodbus.constants import ExcCodes
    if set_values is not None:
        return ExcCodes.ILLEGAL_FUNCTION   # 只读：拒绝一切写入
    if faults.has("silent"):
        return ExcCodes.DEVICE_FAILURE
    off = address - start_address
    registers[off:off + count] = image[address:address + count]
    return None


async def main_async(path: str) -> None:
    from pymodbus.server import StartAsyncTcpServer
    from pymodbus.simulator import DataType, SimData, SimDevice
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    site = load_site(path)
    cfg = site.simulator
    faults = Faults(Path(os.environ["SIM_FAULTS_PATH"]) if os.environ.get("SIM_FAULTS_PATH") else None)
    plant = ChillerPlant(cfg, random.Random(cfg.get("seed", 404)), faults)
    state_path = Path(os.environ["SIM_STATE_PATH"]) if os.environ.get("SIM_STATE_PATH") else None
    restored = False
    if state_path and state_path.is_file():
        try:
            d = json.loads(state_path.read_text())
            if time.time() - float(d["saved_at"]) < 3600:
                plant.load(d)
                restored = True
        except Exception:  # noqa: BLE001
            log.warning("state file unreadable, warming up")
    if not restored:
        warm_up(plant, float(cfg.get("warmup_s", 1800)))
    log.info("%s: load %.0f kW, %s", "restored" if restored else "warmed up", plant.q_load,
             " ".join(f"{ch.id}:{ch.run}" for ch in plant.chillers))
    images = {dev.unit_id: [0] * REG_SPACE for dev in site.devices}
    write_registers(site, images, plant)
    devices = [SimDevice(id=uid, simdata=[SimData(0, count=REG_SPACE, datatype=DataType.REGISTERS)],
                         action=partial(on_access, img, faults)) for uid, img in sorted(images.items())]
    task = asyncio.create_task(physics_loop(site, images, plant, state_path))
    await asyncio.sleep(0)
    await StartAsyncTcpServer(context=devices, address=("0.0.0.0", int(cfg.get("listen_port", 5020))))
    task.cancel()


def fault_cli(args: list[str]) -> None:
    """python -m newco.sim_chiller fault chiller_trip=ch-2 pump_trip=chwp-1 sensor_open=chw_supply_c silent=1 | clear | show"""
    path = Path(os.environ.get("SIM_FAULTS_PATH", "/data/faults.json"))
    d = json.loads(path.read_text() or "{}") if path.is_file() else {}
    if args and args[0] == "clear":
        d = {}
    elif args and args[0] != "show":
        for a in args:
            k, _, v = a.partition("=")
            if v.lower() in ("", "0", "null", "none", "off", "false"):
                d.pop(k, None)
            elif k in ("chiller_trip", "pump_trip", "fan_trip"):
                d[k] = [x for x in v.split(",") if x]
            elif v.lower() in ("1", "true", "on", "yes"):
                d[k] = True
            else:
                d[k] = v
    path.write_text(json.dumps(d))
    print(json.dumps(d))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "fault":
        fault_cli(sys.argv[2:])
    else:
        asyncio.run(main_async(sys.argv[1] if len(sys.argv) > 1 else "config/site-chiller.yaml"))
