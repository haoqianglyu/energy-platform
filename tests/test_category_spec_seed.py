"""P2-05 补：各类别规格参数种子 deploy/db/seed/category-spec-schema.sql（和它的回滚），以及 spec_schema 的 type（number / text）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_category_spec_seed

不连库的用例直接跑；库用例要 TEST_DB_DSN，全部在 force_rollback 的事务里跑（跑完整体回滚）。
"""
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco.api_admin_models import SpecField
from newco.category_forms import FORM_RATED_KEYS
from tests.test_category_forms import ROLLBACK as ZU_ROLLBACK
from tests.test_category_forms import SEED_DIR, _strip_tx, seed_codes
from tests.test_registry import seed_categories

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
SEED = SEED_DIR / "category-spec-schema.sql"
SEED_RB = SEED_DIR / "category-spec-schema-rollback.sql"
RESERVED = {"phase", "ext_ct", "range", *FORM_RATED_KEYS, "load_mpa", "unload_mpa", "target_mpa", "min_speed"}   # drive 12/18 进空压机（选项）
# 裁定第 2 节的清单，照裁定表格手抄、不从种子读（种子里中文名、单位写错要在这里失败）：类别 → [(key, 中文名, 单位, 必填, type)]
EXPECTED_ROWS = {
    "compressor": [("rated_kw", "额定功率", "kW", True, "number"), ("fad_m3min", "额定排气量", "m³/min", True, "number"),
                   ("rated_mpa", "额定排气压力", "MPa", False, "number"), ("sp_kw_per_m3min", "机组比功率", "kW/(m³/min)", False, "number"),
                   ("cooling", "冷却方式", "", False, "text"),
                   ("drive", "驱动方式", "", False, "choice", [("fixed", "定频"), ("vsd", "变频"), ("start_stop", "启停式")])],
    "chiller": [("cap_kw", "额定制冷量", "kW", True, "number"), ("rated_kw", "额定输入功率", "kW", True, "number"),
                ("cop", "额定 COP", "", False, "number"), ("iplv", "IPLV", "", False, "number"),
                ("chw_m3h", "冷冻水额定流量", "m³/h", False, "number"), ("cw_m3h", "冷却水额定流量", "m³/h", False, "number"),
                ("refrigerant", "制冷剂", "", False, "text")],
    "pump": [("rated_kw", "电机额定功率", "kW", True, "number"), ("flow_m3h", "额定流量", "m³/h", False, "number"),
             ("head_m", "额定扬程", "m", False, "number"), ("speed_rpm", "额定转速", "r/min", False, "number")],
    "cooling_tower": [("rated_kw", "风机功率", "kW", True, "number"), ("flow_m3h", "额定水流量", "m³/h", False, "number")],
    "vfd": [("rated_kw", "适配电机功率", "kW", True, "number"), ("rated_a", "额定输出电流", "A", False, "number")],
    "power_meter": [("i_max_a", "最大电流", "A", False, "number"), ("accuracy", "精度等级", "", False, "text")],
    "pressure_sensor": [("output", "输出信号", "", False, "text"), ("accuracy", "精度", "", False, "text")],
    "th_sensor": [("accuracy", "精度", "", False, "text")],
    "flow_meter": [("dn_mm", "口径", "mm", False, "number"), ("output", "输出信号", "", False, "text"), ("accuracy", "精度", "", False, "text")],
}
# 落库 / 接口返回的形状（键序同种子）
EXPECTED = {c: [{"key": k, "name": n, "unit": u, "required": r, "type": t, **({"options": [{"value": v, "label": lb} for v, lb in o[0]]} if o else {})}
                for k, n, u, r, t, *o in rows] for c, rows in EXPECTED_ROWS.items()}
TEXT_BASELINE = ROOT / "tests" / "fixtures" / "category-forms-off-text.json"


def values_block(text: str) -> str:
    return text[text.index("(VALUES"):text.index(") AS v(code, s)")]


def seed_values() -> dict[str, list[dict]]:
    return {c: json.loads(s) for c, s in re.findall(r"\('([a-z_]+)', '(\[[^']*\])'\)", values_block(SEED.read_text(encoding="utf-8")))}


def env(on: bool):
    return mock.patch.dict(os.environ, {"CATEGORY_FORMS": "1" if on else "0", "PROJECT_DEVICE_CONFIG": "1"})


