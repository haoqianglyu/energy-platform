"""空压站模拟器：3 台定频空压机 + 每台一块三相表 + 一块 8CH 压力模块，Modbus TCP 输出。

物理模型（粗略，第 1 周只求曲线像样）：
  储气罐质量平衡  dP/dt = (Σ产气 − 用气 − 泄漏) × P0 / V      （流量为自由空气 m³，P0 = 0.1013 MPa）
  机组状态        STOP → LOAD（P < 加载压力）；LOAD → UNLOAD（P ≥ 卸载压力）；
                  UNLOAD → LOAD（P ≤ 加载压力）；UNLOAD 超过 idle_stop_s → STOP
  功率            加载 ≈ 额定/电机效率 × 压力修正；卸载 ≈ 额定 × 25–40%；停机 0；加 1% 噪声

运行：python -m newco.simulator [config/site-sim.yaml]
环境变量：SIM_SPEED（加速倍数，默认 1）
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import random
import sys
from functools import partial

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
        self.load_mpa = cfg["load_mpa"]
        self.unload_mpa = cfg["unload_mpa"]
        self.unload_ratio = cfg["unload_ratio"]
        self.idle_stop_s = cfg["idle_stop_s"]
        self.state = "STOP"
        self.unload_t = 0.0
        self.energy_kwh = 1000.0  # 电能表初值

    def step(self, p: float, dt: float) -> None:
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

    def flow_m3min(self, p: float) -> float:
        return self.fad * (1 - 0.3 * (p - 0.7)) if self.state == "LOAD" else 0.0

    def power_kw(self, p: float, noise: float = 0.0) -> float:
        base = self.rated_kw / MOTOR_EFF
        if self.state == "LOAD":
            kw = base * (1 + 0.6 * (p - 0.7))
        elif self.state == "UNLOAD":
            kw = base * self.unload_ratio
        else:
            return 0.0
        return kw * (1 + noise)

    def pf(self) -> float:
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

    def demand_m3min(self, dt: float) -> float:
        d = self.cfg["demand"]
        q = d["base_m3min"] + d["amp_m3min"] * math.sin(2 * math.pi * self.t / d["period_s"])
        q += self.rng.gauss(0, d["noise_m3min"])
        if self.burst_left <= 0 and self.rng.random() < d["burst_prob_per_s"] * dt:
            self.burst_left = d["burst_s"]
        if self.burst_left > 0:
            self.burst_left -= dt
            q += d["burst_m3min"]
        return max(0.0, q)

    def step(self, dt: float) -> None:
        self.t += dt
        for c in self.comps:
            c.step(self.p, dt)
        q_in = sum(c.flow_m3min(self.p) for c in self.comps)
        self.demand = self.demand_m3min(dt)
        self.leak = self.cfg["leak_m3min_at_0_7"] * max(self.p, 0) / 0.7
        self.p += (q_in - self.demand - self.leak) / 60.0 * dt * P0 / self.v
        self.p = min(max(self.p, 0.0), 1.0)  # 物理钳位（安全阀/排空）
        for c in self.comps:
            c.energy_kwh += c.power_kw(self.p) * dt / 3600.0  # 电能用不带噪声的功率累计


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
    n = 0
    while True:
        plant.step(dt)
        write_registers(site, images, plant, rng)
        n += 1
        if n % int(10 / dt) == 0:
            log.info("t=%6.0fs P=%.3f MPa demand=%.1f m3/min states=%s", plant.t, plant.p, plant.demand,
                     " ".join(f"{c.id}:{c.state}" for c in plant.comps))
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
    await StartAsyncTcpServer(context=devices, address=("0.0.0.0", port))
    task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
