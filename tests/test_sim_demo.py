"""演示站模拟器（newco/sim_demo.py）：寄存器按型号库点表编码，网关驱动按同一份点表解码能读回合理值；故障场景生效。"""
import asyncio
import contextlib
import json
import queue
import random
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from newco import collector, configd, gwconfig, registry, sim_demo
from newco.drivers import ModbusTcpDriver
from newco.pointmap import Device, decode
from newco.simulator import Plant
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
CFG = str(ROOT / "config" / "demo" / "sim-demo.yaml")


def _read(tpl, img):
    out = {}
    for k, p in tpl.points.items():
        v, q = decode(tpl, p, img[p.addr:p.addr + (2 if p.type == "float32" else 1)])
        out[k] = v
    return out


@contextlib.contextmanager
def serve_sim():
    """在随机端口起演示站模拟器（Modbus TCP），返回 (端口, cfg, 原始点表 dict)。"""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg, tpls = sim_demo.load(CFG)
    cfg["simulator"]["listen_port"] = port
    cfg["simulator"]["warmup_s"] = 60
    orig = sim_demo.load
    sim_demo.load = lambda _p: (cfg, tpls)
    loop = asyncio.new_event_loop()

    def serve():
        try:
            loop.run_until_complete(sim_demo.main(CFG))
        except RuntimeError:   # 测试结束时停事件循环
            pass
    threading.Thread(target=serve, daemon=True).start()
    # 等模拟器真正开始监听再交给用例：机器忙（并行跑别的测试 / 构建）时起服务可能要好几秒，
    # 用例自己的重试窗口（约 9 秒）不够，会偶发「connect failed」（#132 本地全量 6 次里 3 次）
    deadline = time.monotonic() + 60
    while True:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            break
        except OSError:
            if time.monotonic() > deadline:
                loop.call_soon_threadsafe(loop.stop)
                raise
            time.sleep(0.1)
    try:
        yield port, cfg
    finally:
        sim_demo.load = orig
        loop.call_soon_threadsafe(loop.stop)


def raw_templates(cfg) -> dict:
    """设备编号 → 型号库点表原文（和平台下发包里 templates 同一份内容）。"""
    import yaml
    pm = yaml.safe_load((Path(CFG).parent / cfg["pointmap"]).read_text(encoding="utf-8"))
    return {d["id"]: (json.loads((Path(CFG).parent / d["template_file"]).read_text(encoding="utf-8")) if "template_file" in d
                      else pm["templates"][d["template"]]) for d in cfg["devices"]}


