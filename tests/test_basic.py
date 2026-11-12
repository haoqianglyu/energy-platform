"""python -m unittest discover -s tests -v （在 app 镜像里跑）"""
import unittest

from newco.modbus_ro import ForbiddenFunctionCode, ReadOnlyModbusTcp
from newco.pointmap import BAD_OPEN, BAD_OVER, GOOD, decode, encode, load_site

SITE = load_site("config/site-sim.yaml")


class PointmapTest(unittest.TestCase):
    def test_float_roundtrip(self):
        t = SITE.devices[0].template
        for key, v in [("p_total", 39.87), ("u_a", 229.4), ("i_a", 61.2), ("pf_total", 0.87), ("freq", 50.01)]:
            p = t.points[key]
            got, q = decode(t, p, encode(t, p, v))
            self.assertEqual(q, GOOD)
            self.assertAlmostEqual(got, v, places=3)

    def test_ma_linear_acceptance(self):
        # 方案 3.3 验收点：4 / 12 / 20 mA → 0 / 0.8 / 1.6 MPa
        t = SITE.devices[3].template
        p = t.points["p_tank"]
        for ua, mpa in [(4000, 0.0), (12000, 0.8), (20000, 1.6)]:
            v, q = decode(t, p, [ua])
            self.assertAlmostEqual(v, mpa, places=6)
            self.assertEqual(q, GOOD)
        self.assertEqual(decode(t, p, [3000])[1], BAD_OPEN)
        self.assertEqual(decode(t, p, [21000])[1], BAD_OVER)
        self.assertEqual(encode(t, p, 0.65), [10500])

    def test_fc_whitelist(self):
        drv = ReadOnlyModbusTcp("127.0.0.1", 1)
        for fc in (1, 2, 5, 6, 15, 16, 23):
            with self.assertRaises(ForbiddenFunctionCode):
                drv.read(fc, 1, 0, 1)


class SimulatorVsdTest(unittest.TestCase):
    def test_site2_pressure_band(self):
        # 2 号模拟站：变频机恒压，白天压力应落在 0.62–0.72 MPa
        import random
        from newco.simulator import Plant
        site = load_site("config/site-sim-02.yaml")
        self.assertEqual(site.gateway["id"], "gw-sim-02")
        cfg = dict(site.simulator)
        cfg["demand"] = {k: v for k, v in cfg["demand"].items() if k != "night"}
        plant = Plant(cfg, random.Random(1))
        ps = []
        for i in range(int(3600 / cfg["step_s"])):
            plant.step(cfg["step_s"])
            if i > 600:
                ps.append(plant.p)
        ps.sort()
        self.assertGreater(ps[len(ps) // 20], 0.60)
        self.assertLess(ps[len(ps) * 19 // 20], 0.73)


if __name__ == "__main__":
    unittest.main()
