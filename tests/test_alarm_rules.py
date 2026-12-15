"""第 15 段告警规则入库：不连库的部分（种子行 → 快照 → 解析与 YAML 等价、防抖清零、来源开关和回退）。"""
import os
import unittest
from unittest import mock

from newco import alarm_rules as AR
from newco import scene as scene_mod
from newco.diag_task import load_yaml, rules_for

STATIONS = ["st-lab-01", "st-demo-01", "st-demo-02", "st-demo-03", "st-chiller-01"]


def db_like_snapshot(rules_yaml=None, scenes=None):
    """模拟「种子写库 → 从库读回」：行按 sort 排、带 enabled，覆盖行带站码。"""
    rules_yaml = rules_yaml or load_yaml("alarm-rules.yaml")
    scenes = scenes if scenes is not None else {c: scene_mod.load_scene(c) for c in AR.scene_stations()}
    defs, ovs = AR.seed_rows(rules_yaml, scenes)
    defs = [{**d, "enabled": True} for d in defs]
    return AR.snapshot_from_rows(sorted(defs, key=lambda d: d["sort"]), ovs)


class EquivalenceTest(unittest.TestCase):
    def test_five_stations_identical(self):
        y, d = load_yaml("alarm-rules.yaml"), db_like_snapshot()
        for code in STATIONS:
            with self.subTest(code=code):
                a, b = rules_for(y, code), rules_for(d, code)
                self.assertEqual(AR.diff(a, b), [])
                self.assertEqual(a, b)

    def test_lab_nulls_disable(self):
        r = rules_for(db_like_snapshot(), "st-lab-01")
        self.assertNotIn("band_wide", r)
        self.assertNotIn("cycles_high", r)
        self.assertEqual(r["pressure_low"]["min_mpa"], 0.10)
        self.assertEqual(r["pressure_low"]["severity"], "warning")
        self.assertEqual(rules_for(db_like_snapshot(), "st-demo-01")["pressure_low"]["min_mpa"], 0.50)

    def test_modules_carried(self):
        for snap in (load_yaml("alarm-rules.yaml"), db_like_snapshot()):
            ch = rules_for(snap, "st-chiller-01")
            self.assertEqual(ch["chw_supply_high"]["_module"], "chiller")
            self.assertTrue(ch["chw_supply_high"]["_scene"])
            self.assertEqual(ch["gateway_offline"]["_module"], "platform")
            self.assertNotIn("pressure_low", ch)   # 冷站不跑空压站规则
            self.assertEqual(rules_for(snap, "st-demo-01")["band_wide"]["_module"], "aircomp")

    def test_scene_text_from_raw_params(self):
        snap = db_like_snapshot()
        raw = snap["_scenes"]["st-chiller-01"]["chw_supply_high"]
        self.assertEqual(raw["threshold"], 9.0)
        self.assertEqual(raw["clear"], 8.5)
        self.assertNotIn("text", raw)   # 库里存数值，文案解析时现算
        self.assertIn("9", rules_for(snap, "st-chiller-01")["chw_supply_high"]["text"])

    def test_db_edit_changes_resolution(self):
        snap = db_like_snapshot()
        snap["rules"]["gateway_offline"]["max_age_s"] = 45
        self.assertEqual(rules_for(snap, "st-demo-02")["gateway_offline"]["max_age_s"], 45)
        snap["stations"].setdefault("st-demo-02", {})["point_stale"] = None
        self.assertNotIn("point_stale", rules_for(snap, "st-demo-02"))

    def test_disabled_def_and_model_scope_not_in_snapshot(self):
        defs, ovs = AR.seed_rows(load_yaml("alarm-rules.yaml"), {})
        defs = [{**d, "enabled": d["code"] != "plug_off"} for d in defs]
        defs.append({"code": "temp_high", "scope": "model", "module": "aircomp", "scene": None, "sort": 99,
                     "params": {"severity": "warning"}, "enabled": True})
        snap = AR.snapshot_from_rows(defs, ovs)
        self.assertNotIn("plug_off", snap["rules"])
        self.assertNotIn("temp_high", snap["rules"])


