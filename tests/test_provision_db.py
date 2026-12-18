"""开通包清单和作废（开关 GATEWAY_PROVISION）。库用例照 test_mqttauth 的 GatewayRegistryDbTest 搭。"""
import datetime as dt
import json
import os
import threading
import time
import unittest
from unittest import mock

import test_mqttauth as TM

from newco import api_admin_gateways as G
from newco import audit, mqttauth

URL = "/api/admin/gateway-provisions"
ADMIN = "platform-admin"


@unittest.skipUnless(TM.DSN, "没有 TEST_DB_DSN")
class ProvisionDbTest(TM.GatewayRegistryDbTest):
    ROLES = {**TM.GatewayRegistryDbTest.ROLES, "zz-pv-site_manager": "site_manager", "zz-pv-operator": "operator", "zz-pv-viewer": "viewer"}

    @classmethod
    def setUpClass(cls):
        import psycopg
        with psycopg.connect(TM.DSN, autocommit=True) as su:
            sid, ten = su.execute("SELECT id, tenant_id FROM station WHERE code = 'st-demo-02'").fetchone()
            for login, role in cls.ROLES.items():
                if login.startswith("zz-pv-"):
                    uid = su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES (%s, %s, %s) RETURNING id", (ten, login, login)).fetchone()[0]
                    su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, %s, %s)", (uid, ten, role, sid))
        super().setUpClass()
        cls.env2 = mock.patch.dict(os.environ, {"GATEWAY_PROVISION": "1"})
        cls.env2.start()

    @classmethod
    def tearDownClass(cls):
        cls.env2.stop()
        cls.su.execute("DELETE FROM auth_session WHERE user_id IN (SELECT id FROM users WHERE login LIKE 'zz-pv-%')")
        cls.su.execute("DELETE FROM users WHERE login LIKE 'zz-pv-%'")
        super().tearDownClass()

    def issue(self, gid):
        r = self.req(ADMIN, "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid})
        self.assertEqual(r.status_code, 200, r.text[:200])

    def revoke(self, gid, who=ADMIN, confirm=None):
        return self.req(who, "POST", f"/api/admin/gateways/{gid}/credentials/revoke", json={"confirm_id": confirm or gid})

    def page(self, **p):
        r = self.req(ADMIN, "GET", URL, params={"page_size": 100, **p})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def row(self, gid):
        return next(x for x in self.page(q=gid)["items"] if x["id"] == gid)

    def batch(self, gid, at):
        self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) "
                        "SELECT tenant_id, id, gen_random_uuid(), 1, 1, 1, %s FROM gateway WHERE id = %s", (at, gid))

    def seen(self, gid, after_s):
        self.su.execute("SELECT record_gateway_ip(%s, '203.0.113.7', now() + make_interval(secs => %s))", (gid, after_s))

    def test_switch_off(self):
        gid = self.register()["id"]
        with mock.patch.dict(os.environ, {"GATEWAY_PROVISION": "0"}):
            self.assertEqual(self.req(ADMIN, "GET", URL).status_code, 404)
            self.assertEqual(self.revoke(gid).status_code, 404)
            self.assertEqual(self.req(ADMIN, "POST", f"/api/admin/gateways/{gid}/credentials/revoke", json={}).status_code, 404)   # 不先回 422
            off = self.req(ADMIN, "GET", "/api/admin/me").text
        with mock.patch.dict(os.environ):
            del os.environ["GATEWAY_PROVISION"]   # 没配 = 关
            self.assertEqual(self.req(ADMIN, "GET", "/api/admin/me").text, off)
        on = self.req(ADMIN, "GET", "/api/admin/me").json()
        # 合并前（main 5ad1aba6）同一账号的完整响应，写死在这里；比的是正文，键的顺序也算
        ro = {"overview", "audit", "twin_models"}
        caps = ["overview", "agents", "projects", "users", "devices", "gateways", "audit", "licenses", "models", "registry", "twin_models", "twin_layout",
                "alarms", "maintenance", "settings", "brand", "account"]
        base = {
            "username": ADMIN, "display_name": "平台管理员", "tenant_id": None, "roles": ["platform_admin"],
            "scopes": [{"role": "platform_admin", "role_name": "平台管理员", "kind": "platform", "tenant_id": None, "org_unit": None, "station": None, "label": "全部（整个平台）"}],
            "role": "platform_admin", "role_name": "平台管理员", "customer_side": False,
            "caps": {k: {"access": "ro" if k in ro else "rw", "scope": "self" if k == "account" else "platform"} for k in caps},
            "features": {"project_device_config": False, "energy_config": False, "ai_chat": False, "model_spec": False, "project_stage_flow": False}}
        self.assertEqual(off, json.dumps(base, ensure_ascii=False, separators=(",", ":")))
        self.assertIs(on["features"].pop("gateway_provision"), True)
        self.assertEqual(on, base)                # 除了这一个键，别的都不动

    def test_platform_only(self):
        gid = self.register()["id"]
        self.issue(gid)
        for who in self.ROLES:
            if who != ADMIN:
                self.assertEqual((self.req(who, "GET", URL).status_code, self.revoke(gid, who).status_code), (403, 403), who)
        self.assertEqual(self.row(gid)["state"], "waiting")

    def test_six_states(self):
        ids = [self.register()["id"] for _ in range(6)]
        none, waiting, used, data, gone, off = ids
        for g in ids[1:]:
            self.issue(g)
        now = dt.datetime.now(dt.timezone.utc)
        self.seen(used, 90)
        self.seen(waiting, 3)                                  # 见下面 batch(waiting)：旧网关在重载前重连了一次
        self.batch(data, now + dt.timedelta(seconds=90))       # 没有连接日志，只有数据
        self.batch(waiting, now + dt.timedelta(seconds=30))    # 重载那一分钟里旧连接送来的，不算
        self.assertEqual(self.revoke(gone).status_code, 200)
        self.assertEqual(self.req(ADMIN, "POST", f"/api/admin/gateways/{off}/disable", json={"confirm_id": off}).status_code, 200)
        self.assertEqual([self.row(g)["state"] for g in ids], ["none", "waiting", "in_use", "in_use", "revoked", "disabled"])
        static = next(iter(sorted(G.LEGACY_STATIC)))
        self.assertEqual(self.row(static)["state"], "static")
        r = self.row(gone)
        self.assertEqual((r["issued_by"], r["revoked_by"], r["state_name"]), (ADMIN, ADMIN, "已作废"))
        self.assertIsNotNone(r["revoked_at"])
        self.assertIsNone(self.row(none)["issued_at"])
        self.assertIsNotNone(self.row(used)["first_seen_at"])
        self.assertIsNotNone(self.row(data)["last_data_at"])
        self.assertIsNone(self.row(none)["last_data_at"])
        # 重置之后旧的连接时间不算数；再连上才算
        self.su.execute("UPDATE gateway SET last_ip_at = now() - interval '1 day' WHERE id = %s", (used,))
        self.assertEqual(self.row(used)["state"], "waiting")
        # 默认排序：已生成未上线在前；筛选、计数
        p = self.page()
        st = [x["state"] for x in p["items"]]
        self.assertEqual(st, sorted(st, key=lambda s: s != "waiting"))
        w = [x["issued_at"] for x in p["items"] if x["state"] == "waiting"]
        self.assertEqual(w, sorted(w, reverse=True))
        self.assertEqual(sum(p["counts"].values()), p["total"])
        self.assertTrue(p["mqtt_db_auth"])
        f = self.page(state="revoked,none")
        self.assertEqual({x["state"] for x in f["items"]}, {"revoked", "none"})
        self.assertEqual((f["counts"], f["total"]), (p["counts"], p["counts"]["revoked"] + p["counts"]["none"]))
        self.assertEqual(self.page(station_id=self.sid)["total"], self.q("SELECT count(*) FROM gateway WHERE station_id = %s", self.sid))
        self.assertEqual(self.req(ADMIN, "GET", URL, params={"state": "nope"}).status_code, 400)

    def test_real_reset_goes_back_to_waiting(self):
        gid = self.register()["id"]
        self.issue(gid)
        self.seen(gid, 90)
        first = self.row(gid)
        self.assertEqual(first["state"], "in_use")
        self.su.execute("UPDATE gateway SET last_ip_at = now() WHERE id = %s", (gid,))
        self.issue(gid)            # 重置：旧账号连上过不算
        r = self.row(gid)
        self.assertEqual((r["state"], r["revoked_at"], r["first_seen_at"]), ("waiting", None, first["first_seen_at"]))
        self.assertGreater(r["issued_at"], first["issued_at"])
        self.su.execute("UPDATE gateway SET last_ip_at = NULL WHERE id = %s", (gid,))
        self.seen(gid, 90)
        self.assertEqual(self.row(gid)["state"], "in_use")

    def test_no_secret_in_responses(self):
        gid = self.register()["id"]
        self.issue(gid)
        h = self.q("SELECT secret_hash FROM gateway_credential WHERE gateway_id = %s", gid)
        for text in (self.req(ADMIN, "GET", URL, params={"page_size": 100}).text, self.revoke(gid).text):
            self.assertIn(gid, text)
            for bad in ("$7$", h, '"secret_hash"', '"password"'):
                self.assertNotIn(bad, text)

    def test_revoke(self):
        gid = self.register()["id"]
        self.issue(gid)
        with self.pool.connection() as c:
            self.assertIn(gid, [g["id"] for g in mqttauth.load(c)])
        self.assertEqual(self.revoke(gid, confirm="gw-other").status_code, 400)
        r = self.revoke(gid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["lifecycle"], r.json()["broker_sync"]["ok"]), ("pending", True))
        self.assertIs(self.req(ADMIN, "GET", URL).json()["broker_ok"], True)
        self.assertIsNotNone(self.q("SELECT revoked_at FROM gateway_credential WHERE gateway_id = %s", gid))
        with self.pool.connection() as c:
            self.assertNotIn(gid, [g["id"] for g in mqttauth.load(c)])
        for f in ("passwd", "acl"):
            self.assertNotIn(gid, (self.dir / f).read_text())
        rows = self.su.execute("SELECT actor_login, station_id, detail FROM audit_log WHERE action = 'gateway.credential.revoke' AND target_id = %s", (gid,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0][0], rows[0][1], rows[0][2]["from"], rows[0][2]["to"]), (ADMIN, self.sid, "active", "pending"))
        self.assertNotIn("$7$", json.dumps(rows[0][2]))
        self.assertEqual(self.revoke(gid).status_code, 409)    # 没有有效账号
        self.issue(gid)                                        # 作废后能重新生成
        self.assertEqual(self.row(gid)["state"], "waiting")

    def test_revoke_disabled_stays_disabled(self):
        gid = self.register()["id"]
        self.issue(gid)
        self.req(ADMIN, "POST", f"/api/admin/gateways/{gid}/disable", json={"confirm_id": gid})
        self.assertEqual(self.revoke(gid).json()["lifecycle"], "disabled")
        self.assertEqual(self.req(ADMIN, "POST", f"/api/admin/gateways/{gid}/enable", json={"confirm_id": gid}).json()["lifecycle"], "pending")   # 旧密码不会跟着回来

    def test_revoke_conflicts(self):
        never, gid = self.register()["id"], self.register()["id"]
        self.issue(gid)
        self.assertEqual(self.revoke(never).status_code, 409)
        r = self.revoke(sorted(G.LEGACY_STATIC)[0])
        self.assertEqual((r.status_code, r.json()["code"]), (409, "conflict"))   # 不能说成「没有有效账号」：它用 .env 密码还能连
        self.assertEqual(self.revoke("gw-not-there").status_code, 404)
        with mock.patch.dict(os.environ, {"MQTT_DB_AUTH": "0"}):
            self.assertEqual(self.revoke(gid).json()["code"], "not_enabled")
            self.assertFalse(self.page()["mqtt_db_auth"])
        self.assertIsNone(self.q("SELECT revoked_at FROM gateway_credential WHERE gateway_id = %s", gid))

    def test_revoke_twice_at_once(self):
        gid = self.register()["id"]
        self.issue(gid)
        out, go = [], threading.Barrier(2)

        def one():
            go.wait()
            out.append(self.client.post(f"/api/admin/gateways/{gid}/credentials/revoke", json={"confirm_id": gid},
                                        headers={"cookie": f"{self.auth.COOKIE}={self.tokens[ADMIN]}"}).status_code)
        self.client.cookies.clear()
        ts = [threading.Thread(target=one) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(out), [200, 409])
        self.assertEqual(self.q("SELECT count(*) FROM audit_log WHERE action = 'gateway.credential.revoke' AND target_id = %s", gid), 1)

    def test_revoke_started_before_a_reset_finished(self):
        """作废的事务先开始、重置先拿到锁并提交：新凭据的签发时间晚于作废事务的 now()，不能撞库约束变成 500。"""
        gid = self.register()["id"]
        self.issue(gid)
        real, once = G._platform, []

        def slow(c, request):
            sc = real(c, request)
            if request.url.path.endswith("/revoke") and not once:
                once.append(1)
                t = threading.Thread(target=self.issue, args=(gid,))
                t.start()
                t.join(10)
            return sc
        with mock.patch.object(G, "_platform", slow):
            r = self.revoke(gid)
        self.assertEqual((r.status_code, once), (200, [1]), r.text)
        self.assertEqual(self.q("SELECT count(*) FROM gateway_credential WHERE gateway_id = %s AND revoked_at IS NULL", gid), 0)

    def test_reset_started_before_another_reset_finished(self):
        """两次重置撞在一起：先开始的那次后拿到锁，它签发的才是最新一条，清单、作废都要认它。"""
        gid = self.register()["id"]
        self.issue(gid)
        real, once = G._platform, []

        def slow(c, request):
            sc = real(c, request)
            if not once:
                once.append(1)
                t = threading.Thread(target=self.issue, args=(gid,))
                t.start()
                t.join(10)
            return sc
        with mock.patch.object(G, "_platform", slow):
            self.issue(gid)                       # 内部断言 200
        rows = self.q2(gid)
        self.assertEqual(rows, sorted(rows, key=lambda r: r[1]))        # 后插入的签发时间不会更早
        self.assertEqual([r[2] is None for r in rows], [False, False, True])
        self.assertEqual(self.revoke(gid).status_code, 200)
        self.assertEqual(self.row(gid)["state"], "revoked")
        self.assertEqual(dt.datetime.fromisoformat(self.row(gid)["issued_at"]), rows[-1][1])

    def q2(self, gid):
        return self.su.execute("SELECT id, issued_at, revoked_at FROM gateway_credential WHERE gateway_id = %s ORDER BY id", (gid,)).fetchall()

    def test_revoke_allowed_for_lead_project(self):
        """跟进阶段的项目不能生成，但要能收回。"""
        gid = self.register()["id"]
        self.issue(gid)
        with mock.patch("newco.stage.check", side_effect=AssertionError("作废不该看项目阶段")):
            self.assertEqual(self.revoke(gid).status_code, 200)

    def test_revoke_waits_for_a_reset_in_progress(self):
        """别人正在重置：等它提交再作废，作废的是新账号；不会出现「说没有有效账号、其实新账号还能连」。"""
        import psycopg
        gid, out = self.register()["id"], []
        self.issue(gid)
        with psycopg.connect(TM.DSN) as c:
            c.execute("SELECT 1 FROM gateway WHERE id = %s FOR UPDATE", (gid,))
            c.execute("UPDATE gateway_credential SET revoked_at = now() WHERE gateway_id = %s AND revoked_at IS NULL", (gid,))
            c.execute("INSERT INTO gateway_credential (gateway_id, secret_hash, issued_by) VALUES (%s, %s, %s)", (gid, mqttauth.hash_password("x"), self.admin_id))
            t = threading.Thread(target=lambda: out.append(self.revoke(gid).status_code))
            t.start()
            for _ in range(100):
                if self.q("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND position('gateway' IN query) > 0"):
                    break
                time.sleep(0.02)
            else:
                self.fail("作废没有等锁")
            c.commit()
        t.join(10)
        self.assertEqual(out, [200])
        self.assertEqual(self.q("SELECT count(*) FROM gateway_credential WHERE gateway_id = %s AND revoked_at IS NULL", gid), 0)

    def test_sync_failure_is_reported(self):
        gid = self.register()["id"]
        self.issue(gid)
        with mock.patch.object(mqttauth, "write_files", side_effect=OSError("disk")), mock.patch.object(mqttauth, "BACKOFF_S", (0, 0)), \
                mock.patch.object(mqttauth, "_schedule_retry"):
            r = self.revoke(gid)
        self.assertEqual((r.status_code, r.json()["broker_sync"]["ok"]), (200, False))
        self.assertIs(self.req(ADMIN, "GET", URL).json()["broker_ok"], False)   # 换个人来看清单也知道还没同步上


class LabelTest(unittest.TestCase):
    def test_gateway_actions_have_chinese_names(self):
        self.assertEqual({a: audit.action_name("gateway." + a) for a in ("register", "disable", "enable", "config_source", "credential.issue", "credential.reset", "credential.revoke")},
                         {"register": "登记网关", "disable": "停用网关", "enable": "启用网关", "config_source": "切换网关配置来源",
                          "credential.issue": "生成开通包", "credential.reset": "重置开通包", "credential.revoke": "作废开通包"})


# 父类的用例已经在 test_mqttauth 里跑过，这里只借它的环境
for _n in [n for n in dir(TM.GatewayRegistryDbTest) if n.startswith("test_")]:
    if _n not in ProvisionDbTest.__dict__:
        setattr(ProvisionDbTest, _n, None)


if __name__ == "__main__":
    unittest.main()
