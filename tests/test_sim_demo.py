"""演示站模拟器（newco/sim_demo.py）：寄存器按型号库点表编码，网关驱动按同一份点表解码能读回合理值；故障场景生效。"""
import asyncio
import json
import random
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from newco import registry, sim_demo
from newco.drivers import ModbusTcpDriver
from newco.pointmap import Device, decode
from newco.simulator import Plant

ROOT = Path(__file__).resolve().parent.parent
CFG = str(ROOT / "config" / "demo" / "sim-demo.yaml")


def _read(tpl, img):
    out = {}
    for k, p in tpl.points.items():
        v, q = decode(tpl, p, img[p.addr:p.addr + (2 if p.type == "float32" else 1)])
        out[k] = v
    return out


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
        self.assertGreater(v["p_outlet"], v["p_inlet"])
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


if __name__ == "__main__":
    unittest.main()