class SeedContentTest(unittest.TestCase):
    """不连库：种子内容。"""
    def test_matches_ruling(self):
        """种子和回滚两份 VALUES 解析出来，逐类逐项（key、中文名、单位、必填、type，含顺序）等于手抄的预期值。"""
        got = seed_values()
        self.assertEqual(list(got), list(EXPECTED))
        for code, fields in EXPECTED.items():
            with self.subTest(code=code):
                self.assertEqual(got[code], fields)
        rb = {c: json.loads(x) for c, x in re.findall(r"\('([a-z_]+)', '(\[[^']*\])'\)", values_block(SEED_RB.read_text(encoding="utf-8")))}
        self.assertEqual(rb, EXPECTED)

    def test_each_field_valid_and_round_trips(self):
        """每项都过 SpecField 校验，且「读出来再 PATCH 回去」写进库的（model_dump(exclude_none=True)）和种子值相同。"""
        for code, fields in seed_values().items():
            for f in fields:
                with self.subTest(code=code, key=f["key"]):
                    self.assertEqual(SpecField.model_validate(f).model_dump(exclude_none=True), f)

    def test_keys_and_codes(self):
        codes = seed_categories()
        for code, fields in seed_values().items():
            keys = [f["key"] for f in fields]
            self.assertEqual(len(keys), len(set(keys)), code)
            self.assertFalse(set(keys) & RESERVED, code)
            self.assertIn(code, codes)

    def test_files(self):
        seed, rb = SEED.read_text(encoding="utf-8"), SEED_RB.read_text(encoding="utf-8")
        self.assertEqual(values_block(seed), values_block(rb))                    # 两个文件的 VALUES 一字不差
        for text in (seed, rb):
            self.assertIn("SET LOCAL lock_timeout = '5s';", text)
            self.assertNotIn("INSERT INTO device_category", text)
            self.assertNotIn("LOCK TABLE", text)
            self.assertNotIn("updated_at", text.split("BEGIN;", 1)[1])
        self.assertIn("WHERE c.code = v.code AND c.spec_schema = '[]'::jsonb;", seed)
        self.assertIn("WHERE c.code = v.code AND c.spec_schema = v.s::jsonb;", rb)
        self.assertEqual(seed_codes(), {"room_thermostat"})                      # 没被当成新类别
        self.assertNotIn("deploy/db/seed", (ROOT / "compose.yaml").read_text(encoding="utf-8"))

    def test_spec_field_type(self):
        self.assertEqual(SpecField.model_validate({"key": "a", "name": "甲"}).model_dump(exclude_none=True),
                         {"key": "a", "name": "甲", "unit": "", "required": False})          # 没给 type 不写
        for t in ("number", "text"):
            self.assertEqual(SpecField.model_validate({"key": "a", "name": "甲", "type": t}).type, t)
        for bad in ("int", "", "select"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                SpecField.model_validate({"key": "a", "name": "甲", "type": bad})


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class SeedDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        tx = self.su.transaction(force_rollback=True)
        tx.__enter__()
        self.addCleanup(tx.__exit__, None, None, None)

    def run_file(self, f: Path) -> int:
        """执行整份文件，返回 UPDATE 的行数（psql 输出的 UPDATE n）。"""
        cur = self.su.execute(_strip_tx(f.read_text(encoding="utf-8")))
        n = [cur.rowcount]
        while cur.nextset():
            n.append(cur.rowcount)
        return max(n)

    def seed(self):
        return self.run_file(SEED)

    def seed_rb(self):
        return self.run_file(SEED_RB)

    def table(self):
        cur = self.su.execute("SELECT * FROM device_category ORDER BY code")
        names = [d.name for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]

    def schema(self):
        return dict(self.su.execute("SELECT code, spec_schema FROM device_category").fetchall())

    def test_seed_idempotent_and_only_spec_schema(self):
        self.su.execute("UPDATE device_category SET spec_schema = '[]'")     # 共用库里别的测试可能留下非空值：从「全是 []」起步
        before = self.table()
        self.assertEqual(self.seed(), 9)
        once = self.table()
        self.assertEqual(self.seed(), 0)
        self.assertEqual(self.table(), once)                                  # 跑两遍逐行相同
        want = EXPECTED                                                       # 手抄的预期值，不是种子自己
        self.assertEqual({c: s for c, s in self.schema().items() if c in want}, want)
        self.assertTrue(all(s == [] for c, s in self.schema().items() if c not in want))
        strip = lambda rows: [{k: v for k, v in r.items() if k != "spec_schema"} for r in rows]   # noqa: E731
        self.assertEqual(strip(once), strip(before))                          # 其余列（含 updated_at、locked）不变

    def test_no_overwrite_missing_code_and_rollback(self):
        self.su.execute("UPDATE device_category SET spec_schema = '[]'")
        manual = [{"key": "x_kw", "name": "人工", "unit": "kW", "required": False}]
        self.su.execute("UPDATE device_category SET spec_schema = %s WHERE code = 'pump'", (json.dumps(manual),))
        # 验的是「库里没有这个编码时更新 0 行、不建回来」，不是界面删类别的流程：种子的 9 个编码写死，没法换成临时类别；
        # 共用测试库里别的测试可能留下引用它的型号，在本事务里临时关掉触发器（含外键）删掉，随外层回滚
        gone = "th_sensor"
        self.su.execute("SET LOCAL session_replication_role = replica")
        self.su.execute("DELETE FROM device_category WHERE code = %s", (gone,))
        self.su.execute("SET LOCAL session_replication_role = origin")
        before = self.table()
        self.assertEqual(self.seed(), 7)                                      # 9 - 人工改过的 pump - 删掉的
        s = self.schema()
        self.assertEqual(s["pump"], manual)                                   # 非空不覆盖
        self.assertNotIn(gone, s)                                             # 不建回来
        self.su.execute("UPDATE device_category SET spec_schema = %s WHERE code = 'vfd'", (json.dumps(manual),))   # 种子后人工改
        vfd = self.schema()["vfd"]
        self.assertEqual(self.seed_rb(), 6)
        after = {r["code"]: r for r in self.table()}
        for r in before:
            want = vfd if r["code"] == "vfd" else r["spec_schema"]
            self.assertEqual(after[r["code"]], {**r, "spec_schema": want}, r["code"])

    def test_old_seed_gets_drive_and_rolls_back(self):
        """跑过旧版种子（空压机没有 drive）的库：重跑种子只给空压机末尾补上 drive；人工改过的也补，回滚不动人工改过的。"""
        self.su.execute("UPDATE device_category SET spec_schema = '[]'")
        self.seed()
        new = self.schema()["compressor"]
        old = [f for f in new if f["key"] != "drive"]
        self.su.execute("UPDATE device_category SET spec_schema = %s WHERE code = 'compressor'", (json.dumps(old),))
        self.assertEqual(self.seed(), 1)
        self.assertEqual(self.schema()["compressor"], new)                   # 旧值 + drive = 新种子值
        self.assertEqual(self.seed(), 0)                                      # 幂等
        self.seed_rb()
        self.assertEqual(self.schema()["compressor"], [])                     # 回滚认得出
        manual = [{"key": "x_kw", "name": "人工", "unit": "kW", "required": False}]
        self.su.execute("UPDATE device_category SET spec_schema = %s WHERE code = 'compressor'", (json.dumps(manual),))
        self.seed()
        self.assertEqual(self.schema()["compressor"], manual + [new[-1]])
        self.seed_rb()
        self.assertEqual(self.schema()["compressor"], manual + [new[-1]])     # 认不出 drive 是谁加的：保留

    def test_before_99zu_fails_cleanly(self):
        self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                        "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
        self.su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zu-category-forms.sql', 'x') ON CONFLICT DO NOTHING")
        self.su.execute(_strip_tx(ZU_ROLLBACK.read_text(encoding="utf-8")))
        before = self.table()
        with self.assertRaises(self.psycopg.errors.UndefinedColumn), self.su.transaction():
            self.seed()
        self.assertEqual(self.table(), before)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class SeedApiDbTest(unittest.TestCase):
    """开关关：旧接口对照场景（tests/fixtures/category-forms-off.json）在跑过种子的库上逐条相同，类别接口不带 spec_schema。
    开关开：GET 带出种子内容（含 type），原样 PATCH 回去 200、库里不变。"""
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        tx = self.su.transaction(force_rollback=True)
        tx.__enter__()
        self.addCleanup(tx.__exit__, None, None, None)
        self.su.execute("UPDATE device_category SET spec_schema = '[]'")
        self.su.execute(_strip_tx(SEED.read_text(encoding="utf-8")))

    def client(self):
        from fastapi.testclient import TestClient

        from newco import auth
        tok = auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                        "FROM users WHERE login = 'platform-admin'", (auth.token_hash(tok),))
        cl = TestClient(api.app)
        cl.cookies.set(auth.COOKIE, tok)
        return cl

    def test_flag_off_unchanged(self):
        """开关关：在跑过种子的库上，旧接口对照场景各请求的响应原文和基底 c5f8acd（未跑种子）生成的基线逐字相同
        （只把动态 id、时间、生成的编码就地换成占位符，类别列表只留场景建的几项，见 tests/category_forms_off_scenario.py）；
        P2-03b 之前的解析后基线也照旧相同。"""
        from tests.category_forms_off_scenario import run
        from tests.test_category_forms_api_db import BASELINE
        with open(TEXT_BASELINE, encoding="utf-8") as f:
            base_text = json.load(f)
        got = run(self.su, text=True)
        self.assertEqual(len(got), len(base_text))
        for b, g in zip(base_text, got):
            with self.subTest(call=b[:3]):
                self.assertEqual(g, b)                                        # 响应原文是 str，逐字比
        with open(BASELINE, encoding="utf-8") as f:
            base = json.load(f)
        self.assertEqual(run(self.su), base)
        from tests.test_model_spec_db import _OnePool
        with mock.patch.object(api, "pool", _OnePool(self.su)), env(False):
            cl = self.client()
            r = cl.get("/api/admin/models/categories")
            self.assertEqual(r.status_code, 200)
            self.assertTrue(all("spec_schema" not in i for i in r.json()["items"]))
            r = cl.patch("/api/admin/models/categories/compressor", json={"spec_schema": seed_values()["compressor"]})
            self.assertEqual(r.status_code, 422, r.text)

    def test_flag_on_get_and_patch_back(self):
        from tests.test_model_spec_db import _OnePool
        want = EXPECTED
        with mock.patch.object(api, "pool", _OnePool(self.su)), env(True):
            cl = self.client()
            items = {i["code"]: i for i in cl.get("/api/admin/models/categories").json()["items"]}
            for code, s in want.items():
                self.assertEqual(items[code]["spec_schema"], s, code)
            for code in want:
                r = cl.patch(f"/api/admin/models/categories/{code}", json={"spec_schema": items[code]["spec_schema"]})
                self.assertEqual(r.status_code, 200, r.text)
            stored = dict(self.su.execute("SELECT code, spec_schema FROM device_category WHERE code = ANY(%s)", (list(want),)).fetchall())
            self.assertEqual(stored, want)
            r = cl.patch("/api/admin/models/categories/pump", json={"spec_schema": [{"key": "a", "name": "甲", "type": "int"}]})
            self.assertEqual(r.status_code, 422, r.text)

    def test_flag_on_patch_without_type_stores_no_type_key(self):
        """开关开：PATCH 不带 type 的 spec_schema，库里每项没有 type 这个键（不写 null，api_admin_models._forms_gate 的
        model_dump(exclude_none=True)）；GET 读出来原样 PATCH 回去 200，库里不变。"""
        from tests.test_model_spec_db import _OnePool
        sent = [{"key": "a", "name": "甲"}, {"key": "b_kw", "name": "乙", "unit": "kW", "required": True}]
        stored_want = [{"key": "a", "name": "甲", "unit": "", "required": False}, {"key": "b_kw", "name": "乙", "unit": "kW", "required": True}]

        def stored():
            return self.su.execute("SELECT spec_schema FROM device_category WHERE code = 'pump'").fetchone()[0]
        with mock.patch.object(api, "pool", _OnePool(self.su)), env(True):
            cl = self.client()
            r = cl.patch("/api/admin/models/categories/pump", json={"spec_schema": sent})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(stored(), stored_want)
            self.assertTrue(all("type" not in f for f in stored()))
            got = {i["code"]: i for i in cl.get("/api/admin/models/categories").json()["items"]}["pump"]["spec_schema"]
            self.assertEqual(got, stored_want)
            r = cl.patch("/api/admin/models/categories/pump", json={"spec_schema": got})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(stored(), stored_want)


if __name__ == "__main__":
    unittest.main()


class OnlyZzItemsTest(unittest.TestCase):
    """开关关原文比较里的类别列表截取：保留项之间、前后的空白和分隔符原样留着（Codex 第 2 轮必须修）。"""

    def test_whitespace_around_kept_items_preserved(self):
        from tests.category_forms_off_scenario import only_zz_items
        tight = '{"items":[{"code":"zz_off_a"},{"code":"x"},{"code":"zz_off_b"}],"n":3}'
        loose = '{"items":[  {"code":"zz_off_a"} ,   {"code":"x"},{"code":"zz_off_b"}  ],"n":3}'
        self.assertEqual(only_zz_items(tight), '{"items":[{"code":"zz_off_a"},{"code":"zz_off_b"}],"n":3}')
        self.assertNotEqual(only_zz_items(tight), only_zz_items(loose))
        self.assertEqual(only_zz_items('{"items":[{"code":"x"},{"code":"zz_off_a"}]}'), '{"items":[{"code":"zz_off_a"}]}')
        self.assertEqual(only_zz_items('{"items":[]}'), '{"items":[]}')
