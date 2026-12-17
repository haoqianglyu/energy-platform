"""设备「移回项目」接口（POST /api/admin/config-devices/{id}/restore，P1-01 前置）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_devcfg_restore_db

纯逻辑用例直接跑；库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。

自己建站（只借演示站的租户和组织节点）：甲站归 agent_demo 的服务商，乙站归另一个测试服务商；设备一律走真实的配入 / 移出 / 移回接口
（接口用 newco_api 账号，同时验证库权限够用）。单独发出的被拒请求都经 rejected() 对照请求前后的库快照（设备行、台账、履历、操作日志、
配置版本、告警），必须一模一样。并发用例里被拒的那个请求和成功的那个同时在跑，没法单独拍前后快照，改为断言最终状态：
成功的只有一个，履历 / 审计 / 在用设备的条数等于「只有成功的那个生效」。每条用例的说明里写了它钉的是哪一行：删掉那个校验 / 那把锁，这条就红。
"""
import json
import os
import threading
import time
import unittest
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest import mock

from newco import api  # noqa: F401  先加载 api（api_admin_devcfg 由它挂载）
from newco import api_admin_devcfg as devcfg
from newco import authz, diag_task, registry
from newco.errors import ApiError

DSN = os.environ.get("TEST_DB_DSN")
SEED_STATION = "st-demo-01"
REMOVE, RESTORE = "/api/admin/config-devices/{device_id}/remove", "/api/admin/config-devices/{device_id}/restore"
# 评估用的规则同 tests/test_alarm_retired_db.py：网关离线阈值放到 1 小时（建站时写的那条上报一直算在线），测点 60 秒没数算断数
RULES = {"gateway_offline": {"severity": "critical", "max_age_s": 3600}, "point_stale": {"severity": "warning", "max_age_s": 60}}
# 本测试类连接池里每个连接的 application_name（每次运行不同）：并发用例收尾时只断带这个名字的连接，不碰库里别的连接
APP = f"zz-restore-test-{os.getpid()}-{uuid.uuid4().hex[:6]}"


def _unstick(su, threads, app=APP, wait=5):
    """并发用例的收尾：线程都结束了就什么都不做，返回 0。还有线程活着（多半卡在等锁，数据库没判出死锁）时，它那个连接拿着的
    行锁会把后面的用例和类清理一起挡住：把本库里 application_name = app、正在等锁或开着事务不动的连接断掉，线程随之报错结束，
    返回断掉的连接数。范围只到「本测试类的连接池」这一层（接口请求用哪个连接由池决定，拿不到具体是哪两个）；别的进程、
    别的测试类的连接和 su 自己都不在内。断连接的语句自己出错时，后面的等线程照样执行，错误原样抛出（unittest 另记一条清理错误）。"""
    if not any(t.is_alive() for t in threads):
        return 0
    try:
        return len(su.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() "
            "AND application_name = %s AND (wait_event_type = 'Lock' OR state LIKE 'idle in transaction%%')", (app,)).fetchall())
    finally:
        for t in threads:
            t.join(wait)


class RestorePureTest(unittest.TestCase):
    def test_restore_documented_like_remove(self):
        """接口清单：移回和移出是同一个能力（devices 写）、同一个分组，错误码都登记过。钉的是路由装饰器上的 _doc(True)。"""
        spec = api.app.openapi()
        rm, rs = spec["paths"][REMOVE]["post"], spec["paths"][RESTORE]["post"]
        self.assertEqual(rs["x-permission"], rm["x-permission"])
        self.assertEqual(rs["tags"], rm["tags"])
        self.assertIn("config_pending", spec["components"]["schemas"]["DeviceRestoreOut"]["properties"])
        body = spec["components"]["schemas"]["RestoreBody"]
        self.assertEqual((sorted(body["properties"]), body.get("additionalProperties")), (["asset_id", "bus", "confirm_multi_total", "conn", "reason", "spec_id"], False))

    def test_deadlock_becomes_retryable_409(self):
        """数据库判了死锁（配入和移回 / 原位更换拿台账、网关两把锁的先后相反）：被回滚的那个请求报 409 conflict「请重试」，不是 500。
        钉的是 _guard 里接 DeadlockDetected 的那一段。"""
        from psycopg import errors as pg_errors

        def boom():
            raise pg_errors.DeadlockDetected("deadlock detected")
        with self.assertRaises(ApiError) as cm:
            devcfg._guard(boom)
        self.assertEqual((cm.exception.status_code, cm.exception.code), (409, "conflict"))
        self.assertIn("重试", cm.exception.detail)
        doc = api.app.openapi()["paths"][RESTORE]["post"]["responses"]["409"]["description"]
        self.assertIn("conflict", doc)
        self.assertIn("already_exists", doc)

    def test_unstick_noop_and_still_joins_on_error(self):
        """收尾函数不连库也能验的两点：线程都结束了就不发任何语句；断连接的语句自己出错时，仍然把每个线程都等一遍，错误原样抛出。
        钉的是 _unstick 开头的判断和 try / finally。"""
        class T:
            def __init__(self, alive):
                self.alive, self.joined = alive, []

            def is_alive(self):
                return self.alive

            def join(self, wait):
                self.joined.append(wait)
        su, done = mock.Mock(), [T(False), T(False)]
        self.assertEqual(_unstick(su, done), 0)
        self.assertEqual((su.execute.call_count, [t.joined for t in done]), (0, [[], []]))
        su.execute.side_effect = RuntimeError("连接已经断了")
        stuck = [T(True), T(False)]
        with self.assertRaisesRegex(RuntimeError, "连接已经断了"):
            _unstick(su, stuck, wait=0.1)
        self.assertEqual((su.execute.call_count, [t.joined for t in stuck]), (1, [[0.1], [0.1]]))
        self.assertEqual(su.execute.call_args[0][1], (APP,))                   # 只按本测试类连接池的名字断

