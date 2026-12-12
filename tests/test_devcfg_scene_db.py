"""被本站场景配置引用的设备不许移出（POST /api/admin/config-devices/{id}/remove → 409 scene_referenced）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_devcfg_scene_db

纯逻辑用例直接跑；库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。

库用例自己建一个站（只借演示站的租户和组织节点，归 agent_demo 的服务商），设备走真实的配入 / 移出接口
（接口用 newco_api 账号）。场景配置用假的（只替换这个测试站的那一份，别的站照旧读仓库里的文件）。
"""
import os
import unittest
import uuid
from unittest import mock

from newco import api  # noqa: F401  先加载 api（api_admin_devcfg 由它挂载）
from newco import api_admin_devcfg as devcfg
from newco import registry
from newco import scene as scene_mod

DSN = os.environ.get("TEST_DB_DSN")
SEED_STATION = "st-demo-01"


class _Cur:
    """只回答 _scene_refs 里那一条查询（站码、库里的 module）。"""

    def __init__(self, code, module=None):
        self.row = (code, module)

    def execute(self, *_):
        return self

    def fetchone(self):
        return self.row


class SceneRefsPureTest(unittest.TestCase):
    def test_scene_refs_on_real_chiller_config(self):
        """拿仓库里真实的冷站场景配置核对「引用」的三种来源：公式角色（refs）、趋势图曲线、场景告警对象；没被引用的位号、
        没有场景配置的站都是空。钉的是 _scene_refs 的三个来源：少查一种，对应那台设备就能被移出。"""
        c = _Cur("st-chiller-01")
        main = devcfg._scene_refs(c, 5, "meter-main")
        self.assertIn("角色 p_main（测点 meter-main:p_total）", main)
        self.assertTrue(any(x.startswith("趋势图") and "meter-main:p_total" in x for x in main), main)
        self.assertEqual(devcfg._scene_refs(c, 5, "fm-cw"), ["角色 f_cw（测点 fm-cw:flow_m3h）", "告警规则 heat_balance 的告警对象"])
        self.assertIn("告警规则 equip_fault 的告警对象", devcfg._scene_refs(c, 5, "ch-1"))
        self.assertEqual(devcfg._scene_refs(c, 5, "zz-not-there"), [])
        self.assertEqual(devcfg._scene_refs(c, 5, "meter"), [])                    # 按整个位号比，不是前缀
        self.assertEqual(devcfg._scene_refs(c, 5, "calc"), [])                     # 趋势图里的 calc:xxx 是派生量，不是位号叫 calc 的设备
        self.assertEqual(devcfg._scene_refs(_Cur("st-lab-01"), 2, "meter-main"), [])   # 空压站：没有场景配置
        # 「任一边」的另一半：库里写的是缺省模块、stations.yaml 说它是场景站（评估线程按后者）→ 仍然要查
        self.assertIn("角色 p_main（测点 meter-main:p_total）", devcfg._scene_refs(_Cur("st-chiller-01", scene_mod.DEFAULT_MODULE), 5, "meter-main"))

    def test_module_in_db_makes_it_a_scene_station(self):
        """算不算场景站：库里的 station.module 或 stations.yaml 任一边不是缺省的空压模块就查。钉的是 _scene_refs 开头那个判断。"""
        conf = {"refs": {"p_zz": "zz-m1:p_total"}, "derived": {},
                "alarms": [{"rule": "zz_rule", "subject": "zz-m2:p_total"}, {"rule": "zz_site"}]}   # 告警对象写成「位号:测点」也算；没有对象的不算
        with mock.patch.object(scene_mod, "load_scene", return_value=conf):
            self.assertEqual(devcfg._scene_refs(_Cur("zz-no-such-station"), 1, "zz-m1"), [])
            self.assertEqual(devcfg._scene_refs(_Cur("zz-no-such-station", "chiller"), 1, "zz-m1"), ["角色 p_zz（测点 zz-m1:p_total）"])
            self.assertEqual(devcfg._scene_refs(_Cur("zz-no-such-station", "chiller"), 1, "zz-m2"), ["告警规则 zz_rule 的告警对象"])
        self.assertEqual(devcfg._scene_refs(_Cur("zz-no-such-station", "chiller"), 1, "zz-m1"), [])   # 是场景站但没有配置文件


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RemoveSceneDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.auth = auth
        cls._flag = os.environ.get("PROJECT_DEVICE_CONFIG")
        os.environ["PROJECT_DEVICE_CONFIG"] = "1"
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.sid, cls.assets, cls.token = None, [], auth.new_token()
        cls.other_agent = cls.other_uid = None
        cls.tokens = {}
        cls.addClassCleanup(cls._finish)
        q = lambda sql, *a: cls.su.execute(sql, a).fetchone()   # noqa: E731
        cls.q = staticmethod(q)
        cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                       "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = 'platform-admin'", (auth.token_hash(cls.token),))
        cls.client = TestClient(api.app)
        # 越权用的账号：别的服务商的管理员（自建，看不到这个测试站）；本站所在租户的巡查员、租户管理员（种子账号，没有设备写能力）
        tag = uuid.uuid4().hex[:6]
        cls.other_agent = q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-sc-{tag}", f"测试代理乙 {tag}")[0]
        cls.other_uid = q("INSERT INTO users (tenant_id, login, display_name) VALUES (NULL, %s, '别的服务商管理员') RETURNING id",
                          f"zz-sc-agadm-{tag}")[0]
        cls.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, agent_id) VALUES (%s, NULL, 'agent_admin', %s)",
                       (cls.other_uid, cls.other_agent))
        uids = {"other-agent": cls.other_uid, **{login: q("SELECT id FROM users WHERE login = %s", login)[0] for login in ("viewer", "demo-admin")}}
        for who, uid in uids.items():
            cls.tokens[who] = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                           (auth.token_hash(cls.tokens[who]), uid))
        with cls.pool.connection() as c:
            registry.import_models(c, registry.load_templates())
        cls.mid = q("SELECT m.id FROM device_model m JOIN model_variant v ON v.model_id = m.id WHERE v.source_template = 'dtsu666'")[0]
        cls.su.execute("UPDATE model_profile SET status = 'published', published_at = now() WHERE model_id = %s AND status = 'draft'", (cls.mid,))
        cls.agent = q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                      "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        cls.tenant, ou = q("SELECT tenant_id, org_unit_id FROM station WHERE code = %s", SEED_STATION)
        cls.code = f"zz-sc-{uuid.uuid4().hex[:8]}"
        cls.sid = q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, '测试站·场景引用', %s) RETURNING id",
                    cls.tenant, ou, cls.code, cls.agent)[0]

    @classmethod
    def _finish(cls):
        try:
            cls.clean()
        finally:
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)",
                           ([cls.auth.token_hash(t) for t in (cls.token, *cls.tokens.values())],))
            cls.su.execute("DELETE FROM users WHERE id = %s", (cls.other_uid,))      # user_scopes 跟着级联删
            cls.su.execute("DELETE FROM agent WHERE id = %s", (cls.other_agent,))
            if cls._flag is None:
                os.environ.pop("PROJECT_DEVICE_CONFIG", None)
            else:
                os.environ["PROJECT_DEVICE_CONFIG"] = cls._flag
            api.pool = cls._orig
            cls.pool.close()
            cls.su.close()

    @classmethod
    def clean(cls):
        """把自己建的站连同设备、台账删干净（别的库测试数站、数设备）。设备库履历只追加（触发器拦删除），只有这一张表的删除
        临时关掉触发器；其余按外键顺序正常删。操作日志没有外键，留着。"""
        su, sid = cls.su, cls.sid
        if sid is None:
            return
        su.execute("DELETE FROM alarm WHERE station_id = %s", (sid,))            # alarm_event 跟着级联删
        with su.transaction():
            su.execute("SET LOCAL session_replication_role = replica")
            su.execute("DELETE FROM device_asset_event WHERE asset_id = ANY(%s)", (cls.assets,))
        su.execute("UPDATE device SET asset_id = NULL WHERE station_id = %s", (sid,))
        su.execute("DELETE FROM device_asset WHERE id = ANY(%s)", (cls.assets,))
        su.execute("DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE station_id = %s)", (sid,))
        su.execute("DELETE FROM device WHERE station_id = %s", (sid,))
        su.execute("DELETE FROM station WHERE id = %s", (sid,))

    def req(self, method, path, who=None, **kw):
        """who 不给 = 平台管理员；其余见 setUpClass 里的 tokens。"""
        self.client.cookies.clear()
        self.client.cookies.set(self.auth.COOKIE, self.tokens[who] if who else self.token)
        return self.client.request(method, path, **kw)

    def assign(self):
        """配入一台没接网关的电表（平台硬件），返回接口的设备对象。"""
        aid = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", self.mid, f"zz-{uuid.uuid4().hex[:10]}")[0]
        self.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (self.agent, aid))
        self.assets.append(aid)
        r = self.req("POST", f"/api/admin/projects/{self.sid}/config-devices",
                     json={"asset_id": aid, "code": f"s{uuid.uuid4().hex[:6]}", "name": "测试电表"})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def remove(self, d, who=None):
        return self.req("POST", f"/api/admin/config-devices/{d['id']}/remove", who=who, json={"confirm": d["code"]})

    def snap(self):
        """被拒的请求不许动的东西：设备行、台账、履历、操作日志、告警。测试库是独占的，履历和操作日志直接看全表。"""
        rows = lambda sql, *a: self.su.execute(sql, a).fetchall()   # noqa: E731
        return (rows("SELECT id, status, bus_id, asset_id FROM device WHERE station_id = %s ORDER BY id", self.sid),
                rows("SELECT id, status, station_id, device_id FROM device_asset WHERE id = ANY(%s) ORDER BY id", self.assets),
                rows("SELECT count(*), max(id) FROM device_asset_event"),
                rows("SELECT count(*), max(id) FROM audit_log WHERE action LIKE %s", "device_config.%"),
                rows("SELECT id, ended_at, closed_at, close_note FROM alarm WHERE station_id = %s ORDER BY id", self.sid))

    def test_remove_blocked_when_scene_references_device(self):
        """场景站（station.module 不是缺省的空压）里，被场景配置引用的设备移出 → 409 scene_referenced，写明是哪个角色 / 曲线 / 告警对象；
        库没变（设备在用、它名下的告警没被关、台账没解绑、没有新的履历和操作日志）。同一个站里没被引用的设备照常移出；
        还不是场景站时（即使有一份引用它的配置）不受影响。钉的是移出接口里的 _scene_refs 检查：删掉它，被引用的设备就 200 了。"""
        early, used, free = self.assign(), self.assign(), self.assign()
        al = self.q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) "
                    "VALUES (%s, %s, 'point_stale', %s, 'warning', '测试告警', now() - interval '1 hour') RETURNING id",
                    self.tenant, self.sid, used["code"])[0]
        self.assertEqual(self.q("SELECT device_id FROM alarm WHERE id = %s", al)[0], used["id"])
        conf = {"refs": {"p_zz": f"{used['code']}:p_total", "p_early": f"{early['code']}:p_total"}, "derived": {},
                "trends": [{"title": "测试趋势", "series": ["calc:eer", f"{used['code']}:p_total"]}],
                "alarms": [{"rule": "zz_fault", "subject": used["code"]}]}
        real = scene_mod.load_scene
        with mock.patch.object(scene_mod, "load_scene", side_effect=lambda c: conf if c == self.code else real(c)):
            r = self.remove(early)                                             # 还不是场景站：不查场景配置
            self.assertEqual((r.status_code, r.json().get("status")), (200, "retired"), r.text)
            self.su.execute("UPDATE station SET module = 'chiller' WHERE id = %s", (self.sid,))
            before = self.snap()
            r = self.remove(used)
            self.assertEqual((r.status_code, r.json().get("code")), (409, "scene_referenced"), r.text)
            for part in (used["code"], "角色 p_zz", "测试趋势", "告警规则 zz_fault"):
                self.assertIn(part, r.json()["detail"])
            self.assertEqual(self.snap(), before, "被拒的请求不能改库")
            self.assertEqual(self.q("SELECT d.status, a.status, (SELECT ended_at FROM alarm WHERE id = %s) FROM device d "
                                    "JOIN device_asset a ON a.id = d.asset_id WHERE d.id = %s", al, used["id"]), ("active", "installed", None))
            # 越权：场景引用检查排在可见范围校验（_device 里的 _visible）之后。看不到这个站的人（别的服务商的管理员）拿到的是
            # 和「设备不存在」一样的 404，没有写能力的本站角色是 403；两种响应里都没有场景配置的内容，库不变。
            # 钉的是顺序：把 _scene_refs 的调用挪到 _device(...) 之前，别的服务商的管理员就会拿到 409 和角色名 / 测点 / 趋势图标题 / 规则名。
            leaks = (used["code"], "p_zz", "p_total", "测试趋势", "zz_fault", "场景")
            for who, status, code in (("other-agent", 404, "not_found"), ("viewer", 403, None), ("demo-admin", 403, None)):
                with self.subTest(who=who):
                    r = self.remove(used, who)
                    self.assertEqual(r.status_code, status, r.text)
                    if code:
                        self.assertEqual(r.json().get("code"), code)
                    for part in leaks:
                        self.assertNotIn(part, r.text)
                    self.assertEqual(self.snap(), before, "被拒的请求不能改库")
            missing = self.req("POST", "/api/admin/config-devices/1099511627776/remove", who="other-agent", json={"confirm": used["code"]})
            self.assertEqual((missing.status_code, missing.json()), (404, self.remove(used, "other-agent").json()))   # 和不存在的设备分不出来
            r = self.req("POST", f"/api/admin/config-devices/{used['id']}/remove", json={"confirm": "x"})
            self.assertEqual(r.status_code, 400)                              # confirm 不对仍然先报 400（顺序没变）
            r = self.remove(free)
            self.assertEqual((r.status_code, r.json().get("status")), (200, "retired"), r.text)


if __name__ == "__main__":
    unittest.main()