class SeedRowsTest(unittest.TestCase):
    def test_scopes(self):
        defs, ovs = AR.seed_rows(load_yaml("alarm-rules.yaml"), {})
        by = {d["code"]: d for d in defs}
        self.assertEqual((by["gateway_offline"]["scope"], by["gateway_offline"]["module"]), ("platform", "platform"))
        self.assertEqual((by["band_wide"]["scope"], by["band_wide"]["module"]), ("scene", "aircomp"))
        lab = {o["rule_code"]: o for o in ovs if o["station_code"] == "st-lab-01"}
        self.assertFalse(lab["band_wide"]["enabled"])
        self.assertTrue(lab["pressure_low"]["enabled"])

    def test_unknown_rule_refused(self):
        y = load_yaml("alarm-rules.yaml")
        y["rules"]["brand_new"] = {"severity": "info"}
        with self.assertRaises(ValueError):
            AR.seed_rows(y, {})

    def test_ur_prefix_refused(self):
        """ur_ 前缀留给自动化规则（自动化 A 期 R1）：内置规则、场景规则都不能用。"""
        from newco import diag_task as DT
        y = load_yaml("alarm-rules.yaml")
        y["rules"]["ur_1"] = {"severity": "info"}
        with mock.patch.dict(DT.RULE_MODULE, {"ur_1": "platform"}):   # 先过「已登记模块」那条检查
            with self.assertRaises(ValueError) as e:
                AR.seed_rows(y, {})
        self.assertIn("ur_1", str(e.exception))
        sc = {"alarms": [{"rule": "ur_7", "subject": "a", "op": ">", "threshold": 1.0, "severity": "warning"}]}
        with mock.patch.object(scene_mod, "module_of", return_value="chiller"):
            with self.assertRaises(ValueError) as e:
                AR.seed_rows(load_yaml("alarm-rules.yaml"), {"st-x": sc})
        self.assertIn("自动化规则", str(e.exception))
        # 现有 YAML + 全部场景配置没有 ur_ 前缀的规则（照常通过）
        defs, _ = AR.seed_rows(load_yaml("alarm-rules.yaml"), {c: scene_mod.load_scene(c) for c in AR.scene_stations()})
        self.assertFalse([d["code"] for d in defs if d["code"].startswith("ur_")])

    def test_scene_inconsistent_same_name_refused(self):
        sc = {"alarms": [
            {"rule": "x_high", "subject": "a", "op": ">", "threshold": 1.0, "severity": "warning"},
            {"rule": "x_high", "subject": "b", "op": ">", "threshold": 2.0, "severity": "warning"}]}
        with mock.patch.object(scene_mod, "module_of", return_value="chiller"):
            with self.assertRaises(ValueError) as e:
                AR.scene_rule_rows("st-x", sc)
        self.assertIn("threshold", str(e.exception))

    def test_scene_same_name_consistent_keeps_first(self):
        rows = AR.scene_rule_rows("st-chiller-01", scene_mod.load_scene("st-chiller-01"))
        codes = [r["code"] for r in rows]
        self.assertEqual(len(codes), len(set(codes)))
        eq = next(r for r in rows if r["code"] == "equip_fault")
        self.assertEqual(eq["params"]["label"], "CH-1 故障信号")


