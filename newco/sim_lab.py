"""实验台模拟器（无锡实验室 st-lab-01）：按实际采购的设备和协议模拟，不只是造数值。

  RS485 总线（Modbus RTU，9600 8N1；默认「RTU over TCP」:5021，也可接 socat 伪串口）上 3 个从站：
    地址 1  微雪 8CH 模拟量模块：FC4 0x0000–0x0007 各通道电流 µA；CH1 = PM300 #1、CH2 = PM300 #2（0–1.6 MPa / 4–20 mA）
            FC3 0x1000–0x1007 通道模式（3 = 4–20 mA，待核对）
    地址 2  建大仁科温湿度 + 大气压：FC3 0x0000 湿度 ×10、0x0001 温度 ×10（有符号）、0x0002 大气压 kPa ×10（待核对）；
            0x07D0 地址、0x07D1 波特率（0=2400 1=4800 2=9600，待核对）。真机出厂是地址 1、4800，到货先改成 2 / 9600
    地址 3  正泰 DDSU666 单相表（地址可配，真表出厂可能是 1 或 3）：FC3 float32 0x2000 U、0x2002 I、0x2004 P kW、0x2006 Q、
            0x200A PF、0x200E F、0x4000 有功总电能；字节序按点表（默认 ABCD）
  小米智能插座 4（控制空压机供电）：HTTP GET :5022/miot/plug-c1 → {"switch_on": true}（collector 的 miot_plug 驱动 link=sim）
  星纵 UG65（内置 NS）→ MQTT 上行：EM300-TH 60 s 一条（温湿度 + 电量），UC100 30 s 一条（读第二只建大仁科），
    rssi 随机游走、snr 随机，2–5% 丢包；fCnt 连续递增（丢包 = fCnt 空洞）

物理（德力西 DLX-ACC6024 600 W 12 L 无油机，启停式，无加卸载）：
  压力开关：罐压 < start_mpa（0.5）且插座通电 → 启动；≥ stop_mpa（0.8）或插座断电 → 停机
  产气（自由空气 L/min）随罐压下降：q = fad_lpm_at_0 × (1 − fad_drop_per_mpa × p)；运行功率 0.55–0.6 kW 随罐压升，
  启动冲击 inrush_kw × exp(−t/τ)；电表是 1 s 平均值（真表也有内部平均），第一秒能看到冲击
  容积 = 罐 12 L + 气管 / 调压阀 / 分气块（pipe_l）；dP/dt = (产气 − 用气 − 泄漏) × P0 / V（等温）
  用气 = 分气块上的球阀 + 消音器放气：开度随机事件（白天），流量 ∝ 开度 × 绝压（临界流）；夜间不用气（保压段 → 泄漏估算）
  泄漏（真值）= leak_lpm_at_0_7 × p / 0.7；调压过滤器缺省全开（0.85 MPa），两只变送器都在分气块上（PT-1 入口、PT-2 球阀侧）
  电表后面接：空压机（经插座）+ 24 V 导轨电源（10–20 W 常驻负载，8CH / 温湿度 / UC100 等）

故障注入（SIM_FAULTS_PATH 指向的 JSON，每秒重读；也可 `python -m newco.sim_lab fault k=v ...` 改写）：
  ai8_ch1_open / ai8_ch2_open: true      变送器断线（该通道电流 ≈ 0）
  plug_off: true                         插座断电（空压机失电，电表只剩 24 V 电源）
  lora_loss_pct: 0–100                   覆盖丢包率；lora_offline: ["em300-1", "uc100-1"] 设备停发
  valve_pct: 0–100                       球阀开度覆盖（null = 按随机用气）
  meter_silent / ai8_silent / thp_silent: true   从站不应答（通信超时）

运行：python -m newco.sim_lab [config/site-lab.yaml]
环境：SIM_BIND（监听地址，缺省 0.0.0.0；树莓派上 127.0.0.1）、SIM_SPEED、SIM_STATE_PATH、SIM_FAULTS_PATH、MQTT_HOST/PORT、UG65_MQTT_USER、UG65_MQTT_PASSWORD
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import os
import random
import sys
import threading
import time
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo

from pymodbus import FramerType
from pymodbus.constants import ExcCodes
from pymodbus.server import StartAsyncSerialServer, StartAsyncTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

from .drivers import encode_em300_tlv
from .pointmap import encode, load_site

log = logging.getLogger("sim_lab")
REG_SPACE = 0x4100


class Faults:
    def __init__(self, path: Path | None):
        self.path, self.d, self.mtime = path, {}, None

    def reload(self) -> None:
        if not self.path:
            return
        try:
            m = self.path.stat().st_mtime
        except OSError:
            if self.d:
                log.info("faults cleared")
            self.d, self.mtime = {}, None
            return
        if m == self.mtime:
            return
        try:
            self.d = json.loads(self.path.read_text() or "{}")
            self.mtime = m
            log.warning("faults now %s", self.d)
        except ValueError:
            log.warning("faults file unreadable")

    def get(self, k, default=None):
        return self.d.get(k, default)


class Bench:
    """实验台物理模型。所有压力为表压 MPa，流量为自由空气 L/min。"""

    def __init__(self, cfg: dict, rng: random.Random, faults: Faults):
        self.c, self.rng, self.f = cfg, rng, faults
        comp = cfg["compressor"]
        self.start_mpa, self.stop_mpa = comp["start_mpa"], comp["stop_mpa"]
        self.v_l = cfg["tank_l"] + cfg.get("pipe_l", 0.4)
        self.p = cfg.get("p_init_mpa", 0.65)
        self.running = False
        self.t_run = 0.0
        self.t = 0.0
        self.energy_kwh = cfg.get("energy_init_kwh", 12.0)
        self.valve = 0.0           # 球阀开度 0–1
        self.event_left = 0.0
        self.q_valve = self.q_comp = self.q_leak = 0.0
        self.p_inst = 0.0          # 电表瞬时总有功 kW
        self.meter_win: list[tuple[float, float]] = []   # (t, P) 1 s 平均窗口
        self.starts = 0
        self.clock0 = time.time()
        self.tz = ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))
        self.psu_w = cfg.get("psu_w", 14.0)
        self.env = {"t": 21.0, "rh": 52.0, "pa": 101.6}

    # ---- 用气（球阀放气）----
    def local_hour(self) -> float:
        now = datetime.fromtimestamp(self.clock0 + self.t, self.tz)
        return now.hour + now.minute / 60

    def valve_step(self, dt: float) -> None:
        ov = self.f.get("valve_pct")
        if ov is not None:
            self.valve = max(0.0, min(1.0, float(ov) / 100))
            return
        u = self.c["usage"]
        h = self.local_hour()
        day = u["day_start_h"] <= h < u["day_end_h"]
        if self.event_left > 0:
            self.event_left -= dt
            if self.event_left <= 0:
                self.valve = 0.0
            return
        if not day:
            self.valve = 0.0
            return
        if self.rng.random() < dt / u["mean_gap_s"]:
            big = self.rng.random() < u["big_prob"]
            lo, hi = u["big_open"] if big else u["open"]
            self.valve = self.rng.uniform(lo, hi)
            self.event_left = self.rng.uniform(*(u["big_s"] if big else u["dur_s"]))

    def plug_on(self) -> bool:
        return not self.f.get("plug_off", False)

    def compressor_kw(self) -> float:
        if not self.running:
            return 0.0
        c = self.c["compressor"]
        base = c["run_kw_at_start"] + (c["run_kw_at_stop"] - c["run_kw_at_start"]) * \
            (self.p - self.start_mpa) / (self.stop_mpa - self.start_mpa)
        return max(0.0, base) + c["inrush_kw"] * math.exp(-self.t_run / c["inrush_tau_s"])

    def step(self, dt: float) -> None:
        self.t += dt
        c = self.c["compressor"]
        # 压力开关（启停式）+ 插座供电
        if self.running and (not self.plug_on() or self.p >= self.stop_mpa):
            self.running = False
        elif not self.running and self.plug_on() and self.p < self.start_mpa:
            self.running, self.t_run = True, 0.0
            self.starts += 1
        if self.running:
            self.t_run += dt
        self.valve_step(dt)
        p_abs = max(self.p, 0) + 0.1013
        self.q_comp = c["fad_lpm_at_0"] * (1 - c["fad_drop_per_mpa"] * self.p) if self.running else 0.0
        self.q_valve = self.c["usage"]["valve_lpm_full_at_0_7"] * self.valve * p_abs / 0.8013
        self.q_leak = self.c["leak_lpm_at_0_7"] * max(self.p, 0) / 0.7
        self.p += (self.q_comp - self.q_valve - self.q_leak) / 60.0 * dt * 0.1013 / self.v_l
        self.p = min(max(self.p, 0.0), 0.95)    # 安全阀
        # 电表：空压机 + 24 V 电源；1 s 平均
        psu = self.psu_w / 1000 * (1 + self.rng.gauss(0, 0.03))
        self.p_inst = self.compressor_kw() * (1 + self.rng.gauss(0, 0.006)) + psu
        self.p_comp_inst = self.compressor_kw()
        self.energy_kwh += self.p_inst * dt / 3600
        self.meter_win.append((self.t, self.p_inst, self.p_comp_inst))
        while self.meter_win and self.meter_win[0][0] <= self.t - 1.0:
            self.meter_win.pop(0)
        # 环境：慢变
        h = self.local_hour()
        e = self.env
        e["t"] += (21.5 + 1.8 * math.sin((h - 9) / 24 * 2 * math.pi) - e["t"]) * dt / 600 + self.rng.gauss(0, 0.002)
        e["rh"] += (55 - 2.2 * (e["t"] - 21.5) - e["rh"]) * dt / 900 + self.rng.gauss(0, 0.01)
        e["pa"] += (101.6 + 0.4 * math.sin(self.t / 20000) - e["pa"]) * dt / 1800 + self.rng.gauss(0, 0.0005)

    # ---- 仪表读数 ----
    def manifold(self) -> tuple[float, float]:
        """(PT-1 分气块入口, PT-2 球阀侧)：调压过滤器后，压降随流量平方。"""
        reg = self.c.get("regulator_set_mpa", 0.85)
        q = self.q_valve + self.q_leak
        p1 = min(reg, self.p - self.c.get("hose_drop_mpa_at_60lpm", 0.012) * (q / 60) ** 2)
        p2 = p1 - self.c.get("manifold_drop_mpa_at_60lpm", 0.006) * (self.q_valve / 60) ** 2
        return p1, p2

    def meter(self) -> dict:
        w = self.meter_win or [(0, self.p_inst, 0)]
        p = sum(x[1] for x in w) / len(w)
        pc = sum(x[2] for x in w) / len(w)
        psu = max(0.0, p - pc)
        c = self.c["compressor"]
        q = pc * math.tan(math.acos(c["pf_run"])) + psu * math.tan(math.acos(self.c.get("psu_pf", 0.55)))
        u = 226.0 - 1.2 * (pc / 0.6) + self.rng.gauss(0, 0.25)
        s = math.hypot(p, q)
        return {"u": u, "i": s * 1000 / u, "p_total": p, "q_total": q, "pf_total": p / s if s > 0 else 1.0,
                "freq": 50.0 + self.rng.gauss(0, 0.008), "energy_imp_kwh": self.energy_kwh}


# ---------------------------------------------------------------- 寄存器镜像
def write_registers(site, images: dict[int, list[int]], b: Bench, rng: random.Random, faults: Faults) -> None:
    for dev in site.devices:
        t = dev.template
        if t.transport != "modbus":
            continue
        img = images[dev.unit_id]
        if t.name == "ddsu666":
            vals = b.meter()
        elif t.name == "waveshare_ai8ch":
            p1, p2 = b.manifold()
            vals = {"p_tank": p1 + rng.gauss(0, 0.0008), "p_outlet": p2 + rng.gauss(0, 0.0008)}
        elif t.name == "rika_thp":
            vals = {"temp_c": b.env["t"], "rh_pct": b.env["rh"], "p_atm_kpa": b.env["pa"]}
        else:
            continue
        for key, v in vals.items():
            p = t.points.get(key)
            if p is None:              # 模板里没启用的通道（如实验台 CH2 未接线）不写
                continue
            regs = encode(t, p, v)
            img[p.addr:p.addr + len(regs)] = regs
        if t.name == "waveshare_ai8ch":   # 断线：电流 ≈ 0（模块读到的是 0–几 µA 的噪声）；其余通道没接 = 0
            for ch, key in ((1, "ai8_ch1_open"), (2, "ai8_ch2_open")):
                if faults.get(key):
                    img[ch - 1] = rng.randint(0, 12)
            for ch in range(2, 8):
                img[ch] = 0
            for ch in range(8):
                img[0x1000 + ch] = 3     # 通道模式：4–20 mA（待核对）
        if t.name == "rika_thp":
            img[0x07D0], img[0x07D1] = dev.unit_id, 2   # 模拟时已改成地址 2 / 9600


SILENT = {"ddsu666": "meter_silent", "waveshare_ai8ch": "ai8_silent", "rika_thp": "thp_silent"}


async def on_access(image, unit_fault, faults: Faults, func_code, start_address, address, count, registers, set_values):
    if set_values is not None:            # 模拟器同样拒绝一切写入
        return ExcCodes.ILLEGAL_FUNCTION
    if unit_fault and faults.get(unit_fault):
        await asyncio.sleep(1.0)          # 不应答（主站超时）
        return ExcCodes.DEVICE_FAILURE
    off = address - start_address
    registers[off:off + count] = image[address:address + count]
    return None


# ---------------------------------------------------------------- 插座（HTTP）
async def plug_server(port: int, b: Bench):
    async def handle(reader, writer):
        try:
            line = (await reader.readline()).decode(errors="replace")
            while (await reader.readline()) not in (b"\r\n", b"\n", b""):
                pass
            path = line.split(" ")[1] if " " in line else "/"
            if path.startswith("/miot/"):
                body, code = json.dumps({"switch_on": b.plug_on(), "model": "xiaomi plug 4 (sim)"}), "200 OK"
            else:
                body, code = '{"error":"not found"}', "404 Not Found"
            writer.write(f"HTTP/1.0 {code}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode())
            await writer.drain()
        finally:
            writer.close()
    srv = await asyncio.start_server(handle, os.environ.get("SIM_BIND", "0.0.0.0"), port)
    log.info("plug http on :%d", port)
    return srv


# ---------------------------------------------------------------- UG65 上行
def iso_now() -> str:
    dt = datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


class Ug65:
    """模拟 UG65 内置网络服务器推 MQTT 的上行（ChirpStack v3 风格信封，待用真实上行核对）。"""

    def __init__(self, site, cfg: dict, b: Bench, rng: random.Random, faults: Faults):
        self.cfg, self.b, self.rng, self.f = cfg, b, rng, faults
        self.devs = [d for d in site.devices if d.template.transport == "lorawan"]
        self.state = {d.id: {"fcnt": rng.randint(100, 900), "rssi": d.params.get("rssi0", -75.0), "next": time.time() + rng.uniform(3, 15),
                             "battery": 97.0, "env": {"t": 20.6, "rh": 50.0, "pa": 101.55}} for d in self.devs}
        self.cli = None
        self.sent = self.lost = 0

    def connect(self):
        import paho.mqtt.client as mqtt
        cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.cfg.get("client_id", "ug65-sim"),
                          clean_session=True, protocol=mqtt.MQTTv311)
        cli.username_pw_set(os.environ.get("UG65_MQTT_USER", "ug65-lab-01"), os.environ.get("UG65_MQTT_PASSWORD", ""))
        cli.reconnect_delay_set(1, 30)
        cli.connect_async(os.environ.get("MQTT_HOST", "mosquitto"), int(os.environ.get("MQTT_PORT", "1883")), 30)
        cli.loop_start()
        self.cli = cli

    def uplink(self, d) -> dict:
        st = self.state[d.id]
        st["fcnt"] += 1
        st["rssi"] += self.rng.gauss(0, 1.5) + (d.params.get("rssi0", -75.0) - st["rssi"]) * 0.1
        rssi = round(st["rssi"] + self.rng.gauss(0, 2))
        snr = round(max(-5.0, min(12.0, 8 + (rssi + 80) * 0.15 + self.rng.gauss(0, 1.2))), 1)
        e = st["env"]
        e["t"] += (self.b.env["t"] - 0.8 - e["t"]) * 0.2 + self.rng.gauss(0, 0.05)
        e["rh"] += (self.b.env["rh"] - 2 - e["rh"]) * 0.2 + self.rng.gauss(0, 0.2)
        e["pa"] = self.b.env["pa"] - 0.05 + self.rng.gauss(0, 0.02)
        msg = {"applicationID": "1", "applicationName": "newco-lab", "deviceName": d.params.get("name", d.id),
               "devEUI": d.params["dev_eui"],
               "rxInfo": [{"gatewayID": self.cfg.get("gateway_eui", "24e124fffef0a165"), "name": "UG65-lab",
                           "time": iso_now(), "rssi": rssi, "loRaSNR": snr, "channel": self.rng.randint(0, 7), "rfChain": 0}],
               "txInfo": {"frequency": 470300000 + 200000 * self.rng.randint(0, 7), "dr": 3},
               "adr": True, "fCnt": st["fcnt"], "fPort": 85}
        if d.template.params.get("decoder") == "milesight_em300":
            st["battery"] = max(1.0, st["battery"] - 0.0002)
            msg["data"] = base64.b64encode(encode_em300_tlv(round(st["battery"]), e["t"], e["rh"])).decode()
            msg["object"] = {"battery": round(st["battery"]), "temperature": round(e["t"], 1), "humidity": round(e["rh"] * 2) / 2}
        else:   # UC100：Modbus 通道原始寄存器值
            msg["object"] = {"modbus_chn_1": round(e["rh"] * 10), "modbus_chn_2": round(e["t"] * 10), "modbus_chn_3": round(e["pa"] * 10)}
        return msg

    def tick(self):
        now = time.time()
        for d in self.devs:
            st = self.state[d.id]
            if now < st["next"]:
                continue
            st["next"] = now + float(d.template.params.get("report_interval_s", 60)) / float(os.environ.get("SIM_SPEED", "1") or 1) \
                + self.rng.uniform(-0.5, 0.5)
            if d.id in (self.f.get("lora_offline") or []):
                continue                     # 设备停发（没电 / 拔天线）：fCnt 不涨
            msg = self.uplink(d)
            loss = self.f.get("lora_loss_pct")
            loss = float(self.cfg.get("loss_pct", 3.5) if loss is None else loss)
            if self.rng.random() * 100 < loss:
                self.lost += 1
                continue                     # 空口丢包：fCnt 已经涨了，平台看到空洞
            self.sent += 1
            if self.cli:
                self.cli.publish(self.cfg.get("topic", "lora/ug65-lab-01/uplink"), json.dumps(msg), qos=1)


# ---------------------------------------------------------------- 主循环
STATE_MAX_AGE_S = 3600


def save_state(b: Bench, path: Path) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"saved_at": time.time(), "p": b.p, "running": b.running, "energy_kwh": b.energy_kwh,
                               "env": b.env}))
    tmp.replace(path)


def restore_state(b: Bench, path: Path | None) -> bool:
    if not path or not path.is_file():
        return False
    try:
        d = json.loads(path.read_text())
        if time.time() - d["saved_at"] > STATE_MAX_AGE_S:
            b.energy_kwh = float(d.get("energy_kwh", b.energy_kwh))   # 电能表读数不回退
            return False
        b.p, b.running, b.energy_kwh = float(d["p"]), bool(d["running"]), float(d["energy_kwh"])
        b.env.update(d.get("env") or {})
        return True
    except Exception:  # noqa: BLE001
        return False


async def physics_loop(site, images, b: Bench, ug: Ug65, faults: Faults, rng: random.Random):
    cfg = site.simulator
    dt = cfg.get("step_s", 0.2)
    speed = float(os.environ.get("SIM_SPEED", "1") or 1)
    state_path = Path(os.environ["SIM_STATE_PATH"]) if os.environ.get("SIM_STATE_PATH") else None
    if restore_state(b, state_path):
        log.info("restored: P=%.3f running=%s E=%.3f kWh", b.p, b.running, b.energy_kwh)
    else:
        for _ in range(int(cfg.get("warmup_s", 300) / dt)):
            b.step(dt)
        b.t = 0.0
        log.info("warmed up: P=%.3f running=%s", b.p, b.running)
    write_registers(site, images, b, rng, faults)
    n = 0
    while True:
        b.step(dt)
        write_registers(site, images, b, rng, faults)
        n += 1
        if n % max(1, int(1 / dt)) == 0:
            faults.reload()
            ug.tick()
        if state_path and n % max(1, int(2 / dt)) == 0:
            try:
                save_state(b, state_path)
            except OSError as e:
                log.warning("save state: %s", e)
        if n % int(10 / dt) == 0:
            p1, p2 = b.manifold()
            log.info("P=%.3f PT1=%.3f PT2=%.3f %s %.3f kW valve=%.0f%% q_comp=%.1f q_valve=%.1f leak=%.2f L/min starts=%d "
                     "lora sent=%d lost=%d plug=%s", b.p, p1, p2, "RUN " if b.running else "STOP", b.p_inst, b.valve * 100,
                     b.q_comp, b.q_valve, b.q_leak, b.starts, ug.sent, ug.lost, "on" if b.plug_on() else "OFF")
        await asyncio.sleep(dt / speed)


async def main_async(path: str):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    site = load_site(path)
    cfg = site.simulator
    rng = random.Random(cfg.get("seed", 7))
    faults = Faults(Path(os.environ["SIM_FAULTS_PATH"]) if os.environ.get("SIM_FAULTS_PATH") else None)
    faults.reload()
    b = Bench(cfg, rng, faults)
    ug = Ug65(site, cfg.get("ug65", {}), b, rng, faults)
    if os.environ.get("UG65_MQTT_PASSWORD"):
        ug.connect()
    else:
        log.warning("UG65_MQTT_PASSWORD not set: LoRa uplinks are generated but not published")
    images, devices = {}, []
    for dev in site.devices:
        if dev.template.transport != "modbus":
            continue
        img = images.setdefault(dev.unit_id, [0] * REG_SPACE)
        devices.append(SimDevice(id=dev.unit_id, simdata=[SimData(0, count=REG_SPACE, datatype=DataType.REGISTERS)],
                                 action=partial(on_access, img, SILENT.get(dev.template.name), faults)))
    task = asyncio.create_task(physics_loop(site, images, b, ug, faults, rng))
    await asyncio.sleep(0)
    await plug_server(int(cfg.get("plug_http_port", 5022)), b)
    lst = cfg.get("listen", {"link": "tcp", "port": 5021})
    log.info("RS485 sim (Modbus RTU frames) on %s, units=%s", lst, sorted(images))
    if lst.get("link") == "serial":   # 例：socat -d -d pty,raw,echo=0,link=/tmp/ttyV0 pty,raw,echo=0,link=/tmp/ttyV1
        await StartAsyncSerialServer(context=devices, port=lst["port"], framer=FramerType.RTU,
                                     baudrate=int(lst.get("baudrate", 9600)), bytesize=8, parity="N", stopbits=1)
    else:
        await StartAsyncTcpServer(context=devices, address=(os.environ.get("SIM_BIND", "0.0.0.0"), int(lst.get("port", 5021))), framer=FramerType.RTU)
    task.cancel()


def fault_cli(args: list[str]) -> None:
    """python -m newco.sim_lab fault ai8_ch1_open=1 plug_off=0 lora_offline=em300-1 ... | fault clear | fault show"""
    path = Path(os.environ.get("SIM_FAULTS_PATH", "/data/faults.json"))
    d = {}
    if path.is_file():
        d = json.loads(path.read_text() or "{}")
    if args and args[0] == "clear":
        d = {}
    elif args and args[0] != "show":
        for a in args:
            k, _, v = a.partition("=")
            if v in ("", "null", "none"):
                d.pop(k, None)
            elif k == "lora_offline":
                d[k] = [x for x in v.split(",") if x]
            elif v.lower() in ("1", "true", "on", "yes"):
                d[k] = True
            elif v.lower() in ("0", "false", "off", "no"):
                d.pop(k, None)
            else:
                d[k] = float(v)
    path.write_text(json.dumps(d))
    print(json.dumps(d))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "fault":
        fault_cli(sys.argv[2:])
    else:
        asyncio.run(main_async(sys.argv[1] if len(sys.argv) > 1 else "config/site-lab.yaml"))
