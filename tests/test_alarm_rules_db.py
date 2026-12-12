"""第 15 段告警规则入库的数据库测试。没设 TEST_DB_DSN 时跳过（CI python-tests 有临时库）。
迁移 99zb 连跑两遍；种子连跑两遍不新增 / 不改行；5 个站库里的生效规则与 YAML 逐项相同（check 为空）；
rev 触发器；约束；yaml 模式下 YAML 是真相（库里改过的被拉回、YAML 删掉的种子行被删）；db 模式下改过的保留并报告；
db 模式解析出的冷站规则写 alarm.module = chiller；api 账号能跑种子。"""
import os
import unittest
from pathlib import Path

DSN = os.environ.get("TEST_DB_DSN")
MIGRATION = Path(__file__).resolve().parent.parent / "deploy" / "db" / "init" / "99zb-alarm-rules.sql"
STATIONS = ["st-lab-01", "st-demo-01", "st-demo-02", "st-demo-03", "st-chiller-01"]


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AlarmRulesDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.api = psycopg.connect(DSN, autocommit=True)
        cls.api.execute("SET ROLE newco_api")

    @classmethod
    def tearDownClass(cls):
        from newco import alarm_rules as AR
        AR.seed(cls.api, "yaml")   # 恢复成与 YAML 一致
        cls.api.close()
        cls.su.close()

    def setUp(self):
        from newco import alarm_rules as AR
        self.AR = AR
        AR.seed(self.api, "yaml")

    def test_migration_twice(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        esc = self.su.execute("SELECT escalate_min FROM alarm_level WHERE severity = 'critical'").fetchone()[0]
        for _ in range(2):   # 和 migrate.sh 一样整文件直接执行（文件自带 BEGIN / COMMIT，不在外面再包事务）
            self.su.execute(sql)
        self.assertEqual(self.su.execute("SELECT count(*) FROM alarm_level").fetchone()[0], 3)
        # 重跑不覆盖已有值（种子 {10,30} 已被 99zz 改成 {30,120}，见 test_notify_channels_db）
        self.assertEqual(self.su.execute("SELECT escalate_min FROM alarm_level WHERE severity = 'critical'").fetchone()[0], esc)

    def test_seed_idempotent_and_equivalent(self):
        r = self.AR.seed(self.api, "yaml")
        self.assertEqual((r["def_insert"], r["def_update"], r["def_delete"], r["ov_insert"], r["ov_update"], r["ov_delete"]),
                         (0, 0, 0, 0, 0, 0))
        codes = [x[0] for x in self.su.execute("SELECT code FROM station").fetchall()]
        for code in STATIONS:
            self.assertIn(code, codes)
        self.assertEqual(self.AR.check(self.api, STATIONS), {})
        n_lab = self.su.execute("SELECT count(*) FROM alarm_rule_override o JOIN station s ON s.id = o.station_id "
                                "WHERE s.code = 'st-lab-01' AND NOT o.enabled").fetchone()[0]
        self.assertEqual(n_lab, 2)   # band_wide、cycles_high 两条 null

    def test_rev_trigger(self):
        rid, rev = self.su.execute("SELECT id, rev FROM alarm_rule_def WHERE code = 'gateway_offline'").fetchone()
        self.su.execute("UPDATE alarm_rule_def SET params = params WHERE id = %s", (rid,))
        self.assertEqual(self.su.execute("SELECT rev FROM alarm_rule_def WHERE id = %s", (rid,)).fetchone()[0], rev)
        self.su.execute("UPDATE alarm_rule_def SET params = jsonb_set(params, '{max_age_s}', '45') WHERE id = %s", (rid,))
        self.assertEqual(self.su.execute("SELECT rev FROM alarm_rule_def WHERE id = %s", (rid,)).fetchone()[0], rev + 1)

    def test_constraints(self):
        E = self.psycopg.errors
        with self.assertRaises(E.CheckViolation):
            self.su.execute("UPDATE alarm_rule_def SET params = jsonb_set(params, '{severity}', '\"fatal\"') "
                            "WHERE code = 'gateway_offline'")
        sid, did = self.su.execute("SELECT d.station_id, d.id FROM device d LIMIT 1").fetchone()
        with self.assertRaises(E.CheckViolation):
            self.su.execute("INSERT INTO alarm_rule_override (rule_code, scope_type, station_id, device_id) "
                            "VALUES ('point_stale', 'station', %s, %s)", (sid, did))
        with self.assertRaises(E.CheckViolation):
            self.su.execute("INSERT INTO alarm_rule_def (code, scope, module, params) VALUES ('zz_x', 'platform', 'aircomp', '{}')")
        with self.assertRaises(E.UniqueViolation):
            self.su.execute("INSERT INTO alarm_rule_def (code, scope, module, params) VALUES ('gateway_offline', 'platform', 'platform', '{}')")

    def test_yaml_mode_yaml_is_truth(self):
        self.su.execute("UPDATE alarm_rule_def SET params = jsonb_set(params, '{max_age_s}', '45') WHERE code = 'gateway_offline'")
        self.assertNotEqual(self.AR.check(self.api, ["st-demo-01"]), {})
        r = self.AR.seed(self.api, "yaml")
        self.assertEqual(r["def_update"], 1)
        self.assertEqual(self.AR.check(self.api, STATIONS), {})
        # YAML 里删掉一条 → yaml 模式种子把库里那行删掉；覆盖同理
        y = self.AR.yaml_snapshot()
        y["rules"].pop("plug_off")
        y["stations"]["st-lab-01"].pop("band_wide")
        r = self.AR.seed(self.api, "yaml", rules_yaml=y)
        self.assertEqual((r["def_delete"], r["ov_delete"]), (1, 1))
        self.assertIsNone(self.su.execute("SELECT 1 FROM alarm_rule_def WHERE code = 'plug_off'").fetchone())
        # 不是种子写的行（seed_params 为空，第 19 段界面新建的）yaml 模式也不删
        self.su.execute("INSERT INTO alarm_rule_def (code, scope, module, params) VALUES ('zz_s15_ui', 'scene', 'aircomp', "
                        "'{\"severity\": \"info\"}')")
        try:
            self.AR.seed(self.api, "yaml")
            self.assertIsNotNone(self.su.execute("SELECT 1 FROM alarm_rule_def WHERE code = 'zz_s15_ui'").fetchone())
        finally:
            self.su.execute("DELETE FROM alarm_rule_def WHERE code = 'zz_s15_ui'")

    def test_db_mode_keeps_edits(self):
        self.su.execute("UPDATE alarm_rule_def SET params = jsonb_set(params, '{max_age_s}', '45') WHERE code = 'gateway_offline'")
        y = self.AR.yaml_snapshot()
        y["rules"]["point_stale"]["max_age_s"] = 90          # 没人改过的：跟随 YAML
        y["rules"]["gateway_offline"]["max_age_s"] = 35      # 库里改过的：保留并报告
        r = self.AR.seed(self.api, "db", rules_yaml=y)
        self.assertEqual(r["def_update"], 1)
        self.assertTrue(any("gateway_offline" in x for x in r["kept_edited"]))
        snap = self.AR.load_db(self.api)
        self.assertEqual(snap["rules"]["gateway_offline"]["max_age_s"], 45)
        self.assertEqual(snap["rules"]["point_stale"]["max_age_s"], 90)
        sp = self.su.execute("SELECT seed_params->>'max_age_s' FROM alarm_rule_def WHERE code = 'gateway_offline'").fetchone()[0]
        self.assertEqual(sp, "35")   # 「恢复默认」的依据跟着 YAML 走

    def test_db_source_param_change_detected(self):
        from newco.diag_task import rules_for
        src = self.AR.Source(None, "db")
        snap, fresh = src.snapshot(self.api)
        self.assertTrue(fresh)
        fp1 = self.AR.fingerprint(rules_for(snap, "st-demo-01"))
        self.su.execute("UPDATE alarm_rule_def SET params = jsonb_set(params, '{min_mpa}', '0.55') WHERE code = 'pressure_low' "
                        "AND scope = 'scene'")
        snap, _ = src.snapshot(self.api)
        fp2 = self.AR.fingerprint(rules_for(snap, "st-demo-01"))
        self.assertEqual(self.AR.changed_rules(fp1, fp2), {"pressure_low"})
        # 实验台对 pressure_low 有站级覆盖 min_mpa = 0.10：默认改了，覆盖照样优先
        self.assertEqual(rules_for(snap, "st-lab-01")["pressure_low"]["min_mpa"], 0.10)

    def test_db_mode_chiller_alarm_module(self):
        from newco.diag_task import apply_alarms, rules_for
        rules = rules_for(self.AR.load_db(self.api), "st-chiller-01")
        self.assertEqual(rules["chw_supply_high"]["_module"], "chiller")
        sid, tenant = self.su.execute("SELECT id, tenant_id FROM station WHERE code = 'st-chiller-01'").fetchone()
        c = self.psycopg.connect(DSN)
        try:
            k = ("chw_supply_high", "zz-s15-sh")
            acts = apply_alarms(c, {"id": sid, "tenant": tenant},
                                {k: {"severity": "warning", "title": "t", "desc": "d", "value": 9.5, "threshold": 9.0}},
                                {}, {}, 10_000.0, rules=rules, first_true={k: 0.0})
            self.assertEqual(acts, ["open chw_supply_high/zz-s15-sh"])
            mod = c.execute("SELECT module FROM alarm WHERE station_id = %s AND subject = 'zz-s15-sh'", (sid,)).fetchone()[0]
            self.assertEqual(mod, "chiller")
        finally:
            c.rollback()
            c.close()


if __name__ == "__main__":
    unittest.main()
