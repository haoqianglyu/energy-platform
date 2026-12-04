"""演示站模拟器（2026-12-05 老板会现场演示用）：一台定频空压机 + 三相电表 + 8CH 压力模块 + 汇川 MD520 变频冷却水泵，
Modbus TCP 输出，给「虚拟网关」（compose 服务 demo-gw，跑的是真网关程序 newco.gateway，用平台下载的开通包上线）读。

寄存器按型号库里的点表编码：电表 = config/pointmap.yaml 的 dtsu666（型号库 正泰 DTSU666「全点表」）、
8CH = ai8ch_pressure（微雪 8CH「压力 0–1.6 MPa」），水泵 = config/demo/pump-md520.json（演示时现场粘贴进型号库的同一份点表）。
平台下发的配置按这些点表解码，两边是同一份内容。

物理模型复用 newco.simulator 的 Compressor / Plant（储气罐质量平衡、加载 / 卸载 / 停机）；水泵跟着空压机启停：
加载 48 Hz、卸载 35 Hz（每秒最多变 2 Hz），停机后再转 overrun_s 秒停泵（演示配置 0 = 和空压机联锁停）；功率 ∝ 频率³，出口压力 ∝ 频率²。

故障场景（SIM_FAULTS_PATH 指向的 JSON，每秒重读；`python -m newco.sim_demo fault <场景>` 改写）：
  pressure_low   出口压力过低：调压过滤器堵 → 出口比罐压多掉 0.25 MPa（全局规则 pressure_low：ai8-01:p_outlet < 0.50 MPa）
  idle           空载费电：车间停产不用气，空压机一直卸载空转、不停机（诊断「空载电耗」、AI 巡检能看到）
  clear          全部恢复；show 查看
网关离线场景不在这里：直接停 / 起 demo-gw 容器（demo 工具 scene 3 / recover）。

运行：python -m newco.sim_demo config/demo/sim-demo.yaml
环境：SIM_SPEED（加速倍数）、SIM_STATE_PATH、SIM_FAULTS_PATH
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import sys
import time
from functools import partial
from pathlib import Path

import yaml
from pymodbus.constants import ExcCodes
from pymodbus.server import StartAsyncTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

from .pointmap import _load_templates, encode
from .simulator import Plant

log = logging.getLogger("sim_demo")
ROOT = Path(__file__).resolve().parent.parent
REG_SPACE = 0x10000
SCENES = ("pressure_low", "idle")
STATE_MAX_AGE_S = 7 * 86400   # 备用站 B 不重置：容器停过一阵再起，电量 / 运行小时计数器接着走，不倒退


class Base:
    """场景开关改的是这几个物理参数，记住原值好恢复。"""

    def __init__(self, sim: dict, comp):
        self.idle_stop_s, self.base, self.amp = comp.idle_stop_s, sim["demand"]["base_m3min"], sim["demand"]["amp_m3min"]


def apply_faults(sim: dict, comp, base: Base, faults: "Faults") -> None:
    """idle（空载费电）：车间不用气、空压机不停机 → 一直卸载空转。关掉后恢复原参数。"""
    idle = faults.on("idle")
    comp.idle_stop_s = 1e9 if idle else base.idle_stop_s
    sim["demand"]["base_m3min"], sim["demand"]["amp_m3min"] = (0.05, 0.0) if idle else (base.base, base.amp)


class Faults:
    """故障开关文件（每秒重读；文件不在 = 无故障）。"""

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
                d = json.loads(self.path.read_text() or "{}")
                self.d, self.mtime = (d if isinstance(d, dict) else {}), m
                log.info("faults: %s", self.d)
            except (OSError, ValueError):
                log.warning("faults file %s unreadable, ignored", self.path)

    def on(self, k: str) -> bool:
        return bool(self.d.get(k))


class Pump:
    """变频冷却水泵（汇川 MD520 7.5 kW）：跟随空压机工况。"""

    def __init__(self, cfg: dict):
        self.rated_kw = float(cfg.get("rated_kw", 7.5))
        self.f_load, self.f_unload = float(cfg.get("f_load_hz", 48)), float(cfg.get("f_unload_hz", 35))
        self.ramp = float(cfg.get("ramp_hz_s", 2.0))
        self.overrun_s = float(cfg.get("overrun_s", 30))
        self.p_in = float(cfg.get("p_inlet_mpa", 0.08))
        self.head = float(cfg.get("head_mpa_at_50hz", 0.30))
        self.f = 0.0
        self.since_stop = 1e9
        self.energy_kwh = float(cfg.get("energy_init_kwh", 8650))
        self.run_s = float(cfg.get("run_hours_init", 1234)) * 3600

    def step(self, comp_state: str, dt: float) -> None:
        if comp_state == "STOP":
            self.since_stop += dt
            target = self.f_unload if self.since_stop < self.overrun_s and self.f > 0 else 0.0
        else:
            self.since_stop = 0.0
            target = self.f_load if comp_state == "LOAD" else self.f_unload
        d = max(-self.ramp * dt, min(self.ramp * dt, target - self.f))
        self.f = max(0.0, self.f + d)
        if self.f > 0:
            self.run_s += dt
        self.energy_kwh += self.power_kw() * dt / 3600

    def power_kw(self) -> float:
        r = self.f / 50.0
        return 0.0 if self.f <= 0 else self.rated_kw * (0.04 + 0.96 * r ** 3)

    def values(self, rng: random.Random) -> dict[str, float]:
        r = self.f / 50.0
        run = self.f > 0.5
        p = self.power_kw() * (1 + rng.gauss(0, 0.01)) if run else 0.0
        u = 380.0 * r if run else 0.0
        i = p * 1000 / (1.732 * u * 0.86) if run and u > 1 else 0.0
        return {"run": 1 if run else 0, "freq_hz": self.f, "u": u, "i": i, "p_total": p,
                "p_suction": max(0.0, self.p_in + rng.gauss(0, 0.002)),
                "p_discharge": max(0.0, self.p_in + self.head * r * r + rng.gauss(0, 0.002)),
                "fault_code": 0, "run_hours": int(self.run_s // 3600), "energy_imp_kwh": int(self.energy_kwh)}


def load(path: str):
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    pm = yaml.safe_load((Path(path).parent / cfg.get("pointmap", "pointmap.yaml")).read_text(encoding="utf-8"))
    docs = {}
    for d in cfg["devices"]:
        if "template_file" in d:
            docs[d["id"]] = json.loads((Path(path).parent / d["template_file"]).read_text(encoding="utf-8"))
        else:
            docs[d["id"]] = pm["templates"][d["template"]]
    tpls = _load_templates({"templates": docs})
    return cfg, tpls


def meter_values(c, p, rng):
    from .simulator import meter_values as mv
    return mv(c, p, rng)


def write_registers(cfg: dict, tpls: dict, images: dict, plant: Plant, pump: Pump, faults: Faults, rng: random.Random) -> None:
    sim = cfg["simulator"]
    c = plant.comps[0]
    for d in cfg["devices"]:
        role = d["role"]
        if role == "meter":
            vals = meter_values(c, plant.p, rng)
        elif role == "pressure":
            drop = sim["outlet_drop_mpa"] * (1 + plant.demand / 10)
            if faults.on("pressure_low"):
                drop += float(sim.get("fault_drop_mpa", 0.25))
            vals = {"p_tank": plant.p + rng.gauss(0, 0.001), "p_outlet": max(0.0, plant.p - drop + rng.gauss(0, 0.001))}
        else:
            vals = pump.values(rng)
        t = tpls[d["id"]]
        img = images[d["unit_id"]]
        for key, v in vals.items():
            p = t.points.get(key)
            if p is None:
                continue
            regs = encode(t, p, v)
            img[p.addr:p.addr + len(regs)] = regs


def save_state(plant: Plant, pump: Pump, path: Path) -> None:
    c = plant.comps[0]
    data = {"saved_at": time.time(), "p": plant.p, "c": {"state": c.state, "unload_t": c.unload_t, "energy_kwh": c.energy_kwh},
            "pump": {"f": pump.f, "energy_kwh": pump.energy_kwh, "run_s": pump.run_s}}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def restore_state(plant: Plant, pump: Pump, path: Path | None) -> bool:
    if path is None or not path.is_file():
        return False
    try:
        data = json.loads(path.read_text())
        if time.time() - float(data["saved_at"]) > STATE_MAX_AGE_S:
            return False
        plant.p = float(data["p"])
        for k, v in data["c"].items():
            setattr(plant.comps[0], k, v)
        for k, v in data["pump"].items():
            setattr(pump, k, v)
        return True
    except Exception:  # noqa: BLE001
        return False


async def physics_loop(cfg, tpls, images, faults: Faults) -> None:
    sim = cfg["simulator"]
    rng = random.Random(sim.get("seed", 7))
    plant = Plant(sim, rng)
    pump = Pump(sim.get("pump", {}))
    c = plant.comps[0]
    base = Base(sim, c)
    speed = float(os.environ.get("SIM_SPEED", "1"))
    dt = float(sim.get("step_s", 0.5))
    state_path = Path(os.environ["SIM_STATE_PATH"]) if os.environ.get("SIM_STATE_PATH") else None
    if not restore_state(plant, pump, state_path):
        clock0 = plant.clock0
        for _ in range(int(float(sim.get("warmup_s", 300)) / dt)):
            plant.step(dt)
            pump.step(c.state, dt)
        plant.clock0, plant.t = clock0, 0.0
    write_registers(cfg, tpls, images, plant, pump, faults, rng)
    n = 0
    while True:
        faults.reload()
        apply_faults(sim, c, base, faults)
        plant.step(dt)
        pump.step(c.state, dt)
        write_registers(cfg, tpls, images, plant, pump, faults, rng)
        n += 1
        if state_path and n % max(1, int(2 / dt)) == 0:
            try:
                save_state(plant, pump, state_path)
            except OSError as e:
                log.warning("save state failed: %s", e)
        if n % int(10 / dt) == 0:
            log.info("P=%.3f MPa demand=%.1f c1=%s pump=%.1fHz faults=%s", plant.p, plant.demand, c.state, pump.f,
                     sorted(k for k, v in faults.d.items() if v))
        await asyncio.sleep(dt / speed)


async def on_access(image: list[int], func_code, start_address, address, count, registers, set_values):
    if set_values is not None:   # 只读：拒绝一切写入
        return ExcCodes.ILLEGAL_FUNCTION
    off = address - start_address
    registers[off:off + count] = image[address:address + count]
    return None


async def main(path: str) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg, tpls = load(path)
    faults = Faults(Path(os.environ["SIM_FAULTS_PATH"]) if os.environ.get("SIM_FAULTS_PATH") else None)
    faults.reload()
    images = {d["unit_id"]: [0] * REG_SPACE for d in cfg["devices"]}
    devices = [SimDevice(id=uid, simdata=[SimData(0, count=REG_SPACE, datatype=DataType.REGISTERS)],
                         action=partial(on_access, img)) for uid, img in sorted(images.items())]
    port = int(cfg["simulator"].get("listen_port", 502))
    log.info("sim_demo listening on :%d, units=%s", port, {d["unit_id"]: d["id"] for d in cfg["devices"]})
    task = asyncio.create_task(physics_loop(cfg, tpls, images, faults))
    await asyncio.sleep(0)
    await StartAsyncTcpServer(context=devices, address=("0.0.0.0", port))
    task.cancel()


def fault_cli(args: list[str]) -> int:
    """python -m newco.sim_demo fault pressure_low | idle | clear | show"""
    path = Path(os.environ.get("SIM_FAULTS_PATH", "/data/faults.json"))
    cur = json.loads(path.read_text() or "{}") if path.is_file() else {}
    if not args or args[0] == "show":
        print(json.dumps(cur))
        return 0
    if args[0] == "clear":
        cur = {}
    elif args[0] in SCENES:
        cur[args[0]] = 1
    else:
        print(f"unknown scene {args[0]!r}; use one of {SCENES} / clear / show", file=sys.stderr)
        return 2
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur))
    tmp.replace(path)
    print(json.dumps(cur))
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "fault":
        sys.exit(fault_cli(sys.argv[2:]))
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "config" / "demo" / "sim-demo.yaml")))