@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RestoreDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.auth = auth
        cls._flag = os.environ.get("PROJECT_DEVICE_CONFIG")
        os.environ["PROJECT_DEVICE_CONFIG"] = "1"
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=4, open=True, kwargs={"autocommit": True, "application_name": APP},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.stations, cls.assets, cls.tokens, cls.profiles = [], [], {}, []
        cls.addClassCleanup(cls._finish)
        q = lambda sql, *a: cls.su.execute(sql, a).fetchone()   # noqa: E731
        cls.q = staticmethod(q)
        # 六个角色 + AI 巡检账号（种子账号）：平台管理员、服务商管理员、租户管理员（也是只读演示账号）、管理员、运维员、巡查员
        for login in ("platform-admin", "agent_demo", "demo-admin", "east", "demo-operator", "viewer", "ai-agent"):
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        with cls.pool.connection() as c:
            registry.import_models(c, registry.load_templates())
        cls.mid = q("SELECT m.id FROM device_model m JOIN model_variant v ON v.model_id = m.id WHERE v.source_template = 'dtsu666'")[0]
        cls.su.execute("UPDATE model_profile SET status = 'published', published_at = now() WHERE model_id = %s AND status = 'draft'", (cls.mid,))
        cls.mid2 = q("SELECT id FROM device_model WHERE id <> %s ORDER BY id LIMIT 1", cls.mid)[0]
        cls.agent_a = q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                        "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        cls.tag = uuid.uuid4().hex[:6]
        cls.agent_b = q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-rs-{cls.tag}", f"测试代理乙 {cls.tag}")[0]
        cls.tenant, cls.ou = q("SELECT tenant_id, org_unit_id FROM station WHERE code = %s", SEED_STATION)
        cls.sid = cls.new_station(cls.agent_a)

    @classmethod
    def new_station(cls, agent):
        code = f"zz-rs-{uuid.uuid4().hex[:8]}"
        sid = cls.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                    cls.tenant, cls.ou, code, "测试站·设备移回", agent)[0]
        cls.stations.append(sid)
        return sid

    @classmethod
    def _finish(cls):
        try:
            cls.clean()
        finally:
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
            if cls._flag is None:
                os.environ.pop("PROJECT_DEVICE_CONFIG", None)
            else:
                os.environ["PROJECT_DEVICE_CONFIG"] = cls._flag
            api.pool = cls._orig
            cls.pool.close()
            cls.su.close()

    @classmethod
    def clean(cls):
        """把自己建的站连同设备、网关、台账删干净（别的库测试数站、数设备）。履历和配置版本是只追加 / 不可变的（触发器拦删除），
        只有这两张表（和测试自己造的一个点表版本）的删除临时关掉触发器；其余按外键顺序正常删，漏了哪张表会直接报错。操作日志没有外键，留着。"""
        su, sids = cls.su, cls.stations
        if not sids:
            return
        gws = [r[0] for r in su.execute("SELECT id FROM gateway WHERE station_id = ANY(%s)", (sids,)).fetchall()]
        assets = sorted({*cls.assets, *(r[0] for r in su.execute(
            "SELECT asset_id FROM device_asset_event WHERE station_id = ANY(%s) UNION SELECT id FROM device_asset WHERE station_id = ANY(%s)",
            (sids, sids)).fetchall())})
        dv = "(SELECT id FROM device WHERE station_id = ANY(%s))"
        su.execute("DELETE FROM alarm WHERE station_id = ANY(%s)", (sids,))          # alarm_event 跟着级联删
        su.execute("DELETE FROM ingest_batch WHERE gateway_id = ANY(%s)", (gws,))
        with su.transaction():
            su.execute("SET LOCAL session_replication_role = replica")
            su.execute("DELETE FROM device_asset_event WHERE asset_id = ANY(%s)", (assets,))
            su.execute("DELETE FROM gateway_config WHERE gateway_id = ANY(%s)", (gws,))
        su.execute("UPDATE device SET asset_id = NULL, bus_id = NULL, measures_device_id = NULL WHERE station_id = ANY(%s)", (sids,))
        su.execute("DELETE FROM device_asset WHERE id = ANY(%s)", (assets,))
        su.execute(f"DELETE FROM point WHERE device_id IN {dv}", (sids,))
        su.execute("DELETE FROM device WHERE station_id = ANY(%s)", (sids,))
        with su.transaction():      # test_pinned_profile_version 造的点表版本：发布过的版本触发器不许删，同上临时关掉
            su.execute("SET LOCAL session_replication_role = replica")
            su.execute("DELETE FROM model_profile WHERE id = ANY(%s)", (cls.profiles,))
        su.execute("DELETE FROM gateway_bus WHERE gateway_id = ANY(%s)", (gws,))
        su.execute("DELETE FROM gateway WHERE id = ANY(%s)", (gws,))
        su.execute("DELETE FROM station WHERE id = ANY(%s)", (sids,))
        su.execute("DELETE FROM agent WHERE id = %s", (cls.agent_b,))

    def set_total(self, device_id):
        """设成总表：P1-13a 起读 energy_meter.is_total；rated.role 一并写，数据形状同迁移回填后的冷站种子。"""
        self.su.execute("UPDATE device SET rated = '{\"role\": \"main\"}' WHERE id = %s", (device_id,))
        self.su.execute("INSERT INTO energy_meter (device_id, station_id, is_total) SELECT id, station_id, true FROM device WHERE id = %s "
                        "ON CONFLICT (device_id) DO UPDATE SET is_total = true", (device_id,))

    # ---------- 请求 ----------
    def req(self, who, method, path, **kw):
        """每次新开一个客户端：并发用例里几个线程同时发请求，不共用。who = None → 不带会话。"""
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def gw(self, sid=None, **cols):
        gid = f"gw-r{uuid.uuid4().hex[:6]}"
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source) VALUES (%s, %s, %s, '测试网关', %s, %s)",
                        (gid, self.tenant, sid or self.sid, cols.get("status", "pending"), cols.get("config_source", "db")))
        return gid

    def bus(self, gid, driver="modbus_rtu", params=None):
        code = f"b{uuid.uuid4().hex[:5]}"
        r = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/buses",
                     json={"code": code, "driver": driver, "params": params or {"link": "tcp", "host": "sim", "port": 5021}})
        self.assertEqual(r.status_code, 201, r.text)
        return code

    def asset(self, agent=None, mid=None):
        aid = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", mid or self.mid, f"zz-{uuid.uuid4().hex[:10]}")[0]
        self.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (agent or self.agent_a, aid))
        self.assets.append(aid)
        return aid

    def assign(self, gid=None, bus=None, unit=None, sid=None, customer=False, **kw):
        """配入一台电表（真实接口），返回接口的设备对象。不给网关 = 没接网关的被测设备。"""
        body = {"code": f"r{uuid.uuid4().hex[:6]}", "name": "测试电表", **kw}
        if customer:
            body["customer"] = {"model_id": self.mid, "sn": f"zz-c-{uuid.uuid4().hex[:8]}"}
        else:
            body.setdefault("asset_id", self.asset())
        if gid:
            body.update(gateway_id=gid, bus=bus, conn={"unit_id": unit})
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{sid or self.sid}/config-devices", json=body)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def remove(self, d, who="platform-admin", reason="测试移出"):
        return self.req(who, "POST", f"/api/admin/config-devices/{d['id']}/remove", json={"confirm": d["code"], "reason": reason})

    def removed(self, *a, **kw):
        """配入再移出，返回 (设备对象, 移出前的台账 id)。"""
        d = self.assign(*a, **kw)
        r = self.remove(d)
        self.assertEqual((r.status_code, r.json().get("status")), (200, "retired"), r.text)
        return d, d["asset_id"]

    def restore(self, d, who="platform-admin", **body):
        return self.req(who, "POST", f"/api/admin/config-devices/{d['id'] if isinstance(d, dict) else d}/restore", json=body)

    def prev(self, d, who="platform-admin"):
        """项目设备列表里这台（已移出）设备那一行的 prev_asset。"""
        r = self.req(who, "GET", f"/api/admin/projects/{self.sid}/config-devices", params={"status": "retired", "page_size": 100})
        self.assertEqual(r.status_code, 200, r.text)
        return next(x for x in r.json()["items"] if x["id"] == d["id"])["prev_asset"]

    # ---------- 库快照 ----------
    def snap(self):
        """被拒的请求不许动的东西。测试库是独占的，台账 / 履历 / 操作日志 / 配置版本直接看全表。"""
        rows = lambda sql, *a: self.su.execute(sql, a).fetchall()   # noqa: E731
        return (rows("SELECT id, status, bus_id, asset_id, conn, profile_id FROM device WHERE station_id = ANY(%s) ORDER BY id", self.stations),
                rows("SELECT id, status, station_id, device_id, agent_id, sn FROM device_asset ORDER BY id"),
                rows("SELECT count(*), max(id) FROM device_asset_event"),
                rows("SELECT count(*), max(id) FROM audit_log WHERE action LIKE %s", "device_config.%"),
                rows("SELECT count(*), max(id) FROM gateway_config"),
                rows("SELECT id, ended_at, closed_at FROM alarm WHERE station_id = ANY(%s) ORDER BY id", self.stations),
                rows("SELECT count(*) FROM point WHERE device_id IN (SELECT id FROM device WHERE station_id = ANY(%s))", self.stations))

    def rejected(self, call, status, code, has=None):
        before = self.snap()
        r = call()
        self.assertEqual((r.status_code, r.json().get("code")), (status, code), r.text)
        self.assertEqual(self.snap(), before, "被拒的请求不能改库")
        if has:
            self.assertIn(has, str(r.json()["detail"]))
        return r

    @staticmethod
    def outcome(r):
        """(状态码, 错误码)；成功时错误码为 None（成功响应里的 code 是位号）。"""
        return r.status_code, (r.json().get("code") if r.status_code >= 400 else None)

    def dev(self, did):
        return self.q("SELECT d.status, b.code, d.asset_id, d.conn FROM device d LEFT JOIN gateway_bus b ON b.id = d.bus_id WHERE d.id = %s", did)

    def asset_row(self, aid):
        return self.q("SELECT status, station_id, device_id, ownership FROM device_asset WHERE id = %s", aid)

    def audits(self, did, action="device_config.restore"):
        return self.su.execute("SELECT station_id, agent_id, detail FROM audit_log WHERE action = %s AND target_id = %s ORDER BY id",
                               (action, str(did))).fetchall()

    def events(self, did, action):
        return self.su.execute("SELECT asset_id, from_status, to_status, detail FROM device_asset_event WHERE device_id = %s AND action = %s "
                               "ORDER BY id", (did, action)).fetchall()

    # ---------- 并发：另一个连接扮演评估线程拿着站锁 ----------
    @contextmanager
    def station_locked(self, sid):
        with self.su.transaction():
            diag_task.lock_alarm_eval(self.su, sid)
            yield

    def wait_queued(self, sid, n):
        """等到库里确实有 n 个会话在排这个站的锁（请求已经走到拿锁那一步）。"""
        sql = ("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = %s AND objid = %s AND objsubid = 2 AND NOT granted")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.su.execute(sql, (diag_task.ALARM_STATION_LOCK, sid)).fetchone()[0] >= n:
                return
            time.sleep(0.05)
        self.fail(f"没有等到 {n} 个请求去排这个站的告警评估锁")

    @contextmanager
    def audit_blocked(self):
        """另一个连接锁住操作日志表（挡写不挡读）：请求会停在写审计那一步，这时校验都过了、该拿的行锁都拿着、还没提交。
        用它把一个请求停在「事务进行中」，再发第二个，看第二个是不是真的在等第一个（不靠站锁排队的那几把行锁）。"""
        with self.su.transaction():
            self.su.execute("LOCK TABLE audit_log IN SHARE MODE")
            yield

    def wait_blocked(self, n, *threads):
        """等到库里有 n 个会话在等锁。threads 里有线程已经结束也返回（没等锁就跑完了，由后面的断言判对错）。"""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.q("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")[0] >= n:
                return
            if any(not t.is_alive() for t in threads):
                return
            time.sleep(0.05)
        self.fail(f"没有等到 {n} 个请求在等锁")

    def staged(self, hold, *calls):
        """在 hold（一个拿着锁的上下文）里依次发出几个请求，每发一个都等它卡在锁上（或跑完）再发下一个；放锁后收齐响应。"""
        out, ts = [None] * len(calls), []
        try:
            with hold:
                for i, call in enumerate(calls):
                    t = threading.Thread(target=lambda i=i, call=call: out.__setitem__(i, call()))
                    t.start()
                    ts.append(t)
                    self.wait_blocked(i + 1, t)
        finally:
            for t in ts:
                t.join(30)
        self.assertFalse(any(t.is_alive() for t in ts), "放锁后请求应该都结束（没有互相等死）")
        return out

    def race(self, sid, *calls):
        """站锁被占着时依次发出几个请求（每个都确认排上了队再发下一个），放锁后收齐结果。返回各请求的响应，顺序同 calls。"""
        out, ts = [None] * len(calls), []
        try:
            with self.station_locked(sid):
                for i, call in enumerate(calls):
                    t = threading.Thread(target=lambda i=i, call=call: out.__setitem__(i, call()))
                    t.start()
                    ts.append(t)
                    self.wait_queued(sid, i + 1)
        finally:
            for t in ts:
                t.join(30)
        self.assertFalse(any(t.is_alive() for t in ts), "放锁后请求应该都结束（没有互相等死）")
        return out

    # ================= 正常路径 =================
    def test_roundtrip_platform_device(self):
        """移出 → 移回（平台硬件）：设备对象和移出前逐字段相同，原台账装回，履历 install、审计各一条；不提交版本、不下发。
        钉的是：UPDATE 里的 status / bus_id / asset_id（少写哪个，对应字段就对不上）、台账装回、audit 带 station_id、
        草稿对最新版本的判断（移出后没再提交新版本就移回 → config_pending = false；移出后提交过新版本 → true。
        网关从没提交过版本 → true，见 test_config_pending_edge_cases）。"""
        gid = self.gw()
        bus = self.bus(gid)
        d = self.assign(gid, bus, 1)
        other = self.assign(gid, bus, 2)
        v1 = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/configs", json={"note": "首版"}).json()
        listing = lambda st: sorted(x["code"] for x in self.req(   # noqa: E731
            "platform-admin", "GET", f"/api/admin/projects/{self.sid}/config-devices?status={st}&gateway_id={gid}").json()["items"])
        on_bus = lambda: {b["code"]: b["devices"] for b in self.req(   # noqa: E731
            "platform-admin", "GET", f"/api/admin/gateways/{gid}/device-config").json()["buses"]}[bus]
        pts = lambda: self.su.execute("SELECT key, status, expected_interval_s FROM point WHERE device_id = %s ORDER BY key", (d["id"],)).fetchall()   # noqa: E731
        points_before = pts()
        self.assertEqual((listing("active"), on_bus()), (sorted([d["code"], other["code"]]), 2))

        self.assertEqual(self.remove(d).status_code, 200)
        self.assertEqual((self.dev(d["id"])[:3], self.asset_row(d["asset_id"])[:3]), (("retired", None, None), ("allocated", None, None)))
        self.assertEqual((listing("active"), listing("retired"), on_bus()), ([other["code"]], [d["code"]], 1))
        self.assertEqual(self.audits(d["id"], "device_config.remove")[-1][2]["bus"], bus)     # 移出时记下原来挂哪条总线

        r = self.restore(d, bus=bus, reason="误移出")
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual({k: out[k] for k in d}, d)                          # 位号、名称、状态、台账、SN、总线、地址、覆盖、点表版本都回来了
        self.assertEqual((out["config_pending"], out["draft"]["cfg_version"], out["latest"]["seq"]), (False, v1["cfg_version"], 1))
        self.assertEqual(self.asset_row(d["asset_id"])[:3], ("installed", self.sid, d["id"]))
        self.assertEqual((listing("active"), listing("retired"), on_bus()), (sorted([d["code"], other["code"]]), [], 2))
        self.assertEqual(pts(), points_before)
        ev = self.events(d["id"], "install")
        self.assertEqual(len(ev), 2)                                           # 配入一条、移回一条
        self.assertEqual((ev[1][:3], ev[1][3]), ((d["asset_id"], "allocated", "installed"),
                                                 {"device_code": d["code"], "restore": True, "reason": "误移出"}))
        (st, ag, det), = self.audits(d["id"])
        self.assertEqual((st, ag), (self.sid, self.agent_a))                   # 带了 station_id：按项目筛操作日志筛得到
        self.assertEqual(det, {"code": d["code"], "bus": bus, "conn": {"unit_id": 1}, "asset_id": d["asset_id"], "asset_source": "original",
                               "restored_from": d["asset_id"], "reason": "误移出"})
        # 只改草稿：没有新的配置版本，没有下发任务，期望版本没动
        self.assertEqual(self.q("SELECT count(*) FROM gateway_config WHERE gateway_id = %s", gid)[0], 1)
        self.assertEqual(self.q("SELECT count(*) FROM gateway_config_push WHERE gateway_id = %s", gid)[0], 0)
        self.assertEqual(self.q("SELECT desired_config_id FROM gateway WHERE id = %s", gid)[0], None)

        # 移出后提交过新版本（网关那边已经不采它了）再移回：草稿和最新版本不同 → 提示还要提交版本并下发
        self.assertEqual(self.remove(d).status_code, 200)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/configs", json={}).json()["seq"], 2)
        out = self.restore(d, bus=bus).json()
        self.assertEqual((out["status"], out["config_pending"], out["latest"]["seq"]), ("active", True, 2))
        self.assertEqual(out["draft"]["cfg_version"], v1["cfg_version"])

    def test_customer_device_gets_new_ledger_record(self):
        """客户自有设备移出即报废（终态）：移回时新建一条客户台账（SN = 新资产编码），原来那条仍是报废、原 SN 还在它上面；带 asset_id → 409。
        由服务商管理员在自己名下的项目上操作（同移出的权限）。钉的是 _restore_asset 的客户分支：没有它，移回会去改已报废的台账，被触发器拒掉。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, old = self.removed(gid, bus, 1, customer=True)
        old_sn = self.q("SELECT sn FROM device_asset WHERE id = %s", old)[0]
        self.assertEqual(self.asset_row(old), ("scrapped", None, None, "customer"))
        x1 = self.asset()
        self.rejected(lambda: self.restore(d, "agent_demo", bus=bus, asset_id=x1), 409, "asset_unavailable", "客户自有设备")
        # 带的恰好是原台账 id、或根本不存在的 id：同样 409（不能静默忽略后新建台账）
        for who in ("agent_demo", "platform-admin"):
            self.rejected(lambda who=who: self.restore(d, who, bus=bus, asset_id=old), 409, "asset_unavailable", "客户自有设备")
        self.rejected(lambda: self.restore(d, "agent_demo", bus=bus, asset_id=2 ** 40), 409, "asset_unavailable", "客户自有设备")

        r = self.restore(d, "agent_demo", bus=bus)
        self.assertEqual(r.status_code, 200, r.text)
        new = r.json()["asset_id"]
        self.assertNotEqual(new, old)
        self.assertEqual(self.asset_row(new), ("installed", self.sid, d["id"], "customer"))
        self.assertEqual(self.q("SELECT sn = asset_code, sn_source, agent_id, model_id FROM device_asset WHERE id = %s", new),
                         (True, "platform", self.agent_a, self.mid))
        self.assertEqual((self.asset_row(old), self.q("SELECT sn FROM device_asset WHERE id = %s", old)[0]),
                         (("scrapped", None, None, "customer"), old_sn))
        (aid, frm, to, det), = self.events(d["id"], "register")[1:]            # 第一条是配入时登记的
        self.assertEqual((aid, frm, to), (new, None, "installed"))
        self.assertEqual(det, {"device_code": d["code"], "restore": True, "reason": "", "customer": True, "restored_from": old})
        self.assertEqual(self.audits(d["id"])[0][2]["asset_source"], "customer_new")
        self.assertEqual((r.json()["sn"], r.json()["asset_code"]), (r.json()["asset_code"], self.q("SELECT asset_code FROM device_asset WHERE id = %s", new)[0]))

    def test_device_without_gateway(self):
        """没接网关的被测设备：不带 bus 移回；带了 → 422。响应里没有草稿信息（config_pending = null）。钉的是 elif body.bus 那个分支。"""
        d, aid = self.removed()
        self.rejected(lambda: self.restore(d, bus="rs485-a"), 422, "config_invalid", "没接网关")
        r = self.restore(d)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["status"], r.json()["bus"], r.json()["config_pending"], r.json()["draft"]), ("active", None, None, None))
        self.assertEqual(self.asset_row(aid)[:3], ("installed", self.sid, d["id"]))

    def test_dashboards_recover(self):
        """看板取数对照移出前：移出后这台表不在站点设备清单、电表测点、网关在用设备数里，历史曲线里标「已移出」；移回后和移出前完全一样。
        钉的是 status 改回 active（各处的 IN_USE 条件只看它）。"""
        sid = self.new_station(self.agent_a)
        gid = self.gw(sid)
        bus = self.bus(gid)
        d = self.assign(gid, bus, 1, sid=sid)
        st = {"id": sid, "code": self.q("SELECT code FROM station WHERE id = %s", sid)[0], "name": "测试站·设备移回", "tz": "Asia/Shanghai",
              "tenant_id": self.tenant}

        def views():
            with api._cache_lock:
                api._cache.clear()
            meta = api._station_meta(self.su, sid)
            return (sorted(x["code"] for x in meta["devices"]), meta["status"], sorted(api._meter_points(self.su, sid, "p_total")),
                    [(g["device"], g["retired"]) for g in api.history_points(st)["groups"] if g["device"] != "site"],
                    self.q(f"SELECT {api.PENDING_SQL} FROM station s WHERE s.id = %s", sid)[0])

        before = views()
        self.assertEqual((before[0], len(before[2]), before[3]), ([d["code"]], 1, [(d["code"], False)]))
        self.assertEqual(self.remove(d).status_code, 200)
        gone = views()
        self.assertEqual((gone[0], gone[2], gone[3]), ([], [], [(d["code"], True)]))
        self.assertEqual(self.restore(d, bus=bus).status_code, 200)
        self.assertEqual(views(), before)

    # ================= 权限 / 越权 =================
    def test_permissions_same_as_remove(self):
        """和移出同一套：开关关（设成 0，或环境变量根本没设 = 缺省）404、未登录 401、客户侧五个账号（租户管理员 / 管理员 / 运维员 / 巡查员 / AI 巡检）403、
        别的服务商的设备对服务商管理员是 404（不泄露存在）、服务商拿别家服务商名下的硬件来换 → 404。全部不改库。
        钉的是 _scope（能力 devices 写 + 开关）和 _device 里的 _visible。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, aid = self.removed(gid, bus, 1)
        with mock.patch.dict(os.environ, {"PROJECT_DEVICE_CONFIG": "0"}):
            self.rejected(lambda: self.restore(d, bus=bus), 404, "not_found")
        with mock.patch.dict(os.environ):                                      # 缺省关：变量没设，带平台管理员会话也是 404
            del os.environ["PROJECT_DEVICE_CONFIG"]
            self.rejected(lambda: self.restore(d, bus=bus), 404, "not_found")
        self.rejected(lambda: self.restore(d, None, bus=bus), 401, "not_authenticated")
        for who in ("demo-admin", "east", "demo-operator", "viewer", "ai-agent"):
            with self.subTest(who=who):
                r = self.rejected(lambda who=who: self.restore(d, who, bus=bus), 403, mock.ANY)
                self.assertEqual(r.status_code, self.remove(d, who).status_code)      # 和移出一个结果
        # 乙站（别的服务商名下）一台已移出的设备：平台看得到，agent_demo 看不到
        sid_b = self.new_station(self.agent_b)
        did_b = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by, status) "
                       "VALUES (%s, %s, 'zz-b1', '乙站电表', 'meter', 'db', 'retired') RETURNING id", self.tenant, sid_b)[0]
        self.rejected(lambda: self.restore(did_b, "agent_demo"), 404, "not_found")
        self.rejected(lambda: self.req("agent_demo", "POST", f"/api/admin/config-devices/{did_b}/remove", json={"confirm": "zz-b1"}),
                      404, "not_found")
        self.rejected(lambda: self.restore(did_b), 409, "asset_unavailable", "找不到")     # 平台看得到：没有移出履历 → 要带 asset_id
        # 服务商带别家服务商名下的硬件
        x2 = self.asset(self.agent_b)
        self.rejected(lambda: self.restore(d, "agent_demo", bus=bus, asset_id=x2), 404, "not_found")
        self.rejected(lambda: self.restore(d, "agent_demo", bus=bus, asset_id=2 ** 40), 404, "not_found")
        self.assertEqual(self.restore(d, "agent_demo", bus=bus).status_code, 200)       # 自己名下的项目可以
        self.assertEqual(self.audits(d["id"])[0][:2], (self.sid, self.agent_a))

    def test_mixed_role_account(self):
        """混合角色账号：服务商甲的管理员，同时在乙站（服务商乙名下）只是巡查员。乙站的设备对它一律 404，库不变。
        99c 归属触发器不许平台侧账号有客户侧角色，这里跳过触发器造出来（同 tests/test_alarm_people_db.py 的 mix 账号）。
        钉的是 _visible 里「服务商管理员只认名下项目」那一段，分三层：
        1. 读接口（乙站的项目设备列表）：读能力巡查员也有，乙站会并进这个账号的可见站，这时只有 _visible 的服务商判断挡着 → 404。
           把那一段换成 return True，这一条变 200。
        2. 移回 / 移出（写接口）：写能力只有 agent_admin 这个角色有，乙站本来就不在写范围的可见站里，404 来自 sc.sees_station。
           「别的服务商的设备 404」（test_permissions_same_as_remove）也是这个原因，所以它们杀不掉上面那个变异。
        3. 写接口上真正轮到 _visible 的服务商判断的情况：范围算出来的时候乙站还在名下、拿到设备行锁时已经换了服务商。
           用一个「可见站里还留着乙站」的范围对象模拟 → 404。把那一段换成 return True，这一条变 409（走到了台账检查）。"""
        sid_b = self.new_station(self.agent_b)
        did_b = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by, status) "
                       "VALUES (%s, %s, 'zz-mix1', '乙站电表', 'meter', 'db', 'retired') RETURNING id", self.tenant, sid_b)[0]
        uid = self.q("INSERT INTO users (tenant_id, login, display_name) VALUES (NULL, %s, '混合角色') RETURNING id", f"zz-rs-mix-{self.tag}")[0]
        self.addCleanup(self.su.execute, "DELETE FROM users WHERE id = %s", (uid,))     # user_scopes、会话跟着级联删
        self.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, agent_id) VALUES (%s, NULL, 'agent_admin', %s)", (uid, self.agent_a))
        with self.su.transaction():
            self.su.execute("SET LOCAL session_replication_role = replica")
            self.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, 'viewer', %s)",
                            (uid, self.tenant, sid_b))
        tok = self.tokens["mix"] = self.auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                        (self.auth.token_hash(tok), uid))
        with self.pool.connection() as c:                                      # 账号确实是混合的：读范围里有乙站，写范围里没有
            P = authz.load(c, {"id": uid, "login": f"zz-rs-mix-{self.tag}", "display_name": "混合角色", "tenant_id": None})
        ro, rw = P.admin_scope("devices"), P.admin_scope("devices", True)
        self.assertEqual((ro.kind, ro.sees_station(sid_b), rw.kind, rw.sees_station(sid_b), rw.sees_station(self.sid)),
                         ("agent", True, "agent", False, True))
        lst = lambda sid: self.req("mix", "GET", f"/api/admin/projects/{sid}/config-devices")   # noqa: E731
        self.assertEqual(lst(self.sid).status_code, 200)
        with self.subTest("读接口"):
            r = self.rejected(lambda: lst(sid_b), 404, "not_found")
            self.assertNotIn("zz-mix1", r.text)
        self.assertEqual([x["code"] for x in self.req("platform-admin", "GET", f"/api/admin/projects/{sid_b}/config-devices").json()["items"]],
                         ["zz-mix1"])
        self.rejected(lambda: self.restore(did_b, "mix"), 404, "not_found")
        self.rejected(lambda: self.req("mix", "POST", f"/api/admin/config-devices/{did_b}/remove", json={"confirm": "zz-mix1"}), 404, "not_found")
        stale = authz.AdminScope(feature="devices", access="rw", kind="agent", station_ids=frozenset({self.sid, sid_b}),
                                 agent_ids=frozenset({self.agent_a}), tenant_ids=frozenset(), roles=frozenset({"agent_admin"}))
        with self.subTest("写接口，范围过期"), mock.patch.object(devcfg, "_scope", return_value=stale):
            self.rejected(lambda: self.restore(did_b, "agent_demo"), 404, "not_found")

    def test_agent_does_not_learn_fate_of_lost_hardware(self):
        """项目设备列表里，原硬件已不在服务商名下的那一行，prev_asset 对服务商只说「已不在本服务商名下」，不给状态；平台管理员看得到现状。
        原硬件还在自己名下只是在维修：是自己的硬件，带原台账 id 照常说明状态。移回本身见 test_agent_cannot_see_original_hardware_always_auto_new。
        钉的是 _dev_row 里服务商的那个分支：去掉它，服务商就能看到「维修中」「已报废」。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, orig = self.removed(gid, bus, 1)
        move = lambda status, agent: self.su.execute("UPDATE device_asset SET status = %s, agent_id = %s WHERE id = %s", (status, agent, orig))   # noqa: E731
        move("repair", self.agent_a)
        self.rejected(lambda: self.restore(d, "agent_demo", bus=bus, asset_id=orig), 409, "asset_unavailable", "维修中")
        self.assertEqual(self.prev(d, "agent_demo")["state_name"], "维修中")
        for status, agent in (("in_stock", None), ("allocated", self.agent_b), ("repair", self.agent_b), ("scrapped", self.agent_b)):
            with self.subTest(status=status):
                move(status, agent)
                self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/assets/{orig}").status_code, 404)
                pv = self.prev(d, "agent_demo")
                self.assertEqual((pv["state"], pv["status"], pv["state_name"]), ("elsewhere", None, "已不在本服务商名下"))
                self.assertEqual(self.prev(d)["status"], status)                                             # 平台管理员看得到现状

    def hidden_cells(self, gid, bus, start):
        """五台同项目、同型号、同服务商（甲）的已移出设备，原硬件都已不在甲名下：在库 / 装在乙的项目上 / 乙名下维修中 / 已报废 / 已分配给乙。
        返回 [(状态名, 设备, 原台账 id)]。"""
        sid_b = self.new_station(self.agent_b)
        out = []
        for i, name in enumerate(("in_stock", "installed", "repair", "scrapped", "allocated")):
            d, o = self.removed(gid, bus, start + i)
            self.su.execute("UPDATE device_asset SET status = 'in_stock', agent_id = NULL WHERE id = %s", (o,))
            if name == "installed":                                            # 分给乙、装到乙的项目上（走真实接口）
                self.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (self.agent_b, o))
                self.assign(sid=sid_b, asset_id=o)
            elif name != "in_stock":
                self.su.execute("UPDATE device_asset SET status = %s, agent_id = %s WHERE id = %s", (name, self.agent_b, o))
            self.assertEqual(self.q("SELECT status FROM device_asset WHERE id = %s", o)[0], name)
            out.append((name, d, o))
        return out

    @staticmethod
    def same_shape(j):
        """移回响应去掉每台设备 / 每条新台账各自的值（id、位号、名称、地址、资产编码、SN、草稿版本号），剩下的五格应该一模一样。"""
        j = {k: v for k, v in j.items() if k not in ("id", "code", "name", "conn", "asset_id", "asset_code", "sn", "created_at", "updated_at")}
        if isinstance(j.get("draft"), dict):
            j["draft"] = {k: v for k, v in j["draft"].items() if k != "cfg_version"}
        j.pop("latest", None)
        return json.dumps(j, sort_keys=True, ensure_ascii=False)

    def test_agent_cannot_see_original_hardware_always_auto_new(self):
        """决策 8：服务商看不见原硬件（不在其名下）时，不带 asset_id 一律按型号新建，不看状态——在库、装在别家、别家维修中、已报废、
        已分配给别家五格都 200，响应除了新台账和设备各自的值完全一样；服务商看得见的履历、操作日志、项目设备列表都不带原硬件的状态，
        平台管理员在操作日志 platform_only 里看得到「原硬件不可见、自动新建、原台账 id、当时状态」。
        带原台账 id → 404（同设备库），五格同一句；型号已停用 → 409，五格同一句（公共 409 与原硬件状态无关）。
        钉的是 _restore_asset 的 hidden：去掉它，在库 / 装在别家两格回到 409。"""
        gid = self.gw()
        bus = self.bus(gid)
        cells = self.hidden_cells(gid, bus, 30)
        b_name = self.q("SELECT name FROM agent WHERE id = %s", self.agent_b)[0]
        with self.subTest("带原台账 id → 404"):
            seen = {self.rejected(lambda d=d, o=o: self.restore(d, "agent_demo", bus=bus, asset_id=o), 404, "not_found").text
                    for _, d, o in cells}
            self.assertEqual(len(seen), 1, seen)
            five = json.loads(next(iter(seen)))
        with self.subTest("不存在 / 看不见的 asset_id 和看不见的原台账 id 同一个 404"):
            # 同一接口里分辨不出「原硬件看不见」和「没有这台 / 不是你的」：状态码、错误码、文案完全一样（改了 hidden 那句 404 的文案这条失败）
            missing = self.q("SELECT coalesce(max(id), 0) + 100000 FROM device_asset")[0]
            other = self.asset(self.agent_b)                                   # 乙名下、甲看不见、也不是哪台的原硬件
            _, d0, _o = cells[0]
            for aid in (missing, other):
                r = self.rejected(lambda aid=aid: self.restore(d0, "agent_demo", bus=bus, asset_id=aid), 404, "not_found")
                self.assertEqual((r.status_code, r.json()["code"], r.json()["detail"]), (404, five["code"], five["detail"]))
        with self.subTest("型号已停用 → 409，五格同一句"):
            self.su.execute("UPDATE device_model SET status = 'retired' WHERE id = %s", (self.mid,))
            try:
                seen = {self.rejected(lambda d=d: self.restore(d, "agent_demo", bus=bus), 409, "asset_unavailable", "型号已停用").text
                        for _, d, _o in cells}
            finally:
                self.su.execute("UPDATE device_model SET status = 'active' WHERE id = %s", (self.mid,))
            self.assertEqual(len(seen), 1, seen)
        shapes = set()
        for name, d, o in cells:
            with self.subTest(status=name):
                pv = self.prev(d, "agent_demo")
                self.assertEqual((pv["state"], pv["status"]), ("elsewhere", None))
                before = self.q("SELECT status, agent_id, station_id, device_id, sn, updated_at FROM device_asset WHERE id = %s", o)
                r = self.restore(d, "agent_demo", bus=bus, reason="")
                self.assertEqual(r.status_code, 200, r.text)
                aid = r.json()["asset_id"]
                self.assets.append(aid)
                self.assertEqual(self.q("SELECT status, agent_id, station_id, device_id, sn, updated_at FROM device_asset WHERE id = %s", o),
                                 before)                                                   # 原硬件那条不动
                shapes.add(self.same_shape(r.json()))
                for leak in ("在库", "维修中", "已报废", "已安装", name, b_name):
                    self.assertNotIn(leak, r.text)
                ev = self.su.execute("SELECT action, from_status, to_status, detail FROM device_asset_event WHERE asset_id = %s", (aid,)).fetchall()
                self.assertEqual(ev, [("register", None, "installed", {"device_code": d["code"], "restore": True, "reason": "", "auto": True,
                                                                        "restored_from": o})])
                det = self.audits(d["id"])[-1][2]
                self.assertEqual((det["asset_source"], det["restored_from"], det["platform_only"]),
                                 ("platform_new", o, {"original_hidden": True, "auto": True, "original_asset_id": o, "original_status": name}))
                logs = lambda who: self.req(who, "GET", "/api/admin/audit", params={"target_type": "device", "target_id": str(d["id"]),   # noqa: E731
                                                                                    "action": "device_config.restore"}).json()["items"]
                self.assertNotIn("platform_only", logs("agent_demo")[0]["detail"])
                self.assertEqual(logs("platform-admin")[0]["detail"]["platform_only"]["original_status"], name)
                since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
                csv_of = lambda who: self.req(who, "GET", "/api/admin/audit/export", params={   # noqa: E731
                    "since": since, "target_type": "device", "target_id": str(d["id"]), "action": "device_config.restore"})
                ra, rp = csv_of("agent_demo"), csv_of("platform-admin")
                self.assertEqual((ra.status_code, rp.status_code), (200, 200), (ra.text, rp.text))
                self.assertIn(d["code"], ra.text)                              # 服务商导出里确实有这一行
                for key in ("platform_only", "original_status"):
                    self.assertNotIn(key, ra.text)                             # 导出出口同样裁掉（删掉导出那里的 _hide_note 这条失败）
                    self.assertIn(key, rp.text)
        self.assertEqual(len(shapes), 1, shapes)

    def test_agent_own_hardware_and_customer_not_hidden(self):
        """服务商看得见原硬件（在自己名下）时照决策 7：装到自己另一台设备上 → 409（说明现状，不新建）；维修中 / 已报废 → 新建，没有 platform_only。
        客户自有设备不走 hidden：新建客户台账（customer_new），带 asset_id 照旧 409「客户自有」而不是 404。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, o = self.removed(gid, bus, 40)
        self.assign(gid, bus, 41, asset_id=o)                                  # 装到了自己的另一台设备上
        self.rejected(lambda: self.restore(d, "agent_demo", bus=bus), 409, "asset_unavailable", "已安装」（实物可能还在用，不自动新建台账）")
        for i, status in enumerate(("repair", "scrapped")):
            dx, ox = self.removed(gid, bus, 42 + i)
            self.su.execute("UPDATE device_asset SET status = %s WHERE id = %s", (status, ox))
            r = self.restore(dx, "agent_demo", bus=bus, reason="")
            self.assert_auto_new(dx, ox, r, "")
            self.assertNotIn("platform_only", self.audits(dx["id"])[-1][2])
        c = self.removed(gid, bus, 45, customer=True)[0]
        self.rejected(lambda: self.restore(c, "agent_demo", bus=bus, asset_id=c["asset_id"]), 409, "asset_unavailable", "客户自有")
        r = self.restore(c, "agent_demo", bus=bus)
        det = self.audits(c["id"])[-1][2]
        self.assertEqual((r.status_code, det["asset_source"], "platform_only" in det), (200, "customer_new", False), r.text)
        self.assets.append(r.json()["asset_id"])

    def test_draft_model_restores_normally(self):
        """移回时型号只拦已停用（retired）：设备挂的是草稿型号（存量老设备回填时挂的）→ 照常按型号新建台账（平台硬件报修、客户自有两种）。
        钉的是 register() 里 status = 'retired' 的条件（改回 <> 'active' 这条变 409）。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, o = self.removed(gid, bus, 50)
        c = self.removed(gid, bus, 51, customer=True)[0]
        self.su.execute("UPDATE device_asset SET status = 'repair' WHERE id = %s", (o,))
        self.su.execute("UPDATE device_model SET status = 'draft' WHERE id = %s", (self.mid,))
        try:
            self.assert_auto_new(d, o, self.restore(d, bus=bus, reason=""), "")
            r = self.restore(c, bus=bus)
            self.assertEqual((r.status_code, self.audits(c["id"])[-1][2]["asset_source"]), (200, "customer_new"), r.text)
            self.assets.append(r.json()["asset_id"])
        finally:
            self.su.execute("UPDATE device_model SET status = 'active' WHERE id = %s", (self.mid,))

    # ================= 冲突 / 状态 =================
    def test_state_conflicts(self):
        """在用的设备 409、不存在 404、YAML 管理的设备和 YAML 管理的网关 409。钉的是 _device(retired=True) 的三个判断和 _writable_gw。"""
        gid = self.gw()
        bus = self.bus(gid)
        d = self.assign(gid, bus, 1)
        self.rejected(lambda: self.restore(d, bus=bus), 409, "state_changed", "已在项目里")
        self.rejected(lambda: self.restore(2 ** 40, bus=bus), 404, "not_found")
        ygw = self.gw(config_source="yaml")
        ins = ("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by, status, gateway_id) "
               "VALUES (%s, %s, %s, '测试', 'meter', %s, 'retired', %s) RETURNING id")
        y1 = self.q(ins, self.tenant, self.sid, f"y{uuid.uuid4().hex[:6]}", "yaml", None)[0]
        y2 = self.q(ins, self.tenant, self.sid, f"y{uuid.uuid4().hex[:6]}", "db", ygw)[0]
        self.rejected(lambda: self.restore(y1), 409, "yaml_managed")
        self.rejected(lambda: self.restore(y2, bus="rs485-a"), 409, "yaml_managed")

    def test_bus_and_address_checks(self):
        """总线必填（移出时清掉了）、总线不存在 / 已删 / 协议不匹配 422；地址被后来的设备占了 422（写明被谁占），带新地址成功。
        钉的是：body.bus 必填、_bus、_check_cfg、_addr_conflict 各一行。顺带验证 bus_delete 的实际行为：已移出的设备挡不住删总线。"""
        gid = self.gw()
        bus, bus2, lora = self.bus(gid), self.bus(gid), self.bus(gid, "lorawan_ug65", {"host": "ug65", "port": 1883})
        d, _ = self.removed(gid, bus2, 1)
        self.rejected(lambda: self.restore(d), 422, "config_invalid", "要选总线")
        self.rejected(lambda: self.restore(d, bus="no-such-bus"), 422, "config_invalid", "没有总线")
        self.rejected(lambda: self.restore(d, bus=lora), 422, "config_invalid", "协议")
        self.rejected(lambda: self.restore(d, bus=bus, conn={"unit_id": 999}), 422, "config_invalid", "unit_id")
        self.rejected(lambda: self.restore(d, bus=bus, extra=1), 422, "validation_failed")
        # 原总线上只有这台已移出的设备 → 可以删；删了之后拿原总线移回 → 422
        r = self.req("platform-admin", "DELETE", f"/api/admin/gateways/{gid}/buses/{bus2}")
        self.assertEqual(r.status_code, 200, r.text)
        self.rejected(lambda: self.restore(d, bus=bus2), 422, "config_invalid", "没有总线")
        # 移出后，新设备占了同一条总线的同一个地址
        taker = self.assign(gid, bus, 1)
        self.rejected(lambda: self.restore(d, bus=bus), 422, "config_invalid", taker["code"])
        r = self.restore(d, bus=bus, conn={"unit_id": 7})
        self.assertEqual((r.status_code, r.json().get("bus"), r.json().get("conn")), (200, bus, {"unit_id": 7}), r.text)
        self.assertEqual(self.dev(d["id"])[1::2], (bus, {"unit_id": 7}))

    def test_pinned_profile_version(self):
        """钉住的点表版本：移出期间被停用 → 照样移回；是草稿 → 422。钉的是 _profile(..., keep=原版本)。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, _ = self.removed(gid, bus, 1)
        new = lambda status: self.q(   # noqa: E731
            "INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at) "
            "SELECT model_id, variant_id, (SELECT max(version) + 1 FROM model_profile WHERE model_id = %s), transport, content, %s, now() "
            "FROM model_profile WHERE id = %s RETURNING id", self.mid, status, d["profile_id"])[0]
        draft, old = new("draft"), new("published")
        self.su.execute("UPDATE device SET profile_id = %s WHERE id = %s", (draft, d["id"]))
        try:
            self.rejected(lambda: self.restore(d, bus=bus), 422, "config_invalid", "点表版本")
        finally:
            self.su.execute("UPDATE device SET profile_id = %s WHERE id = %s", (old, d["id"]))
            self.su.execute("DELETE FROM model_profile WHERE id = %s", (draft,))
        self.profiles.append(old)                                              # 设备还钉着它，等 clean() 删完设备再删
        self.su.execute("UPDATE model_profile SET status = 'retired' WHERE id = %s", (old,))
        # 移出期间有测点行被手工删了：移回按点表补回来（钉的是移回里的 _precreate_points，正常情况下它是空操作）
        npts = lambda: self.q("SELECT count(*) FROM point WHERE device_id = %s", d["id"])[0]   # noqa: E731
        want = npts()
        self.su.execute("DELETE FROM point WHERE id = (SELECT min(id) FROM point WHERE device_id = %s)", (d["id"],))
        self.assertEqual(npts(), want - 1)
        r = self.restore(d, bus=bus)
        self.assertEqual((r.status_code, r.json().get("profile_id")), (200, old), r.text)
        self.assertEqual(npts(), want)

    def test_original_hardware_unavailable(self):
        """原硬件报修、报废、分给了别的服务商（项目换过服务商）→ 不带 asset_id 时按型号自动新建一条台账记录（P1-09）：
        平台供货、已安装、服务商 = 项目当前的服务商、资产编码由库里生成（KD-<类别前缀>-6 位）、SN = 资产编码；履历 register（restore / auto /
        restored_from），审计 asset_source = platform_new；原硬件那条一点不动。
        原硬件被收回入库、装到了别的设备上 → 不自动新建（实物可能还在现场），不带 asset_id 也 409，提示带 asset_id；库不变。
        带 asset_id 换一台（兼容）：不是已分配 / 不是本项目服务商的 / 型号不同 → 409，合格的 → 成功（履历记 replaces）；
        带的是原台账 id 而原硬件已不可用 → 409 并说明现状（不悄悄换成新记录）。原硬件还能用时不许换。
        钉的是 _restore_asset 里 platform_new 那个分支和 o_auto 的范围（去掉 o_auto 的条件，收回 / 装到别处两种也会新建）和带 asset_id 时的每个判断。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, orig = self.removed(gid, bus, 1)
        spare = self.asset()
        self.rejected(lambda: self.restore(d, bus=bus, asset_id=spare), 409, "asset_unavailable", "仍可用")
        self.rejected(lambda: self.restore(d, bus=bus, asset_id=orig), 409, "asset_unavailable", "仍可用")     # 带的是原台账 id 也一样
        move = lambda aid, status, agent: self.su.execute("UPDATE device_asset SET status = %s, agent_id = %s WHERE id = %s",   # noqa: E731
                                                          (status, agent, aid))
        for unit, (status, agent, word) in enumerate((("in_stock", None, "在库"), ("allocated", self.agent_b, "不属于本项目当前的服务商"),
                                                      ("repair", self.agent_b, "维修中"), ("scrapped", self.agent_b, "已报废")), start=10):
            with self.subTest(status=status):
                dx, ox = self.removed(gid, bus, unit)
                move(ox, "in_stock", None)                                     # 先收回（触发器不许已分配时直接换服务商）
                if status != "in_stock":
                    move(ox, status, agent)
                before = self.q("SELECT status, agent_id, station_id, device_id, sn, updated_at FROM device_asset WHERE id = %s", ox)
                self.rejected(lambda dx=dx, ox=ox, word=word: self.restore(dx, bus=bus, asset_id=ox), 409, "asset_unavailable", word)
                if status == "in_stock":                                       # 收回入库：不自动新建
                    n = self.q("SELECT count(*) FROM device_asset")[0]
                    self.rejected(lambda dx=dx: self.restore(dx, bus=bus), 409, "asset_unavailable", "在库」（实物可能还在用，不自动新建台账），不能装回；可带 asset_id")
                    self.assertEqual((self.q("SELECT count(*) FROM device_asset")[0], self.dev(dx["id"])[0], self.audits(dx["id"])), (n, "retired", []))
                else:
                    self.assert_auto_new(dx, ox, self.restore(dx, bus=bus, reason="原表不能用了"), "原表不能用了")
                self.assertEqual(self.q("SELECT status, agent_id, station_id, device_id, sn, updated_at FROM device_asset WHERE id = %s", ox),
                                 before)                                                   # 原硬件那条不动
        # 原硬件移出后被配到了另一台设备上（已安装）→ 不自动新建，409；带 asset_id 换一台可以
        d2, orig2 = self.removed(gid, bus, 2)
        self.assertEqual(self.assign(gid, bus, 3, asset_id=orig2)["asset_id"], orig2)
        self.rejected(lambda: self.restore(d2, bus=bus, asset_id=orig2), 409, "asset_unavailable", "已安装")
        n = self.q("SELECT count(*) FROM device_asset")[0]
        self.rejected(lambda: self.restore(d2, bus=bus), 409, "asset_unavailable", "已安装」（实物可能还在用，不自动新建台账）")
        self.assertEqual((self.q("SELECT count(*) FROM device_asset")[0], self.dev(d2["id"])[0]), (n, "retired"))
        spare2 = self.asset()
        r = self.restore(d2, bus=bus, asset_id=spare2)
        self.assertEqual((r.status_code, r.json().get("asset_id")), (200, spare2), r.text)
        # 带 asset_id 换一台（原硬件已报废）
        move(orig, "scrapped", self.agent_b)
        in_stock = self.asset()
        self.su.execute("UPDATE device_asset SET status = 'in_stock', agent_id = NULL WHERE id = %s", (in_stock,))
        self.rejected(lambda: self.restore(d, bus=bus, asset_id=in_stock), 409, "asset_unavailable", "已分配")
        x3 = self.asset(self.agent_b)
        self.rejected(lambda: self.restore(d, bus=bus, asset_id=x3), 409, "asset_unavailable", "已分配")
        x4 = self.asset(mid=self.mid2)
        self.rejected(lambda: self.restore(d, bus=bus, asset_id=x4), 409, "asset_unavailable", "型号")
        r = self.restore(d, bus=bus, asset_id=spare, reason="原表已报废")
        self.assertEqual((r.status_code, r.json().get("asset_id")), (200, spare), r.text)
        self.assertEqual((self.asset_row(spare)[:3], self.asset_row(orig)[0]), (("installed", self.sid, d["id"]), "scrapped"))
        self.assertEqual(self.events(d["id"], "install")[-1][3], {"device_code": d["code"], "restore": True, "reason": "原表已报废", "replaces": orig})
        det = self.audits(d["id"])[0][2]
        self.assertEqual((det["asset_id"], det["asset_source"], det["restored_from"]), (spare, "replaced", orig))

    def assert_auto_new(self, d, orig, r, reason):
        """移回按型号自动新建了台账记录：响应、台账、履历、审计四处一致。"""
        self.assertEqual(r.status_code, 200, r.text)
        aid = r.json()["asset_id"]
        self.assets.append(aid)
        self.assertNotEqual(aid, orig)
        row = self.q("SELECT status, station_id, device_id, ownership, agent_id, model_id, sn_source, sn = asset_code, asset_code "
                     "FROM device_asset WHERE id = %s", aid)
        self.assertEqual(row[:8], ("installed", self.sid, d["id"], "platform", self.agent_a, self.mid, "platform", True))
        self.assertRegex(row[8], r"^KD-EM-[0-9A-HJKMNP-TV-Z]{6}$")
        self.assertEqual((r.json()["asset_code"], r.json()["sn"], self.dev(d["id"])[2]), (row[8], row[8], aid))
        ev = self.su.execute("SELECT action, from_status, to_status, detail FROM device_asset_event WHERE asset_id = %s ORDER BY id", (aid,)).fetchall()
        self.assertEqual(ev, [("register", None, "installed", {"device_code": d["code"], "restore": True, "reason": reason, "auto": True,
                                                                "restored_from": orig})])
        det = self.audits(d["id"])[-1][2]
        self.assertEqual((det["asset_id"], det["asset_source"], det["restored_from"]), (aid, "platform_new", orig))

    def test_retired_row_still_holding_asset(self):
        """已移出、但 asset_id 没清、台账也还绑着它的设备行（走接口造不出来，只可能是手工改库把 status 改成 retired）：移回不会写坏数据，
        三种带法各有各的错误码。不带 asset_id → 409 asset_unavailable（没有移出履历，找不到原硬件）；带它自己那台 → 409 asset_unavailable
        （那台是「已安装」不是「已分配」）；带另一台合格的 → 409 already_exists（台账的 device_id 唯一约束：一台设备只能绑一条台账）。
        钉的是 _guard 对唯一约束的转换和前面两个判断的先后。"""
        gid = self.gw()
        bus = self.bus(gid)
        d = self.assign(gid, bus, 1)
        self.su.execute("UPDATE device SET status = 'retired', bus_id = NULL WHERE id = %s", (d["id"],))
        spare = self.asset()
        self.rejected(lambda: self.restore(d, bus=bus), 409, "asset_unavailable", "找不到")
        self.rejected(lambda: self.restore(d, bus=bus, asset_id=d["asset_id"]), 409, "asset_unavailable", "已分配")
        self.rejected(lambda: self.restore(d, bus=bus, asset_id=spare), 409, "already_exists", "device_asset_device_key")

    def test_config_pending_edge_cases(self):
        """config_pending 的另外几种取值，和「提交之后再出错」的处理。
        1. 网关从没提交过版本 → true（latest = null，草稿拼得出来）。钉的是判断里的 latest is None。
        2. 移回已经提交、读草稿时出错 → 仍然 200：设备已移回、审计只有一条，config_pending = true、draft / latest = null，错误记日志。
           钉的是 _draft_latest 外面那层 try：去掉它，用户看到失败、其实已经移回，重试得到 409。
        3. 响应里的设备对象在事务里读：读不出来整个回滚，库不变。钉的是 _dev_out 在事务里的位置。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, aid = self.removed(gid, bus, 1)
        before = self.snap()
        with mock.patch.object(devcfg, "_dev_out", side_effect=RuntimeError("读设备失败")), self.assertRaises(RuntimeError):
            self.restore(d, bus=bus)
        self.assertEqual(self.snap(), before)
        out = self.restore(d, bus=bus).json()
        self.assertEqual((out["status"], out["config_pending"], out["latest"], out["draft"]["ok"], out["draft"]["cfg_version"] is None),
                         ("active", True, None, True, False))

        self.assertEqual(self.remove(d).status_code, 200)
        with mock.patch.object(devcfg, "_draft_latest", side_effect=RuntimeError("读草稿失败")), self.assertLogs("devcfg", "ERROR") as logs:
            r = self.restore(d, bus=bus, reason="读草稿出错")
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual((out["status"], out["bus"], out["config_pending"], out["draft"], out["latest"]), ("active", bus, True, None, None))
        self.assertEqual((self.dev(d["id"])[:3], self.asset_row(aid)[:3]), (("active", bus, aid), ("installed", self.sid, d["id"])))
        self.assertEqual([a[2]["reason"] for a in self.audits(d["id"])], ["", "读草稿出错"])
        self.assertIn(gid, logs.output[0])
        self.rejected(lambda: self.restore(d, bus=bus), 409, "state_changed", "已在项目里")

    def test_config_pending_when_draft_cannot_be_built(self):
        """草稿拼不出配置包（draft.cfg_version = null）：移回照样成功，config_pending = true，草稿的问题清单和最新版本原样带回。
        做法：把提交后读到的草稿结果换成「拼不出来」（最新版本用真的）。钉的是这种情况下的响应（验收标准），不是某一行：
        只删判断里的 draft["cfg_version"] is None 这一项它不会红（None 和最新版本的哈希本来就不相等）；
        把判断改成「草稿拼不出来就不提示」或者把 draft / latest 丢掉，它会红。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, aid = self.removed(gid, bus, 1)
        v1 = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/configs", json={"note": "首版"}).json()
        real = devcfg._draft_latest
        errs = ["设备 x1：总线 rs485-a 上地址重复"]
        with mock.patch.object(devcfg, "_draft_latest", side_effect=lambda c, g: ({"ok": False, "errors": errs, "cfg_version": None}, real(c, g)[1])):
            r = self.restore(d, bus=bus)
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual((out["status"], out["config_pending"], out["draft"], out["latest"]["seq"], out["latest"]["cfg_version"]),
                         ("active", True, {"ok": False, "errors": errs, "cfg_version": None}, v1["seq"], v1["cfg_version"]))
        self.assertEqual((self.dev(d["id"])[:3], self.asset_row(aid)[:3]), (("active", bus, aid), ("installed", self.sid, d["id"])))

    def test_deadlock_rolls_back(self):
        """移回、配入、原位更换各自被判成死锁的牺牲者时（真实并发下谁被选中不由我们定，这里让写审计这一步抛 DeadlockDetected：
        配入、原位更换里它是事务的最后一步；移回在它之后还要在事务里读一次响应用的设备对象，但不再写任何东西。
        三个接口走到这一步时，设备行、台账、履历都已经写了）→ 409 conflict「请重试」，库不变；同一个请求重试成功。
        钉的是三个接口都经过 _guard，而且写入全在那一个事务里。真实的死锁见 test_real_deadlock_assign_vs_restore。"""
        from psycopg import errors as pg_errors
        gid = self.gw()
        bus = self.bus(gid)
        d, _ = self.removed(gid, bus, 1)
        live = self.assign(gid, bus, 2)
        x, y = self.asset(), self.asset()
        calls = {
            "移回": lambda: self.restore(d, bus=bus),
            "配入": lambda: self.req("platform-admin", "POST", f"/api/admin/projects/{self.sid}/config-devices", json={
                "code": f"r{self.tag}dl", "name": "死锁用例", "asset_id": x, "gateway_id": gid, "bus": bus, "conn": {"unit_id": 3}}),
            "原位更换": lambda: self.req("platform-admin", "POST", f"/api/admin/config-devices/{live['id']}/replace", json={"asset_id": y}),
        }
        for name, call in calls.items():
            with self.subTest(name):
                with mock.patch.object(devcfg, "audit", side_effect=pg_errors.DeadlockDetected("deadlock detected")) as m:
                    self.rejected(call, 409, "conflict", "重试")
                self.assertEqual(m.call_count, 1)                              # 确实走到了写审计这一步才抛
                self.assertIn(call().status_code, (200, 201))

    def test_real_deadlock_assign_vs_restore(self):
        """真的让 PostgreSQL 判一次死锁：设备移出后硬件回到「已分配」，一个人点移回、另一个人把这台硬件配成新设备（同一个网关）。
        配入先锁台账行、后锁网关行；移回先锁网关行、后锁台账行。两个请求都要过 _profile 这一步：配入走到这里时已锁台账、还没锁网关，
        移回走到这里时已锁网关、还没锁台账——在这里放一道两方栅栏，两边都到了再一起放行，必然互等，约 1 秒（deadlock_timeout）后
        数据库回滚其中一个。谁被回滚不由我们定，所以断言：恰好一个 409 conflict、另一个成功；失败的那个按它是哪个接口核对没留下任何东西
        （设备行、台账、履历、审计）；成功的那个三处一致；失败方重试得到正常的业务答复（配入：硬件已被对方装上 → 409 asset_unavailable，
        不是 conflict、不是 500，换一台硬件成功；移回：原硬件被装走了，带原台账 id 或不带 asset_id 都 409，带一台备用硬件换上成功）——连接池之后是好的。钉的是 _guard 接 DeadlockDetected 和事务边界。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, orig = self.removed(gid, bus, 1)
        code, spare = f"r{uuid.uuid4().hex[:6]}", self.asset()
        assign = lambda aid: self.req("platform-admin", "POST", f"/api/admin/projects/{self.sid}/config-devices", json={   # noqa: E731
            "code": code, "name": "抢硬件的电表", "asset_id": aid, "gateway_id": gid, "bus": bus, "conn": {"unit_id": 2}})
        counts = lambda: (self.q("SELECT count(*) FROM device_asset_event")[0],   # noqa: E731
                          self.q("SELECT count(*) FROM audit_log WHERE action LIKE 'device_config.%%'")[0])
        before, gate, real = counts(), threading.Barrier(2), devcfg._profile

        def at_profile(*a, **kw):
            gate.wait(10)                                                      # 对方 10 秒没到 → BrokenBarrierError，请求线程报错，用例红
            return real(*a, **kw)

        out = {}
        ts = [threading.Thread(target=lambda k=k, f=f: out.__setitem__(k, f()), daemon=True)
              for k, f in (("assign", lambda: assign(orig)), ("restore", lambda: self.restore(d, bus=bus)))]
        # 收尾：正常情况下两个线程早就结束了，_unstick 什么都不做；万一有线程卡在等锁，由它断连接（test_unstick_frees_stuck_thread 钉这条路）
        self.addCleanup(_unstick, self.su, ts)
        with mock.patch.object(devcfg, "_profile", side_effect=at_profile):
            for t in ts:
                t.start()
            for t in ts:
                t.join(30)
        self.assertFalse(any(t.is_alive() for t in ts), "数据库应该在 deadlock_timeout 后回滚其中一个，两个请求都结束")
        self.assertEqual(sorted(out), ["assign", "restore"], "两个请求线程都应该拿到响应")
        a, r = out["assign"], out["restore"]
        self.assertEqual(sorted((self.outcome(a)[1], self.outcome(r)[1]), key=str), [None, "conflict"], (a.text, r.text))
        self.assertEqual(counts(), (before[0] + 1, before[1] + 1))            # 只有成功的那个写了一条履历、一条审计
        new_dev = lambda: self.q("SELECT count(*) FROM device WHERE station_id = %s AND code = %s", self.sid, code)[0]   # noqa: E731
        if r.status_code == 200:                                               # 配入被回滚：新设备行没有，硬件装回了原设备
            self.assertEqual((a.status_code, "重试" in a.json()["detail"]), (409, True))
            self.assertEqual((new_dev(), self.dev(d["id"])[:3], self.asset_row(orig)[:3], len(self.audits(d["id"]))),
                             (0, ("active", bus, orig), ("installed", self.sid, d["id"]), 1))
            self.rejected(lambda: assign(orig), 409, "asset_unavailable")
            self.assertEqual(assign(spare).status_code, 201)
        else:                                                                  # 移回被回滚：设备还是已移出，硬件装到了新设备上
            self.assertEqual((a.status_code, r.status_code, "重试" in r.json()["detail"]), (201, 409, True))
            self.assertEqual((new_dev(), self.dev(d["id"])[:3], self.asset_row(orig)[:3], self.audits(d["id"])),
                             (1, ("retired", None, None), ("installed", self.sid, a.json()["id"]), []))
            self.rejected(lambda: self.restore(d, bus=bus, asset_id=orig), 409, "asset_unavailable", "已安装")
            self.rejected(lambda: self.restore(d, bus=bus), 409, "asset_unavailable", "不自动新建")   # 原硬件被装走了：不按型号新建
            r2 = self.restore(d, bus=bus, asset_id=spare)                      # 带 asset_id 换一台
            self.assertEqual((r2.status_code, self.audits(d["id"])[-1][2]["asset_source"]), (200, "replaced"), r2.text)

    def test_unstick_frees_stuck_thread(self):
        """并发用例的收尾真的管用：让一个线程用连接池里的连接先锁住台账 x、再去等一把本用例一直拿着的行锁（台账 y），它一定卡住。
        等 0.3 秒它还活着 → 调 _unstick：恰好断掉 1 个连接，线程结束，x 上的锁放开（NOWAIT 立刻拿得到，之前拿不到）；
        同一个库里另一条开着事务不动、但不属于本测试类连接池的连接不受影响；连接池之后还能用。钉的是 _unstick 的断连接语句和它的筛选范围。"""
        import psycopg
        from psycopg import errors as pg_errors
        x, y = self.asset(), self.asset()
        lock = "SELECT 1 FROM device_asset WHERE id = %s FOR UPDATE"
        bystander = psycopg.connect(DSN)                                       # 没有 autocommit：发过一句之后就是「开着事务不动」
        self.addCleanup(bystander.close)
        bystander.execute("SELECT 1")
        held, err = threading.Event(), []

        def worker():
            try:
                with self.pool.connection() as c, c.transaction():
                    c.execute(lock, (x,))
                    held.set()
                    c.execute(lock, (y,))                                      # 卡在这里：y 被主线程的事务锁着
            except Exception as e:                                             # 连接被断时的报错记下来给断言看
                err.append(e)
        t = threading.Thread(target=worker, daemon=True)
        self.addCleanup(_unstick, self.su, [t])                                # 用例中途失败也别把锁留给后面的清理
        with self.su.transaction():
            self.su.execute(lock, (y,))
            t.start()
            self.assertTrue(held.wait(5), "线程应该先锁到台账 x")
            t.join(0.3)
            self.assertTrue(t.is_alive(), "线程应该卡在等台账 y 的锁")
            with self.assertRaises(pg_errors.LockNotAvailable), self.su.transaction():
                self.su.execute(lock + " NOWAIT", (x,))                        # 收尾前：x 被卡住的线程锁着
            self.assertEqual(_unstick(self.su, [t], wait=5), 1)
            self.assertFalse(t.is_alive(), "连接被断后线程应该报错结束")
            self.assertEqual(len(err), 1, err)
            self.assertIsInstance(err[0], psycopg.OperationalError)
            self.su.execute(lock + " NOWAIT", (x,))                            # 收尾后：立刻拿得到，不用等
        self.assertEqual(bystander.execute("SELECT 2").fetchone()[0], 2)       # 别的连接没被断
        self.assertEqual(self.req("platform-admin", "GET", f"/api/admin/projects/{self.sid}/config-devices").status_code, 200)
        self.assertEqual(_unstick(self.su, [t]), 0)                            # 线程都结束后再调：不发语句

    def test_project_changed_agent(self):
        """项目换了服务商：原硬件还分配在原服务商名下 → 不装回，按型号新建一条台账记录，服务商 = 项目当前的（P1-09）；
        硬要装回原台账（带它的 id）→ 409。项目换回原服务商后，另一台在原服务商名下移出的设备又能直接装回原硬件。
        钉的是「服务商 = 项目当前服务商」这个条件（读的是锁住的 station 行）。"""
        sid = self.new_station(self.agent_a)
        (d, orig), (d2, orig2) = self.removed(sid=sid), self.removed(sid=sid)
        self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (self.agent_b, sid))
        self.rejected(lambda: self.restore(d, asset_id=orig), 409, "asset_unavailable", "不属于本项目当前的服务商")
        r = self.restore(d)
        self.assertEqual(r.status_code, 200, r.text)
        self.assets.append(r.json()["asset_id"])
        self.assertEqual((self.q("SELECT agent_id, ownership FROM device_asset WHERE id = %s", r.json()["asset_id"]), self.asset_row(orig)[0],
                          self.audits(d["id"])[-1][2]["asset_source"]), ((self.agent_b, "platform"), "allocated", "platform_new"))
        self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (self.agent_a, sid))
        r = self.restore(d2)
        self.assertEqual((r.status_code, r.json()["asset_id"], self.audits(d2["id"])[-1][2]["asset_source"]), (200, orig2, "original"), r.text)

    def test_meter_guards(self):
        """被测设备已有另一块在用电表 → 409；本站已有在用的总进线表时移回旧总表不带确认 → 409 multi_total_confirm（列出现有总表），
        带 confirm_multi_total 放行（多路进线，审计记下当时已有的总表）；把挡路的那块移出后不用确认。
        （守卫只看挡路的电表在不在用，不看被测设备自己的状态。）测试里直接写列造数据。钉的是 _meter_conflict 的两条查询。"""
        sid = self.new_station(self.agent_a)
        mach = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, 'zz-c1', '测试空压机', 'compressor') "
                      "RETURNING id", self.tenant, sid)[0]
        m1, m2 = self.assign(sid=sid), self.assign(sid=sid)
        self.su.execute("UPDATE device SET measures_device_id = %s WHERE id = %s", (mach, m1["id"]))
        self.assertEqual(self.remove(m1).status_code, 200)
        self.su.execute("UPDATE device SET measures_device_id = %s WHERE id = %s", (mach, m2["id"]))     # 换上了新电表
        r = self.rejected(lambda: self.restore(m1), 409, "meter_conflict", m2["code"])
        self.assertIn("zz-c1", r.json()["detail"])
        self.assertEqual(self.remove(m2).status_code, 200)                                                # 挡路的电表移出后放行
        self.assertEqual(self.restore(m1).status_code, 200)

        main_old, main_new = self.assign(sid=sid), self.assign(sid=sid)
        self.set_total(main_old["id"])
        self.assertEqual(self.remove(main_old).status_code, 200)
        self.set_total(main_new["id"])
        r = self.rejected(lambda: self.restore(main_old), 409, "multi_total_confirm")
        self.assertEqual((r.json()["detail"], r.json()["total_meters"]),
                         (f"本项目已有总表 {main_new['code']}，多路进线请确认后再设", [main_new["code"]]))
        self.rejected(lambda: self.restore(main_old, confirm_multi_total=False), 409, "multi_total_confirm")
        self.assertEqual(self.restore(main_old, confirm_multi_total=True).status_code, 200)
        self.assertEqual(self.audits(main_old["id"])[-1][2]["multi_total"], [main_new["code"]])
        self.assertEqual(self.remove(main_old).status_code, 200)
        self.assertEqual(self.remove(main_new).status_code, 200)
        self.assertEqual(self.restore(main_old).status_code, 200)                                         # 没有在用总表：不用确认
        self.assertNotIn("multi_total", self.audits(main_old["id"])[-1][2])

    # ================= 告警 =================
    def test_alarms_not_reopened_and_next_round_reevaluates(self):
        """完整的评估轮次（同 Worker.run_alarms）：设备断数开告警 → 移出（关掉）→ 移回：接口本身不重开那条、也不新开；
        下一轮评估按现状新开一条「测点无数据」，开始时间不早于移回时刻，被关掉的那条仍是关闭的。钉的是：移回不碰告警表、status 改回后评估重新看它。"""
        from newco import diag
        sid = self.new_station(self.agent_a)
        code = self.q("SELECT code FROM station WHERE id = %s", sid)[0]
        gid = self.gw(sid, status="active")
        self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) "
                        "VALUES (%s, %s, %s, 1, 1, 1, now())", (self.tenant, gid, uuid.uuid4()))     # 网关在线：测点无数据才会判
        bus = self.bus(gid)
        d = self.assign(gid, bus, 1, sid=sid)
        state = {"last": {}, "first": {}}

        def run_round(t):
            with self.su.transaction():
                ctx = diag_task.station_ctx(self.su, self.tenant, code)
                opened = diag_task.open_alarms(self.su, ctx)
                active = diag.eval_alarms(diag_task.alarm_snapshot(self.su, ctx, RULES, None), RULES)
                diag_task.apply_alarms(self.su, ctx, active, opened, state["last"], t, RULES, state["first"], merge_window_s=600)

        alarms = lambda: self.su.execute("SELECT id, rule, ended_at IS NULL, close_note, started_at FROM alarm WHERE station_id = %s "   # noqa: E731
                                         "AND subject = %s ORDER BY id", (sid, d["code"])).fetchall()
        run_round(1000.0)
        (a0, rule, is_open, _, _), = alarms()
        self.assertEqual((rule, is_open), ("point_stale", True))
        self.assertEqual(self.remove(d).status_code, 200)
        run_round(1100.0)
        closed = alarms()
        self.assertEqual([(x[0], x[2], x[3]) for x in closed], [(a0, False, devcfg.REMOVED_NOTE)])

        t0 = self.q("SELECT now()")[0]
        self.assertEqual(self.restore(d, bus=bus).status_code, 200)
        self.assertEqual(alarms(), closed)                                    # 移回本身：不重开、不新开
        run_round(2000.0)
        after = alarms()
        self.assertEqual([(x[0], x[2], x[3]) for x in after[:1]], [(a0, False, devcfg.REMOVED_NOTE)])
        self.assertEqual([(x[1], x[2]) for x in after[1:]], [("point_stale", True)])
        self.assertGreaterEqual(after[1][4], t0)

    # ================= 并发 =================
    def test_restore_waits_for_running_evaluation(self):
        """评估一轮进行中（另一个连接拿着站锁）时发移回：请求排在站锁后面等着，等的时候没有锁设备行（先站锁、后设备行，同移出；
        反过来会和评估新开告警时的外键检查互相等），设备状态也没改；这一轮结束后才完成。钉的是 lock_alarm_eval 那一行和它的位置。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, _ = self.removed(gid, bus, 1)
        got = {}
        t = threading.Thread(target=lambda: got.update(r=self.restore(d, bus=bus)))
        try:
            with self.station_locked(self.sid):
                t.start()
                self.wait_queued(self.sid, 1)
                self.assertTrue(t.is_alive(), "评估拿着站锁时移回应该等着")
                self.assertEqual(self.su.execute("SELECT status FROM device WHERE id = %s FOR UPDATE NOWAIT", (d["id"],)).fetchone()[0], "retired")
        finally:
            if t.ident is not None:
                t.join(20)
        self.assertFalse(t.is_alive(), "评估那一轮结束后移回应该完成")
        self.assertEqual((got["r"].status_code, got["r"].json()["status"]), (200, "active"), got["r"].text)

    def test_two_restores_of_same_device(self):
        """同一台设备两个移回同时到：只成一个，另一个 409「已在项目里」；履历、审计各只有一条。钉的是 _device 里对状态的判断（在行锁之后）。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, aid = self.removed(gid, bus, 1)
        a, b = self.race(self.sid, lambda: self.restore(d, bus=bus), lambda: self.restore(d, bus=bus, reason="第二个"))
        self.assertEqual(sorted(map(self.outcome, (a, b)), key=str), [(200, None), (409, "state_changed")], (a.text, b.text))
        self.assertEqual((len(self.events(d["id"], "install")), len(self.audits(d["id"]))), (2, 1))     # 配入一条 + 移回一条
        self.assertEqual((self.dev(d["id"])[:3], self.asset_row(aid)[:3]), (("active", bus, aid), ("installed", self.sid, d["id"])))

    def test_remove_and_restore_interleaved(self):
        """同一台设备的移回和移出同时到：两个请求排队生效，不会互相等死；最后设备、台账、总线三处一致，并且等于后生效的那个请求的结果。
        钉的是两个接口同一个拿锁顺序（站锁 → 设备行 → 网关行 → 台账行）。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, aid = self.removed(gid, bus, 1)
        rs, rm = self.race(self.sid, lambda: self.restore(d, bus=bus), lambda: self.remove(d))
        self.assertEqual(rs.status_code, 200, rs.text)
        self.assertIn(self.outcome(rm), ((200, None), (409, "state_changed")), rm.text)
        want = (("retired", None, None), ("allocated", None, None)) if rm.status_code == 200 else \
            (("active", bus, aid), ("installed", self.sid, d["id"]))
        self.assertEqual((self.dev(d["id"])[:3], self.asset_row(aid)[:3]), want)

    def test_two_devices_same_address_restored_concurrently(self):
        """两台已移出、地址相同的设备同时移回同一条总线：只成一台，另一台 422（写明被先成的那台占用）；总线上这个地址只有一台在用。
        两个请求锁的是不同的设备行，靠站锁（和网关行锁）排队，后到的在锁之后才查地址。钉的是 _addr_conflict 查在拿锁之后。"""
        gid = self.gw()
        bus = self.bus(gid)
        d1, _ = self.removed(gid, bus, 5)
        d2, _ = self.removed(gid, bus, 5)                                      # d1 已移出，地址 5 空出来了，才配得进去
        a, b = self.race(self.sid, lambda: self.restore(d1, bus=bus), lambda: self.restore(d2, bus=bus))
        self.assertEqual(sorted(map(self.outcome, (a, b)), key=str), [(200, None), (422, "config_invalid")], (a.text, b.text))
        won, lost = (d1, b) if a.status_code == 200 else (d2, a)
        self.assertIn(won["code"], lost.json()["detail"])
        self.assertEqual(self.su.execute("SELECT d.code FROM device d JOIN gateway_bus g ON g.id = d.bus_id WHERE g.gateway_id = %s "
                                         "AND d.status = 'active' AND d.conn->>'unit_id' = '5'", (gid,)).fetchall(), [(won["code"],)])
        self.assertEqual(len(self.audits(d1["id"])) + len(self.audits(d2["id"])), 1)

    def test_restore_and_assign_race_for_same_address(self):
        """移回和配入抢同一条总线的同一个地址（配入不拿站锁，这两个请求不靠站锁排队）：配入停在提交前（地址已经占上、还没提交），
        这时发移回：移回必须在网关行锁上等配入提交，之后才查地址 → 422（写明被配入的那台占用）。只有一台在用。
        钉的是移回里 _gateway(..., lock=True)：不锁网关行的话，移回查地址时看不到没提交的那台，两个都成功，同一地址两台设备。"""
        gid = self.gw()
        bus = self.bus(gid)
        d, _ = self.removed(gid, bus, 9)
        code, x = f"r{uuid.uuid4().hex[:6]}", self.asset()
        assign = lambda: self.req("platform-admin", "POST", f"/api/admin/projects/{self.sid}/config-devices", json={   # noqa: E731
            "code": code, "name": "抢地址的电表", "asset_id": x, "gateway_id": gid, "bus": bus, "conn": {"unit_id": 9}})
        a, r = self.staged(self.audit_blocked(), assign, lambda: self.restore(d, bus=bus))
        self.assertEqual((self.outcome(a), self.outcome(r)), ((201, None), (422, "config_invalid")), (a.text, r.text))
        self.assertIn(code, r.json()["detail"])
        self.assertEqual(self.su.execute("SELECT d.code FROM device d JOIN gateway_bus g ON g.id = d.bus_id WHERE g.gateway_id = %s "
                                         "AND d.status = 'active' AND d.conn->>'unit_id' = '9'", (gid,)).fetchall(), [(code,)])
        self.assertEqual((self.dev(d["id"])[:3], self.audits(d["id"])), (("retired", None, None), []))

    def test_two_stations_claim_same_spare_concurrently(self):
        """两个站各有一台设备要移回、原硬件都已收回，两边同时带同一台备用硬件（不同的站，不靠站锁排队）：第一个停在提交前，
        第二个必须在台账行锁上等它，等到之后重读到「已安装」→ 409 asset_unavailable；备用硬件只装了一次。
        钉的是 _restore_asset 里台账行的 FOR UPDATE：没有它，第二个按没提交前的「已分配」通过检查，要靠触发器兜底，报出来的是别的错误码。"""
        s1, s2 = self.new_station(self.agent_a), self.new_station(self.agent_a)
        (d1, o1), (d2, o2) = self.removed(sid=s1), self.removed(sid=s2)
        self.su.execute("UPDATE device_asset SET status = 'in_stock', agent_id = NULL WHERE id = ANY(%s)", ([o1, o2],))
        spare = self.asset()
        a, b = self.staged(self.audit_blocked(), lambda: self.restore(d1, asset_id=spare), lambda: self.restore(d2, asset_id=spare))
        self.assertEqual((self.outcome(a), self.outcome(b)), ((200, None), (409, "asset_unavailable")), (a.text, b.text))
        self.assertEqual((self.asset_row(spare)[:3], self.dev(d2["id"])[0], len(self.events(d2["id"], "install")), self.audits(d2["id"])),
                         (("installed", s1, d1["id"]), "retired", 1, []))

    def test_restore_waits_for_agent_change(self):
        """项目正在换服务商（另一个事务改了 station 行、还没提交）时发移回：移回在 station 行的共享锁上等它提交，读到新的服务商
        → 原硬件还分配在原服务商名下，不装回，按型号新建一条台账（服务商 = 新服务商），原硬件不动。钉的是读服务商那一句的 FOR SHARE：
        没有它，移回按旧服务商把原硬件装回去，换服务商那边提交后，这台硬件就装在了一个已经不归它服务商的项目上。"""
        sid = self.new_station(self.agent_a)
        d, orig = self.removed(sid=sid)
        got = {}
        t = threading.Thread(target=lambda: got.update(r=self.restore(d)))
        try:
            with self.su.transaction():
                self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (self.agent_b, sid))
                t.start()
                self.wait_blocked(1, t)
        finally:
            if t.ident is not None:
                t.join(30)
        self.assertFalse(t.is_alive())
        self.assertEqual(self.outcome(got["r"]), (200, None), got["r"].text)
        new = got["r"].json()["asset_id"]
        self.assets.append(new)
        self.assertEqual((self.dev(d["id"])[0], self.asset_row(orig)[:3], self.audits(d["id"])[-1][2]["asset_source"],
                          self.q("SELECT agent_id FROM device_asset WHERE id = %s", new)[0]),
                         ("active", ("allocated", None, None), "platform_new", self.agent_b))

    def test_two_main_meters_restored_concurrently(self):
        """两块已移出的总表同时移回：都不带确认 → 只成一块，另一块 409 multi_total_confirm（看到了先成的那块）；都带确认 → 两块都成。
        两个请求锁的是不同的设备行，靠站锁排队；没有站锁的话各自查的时候都看不到对方，会一起通过。钉的是移回里的 lock_alarm_eval。"""
        for confirm, want, n in ((False, [(200, None), (409, "multi_total_confirm")], 1), (True, [(200, None), (200, None)], 2)):
            with self.subTest(confirm=confirm):
                sid = self.new_station(self.agent_a)
                m1, m2 = self.assign(sid=sid), self.assign(sid=sid)
                for m in (m1, m2):
                    self.assertEqual(self.remove(m).status_code, 200)
                for m in (m1, m2):
                    self.set_total(m["id"])
                a, b = self.race(sid, lambda: self.restore(m1, confirm_multi_total=confirm),
                                 lambda: self.restore(m2, confirm_multi_total=confirm))
                self.assertEqual(sorted(map(self.outcome, (a, b)), key=str), want)
                self.assertEqual(self.q("SELECT count(*) FROM device d JOIN energy_meter em ON em.device_id = d.id "
                                        "WHERE d.station_id = %s AND d.status = 'active' AND em.is_total", sid)[0], n)

    def test_restore_total_conflict_reads_energy_meter_only(self):
        """移回时的总表冲突只认 energy_meter.is_total（P1-13a），造数时每块表只写一种来源。
        只有 rated.role = main、没有 is_total 行的表：不算总表，同站另有在用的总表也能移回（200）；
        有 is_total 行、没有 rated.role 的表：是总表，同站已有在用的总表 → 409（不带确认）。钉的是移回接口里读 IS_TOTAL 的那句查询。"""
        sid = self.new_station(self.agent_a)
        live, old_rated, old_total = self.assign(sid=sid), self.assign(sid=sid), self.assign(sid=sid)
        self.su.execute("INSERT INTO energy_meter (device_id, station_id, is_total) VALUES (%s, %s, true)", (live["id"], sid))
        for m in (old_rated, old_total):
            self.assertEqual(self.remove(m).status_code, 200)
        self.su.execute("UPDATE device SET rated = '{\"role\": \"main\"}' WHERE id = %s", (old_rated["id"],))
        self.su.execute("INSERT INTO energy_meter (device_id, station_id, is_total) VALUES (%s, %s, true)", (old_total["id"], sid))
        self.rejected(lambda: self.restore(old_total), 409, "multi_total_confirm", live["code"])
        self.assertEqual(self.restore(old_rated).status_code, 200)


if __name__ == "__main__":
    unittest.main()
