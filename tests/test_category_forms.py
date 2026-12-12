"""P2-03a 类别表单族（迁移 99zu）、房间温控器类别种子、开关后面的类型和 key（device_types.GATED_TYPES / GATED_KEYS）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_category_forms

不连库的用例直接跑；库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。库用例全部在 force_rollback 的事务里跑
（跑完整体回滚，不在共用测试库里留类别、种子行或改动迁移状态）。
"""
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from newco import device_types as DT
from newco import pollplan, registry

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "deploy" / "db" / "init" / "99zu-category-forms.sql"
ROLLBACK = ROOT / "deploy" / "db" / "rollback" / "99zu-category-forms.sql"
SEED_DIR = ROOT / "deploy" / "db" / "seed"
SEED = SEED_DIR / "room-thermostat.sql"
SEED_RB = SEED_DIR / "room-thermostat-rollback.sql"
FLAG = "CATEGORY_FORMS"
NEW_COLS = ("form_kind", "model_scope", "spec_schema")
NEW_CONSTRAINTS = {"device_category_form_kind_chk", "device_category_model_scope_chk", "device_category_spec_schema_chk"}
# 规划 4.2 / 4.3 的对照表（迁移回填依据）：类别 → (form_kind, model_scope)
EXPECTED = {
    "power_meter": ("meter", "platform"),
    "compressor": ("device", "agent"), "chiller": ("device", "agent"), "pump": ("device", "agent"),
    "cooling_tower": ("device", "agent"), "vfd": ("device", "agent"), "ai_module": ("device", "agent"),
    "power_supply": ("device", "platform"), "unknown": ("device", "platform"),
    "pressure_sensor": ("sensor", "platform"), "th_sensor": ("sensor", "platform"), "flow_meter": ("sensor", "platform"),
    "smart_plug": ("device", "platform"), "lora_node": ("device", "platform"),
    "edge_gateway": ("gateway", "platform"), "lora_gateway": ("gateway", "platform"),
}
THERMOSTAT_NEW = ("room_sp_c", "on_off", "hvac_mode", "fan_speed")   # 室温沿用 temp_c


def _strip_tx(sql: str) -> str:
    """去掉整文件的 BEGIN / COMMIT，放进测试自己的事务里跑。"""
    return re.sub(r"^\s*(BEGIN|COMMIT);\s*$", "", sql, flags=re.M)


def env(on: bool | str | None):
    """开关：True = "1"，False / None = 没设，字符串原样。"""
    e = {k: v for k, v in os.environ.items() if k != FLAG}
    if on is True:
        e[FLAG] = "1"
    elif isinstance(on, str):
        e[FLAG] = on
    return mock.patch.dict(os.environ, e, clear=True)


def seed_codes() -> set[str]:
    """deploy/db/seed/*.sql 里 INSERT INTO device_category 插的类别编码。"""
    out: set[str] = set()
    for f in SEED_DIR.glob("*.sql"):
        s = f.read_text(encoding="utf-8")
        for block in s.split("INSERT INTO device_category")[1:]:
            out |= set(re.findall(r"\(\s*'([a-z][a-z0-9_]+)',", block.split("ON CONFLICT", 1)[0]))
    return out


def thermostat_rows():
    rows = [{"addr": 0, "key": "temp_c", "type": "int16", "unit": "°C", "scale": 0.1, "row": 2}]
    for i, k in enumerate(THERMOSTAT_NEW, 1):
        rows.append({"addr": i, "key": k, "type": "uint16", "unit": DT.GATED_KEYS[FLAG][k][0], "row": i + 2})
    return rows