class DebounceResetTest(unittest.TestCase):
    def test_first_seen_is_not_a_change(self):
        self.assertEqual(AR.changed_rules(None, {"a": "1"}), set())
        self.assertEqual(AR.changed_rules({}, {"a": "1"}), set())

    def test_changed_only_when_params_differ(self):
        r1 = rules_for(load_yaml("alarm-rules.yaml"), "st-demo-01")
        r2 = {k: dict(v) for k, v in r1.items()}
        r2["pressure_low"]["min_mpa"] = 0.55
        del r2["plug_off"]                                # 停用不算「参数变了」
        r2["new_rule"] = {"severity": "info"}             # 新出现的也不算
        self.assertEqual(AR.changed_rules(AR.fingerprint(r1), AR.fingerprint(r2)), {"pressure_low"})
        self.assertEqual(AR.changed_rules(AR.fingerprint(r1), AR.fingerprint(r1)), set())

    def test_reset_clears_pending_and_restarts_clear_timer(self):
        first = {("pressure_low", "outlet"): 100.0, ("point_stale", "m1"): 100.0}
        last = {("pressure_low", "outlet"): 90.0, ("point_stale", "m1"): 90.0}
        AR.reset_debounce({"pressure_low"}, first, last, {("pressure_low", "outlet")}, 500.0)
        self.assertNotIn(("pressure_low", "outlet"), first)       # 待开的重新计时
        self.assertEqual(first[("point_stale", "m1")], 100.0)     # 别的规则不动
        self.assertEqual(last[("pressure_low", "outlet")], 500.0)  # 已开的：恢复计时从现在起，不直接关
        self.assertEqual(last[("point_stale", "m1")], 90.0)

    def test_apply_alarms_after_reset_waits_full_duration(self):
        """参数改了之后，即使条件早就成立，也要按新参数重新满 min_duration_s 才开。"""
        from newco.diag_task import apply_alarms
        c = mock.MagicMock()
        rules = {"pressure_low": {"min_duration_s": 10, "_module": "aircomp"}}
        active = {("pressure_low", "outlet"): {"severity": "warning", "title": "t", "desc": "d", "value": 0.0, "threshold": 0.1}}
        first, last = {("pressure_low", "outlet"): 0.0}, {}
        AR.reset_debounce({"pressure_low"}, first, last, set(), 100.0)
        self.assertEqual(apply_alarms(c, {"id": 1, "tenant": "t"}, active, {}, last, 100.0, rules=rules, first_true=first), [])
        self.assertEqual(apply_alarms(c, {"id": 1, "tenant": "t"}, active, {}, last, 105.0, rules=rules, first_true=first), [])
        self.assertEqual(apply_alarms(c, {"id": 1, "tenant": "t"}, active, {}, last, 110.0, rules=rules, first_true=first),
                         ["open pressure_low/outlet"])

    def test_apply_alarms_writes_resolved_module(self):
        from newco.diag_task import apply_alarms
        c = mock.MagicMock()
        rules = {"chw_supply_high": {"min_duration_s": 0, "_module": "chiller"}}
        active = {("chw_supply_high", "sh"): {"severity": "warning", "title": "t", "desc": "d", "value": 9.5, "threshold": 9.0}}
        apply_alarms(c, {"id": 1, "tenant": "t"}, active, {}, {}, 0.0, rules=rules, first_true={})
        insert = [a for a in c.execute.call_args_list if "INSERT INTO alarm" in a.args[0]]
        self.assertEqual(insert[0].args[1][-1], "chiller")


