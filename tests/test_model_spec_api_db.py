"""P2-01b 规格接口、配入带规格（开关 MODEL_SPEC，默认关）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_model_spec_api_db

不连库的用例直接跑；库用例要 TEST_DB_DSN，没设时跳过。库用例全在 force_rollback 事务里跑，接口经 _OnePool 走同一条连接
（SET ROLE newco_api，顺带验证 99zr 的授权够用），不在共用测试库里留数据。

开关关时旧接口不变：tests/fixtures/model_spec_off_baseline.json 是在合并前的 P2-01a 头（92d6903，本 PR 的基础提交）上，
用本文件的 off_scenario 跑出来、经 normalize 归一后冻结的；之后用当前代码按同样步骤再跑一遍，要求逐字段相同。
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
        """一个站（演示代理商名下）、两个同类启用型号（m1 已有默认规格，相当于迁移前就有的型号；m2 有一个用法和已发布点表）。"""
        q = self.q
        tenant, ou = q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        agent = q("SELECT s.agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                  "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        sid = q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, 'zz-spec-st', 'zz 规格', %s) "
                "RETURNING id", tenant, ou, agent)[0]
        mk = lambda no: q("INSERT INTO device_model (category_code, brand_id, model_no, name, rated, status) "   # noqa: E731
                          "SELECT 'pump', id, %s, %s, '{\"rated_kw\": 11}', 'active' FROM device_brand WHERE code = 'generic' "
                          "RETURNING id", no, f"zz {no}")[0]
        m1 = mk("ZZB-P1")
        self.su.execute("INSERT INTO model_spec (model_id, suffix, model_no, rated) SELECT id, '', model_no, rated FROM device_model "
                        "WHERE id = %s AND NOT EXISTS (SELECT 1 FROM model_spec WHERE model_id = %s)", (m1, m1))
        return {"sid": sid, "agent": agent, "m1": m1, "brand": q("SELECT id FROM device_brand WHERE code = 'generic'")[0]}


def off_scenario(t: _Db, with_default_spec: bool = False) -> list:
    """开关关时的一串旧接口调用（建型号、改型号、型号列表 / 详情、配入、配置列表、台账、设备列表）+ 配入后的库行。
    只用合并前就有的接口和字段，P2-01a 头上也能跑（生成基线用）。返回 [(方法, 路径模板, 状态码, 响应)]，响应未归一。"""
    import re

    from newco import registry
    out = []
    registry.import_models(t.su, registry.load_templates())
    f = t.fixture()
    cl = t.client("platform-admin")
    with mock.patch.object(t.api, "pool", _OnePool(t.su)):
        def call(method, path, **kw):
            r = cl.request(method, path, **kw)
            out.append((method, re.sub(r"/\d+(?=/|$)", "/<id>", path), r.status_code, r.json()))
            return r.json()
        new = call("POST", "/api/admin/models", json={"category_code": "pump", "brand_id": f["brand"], "model_no": "ZZB-NEW",
                                                       "name": "zz 新型号", "rated": {"rated_kw": 5}})
        call("PATCH", f"/api/admin/models/{new['id']}", json={"model_no": "ZZB-NEW2", "rated": {"rated_kw": 7}})
        call("GET", "/api/admin/models", params={"q": "ZZB", "page_size": 100})
        call("GET", f"/api/admin/models/{f['m1']}")
        call("GET", f"/api/admin/models/{new['id']}")
        model = {"model_id": f["m1"]}
        if with_default_spec:   # 开关开、显式选了默认规格（P2-02 的界面在只有一个规格时自动选上）
            model["spec_id"] = t.q("SELECT id FROM model_spec WHERE model_id = %s AND suffix = ''", f["m1"])[0]
        d = call("POST", f"/api/admin/projects/{f['sid']}/config-devices", json={"code": "zz-b1", "name": "zz 泵", "model": model})
        call("GET", f"/api/admin/projects/{f['sid']}/config-devices", params={"page_size": 100})
        call("GET", "/api/admin/assets", params={"model_id": f["m1"], "page_size": 100})
        call("GET", "/api/admin/devices", params={"q": "zz-b1", "page_size": 100})
    out.append(("ROW", "device", 0, t.q("SELECT to_jsonb(d) FROM device d WHERE id = %s", d["id"])[0]))
    out.append(("ROW", "device_asset", 0, t.q("SELECT to_jsonb(a) FROM device_asset a WHERE device_id = %s", d["id"])[0]))
    return out


def _norm(obj, ids: dict, where: str):
    """同 test_model_spec_db.normalize 的白名单（键名 id / *_id 的整数、平台生成编号、时间戳换占位符，其余原值比），
    但占位符按「调用 + 字段路径」分开编号：不同表的自增 id 数值可能碰巧相等（库序列不随事务回滚），按键名共用一张表会串号、跑两次结果不同。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            path = f"{where}.{k}"
            if (ID_KEY.search(k) and isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, str) and GEN_CODE.match(v)):
                seen = ids.setdefault(path, {})
                out[k] = seen.setdefault(str(v).lower(), f"<{len(seen)}>")
            else:
                out[k] = _norm(v, ids, path)
        return out
    if isinstance(obj, list):
        return [_norm(x, ids, where) for x in obj]
    if isinstance(obj, str) and TS.match(obj):
        return "<ts>"
    return obj