class GatedDictTest(unittest.TestCase):
    """不连库：开关关时 types() / keys() 就是 DEVICE_TYPES / KEYS，开了才加上开关后面的；DEVICE_TYPES / KEYS 本身不变。"""
    def test_gated_not_in_base(self):
        for flag, ts in DT.GATED_TYPES.items():
            self.assertFalse(set(ts) & set(DT.DEVICE_TYPES), flag)
        for flag, ks in DT.GATED_KEYS.items():
            self.assertFalse(set(ks) & set(DT.KEYS), flag)
        self.assertNotIn("room_thermostat", DT.DEVICE_TYPES)
        self.assertIn("temp_c", DT.KEYS)                              # 室温沿用已有的 key
        self.assertEqual(set(DT.GATED_KEYS[FLAG]), set(THERMOSTAT_NEW))

    def test_off_is_base(self):
        for v in (None, "0", "true", "", " 1"):
            with self.subTest(v=v), env(v):
                self.assertFalse(DT.enabled(FLAG))
                self.assertIs(DT.keys(), DT.KEYS)
                self.assertIs(DT.types(), DT.DEVICE_TYPES)

    def test_on_adds_gated(self):
        n_keys, n_types = len(DT.KEYS), len(DT.DEVICE_TYPES)
        with env(True):
            self.assertEqual(DT.keys(), {**DT.KEYS, **DT.GATED_KEYS[FLAG]})
            self.assertEqual(DT.types(), {**DT.DEVICE_TYPES, **DT.GATED_TYPES[FLAG]})
            self.assertEqual(DT.types()["room_thermostat"], "房间温控器")
        self.assertEqual((len(DT.KEYS), len(DT.DEVICE_TYPES)), (n_keys, n_types))

    def test_gated_types_in_seed(self):
        """GATED_TYPES 里的每个类型都能在 deploy/db/seed/*.sql 里找到对应类别（DEVICE_TYPES 对 99p 的那条见 test_registry）。"""
        codes = seed_codes()
        for flag, ts in DT.GATED_TYPES.items():
            for t in ts:
                with self.subTest(flag=flag, type=t):
                    self.assertIn(t, codes)


class GatedKeysCheckTest(unittest.TestCase):
    """发布校验（registry.validate_profile）和上传预演（pollplan.plan）共用 registry.point_issues：
    开关关时温控器的新 key 报「不在标准 key 字典」，打开后放行。"""
    def test_off_rejects(self):
        with env(None):
            r = pollplan.plan(thermostat_rows())
            got = {x["row"]: " ".join(x["errors"]) for x in r["rows"]}
            self.assertEqual(got[2], "")                               # temp_c 本来就在字典里
            for row in range(3, 3 + len(THERMOSTAT_NEW)):
                self.assertIn("不在标准 key 字典", got[row])
            pub = registry.validate_profile(r["content"])
            for k in THERMOSTAT_NEW:
                self.assertIn(f"测点 {k!r} 不在标准 key 字典（device_types.KEYS）里", pub)
            self.assertEqual(r["errors"], pub)

    def test_on_accepts(self):
        with env(True):
            r = pollplan.plan(thermostat_rows())
            self.assertEqual([x["errors"] for x in r["rows"]], [[]] * (1 + len(THERMOSTAT_NEW)))
            self.assertEqual(r["errors"], [])
            self.assertEqual(registry.validate_profile(r["content"]), [])
            self.assertEqual(registry.point_issues({"key": "room_sp_c", "unit": "℃"}),            # 单位仍按字典核对
                             ["测点 room_sp_c 的单位 '℃' 与字典不一致（应为 '°C'）"])

    def test_existing_templates_unchanged(self):
        """现有模板的发布校验结果开关开 / 关都一样（都通过）。"""
        tpl = registry.load_templates()
        for on in (None, True):
            with env(on):
                for name, td in tpl.items():
                    with self.subTest(on=on, template=name):
                        self.assertEqual(registry.validate_profile(registry.template_content(td)), [])


class TypeNameTest(unittest.TestCase):
    def test_type_name(self):
        from newco import api
        with env(None):
            self.assertEqual(api._type_name("room_thermostat", "other"), "其他")
            self.assertEqual(api._type_name("pump", "other"), "水泵")
            self.assertEqual(api._type_name(None, "meter"), "电表")
        with env(True):
            self.assertEqual(api._type_name("room_thermostat", "other"), "房间温控器")
            self.assertEqual(api._type_name("pump", "other"), "水泵")