class SimDemoTest(unittest.TestCase):
    def setUp(self):
        self.cfg, self.tpls = sim_demo.load(CFG)
        self.images = {d["unit_id"]: [0] * sim_demo.REG_SPACE for d in self.cfg["devices"]}
        self.rng = random.Random(1)
        self.plant = Plant(self.cfg["simulator"], self.rng)
        self.pump = sim_demo.Pump(self.cfg["simulator"]["pump"])
        self.faults = sim_demo.Faults(None)

    def run_s(self, seconds, dt=0.5):
        for _ in range(int(seconds / dt)):
            self.plant.step(dt)
            self.pump.step(self.plant.comps[0].state, dt)
        sim_demo.write_registers(self.cfg, self.tpls, self.images, self.plant, self.pump, self.faults, self.rng)

    def unit(self, dev_id):
        d = next(x for x in self.cfg["devices"] if x["id"] == dev_id)
        return _read(self.tpls[dev_id], self.images[d["unit_id"]])

    def test_pump_profile_passes_model_library_validation(self):
        content = json.loads((ROOT / "config" / "demo" / "pump-md520.json").read_text(encoding="utf-8"))
        self.assertEqual(registry.validate_profile(content), [])
        self.assertEqual(len(content["points"]), 10)

    def test_pump_follows_compressor(self):
        self.plant.comps[0].state = "LOAD"
        self.plant.p = 0.5
        self.run_s(30)
        v = self.unit("pump-1")
        self.assertEqual(v["run"], 1)
        self.assertGreater(v["freq_hz"], 40)
        self.assertGreater(v["p_total"], 4)
        self.assertGreater(v["p_discharge"], v["p_suction"])
        m = self.unit("meter-c1")
        self.assertGreater(m["p_total"], 30)

    def test_pump_stops_after_compressor_stops(self):
        self.run_s(5)
        c = self.plant.comps[0]
        c.state, c.load_mpa = "STOP", 0.0   # 不再启机
        for _ in range(240):
            self.plant.step(0.5)
            c.state = "STOP"
            self.pump.step("STOP", 0.5)
        sim_demo.write_registers(self.cfg, self.tpls, self.images, self.plant, self.pump, self.faults, self.rng)
        v = self.unit("pump-1")
        self.assertEqual(v["run"], 0)
        self.assertEqual(v["freq_hz"], 0)
        self.assertEqual(v["p_total"], 0)

    def test_pressure_low_scene(self):
        self.plant.p = 0.66
        sim_demo.write_registers(self.cfg, self.tpls, self.images, self.plant, self.pump, self.faults, self.rng)
        self.assertGreater(self.unit("ai8-01")["p_outlet"], 0.55)
        self.faults.d = {"pressure_low": 1}
        sim_demo.write_registers(self.cfg, self.tpls, self.images, self.plant, self.pump, self.faults, self.rng)
        self.assertLess(self.unit("ai8-01")["p_outlet"], 0.45)

    def test_daytime_cycles_without_false_pressure_low(self):
        """白天 09–13 点：有启停（水泵也跟着停），无故障时出口压力 10 s 均值不会连续 10 s 低于 0.50（Opus 审 PR #70 必须修 1）。"""
        sim = self.cfg["simulator"]
        t0 = datetime(2026, 12, 5, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        for seed in (1200, 1201, 1202, 1203):
            plant = Plant(sim, random.Random(seed))
            plant.clock0 = t0
            pump = sim_demo.Pump(sim["pump"])
            c = plant.comps[0]
            win, low_s, stops, pump_stops, prev, pf = [], 0.0, 0, 0, c.state, 0.0
            for _ in range(int(4 * 3600 / 0.5)):
                plant.step(0.5)
                pump.step(c.state, 0.5)
                stops += prev != "STOP" and c.state == "STOP"
                pump_stops += pf > 0 and pump.f == 0
                prev, pf = c.state, pump.f
                win = (win + [plant.p - sim["outlet_drop_mpa"] * (1 + plant.demand / 10)])[-20:]
                low_s = low_s + 0.5 if len(win) == 20 and sum(win) / 20 < 0.50 else 0.0
                self.assertLess(low_s, 10, f"seed {seed}: 无故障也会开 pressure_low")
            self.assertGreater(stops, 4 * 3, f"seed {seed}: 白天启停太少（每小时至少 3 次）")
            self.assertGreater(pump_stops, 4, f"seed {seed}: 水泵没跟着停")

    def test_idle_scene_keeps_unloading_then_recovers(self):
        sim = self.cfg["simulator"]
        c = self.plant.comps[0]
        base = sim_demo.Base(sim, c)
        self.faults.d = {"idle": 1}
        states = set()
        for _ in range(int(600 / 0.5)):
            sim_demo.apply_faults(sim, c, base, self.faults)
            self.plant.step(0.5)
            self.pump.step(c.state, 0.5)
            states.add(c.state)
        self.assertEqual(c.state, "UNLOAD")          # 10 分钟后仍在卸载空转，没有停机
        self.assertGreater(self.pump.f, 30)            # 水泵跟着空转
        sim_demo.write_registers(self.cfg, self.tpls, self.images, self.plant, self.pump, self.faults, self.rng)
        self.assertAlmostEqual(self.unit("meter-c1")["p_total"], 37 / 0.93 * 0.32, delta=1.5)   # 空载功率约 12.7 kW
        self.faults.d = {}
        sim_demo.apply_faults(sim, c, base, self.faults)
        self.assertEqual(c.idle_stop_s, 30)
        self.assertEqual(sim["demand"]["base_m3min"], 4.0)

    def test_faults_file_not_object_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "f.json"
            f.write_text("1")
            fl = sim_demo.Faults(f)
            fl.reload()
            self.assertFalse(fl.on("idle"))

    def test_fault_cli(self):
        with tempfile.TemporaryDirectory() as d:
            import os
            os.environ["SIM_FAULTS_PATH"] = str(Path(d) / "f.json")
            try:
                self.assertEqual(sim_demo.fault_cli(["idle"]), 0)
                self.assertEqual(json.loads(Path(d, "f.json").read_text()), {"idle": 1})
                self.assertEqual(sim_demo.fault_cli(["clear"]), 0)
                self.assertEqual(json.loads(Path(d, "f.json").read_text()), {})
                self.assertEqual(sim_demo.fault_cli(["bogus"]), 2)
            finally:
                del os.environ["SIM_FAULTS_PATH"]


class SimDemoTcpTest(unittest.TestCase):
    """真网关驱动经 Modbus TCP 读模拟器（和虚拟网关走同一段代码）。"""

    def test_gateway_driver_reads_all_units(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        cfg, tpls = sim_demo.load(CFG)
        cfg["simulator"]["listen_port"] = port
        cfg["simulator"]["warmup_s"] = 60
        orig = sim_demo.load
        sim_demo.load = lambda _p: (cfg, tpls)
        loop = asyncio.new_event_loop()
        def serve():
            try:
                loop.run_until_complete(sim_demo.main(CFG))
            except RuntimeError:   # 测试结束时停事件循环
                pass
        th = threading.Thread(target=serve, daemon=True)
        th.start()
        try:
            drv = ModbusTcpDriver({"id": "bus-1", "driver": "modbus_tcp", "host": "127.0.0.1", "port": port, "timeout_s": 1.0})
            got = {}
            for _ in range(50):
                try:
                    for d in cfg["devices"]:
                        dev = Device(d["id"], "bus-1", d["unit_id"], tpls[d["id"]])
                        for poll in dev.template.polls:
                            for r in drv.read(dev, poll):
                                got[(r.d, r.k)] = (r.v, r.q)
                    break
                except Exception as e:   # noqa: BLE001  服务还没起来
                    last = e
                    time.sleep(0.2)
            self.assertIn(("pump-1", "fault_code"), got, repr(locals().get("last")))
            self.assertEqual(got[("pump-1", "fault_code")], (0, "GOOD"))
            self.assertEqual(len([k for k in got if k[0] == "pump-1"]), 10)
            self.assertTrue(0.3 < got[("ai8-01", "p_tank")][0] < 0.9)
            self.assertIn(("meter-c1", "energy_imp_kwh"), got)
            drv.close()
        finally:
            sim_demo.load = orig
            loop.call_soon_threadsafe(loop.stop)


class PushCollectTest(unittest.TestCase):
    """平台签名下发配置 → 网关验签、对模拟器试读通过并落盘 → 按落盘配置建驱动采一拍：3 个从站的点表测点都读到 GOOD。
    （之后的 MQTT 上报 / 入库是现有网关和 ingest 链路，tests/test_gateway、test_ingest_* 覆盖；不在这里重复。）"""

    def test_signed_push_trial_read_and_collect(self):
        GW = "gw-demo-t"
        ident = {"id": GW, "tenant": "t-demo", "site": "st-demo-t"}
        with serve_sim() as (port, cfg), tempfile.TemporaryDirectory() as d:
            raws = raw_templates(cfg)
            content = {"schema": 1, "gateway": dict(ident, poll_interval_s=1), "data_source": "field", "simulator": {},
                       "buses": [{"id": "com1", "driver": "modbus_tcp", "host": "127.0.0.1", "port": port, "timeout_s": 1.0}],
                       "templates": raws,
                       "profiles": {k: {"profile_id": i + 1, "model_id": i + 1, "version": 1} for i, k in enumerate(raws)},
                       "devices": [{"id": x["id"], "bus": "com1", "template": x["id"], "unit_id": x["unit_id"], "name": x["id"]}
                                   for x in cfg["devices"]]}
            signer = configd.Signer.generate()
            msg = configd.build_message(signer, GW, 1, "abcdef012345", content, "2026-12-05T00:00:00+00:00").encode()
            acks = []
            for _ in range(30):   # 模拟器线程刚起，端口可能还没监听
                ap = gwconfig.Applier(GW, ident, signer.public_b64, gwconfig.Store(d), "9.9.9")
                acks, restart = ap.handle(msg)
                if restart:
                    break
                time.sleep(0.3)
            self.assertTrue(restart, acks)
            self.assertEqual([a["status"] for a in acks], ["received"])
            ap = gwconfig.Applier(GW, ident, signer.public_b64, gwconfig.Store(d), "9.9.9")
            ap.recover()
            site = ap.load_current()
            self.assertIsNotNone(site)
            workers, pushers = collector.build_drivers(site, queue.Queue(), {}, 1.0)
            self.assertEqual((len(workers), pushers), (1, []))
            got = {(r.d, r.k): r for r in workers[0].poll_once(0)}
            workers[0].driver.close()
            for x in cfg["devices"]:
                keys = {p["key"] for p in raws[x["id"]]["points"]}
                self.assertTrue(keys, x["id"])
                for k in keys:
                    self.assertEqual(got[(x["id"], k)].q, "GOOD", (x["id"], k))
            self.assertTrue(0.3 < got[("ai8-01", "p_tank")].v < 0.9)


if __name__ == "__main__":
    unittest.main()
