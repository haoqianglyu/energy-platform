"""P2-06b-2 服务商建、改自己的私有型号（开关 AGENT_MODELS，默认关）：6 个角色加只读账号 × 每个写接口的越权矩阵，开关关时服务商的写请求和现在一样 403；
新建后归自己、别家看不见、能走到发布；查重只和自己、公共库同号只提醒。要 TEST_DB_DSN；每个用例在 force_rollback 的事务里跑。"""
import os
import unittest
import uuid
from unittest import mock

from newco import api, authz
from newco import api_admin_models as M

DSN = os.environ.get("TEST_DB_DSN")
CONTENT = {"points": [{"key": "p_total", "addr": 0, "type": "float32", "unit": "kW"}], "polls": [{"fc": 3, "start": 0, "count": 2}]}
PLAN = {"points": [{"addr": 0, "key": "p_total", "type": "float32", "unit": "kW"}]}


class OwnDocTest(unittest.TestCase):
    def test_write_endpoints_listed(self):
        """写接口要么标了 x-own-models（服务商可写自己的），要么在下面的平台专用清单里；新加写接口忘了判会在这里露出来。"""
        paths = api.app.openapi()["paths"]
        own, plat = set(), set()
        for p, ops in paths.items():
            for m, op in ops.items():
                if p.startswith("/api/admin/models") and (op.get("x-permission") or {}).get("write"):
                    (own if "x-own-models" in op else plat).add((m, p.removeprefix("/api/admin/models")))
        self.assertEqual(plat, {("post", "/categories"), ("patch", "/categories/{code}"), ("delete", "/categories/{code}")})
        self.assertEqual(own, {("post", "/brands"), ("patch", "/brands/{brand_id}"), ("delete", "/brands/{brand_id}"), ("get", "/twin-templates"), ("post", "/profile-plan"), ("post", ""), ("patch", "/{model_id}"),
                               ("post", "/{model_id}/variants"), ("patch", "/{model_id}/variants/{variant_id}"), ("post", "/{model_id}/profiles"),
                               ("post", "/profiles/{profile_id}/publish"), ("post", "/profiles/{profile_id}/retire"),
                               ("post", "/{model_id}/specs"), ("patch", "/{model_id}/specs/{spec_id}"), ("post", "/{model_id}/specs/batch"), ("post", "/{model_id}/submissions"), ("post", "/{model_id}/copy")})


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AgentModelsDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg

        from newco import auth
        cls.auth = auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        from tests.test_model_spec_db import _OnePool
        self.enterContext(self.su.transaction(force_rollback=True))
        for p in (mock.patch.object(api, "pool", _OnePool(self.su)), mock.patch.object(M, "_plan_calls", {}),
                  mock.patch.dict(os.environ, {"AGENT_MODELS": "1", "MODEL_SPEC": "1", "CATEGORY_FORMS": "0", "PROFILE_AI_IMPORT": "0"})):
            p.start()
            self.addCleanup(p.stop)
        self.brand = self.q("SELECT id FROM device_brand WHERE code = 'generic'")[0]
        self.A, self.B = (self.q("INSERT INTO agent (code, name) VALUES (%s, 'zz 写型号') RETURNING id", f"zz-am-{uuid.uuid4().hex[:6]}")[0] for _ in "ab")
        for code, scope in (("zz_am_agent", "agent"), ("zz_am_plat", "platform")):
            self.su.execute("INSERT INTO device_category (code, name, role, legacy_kind, model_scope) VALUES (%s, 'zz', 'asset', 'other', %s)", (code, scope))
        tenant, sid = self.q("SELECT tenant_id, id FROM station WHERE code = 'st-demo-01'")
        self.tok = {}
        for who, role, kw in (("platform", "platform_admin", {}), ("A", "agent_admin", {"agent_id": self.A}), ("B", "agent_admin", {"agent_id": self.B}),
                              ("tenant_admin", "tenant_admin", {"tenant_id": tenant}),
                              *((r, r, {"tenant_id": tenant, "station_id": sid}) for r in ("site_manager", "operator", "viewer"))):
            self.user(who, [(role, kw)], kw.get("tenant_id"))
        self.models = {k: self.make(o) for k, o in (("pub", None), ("A", self.A), ("B", self.B))}

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def user(self, who, scopes, tenant=None):
        login = f"zz-am-{who}-{uuid.uuid4().hex[:6]}"
        uid = self.q("INSERT INTO users (login, display_name, password_hash, tenant_id) VALUES (%s, 'zz', 'x', %s) RETURNING id", login, tenant)[0]
        for role, kw in scopes:
            cols = {"user_id": uid, "role": role, **kw}
            self.su.execute(f"INSERT INTO user_scopes ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", tuple(cols.values()))
        self.tok[who] = tok = self.auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')", (self.auth.token_hash(tok), uid))
        return login

    def make(self, owner):
        """一个型号：默认规格、一条规格、一个用法、一份草稿点表、一份已发布点表。"""
        m = self.q("INSERT INTO device_model (category_code, brand_id, model_no, status, owner_agent_id, visibility) VALUES ('zz_am_agent', %s, %s, 'active', %s, %s) "
                   "RETURNING id", self.brand, f"ZZ-AM-{uuid.uuid4().hex[:8]}", owner, "private" if owner else "public")[0]
        M.registry.ensure_default_specs(self.su, m)
        s = self.q("INSERT INTO model_spec (model_id, suffix, model_no) VALUES (%s, 'X', %s) RETURNING id", m, f"ZZ-AM-S-{uuid.uuid4().hex[:8]}")[0]
        v = self.q("INSERT INTO model_variant (model_id) VALUES (%s) RETURNING id", m)[0]
        from psycopg.types.json import Jsonb
        d, p = (self.q("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at) VALUES (%s, %s, %s, 'modbus', %s, %s, "
                       "CASE WHEN %s = 'published' THEN now() END) RETURNING id", m, v, n, Jsonb(CONTENT), st, st)[0] for n, st in ((1, "draft"), (2, "published")))
        return {"m": m, "s": s, "v": v, "draft": d, "pub": p}

    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        cl.cookies.set(self.auth.COOKIE, self.tok[who])
        return cl.request(method, "/api/admin/models" + path, **kw)

    def writes(self, x):
        """作用在型号 x 上的每个写接口：(方法, 路径, 请求体, 成功码)。"""
        n = uuid.uuid4().hex[:6]
        m = f"/{x['m']}"
        return [("PATCH", m, {"note": n}, 200), ("POST", m + "/variants", {"code": f"v{n}"}, 201),
                ("PATCH", f"{m}/variants/{x['v']}", {"name": n}, 200), ("POST", m + "/profiles", {"variant_id": x["v"], "content": CONTENT}, 201),
                ("POST", m + "/specs", {"suffix": f"A{n}"}, 201), ("PATCH", f"{m}/specs/{x['s']}", {"sort": 7}, 200),
                ("POST", m + "/specs/batch", {"items": [{"suffix": f"B{n}"}]}, 201),
                ("POST", f"/profiles/{x['draft']}/publish", {"confirm": True}, 200), ("POST", f"/profiles/{x['pub']}/retire", {"confirm": True}, 200)]

    def free_writes(self, cat="zz_am_agent"):
        return [("GET", "/twin-templates", None, 200), ("POST", "/profile-plan", PLAN, 200),
                ("POST", "", {"category_code": cat, "brand_id": self.brand, "model_no": f"ZZ-AM-N-{uuid.uuid4().hex[:8]}"}, 201)]

    def check(self, who, calls, want=None):
        for method, path, body, ok in calls:
            with self.subTest(who=who, call=(method, path)):
                sp = self.su.transaction(force_rollback=True)   # 每次调用各自撤掉，互不影响
                with sp:
                    r = self.req(who, method, path, **({} if body is None else {"json": body}))
                self.assertEqual(r.status_code, want or ok, r.text)

    def test_matrix(self):
        x = self.models
        ghost = {"m": 999999999, "s": 1, "v": 1, "draft": 999999999, "pub": 999999999}
        for k in ("pub", "A", "B"):
            self.check("platform", self.writes(x[k]))
        self.check("platform", self.free_writes() + self.free_writes("zz_am_plat"))
        self.check("A", self.writes(x["A"]) + self.free_writes())
        for k in (x["pub"], x["B"], ghost):
            self.check("A", self.writes(k), 403)
        for who in ("tenant_admin", "site_manager", "operator", "viewer"):
            for k in (x["pub"], x["A"], ghost):
                self.check(who, self.writes(k), 403)
            self.check(who, self.free_writes(), 403)
        cat = [("POST", "/categories", {"code": "zz_am_x", "name": "x", "group_name": "x", "role": "asset", "legacy_kind": "other"}, 201),
               ("PATCH", "/categories/zz_am_agent", {"name": "x"}, 200), ("DELETE", "/categories/zz_am_plat", None, 200)]
        self.check("platform", cat)
        self.check("A", cat, 403)   # 类别仍只给平台

    def brand_of(self, owner):
        return self.q("INSERT INTO device_brand (code, name, owner_agent_id) VALUES (%s, %s, %s) RETURNING id",
                      f"zz-am-{uuid.uuid4().hex[:6]}", f"zz牌{uuid.uuid4().hex[:6]}", owner)[0]

    def test_brand_matrix(self):
        new = lambda: f"zz新{uuid.uuid4().hex[:6]}"   # noqa: E731
        own = lambda b: [("PATCH", f"/brands/{b}", {"name": new()}, 200), ("DELETE", f"/brands/{b}", None, 200)]   # noqa: E731
        pub, a, b = (self.brand_of(o) for o in (None, self.A, self.B))
        create = [("POST", "/brands", {"name": new()}, 201)]
        self.check("platform", [*own(pub), *own(a), *own(b), ("POST", "/brands", {"code": "zz-am-x", "name": new()}, 201)])
        self.check("A", own(a) + create)
        for x in (pub, b, 999999999):
            self.check("A", own(x), 403)
        for who in ("tenant_admin", "site_manager", "operator", "viewer"):
            self.check(who, own(pub) + own(a) + create, 403)
        self.check("A", [("POST", "/brands", {"code": "zz-am-x", "name": new()}, 0), ("PATCH", f"/brands/{a}", {"code": "zz-am-y"}, 0)], 422)   # 编码由平台生成
        self.check("platform", create, 422)
        with mock.patch.dict(os.environ, {"AGENT_MODELS": "0"}):
            self.check("A", [*own(a), ("POST", "/brands", {"code": "zz-am-x", "name": new()}, 0)], 403)
            self.check("platform", create, 422)
        login = self.user("ro", [("agent_admin", {"agent_id": self.A})])
        with mock.patch.object(authz, "READONLY_LOGINS", frozenset({login})):
            self.check("ro", own(a) + create, 403)

    def test_brand_lifecycle_and_duplicates(self):
        name = f"zz牌{uuid.uuid4().hex[:6]}"
        mk = lambda who, n, **kw: self.req(who, "POST", "/brands", json={"name": n, **kw})   # noqa: E731
        r = mk("B", name)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertRegex(r.json()["code"], rf"^a{self.B}-[0-9a-f]{{8}}$")
        a = mk("A", name)                                             # 别家有同名的：照建，不透露
        self.assertEqual(a.status_code, 201, a.text)
        self.assertEqual(mk("A", name.upper()).status_code, 409)      # 自己重复
        self.assertEqual(mk("platform", name, code="zz-am-pub").status_code, 201)   # 平台建公共品牌不受私有的影响
        pub, hidden = f"zz牌{uuid.uuid4().hex[:6]}", f"zz牌{uuid.uuid4().hex[:6]}"
        for n, st in ((pub, "active"), (hidden, "disabled")):
            self.su.execute("INSERT INTO device_brand (code, name, status) VALUES (%s, %s, %s)", (f"zz-am-{uuid.uuid4().hex[:6]}", n, st))
        self.assertEqual([mk("A", n).status_code for n in (pub, hidden)], [409, 201])   # 公共的已有就用公共的；停用的看不见，不透露
        bid = a.json()["id"]
        brands = lambda who: {b["id"]: b for b in self.req(who, "GET", "/brands").json()["items"]}   # noqa: E731
        self.assertEqual([(brands(w)[bid]["visibility"], brands(w)[bid]["mine"], brands(w)[bid]["owner_name"], brands(w)[bid]["owner_id"]) for w in ("A", "platform")],
                         [("private", True, None, self.A), ("private", False, "zz 写型号", self.A)])
        self.assertNotIn(bid, brands("B"))
        alias = f"zz别{uuid.uuid4().hex[:6]}"
        patch = lambda *al: self.req("A", "PATCH", f"/brands/{bid}", json={"aliases": list(al)}).status_code   # noqa: E731
        self.assertEqual(patch(alias), 200)
        self.su.execute("INSERT INTO device_brand (code, name) VALUES (%s, %s)", (f"zz-am-{uuid.uuid4().hex[:6]}", alias))   # 平台后建的公共品牌撞上了
        self.assertEqual([patch(alias, f"{alias}x"), patch(alias, f"{alias}x", pub), patch()], [200, 409, 200])   # 原来就有的别名不拦，新加的照查
        self.assertEqual(patch(alias), 409)
        self.assertEqual((brands("A")[self.brand]["visibility"], brands("A")[self.brand]["mine"]), ("public", False))
        m = self.req("A", "POST", "", json={"category_code": "zz_am_agent", "brand_id": bid, "model_no": "ZZ-AM-B1"})
        self.assertEqual(m.status_code, 201, m.text)
        self.assertEqual(self.req("A", "DELETE", f"/brands/{bid}").status_code, 409)   # 有型号了只能停用
        self.assertEqual(self.req("A", "PATCH", f"/brands/{bid}", json={"status": "disabled"}).status_code, 200)
        self.assertEqual(brands("A")[bid]["status"], "disabled")      # 停用了自己还看得到，能再启用
        tmp = mk("A", f"zz牌{uuid.uuid4().hex[:6]}").json()["id"]
        self.assertEqual(self.req("A", "DELETE", f"/brands/{tmp}").status_code, 200)
        self.assertEqual([r[0] for r in self.su.execute("SELECT DISTINCT agent_id FROM audit_log WHERE action LIKE 'model.brand_%%' AND target_id = ANY(%s)",
                                                        ([str(bid), str(tmp)],))], [self.A])   # 操作日志记在归属服务商名下
        self.assertTrue(self.q("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = (hashtext('newco.device_brand')::bigint & 4294967295)::oid")[0])   # 查重和写排队
        with mock.patch.dict(os.environ, {"AGENT_MODELS": "0"}):
            self.assertNotIn(bid, brands("A"))
            for raw, typ in (({"name": "x"}, "missing"), ({"name": "x", "code": None}, "string_type")):   # 关时 422 和之前逐字相同
                e = self.req("platform", "POST", "/brands", json=raw).json()["detail"]
                self.assertEqual([(x["type"], x["loc"]) for x in e], [(typ, ["body", "code"])])
            self.assertEqual(set(brands("A")[self.brand]), {"id", "code", "name", "aliases", "status", "locked", "model_count"})

    def test_public_writes_do_not_reach_the_actors_agent(self):
        """平台账号兼着 A 的授权：改公共品牌 / 型号的日志不带 A，A 的操作日志里看不到。"""
        self.user("both", [("platform_admin", {}), ("agent_admin", {"agent_id": self.A})])
        b = self.brand_of(None)
        calls = [("PATCH", f"/brands/{b}", {"name": f"zz{uuid.uuid4().hex[:6]}"}), ("DELETE", f"/brands/{b}", None), ("PATCH", f"/{self.models['pub']['m']}", {"note": "zz"})]
        for method, path, body in calls:
            self.assertEqual(self.req("both", method, path, **({"json": body} if body else {})).status_code, 200)
        rows = self.su.execute("SELECT l.agent_id, l.actor_agent_id FROM audit_log l JOIN users u ON u.id = l.actor_id WHERE u.login LIKE 'zz-am-both-%%' AND action LIKE 'model.%%'").fetchall()
        self.assertEqual(rows, [(None, None)] * 3)

    def test_import_finds_private_brand_with_a_public_namesake(self):
        from newco import api_admin_assets as AS
        pub, a, b = (self.brand_of(o) for o in (None, self.A, self.B))
        self.su.execute("UPDATE device_brand SET name = 'zz 同名' WHERE id = ANY(%s)", ([pub, a, b],))
        for k, bid in (("pub", pub), ("A", a), ("B", b)):
            self.su.execute("UPDATE device_model SET brand_id = %s WHERE id = %s", (bid, self.models[k]["m"]))
        no = {k: self.q("SELECT model_no FROM device_model WHERE id = %s", x["m"])[0] for k, x in self.models.items()}
        def look(n):
            errs, ok = AS._check_rows(self.su, [AS.ImportRow(category="zz_am_agent", brand="zz 同名", model=n, sn="ZZ-ns")])
            return ok[0][1] if ok else [e["field"] for e in errs]
        self.assertEqual([look(no[k]) for k in ("pub", "A", "B")], [self.models[k]["m"] for k in ("pub", "A", "B")])
        self.assertEqual(look("没有这个"), ["model"])
        self.su.execute("UPDATE device_model SET model_no = %s WHERE id = %s", (no["A"], self.models["B"]["m"]))
        self.assertEqual(look(no["A"]), ["brand"])                    # 两家的同名品牌下都有：分不清，让人填编码
        self.su.execute("UPDATE device_model SET model_no = %s WHERE id = %s", (no["A"], self.models["pub"]["m"]))
        self.assertEqual(look(no["A"]), self.models["pub"]["m"])      # 公共的也有：认公共的
        self.su.execute("UPDATE device_model SET model_no = model_no || '-b' WHERE id = %s", (self.models["B"]["m"],))
        self.su.execute("UPDATE device_brand SET status = 'disabled' WHERE id = %s", (pub,))
        self.assertEqual(look(no["A"]), self.models["A"]["m"])        # 公共的停用了：不挡启用的私有品牌
        self.su.execute("UPDATE device_brand SET status = 'active', name = 'zz 另名' WHERE id = %s", (pub,))
        code = self.q("UPDATE device_brand SET name = (SELECT code FROM device_brand WHERE id = %s) WHERE id = %s RETURNING name", pub, a)[0]
        self.su.execute("UPDATE device_model SET model_no = model_no || '-p' WHERE id = %s", (self.models["pub"]["m"],))
        row = AS.ImportRow(category="zz_am_agent", brand=code, model=no["A"], sn="ZZ-ns")
        self.assertEqual([e["field"] for e in AS._check_rows(self.su, [row])[0]], ["model"])   # 填的是公共品牌的编码：报错，不落到恰好叫这个名字的私有品牌

    def test_disabled_public_brand_looks_missing(self):
        b = self.brand_of(None)
        self.su.execute("UPDATE device_brand SET status = 'disabled' WHERE id = %s", (b,))
        m = self.req("A", "POST", "", json={"category_code": "zz_am_agent", "brand_id": self.brand, "model_no": "ZZ-AM-P0"}).json()["id"]
        def probe(x):
            new = {"category_code": "zz_am_agent", "brand_id": x, "model_no": "ZZ-AM-P"}
            rs = [self.req("A", "GET", "", params={"brand_id": x}), self.req("A", "POST", "", json=new), self.req("A", "PATCH", f"/{m}", json={"brand_id": x})]
            return [(r.status_code, r.json()["detail"]) for r in rs]
        self.assertEqual(probe(b), probe(999999999))
        self.assertEqual({s for s, _ in probe(b)}, {403})
        self.su.execute("UPDATE device_model SET brand_id = %s WHERE id = %s", (b, m))
        self.assertEqual(self.req("A", "GET", "", params={"brand_id": b}).json()["total"], 1)   # 已经有它的型号：照常筛

    def test_retired_model_with_idle_hardware_is_listed(self):
        """停产的公共型号：名下有闲置硬件的服务商筛停产时看得到，别家和不筛时看不到。开关关着也一样。"""
        m = self.models["pub"]["m"]
        self.su.execute("UPDATE device_model SET status = 'retired' WHERE id = %s", (m,))
        a = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", m, f"ZZ-{uuid.uuid4().hex[:8]}")[0]
        self.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (self.A, a))
        see = lambda who, **kw: m in [x["id"] for x in self.req(who, "GET", "", params={"category": "zz_am_agent", **kw}).json()["items"]]   # noqa: E731
        for on in "10":
            with mock.patch.dict(os.environ, {"AGENT_MODELS": on}):
                self.assertEqual([see("A", status="active,retired"), see("A"), see("B", status="active,retired")], [True, False, False])

    def test_own_brand_lock_is_shown(self):
        a = self.brand_of(self.A)
        m = self.req("A", "POST", "", json={"category_code": "zz_am_agent", "brand_id": a, "model_no": "ZZ-AM-LK"}).json()["id"]
        self.assertEqual(self.req("A", "PATCH", f"/{m}", json={"brand_id": self.brand}).status_code, 200)
        x = next(x for x in self.req("A", "GET", "/brands").json()["items"] if x["id"] == a)
        self.assertEqual((x["locked"], self.req("A", "DELETE", f"/brands/{a}").status_code), (True, 409))

    def test_model_owner_fields_and_filter(self):
        ids = {k: x["m"] for k, x in self.models.items()}
        get = lambda who, **kw: {i["id"]: i for i in self.req(who, "GET", "", params={"category": "zz_am_agent", **kw}).json()["items"]}   # noqa: E731
        self.assertEqual([set(get("A", **kw)) for kw in ({}, {"visibility": "public"}, {"visibility": "private"})],
                         [{ids["pub"], ids["A"]}, {ids["pub"]}, {ids["A"]}])
        self.assertEqual(set(get("platform", visibility="private")), {ids["A"], ids["B"]})
        f = lambda x: (x["visibility"], x["mine"], x["owner_name"], x["owner_id"])   # noqa: E731
        self.assertEqual([f(get(w)[ids["A"]]) for w in ("A", "platform")], [("private", True, None, self.A), ("private", False, "zz 写型号", self.A)])
        self.assertEqual(f(get("A")[ids["pub"]]), ("public", False, None, None))
        self.assertEqual(f(self.req("A", "GET", f"/{ids['A']}").json()["model"]), ("private", True, None, self.A))
        self.assertEqual(self.req("A", "GET", "", params={"visibility": "x"}).status_code, 400)
        with mock.patch.dict(os.environ, {"AGENT_MODELS": "0"}):
            got = get("A", visibility="private")                      # 关时不认这个筛选、不带新字段，同之前
            self.assertEqual((set(got), "mine" in got[ids["A"]]), ({ids["pub"], ids["A"]}, False))

    def test_switch_off_and_readonly(self):
        mine = self.writes(self.models["A"]) + self.free_writes()
        with mock.patch.dict(os.environ, {"AGENT_MODELS": "0"}):
            self.check("A", mine, 403)
            r = self.req("A", "POST", "", json=mine[-1][2]).json()
            self.assertEqual((r["code"], r["detail"]), ("forbidden", "no write access to models"))   # 和合并前同一句
            self.check("platform", mine)
            self.assertNotIn("models_own", authz.from_rows({"id": 1, "login": "x", "display_name": "", "tenant_id": None}, []).admin_me()["caps"])
        for who, scope in (("ro_plat", ("platform_admin", {})), ("ro_agent", ("agent_admin", {"agent_id": self.A}))):   # 演示只读账号：平台、服务商都写不了
            login = self.user(who, [scope])
            with mock.patch.object(authz, "READONLY_LOGINS", frozenset({login})):
                self.check(who, mine, 403)

    def test_create_to_publish(self):
        no = f"ZZ-AM-F-{uuid.uuid4().hex[:6]}"
        body = {"category_code": "zz_am_agent", "brand_id": self.brand, "model_no": no}
        r = self.req("A", "POST", "", json=body)
        self.assertEqual((r.status_code, r.json()["status"], r.json()["hint"]), (201, "draft", None), r.text)
        m = r.json()["id"]
        self.assertEqual(self.q("SELECT owner_agent_id, visibility FROM device_model WHERE id = %s", m), (self.A, "private"))
        self.assertEqual(self.q("SELECT owner_agent_id FROM model_spec WHERE model_id = %s", m)[0], self.A)
        v = self.req("A", "POST", f"/{m}/variants", json={"code": "default"}).json()["id"]
        p = self.req("A", "POST", f"/{m}/profiles", json={"variant_id": v, "content": CONTENT}).json()["id"]
        d = self.req("A", "GET", f"/{m}").json()   # 自己的草稿看得到
        self.assertEqual((d["model"]["profile_count"], d["model"]["variant_count"], [x["id"] for x in d["profiles"]], len(d["specs"])), (1, 1, [p], 1))
        lst = lambda who, **kw: [i["id"] for i in self.req(who, "GET", "", params={"q": no, **kw}).json()["items"]]   # noqa: E731
        self.assertEqual((lst("A"), lst("A", status="draft"), lst("A", status="active"), lst("B"), lst("platform")), ([m], [m], [], [], [m]))
        self.assertEqual((self.req("B", "GET", f"/{m}").status_code, self.req("B", "GET", f"/{m}/specs").status_code), (403, 403))
        self.assertEqual(self.req("A", "POST", f"/profiles/{p}/publish", json={"confirm": True}).status_code, 200)
        self.assertEqual((lst("A", status="active"), lst("B")), ([m], []))
        self.assertEqual(self.req("A", "PATCH", f"/{m}", json={"status": "retired"}).status_code, 200)
        self.assertEqual((lst("A"), self.req("A", "GET", f"/{m}").status_code), ([m], 200))   # 停用了自己还看得到
        # 转公共后（P2-09b）归属只是署名：原服务商不能再改
        self.su.execute("UPDATE device_model SET visibility = 'public' WHERE id = %s", (m,))
        self.assertEqual(self.req("A", "PATCH", f"/{m}", json={"note": "x"}).status_code, 403)

    def test_same_number(self):
        no = f"ZZ-AM-D-{uuid.uuid4().hex[:6]}"
        body = {"category_code": "zz_am_agent", "brand_id": self.brand, "model_no": no}
        b = self.req("B", "POST", "", json=body).json()
        self.assertEqual(b["hint"], None)
        self.su.execute("UPDATE device_model SET status = 'active' WHERE id = %s", (b["id"],))   # 启用的也不透露
        r = self.req("A", "POST", "", json=body)                       # 别家有同号的：照建，不透露
        self.assertEqual((r.status_code, r.json()["hint"]), (201, None))
        r = self.req("A", "POST", "", json={**body, "model_no": no.lower()})   # 自己重复
        self.assertEqual((r.status_code, no in r.json()["detail"]), (409, True))
        r = self.req("platform", "POST", "", json=body)
        self.assertEqual((r.status_code, "hint" in r.json()), (201, False), r.text)
        self.su.execute("UPDATE device_model SET status = 'active' WHERE id = %s", (r.json()["id"],))
        self.user("C", [("agent_admin", {"agent_id": self.q("INSERT INTO agent (code, name) VALUES (%s, 'zz') RETURNING id", f"zz-am-{uuid.uuid4().hex[:6]}")[0]})])
        r = self.req("C", "POST", "", json=body)                       # 公共库已有：提醒，不拦
        self.assertEqual((r.status_code, no in (r.json()["hint"] or "")), (201, True), r.text)

    def test_hint_only_shows_visible_public_models(self):
        """平台的草稿型号、停用的规格不提示（服务商本来看不见）；启用的型号、规格才提示。"""
        for status, spec_status, hint_m, hint_s in (("draft", "active", False, False), ("active", "retired", True, False), ("active", "active", True, True)):
            x = self.make(None)
            self.su.execute("UPDATE device_model SET status = %s WHERE id = %s", (status, x["m"]))
            self.su.execute("UPDATE model_spec SET status = %s WHERE id = %s", (spec_status, x["s"]))
            for tbl, i, want in (("device_model", x["m"], hint_m), ("model_spec", x["s"], hint_s)):
                no = self.q(f"SELECT model_no FROM {tbl} WHERE id = %s", i)[0]
                r = self.req("A", "POST", "", json={"category_code": "zz_am_agent", "brand_id": self.brand, "model_no": no})
                self.assertEqual((r.status_code, bool(r.json()["hint"])), (201, want), (status, spec_status, tbl, r.text))

    def test_switch_off_again_hides_drafts(self):
        """开着时建的草稿，开关关掉后读写都和没做这个功能时一样：草稿看不见，启用的照看，计数也不算。"""
        m = self.req("A", "POST", "", json={"category_code": "zz_am_agent", "brand_id": self.brand, "model_no": f"ZZ-AM-O-{uuid.uuid4().hex[:6]}"}).json()["id"]
        count = lambda: next(c["model_count"] for c in self.req("A", "GET", "/categories").json()["items"] if c["code"] == "zz_am_agent")   # noqa: E731
        ids = lambda: {i["id"] for i in self.req("A", "GET", "", params={"category": "zz_am_agent"}).json()["items"]}   # noqa: E731
        self.assertEqual((count(), ids()), (3, {self.models["pub"]["m"], self.models["A"]["m"], m}))
        with mock.patch.dict(os.environ, {"AGENT_MODELS": "0"}):
            self.assertEqual([self.req("A", "GET", f"/{m}{p}").status_code for p in ("", "/specs")], [403, 403])
            self.assertEqual((count(), ids()), (2, {self.models["pub"]["m"], self.models["A"]["m"]}))
            d = self.req("A", "GET", f"/{self.models['A']['m']}").json()
            self.assertEqual([p["status"] for p in d["profiles"]], ["published"])

    def test_audit_stays_with_the_owner(self):
        """管 A、B 两家的账号和平台改 B 的型号：操作日志只有 B（和平台）看得到，A 看不到；平台改公共型号，两家都看不到。"""
        self.user("two", [("agent_admin", {"agent_id": a}) for a in (self.A, self.B)])
        since = self.q("SELECT coalesce(max(id), 0) FROM audit_log")[0]
        for x, whos in ((self.models["B"], ("two", "platform")), (self.models["pub"], ("platform",))):
            for who in whos:
                for method, path, body, ok in self.writes({**x, "draft": self.make(self.B if x is self.models["B"] else None)["draft"],
                                                           "pub": self.make(self.B if x is self.models["B"] else None)["pub"]}):
                    r = self.req(who, method, path, json=body)
                    self.assertEqual(r.status_code, ok, r.text)
        rows = self.su.execute("SELECT action, agent_id FROM audit_log WHERE id > %s AND action LIKE 'model.%%'", (since,)).fetchall()
        self.assertEqual({a for a, _ in rows}, {"model.update", "model.variant_create", "model.variant_update", "model.profile_create", "model.profile_publish",
                                                "model.profile_retire", "model.spec_create", "model.spec_update"})
        self.assertEqual((sum(o == self.B for _, o in rows), sum(o is None for _, o in rows)), (17, 9))   # 9 个写接口各一条；第二遍改规格排序没变化，不记

        def seen(who):
            from fastapi.testclient import TestClient
            cl = TestClient(api.app)
            cl.cookies.set(self.auth.COOKIE, self.tok[who])
            r = cl.get("/api/admin/audit", params={"page_size": 100})
            self.assertEqual(r.status_code, 200, r.text)
            return sum(x["action"].startswith("model.") for x in r.json()["items"])
        self.assertEqual((seen("A"), seen("B")), (0, 17))
        m = self.req("A", "POST", "", json={"category_code": "zz_am_agent", "brand_id": self.brand, "model_no": f"ZZ-AM-U-{uuid.uuid4().hex[:6]}"}).json()["id"]
        self.assertEqual(self.q("SELECT agent_id, (detail->>'owner_agent_id')::bigint FROM audit_log WHERE action = 'model.create' AND target_id = %s", str(m)),
                         (self.A, self.A))

    def test_own_retired_spec_counts_and_lock(self):
        self.su.execute("UPDATE model_spec SET status = 'retired' WHERE id = %s", (self.models["A"]["s"],))
        self.assertIn(self.models["A"]["s"], [x["id"] for x in self.req("A", "GET", f"/{self.models['A']['m']}/specs").json()["items"]])
        b = self.q("INSERT INTO device_brand (code, name) VALUES (%s, 'zz 锁') RETURNING id", f"zz-am-{uuid.uuid4().hex[:6]}")[0]
        mk = lambda who: self.req(who, "POST", "", json={"category_code": "zz_am_agent", "brand_id": b, "model_no": f"ZZ-AM-K-{uuid.uuid4().hex[:6]}"})   # noqa: E731
        look = lambda who: next((x["locked"], x["model_count"]) for x in self.req(who, "GET", "/brands").json()["items"] if x["id"] == b)   # noqa: E731
        self.assertEqual(mk("B").status_code, 201)
        self.assertEqual((look("A"), look("B"), look("platform")), ((False, 0), (True, 1), (True, 1)))   # A 看不出别家用了这个品牌；草稿计入自己的数

    def test_unstorable_values_are_422(self):
        """空字符、孤立代理项、NaN、无穷大：型号 / 用法 / 点表 / 规格的写接口都是 422，不是 500；没权限的先 403。"""
        x = self.models["A"]
        m, no = f"/{x['m']}", f"ZZ-AM-Q-{uuid.uuid4().hex[:6]}"
        new = '{"category_code":"zz_am_agent","brand_id":%d,"model_no":"%s",%%s}' % (self.brand, no)
        calls = lambda v: [("POST", "", new % f'"rated":{{"a":{v}}}'), ("PATCH", m, f'{{"rated":{{"a":{v}}}}}'),   # noqa: E731
                           ("POST", m + "/profiles", f'{{"variant_id":{x["v"]},"content":{{"manual":{v}}}}}'),
                           ("POST", m + "/specs", f'{{"suffix":"Q","rated":{{"a":{v}}}}}'), ("PATCH", f"{m}/specs/{x['s']}", f'{{"rated":{{"a":{v}}}}}'),
                           ("POST", m + "/specs/batch", f'{{"items":[{{"suffix":"Q","rated":{{"a":{v}}}}}]}}')]
        strs = lambda v: [("POST", "", new % f'"note":{v}'), ("PATCH", m, f'{{"note":{v}}}'), ("POST", m + "/variants", f'{{"code":"q","name":{v}}}'),   # noqa: E731
                          ("PATCH", f"{m}/variants/{x['v']}", f'{{"name":{v}}}'), ("PATCH", f"{m}/specs/{x['s']}", f'{{"suffix":{v}}}')]
        nul, half = '"a\\u0000b"', '"\\ud83d"'
        for v in (nul, half, "NaN", "-Infinity", "1e999", '["x",{"y":[%s]}]' % nul, '{%s:1}' % nul):
            for method, path, body in calls(v) + (strs(v) if v in (nul, half) else []):
                with self.subTest(v=v, call=(method, path)):
                    r = self.req("A", method, path, content=body, headers={"content-type": "application/json"})
                    self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.req("B", "PATCH", m, json={"note": "a\x00"}).status_code, 403)
        for raw in ('{"\\ud83d":1}', '{"sort":NaN}'):   # 字段名本身残缺、数字字段给 NaN：框架的校验错误也编得出来
            r = self.req("A", "PATCH", f"{m}/specs/{x['s']}", content=raw, headers={"content-type": "application/json"})
            self.assertEqual((r.status_code, r.json()["code"]), (422, "validation_failed"))
        r = self.req("A", "POST", m + "/profiles", json={"variant_id": x["v"], "content": {**CONTENT, "manual": "写着 \\u0000 这几个字"}})
        self.assertEqual(r.status_code, 201, r.text)

    def test_asset_import_does_not_guess_the_owner(self):
        from newco import api_admin_assets as AS
        rows = lambda no: [AS.ImportRow(category="zz_am_agent", brand="generic", model=no, sn=f"ZZ-{uuid.uuid4().hex[:8]}")]   # noqa: E731
        no = lambda k: self.q("SELECT model_no FROM device_model WHERE id = %s", self.models[k]["m"])[0]   # noqa: E731
        self.assertEqual(AS._check_rows(self.su, rows(no("A")))[1][0][1], self.models["A"]["m"])   # 只有一家有：认得出
        self.su.execute("UPDATE device_model SET model_no = %s WHERE id = %s", (no("A"), self.models["B"]["m"]))
        errs, ok = AS._check_rows(self.su, rows(no("A")))
        self.assertEqual(([e["field"] for e in errs], ok), (["model"], []))
        self.su.execute("UPDATE device_model SET model_no = %s WHERE id = %s", (no("A"), self.models["pub"]["m"]))
        self.assertEqual(AS._check_rows(self.su, rows(no("A")))[1][0][1], self.models["pub"]["m"])   # 公共的有：认公共的
        # 公不公共看 visibility：服务商的型号转成公共的、归属还留着，也按公共的认
        self.su.execute("UPDATE device_model SET model_no = model_no || '-x' WHERE id = %s", (self.models["pub"]["m"],))
        self.su.execute("UPDATE device_model SET visibility = 'public' WHERE id = %s", (self.models["B"]["m"],))
        self.assertEqual(AS._check_rows(self.su, rows(no("A")))[1][0][1], self.models["B"]["m"])
        # 填的是编码就直接认这个品牌，别的公共品牌拿它当别名也不抢
        code = f"zz-am-{uuid.uuid4().hex[:6]}"
        self.su.execute("INSERT INTO device_brand (code, name, aliases) VALUES (%s, 'zz 抢', %s)", (code + "-2", [code]))
        b = self.q("INSERT INTO device_brand (code, name, owner_agent_id) VALUES (%s, 'zz 私', %s) RETURNING id", code, self.A)[0]
        self.su.execute("UPDATE device_model SET brand_id = %s WHERE id = %s", (b, self.models["A"]["m"]))
        row = AS.ImportRow(category="zz_am_agent", brand=code, model=no("A"), sn="ZZ-code")
        self.assertEqual(AS._check_rows(self.su, [row])[1][0][1], self.models["A"]["m"])

    def test_category_and_brand_limits(self):
        new = lambda **kw: {"category_code": "zz_am_agent", "brand_id": self.brand, "model_no": f"ZZ-AM-L-{uuid.uuid4().hex[:6]}", **kw}   # noqa: E731
        bA, bB = (self.q("INSERT INTO device_brand (code, name, owner_agent_id) VALUES (%s, 'zz', %s) RETURNING id", f"zz-am-{uuid.uuid4().hex[:6]}", o)[0]
                  for o in (self.A, self.B))
        st = lambda who, **kw: self.req(who, "POST", "", json=new(**kw)).status_code   # noqa: E731
        self.assertEqual([st("A", category_code="zz_am_plat"), st("A", brand_id=bA), st("A", brand_id=bB), st("A", brand_id=999999999)], [403, 201, 403, 403])
        self.assertEqual(st("platform", brand_id=bA), 403)             # 公共型号不能挂在私有品牌下
        m = self.req("A", "POST", "", json=new()).json()["id"]
        pat = lambda who, **kw: self.req(who, "PATCH", f"/{m}", json=kw).status_code   # noqa: E731
        self.assertEqual([pat("A", category_code="zz_am_plat"), pat("A", brand_id=bB), pat("A", brand_id=bA)], [403, 403, 200])
        self.assertEqual(pat("platform", brand_id=bB), 403)            # 平台替 A 改，也不能挂到 B 的品牌
        self.user("two", [("agent_admin", {"agent_id": a}) for a in (self.A, self.B)])
        self.assertEqual((st("two"), self.req("two", "PATCH", f"/{m}", json={"note": "x"}).status_code), (409, 200))   # 管两家：新建判断不了归谁，改已有的可以


if __name__ == "__main__":
    unittest.main()
