"""P2-08a：《型号与点表规范》自动检查（newco/profile_lint.py）、型号详情的 lint 字段（PROFILE_LINT）、发布拦截（PROFILE_LINT_ENFORCE）。

纯逻辑用例直接跑；库用例要 TEST_DB_DSN（scripts/test-db.sh / CI 建临时库）。
"""
import copy
import importlib.util
import json
import os
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from newco import api  # noqa: F401  先加载 api（api_admin_models 由它挂载）
from newco import profile_lint as L
from newco import registry
from newco.device_types import GATED_KEYS, KEYS, NO_RANGE_KEYS, REQUIRED_KEYS, THERMOSTAT_KEYS
from tests import test_registry as base   # 不能 import 类名：会被 discover 在本模块再跑一遍父类全部用例

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
SNAPSHOT = FIX / "profile_lint_pointmap.json"
DSN = os.environ.get("TEST_DB_DSN")
OFF = {"PROFILE_LINT": "0", "PROFILE_LINT_ENFORCE": "0"}
# 合并前 ProfileOut 的字段（型号详情里每个点表版本）：开关关时不能多也不能少
PROFILE_KEYS_BEFORE = {"id", "model_id", "variant_id", "variant_code", "version", "transport", "content", "content_hash",
                       "status", "note", "created_at", "published_at", "errors"}
MODEL_KEYS_BEFORE = {"id", "category_code", "category_name", "brand_id", "brand_name", "model_no", "name", "rated", "status",
                     "verify", "twin_template", "note", "latest_version", "profile_count", "variant_count"}
VARIANT_KEYS_BEFORE = {"id", "model_id", "code", "name", "note", "source_template", "status", "profiles"}
ALL_KEYS = {**KEYS, **{k: u for v in GATED_KEYS.values() for k, u in v.items()}}
THERMO_SEED = ROOT / "deploy" / "db" / "seed" / "room-thermostat.sql"


def meter(drop=()):
    pts = [("u", 0, "V"), ("p_total", 2, "kW"), ("energy_imp_kwh", 4, "kWh")]
    return {"manual": "zz 电表说明书 V1.2", "polls": [{"fc": 3, "start": 0, "count": 6}],
            "points": [{"key": k, "addr": a, "type": "float32", "unit": u, **({"range": [0, 500]} if k == "u" else {})}
                       for k, a, u in pts if k not in drop]}


def thermostat(drop=()):
    """温控器点表：室温、设定温度有量程，开关 / 模式 / 风速不写量程。"""
    pts = [("temp_c", "°C"), ("room_sp_c", "°C"), ("on_off", ""), ("hvac_mode", ""), ("fan_speed", "")]
    return {"manual": "zz 温控器说明书 V1.0", "polls": [{"fc": 3, "start": 0, "count": 5}],
            "points": [{"key": k, "addr": a, "type": "uint16", **({"unit": u, "range": [0, 50]} if u else {})}
                       for a, (k, u) in enumerate(pts) if k not in drop]}


def strip_lint(x):
    if isinstance(x, dict):
        return {k: strip_lint(v) for k, v in x.items() if k != "lint"}
    if isinstance(x, list):
        return [strip_lint(v) for v in x]
    return x


