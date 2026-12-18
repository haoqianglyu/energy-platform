"""P2-01b 规格接口、配入带规格（开关 MODEL_SPEC，默认关）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_model_spec_api_db

不连库的用例直接跑；库用例要 TEST_DB_DSN，没设时跳过。库用例全在 force_rollback 事务里跑，接口经 _OnePool 走同一条连接
（SET ROLE newco_api，顺带验证 99zr 的授权够用），不在共用测试库里留数据。

开关关时旧接口不变：tests/fixtures/model_spec_off_baseline.json 是在合并前的 P2-01a 头（92d6903，本 PR 的基础提交）上，
用本文件的 off_scenario 跑出来、经 normalized 归一后冻结的（第 1 轮评审后重新生成：补了导入、配入备件、换型号更换、移出、移回、
/api/admin/me，归一改成按实体编号、保留跨响应和库行的关联）；之后用当前代码按同样步骤再跑一遍，要求逐字段相同。
重新生成（只在有意改变旧接口时）：在 92d6903 的工作树里放入本文件，设 MODEL_SPEC_BASELINE_WRITE=1 跑
`python -m unittest tests.test_model_spec_api_db.OffBaselineDbTest`。
"""
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from psycopg.types.json import Jsonb

from tests.test_model_spec_db import GEN_CODE, ID_KEY, TS, _OnePool

DSN = os.environ.get("TEST_DB_DSN")
BASELINE = Path(__file__).resolve().parent / "fixtures" / "model_spec_off_baseline.json"
CUSTOMER_SIDE = ("demo-admin", "east", "demo-operator", "viewer", "ai-agent")


class _Db:
    """库用例公共部分：超级用户连接、各角色会话、接口客户端。"""

    @classmethod
    def setUpClass(cls):
        import psycopg

        from newco import api, auth
        cls.api, cls.auth = api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def session(self, login: str) -> str:
        tok = self.auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                        "FROM users WHERE login = %s", (self.auth.token_hash(tok), login))
        return tok

    def client(self, login: str):
        from fastapi.testclient import TestClient
        cl = TestClient(self.api.app)
        cl.cookies.set(self.auth.COOKIE, self.session(login))
        return cl

    def fixture(self):
        """一个站（演示服务商名下）、两个同类启用型号（各有默认规格，相当于迁移前就有的型号），各一台已分配给该服务商的备件。"""
        q = self.q
        tenant, ou = q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        agent = q("SELECT s.agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                  "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        sid = q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, 'zz-spec-st', 'zz 规格', %s) "
                "RETURNING id", tenant, ou, agent)[0]
        f = {"sid": sid, "agent": agent, "brand": q("SELECT id FROM device_brand WHERE code = 'generic'")[0]}
        for i in (1, 2):
            m = q("INSERT INTO device_model (category_code, brand_id, model_no, name, rated, status) "
                  "SELECT 'pump', id, %s, %s, '{\"rated_kw\": 11}', 'active' FROM device_brand WHERE code = 'generic' "
                  "RETURNING id", f"ZZB-P{i}", f"zz ZZB-P{i}")[0]
            self.su.execute("INSERT INTO model_spec (model_id, suffix, model_no, rated) SELECT id, '', model_no, rated FROM device_model "
                            "WHERE id = %s AND NOT EXISTS (SELECT 1 FROM model_spec WHERE model_id = %s)", (m, m))
            spare = q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", m, f"ZZB-SPARE{i}")[0]
            self.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (agent, spare))
            f[f"m{i}"], f[f"spare{i}"] = m, spare
        return f


def import_template() -> dict:
    """registry.import_models 用的一份新模板：pointmap.yaml 第一个模板的点表，换成 generic 品牌下的新型号 ZZB-IMP。"""
    from newco import registry
    name, td = next(iter(registry.load_templates().items()))
    return {"zz_spec_imp": {**td, "brand": "generic", "model": "ZZB-IMP", "model_name": "zz 导入", "variant": "default"}}


