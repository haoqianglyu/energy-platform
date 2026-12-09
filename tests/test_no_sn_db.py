"""P1-09 去 SN（后端）库测试：登记网关免资产 + 平台编号、配入直选型号、移回自动建台账、项目设备列表带原硬件、编号归一化搜索。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_no_sn_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。自己建站（只借演示站的租户和组织节点），网关和台账都挂在自己的站上，
结束时按记下的站 / 网关 / 台账删干净。接口一律用 newco_api 账号走真实请求。被拒的请求用 rejected() 对照请求前后的库快照。
每条用例的说明里写了它钉的是哪一行：删掉那个改动，这条就红。
"""
import os
import secrets
import unittest
import uuid
from datetime import timedelta
from unittest import mock

from newco import api  # noqa: F401  先加载 api（各接口模块由它挂载）
from newco import api_admin_gateways as AG
from newco import codes, registry

DSN = os.environ.get("TEST_DB_DSN")
INGEST_DSN = os.environ.get("TEST_INGEST_DSN") or DSN
SEED_STATION = "st-demo-01"
CUSTOMER_SIDE = ("demo-admin", "east", "demo-operator", "viewer")       # 租户管理员、管理员、运维员、巡查员


def tail(fixed: str = "") -> str:
    """6 位尾号：fixed 开头，其余随机（字母表内）。"""
    return fixed + "".join(secrets.choice(codes.ALPHABET) for _ in range(6 - len(fixed)))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class NoSnDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.auth = auth
        cls.env = mock.patch.dict(os.environ, {"PROJECT_DEVICE_CONFIG": "1", "CONFIG_PUSH": "1"})
        cls.env.start()
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.stations, cls.gateways, cls.assets, cls.models, cls.tokens = [], [], [], [], {}
        cls.addClassCleanup(cls._finish)
        q = lambda sql, *a: cls.su.execute(sql, a).fetchone()   # noqa: E731
        cls.q = staticmethod(q)
        for login in ("platform-admin", "agent_demo", *CUSTOMER_SIDE):
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        with cls.pool.connection() as c:
            registry.import_models(c, registry.load_templates())
        cls.mid = q("SELECT m.id FROM device_model m JOIN model_variant v ON v.model_id = m.id WHERE v.source_template = 'dtsu666'")[0]
        cls.su.execute("UPDATE model_profile SET status = 'published', published_at = now() WHERE model_id = %s AND status = 'draft'", (cls.mid,))
        cls.agent_a = q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                        "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        cls.tag = uuid.uuid4().hex[:6]
        cls.agent_b = q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-ns-{cls.tag}", f"测试代理乙 {cls.tag}")[0]
        cls.tenant, cls.ou = q("SELECT tenant_id, org_unit_id FROM station WHERE code = %s", SEED_STATION)
        cls.sid = cls.new_station(cls.agent_a)
        brand = q("SELECT id FROM device_brand WHERE code = 'unregistered'")[0]
        cls.gw_model = q("INSERT INTO device_model (category_code, brand_id, model_no, status) VALUES ('edge_gateway', %s, %s, 'active') "
                         "RETURNING id", brand, f"zz-ns-gw-{cls.tag}")[0]
        cls.models.append(cls.gw_model)

    @classmethod
    def new_station(cls, agent):
        sid = cls.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                    cls.tenant, cls.ou, f"zz-ns-{uuid.uuid4().hex[:8]}", "测试站·去 SN", agent)[0]
        cls.stations.append(sid)
        return sid

    @classmethod
    def _finish(cls):
        try:
            cls.clean()
        finally:
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
            cls.env.stop()
            api.pool = cls._orig
            cls.pool.close()
            cls.su.close()

    @classmethod
    def clean(cls):
        """只删自己建的：站下的设备 / 测点 / 网关 / 总线、记下的和挂在这些站上的台账、自己建的型号。台账和网关互相引用、履历只追加，
        这几张表在一个事务里临时关掉触发器（含外键）再删。操作日志没有外键，留着。"""
        su, sids = cls.su, cls.stations
        gws = sorted({*cls.gateways, *(r[0] for r in su.execute("SELECT id FROM gateway WHERE station_id = ANY(%s)", (sids,)).fetchall())})
        assets = sorted({*cls.assets, *(r[0] for r in su.execute(
            "SELECT asset_id FROM device_asset_event WHERE station_id = ANY(%s) UNION SELECT id FROM device_asset WHERE station_id = ANY(%s) "
            "UNION SELECT id FROM device_asset WHERE gateway_id = ANY(%s)", (sids, sids, gws)).fetchall())})
        dv = "(SELECT id FROM device WHERE station_id = ANY(%s))"
        su.execute(f"DELETE FROM telemetry WHERE point_id IN (SELECT id FROM point WHERE device_id IN {dv})", (sids,))
        su.execute("DELETE FROM ingest_batch WHERE gateway_id = ANY(%s)", (gws,))
        su.execute("DELETE FROM ingest_reject WHERE gateway_id = ANY(%s)", (gws,))
        su.execute("DELETE FROM alarm WHERE station_id = ANY(%s)", (sids,))
        with su.transaction():
            su.execute("SET LOCAL session_replication_role = replica")
            su.execute("DELETE FROM device_asset_event WHERE asset_id = ANY(%s)", (assets,))
            su.execute("UPDATE device SET asset_id = NULL, bus_id = NULL WHERE station_id = ANY(%s)", (sids,))
            su.execute("UPDATE gateway SET asset_id = NULL WHERE id = ANY(%s)", (gws,))
            su.execute("DELETE FROM device_asset WHERE id = ANY(%s)", (assets,))
            su.execute("DELETE FROM gateway_config WHERE gateway_id = ANY(%s)", (gws,))
        su.execute(f"DELETE FROM point WHERE device_id IN {dv}", (sids,))
        su.execute("DELETE FROM device WHERE station_id = ANY(%s)", (sids,))
        su.execute("DELETE FROM gateway_bus WHERE gateway_id = ANY(%s)", (gws,))
        su.execute("DELETE FROM gateway_credential WHERE gateway_id = ANY(%s)", (gws,))
        su.execute("DELETE FROM gateway WHERE id = ANY(%s)", (gws,))
        su.execute("DELETE FROM station WHERE id = ANY(%s)", (sids,))
        su.execute("DELETE FROM device_model WHERE id = ANY(%s)", (cls.models,))
        su.execute("DELETE FROM agent WHERE id = %s", (cls.agent_b,))

    # ---------- 请求和造数 ----------
    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def snap(self):
        rows = lambda sql, *a: self.su.execute(sql, a).fetchall()   # noqa: E731
        return (rows("SELECT id, asset_id, status FROM gateway WHERE station_id = ANY(%s) ORDER BY id", self.stations),
                rows("SELECT id, status, station_id, device_id, gateway_id, agent_id FROM device_asset ORDER BY id"),
                rows("SELECT count(*), max(id) FROM device_asset_event"),
                rows("SELECT count(*), max(id) FROM audit_log"),
                rows("SELECT id, status, asset_id FROM device WHERE station_id = ANY(%s) ORDER BY id", self.stations))

    def rejected(self, call, status, code=None, has=None):
        before = self.snap()
        r = call()
        self.assertEqual(r.status_code, status, r.text)
        if code:
            self.assertEqual(r.json().get("code"), code, r.text)
        self.assertEqual(self.snap(), before, "被拒的请求不能改库")
        if has:
            self.assertIn(has, str(r.json()["detail"]))
        return r

    def register(self, who="platform-admin", sid=None, **kw):
        return self.req(who, "POST", "/api/admin/gateways", json={"station_id": sid or self.sid, "name": "测试网关", **kw})

    def registered(self, **kw):
        r = self.register(**kw)
        self.assertEqual(r.status_code, 201, r.text)
        self.gateways.append(r.json()["id"])
        return r.json()

    def gw_sql(self, gid=None, sid=None, config_source="db"):
        """直接在库里建一台网关（不走登记接口），返回编号。"""
        gid = gid or f"zz-ns-{uuid.uuid4().hex[:6]}"
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source) VALUES (%s, %s, %s, '测试网关', 'pending', %s)",
                        (gid, self.tenant, sid or self.sid, config_source))
        self.gateways.append(gid)
        return gid

    def bus(self, gid):
        code = f"b{uuid.uuid4().hex[:5]}"
        r = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/buses",
                     json={"code": code, "driver": "modbus_rtu", "params": {"link": "tcp", "host": "sim", "port": 5021}})
        self.assertEqual(r.status_code, 201, r.text)
        return code

    def assign(self, who="platform-admin", sid=None, status=201, **kw):
        body = {"code": f"n{uuid.uuid4().hex[:6]}", "name": "测试电表", **kw}
        r = self.req(who, "POST", f"/api/admin/projects/{sid or self.sid}/config-devices", json=body)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def rows(self, who="platform-admin", sid=None, **params):
        r = self.req(who, "GET", f"/api/admin/projects/{sid or self.sid}/config-devices", params={"page_size": 100, **params})
        self.assertEqual(r.status_code, 200, r.text)
        return {x["id"]: x for x in r.json()["items"]}

    def asset(self, aid):
        return self.q("SELECT asset_code, sn, sn_source, ownership, status, agent_id, station_id, device_id, gateway_id, model_id "
                      "FROM device_asset WHERE id = %s", aid)

    def events(self, aid):
        return self.su.execute("SELECT action, from_status, to_status, detail FROM device_asset_event WHERE asset_id = %s ORDER BY id",
                               (aid,)).fetchall()

    def audit(self, action, target):
        return self.q("SELECT detail FROM audit_log WHERE action = %s AND target_id = %s ORDER BY id DESC LIMIT 1", action, str(target))[0]

    # ================= 登记网关 =================
    def test_register_generates_platform_code(self):
        """不给 asset_id：平台生成 kd-gw-6 位编号；同事务建好台账记录，资产编码 = 编号大写（不是触发器另生成的）、SN 同、平台供货、
        已安装、绑定到该网关和项目、代理商 = 项目代理商；gateway.asset_id 指过去；履历 register；审计 asset_source = new。
        响应带 display_code（大写）。不给 model_id 记在「未登记网关」占位型号下，给了就用它。
        钉的是 _new_gateway 的整段（去掉它就回到「asset_id 必填」，422）和 INSERT 里显式写的 asset_code。"""
        g = self.registered()
        gid = g["id"]
        self.assertRegex(gid, r"^kd-gw-[0-9a-hjkmnp-tv-z]{6}$")
        self.assertEqual((g["display_code"], g["lifecycle"], g["config_source"], g["asset"]["asset_code"]), (gid.upper(), "pending", "yaml", gid.upper()))
        aid = self.q("SELECT asset_id FROM gateway WHERE id = %s", gid)[0]
        self.assertEqual(g["asset"]["id"], aid)
        a = self.asset(aid)
        self.assertEqual(a[:9], (gid.upper(), gid.upper(), "platform", "platform", "installed", self.agent_a, self.sid, None, gid))
        self.assertEqual(self.q("SELECT model_no, status, category_code FROM device_model WHERE id = %s", a[9]), ("未登记网关", "draft", "edge_gateway"))
        self.assertEqual(self.events(aid), [("register", None, "installed", {"gateway_id": gid, "via": "gateway.register"})])
        self.assertEqual(self.audit("gateway.register", gid),
                         {"asset_id": aid, "name": "测试网关", "config_source": "yaml", "asset_source": "new", "model_id": a[9]})
        # 给了型号；配置来源 db
        g2 = self.registered(model_id=self.gw_model, config_source="db")
        self.assertEqual((self.asset(g2["asset"]["id"])[9], g2["config_source"]), (self.gw_model, "db"))
        # 详情里同样有 display_code
        self.assertEqual(self.req("platform-admin", "GET", f"/api/admin/gateways/{gid}").json()["display_code"], gid.upper())

    def test_register_validation(self):
        """asset_id 和 model_id 同时给、型号不是网关类别、型号未启用 → 422，库不变；CONFIG_PUSH=0 选 db → 409 not_enabled。"""
        self.rejected(lambda: self.register(asset_id=1, model_id=self.gw_model), 422, "validation_failed")
        self.rejected(lambda: self.register(model_id=self.mid), 422, "validation_failed", "不是网关类别")
        draft = self.q("SELECT id FROM device_model WHERE category_code = 'edge_gateway' AND status = 'draft' LIMIT 1")[0]
        self.rejected(lambda: self.register(model_id=draft), 422, "validation_failed", "未启用")
        self.rejected(lambda: self.register(model_id=2 ** 40), 422, "validation_failed")
        with mock.patch.dict(os.environ, {"CONFIG_PUSH": "0"}):
            self.rejected(lambda: self.register(config_source="db"), 409, "not_enabled")
        self.rejected(lambda: self.register(sid=2 ** 40), 404, "not_found")

    def test_register_collision_retry(self):
        """撞号：生成的号已经是某台网关的编号、或已经是某条台账的资产编码（大写）→ 换号。两条路都钉：
        1. 预查（_id_taken 查两边）：前两个号各撞一边，第三个成功，只生成了 3 次，撞的那两个号没留下任何行，也没走到插入台账那一步。
        2. 预查放过（模拟查完到插入之间被别人用了）：插入时按约束名（gateway_pkey / device_asset_asset_code_key）认出撞号，
           savepoint 回滚后换号重试，同样第三个成功、没留下半截网关行。去掉 savepoint 的话第一次撞号就把整个事务弄坏。
        3. 连续 5 次都撞 → 409 already_exists，库不变。
        4. 别的唯一冲突（不是编号）不重试，原样报 409（带约束名）。"""
        taken_gw = self.gw_sql("kd-gw-" + tail())
        other = "kd-gw-" + tail()
        cid = self.q("INSERT INTO device_asset (asset_code, model_id, sn, sn_source) VALUES (%s, %s, %s, 'vendor') RETURNING id",
                     other.upper(), self.gw_model, f"zz-ns-{uuid.uuid4().hex[:8]}")[0]
        self.assets.append(cid)
        for name, patch_taken in (("预查", None), ("插入时撞", mock.patch.object(AG, "_id_taken", return_value=False))):
            with self.subTest(name):
                fresh = "kd-gw-" + tail()
                seq = lambda: self.q("SELECT last_value FROM device_asset_id_seq")[0]   # noqa: E731
                before = seq()
                gen = mock.patch.object(codes, "new_gateway_id", side_effect=[taken_gw, other, fresh])
                with gen as m, (patch_taken or mock.patch.object(AG, "ID_TRIES", AG.ID_TRIES)):
                    g = self.registered()
                self.assertEqual((g["id"], m.call_count), (fresh, 3))
                # 预查拦住的号不会走到插入台账（序列只前进 1）；插入时才撞的那次资产编码冲突多用掉一个序列值
                self.assertEqual(seq() - before, 1 if patch_taken is None else 2)
                self.assertEqual(self.q("SELECT count(*) FROM gateway WHERE id = ANY(%s)", [taken_gw, other])[0], 1)   # 只有原来那台
                self.assertEqual(self.q("SELECT count(*) FROM device_asset WHERE asset_code = ANY(%s)", [taken_gw.upper(), other.upper()])[0], 1)
        with self.subTest("连续撞号"), mock.patch.object(codes, "new_gateway_id", return_value=taken_gw) as m:
            self.rejected(lambda: self.register(), 409, "already_exists", "撞号")
            self.assertEqual(m.call_count, AG.ID_TRIES)
        with self.subTest("连续撞号（插入时）"), mock.patch.object(codes, "new_gateway_id", return_value=taken_gw) as m, \
                mock.patch.object(AG, "_id_taken", return_value=False):
            self.rejected(lambda: self.register(), 409, "already_exists", "撞号")
            self.assertEqual(m.call_count, AG.ID_TRIES)
        with self.subTest("别的唯一冲突"):
            fresh = "kd-gw-" + tail()
            sid2 = self.q("INSERT INTO device_asset (model_id, sn, sn_source) VALUES (%s, %s, 'vendor') RETURNING id", self.gw_model, fresh.upper())[0]
            self.assets.append(sid2)                                               # 同型号已有一台 SN 恰好是这个号的硬件（不是资产编码）
            with mock.patch.object(codes, "new_gateway_id", side_effect=[fresh, "kd-gw-" + tail()]) as m:
                detail = self.rejected(lambda: self.register(model_id=self.gw_model), 409, "already_exists", "device_asset_model_id_sn_key").json()["detail"]
                self.assertIn(f"同型号已有一台铭牌序列号是 {fresh.upper()} 的硬件", detail)   # 按真实原因说，不说「已绑定别的网关」
                self.assertNotIn("网关", detail.split("（")[0])
                self.assertEqual(m.call_count, 1)

    def test_register_with_asset(self):
        """可选 asset_id 路径（在库存货）：网关编号 = 这台资产的资产编码小写，display_code = 资产编码；资产改为已安装、绑定到该网关。
        编号已被别的网关占了 → 409 already_exists，库不变。钉的是 gid = a[4].lower() 和它前面的占用检查。"""
        a1 = self.q("INSERT INTO device_asset (model_id, sn, sn_source) VALUES (%s, %s, 'vendor') RETURNING id, asset_code",
                    self.gw_model, f"zz-ns-{uuid.uuid4().hex[:8]}")
        self.assets.append(a1[0])
        self.assertRegex(a1[1], r"^KD-GW-[0-9A-HJKMNP-TV-Z]{6}$")
        g = self.registered(asset_id=a1[0])
        self.assertEqual((g["id"], g["display_code"], g["asset"]["id"]), (a1[1].lower(), a1[1], a1[0]))
        self.assertEqual(self.asset(a1[0])[4:9], ("installed", self.agent_a, self.sid, None, g["id"]))
        self.assertEqual(self.audit("gateway.register", g["id"])["asset_source"], "asset")
        a2 = self.q("INSERT INTO device_asset (model_id, sn, sn_source) VALUES (%s, %s, 'vendor') RETURNING id, asset_code",
                    self.gw_model, f"zz-ns-{uuid.uuid4().hex[:8]}")
        self.assets.append(a2[0])
        self.gw_sql(a2[1].lower())
        self.rejected(lambda: self.register(asset_id=a2[0]), 409, "already_exists", "已被占用")

    def test_register_permissions(self):
        """登记网关只给平台管理员：代理商管理员和客户侧四个角色 403，未登录 401，库不变。钉的是 _platform。"""
        self.rejected(lambda: self.register(None), 401)
        for who in ("agent_demo", *CUSTOMER_SIDE):
            with self.subTest(who=who):
                self.rejected(lambda who=who: self.register(who), 403)
        # asset_id 和 model_id 同时给：先鉴权再判参数（未登录 401、无权 403，只有平台管理员拿到 422）。把 422 挪回鉴权之前，前两条变 422
        both = {"asset_id": 1, "model_id": self.gw_model}
        self.rejected(lambda: self.register(None, **both), 401)
        for who in ("agent_demo", *CUSTOMER_SIDE):
            with self.subTest(both=who):
                self.rejected(lambda who=who: self.register(who, **both), 403)
        self.rejected(lambda: self.register(**both), 422, "validation_failed", "不能同时给")

    def test_placeholder_model_created_concurrently(self):
        """库里还没有「未登记网关」占位型号时，两个不给 model_id 的登记并发：两边都先查过、都没查到，再各自去建——后到的撞唯一约束，
        回滚到 savepoint 再查一次用先到的那条。断言两次登记都 201、共用一个占位型号、库里只多这一条，没有留下开着的事务。
        钉的是 _gw_model 里的 savepoint 重试：去掉它，后到的那个 500。"""
        import threading
        brand = self.q("SELECT id FROM device_brand WHERE code = 'unregistered'")[0]
        like = "未登记网关%"
        names = self.su.execute("SELECT id, model_no FROM device_model WHERE brand_id = %s AND model_no LIKE %s", (brand, like)).fetchall()
        held = [i for i, _ in names]
        # 已有的占位型号先改名让开（可能有别的数据挂着，不能删），用完改回原名；本测试建的那条改名后由 clean() 按 id 删
        self.su.execute("UPDATE device_model SET model_no = 'zz-hold-' || id WHERE id = ANY(%s)", (held,))
        self.addCleanup(lambda: [self.su.execute("UPDATE device_model SET model_no = %s WHERE id = %s", (n, i)) for i, n in names])
        self.addCleanup(lambda: self.su.execute("UPDATE device_model SET model_no = 'zz-ns-new-' || id WHERE brand_id = %s AND model_no LIKE %s "
                                                "AND NOT (id = ANY(%s))", (brand, like, held)))
        real, bar, seen = registry._draft_model, threading.Barrier(2, timeout=10), set()

        def draft(c, *a):
            first = threading.get_ident() not in seen
            seen.add(threading.get_ident())

            class Conn:                                                        # 第一次查完先在栅栏等另一边也查完，再往下建
                waited = False

                def execute(self, sql, *args, **kw):
                    cur = c.execute(sql, *args, **kw)
                    if first and not Conn.waited and sql.lstrip().startswith("SELECT"):
                        Conn.waited = True
                        bar.wait()
                    return cur
            return real(Conn(), *a)
        out = {}
        with mock.patch.object(registry, "_draft_model", side_effect=draft):
            ts = [threading.Thread(target=lambda k=k: out.__setitem__(k, self.register(name=f"并发{k}")), daemon=True) for k in (1, 2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(30)
        self.assertFalse(any(t.is_alive() for t in ts))
        self.assertEqual([out[k].status_code for k in (1, 2)], [201, 201], [out[k].text for k in (1, 2)])
        for k in (1, 2):
            self.gateways.append(out[k].json()["id"])
        new = self.su.execute("SELECT id, status FROM device_model WHERE brand_id = %s AND model_no LIKE %s AND NOT (id = ANY(%s))",
                              (brand, like, held)).fetchall()
        self.assertEqual((len(new), new[0][1]), (1, "draft"), new)
        self.models.append(new[0][0])
        mids = {self.q("SELECT model_id FROM device_asset WHERE gateway_id = %s", out[k].json()["id"])[0] for k in (1, 2)}
        self.assertEqual(mids, {new[0][0]})
        self.assertEqual(len(seen), 2)                                         # 两边确实都走了建占位型号这条路
        self.assertEqual(self.su.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                         "AND state LIKE 'idle in transaction%%'").fetchone()[0], 0)

    # ================= 编号查找 / 搜索 =================
    def test_gateway_lookup_and_search(self):
        """详情：大写、省略前缀、o / i / l 写错都能找到，返回库里的编号；老网关原样；看不到的项目还是 404。
        列表搜索：后 4 位（含 o / i）、完整大写编号都能搜到；写了别的类别前缀的搜不到；老网关照旧按包含匹配。
        钉的是 gateway_detail 里的 gateway_lookup 和 gateways_list 里的 code_condition：去掉任一个，对应的那几条变 404 / 搜不到。"""
        t = tail("01")
        gid = self.gw_sql("kd-gw-" + t)
        sid_b = self.new_station(self.agent_b)
        gid_b = self.gw_sql("kd-gw-" + tail("01"), sid=sid_b)
        typed = "KD GW OI" + t[2:].upper()
        for raw in (gid.upper(), "KD-GW-OI" + t[2:].upper(), "ol" + t[2:], t.upper()):
            with self.subTest(raw=raw):
                r = self.req("platform-admin", "GET", f"/api/admin/gateways/{raw}")
                self.assertEqual((r.status_code, r.json().get("id"), r.json().get("display_code")), (200, gid, gid.upper()), r.text)
        self.assertEqual(self.req("platform-admin", "GET", f"/api/admin/gateways/{typed}").json()["id"], gid)
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/gateways/gw-lab-01").json()["display_code"], "gw-lab-01")
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/gateways/{gid_b.upper()}").status_code, 404)
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/gateways/KD-GW-UUUUUU").status_code, 404)

        def found(q, who="platform-admin"):
            r = self.req(who, "GET", "/api/admin/gateways", params={"q": q, "page_size": 100})
            self.assertEqual(r.status_code, 200, r.text)
            return {x["id"]: x for x in r.json()["items"]}
        for q in ("OI" + t[2:4].upper() + t[4:], t[-4:].upper(), gid.upper(), "kdgw" + t, "KD-GW-ol" + t[2:]):
            with self.subTest(q=q):
                self.assertIn(gid, found(q))
        self.assertEqual(found(gid.upper())[gid]["display_code"], gid.upper())
        self.assertNotIn(gid, found("KD-EM-" + t.upper()))
        self.assertNotIn(gid_b, found(gid_b.upper(), "agent_demo"))            # 范围照旧
        self.assertIn("gw-lab-01", found("gw-lab"))

    def hw_device(self, code_tail: str, sn: str, sid=None, agent=None):
        """一台在用的设备，台账资产编码 KD-EM-<code_tail>（直接写库，资产编码由我们指定，好测归一化）。sid / agent 缺省本站、代理商甲。"""
        sid, agent = sid or self.sid, agent or self.agent_a
        did = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by, model_id) "
                     "VALUES (%s, %s, %s, '搜索用电表', 'meter', 'db', %s) RETURNING id", self.tenant, sid, f"s{uuid.uuid4().hex[:6]}", self.mid)[0]
        aid = self.q("INSERT INTO device_asset (asset_code, model_id, sn, ownership, status, agent_id, station_id, device_id) "
                     "VALUES (%s, %s, %s, 'platform', 'installed', %s, %s, %s) RETURNING id",
                     "KD-EM-" + code_tail.upper(), self.mid, sn, agent, sid, did)[0]
        self.assets.append(aid)
        self.su.execute("UPDATE device SET asset_id = %s WHERE id = %s", (aid, did))
        return did, aid

    def test_ledger_and_assets_search(self):
        """设备台账（/api/admin/devices）和设备库列表（/api/admin/assets）按资产编码、铭牌序列号搜：
        资产编码后 4 位（o / i 写错也行）、完整编码（大小写、去横杠）；序列号原样、去掉空格横杠。别的号搜不到。客户侧在自己范围内也能搜。
        钉的是 devices_list 里的 hardware_condition 和 DEVICE_FROM 里接上的台账（去掉它，资产编码 / 序列号搜不到）。"""
        t = tail("01")
        sn = f"ZZ-{uuid.uuid4().hex[:4].upper()} {uuid.uuid4().hex[:4].upper()}"
        did, aid = self.hw_device(t, sn)
        other_did, _ = self.hw_device(tail(), f"zz-{uuid.uuid4().hex[:8]}")
        hits = lambda path, q, who="platform-admin": {x["id"] for x in self.req(who, "GET", path, params={"q": q, "page_size": 100}).json()["items"]}   # noqa: E731
        for q in ("OI" + t[2:].upper(), "oi" + t[2:4] + t[4:], t[-4:], "KD-EM-" + t.upper(), "kdem" + t, "kd em " + t, sn, sn.replace("-", "").replace(" ", "").lower()):
            with self.subTest(q=q):
                self.assertIn(did, hits("/api/admin/devices", q))
                self.assertIn(aid, hits("/api/admin/assets", q))
                self.assertNotIn(other_did, hits("/api/admin/devices", q))
        self.assertIn(did, hits("/api/admin/devices", "OI" + t[2:].upper(), "demo-admin"))
        self.assertEqual(hits("/api/admin/devices", "KD-EM-UUUU"), set())

    def test_ledger_row_asset(self):
        """设备台账每行带台账 {id, asset_code}（P1-10 硬件详情的入口）：平台、代理商给，客户侧（没有硬件详情）为 null。
        钉的是 devices_list 的 asset 字段和 hw 判定：去掉字段，平台这条红；去掉 hw 判定，客户侧这条红。"""
        t = tail()
        did, aid = self.hw_device(t, f"zz-{uuid.uuid4().hex[:8]}")
        row = lambda who: next(x for x in self.req(who, "GET", "/api/admin/devices", params={"q": t, "page_size": 100}).json()["items"]   # noqa: E731
                               if x["id"] == did)
        for who in ("platform-admin", "agent_demo"):
            with self.subTest(who=who):
                self.assertEqual(row(who)["asset"], {"id": aid, "asset_code": "KD-EM-" + t.upper()})
        self.assertIsNone(row("demo-admin")["asset"])                          # 租户管理员看得到这台设备，但不给台账

    def test_ledger_row_asset_per_row(self):
        """台账 asset 按行判（同 _privileged）：混合角色账号（代理商甲的管理员，兼乙站巡查员）看甲站的行带 asset，乙站的行为 null；
        甲站的设备绑着仍在代理商乙名下的台账（项目换过代理商）时，代理商甲拿到的也是 null（硬件详情对它是 404，不给死链），平台照给。
        钉的是 devices_list 的 hw：改回按账号 sc.kind 判，乙站那条红；去掉台账代理商的判断，换过代理商那条红。"""
        sid_b = self.new_station(self.agent_b)
        ta, tb, tc = tail(), tail(), tail()
        da, aa = self.hw_device(ta, f"zz-{uuid.uuid4().hex[:8]}")
        db_, ab = self.hw_device(tb, f"zz-{uuid.uuid4().hex[:8]}", sid=sid_b, agent=self.agent_b)
        dc, ac = self.hw_device(tc, f"zz-{uuid.uuid4().hex[:8]}", agent=self.agent_b)       # 甲站上、台账还在代理商乙名下
        uid = self.q("INSERT INTO users (tenant_id, login, display_name) VALUES (NULL, %s, '混合角色') RETURNING id", f"zz-ns-mix-{self.tag}")[0]
        self.addCleanup(self.su.execute, "DELETE FROM users WHERE id = %s", (uid,))
        self.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, agent_id) VALUES (%s, NULL, 'agent_admin', %s)", (uid, self.agent_a))
        with self.su.transaction():      # 99c 归属触发器不许平台侧账号有客户侧角色，跳过触发器造（同 test_devcfg_restore_db 的 mix 账号）
            self.su.execute("SET LOCAL session_replication_role = replica")
            self.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, 'viewer', %s)", (uid, self.tenant, sid_b))
        tok = self.tokens["mix"] = self.auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                        (self.auth.token_hash(tok), uid))

        def asset(who, did, q):
            items = self.req(who, "GET", "/api/admin/devices", params={"q": q, "page_size": 100}).json()["items"]
            return next(x for x in items if x["id"] == did)["asset"]
        self.assertEqual(asset("mix", da, ta), {"id": aa, "asset_code": "KD-EM-" + ta.upper()})
        self.assertIsNone(asset("mix", db_, tb))                                        # 乙站：客户口径
        self.assertEqual(asset("platform-admin", db_, tb), {"id": ab, "asset_code": "KD-EM-" + tb.upper()})
        self.assertIsNone(asset("agent_demo", dc, tc))                                  # 台账不在自己名下
        self.assertIsNone(asset("mix", dc, tc))
        self.assertEqual(asset("platform-admin", dc, tc)["id"], ac)

    def test_assets_status_filter_alone(self):
        """GET /api/admin/assets 只带 status（不带别的筛选）就能用：每个状态返回的都是该状态，总数等于库里该状态的条数（平台看全部）。"""
        for st in ("in_stock", "allocated", "installed", "repair", "scrapped"):
            with self.subTest(status=st):
                r = self.req("platform-admin", "GET", "/api/admin/assets", params={"status": st, "page_size": 100})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual({x["status"] for x in r.json()["items"]} - {st}, set())
                self.assertEqual(r.json()["total"], self.q("SELECT count(*) FROM device_asset WHERE status = %s", st)[0])

    # ================= 配入直选型号 =================
    def test_assign_by_model(self):
        """直接给型号配入：一步建台账（资产编码库里生成 KD-EM-6 位、SN = 资产编码、平台供货缺省、已安装、代理商 = 项目代理商），
        device.asset_id 指过去；履历 register（via model）、审计带 ownership。客户自有 + 铭牌序列号 → customer / vendor。
        代理商管理员在自己的项目里也能用。三种给法同时给 / 都不给 → 422；型号未启用 → 422。移出后硬件回到「已分配」，移回装回原硬件。
        钉的是 config_device_assign 里 new = body.model or body.customer 那一支。"""
        gid = self.gw_sql()
        bus = self.bus(gid)
        d = self.assign(model={"model_id": self.mid}, gateway_id=gid, bus=bus, conn={"unit_id": 1})
        a = self.asset(d["asset_id"])
        self.assertRegex(a[0], r"^KD-EM-[0-9A-HJKMNP-TV-Z]{6}$")
        self.assertEqual(a[1:9], (a[0], "platform", "platform", "installed", self.agent_a, self.sid, d["id"], None))
        self.assertEqual((d["asset_code"], d["sn"], d["prev_asset"]), (a[0], a[0], None))
        self.assertEqual(self.events(d["asset_id"]), [("register", None, "installed", {"device_code": d["code"], "via": "model", "ownership": "platform"})])
        self.assertEqual(self.audit("device_config.assign", d["id"]),
                         {"station_id": self.sid, "asset_id": d["asset_id"], "code": d["code"], "ownership": "platform", "via": "model"})
        sn = f"zz-sn-{uuid.uuid4().hex[:6]}"
        c = self.assign(model={"model_id": self.mid, "ownership": "customer", "sn": sn})
        self.assertEqual(self.asset(c["asset_id"])[1:5], (sn, "vendor", "customer", "installed"))
        ag = self.assign("agent_demo", model={"model_id": self.mid})
        self.assertEqual(self.asset(ag["asset_id"])[3:6], ("platform", "installed", self.agent_a))
        r = self.req("platform-admin", "POST", f"/api/admin/config-devices/{d['id']}/remove", json={"confirm": d["code"], "reason": ""})
        self.assertEqual((r.status_code, self.asset(d["asset_id"])[4]), (200, "allocated"), r.text)
        r = self.req("platform-admin", "POST", f"/api/admin/config-devices/{d['id']}/restore", json={"bus": bus})
        self.assertEqual((r.status_code, r.json()["asset_id"]), (200, d["asset_id"]), r.text)
        url = f"/api/admin/projects/{self.sid}/config-devices"
        spare = self.q("SELECT id FROM device_asset WHERE status = 'allocated' LIMIT 1")
        for body in ({"model": {"model_id": self.mid}, "asset_id": spare[0] if spare else 1},
                     {"model": {"model_id": self.mid}, "customer": {"model_id": self.mid}}, {}):
            with self.subTest(body=list(body)):
                self.rejected(lambda body=body: self.req("platform-admin", "POST", url, json={"code": "zz-x", "name": "x", **body}),
                              422, "validation_failed", "三选一")
        off = self.q("INSERT INTO device_model (category_code, brand_id, model_no, status) SELECT 'power_meter', brand_id, %s, 'retired' "
                     "FROM device_model WHERE id = %s RETURNING id", f"zz-ns-off-{self.tag}", self.mid)[0]
        self.models.append(off)
        self.rejected(lambda: self.req("platform-admin", "POST", url, json={"code": "zz-x", "name": "x", "model": {"model_id": off}}),
                      422, "config_invalid", "未启用")
        self.rejected(lambda: self.req("platform-admin", "POST", url, json={"code": "zz-x", "name": "x",
                                                                            "model": {"model_id": self.mid, "ownership": "agent"}}), 422)

    def test_assign_by_model_permissions(self):
        """直选型号配入的权限同原来：客户侧四个角色 403、未登录 401；代理商管理员对别家代理商的项目 404；库不变。"""
        sid_b = self.new_station(self.agent_b)
        url = lambda sid: f"/api/admin/projects/{sid}/config-devices"   # noqa: E731
        body = {"code": "zz-p", "name": "x", "model": {"model_id": self.mid}}
        self.rejected(lambda: self.req(None, "POST", url(self.sid), json=body), 401)
        for who in CUSTOMER_SIDE:
            with self.subTest(who=who):
                self.rejected(lambda who=who: self.req(who, "POST", url(self.sid), json=body), 403)
        self.rejected(lambda: self.req("agent_demo", "POST", url(sid_b), json=body), 404, "not_found")
        self.assign(sid=sid_b, model={"model_id": self.mid})                   # 平台可以

    def test_enforce_accepts_model_assigned_device(self):
        """REGISTRY_ENFORCE 开：直选型号配入的设备有台账，照常收数；同一网关上一台没有台账的设备照旧拒收（device_unregistered）。
        钉的是直选型号这一支建了台账（绑到这台设备）：不建的话第一条也被拒收，和第二条一样。"""
        from newco import ingest
        from tests.test_ingest_db import T0, batch
        gid = self.gw_sql()
        bus = self.bus(gid)
        d = self.assign(model={"model_id": self.mid}, gateway_id=gid, bus=bus, conn={"unit_id": 5})
        key = self.q("SELECT key FROM point WHERE device_id = %s ORDER BY key LIMIT 1", d["id"])[0]
        bare = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id, managed_by) "
                      "VALUES (%s, %s, %s, '没台账', 'meter', %s, 'db') RETURNING code", self.tenant, self.sid, f"u{uuid.uuid4().hex[:6]}", gid)[0]
        site = self.q("SELECT code FROM station WHERE id = %s", self.sid)[0]
        b = batch(str(uuid.uuid4()), 1, [T0, T0 + timedelta(seconds=1)], dev=d["code"], key=key, gw=gid)
        for s in b["samples"]:
            s["points"].append({"d": bare, "k": key, "v": 1.0, "q": "GOOD", "u": "kW"})
        self.assertEqual(ingest.Store(INGEST_DSN, enforce=True).write_batch(self.tenant, site, gid, b), "ok")
        n = self.q("SELECT count(*) FROM telemetry t JOIN point p ON p.id = t.point_id WHERE p.device_id = %s", d["id"])[0]
        self.assertEqual(n, 2)
        self.assertEqual(self.su.execute("SELECT device_code, reason FROM ingest_reject WHERE gateway_id = %s", (gid,)).fetchall(),
                         [(bare, "device_unregistered")])

    # ================= 移回 / 项目设备列表 =================
    def test_list_prev_asset_and_restore_auto_new(self):
        """项目设备列表：在用的行给资产编码、prev_asset 为空；已移出的行带移出前那台硬件和去向——闲置 / 维修中 / 已报废 / 装到别处。
        移回时原硬件在维修 → 按型号自动新建台账（asset_source = platform_new），列表上这一行换成新资产编码、prev_asset 清空。
        钉的是 DEV_FROM 里接上的 pe / pa 和 _dev_row 的 prev_asset，以及 _restore_asset 的 platform_new 分支。"""
        d1 = self.assign(model={"model_id": self.mid})
        d2 = self.assign(model={"model_id": self.mid})
        c1 = self.assign(model={"model_id": self.mid, "ownership": "customer"})
        rm = lambda d, reason="": self.req("platform-admin", "POST", f"/api/admin/config-devices/{d['id']}/remove",   # noqa: E731
                                           json={"confirm": d["code"], "reason": reason})
        rows = self.rows()
        self.assertEqual((rows[d1["id"]]["asset_code"], rows[d1["id"]]["prev_asset"]), (d1["asset_code"], None))
        for d, reason in ((d1, ""), (d2, ""), (c1, "客户换表")):
            self.assertEqual(rm(d, reason).status_code, 200)
        pv = lambda d: self.rows(status="retired")[d["id"]]["prev_asset"]   # noqa: E731
        self.assertEqual(pv(d1), {"id": d1["asset_id"], "asset_code": d1["asset_code"], "status": "allocated", "state": "idle", "state_name": "闲置"})
        self.assertEqual((pv(c1)["state"], pv(c1)["state_name"], pv(c1)["asset_code"]), ("scrapped", "已报废", c1["asset_code"]))
        self.assertIsNone(self.rows(status="retired")[d1["id"]]["asset_code"])
        self.su.execute("UPDATE device_asset SET status = 'repair' WHERE id = %s", (d1["asset_id"],))
        self.assertEqual((pv(d1)["state"], pv(d1)["state_name"]), ("repair", "维修中"))
        self.assign(asset_id=d2["asset_id"])                                    # d2 的原硬件装到了另一台设备上
        self.assertEqual((pv(d2)["state"], pv(d2)["state_name"]), ("installed", "已装到别的设备上"))
        r = self.req("platform-admin", "POST", f"/api/admin/config-devices/{d1['id']}/restore", json={})
        self.assertEqual(r.status_code, 200, r.text)
        new = r.json()["asset_id"]
        self.assertNotEqual(new, d1["asset_id"])
        self.assertEqual((self.asset(new)[3:8], self.asset(d1["asset_id"])[4]), (("platform", "installed", self.agent_a, self.sid, d1["id"]), "repair"))
        self.assertEqual(self.audit("device_config.restore", d1["id"])["asset_source"], "platform_new")
        row = self.rows()[d1["id"]]
        self.assertEqual((row["status"], row["asset_code"], row["prev_asset"]), ("active", self.asset(new)[0], None))
        # d2 的原硬件装到了别的设备上：不自动新建（实物可能还在用），409 提示带 asset_id
        self.rejected(lambda: self.req("platform-admin", "POST", f"/api/admin/config-devices/{d2['id']}/restore", json={}), 409,
                      "asset_unavailable", "不自动新建台账")

    def test_restore_auto_new_needs_active_model(self):
        """移回要按型号新建台账（平台硬件报修 / 客户自有）时，型号已停用 → 409 asset_unavailable，库不变（同配入直选型号的检查）；
        平台硬件的提示带 asset_id；型号重新启用后照常新建。钉的是 _restore_asset.register() 里的型号状态检查。"""
        d = self.assign(model={"model_id": self.mid})
        c = self.assign(model={"model_id": self.mid, "ownership": "customer"})
        for x, reason in ((d, ""), (c, "客户换表")):
            r = self.req("platform-admin", "POST", f"/api/admin/config-devices/{x['id']}/remove", json={"confirm": x["code"], "reason": reason})
            self.assertEqual(r.status_code, 200, r.text)
        self.su.execute("UPDATE device_asset SET status = 'repair' WHERE id = %s", (d["asset_id"],))
        restore = lambda x: self.req("platform-admin", "POST", f"/api/admin/config-devices/{x['id']}/restore", json={})   # noqa: E731
        n = self.q("SELECT count(*) FROM device_asset")[0]
        self.su.execute("UPDATE device_model SET status = 'retired' WHERE id = %s", (self.mid,))
        try:
            self.rejected(lambda: restore(d), 409, "asset_unavailable", "型号已停用，不能按型号新建台账记录；可带 asset_id")
            detail = self.rejected(lambda: restore(c), 409, "asset_unavailable", "型号已停用").json()["detail"]
            self.assertNotIn("asset_id", detail)                                # 客户自有的不能带 asset_id，不这么提示
            self.assertEqual((self.q("SELECT count(*) FROM device_asset")[0], self.rows(status="retired").keys() >= {d["id"], c["id"]}), (n, True))
        finally:
            self.su.execute("UPDATE device_model SET status = 'active' WHERE id = %s", (self.mid,))
        for x, src in ((d, "platform_new"), (c, "customer_new")):
            r = restore(x)
            self.assertEqual((r.status_code, self.audit("device_config.restore", x["id"])["asset_source"]), (200, src), r.text)


    # ================= 项目阶段（P1-07）=================
    def test_new_write_paths_gated_by_project_stage(self):
        """P1-07 开关开（PROJECT_STAGE_ENFORCE=1）、项目在跟进阶段：P1-09 新加的三条写路径——登记网关（平台编号 / 带 asset_id 两条路）、
        直选型号配入、移回时按型号新建台账——都 409 project_lead，库不变；项目签了合同（signed）后照常。
        钉的是 stage.check 在 gateway_register 里 asset_id 分支之前，以及配入 / 移回里它在建台账之前。"""
        sid = self.new_station(self.agent_a)
        gid = self.gw_sql(sid=sid)
        bus = self.bus(gid)
        d = self.assign(sid=sid, model={"model_id": self.mid}, gateway_id=gid, bus=bus, conn={"unit_id": 1})
        r = self.req("platform-admin", "POST", f"/api/admin/config-devices/{d['id']}/remove", json={"confirm": d["code"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.su.execute("UPDATE device_asset SET status = 'repair' WHERE id = %s", (d["asset_id"],))   # 原硬件不可用 → 移回会新建台账
        a = self.q("INSERT INTO device_asset (model_id, sn, sn_source) VALUES (%s, %s, 'vendor') RETURNING id", self.gw_model,
                   f"zz-ns-{uuid.uuid4().hex[:8]}")[0]
        self.assets.append(a)
        url = f"/api/admin/projects/{sid}/config-devices"
        self.su.execute("UPDATE station SET stage = 'lead' WHERE id = %s", (sid,))
        with mock.patch.dict(os.environ, {"PROJECT_STAGE_ENFORCE": "1"}):
            self.rejected(lambda: self.register(sid=sid), 409, "project_lead")
            self.rejected(lambda: self.register(sid=sid, asset_id=a), 409, "project_lead")
            self.rejected(lambda: self.req("platform-admin", "POST", url, json={"code": "zz-lead", "name": "x", "model": {"model_id": self.mid}}),
                          409, "project_lead")
            self.rejected(lambda: self.req("platform-admin", "POST", f"/api/admin/config-devices/{d['id']}/restore", json={"bus": bus}),
                          409, "project_lead")
            self.su.execute("UPDATE station SET stage = 'signed' WHERE id = %s", (sid,))
            self.registered(sid=sid)
            self.assign(sid=sid, model={"model_id": self.mid})
            r = self.req("platform-admin", "POST", f"/api/admin/config-devices/{d['id']}/restore", json={"bus": bus})
            self.assertEqual((r.status_code, self.audit("device_config.restore", d["id"])["asset_source"]), (200, "platform_new"), r.text)


if __name__ == "__main__":
    unittest.main()