class ProfileLintPureTest(unittest.TestCase):
    def test_flags_default_off(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROFILE_LINT", None)
            os.environ.pop("PROFILE_LINT_ENFORCE", None)
            self.assertEqual((L.enabled(), L.enforce()), (False, False))
        with mock.patch.dict(os.environ, {"PROFILE_LINT": "1", "PROFILE_LINT_ENFORCE": "true"}):
            self.assertEqual((L.enabled(), L.enforce()), (True, False))   # 只认 "1"，同 ENERGY_CONFIG

    def test_compose_flags_default_off(self):
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("PROFILE_LINT: ${PROFILE_LINT:-0}", compose)
        self.assertIn("PROFILE_LINT_ENFORCE: ${PROFILE_LINT_ENFORCE:-0}", compose)

    def test_dictionary_consistent(self):
        cats = base.seed_categories() | {"room_thermostat"}   # 温控器类别在 deploy/db/seed/room-thermostat.sql，不在迁移
        self.assertIn("'room_thermostat'", THERMO_SEED.read_text(encoding="utf-8"))
        for cat, keys in REQUIRED_KEYS.items():
            self.assertIn(cat, cats)
            self.assertTrue(keys and set(keys) <= set(ALL_KEYS), cat)
        self.assertLessEqual(NO_RANGE_KEYS, set(ALL_KEYS))
        self.assertIs(REQUIRED_KEYS["room_thermostat"], THERMOSTAT_KEYS)   # 只此一份
        self.assertEqual(NO_RANGE_KEYS & set(THERMOSTAT_KEYS), {"on_off", "hvac_mode", "fan_speed"})
        spec = (ROOT / "docs" / "model-profile-spec.md").read_text(encoding="utf-8")
        for cat, keys in REQUIRED_KEYS.items():   # 规范文档和字典同一处改
            for k in keys:
                self.assertIn(f"`{k}`", spec, (cat, k))
        for rule in ("validate", "required_key", "range_missing", "manual_missing", "manual_version"):
            self.assertIn(f"`{rule}`", spec)

    def test_reverse_energy_key(self):
        """反向有功电能（12-15）：累计量，不要求量程、不必填；显示名、前端字典、AI 问答的累计量判断都认。「总有功」没定口径，不登记。"""
        from newco.agent import chat
        from newco.monitor import KEY_NAME
        self.assertEqual(KEYS["energy_exp_kwh"][0], "kWh")
        self.assertIn("energy_exp_kwh", NO_RANGE_KEYS)
        self.assertNotIn("energy_exp_kwh", REQUIRED_KEYS["power_meter"])
        self.assertTrue(chat.is_counter("meter-c1:energy_exp_kwh"))
        self.assertEqual(chat.daily_series({"id": "meter-c1:energy_exp_kwh"})["no_daily"], chat.COUNTER_EXPORT)   # 不指去用能分析页
        self.assertEqual(KEY_NAME["energy_exp_kwh"], "反向有功电能")
        js = (Path(__file__).resolve().parents[1] / "web/src/admin/pointKeys.js").read_text(encoding="utf-8")
        self.assertEqual([k for k in KEYS if f"{k}: ['{KEYS[k][0]}'," not in js], [], "前端字典 pointKeys.js 要和 KEYS 同步")

    def test_clean_profile_no_findings(self):
        c = meter()
        c["points"][1]["range"] = [-100, 100]
        self.assertEqual(L.lint(c, "power_meter"), [])   # energy_imp_kwh 是计数器，不要量程

    def test_rules(self):
        c = meter(drop=("energy_imp_kwh",))
        c.pop("manual")
        got = L.lint(c, "power_meter")
        self.assertEqual([(x["rule"], x["level"], x["where"]) for x in got],
                         [("required_key", "error", "points"), ("range_missing", "warn", "points[1]"),
                          ("manual_missing", "warn", "manual")])
        self.assertIn("energy_imp_kwh", got[0]["msg"])
        self.assertEqual(L.errors(got), got[:1])
        self.assertEqual(L.lint(c, "ai_module")[0]["rule"], "range_missing")   # 不在字典里的类别不查必填点
        c["points"][1]["convert"] = {"kind": "ma_linear", "in": [4, 20], "out": [0, 1.6]}   # 换算输出量程算已写
        self.assertNotIn("range_missing", [x["rule"] for x in L.lint(c, "ai_module")])
        for bad in ({"out": [5, 1]}, {"out": "x"}, "x", {"kind": "ma_linear"}):
            c["points"][1]["convert"] = bad
            self.assertEqual(L.lint(c, "ai_module")[0]["rule"], "range_missing", bad)
        del c["points"][1]["convert"]
        self.assertEqual(L.lint(c, None)[0]["rule"], "range_missing")
        c["manual"] = "DDSU666.004 使用说明书"
        self.assertEqual(L.lint(c, "ai_module")[-1]["rule"], "manual_version")
        for ok in ("说明书V1.0", "手册 v2", "Rev.3", "通讯协议 2024 版", "第二版", "版本 3"):
            c["manual"] = ok
            self.assertNotIn("manual_version", [x["rule"] for x in L.lint(c, "ai_module")], ok)

    def test_thermostat_follows_category_forms(self):
        """CATEGORY_FORMS 开：5 个点都要；room_sp_c 要量程，开关 / 模式 / 风速不要。
        关：4 个新 key 发布校验照旧报「不在标准 key 字典」（validate），必填点只剩 temp_c，新 key 不报量程、不抛 KeyError。"""
        with mock.patch.dict(os.environ, {"CATEGORY_FORMS": "1"}):
            self.assertEqual(L.lint(thermostat(), "room_thermostat"), [])
            c = thermostat(drop=("fan_speed",))
            c["points"][1].pop("range")
            got = L.lint(c, "room_thermostat")
            self.assertEqual([(x["rule"], x["where"]) for x in got], [("required_key", "points"), ("range_missing", "points[1]")])
            self.assertIn("fan_speed（风速档位", got[0]["msg"])
            self.assertIn("room_sp_c", got[1]["msg"])
        with mock.patch.dict(os.environ, {"CATEGORY_FORMS": "0"}):
            got = L.lint(c, "room_thermostat")
            self.assertEqual([x["msg"] for x in got if x["rule"] == "validate"], registry.validate_profile(c))
            self.assertEqual({x["rule"] for x in got}, {"validate"})   # 不要求 fan_speed，room_sp_c 不报量程（已经是 validate 错）
            self.assertEqual([x["msg"] for x in L.lint(thermostat(drop=("temp_c",)), "room_thermostat") if x["rule"] == "required_key"],
                             ["类别 room_thermostat 必须有标准测点 temp_c（温度）"])

    def test_thermostat_each_required_key(self):
        """CATEGORY_FORMS 开：5 个点缺哪个都单独报 required_key，且只报这一个。"""
        with mock.patch.dict(os.environ, {"CATEGORY_FORMS": "1"}):
            for k in ("temp_c", "room_sp_c", "on_off", "hvac_mode", "fan_speed"):
                with self.subTest(key=k):
                    got = L.lint(thermostat(drop=(k,)), "room_thermostat")
                    self.assertEqual([x["rule"] for x in got], ["required_key"])
                    self.assertIn(f"标准测点 {k}", got[0]["msg"])

    def test_validate_problems_are_errors(self):
        c = meter()
        c["points"][0]["key"] = "volt_zz"
        c["points"][1]["range"] = [5, 1]
        got = [x for x in L.lint(c, "power_meter") if x["rule"] == "validate"]
        self.assertEqual([x["msg"] for x in got], registry.validate_profile(c))
        self.assertTrue(got and all(x["level"] == "error" and x["where"] == "content" for x in got))
        self.assertNotIn("range_missing", [x["rule"] for x in L.lint(c, "power_meter")])   # 不在字典里的 key 不重复报

    def test_bad_shapes_never_raise(self):
        for c in (None, [], "x", {"points": "x"}, {"points": [1, None, {"key": ["a"]}]}, {"points": [], "manual": 3}):
            with self.subTest(c=c):
                got = L.lint(c, "power_meter")
                self.assertTrue(any(x["level"] == "error" for x in got))
                self.assertTrue(all(set(x) == {"rule", "level", "where", "msg"} and x["level"] in L.LEVELS for x in got))

    def test_off_baseline_compares_raw_text(self):
        """开关关基线比的是原始响应文本：空白、转义写法不同就判不同（#172 Codex 第 2 轮的复现做反例）；只有 id / 时间 / 后缀被换。"""
        spec = importlib.util.spec_from_file_location("profile_lint_off_baseline_gen", FIX / "profile_lint_off_baseline_gen.py")
        gen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gen)
        R = SimpleNamespace
        a, b = R(status_code=200, text='{"x":1}'), R(status_code=200, text='{ "x": 1 }')
        self.assertNotEqual(a.text, b.text)
        self.assertNotEqual(gen._snap(a), gen._snap(b))
        self.assertNotEqual(gen._snap(a, ids={}), gen._snap(b, ids={}))
        self.assertNotEqual(gen._snap(R(status_code=200, text='{"m":"电表"}')), gen._snap(R(status_code=200, text='{"m":"\\u7535\\u8868"}')))
        self.assertNotEqual(gen._snap(R(status_code=200, text="{}")), gen._snap(R(status_code=201, text="{}")))
        # 动态字段：同一行的 id 编号相同、时间只遮数字和正负号、后缀换掉；其余原样
        one = R(status_code=200, text='{"id":7,"model_id":3,"variant_id":7,"created_at":"2026-12-11T07:00:00-08:00","n":"ZZ-ab12"}')
        two = R(status_code=200, text='{"id":9,"model_id":5,"variant_id":2,"created_at":"2026-12-12T15:00:00+00:00","n":"ZZ-cd34"}')
        want = '{"id":"<profile1>","model_id":"<model1>","variant_id":"<variant1>","created_at":"0000-00-00T00:00:00±00:00","n":"ZZ-<sfx>"}'
        self.assertEqual(gen._snap(one, "ab12", {})["text"], want)
        self.assertEqual(gen._snap(two, "cd34", {})["text"], want)
        self.assertEqual(gen._snap(one)["text"], one.text)   # /api/admin/me 那样不给 ids：一字不换

    def test_pointmap_snapshot(self):
        """验收：config/pointmap.yaml 每个模板过一遍 lint，和快照逐条相同；规则或点表变了重生成快照，diff 里看影响哪些点表。
        重生成：python -m newco.profile_lint > tests/fixtures/profile_lint_pointmap.json"""
        tpl = registry.load_templates()
        got = json.loads(json.dumps(L.lint_templates(tpl), ensure_ascii=False))
        self.assertEqual(got, json.loads(SNAPSHOT.read_text(encoding="utf-8")))
        self.assertEqual(set(got), set(tpl))
        # 现有点表没有 error 级：PROFILE_LINT_ENFORCE 打开不会拦住重新发布现有点表
        self.assertEqual({n: L.errors(v) for n, v in got.items() if L.errors(v)}, {})


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ProfileLintDbTest(unittest.TestCase):
    setUpClass = base.RegistryDbTest.__dict__["setUpClass"]
    tearDownClass = base.RegistryDbTest.__dict__["tearDownClass"]
    req = base.RegistryDbTest.req

    def _model(self):
        """平台管理员建一个 zz 电表型号 + default 用法；返回 (model_id, variant_id)。已发布版本库里不让删，每次用新号。"""
        bid = self.su.execute("SELECT id FROM device_brand WHERE code = 'generic'").fetchone()[0]
        no = f"ZZ-LINT-{uuid.uuid4().hex[:8]}"
        r = self.req("platform-admin", "POST", "/api/admin/models", json={"category_code": "power_meter", "brand_id": bid, "model_no": no})
        self.assertEqual(r.status_code, 201, r.text)
        mid = r.json()["id"]
        r = self.req("platform-admin", "POST", f"/api/admin/models/{mid}/variants", json={"code": "default"})
        self.assertEqual(r.status_code, 201, r.text)
        return mid, r.json()["id"]

    def _draft(self, mid, vid, content):
        r = self.req("platform-admin", "POST", f"/api/admin/models/{mid}/profiles", json={"variant_id": vid, "content": content})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["errors"], [])
        self.assertNotIn("lint", r.json())   # 只有详情带
        return r.json()["id"]

    def _publish(self, pid):
        return self.req("platform-admin", "POST", f"/api/admin/models/profiles/{pid}/publish", json={"confirm": True})

    def test_flags_off_match_main_baseline(self):
        """两个开关都关：发布（成功 / 原有校验不过）、型号详情、/api/admin/me（平台、服务商）的完整响应和状态码，
        和合并前 origin/main（c188f0a）代码实际跑出来的基线逐字相同。基线怎么生成见 fixtures/profile_lint_off_baseline_gen.py。"""
        spec = importlib.util.spec_from_file_location("profile_lint_off_baseline_gen", FIX / "profile_lint_off_baseline_gen.py")
        gen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gen)
        want = json.loads((FIX / "profile_lint_off_baseline.json").read_text(encoding="utf-8"))
        got = gen.scenario(lambda who, method, path, **kw: self.req(who, method, path, **kw))
        self.assertEqual(list(got), list(want))
        for k in want:
            with self.subTest(k=k):
                self.assertEqual(got[k], want[k])

    def test_admin_me_features(self):
        """关：features 没有 profile_lint 键，其余和开时逐字相同；开：profile_lint = true。"""
        for who in ("platform-admin", "agent_demo"):
            with self.subTest(who=who):
                with mock.patch.dict(os.environ, OFF):
                    off = self.req(who, "GET", "/api/admin/me").json()
                with mock.patch.dict(os.environ, {"PROFILE_LINT": "1"}):
                    on = self.req(who, "GET", "/api/admin/me").json()
                self.assertNotIn("profile_lint", off["features"])
                self.assertIs(on["features"].pop("profile_lint"), True)
                self.assertEqual(on, off)

    def test_detail_off_unchanged_on_has_lint(self):
        mid = self.su.execute("SELECT m.id FROM device_model m JOIN model_variant v ON v.model_id = m.id "
                              "WHERE v.source_template = 'dtsu666'").fetchone()[0]
        for who in ("platform-admin", "agent_demo"):
            with self.subTest(who=who):
                with mock.patch.dict(os.environ, OFF):
                    off = self.req(who, "GET", f"/api/admin/models/{mid}")
                with mock.patch.dict(os.environ, {"PROFILE_LINT": "1"}):
                    on = self.req(who, "GET", f"/api/admin/models/{mid}")
                self.assertEqual((off.status_code, on.status_code), (200, 200))
                off, on = off.json(), on.json()
                self.assertNotIn('"lint"', json.dumps(off))
                # response_model_exclude_unset：三个输出模型里带默认值的字段没给就会被丢掉，这里把各层的键钉死
                self.assertEqual(set(off), {"model", "variants", "profiles"})
                self.assertEqual(set(off["model"]), MODEL_KEYS_BEFORE)
                self.assertTrue(off["variants"])
                for v in off["variants"]:
                    self.assertEqual(set(v), VARIANT_KEYS_BEFORE)
                for p in off["profiles"] + [p for v in off["variants"] for p in v["profiles"]]:
                    self.assertEqual(set(p), PROFILE_KEYS_BEFORE)
                self.assertEqual(strip_lint(on), off)   # 开关只多出 lint，别的逐字相同
                self.assertTrue(on["profiles"])
                for p in on["profiles"] + [p for v in on["variants"] for p in v["profiles"]]:
                    self.assertEqual(p["lint"], L.lint(p["content"], "power_meter"))
                snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["dtsu666"]   # 导入的那版和快照同一结果
                self.assertTrue(any(p["lint"] == snap for p in on["profiles"] if p["status"] == "published"))

    def test_detail_lint_thermostat(self):
        """执行过温控器种子的库里，温控器型号详情的 lint 跟着 CATEGORY_FORMS 走；不留数据（整体回滚）。"""
        import psycopg

        from newco import api as A
        from tests.test_category_forms import _strip_tx
        from tests.test_model_spec_db import _OnePool
        c = thermostat(drop=("fan_speed",))
        with psycopg.connect(DSN, autocommit=True) as su, su.transaction(force_rollback=True), \
                mock.patch.object(A, "pool", _OnePool(su)), mock.patch.dict(os.environ, {"CATEGORY_FORMS": "1"}):
            su.execute(_strip_tx(THERMO_SEED.read_text(encoding="utf-8")))
            bid = su.execute("SELECT id FROM device_brand WHERE code = 'generic'").fetchone()[0]
            r = self.req("platform-admin", "POST", "/api/admin/models", json={"category_code": "room_thermostat", "brand_id": bid,
                                                                              "model_no": f"ZZ-RT-{uuid.uuid4().hex[:8]}"})
            self.assertEqual(r.status_code, 201, r.text)
            mid = r.json()["id"]
            r = self.req("platform-admin", "POST", f"/api/admin/models/{mid}/variants", json={"code": "default"})
            r = self.req("platform-admin", "POST", f"/api/admin/models/{mid}/profiles", json={"variant_id": r.json()["id"], "content": c})
            self.assertEqual((r.status_code, r.json()["errors"]), (201, []), r.text)
            for flag, rules in (("1", ["required_key"]), ("0", ["validate"] * 3)):
                with self.subTest(CATEGORY_FORMS=flag), mock.patch.dict(os.environ, {"CATEGORY_FORMS": flag, "PROFILE_LINT": "1"}):
                    d = self.req("platform-admin", "GET", f"/api/admin/models/{mid}")
                    self.assertEqual(d.status_code, 200, d.text)
                    lint = d.json()["profiles"][0]["lint"]
                    self.assertEqual(lint, L.lint(c, "room_thermostat"))
                    self.assertEqual([x["rule"] for x in lint], rules)

    def test_publish_enforce_thermostat(self):
        """PROFILE_LINT_ENFORCE=1 时温控器发布：CATEGORY_FORMS 关，只有 temp_c 的点表能发布、缺 temp_c 被拦；
        开，5 个点齐全能发布、缺任一个被拦。整体回滚，不留数据。"""
        import psycopg

        from newco import api as A
        from tests.test_category_forms import _strip_tx
        from tests.test_model_spec_db import _OnePool
        only_temp = thermostat(drop=("room_sp_c", "on_off", "hvac_mode", "fan_speed"))
        no_temp = thermostat(drop=("temp_c", "room_sp_c", "on_off", "hvac_mode", "fan_speed"))
        no_temp["points"] = [{"key": "rh_pct", "addr": 0, "type": "uint16", "unit": "%", "range": [0, 100]}]
        with psycopg.connect(DSN, autocommit=True) as su, su.transaction(force_rollback=True), \
                mock.patch.object(A, "pool", _OnePool(su)):
            su.execute(_strip_tx(THERMO_SEED.read_text(encoding="utf-8")))
            bid = su.execute("SELECT id FROM device_brand WHERE code = 'generic'").fetchone()[0]
            with mock.patch.dict(os.environ, {"CATEGORY_FORMS": "1"}):
                r = self.req("platform-admin", "POST", "/api/admin/models", json={"category_code": "room_thermostat", "brand_id": bid,
                                                                                  "model_no": f"ZZ-RT-{uuid.uuid4().hex[:8]}"})
                self.assertEqual(r.status_code, 201, r.text)
                mid = r.json()["id"]
                vid = self.req("platform-admin", "POST", f"/api/admin/models/{mid}/variants", json={"code": "default"}).json()["id"]
            for flag, content, want in (("0", no_temp, 422), ("0", only_temp, 200),
                                        ("1", thermostat(drop=("hvac_mode",)), 422), ("1", thermostat(), 200)):
                with self.subTest(CATEGORY_FORMS=flag, want=want), \
                        mock.patch.dict(os.environ, {"CATEGORY_FORMS": flag, "PROFILE_LINT_ENFORCE": "1"}):
                    r = self.req("platform-admin", "POST", f"/api/admin/models/{mid}/profiles", json={"variant_id": vid, "content": content})
                    self.assertEqual(r.status_code, 201, r.text)
                    pid = r.json()["id"]
                    r = self._publish(pid)
                    self.assertEqual(r.status_code, want, r.text)
                    st = su.execute("SELECT status FROM model_profile WHERE id = %s", (pid,)).fetchone()[0]
                    self.assertEqual(st, "published" if want == 200 else "draft")
                    if want == 422:
                        self.assertIn("temp_c" if flag == "0" else "hvac_mode", r.json()["detail"])

    def test_publish_enforce(self):
        mid, vid = self._model()
        # 关（默认）：缺必填点照样能发布，和合并前相同
        pid = self._draft(mid, vid, meter(drop=("energy_imp_kwh",)))
        with mock.patch.dict(os.environ, {"PROFILE_LINT": "1", "PROFILE_LINT_ENFORCE": "0"}):
            r = self._publish(pid)
        self.assertEqual((r.status_code, r.json()["status"]), (200, "published"), r.text)
        with mock.patch.dict(os.environ, {"PROFILE_LINT": "1"}):
            d = self.req("platform-admin", "GET", f"/api/admin/models/{mid}").json()
        self.assertEqual([x["rule"] for x in d["profiles"][0]["lint"] if x["level"] == "error"], ["required_key"])
        # 开：缺必填点 → 422，不改库、不记审计
        pid = self._draft(mid, vid, meter(drop=("p_total",)))
        n_audit = self.su.execute("SELECT count(*) FROM audit_log").fetchone()[0]
        with mock.patch.dict(os.environ, {"PROFILE_LINT_ENFORCE": "1"}):
            r = self._publish(pid)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "validation_failed")
        self.assertIn("p_total", r.json()["detail"])
        self.assertEqual(self.su.execute("SELECT status FROM model_profile WHERE id = %s", (pid,)).fetchone()[0], "draft")
        self.assertEqual(self.su.execute("SELECT count(*) FROM audit_log").fetchone()[0], n_audit)
        # 开：只有提醒（没量程、没手册）不拦
        c = meter()
        c.pop("manual")
        pid = self._draft(mid, vid, c)
        with mock.patch.dict(os.environ, {"PROFILE_LINT_ENFORCE": "1"}):
            r = self._publish(pid)
        self.assertEqual((r.status_code, r.json()["status"]), (200, "published"), r.text)
        # 开：原有校验不过仍按原文案报（不被规范检查盖掉、不重复）
        bad = meter(drop=("p_total",))
        bad["points"][0]["unit"] = "kV"
        pid = self._draft(mid, vid, meter())
        self.su.execute("UPDATE model_profile SET content = %s WHERE id = %s", (json.dumps(bad), pid))
        with mock.patch.dict(os.environ, {"PROFILE_LINT_ENFORCE": "1"}):
            r = self._publish(pid)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertTrue(r.json()["detail"].startswith("点表校验不通过"), r.text)