def normalized(calls: list) -> list:
    ids = {}
    return [[m, p, s, _norm(body, ids, f"{m} {p}")] for m, p, s, body in calls]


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
        （型号详情开关开时多 specs，不在比较之列；型号列表不变）。"""
        with mock.patch.dict(os.environ, {"PROJECT_DEVICE_CONFIG": "1", "MODEL_SPEC": "1"}), self.su.transaction(force_rollback=True):
            got = normalized(off_scenario(self, with_default_spec=True))
        base = json.loads(BASELINE.read_text(encoding="utf-8"))
        self.assertEqual(len(got), len(base))
        for g, b in zip(got, base):
            if g[:2] == ["GET", "/api/admin/models/<id>"]:
                self.assertEqual({k: v for k, v in g[3].items() if k != "specs"}, b[3])
                self.assertEqual([x["suffix"] for x in g[3]["specs"]], [""])
                continue
            with self.subTest(call=g[:2]):
                self.assertEqual(g, b)


class SpecPureTest(unittest.TestCase):
    def test_permissions_documented_and_default_off(self):
        """规格读 = 型号库读（平台、代理商管理员），写只给平台管理员；开关默认关；配入的 spec_id 在 OpenAPI 里。"""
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
        other = self.q("INSERT INTO device_model (category_code, brand_id, model_no, status) VALUES ('pump', %s, 'ZZB-P2', 'active') "
                       "RETURNING id", f["brand"])[0]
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
        """代理商管理员：只读，看不到停用的规格；写 403。客户侧 4 个角色和 ai-agent：读写都 403。"""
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
        content, tr = q("SELECT content, transport FROM model_profile WHERE status = 'published' ORDER BY id LIMIT 1")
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
        self.assertEqual(q("SELECT spec_id, rated FROM device WHERE id = %s", r.json()["id"]), (h["id"], {"rated_kw": 15}))
        other = q("INSERT INTO device_model (category_code, brand_id, model_no, status) VALUES ('pump', %s, 'ZZB-O', 'active') "
                  "RETURNING id", f["brand"])[0]
        from newco import registry
        registry.ensure_default_specs(self.su, other)
        self.assertEqual(assign("zz-o", spec_id=q("SELECT id FROM model_spec WHERE model_id = %s", other)[0]).status_code, 422)
        cl.patch(f"{base}/{x['id']}", json={"status": "retired"})
        self.assertEqual(assign("zz-r", spec_id=x["id"]).status_code, 422)
        self.assertEqual(q("SELECT count(*) FROM device WHERE station_id = %s AND status = 'active'", f["sid"])[0], 3)


if __name__ == "__main__":
    unittest.main()
