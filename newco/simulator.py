"""空压站模拟器：若干台空压机（定频 / 变频）+ 每台一块三相表 + 一块 8CH 压力模块，Modbus TCP 输出。
一份 site yaml = 一个站（1 号站 config/site-sim.yaml，2 号站 config/site-sim-02.yaml）。

物理模型（粗略，第 1 周只求曲线像样）：
  储气罐质量平衡  dP/dt = (Σ产气 − 用气 − 泄漏) × P0 / V      （流量为自由空气 m³，P0 = 0.1013 MPa）
  机组状态        STOP → LOAD（P < 加载压力）；LOAD → UNLOAD（P ≥ 卸载压力）；
                  UNLOAD → LOAD（P ≤ 加载压力）；UNLOAD 超过 idle_stop_s → STOP
  功率            加载 ≈ 额定/电机效率 × 压力修正；卸载 ≈ 额定 × 25–40%；停机 0；加 1% 噪声
  变频机（drive: vsd）  PI 恒压：转速 min_speed–100%，产气 ∝ 转速，功率 ≈ 额定 × (12% + 88% × 转速)；
                压力高于 target + stop_above_mpa 且已在最低转速持续 idle_stop_s → 停机，低于 target − start_below_mpa → 启动

  夜间低用气    demand.night 定义的时段（按站时区的墙钟时间，SIM_SPEED>1 时按模拟时间推进）用气降到接近 0，
                只剩泄漏 → 诊断的「泄漏 B：无用气时段法」可以在这里验证；时段两端线性过渡 ramp_min 分钟
  泄漏（真值）  leak_m3min_at_0_7 × P/0.7，每 10 s 日志里打出 leak= 便于和诊断结果对比

  重启连续性  每次部署都会重启模拟器。以前重启后所有机组从 STOP、罐压从 p_init 开始，电能表回到 1000 kWh，
                曲线上每次部署都出现几秒 0 kW（fable-review-impl-v1 第 1 条查到的「瞬间跌到 0」就是它）。现在：
                - SIM_STATE_PATH 存在且不超过 1 h：恢复罐压、各机状态 / 卸载计时 / 变频转速、电能表读数
                - 否则先按模拟时间预跑 warmup_s（缺省 900 s）再开始对外服务，机组处于正常的加 / 卸载循环
                - 运行中每 2 s 落盘一次状态

运行：python -m newco.simulator [config/site-sim.yaml]
环境变量：SIM_SPEED（加速倍数，默认 1）；SIM_LEAK_M3MIN（覆盖 leak_m3min_at_0_7，例如做 0–30% 泄漏场景）；
          SIM_STATE_PATH（状态文件，缺省不落盘）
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
from zoneinfo import ZoneInfo
from functools import partial
from pathlib import Path

from pymodbus.constants import ExcCodes
from pymodbus.server import StartAsyncTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

from .pointmap import Site, encode, load_site

log = logging.getLogger("simulator")
P0 = 0.1013          # 大气压 MPa
MOTOR_EFF = 0.93
REG_SPACE = 0x4100   # 每个从站的寄存器空间（覆盖 0x401E）


class Compressor:
    def __init__(self, cfg: dict):
        self.id = cfg["id"]
        self.meter = cfg["meter"]
        self.rated_kw = cfg["rated_kw"]
        self.fad = cfg["fad_m3min"]
        self.load_mpa = cfg.get("load_mpa")        # 变频机没有加/卸载压力和卸载功率
        self.unload_mpa = cfg.get("unload_mpa")
        self.unload_ratio = cfg.get("unload_ratio", 0.0)
        self.idle_stop_s = cfg["idle_stop_s"]
        self.state = "STOP"
        self.unload_t = 0.0
        self.energy_kwh = 1000.0  # 电能表初值
        self.vsd = cfg.get("drive") == "vsd"
        if self.vsd:
            self.target = cfg["target_mpa"]
            self.min_speed = cfg.get("min_speed", 0.3)
            self.kp, self.ki = cfg.get("kp", 6.0), cfg.get("ki", 0.08)
            self.start_below = cfg.get("start_below_mpa", 0.03)
            self.stop_above = cfg.get("stop_above_mpa", 0.03)
            self.integ = 0.5   # PI 积分项（= 稳态转速）
            self.speed = 0.0

    def step(self, p: float, dt: float) -> None:
        if self.vsd:
            return self._step_vsd(p, dt)
        if self.state == "STOP" and p < self.load_mpa:
            self.state = "LOAD"
        elif self.state == "LOAD" and p >= self.unload_mpa:
            self.state, self.unload_t = "UNLOAD", 0.0
        elif self.state == "UNLOAD":
            if p <= self.load_mpa:
                self.state = "LOAD"
            else:
                self.unload_t += dt
                if self.unload_t >= self.idle_stop_s:
                    self.state = "STOP"

    def _step_vsd(self, p: float, dt: float) -> None:
        err = self.target - p
        if self.state == "STOP":
            if err > self.start_below:
                self.state, self.integ = "LOAD", 0.5
            else:
                self.speed = 0.0
                return
        self.integ = min(max(self.integ + self.ki * err * dt, self.min_speed), 1.0)
        self.speed = min(max(self.integ + self.kp * err, self.min_speed), 1.0)
        if self.speed <= self.min_speed and -err > self.stop_above:
            self.unload_t += dt
            if self.unload_t >= self.idle_stop_s:
                self.state, self.speed, self.unload_t = "STOP", 0.0, 0.0
        else:
            self.unload_t = 0.0

    def flow_m3min(self, p: float) -> float:
        if self.vsd:
            return self.fad * self.speed * (1 - 0.3 * (p - 0.7)) if self.state == "LOAD" else 0.0
        return self.fad * (1 - 0.3 * (p - 0.7)) if self.state == "LOAD" else 0.0

    def power_kw(self, p: float, noise: float = 0.0) -> float:
        base = self.rated_kw / MOTOR_EFF
        if self.vsd:
            if self.state != "LOAD":
                return 0.0
            return base * (0.12 + 0.88 * self.speed) * (1 + 0.6 * (p - 0.7)) * (1 + noise)
        if self.state == "LOAD":
            kw = base * (1 + 0.6 * (p - 0.7))
        elif self.state == "UNLOAD":
            kw = base * self.unload_ratio
        else:
            return 0.0
        return kw * (1 + noise)

    def pf(self) -> float:
        if self.vsd:
            return 0.95 if self.state == "LOAD" else 1.0
        return {"LOAD": 0.87, "UNLOAD": 0.55}.get(self.state, 1.0)


class Plant:
    def __init__(self, cfg: dict, rng: random.Random):
        self.cfg = cfg
        self.rng = rng
        self.p = cfg["p_init_mpa"]
        self.v = cfg["tank_volume_m3"]
        self.comps = [Compressor(c) for c in cfg["compressors"]]
        self.t = 0.0
        self.burst_left = 0.0
        self.demand = 0.0
        self.leak = 0.0
        self.leak_at_0_7 = float(os.environ.get("SIM_LEAK_M3MIN") or cfg["leak_m3min_at_0_7"])
        self.clock0 = time.time()   # 模拟时间 t 对应的墙钟起点（夜间时段按它算）
        self.tz = ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))

    def night_factor(self) -> float:
        """0 = 白天正常用气，1 = 完全处于夜间低用气时段；两端按 ramp_min 线性过渡。"""
        n = self.cfg["demand"].get("night")
        if not n:
            return 0.0
        now = datetime.fromtimestamp(self.clock0 + self.t, self.tz)
        m = now.hour * 60 + now.minute + now.second / 60
        start, end = (int(x[:2]) * 60 + int(x[3:5]) for x in (n["start"], n["end"]))
        ramp = max(float(n.get("ramp_min", 0)), 1e-6)
        into = (m - start) % 1440            # 进入时段多少分钟
        length = (end - start) % 1440
        if into >= length + ramp:
            return 0.0
        if into < length:
            return min(1.0, into / ramp)     # 开头过渡
        return max(0.0, 1 - (into - length) / ramp)  # 结尾过渡

    def demand_m3min(self, dt: float) -> float:
        d = self.cfg["demand"]
        q = d["base_m3min"] + d["amp_m3min"] * math.sin(2 * math.pi * self.t / d["period_s"])
        q += self.rng.gauss(0, d["noise_m3min"])
        if self.burst_left <= 0 and self.rng.random() < d["burst_prob_per_s"] * dt:
            self.burst_left = d["burst_s"]
        if self.burst_left > 0:
            self.burst_left -= dt
            q += d["burst_m3min"]
        k = self.night_factor()
        if k > 0:
            n = d["night"]
            q_night = n["base_m3min"] + self.rng.gauss(0, n.get("noise_m3min", 0))
            q = (1 - k) * q + k * q_night
            if k >= 1:
                self.burst_left = 0.0
        return max(0.0, q)

    def step(self, dt: float) -> None:
        self.t += dt
        for c in self.comps:
            c.step(self.p, dt)
        q_in = sum(c.flow_m3min(self.p) for c in self.comps)
        self.demand = self.demand_m3min(dt)
        self.leak = self.leak_at_0_7 * max(self.p, 0) / 0.7
        self.p += (q_in - self.demand - self.leak) / 60.0 * dt * P0 / self.v
        self.p = min(max(self.p, 0.0), 1.0)  # 物理钳位（安全阀/排空）
        for c in self.comps:
            c.energy_kwh += c.power_kw(self.p) * dt / 3600.0  # 电能用不带噪声的功率累计


STATE_MAX_AGE_S = 3600
_C_FIELDS = ("state", "unload_t", "energy_kwh", "speed", "integ")


def save_state(plant: Plant, path: Path) -> None:
    data = {"saved_at": time.time(), "p": plant.p, "t": plant.t,
            "comps": {c.id: {k: getattr(c, k) for k in _C_FIELDS if hasattr(c, k)} for c in plant.comps}}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def restore_state(plant: Plant, path: Path | None, now: float | None = None) -> bool:
    """有新鲜的状态文件 → 恢复，返回 True；没有 / 过期 / 损坏 → False（调用方改为预跑）。"""
    if path is None or not path.is_file():
        return False
    try:
        data = json.loads(path.read_text())
        if (now or time.time()) - float(data["saved_at"]) > STATE_MAX_AGE_S:
            return False
        plant.p = float(data["p"])
        for c in plant.comps:
            for k, v in (data["comps"].get(c.id) or {}).items():
                if k in _C_FIELDS and hasattr(c, k):
                    setattr(c, k, v)
        return True
    except Exception:  # noqa: BLE001  状态文件坏了就当没有
        log.warning("state file %s unreadable, warming up instead", path)
        return False


def warm_up(plant: Plant, seconds: float, dt: float) -> None:
    """按模拟时间预跑，让机组进入正常的加 / 卸载循环；预跑不推进墙钟（夜间时段判断不受影响）。"""
    clock0 = plant.clock0
    for _ in range(int(seconds / dt)):
        plant.step(dt)
    plant.clock0, plant.t = clock0, 0.0


def meter_values(c: Compressor, p: float, rng: random.Random) -> dict[str, float]:
    """三相表测量值（三相基本平衡，带少量不平衡和噪声）。"""
    u = [230.0 * (1 + rng.gauss(0, 0.003)) for _ in range(3)]
    pt = c.power_kw(p, rng.gauss(0, 0.01))
    pf = c.pf()
    w = [1 + rng.gauss(0, 0.01) for _ in range(3)]
    s = sum(w)
    ph = [pt * x / s for x in w]
    i = [ph[k] * 1000 / (u[k] * pf) if pt > 0 else 0.0 for k in range(3)]
    sq3 = math.sqrt(3)
    return {
        "u_ab": (u[0] + u[1]) / 2 * sq3, "u_bc": (u[1] + u[2]) / 2 * sq3, "u_ca": (u[2] + u[0]) / 2 * sq3,
        "u_a": u[0], "u_b": u[1], "u_c": u[2],
        "i_a": i[0], "i_b": i[1], "i_c": i[2],
        "p_total": pt, "p_a": ph[0], "p_b": ph[1], "p_c": ph[2],
        "q_total": pt * math.tan(math.acos(pf)),
        "pf_total": pf,
        "freq": 50.0 + rng.gauss(0, 0.01),
        "energy_imp_kwh": c.energy_kwh,
    }


def write_registers(site: Site, images: dict[int, list[int]], plant: Plant, rng: random.Random) -> None:
    by_meter = {c.meter: c for c in plant.comps}
    for dev in site.devices:
        t = dev.template
        if dev.id in by_meter:
            vals = meter_values(by_meter[dev.id], plant.p, rng)
        else:  # 8CH 压力模块
            drop = site.simulator["outlet_drop_mpa"] * (1 + plant.demand / 10)
            vals = {"p_tank": plant.p + rng.gauss(0, 0.001),
                    "p_outlet": plant.p - drop + rng.gauss(0, 0.001)}
        img = images[dev.unit_id]
        for key, v in vals.items():
            p = t.points[key]
            regs = encode(t, p, v)
            img[p.addr:p.addr + len(regs)] = regs


async def physics_loop(site: Site, images: dict[int, list[int]]) -> None:
    cfg = site.simulator
    rng = random.Random(cfg["seed"])
    plant = Plant(cfg, rng)
    speed = float(os.environ.get("SIM_SPEED", "1"))
    dt = cfg["step_s"]
    state_path = Path(os.environ["SIM_STATE_PATH"]) if os.environ.get("SIM_STATE_PATH") else None
    if restore_state(plant, state_path):
        log.info("restored state from %s: P=%.3f %s", state_path, plant.p, " ".join(f"{c.id}:{c.state}" for c in plant.comps))
    else:
        warm_up(plant, float(cfg.get("warmup_s", 900)), dt)
        log.info("warmed up %ss: P=%.3f %s", cfg.get("warmup_s", 900), plant.p, " ".join(f"{c.id}:{c.state}" for c in plant.comps))
    write_registers(site, images, plant, rng)   # 对外服务前寄存器里已经是有效值（不会读到全 0）
    n = 0
    while True:
        plant.step(dt)
        write_registers(site, images, plant, rng)
        n += 1
        if state_path and n % max(1, int(2 / dt)) == 0:
            try:
                save_state(plant, state_path)
            except OSError as e:
                log.warning("save state failed: %s", e)
        if n % int(10 / dt) == 0:
            log.info("t=%6.0fs P=%.3f MPa demand=%.1f leak=%.2f m3/min states=%s", plant.t, plant.p, plant.demand, plant.leak,
                     " ".join(f"{c.id}:{c.state}" + (f"@{c.speed:.0%}" if c.vsd else "") for c in plant.comps))
        await asyncio.sleep(dt / speed)


async def on_access(image: list[int], func_code, start_address, address, count, registers, set_values):
    """pymodbus 每次访问寄存器前回调：把物理模型的最新寄存器镜像拷进响应。模拟器同样拒绝一切写入。"""
    if set_values is not None:
        return ExcCodes.ILLEGAL_FUNCTION
    off = address - start_address
    registers[off:off + count] = image[address:address + count]
    return None


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    site = load_site(sys.argv[1] if len(sys.argv) > 1 else "config/site-sim.yaml")
    # 每个从站一份寄存器镜像。电表只用 FC3、8CH 只用 FC4，所以保持/输入寄存器共用一块
    images = {dev.unit_id: [0] * REG_SPACE for dev in site.devices}
    devices = [SimDevice(id=uid, simdata=[SimData(0, count=REG_SPACE, datatype=DataType.REGISTERS)],
                         action=partial(on_access, img)) for uid, img in sorted(images.items())]
    port = int(site.simulator.get("listen_port", 5020))
    log.info("simulator listening on :%d, units=%s", port, sorted(images))
    task = asyncio.create_task(physics_loop(site, images))
    await asyncio.sleep(0)   # 先让物理模型预跑 / 恢复并写一次寄存器，再开始监听
    await StartAsyncTcpServer(context=devices, address=("0.0.0.0", port))
    task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