class WorkerWiringTest(unittest.TestCase):
    """Worker.run_alarms：两轮之间快照里某条规则参数变了 → 该规则待开的防抖计时被清掉；回退值（fresh=False）不清。"""

    def _run(self, w, snap, fresh):
        from newco import diag_task as DT
        w.rule_source = mock.MagicMock()
        w.rule_source.snapshot.return_value = (snap, fresh)
        with mock.patch.object(DT, "station_ctx", return_value={"id": 1, "tenant": "t", "code": "st-demo-01"}), \
                mock.patch.object(DT, "open_alarms", return_value={}), \
                mock.patch.object(DT, "alarm_snapshot", return_value={}), \
                mock.patch.object(DT.diag, "eval_alarms", return_value={}), \
                mock.patch.object(DT, "apply_alarms", return_value=[]):
            w.run_alarms()

    def test_param_change_resets_pending(self):
        from newco.diag_task import Worker
        st = ("t", "st-demo-01")
        w = Worker(mock.MagicMock(), stations=[st])
        a = load_yaml("alarm-rules.yaml")
        self._run(w, a, True)
        w.first_true[st] = {("pressure_low", ""): 1.0, ("point_stale", "m1"): 1.0}
        self._run(w, a, True)                                    # 没变
        self.assertIn(("pressure_low", ""), w.first_true[st])
        b = load_yaml("alarm-rules.yaml")
        b["rules"]["pressure_low"]["min_mpa"] = 0.55
        self._run(w, b, False)                                   # 回退值：不算变
        self.assertIn(("pressure_low", ""), w.first_true[st])
        self._run(w, b, True)                                    # 真变了
        self.assertNotIn(("pressure_low", ""), w.first_true[st])
        self.assertIn(("point_stale", "m1"), w.first_true[st])


    def test_station_lock_taken_before_reading_devices(self):
        """评估一轮必须先拿「评估 / 设备移出」互斥锁再取数（P1-06b）：反过来的话，移出可以插在取数和写告警之间，
        这一轮就会给刚移出的设备新开一条告警。"""
        from newco import diag_task as DT
        st = ("t", "st-demo-01")
        w = DT.Worker(mock.MagicMock(), stations=[st])
        c = w.pool.connection.return_value.__enter__.return_value
        seen = []
        c.execute.side_effect = lambda sql, *a: (seen.append(sql), mock.MagicMock())[1]
        w.rule_source = mock.MagicMock()
        w.rule_source.snapshot.return_value = (load_yaml("alarm-rules.yaml"), True)
        with mock.patch.object(DT, "station_ctx", side_effect=lambda *a: (seen.append("station_ctx"),
                                                                           {"id": 1, "tenant": "t", "code": "st-demo-01"})[1]), \
                mock.patch.object(DT, "open_alarms", side_effect=lambda *a: (seen.append("open_alarms"), {})[1]), \
                mock.patch.object(DT, "alarm_snapshot", return_value={}), \
                mock.patch.object(DT.diag, "eval_alarms", return_value={}), \
                mock.patch.object(DT, "apply_alarms", side_effect=lambda *a, **k: (seen.append("apply_alarms"), [])[1]):
            w.run_alarms()
        lock = next(i for i, x in enumerate(seen) if "pg_advisory_xact_lock(%s, id::int)" in x)
        self.assertLess(lock, seen.index("station_ctx"))
        self.assertLess(seen.index("station_ctx"), seen.index("apply_alarms"))


class SourceTest(unittest.TestCase):
    def test_env_default_and_unknown(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ALARM_RULES_SOURCE", None)
            self.assertEqual(AR.source(), "yaml")
        with mock.patch.dict(os.environ, {"ALARM_RULES_SOURCE": "DB"}):
            self.assertEqual(AR.source(), "db")
        with mock.patch.dict(os.environ, {"ALARM_RULES_SOURCE": "mysql"}):
            self.assertEqual(AR.source(), "yaml")

    def test_yaml_mode_reads_once(self):
        s = AR.Source(None, "yaml")
        with mock.patch.object(AR, "yaml_snapshot", side_effect=AssertionError("不应再读")):
            snap, fresh = s.snapshot()
        self.assertTrue(fresh)
        self.assertIn("rules", snap)

    def test_db_mode_fallbacks(self):
        good = db_like_snapshot()
        pool = mock.MagicMock()
        s = AR.Source(pool, "db")
        with mock.patch.object(AR, "load_db", side_effect=RuntimeError("db down")):
            snap, fresh = s.snapshot()
        self.assertFalse(fresh)
        self.assertEqual(snap, load_yaml("alarm-rules.yaml"))   # 从没读成过 → 退回 YAML
        with mock.patch.object(AR, "load_db", return_value=good):
            snap, fresh = s.snapshot()
        self.assertTrue(fresh)
        self.assertIs(snap, good)
        with mock.patch.object(AR, "load_db", side_effect=RuntimeError("db down")):
            snap, fresh = s.snapshot()
        self.assertFalse(fresh)
        self.assertIs(snap, good)                                # 读成过 → 沿用上一份


if __name__ == "__main__":
    unittest.main()