def off_scenario(t: _Db, with_default_spec: bool = False) -> list:
    """开关关时的一串旧写路径和读接口，加上它们写出的库行。只用合并前就有的接口和字段，P2-01a 头上也能跑（生成基线用）。
    - registry.import_models 导入一份新模板：返回的计数、写出的型号 / 用法 / 点表行；
    - 建型号、改型号（型号号 + 额定参数）、型号列表、两个详情、/api/admin/me（features.model_spec 是本 PR 约定新增的，比较前去掉）；
    - 配入（直选型号）、配入（备件 asset_id）、原位更换成另一型号的备件（换型号）、移出、移回，配置列表、两个型号的台账、设备列表；
    - 两台设备和涉及的三条台账的整行。
    返回 [(方法, 路径模板, 状态码, 响应, 上下文实体)]，响应未归一。"""
    import re

    from newco import registry
    out = []
    res = registry.import_models(t.su, import_template())
    out.append(("IMPORT", "result", 0, res, None))
    for tbl, ent in (("device_model", "model"), ("model_variant", "variant"), ("model_profile", "profile")):
        col = "id" if tbl == "device_model" else "model_id"
        # P2-28a 给 model_profile 加的三列（source 默认 manual、import_id / verified_at 空）、P2-06a 给 device_model 加的两列
        # （owner_agent_id 空、visibility public）不在合并前的基线里，比库行时去掉
        out.append(("ROW", tbl, 0, t.q(f"SELECT jsonb_agg(to_jsonb(x) - '{{source,import_id,verified_at,owner_agent_id,visibility}}'::text[] ORDER BY x.id) FROM {tbl} x WHERE {col} = "
                                       "(SELECT id FROM device_model WHERE model_no = 'ZZB-IMP')")[0], ent))
    f = t.fixture()
    cl = t.client("platform-admin")
    with mock.patch.object(t.api, "pool", _OnePool(t.su)):
        def call(method, path, ent, **kw):
            r = cl.request(method, path, **kw)
            body = r.json()
            if path == "/api/admin/me":
                body.get("features", {}).pop("model_spec", None)
            out.append((method, re.sub(r"/\d+(?=/|$)", "/<id>", path), r.status_code, body, ent))
            return body
        new = call("POST", "/api/admin/models", "model", json={"category_code": "pump", "brand_id": f["brand"], "model_no": "ZZB-NEW",
                                                                "name": "zz 新型号", "rated": {"rated_kw": 5}})
        call("PATCH", f"/api/admin/models/{new['id']}", "model", json={"model_no": "ZZB-NEW2", "rated": {"rated_kw": 7}})
        call("GET", "/api/admin/models", "model", params={"q": "ZZB", "page_size": 100})
        call("GET", f"/api/admin/models/{f['m1']}", "model")
        call("GET", f"/api/admin/models/{new['id']}", "model")
        call("GET", "/api/admin/me", "user")
        model = {"model_id": f["m1"]}
        if with_default_spec:   # 开关开、显式选了默认规格（P2-02 的界面在只有一个规格时自动选上）
            model["spec_id"] = t.q("SELECT id FROM model_spec WHERE model_id = %s AND suffix = ''", f["m1"])[0]
        url = f"/api/admin/projects/{f['sid']}/config-devices"
        d1 = call("POST", url, "device", json={"code": "zz-b1", "name": "zz 泵", "model": model})
        d2 = call("POST", url, "device", json={"code": "zz-b2", "name": "zz 泵 2", "asset_id": f["spare1"]})
        call("POST", f"/api/admin/config-devices/{d1['id']}/replace", "device", json={"asset_id": f["spare2"], "reason": "zz"})
        call("POST", f"/api/admin/config-devices/{d2['id']}/remove", "device", json={"confirm": "zz-b2"})
        call("POST", f"/api/admin/config-devices/{d2['id']}/restore", "device", json={"reason": "zz"})
        call("GET", url, "device", params={"page_size": 100})
        for m in (f["m1"], f["m2"]):
            call("GET", "/api/admin/assets", "asset", params={"model_id": m, "page_size": 100})
        # 限定本用例自己的站：q 也搜铭牌序列号（去横杠后包含），共用测试库里别的用例提交的台账 sn 是 zz-<随机 hex>，
        # 开头是 b 时（约 1/16）会混进来（CI 偶发 total 3）。基线里两台设备都在这个站，加 station_id 不改变比较内容
        call("GET", "/api/admin/devices", "device", params={"q": "zz-b", "station_id": str(f["sid"]), "page_size": 100})
    for d in (d1, d2):   # spec_rated 是 99zzl 加的列，不在基线里
        out.append(("ROW", "device", 0, t.q("SELECT to_jsonb(d) - 'spec_rated' FROM device d WHERE id = %s", d["id"])[0], "device"))
    for a in (d1["asset_id"], f["spare1"], f["spare2"]):
        out.append(("ROW", "device_asset", 0, t.q("SELECT to_jsonb(a) FROM device_asset a WHERE id = %s", a)[0], "asset"))
    return out


# 键名 → 实体：*_id 取前缀；嵌套对象 / 列表的 id 按所在的键；其余（顶层、items 里的）按调用的上下文实体
_ENT_ALIAS = {"project": "station", "prev_asset": "asset", "variants": "variant", "profiles": "profile", "specs": "spec",
              "latest": "gateway_config"}


