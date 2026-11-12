"""场景模块（冷站）：受限表达式、派生测点、告警三态 / 滞回、冷站模拟器能量闭合。"""
import random
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from newco import scene
from newco.pointmap import load_site
from newco.psychro import wet_bulb_stull
from newco.sim_chiller import K_W, ChillerPlant, warm_up


class ExprTest(unittest.TestCase):
    def test_whitelist(self):
        for bad in ("__import__('os')", "a.b", "[1, 2]", "x if y else open('f')", "'s'", "lambda: 1"):
            with self.assertRaises((scene.ExprError, SyntaxError)):
                scene.compile_expr(bad)

    def test_none_and_ratio(self):
        ev = lambda s, **env: scene.evaluate(scene.compile_expr(s), env)  # noqa: E731
        self.assertIsNone(ev("a + 1", a=None))
        self.assertIsNone(ev("ratio(a, b, 10)", a=5, b=3))
        self.assertAlmostEqual(ev("ratio(a, b, 1)", a=6, b=3), 2)
        self.assertIsNone(ev("a / b", a=1, b=0))
        self.assertEqual(ev("on(a) + on(b)", a=1.0, b=0.0), 1)
        self.assertIsNone(ev("when(a > 1, b)", a=None, b=2))
        self.assertIsNone(ev("when(a > 1, b)", a=0, b=2))
        self.assertEqual(ev("a > 1 and b < 2", a=2, b=1), 1)

    def test_cycle_and_unknown(self):
        sc = {"refs": {"x": "d:x"}, "derived": {"a": {"expr": "b + 1"}, "b": {"expr": "a + 1"}}}
        sc["_compiled"] = {k: scene.compile_expr(v["expr"]) for k, v in sc["derived"].items()}
        with self.assertRaises(scene.ExprError):
            scene._topo(sc)
        sc = {"refs": {}, "derived": {"a": {"expr": "nope + 1"}}}
        sc["_compiled"] = {"a": scene.compile_expr("nope + 1")}
        with self.assertRaises(scene.ExprError):
            scene._topo(sc)

    def test_wet_bulb(self):
        self.assertAlmostEqual(wet_bulb_stull(20, 50), 13.7, delta=0.3)   # Stull (2011) 原文示例
        self.assertAlmostEqual(wet_bulb_stull(35, 58), 28.1, delta=0.4)


class ChillerSceneTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sc = scene.load_scene("st-chiller-01")
        site = load_site("config/site-chiller.yaml")
        t0 = datetime(2026, 11, 13, 14, 0, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()   # 周五 14:00
        cls.plant = ChillerPlant(site.simulator, random.Random(3), clock0=t0)
        warm_up(cls.plant, 7200, 5.0)
        r = cls.plant.readings()
        cls.latest = {f"{d}:{k}": v for d, kv in r.items() for k, v in kv.items()}
        cls.env = scene.compute_all(cls.sc, scene.ref_values(cls.sc, cls.latest))

    def test_module(self):
        self.assertEqual(scene.module_of("st-chiller-01"), "chiller")
        self.assertEqual(scene.module_of("st-demo-01"), "aircomp")
        self.assertIsNone(scene.load_scene("st-demo-01"))

    def test_daytime_physics(self):
        e = self.env
        self.assertEqual(e["n_run"], 2)
        self.assertTrue(6.8 < e["t_chws"] < 7.6, e["t_chws"])
        self.assertTrue(30 < e["t_cws"] < 33.5 and 34 < e["t_cwr"] < 38.5, (e["t_cws"], e["t_cwr"]))
        self.assertTrue(3.6 < e["eer"] < 5.0, e["eer"])
        self.assertTrue(4.5 < e["cop_ch"] < 6.0, e["cop_ch"])
        self.assertLess(abs(e["heat_balance"]), 5)          # 能量闭合（Codex 8）
        self.assertGreater(e["approach_ct2"] - e["approach_ct1"], 1.3)   # 问题 ②
        self.assertGreater(e["cond_app_ch1"], e["cond_app_ch2"] + 1)     # 问题 ③
        self.assertAlmostEqual(e["kw_rt"], 3.517 / e["eer"], places=3)

    def test_night_low_dt(self):
        site = load_site("config/site-chiller.yaml")
        t0 = datetime(2026, 11, 13, 2, 0, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        p = ChillerPlant(site.simulator, random.Random(4), clock0=t0)
        warm_up(p, 7200, 5.0)
        r = p.readings()
        env = scene.compute_all(self.sc, scene.ref_values(self.sc, {f"{d}:{k}": v for d, kv in r.items() for k, v in kv.items()}))
        self.assertEqual(env["n_run"], 1)
        self.assertLess(env["dt_chw"], 3.0)                  # 问题 ①：大流量小温差
        self.assertAlmostEqual(r["chwp-1"]["freq_hz"] + r["chwp-2"]["freq_hz"], 42, delta=0.5)

    def test_alarm_three_state(self):
        env = dict(self.env)
        act, unk = scene.eval_alarms(self.sc, env, set(), False)
        self.assertIn(("tower_imbalance", "ct-2"), act)
        self.assertNotIn(("chw_supply_high", "sh"), act)
        env["t_chws"] = 9.4
        act, _ = scene.eval_alarms(self.sc, env, set(), False)
        self.assertIn(("chw_supply_high", "sh"), act)
        env["t_chws"] = 8.7    # 已开：恢复阈值 8.5 → 仍成立（滞回）
        act, _ = scene.eval_alarms(self.sc, env, {("chw_supply_high", "sh")}, False)
        self.assertIn(("chw_supply_high", "sh"), act)
        act, unk = scene.eval_alarms(self.sc, env, {("chw_supply_high", "sh")}, True)   # 加减机后：不判
        self.assertIn(("chw_supply_high", "sh"), unk)
        env["t_chws"] = None
        act, unk = scene.eval_alarms(self.sc, env, set(), False)
        self.assertIn(("chw_supply_high", "sh"), unk)
        env["fault_ch2"] = 1.0
        act, _ = scene.eval_alarms(self.sc, env, set(), False)
        self.assertEqual(act[("equip_fault", "ch-2")]["severity"], "critical")

    def test_trip_fault(self):
        site = load_site("config/site-chiller.yaml")
        p = ChillerPlant(site.simulator, random.Random(5), clock0=datetime(2026, 11, 13, 14, 0, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp())
        warm_up(p, 3600, 5.0)
        p.faults.d = {"chiller_trip": ["ch-2"]}
        p.faults.reload = lambda: None
        for _ in range(60):
            p.step(5.0)
        r = p.readings()
        self.assertEqual(r["ch-2"]["fault"], 1)
        self.assertEqual(r["ch-2"]["run"], 0)
        self.assertEqual(r["chwp-2"]["run"], 0)
        self.assertEqual(r["ch-1"]["run"], 1)

    def test_q_formula(self):
        e = self.env
        q = K_W * self.latest["fm-chw:flow_m3h"] * (self.latest["ai-chw:chw_return_c"] - self.latest["ai-chw:chw_supply_c"])
        self.assertAlmostEqual(e["q_chw"], q, places=6)


class SiteConfigTest(unittest.TestCase):
    def test_twin_config_compiles(self):
        import json
        from newco import twin_site
        with open("config/twin/st-chiller-01.json", encoding="utf-8") as f:
            out = twin_site.compile_site(json.load(f))
        self.assertEqual([i for i in out["issues"] if i["level"] == "error"], [])
        self.assertIn("view2d", out)
        self.assertEqual(len(out["topology"]["pipes"]), 22)

    def test_templates_and_points(self):
        from newco.pointmap import load_site
        site = load_site("config/site-chiller.yaml")
        self.assertEqual(len(site.devices), 15)
        with open("deploy/db/init/97-chiller-station.sql", encoding="utf-8") as f:
            sql = f.read()
        for d in site.devices:
            for k in d.template.points:
                self.assertIn(f"('{d.id}', '{k}',", sql)
        sc = scene.load_scene("st-chiller-01")
        refs = {f"{d.id}:{k}" for d in site.devices for k in d.template.points}
        self.assertEqual(set(sc["refs"].values()) - refs, set())


if __name__ == "__main__":
    unittest.main()