class MigrationFileTest(unittest.TestCase):
    """不连库：文件位置、锁、compose 挂载、授权范围、种子不在 init、反向 SQL 的形状。"""
    def test_files(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        body = sql[sql.index("\nBEGIN;"):]
        self.assertRegex(body, re.compile(r"^SET LOCAL lock_timeout = '5s';$", re.M))
        self.assertLess(body.index("lock_timeout"), body.index("LOCK TABLE"))
        self.assertNotIn("room_thermostat", body)                    # 新类别不进迁移
        self.assertNotIn("required_keys", body)                      # 必填点不进库（N8）
        self.assertNotIn("newco_agent", body)
        self.assertEqual(re.findall(r"^GRANT[^;]*;", body, re.M), ["GRANT UPDATE (measures_device_id) ON point TO newco_api;"])
        names = sorted(p.name for p in MIGRATION.parent.glob("[4-9]*.sql"))
        self.assertGreater(MIGRATION.name, "99zr-model-spec.sql")   # 排在合入时已有的最后一个之后（不断言永远最后：后面还会有新迁移）
        self.assertIn(MIGRATION.name, names)
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn(f"./deploy/db/init/{MIGRATION.name}:/docker-entrypoint-initdb.d/{MIGRATION.name}:ro", compose)
        self.assertNotIn("deploy/db/seed", compose)                  # 种子不随 initdb 执行
        self.assertEqual(list(MIGRATION.parent.glob("*thermostat*")), [])
        rb = ROLLBACK.read_text(encoding="utf-8")
        lines = [x for x in rb.splitlines() if x and not x.startswith("--")]
        self.assertEqual(lines[-2:], ["DELETE FROM schema_migrations WHERE filename = '99zu-category-forms.sql';", "COMMIT;"])
        self.assertIn("SET LOCAL lock_timeout = '5s';", lines)
        self.assertNotIn("DELETE FROM device_category", rb)          # 99zu 反向不删类别行（种子由 room-thermostat-rollback.sql 撤）
        self.assertLess(rb.index("device_category_backup_99zu AS SELECT"), rb.index("DROP COLUMN"))
        srb = SEED_RB.read_text(encoding="utf-8")
        raise_msg = re.search(r"RAISE EXCEPTION '([^']*)'", rb).group(1)   # 不再无条件让人去撤种子（Fable 收口裁定）
        for text in (raise_msg, srb[:srb.index("\nBEGIN;")], SEED.read_text(encoding="utf-8")):
            self.assertIn("确认", text)
            self.assertIn("INSERT 0 1", text)
        self.assertIn("确认不了就不要执行", raise_msg)
        self.assertIn("room-thermostat-rollback.sql", raise_msg)
        self.assertIn("SET LOCAL lock_timeout = '5s';", srb)
        self.assertLess(srb.index("device_category_backup_room_thermostat AS"), srb.index("DELETE FROM device_category"))
        self.assertLess(srb.index("DISABLE TRIGGER device_category_guard"), srb.index("ENABLE TRIGGER device_category_guard"))
        seed = SEED.read_text(encoding="utf-8")
        self.assertIn("ON CONFLICT (code) DO NOTHING", seed)
        self.assertIn("SET LOCAL lock_timeout = '5s';", seed)


def snapshot(conn) -> dict:
    """device_category 的结构、授权，和 point 上 newco_api 的列授权（不含 *_backup_99zu）。"""
    q = lambda sql: sorted(conn.execute(sql).fetchall())   # noqa: E731
    return {
        "columns": q("SELECT column_name, data_type, is_nullable, coalesce(column_default, '') FROM information_schema.columns "
                     "WHERE table_schema = 'public' AND table_name = 'device_category'"),
        "constraints": q("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'device_category'::regclass"),
        "indexes": q("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename = 'device_category'"),
        "triggers": q("SELECT tgname, pg_get_triggerdef(oid), tgenabled::text FROM pg_trigger "
                      "WHERE NOT tgisinternal AND tgrelid = 'device_category'::regclass"),
        "table_privs": q("SELECT table_name, grantee, privilege_type FROM information_schema.table_privileges "
                         "WHERE table_name IN ('device_category', 'point') AND grantee LIKE 'newco%'"),
        "column_privs": q("SELECT table_name, column_name, grantee, privilege_type FROM information_schema.column_privileges "
                          "WHERE table_name IN ('device_category', 'point') AND grantee LIKE 'newco%'"),
    }


def without_99zu(snap: dict) -> dict:
    """迁移后的快照去掉 99zu 加的东西 = 迁移前应有的样子。"""
    return {
        "columns": [r for r in snap["columns"] if r[0] not in NEW_COLS],
        "constraints": [r for r in snap["constraints"] if r[0] not in NEW_CONSTRAINTS],
        "indexes": snap["indexes"],
        "triggers": snap["triggers"],
        "table_privs": snap["table_privs"],
        "column_privs": [r for r in snap["column_privs"] if r[1] not in NEW_COLS
                         and r != ("point", "measures_device_id", "newco_api", "UPDATE")],
    }


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class CategoryFormsDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def all(self, sql, *a):
        return self.su.execute(sql, a).fetchall()

    def forward(self):
        self.su.execute(_strip_tx(MIGRATION.read_text(encoding="utf-8")))

    def rollback(self):
        self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                        "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
        self.su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zu-category-forms.sql', 'x') ON CONFLICT DO NOTHING")
        self.su.execute(_strip_tx(ROLLBACK.read_text(encoding="utf-8")))

    def seed(self):
        self.su.execute(_strip_tx(SEED.read_text(encoding="utf-8")))

    def seed_rollback(self):
        self.su.execute(_strip_tx(SEED_RB.read_text(encoding="utf-8")))

    def cats(self):
        return self.all("SELECT * FROM device_category ORDER BY code")

    def cat(self, code, role="asset"):
        self.su.execute("INSERT INTO device_category (code, name, role, legacy_kind) VALUES (%s, %s, %s, 'other')", (code, code, role))

    # ---------- 回填 ----------
    def test_backfill_from_pre_migration_state(self):
        """迁移前（反向 SQL 之后）有 99p / 99q 的种子类别、界面新建的类别（网关类、采集类），其中一个已被型号引用（locked）；正迁后
        按对照表回填 form_kind / model_scope，对照表之外的按角色归，spec_schema 全是 []；其余列（含 updated_at、locked）不变。
        再跑一遍结果相同；迁移之后改过的值重跑不会被改回去。"""
        with self.su.transaction(force_rollback=True):
            self.rollback()
            self.su.execute("DROP TABLE device_category_backup_99zu")
            self.cat("zz_gw", "gateway")
            self.cat("zz_acq", "acq")
            self.su.execute("INSERT INTO device_model (category_code, brand_id, model_no) SELECT 'zz_acq', id, 'ZZ-CF' FROM device_brand "
                            "WHERE code = 'generic'")
            before = self.cats()
            self.forward()
            got = {r[0]: r[1:] for r in self.all("SELECT code, form_kind, model_scope, spec_schema FROM device_category")}
            want = {**{k: (*v, []) for k, v in EXPECTED.items()},
                    "zz_gw": ("gateway", "platform", []), "zz_acq": ("device", "platform", [])}
            self.assertEqual({k: got[k] for k in want}, want)
            role = dict(self.all("SELECT code, role FROM device_category"))
            for code in set(got) - set(want):   # 共用库里别的测试留下的类别：同「界面新建的」规则
                self.assertEqual(got[code], ("gateway" if role[code] == "gateway" else "device", "platform", []), code)
            want = {k: (v[0], v[1]) for k, v in got.items()}
            self.assertEqual(self.all("SELECT * FROM device_category ORDER BY code"),
                             [r + (*want[r[0]], []) for r in before])   # 旧列逐行不变，新列按 ADD COLUMN 顺序排在最后
            state = self.cats()
            self.forward()
            self.assertEqual(self.cats(), state)
            self.su.execute("UPDATE device_category SET form_kind = 'sensor', model_scope = 'agent', spec_schema = '[{\"key\": \"x\"}]' "
                            "WHERE code = 'zz_acq'")
            changed = self.cats()
            self.forward()
            self.assertEqual(self.cats(), changed)

    def test_defaults_and_constraints(self):
        """迁移之后新建的类别（现有接口不传新列）取默认值 device / platform / []；非法值被 CHECK 拦下。"""
        E = self.psycopg.errors
        with self.su.transaction(force_rollback=True):
            self.cat("zz_new", "gateway")
            self.assertEqual(self.q("SELECT form_kind, model_scope, spec_schema FROM device_category WHERE code = 'zz_new'"),
                             ("device", "platform", []))
            for col, val, err in [("form_kind", "panel", E.CheckViolation), ("model_scope", "tenant", E.CheckViolation),
                                  ("spec_schema", '{"a": 1}', E.CheckViolation), ("form_kind", None, E.NotNullViolation),
                                  ("model_scope", None, E.NotNullViolation), ("spec_schema", None, E.NotNullViolation)]:
                with self.subTest(col=col, val=val), self.assertRaises(err), self.su.transaction():
                    self.su.execute(f"UPDATE device_category SET {col} = %s WHERE code = 'zz_new'", (val,))
            for v in ("meter", "device", "thermostat", "sensor", "gateway"):
                self.su.execute("UPDATE device_category SET form_kind = %s WHERE code = 'zz_new'", (v,))

    # ---------- 种子 ----------
    def test_seed_twice_same(self):
        """种子连跑两遍结果相同（整张类别表逐行比）；插的是温控器一行，其余类别不动；界面改过的名称重跑不覆盖。迁移前执行报错，什么都不改。"""
        with self.su.transaction(force_rollback=True):
            before = self.cats()
            self.seed()
            once = self.cats()
            self.seed()
            self.assertEqual(self.cats(), once)
            self.assertEqual([r for r in once if r[0] != "room_thermostat"], before)
            self.assertEqual(self.q("SELECT name, group_name, role, legacy_kind, status, locked, code_prefix, form_kind, model_scope, spec_schema "
                                    "FROM device_category WHERE code = 'room_thermostat'"),
                             ("房间温控器", "暖通", "asset", "other", "active", False, "RT", "thermostat", "platform", []))
            self.su.execute("UPDATE device_category SET name = '温控面板' WHERE code = 'room_thermostat'")
            self.seed()
            self.assertEqual(self.q("SELECT name FROM device_category WHERE code = 'room_thermostat'")[0], "温控面板")
        with self.su.transaction(force_rollback=True):
            self.rollback()
            before = self.cats()
            with self.assertRaises(self.psycopg.errors.UndefinedColumn), self.su.transaction():
                self.seed()
            self.assertEqual(self.cats(), before)

    # ---------- 授权 ----------
    def test_grants(self):
        """newco_api 能改测点的 measures_device_id，不能改测点别的列（expected_interval_s 是 99z 给的，照旧）；
        newco_ingest、newco_agent 对 point 的权限不变（不多给 measures_device_id）。"""
        E = self.psycopg.errors
        cols = lambda role: [r[0] for r in self.all(   # noqa: E731
            "SELECT column_name FROM information_schema.column_privileges WHERE table_name = 'point' AND grantee = %s "
            "AND privilege_type = 'UPDATE' ORDER BY 1", role)]
        self.assertEqual(cols("newco_api"), ["expected_interval_s", "measures_device_id", "name", "unit"])   # name / unit：99zy（P2-32 自定义点）
        self.assertNotIn("measures_device_id", cols("newco_ingest"))
        self.assertNotIn("measures_device_id", cols("newco_agent"))
        self.assertFalse(self.q("SELECT has_table_privilege('newco_api', 'point', 'UPDATE')")[0])
        with self.su.transaction(force_rollback=True):
            pid, did = self.q("SELECT p.id, p.device_id FROM point p JOIN device d ON d.id = p.device_id ORDER BY p.id LIMIT 1")
            other = self.q("SELECT d2.id FROM device d JOIN device d2 ON d2.tenant_id = d.tenant_id AND d2.id <> d.id WHERE d.id = %s LIMIT 1", did)[0]
            self.su.execute("SET LOCAL ROLE newco_api")
            self.su.execute("UPDATE point SET measures_device_id = %s WHERE id = %s", (other, pid))
            self.su.execute("UPDATE point SET measures_device_id = NULL WHERE id = %s", (pid,))
            for sql in ("UPDATE point SET key = key WHERE id = %s", "UPDATE point SET device_id = device_id WHERE id = %s"):
                with self.subTest(sql=sql), self.assertRaises(E.InsufficientPrivilege), self.su.transaction():
                    self.su.execute(sql, (pid,))

    # ---------- 反向 ----------
    def test_rollback_then_forward_again(self):
        """执行过种子：直接跑 99zu 反向 → 中止、什么都不改；先撤种子（备份到 device_category_backup_room_thermostat 再删）再跑 99zu 反向 → 成功。
        99zu 反向：备份整张类别表到 device_category_backup_99zu，删三列（连同约束），撤回 point 的列授权，删台账行；结构 = 迁移后的去掉
        99zu 的对象。再正迁结构回到迁移后，再反向又回到第一次反向后。测点的 measures_device_id 值不动。"""
        with self.su.transaction(force_rollback=True):
            self.seed()
            pid, mdid = self.q("SELECT id, measures_device_id FROM point WHERE measures_device_id IS NOT NULL ORDER BY id LIMIT 1")
            migrated = snapshot(self.su)
            self.assertIn(("point", "measures_device_id", "newco_api", "UPDATE"), migrated["column_privs"])
            seeded = self.cats()
            with self.assertRaisesRegex(self.psycopg.errors.RaiseException, "room-thermostat-rollback.sql"), self.su.transaction():
                self.rollback()
            self.assertEqual((snapshot(self.su), self.cats()), (migrated, seeded))
            self.assertIsNone(self.q("SELECT to_regclass('device_category_backup_99zu')")[0])
            self.seed_rollback()
            self.assertIsNone(self.q("SELECT 1 FROM device_category WHERE code = 'room_thermostat'"))
            self.assertEqual(self.q("SELECT form_kind FROM device_category_backup_room_thermostat")[0], "thermostat")
            self.rollback()
            self.assertEqual(snapshot(self.su), without_99zu(migrated))
            self.assertEqual(self.q("SELECT model_scope FROM device_category_backup_99zu WHERE code = 'pump'")[0], "agent")
            self.assertIsNone(self.q("SELECT 1 FROM schema_migrations WHERE filename = '99zu-category-forms.sql'"))
            self.assertEqual(self.q("SELECT measures_device_id FROM point WHERE id = %s", pid)[0], mdid)
            pre = snapshot(self.su)
            self.su.execute("DROP TABLE device_category_backup_99zu")
            self.forward()
            self.assertEqual(snapshot(self.su), migrated)
            self.rollback()
            self.assertEqual(snapshot(self.su), pre)
            with self.assertRaises(self.psycopg.errors.DuplicateTable), self.su.transaction():   # 旧备份表还在：整个中止
                self.forward()
                self.rollback()

    def test_rollback_keeps_preexisting_same_code(self):
        """迁移前就有、同名的自建类别 room_thermostat（合并前平台管理员能在界面上建）：正迁回填成 device，反向 SQL 不删它（只撤列），
        有型号引用也不拦；种子遇到它报错中止、什么都不改。"""
        with self.su.transaction(force_rollback=True):
            self.rollback()
            self.su.execute("DROP TABLE device_category_backup_99zu")
            self.cat("room_thermostat")
            self.su.execute("INSERT INTO device_model (category_code, brand_id, model_no) SELECT 'room_thermostat', id, 'ZZ-RT3' "
                            "FROM device_brand WHERE code = 'generic'")
            row = self.q("SELECT * FROM device_category WHERE code = 'room_thermostat'")
            self.forward()
            self.assertEqual(self.q("SELECT form_kind, model_scope FROM device_category WHERE code = 'room_thermostat'"),
                             ("device", "platform"))
            before = self.cats()
            with self.assertRaisesRegex(self.psycopg.errors.RaiseException, "不是本种子建的"), self.su.transaction():
                self.seed()
            self.assertEqual(self.cats(), before)
            self.rollback()
            self.assertEqual(self.q("SELECT * FROM device_category WHERE code = 'room_thermostat'"), row)

    def test_rollback_refuses_preexisting_turned_thermostat(self):
        """迁移前自建的同名类别被人工改成 thermostat（种子说明已禁止，Codex 第 2 轮的场景）：99zu 反向中止，这一行不删、什么都不改。"""
        with self.su.transaction(force_rollback=True):
            self.rollback()
            self.su.execute("DROP TABLE device_category_backup_99zu")
            self.cat("room_thermostat")
            self.forward()
            self.su.execute("UPDATE device_category SET form_kind = 'thermostat' WHERE code = 'room_thermostat'")
            with self.su.transaction():   # 种子：同名行已是 thermostat，冲突时不插、不报错
                self.seed()
            before = snapshot(self.su), self.cats()
            with self.assertRaisesRegex(self.psycopg.errors.RaiseException, "room_thermostat"), self.su.transaction():
                self.rollback()
            self.assertEqual((snapshot(self.su), self.cats()), before)
            self.assertIsNotNone(self.q("SELECT 1 FROM device_category WHERE code = 'room_thermostat'"))

    def test_seed_rollback_deletes_locked_unused(self):
        """撤种子：温控器类别建过型号、型号又改成了别的类别（类别仍是 locked）也删掉，守卫恢复启用；没有这一行时什么都不删。"""
        with self.su.transaction(force_rollback=True):
            self.seed()
            mid = self.q("INSERT INTO device_model (category_code, brand_id, model_no) SELECT 'room_thermostat', id, 'ZZ-RT2' "
                         "FROM device_brand WHERE code = 'generic' RETURNING id")[0]
            self.su.execute("UPDATE device_model SET category_code = 'pump' WHERE id = %s", (mid,))
            self.assertTrue(self.q("SELECT locked FROM device_category WHERE code = 'room_thermostat'")[0])
            others = [r for r in self.cats() if r[0] != "room_thermostat"]
            self.seed_rollback()
            self.assertEqual(self.cats(), others)
            self.assertEqual(self.q("SELECT tgenabled::text FROM pg_trigger WHERE tgname = 'device_category_guard'")[0], "O")
            self.su.execute("DROP TABLE device_category_backup_room_thermostat")
            self.seed_rollback()
            self.assertEqual(self.cats(), others)

    def test_seed_rollback_refuses_when_thermostat_used(self):
        """温控器类别已有型号用时，撤种子整个中止（什么都没改，不留备份表）；99zu 反向也中止。"""
        with self.su.transaction(force_rollback=True):
            self.seed()
            self.su.execute("INSERT INTO device_model (category_code, brand_id, model_no) SELECT 'room_thermostat', id, 'ZZ-RT' "
                            "FROM device_brand WHERE code = 'generic'")
            before = snapshot(self.su), self.cats()
            for run in (self.seed_rollback, self.rollback):
                with self.subTest(run=run.__name__), self.assertRaisesRegex(self.psycopg.errors.RaiseException, "room"), \
                        self.su.transaction():
                    run()
            self.assertEqual((snapshot(self.su), self.cats()), before)
            self.assertIsNone(self.q("SELECT to_regclass('device_category_backup_room_thermostat')")[0])


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class OldApiUnchangedDbTest(unittest.TestCase):
    """开关关、没执行种子：迁移前（反向 SQL 之后）和迁移后，平台管理员和服务商的类别列表、/api/admin/me、修改类别（新建见 test_category_forms_api_db）的
    状态码和响应逐字段相同（类别接口不带新列，也没有温控器类别）。整个过程在 force_rollback 事务里，接口走同一条连接（newco_api）。"""

    @classmethod
    def setUpClass(cls):
        import psycopg

        from newco import api, auth
        cls.api, cls.auth = api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def scenario(self, migrated: bool):
        from fastapi.testclient import TestClient

        from tests.test_model_spec_db import _OnePool
        out, su = [], self.su
        with su.transaction(force_rollback=True), env(None):
            CategoryFormsDbTest.rollback(self)                       # 迁移前
            if migrated:                                             # 迁移前 → 正迁（真实的迁移过程，不靠共用库 initdb 时的状态）
                su.execute("DROP TABLE device_category_backup_99zu")
                CategoryFormsDbTest.forward(self)
            toks = {}
            for login in ("platform-admin", "agent_demo"):
                toks[login] = self.auth.new_token()
                su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = %s", (self.auth.token_hash(toks[login]), login))
            with mock.patch.object(self.api, "pool", _OnePool(su)):
                for login, tok in toks.items():
                    cl = TestClient(self.api.app)
                    cl.cookies.set(self.auth.COOKIE, tok)

                    def call(method, path, **kw):
                        r = cl.request(method, path, **kw)
                        out.append((login, method, path, r.status_code, r.json()))
                    call("GET", "/api/admin/me")
                    call("GET", "/api/admin/models/categories")
                    if login == "platform-admin":
                        # P2-03b 起新建类别按角色显式写 form_kind，迁移前的库没有这一列（代码总在迁移之后部署、回滚先回退代码），
                        # 这里照 P2-03b 之前的语句直接插；新建接口开关关时的响应由 tests/test_category_forms_api_db.py 钉住。
                        su.execute("INSERT INTO device_category (code, name, group_name, role, legacy_kind, sort) "
                                   "VALUES ('zz_cf', 'zz 类别', '', 'acq', 'other', 0)")
                        call("PATCH", "/api/admin/models/categories/zz_cf", json={"name": "zz 类别 2", "status": "disabled"})
                        call("GET", "/api/admin/models/categories")
                    else:
                        call("POST", "/api/admin/models/categories", json={"code": "zz_cf2", "name": "zz", "role": "acq"})
        return out

    def test_old_api_responses_unchanged(self):
        before, after = self.scenario(migrated=False), self.scenario(migrated=True)
        self.assertEqual([r[:4] for r in after], [r[:4] for r in before])
        self.assertEqual([r[3] for r in before], [200, 200, 200, 200, 200, 200, 403])
        for b, a in zip(before, after):
            with self.subTest(call=b[:3]):
                self.assertEqual(a[4], b[4])
        text = repr(after)
        for w in ("form_kind", "model_scope", "spec_schema", "room_thermostat", "category_forms"):
            self.assertNotIn(w, text)
        plat, _, agent = ([c["code"] for c in r[4]["items"]] for r in after if r[2] == "/api/admin/models/categories" and r[1] == "GET")
        self.assertLessEqual(set(EXPECTED), set(plat))
        self.assertLessEqual(set(agent), set(plat))


if __name__ == "__main__":
    unittest.main()