def _norm(obj, ids: dict, ent: str | None, parent: str | None = None):
    """同 test_model_spec_db.normalize 的白名单（键名 id / *_id 的整数、平台生成编号、时间戳换占位符，其余原值比），
    但占位符按实体类型编号（同一实体同一个 id 在所有响应和库行里是同一个占位符）：跨响应、跨库行的关联（设备指向哪条台账 / 规格）照样比得出来；
    不同表的自增 id 数值碰巧相等也不会串号。平台生成的编号（资产编码、网关编号；sn 不填时 = 资产编码）共用一个实体。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if ID_KEY.search(k) and isinstance(v, int) and not isinstance(v, bool):
                e = k[:-3] if k != "id" else (parent if parent not in (None, "items") else ent)
                e = _ENT_ALIAS.get(e, e)
                seen = ids.setdefault(e, {})
                out[k] = f"<{e}:{seen.setdefault(v, len(seen))}>"
            elif isinstance(v, str) and GEN_CODE.match(v):
                seen = ids.setdefault("gencode", {})
                out[k] = f"<code:{seen.setdefault(v.lower(), len(seen))}>"
            else:
                out[k] = _norm(v, ids, ent, k)
        return out
    if isinstance(obj, list):
        return [_norm(x, ids, ent, parent) for x in obj]
    if isinstance(obj, str) and TS.match(obj):
        return "<ts>"
    return obj


def normalized(calls: list) -> list:
    ids = {}
    return [[m, p, s, _norm(body, ids, ent)] for m, p, s, body, *rest in calls for ent in [rest[0] if rest else None]]


class NormTest(unittest.TestCase):
    def test_relations_kept(self):
        """Codex 第 1 轮必须修 2 的复现：设备和台账指向的规格不同，归一后要比得出来；同一实体在不同响应里是同一个占位符，
        不同实体的 id 数值相同不串号；固定业务值原值比。"""
        a = [("ROW", "device", 0, {"spec_id": 1}), ("ROW", "device_asset", 0, {"spec_id": 1})]
        b = [("ROW", "device", 0, {"spec_id": 1}), ("ROW", "device_asset", 0, {"spec_id": 2})]
        self.assertNotEqual(normalized(a), normalized(b))
        x = [("GET", "/d", 200, {"id": 5, "asset_id": 9}, "device"), ("ROW", "device_asset", 0, {"id": 9, "device_id": 5}, "asset")]
        y = [("GET", "/d", 200, {"id": 5, "asset_id": 9}, "device"), ("ROW", "device_asset", 0, {"id": 9, "device_id": 6}, "asset")]
        self.assertNotEqual(normalized(x), normalized(y))
        self.assertEqual(normalized(x)[1][3], {"id": "<asset:0>", "device_id": "<device:0>"})
        self.assertEqual(normalized([("G", "/", 200, {"model": {"id": 3}, "brand": {"id": 3}}, None)])[0][3],
                         {"model": {"id": "<model:0>"}, "brand": {"id": "<brand:0>"}})
        self.assertNotEqual(normalized([("G", "/", 200, {"code": "zz-b1", "sn": "KD-PU-7Q3K9D"}, None)]),
                            normalized([("G", "/", 200, {"code": "zz-b2", "sn": "KD-PU-7Q3K9D"}, None)]))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class OffBaselineDbTest(_Db, unittest.TestCase):
    """开关关时：旧接口的状态码和响应、配入写出的设备 / 台账行，和合并前（92d6903）冻结的基线逐字段相同。"""

    def test_off_matches_baseline(self):
        env = {"PROJECT_DEVICE_CONFIG": "1"}
        with mock.patch.dict(os.environ, env), self.su.transaction(force_rollback=True):
            os.environ.pop("MODEL_SPEC", None)
            got = normalized(off_scenario(self))
        if os.environ.get("MODEL_SPEC_BASELINE_WRITE") == "1":
            BASELINE.write_text(json.dumps(got, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            self.skipTest("基线已重写")
        base = json.loads(BASELINE.read_text(encoding="utf-8"))
        self.assertEqual([c[:3] for c in got], [c[:3] for c in base])
        for g, b in zip(got, base):
            with self.subTest(call=g[:2]):
                self.assertEqual(g, b)

    def test_on_default_spec_assign_matches_baseline(self):
        """验收：系列只有默认规格时，开关开、配入显式选默认规格，配入响应、配置列表、台账、设备列表和写出的设备 / 台账行都和基线逐字段相同
        （型号详情开关开时多 specs，不在比较之列；型号列表不变）。例外：开关开时默认规格的额定参数也抄到设备上，配置接口多带规格几项，台账多带 spec。"""
        with mock.patch.dict(os.environ, {"PROJECT_DEVICE_CONFIG": "1", "MODEL_SPEC": "1"}), self.su.transaction(force_rollback=True):
            raw = off_scenario(self, with_default_spec=True)
        details = [c[3] for c in raw if c[:2] == ("GET", "/api/admin/models/<id>")]
        self.assertEqual([[x["suffix"] for x in d.pop("specs")] for d in details], [[""], [""]])   # 开关开时详情只多 specs
        for m, path, _, body, *_ in raw:
            for x in ([body, *body.get("items", [])] if isinstance(body, dict) else []):
                if "config-devices" in path:
                    if x.pop("spec_id", None) is not None:
                        self.assertEqual((x.pop("rated"), x.pop("spec_update")), ({"rated_kw": 11}, None))
                        self.assertTrue(x.pop("spec_name").startswith("ZZB-P"))
                elif (m, path) == ("ROW", "device"):
                    self.assertEqual(x["rated"], {"rated_kw": 11})
                    x["rated"] = {}
                elif "/api/admin/assets" in path and isinstance(x, dict) and "spec" in x:   # 开关开时台账多带规格（默认规格）
                    self.assertTrue(x.pop("spec")["model_no"].startswith("ZZB-P"))
                elif path == "/api/admin/devices" and isinstance(x, dict) and "spec" in x:
                    self.assertTrue(x.pop("spec").startswith("ZZB-P"))
        got = normalized(raw)
        base = json.loads(BASELINE.read_text(encoding="utf-8"))
        self.assertEqual([c[:3] for c in got], [c[:3] for c in base])
        for g, b in zip(got, base):
            with self.subTest(call=g[:2]):
                self.assertEqual(g, b)


class SpecPureTest(unittest.TestCase):
    def test_permissions_documented_and_default_off(self):
        """规格读 = 型号库读（平台、服务商管理员），写只给平台管理员；开关默认关；配入的 spec_id 在 OpenAPI 里。"""
        from newco import api, api_admin_models
        spec = api.app.openapi()
        base = "/api/admin/models/{model_id}/specs"
        for m, p, roles in (("get", base, ["platform_admin", "agent_admin"]), ("post", base, ["platform_admin"]),
                            ("patch", base + "/{spec_id}", ["platform_admin"]), ("post", base + "/batch", ["platform_admin"])):
            perm = spec["paths"][p][m]["x-permission"]
            self.assertEqual((perm["feature"], perm["roles"]), ("models", roles), (m, p))
            self.assertIn("404", spec["paths"][p][m]["responses"])
        self.assertIn("spec_id", spec["components"]["schemas"]["ModelAsset"]["properties"])
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MODEL_SPEC", None)
            self.assertFalse(api_admin_models.spec_enabled())


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class SpecApiDbTest(_Db, unittest.TestCase):
    """规格接口、配入带规格、默认规格跟随系列、越权。每个用例一个 force_rollback 事务。"""

    def run_in_tx(self, on: bool):
        env = {"PROJECT_DEVICE_CONFIG": "1", **({"MODEL_SPEC": "1"} if on else {})}
        stack = mock.patch.dict(os.environ, env)
        stack.start()
        self.addCleanup(stack.stop)
        if not on:
            os.environ.pop("MODEL_SPEC", None)
        tx = self.su.transaction(force_rollback=True)
        tx.__enter__()
        self.addCleanup(tx.__exit__, None, None, None)
        pool = mock.patch.object(self.api, "pool", _OnePool(self.su))
        pool.start()
        self.addCleanup(pool.stop)
        return self.fixture()

    def specs(self, mid):
        return self.su.execute("SELECT suffix, model_no, rated, status FROM model_spec WHERE model_id = %s ORDER BY suffix, id",
                               (mid,)).fetchall()

    def audits(self, action):
        return self.q("SELECT count(*) FROM audit_log WHERE action = %s AND at >= now()", action)[0]

    def test_off(self):
        """开关关：四个规格接口 404（平台管理员也是）；配入传 spec_id 422；详情没有 specs；me 的 features.model_spec = false。
        新建型号照样建默认规格，改系列的型号号 / 额定参数同步到默认规格；import-models 给没有规格的型号补上。"""
        f = self.run_in_tx(on=False)
        cl = self.client("platform-admin")
        base = f"/api/admin/models/{f['m1']}/specs"
        for m, p, body in (("GET", base, None), ("POST", base, {"suffix": "-H"}), ("PATCH", base + "/1", {"sort": 1}),
                           ("PATCH", base + "/1", {"suffix": None}),
                           ("POST", base + "/batch", {"items": [{"suffix": "-H"}]})):
            r = cl.request(m, p, json=body)
            self.assertEqual((r.status_code, r.json()["code"]), (404, "feature_disabled"), (m, p))
        r = cl.post(f"/api/admin/projects/{f['sid']}/config-devices",
                    json={"code": "zz-x", "name": "x", "model": {"model_id": f["m1"], "spec_id": 1}})
        self.assertEqual(r.status_code, 422)
        self.assertNotIn("specs", cl.get(f"/api/admin/models/{f['m1']}").json())
        self.assertIs(cl.get("/api/admin/me").json()["features"]["model_spec"], False)
        new = cl.post("/api/admin/models", json={"category_code": "pump", "brand_id": f["brand"], "model_no": "ZZB-N",
                                                 "rated": {"rated_kw": 5}}).json()
        self.assertEqual(self.specs(new["id"]), [("", "ZZB-N", {"rated_kw": 5}, "active")])
        cl.patch(f"/api/admin/models/{new['id']}", json={"model_no": "ZZB-N2", "rated": {"rated_kw": 6}, "name": "zz"})
        self.assertEqual(self.specs(new["id"]), [("", "ZZB-N2", {"rated_kw": 6}, "active")])
        bare = self.q("INSERT INTO device_model (category_code, brand_id, model_no) VALUES ('pump', %s, 'ZZB-BARE') RETURNING id",
                      f["brand"])[0]
        from newco import registry
        registry.import_models(self.su, registry.load_templates())
        self.assertEqual(self.specs(bare), [("", "ZZB-BARE", {}, "active")])
        self.assertEqual(self.q("SELECT count(*) FROM device_model m WHERE NOT EXISTS "
                                "(SELECT 1 FROM model_spec s WHERE s.model_id = m.id AND s.suffix = '')")[0], 0)

    def test_crud_and_batch(self):
        f = self.run_in_tx(on=True)
        cl = self.client("platform-admin")
        base = f"/api/admin/models/{f['m1']}/specs"
        h = cl.post(base, json={"suffix": "-H", "rated": {"rated_kw": 15}})
        self.assertEqual(h.status_code, 201, h.text)
        h = h.json()
        self.assertEqual((h["model_no"], h["rated"], h["is_default"], h["status"]), ("ZZB-P1-H", {"rated_kw": 15}, False, "active"))
        self.assertEqual(self.audits("model.spec_create"), 1)
        other = f["m2"]
        ov = self.q("INSERT INTO model_variant (model_id, code) VALUES (%s, 'default') RETURNING id", other)[0]
        for body, code in (({"suffix": "_h"}, 409),                               # 同系列后缀归一后重复
                           ({"suffix": "-X", "model_no": "zzb p2"}, 409),        # 和同品牌别的系列型号号重复
                           ({"suffix": "-Y", "model_no": "ZZB-P1"}, 409),        # 和本系列型号号重复
                           ({"suffix": "-Z", "model_no": "ZZBP1H"}, 409),        # 和同品牌规格型号重复
                           ({"suffix": " - "}, 422),                             # 只有分隔符
                           ({"suffix": "-V", "variant_id": ov}, 422)):           # 别的系列的用法
            with self.subTest(body=body):
                self.assertEqual(cl.post(base, json=body).status_code, code)
        r = cl.post("/api/admin/models", json={"category_code": "pump", "brand_id": f["brand"], "model_no": "ZZB P1 H"})
        self.assertEqual(r.status_code, 409, r.text)                             # 新系列不能和规格型号重复
        items = cl.get(base).json()["items"]
        self.assertEqual([(x["suffix"], x["is_default"]) for x in items], [("", True), ("-H", False)])
        self.assertEqual(cl.get(f"/api/admin/models/{f['m1']}").json()["specs"], items)
        r = cl.patch(f"{base}/{h['id']}", json={"rated": {"rated_kw": 18}, "sort": 3})
        self.assertEqual((r.status_code, r.json()["rated"], r.json()["sort"]), (200, {"rated_kw": 18}, 3))
        self.assertEqual(self.audits("model.spec_update"), 1)
        dflt = items[0]["id"]
        self.assertEqual(cl.patch(f"{base}/{dflt}", json={"rated": {"rated_kw": 1}}).status_code, 422)
        self.assertEqual(cl.patch(f"{base}/{dflt}", json={"status": "retired"}).status_code, 422)
        self.assertEqual(cl.patch(f"{base}/{dflt}", json={"sort": 9}).json()["sort"], 9)
        self.assertEqual(cl.patch(f"{base}/{h['id']}", json={"suffix": None}).status_code, 400)
        self.assertEqual(cl.patch(f"/api/admin/models/{f['m1']}/specs/999999999", json={"sort": 1}).status_code, 404)
        # 批量：有一行不对整批不写，逐行报
        bad = cl.post(f"{base}/batch", json={"items": [{"suffix": "-A"}, {"suffix": "-H"}, {"suffix": "_a"}, {"suffix": "-B", "model_no": "ZZB-P2"}]})
        self.assertEqual(bad.status_code, 422, bad.text)
        self.assertEqual([x["row"] for x in bad.json()["rows"]], [2, 3, 4])
        self.assertEqual(len(self.specs(f["m1"])), 2)
        ok = cl.post(f"{base}/batch", json={"items": [{"suffix": f"-{i}", "rated": {"rated_kw": i}} for i in range(1, 51)]})
        self.assertEqual((ok.status_code, len(ok.json()["items"])), (201, 50), ok.text)
        self.assertEqual(ok.json()["items"][0]["model_no"], "ZZB-P1-1")
        self.assertEqual(self.audits("model.spec_create"), 51)
        self.assertEqual(cl.post(f"{base}/batch", json={"items": [{"suffix": f"-q{i}"} for i in range(201)]}).status_code, 422)
        self.assertEqual(cl.post(f"{base}/batch", json={"items": []}).status_code, 422)
        # 改系列：默认规格跟着改，非默认规格不动
        cl.patch(f"/api/admin/models/{f['m1']}", json={"rated": {"rated_kw": 12}})
        self.assertEqual(self.q("SELECT rated FROM model_spec WHERE model_id = %s AND suffix = ''", f["m1"])[0], {"rated_kw": 12})
        self.assertEqual(self.q("SELECT rated FROM model_spec WHERE id = %s", h["id"])[0], {"rated_kw": 18})

    def test_roles(self):
        """服务商管理员：只读，看不到停用的规格；写 403。客户侧 4 个角色和 ai-agent：读写都 403。"""
        f = self.run_in_tx(on=True)
        pa = self.client("platform-admin")
        base = f"/api/admin/models/{f['m1']}/specs"
        h = pa.post(base, json={"suffix": "-H"}).json()
        r = pa.post(base, json={"suffix": "-R"}).json()
        pa.patch(f"{base}/{r['id']}", json={"status": "retired"})
        writes = (("POST", base, {"suffix": "-Q"}), ("PATCH", f"{base}/{h['id']}", {"sort": 2}),
                  ("POST", base + "/batch", {"items": [{"suffix": "-Q"}]}))
        ag = self.client("agent_demo")
        self.assertEqual([x["suffix"] for x in ag.get(base).json()["items"]], ["", "-H"])
        self.assertEqual([x["suffix"] for x in ag.get(f"/api/admin/models/{f['m1']}").json()["specs"]], ["", "-H"])
        for login in ("agent_demo", *CUSTOMER_SIDE):
            cl = self.client(login)
            for m, p, body in ((("GET", base, None),) if login != "agent_demo" else ()) + writes:
                with self.subTest(login=login, call=(m, p)):
                    self.assertEqual(cl.request(m, p, json=body).status_code, 403)
        self.assertEqual(len(self.specs(f["m1"])), 3)

    def test_assign_with_spec(self):
        """配入选非默认规格：spec_id 写进设备和台账，rated 抄规格的；规格指定了用法就按它取点表（给了别的用法的版本 → 422）。
        别的型号的规格、停用的规格 → 422。"""
        f = self.run_in_tx(on=True)
        cl = self.client("platform-admin")
        q = self.q
        from newco import registry
        td = next(iter(import_template().values()))
        content, tr = registry.template_content(td), registry.transport_of(td)   # 自带点表内容，不依赖库里别的用例留下的
        m1 = f["m1"]
        v1, v2 = (q("INSERT INTO model_variant (model_id, code) VALUES (%s, %s) RETURNING id", m1, c)[0] for c in ("va", "vb"))
        p1, p2 = (q("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at) "
                    "VALUES (%s, %s, 1, %s, %s, 'published', now() - %s * interval '1 hour') RETURNING id", m1, v, tr, Jsonb(content), age)[0]
                  for v, age in ((v1, 2), (v2, 1)))
        base = f"/api/admin/models/{m1}/specs"
        h = cl.post(base, json={"suffix": "-H", "rated": {"rated_kw": 15}, "variant_id": v1}).json()
        x = cl.post(base, json={"suffix": "-X", "rated": {"rated_kw": 30}}).json()
        url = f"/api/admin/projects/{f['sid']}/config-devices"

        def assign(code, profile_id=None, **model):
            return cl.post(url, json={"code": code, "name": code, "model": {"model_id": m1, **model},
                                      **({"profile_id": profile_id} if profile_id else {})})
        r = assign("zz-h", spec_id=h["id"])
        self.assertEqual(r.status_code, 201, r.text)
        d = r.json()
        self.assertEqual(d["profile_id"], p1)                                    # 规格的用法，不是型号最新的 p2
        self.assertEqual(q("SELECT spec_id, rated FROM device WHERE id = %s", d["id"]), (h["id"], {"rated_kw": 15}))
        self.assertEqual(q("SELECT spec_id FROM device_asset WHERE id = %s", d["asset_id"])[0], h["id"])
        self.assertEqual(q("SELECT detail->>'spec_id' FROM audit_log WHERE action = 'device_config.assign' AND target_id = %s",
                           str(d["id"]))[0], str(h["id"]))
        d = assign("zz-x", spec_id=x["id"]).json()                              # 规格没指定用法：取型号最新的
        self.assertEqual((d["profile_id"], q("SELECT rated FROM device WHERE id = %s", d["id"])[0]), (p2, {"rated_kw": 30}))
        r = assign("zz-bad", spec_id=h["id"], profile_id=p2)                     # 给了别的用法的版本
        self.assertEqual((r.status_code, r.json()["code"]), (422, "config_invalid"), r.text)
        self.assertEqual(assign("zz-ok", spec_id=h["id"], profile_id=p1).json()["profile_id"], p1)
        v3 = q("INSERT INTO model_variant (model_id, code) VALUES (%s, 'vc') RETURNING id", m1)[0]   # 没有已发布点表的用法
        e = cl.post(base, json={"suffix": "-E", "variant_id": v3}).json()
        r = assign("zz-e", spec_id=e["id"])
        self.assertEqual((r.status_code, r.json()["code"]), (422, "config_invalid"), r.text)
        # 移出后用 asset_id 装回：台账上的非默认规格沿用（spec_id、rated、用法）
        dh = q("SELECT id, asset_id FROM device WHERE code = 'zz-h' AND station_id = %s", f["sid"])
        self.assertEqual(cl.post(f"/api/admin/config-devices/{dh[0]}/remove", json={"confirm": "zz-h"}).status_code, 200)
        r = cl.post(url, json={"code": "zz-h2", "name": "zz-h2", "asset_id": dh[1]})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["profile_id"], p1)
        h2 = r.json()["id"]
        self.assertEqual(q("SELECT spec_id, rated FROM device WHERE id = %s", h2), (h["id"], {"rated_kw": 15}))
        self.assertEqual(q("SELECT detail->>'spec_id' FROM audit_log WHERE action = 'device_config.assign' AND target_id = %s",
                           str(h2))[0], str(h["id"]))                              # 审计记实际用的规格（来自台账）
        # 原位更换换型号：规格跟到新型号的默认规格，rated 换成它的
        dx = q("SELECT id FROM device WHERE code = 'zz-x' AND station_id = %s", f["sid"])[0]
        r = cl.post(f"/api/admin/config-devices/{dx}/replace", json={"asset_id": f["spare2"], "reason": "zz"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(q("SELECT rated, spec_id = (SELECT id FROM model_spec WHERE model_id = %s AND suffix = '') FROM device WHERE id = %s",
                           f["m2"], dx), ({"rated_kw": 11}, True))
        other = q("INSERT INTO device_model (category_code, brand_id, model_no, status) VALUES ('pump', %s, 'ZZB-O', 'active') "
                  "RETURNING id", f["brand"])[0]
        from newco import registry
        registry.ensure_default_specs(self.su, other)
        self.assertEqual(assign("zz-o", spec_id=q("SELECT id FROM model_spec WHERE model_id = %s", other)[0]).status_code, 422)
        cl.patch(f"{base}/{x['id']}", json={"status": "retired"})
        self.assertEqual(assign("zz-r", spec_id=x["id"]).status_code, 422)
        self.assertEqual(q("SELECT count(*) FROM device WHERE station_id = %s AND status = 'active'", f["sid"])[0], 3)
        # Codex 第 1 轮必须修 1：开关改回关后装回同一台硬件，和没有规格时一样（取型号最新点表、rated 留 {}、规格取默认、审计不带规格）
        self.assertEqual(cl.post(f"/api/admin/config-devices/{h2}/remove", json={"confirm": "zz-h2"}).status_code, 200)
        os.environ.pop("MODEL_SPEC")
        r = cl.post(url, json={"code": "zz-h3", "name": "zz-h3", "asset_id": dh[1]})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["profile_id"], p2)
        self.assertEqual(q("SELECT rated, spec_id = (SELECT id FROM model_spec WHERE model_id = %s AND suffix = '') FROM device WHERE id = %s",
                           m1, r.json()["id"]), ({}, True))
        self.assertIsNone(q("SELECT detail->>'spec_id' FROM audit_log WHERE action = 'device_config.assign' AND target_id = %s",
                            str(r.json()["id"]))[0])



@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AssignBrandRaceDbTest(_Db, unittest.TestCase):
    """Opus 第 1 轮建议 1：带规格配入锁住规格后、写设备前，另一个连接改这个型号的品牌（型号行 → 级联改规格）。
    配入先锁型号行（FOR KEY SHARE）再锁规格，两边同序：改品牌排队等配入提交，两个请求都成功，不出 40P01。
    要两条真连接，数据会提交，用完按型号 / 站删掉。"""

    def test_assign_vs_brand_change(self):
        import threading

        from psycopg_pool import ConnectionPool

        from newco import api_admin_devcfg
        env = mock.patch.dict(os.environ, {"PROJECT_DEVICE_CONFIG": "1", "MODEL_SPEC": "1"})
        env.start()
        self.addCleanup(env.stop)
        f = self.fixture()
        b2 = self.q("INSERT INTO device_brand (code, name) VALUES ('zz-race-b', 'zz 竞争品牌') RETURNING id")[0]
        self.addCleanup(self.cleanup, f, b2)
        spec = self.q("INSERT INTO model_spec (model_id, suffix, model_no) VALUES (%s, '-R', 'ZZB-P1-R') RETURNING id", f["m1"])[0]
        pool = ConnectionPool(DSN, min_size=2, max_size=4, open=True, kwargs={"autocommit": True},
                              configure=lambda conn: conn.execute("SET ROLE newco_api"))
        self.addCleanup(pool.close)
        locked, go, res = threading.Event(), threading.Event(), {}
        orig = api_admin_devcfg._profile

        def slow_profile(*a, **kw):   # 规格已锁、设备还没写：停在这里等另一个连接去改品牌
            r = orig(*a, **kw)
            locked.set()
            go.wait(10)
            return r
        pa, pb = self.client("platform-admin"), self.client("platform-admin")

        def assign():
            res["a"] = pa.post(f"/api/admin/projects/{f['sid']}/config-devices",
                               json={"code": "zz-race", "name": "zz", "model": {"model_id": f["m1"], "spec_id": spec}}).status_code

        def rebrand():
            res["b"] = pb.patch(f"/api/admin/models/{f['m1']}", json={"brand_id": b2}).status_code
        with mock.patch.object(self.api, "pool", pool), mock.patch.object(api_admin_devcfg, "_profile", slow_profile):
            ta = threading.Thread(target=assign)
            ta.start()
            self.assertTrue(locked.wait(10))
            tb = threading.Thread(target=rebrand)
            tb.start()
            tb.join(1)   # 改品牌应被型号行锁挡住，还没完
            self.assertTrue(tb.is_alive())
            go.set()
            ta.join(15)
            tb.join(15)
        self.assertEqual(res, {"a": 201, "b": 200})
        self.assertEqual(self.q("SELECT brand_id FROM model_spec WHERE id = %s", spec)[0], b2)

    def cleanup(self, f, brand):
        ms = [f["m1"], f["m2"]]
        with self.su.transaction():
            self.su.execute("SET LOCAL session_replication_role = replica")   # 台账 / 履历有守卫和互相引用，这里只删自己造的
            self.su.execute("DELETE FROM device_asset_event WHERE asset_id IN (SELECT id FROM device_asset WHERE model_id = ANY(%s))", (ms,))
            self.su.execute("DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE station_id = %s)", (f["sid"],))
            self.su.execute("DELETE FROM device WHERE station_id = %s", (f["sid"],))
            self.su.execute("DELETE FROM device_asset WHERE model_id = ANY(%s)", (ms,))
            self.su.execute("DELETE FROM station WHERE id = %s", (f["sid"],))
            self.su.execute("DELETE FROM model_spec WHERE model_id = ANY(%s)", (ms,))
            self.su.execute("DELETE FROM device_model WHERE id = ANY(%s)", (ms,))
            self.su.execute("DELETE FROM device_brand WHERE id = %s", (brand,))


if __name__ == "__main__":
    unittest.main()
