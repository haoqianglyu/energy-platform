"""二期第 18 段 PR-G：告警中心的人员显示与指派校验（newco/api_admin_alarms.py）的数据库测试，以 newco_api 库账号经真实中间件跑。
没设 TEST_DB_DSN 时跳过（CI python-tests 有临时库）。编号对应方案 s18-design §2.6 的验收 1–7（5 的「成功集合 = 候选人」在
test_alarm_assignees_db 的 test_02；8 = test_openapi / test_admin_caps / test_authz / 旧库测试）。

写的东西都带 zz-s18g 前缀（账号、代理商、站、告警规则 zz_s18g*、窗口原因），整类结束删掉；审计只追加，留在临时库。
「项目甲」= st-lab-01（无锡示例代理商 agent_demo 管），「项目乙」= st-demo-01（直营），「丙站」= 新建的站，属新建的代理商（管理员 la）。"""
import json
import os
import unittest

DSN = os.environ.get("TEST_DB_DSN")
Q = "zz_s18g"
QL = "zz-s18g"
REASON = QL + " 测试窗口"
LABEL = "刻度云平台运维"
MASKED = {"id": None, "login": LABEL, "display_name": LABEL}
CUSTOMERS = ("ta", "sm", "op", "vw")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AlarmPeopleDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.api, cls.auth = api, auth
        su = cls.su = psycopg.connect(DSN, autocommit=True)
        su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles TO newco_api")
        cls.clean_all()
        sid = dict(su.execute("SELECT code, id FROM station").fetchall())
        cls.SA, cls.SB = sid["st-lab-01"], sid["st-demo-01"]
        cls.tenant = su.execute("SELECT tenant_id FROM station WHERE id = %s", (cls.SA,)).fetchone()[0]
        cls.agC = su.execute("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", (QL + "-ag", QL + " 丙代理商")).fetchone()[0]
        ou = su.execute("SELECT org_unit_id FROM station WHERE id = %s", (cls.SA,)).fetchone()[0]
        cls.SC = su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                            (cls.tenant, ou, QL + "-sc", QL + " 丙站", cls.agC)).fetchone()[0]
        cls.uid = {"ag": su.execute("SELECT id FROM users WHERE login = 'agent_demo'").fetchone()[0]}
        cls.login = {"ag": "agent_demo"}

        def user(key, grants, tenant=None, name=None):
            tenant = None if tenant == "platform" else tenant or cls.tenant
            login = f"{QL}-{key}"
            u = cls.uid[key] = su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES (%s, %s, %s) RETURNING id",
                                          (tenant, login, name or login)).fetchone()[0]
            cls.login[key] = login
            for role, col, val, exp in grants:
                su.execute(f"INSERT INTO user_scopes (user_id, tenant_id, role, {col}, expires_at) VALUES (%s, %s, %s, %s, {exp})",
                           (u, tenant, role, val))
        N = "NULL"
        agA = su.execute("SELECT agent_id FROM station WHERE id = %s", (cls.SA,)).fetchone()[0]
        user("pa", [("platform_admin", "station_id", None, N)], tenant="platform", name=QL + " 平台张")
        user("fpa", [("platform_admin", "station_id", None, "now() - interval '1 day'")], tenant="platform", name=QL + " 前平台李")
        # 前平台管理员后来改当代理商管理员：平台授权已撤、代理商授权有效。仍按平台账号遮（不看授权是否过期）
        user("fpa2", [("platform_admin", "station_id", None, "now() - interval '1 day'"), ("agent_admin", "agent_id", cls.agC, N)],
             tenant="platform", name=QL + " 前平台李")
        user("ta", [("tenant_admin", "station_id", None, N)])
        user("sm", [("site_manager", "station_id", cls.SA, N)])
        user("op", [("operator", "station_id", cls.SA, N)])
        user("vw", [("viewer", "station_id", cls.SA, N)])
        user("lo", [("operator", "station_id", cls.SA, N)])                         # assignee_lost 用的负责人
        user("la", [("agent_admin", "agent_id", cls.agC, N)], tenant="platform")   # 丙代理商的管理员（丙站的负责人）
        # 混合角色：甲站代理商管理员（agent_demo 名下）兼乙站运维员。99c 归属触发器不许平台侧账号有客户侧角色，
        # 这里跳过触发器造出来，钉住「按站判客户侧」（不能按账号的租户或 sc.kind 一刀切）
        user("mix", [("agent_admin", "agent_id", agA, N)], tenant="platform")
        su.execute("SET session_replication_role = replica")
        try:
            su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, 'operator', %s)",
                       (cls.uid["mix"], cls.tenant, cls.SB))
        finally:
            su.execute("SET session_replication_role = DEFAULT")
        cls.tokens = {}
        for k in ("pa", "ag", "ta", "sm", "op", "vw", "la", "mix"):
            tok = auth.new_token()
            su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                       (auth.token_hash(tok), cls.uid[k]))
            cls.tokens[k] = tok
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=3, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)

    @classmethod
    def clean_all(cls):
        su = cls.su
        su.execute("DELETE FROM maintenance_window WHERE reason LIKE %s", (QL + "%",))
        su.execute("DELETE FROM alarm WHERE rule LIKE %s", (Q + "%",))
        su.execute("DELETE FROM auth_session WHERE user_id IN (SELECT id FROM users WHERE login LIKE %s)", (QL + "-%",))
        su.execute("DELETE FROM users WHERE login LIKE %s", (QL + "-%",))   # user_scopes 级联
        su.execute("DELETE FROM station WHERE code LIKE %s", (QL + "-%",))
        su.execute("DELETE FROM agent WHERE code LIKE %s", (QL + "-%",))

    @classmethod
    def tearDownClass(cls):
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        cls.clean_all()
        cls.su.close()

    def tearDown(self):
        self.su.execute("DELETE FROM maintenance_window WHERE reason LIKE %s", (QL + "%",))
        self.su.execute("DELETE FROM alarm WHERE rule LIKE %s", (Q + "%",))

    # ---------- 工具 ----------
    def req(self, who, method, path, **kw):
        self.client.cookies.clear()
        return self.client.request(method, path, cookies={self.auth.COOKIE: self.tokens[who]}, **kw)

    def ok(self, who, method, path, **kw):
        r = self.req(who, method, path, **kw)
        self.assertLess(r.status_code, 300, f"{who} {method} {path}: {r.text}")
        return r.json()

    def ins(self, station=None, subj="zz", ended=None):
        station = station or self.SA
        return self.su.execute("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at) "
                               f"VALUES (%s, %s, %s, %s, 'warning', %s, now() - interval '1 hour', {ended or 'NULL'}) RETURNING id",
                               (self.tenant, station, Q, subj, QL)).fetchone()[0]

    def handle(self, who, aid, to_ids, note, close=True):
        """who 在告警上走一遍：确认 → 依次指派给 to_ids → 备注 →（恢复后）关闭。"""
        self.ok(who, "POST", f"/api/admin/alarms/{aid}/ack")
        for t in to_ids:
            self.ok(who, "POST", f"/api/admin/alarms/{aid}/assign", json={"assignee_id": t})
        self.ok(who, "POST", f"/api/admin/alarms/{aid}/notes", json={"text": note})
        if close:
            self.su.execute("UPDATE alarm SET ended_at = now() - interval '1 minute' WHERE id = %s", (aid,))
            self.ok(who, "POST", f"/api/admin/alarms/{aid}/close", json={"reason": "fixed"})

    def views(self, who, aid, station):
        """who 能看到的这条告警的四处：列表行、详情、详情里的时间线和窗口、窗口列表。"""
        rows = self.ok(who, "GET", "/api/admin/alarms", params={"q": QL, "page_size": 100})["items"]
        row = next(x for x in rows if x["id"] == str(aid))
        det = self.ok(who, "GET", f"/api/admin/alarms/{aid}")
        wins = [w for w in self.ok(who, "GET", "/api/admin/maintenance-windows",
                                   params={"station_id": station, "page_size": 100})["items"] if w["reason"].startswith(QL)]
        return {"row": row, "detail": {k: v for k, v in det.items() if k not in ("events", "windows")},
                "events": det["events"], "det_windows": det["windows"], "windows": wins}

    @staticmethod
    def ids_in(obj) -> set:
        """响应里所有「账号 id」位置的值：actor_id、assigned 的 from / to、带 login 的对象的 id。"""
        out = set()
        if isinstance(obj, dict):
            if "login" in obj and "id" in obj:
                out.add(obj["id"])
            for k in ("actor_id", "from", "to"):
                if k in obj:
                    out.add(obj[k])
            for v in obj.values():
                out |= AlarmPeopleDbTest.ids_in(v)
        elif isinstance(obj, list):
            for v in obj:
                out |= AlarmPeopleDbTest.ids_in(v)
        return out

    def assert_hidden(self, v, keys, msg):
        text = json.dumps(v, ensure_ascii=False)
        for k in keys:
            self.assertNotIn(self.login[k], text, f"{msg}: {k} 的登录名")
            self.assertNotIn(f"{QL} 平台张" if k == "pa" else f"{QL} 前平台李", text, f"{msg}: {k} 的显示名")
            self.assertNotIn(self.uid[k], self.ids_in(v), f"{msg}: {k} 的 id")

    def platform_world(self):
        """平台管理员处置过的甲站告警 + 平台建 / 结束的窗口。"""
        a = self.ins()
        w1 = self.ok("pa", "POST", "/api/admin/maintenance-windows",
                     json={"station_id": self.SA, "ends_at": self.later(1), "reason": REASON + " 平台建"})["id"]
        w2 = self.ok("pa", "POST", "/api/admin/maintenance-windows",
                     json={"station_id": self.SA, "starts_at": self.later(0.5), "ends_at": self.later(1), "reason": REASON + " 平台结束"})["id"]
        self.ok("pa", "POST", f"/api/admin/maintenance-windows/{w2}/end")
        # 平台指派给自己 → 给运维员 → 再给自己（时间线里有 from / to 都是平台的，也有 to 是客户的）
        self.handle("pa", a, [self.uid["pa"], self.uid["op"], self.uid["pa"]], "平台的备注")
        return a, w1, w2

    def later(self, hours):
        from datetime import timedelta
        return (self.su.execute("SELECT now()").fetchone()[0] + timedelta(hours=hours)).isoformat()

    # ---------- 1. 客户侧看平台管理员处置过的告警：四处都遮 ----------
    def test_01_customer_masks_platform(self):
        a, w1, w2 = self.platform_world()
        for who in CUSTOMERS:
            v = self.views(who, a, self.SA)
            self.assert_hidden(v, ("pa",), who)
            row, det = v["row"], v["detail"]
            for x in (row, det):
                self.assertEqual((x["acked_by"], x["closed_by"], x["assignee"]), (LABEL, MASKED, MASKED), who)
            ev = {e["kind"]: e for e in v["events"]}
            for k in ("acked", "note", "closed"):
                self.assertEqual((ev[k]["actor_id"], ev[k]["actor_login"]), (None, LABEL), f"{who} {k}")
            asg = [e for e in v["events"] if e["kind"] == "assigned"]
            self.assertEqual([(e["actor_login"], e["detail"]) for e in asg], [
                (LABEL, {"from": None, "to": None, "from_user": None, "to_user": MASKED}),
                (LABEL, {"from": None, "to": self.uid["op"], "from_user": MASKED,
                         "to_user": {"id": self.uid["op"], "login": self.login["op"], "display_name": self.login["op"]}}),
                (LABEL, {"from": self.uid["op"], "to": None, "from_user": {"id": self.uid["op"], "login": self.login["op"],
                                                                          "display_name": self.login["op"]}, "to_user": MASKED})], who)
            self.assertEqual([(w["id"], w["created_by_login"]) for w in v["det_windows"]], [(w1, LABEL)], who)
            wins = {w["id"]: (w["created_by_login"], w["ended_by_login"]) for w in v["windows"]}
            self.assertEqual(wins, {w1: (LABEL, None), w2: (LABEL, LABEL)}, who)
            # 系统事件不遮成「刻度云平台运维」
            self.assertEqual((ev["triggered"]["actor_id"], ev["triggered"]["actor_login"]), (None, ""), who)
        # 写接口的响应同样遮：客户侧在平台处置过的告警上备注 / 结束平台建的窗口
        b = self.ins()
        self.handle("pa", b, [self.uid["pa"]], "平台", close=False)
        r = self.ok("op", "POST", f"/api/admin/alarms/{b}/assign", json={"assignee_id": self.uid["op"]})
        self.assertEqual(r["acked_by"], LABEL)
        self.assertEqual(self.ok("sm", "POST", f"/api/admin/maintenance-windows/{w1}/end")["created_by_login"], LABEL)
        self.ok("pa", "POST", f"/api/admin/alarms/{b}/assign", json={"assignee_id": self.uid["pa"]})
        self.su.execute("UPDATE alarm SET ended_at = now() WHERE id = %s", (b,))
        r = self.ok("op", "POST", f"/api/admin/alarms/{b}/close", json={"reason": "fixed"})
        self.assertEqual((r["acked_by"], r["assignee"]), (LABEL, MASKED))

    def test_01b_agent_people_shown(self):
        """代理商的人对客户照常显示（操作日志里本来就看得到）。"""
        a = self.ins()
        w = self.ok("ag", "POST", "/api/admin/maintenance-windows",
                    json={"station_id": self.SA, "ends_at": self.later(1), "reason": REASON + " 代理商建"})["id"]
        self.handle("ag", a, [self.uid["ag"]], "代理商的备注")
        ref = {"id": self.uid["ag"], "login": "agent_demo",
               "display_name": self.su.execute("SELECT display_name FROM users WHERE id = %s", (self.uid["ag"],)).fetchone()[0]}
        for who in CUSTOMERS:
            v = self.views(who, a, self.SA)
            self.assertEqual((v["row"]["acked_by"], v["row"]["closed_by"], v["row"]["assignee"]), ("agent_demo", ref, ref), who)
            self.assertEqual({(e["actor_id"], e["actor_login"]) for e in v["events"] if e["kind"] in ("acked", "note", "closed", "assigned")},
                             {(self.uid["ag"], "agent_demo")}, who)
            asg = next(e for e in v["events"] if e["kind"] == "assigned")
            self.assertEqual(asg["detail"], {"from": None, "to": self.uid["ag"], "from_user": None, "to_user": ref}, who)
            self.assertEqual({x["id"]: x["created_by_login"] for x in v["windows"]}, {w: "agent_demo"}, who)

    # ---------- 2. 平台、该站代理商管理员看：全部真名 ----------
    def test_02_privileged_see_real(self):
        a, w1, w2 = self.platform_world()
        pa = {"id": self.uid["pa"], "login": self.login["pa"], "display_name": QL + " 平台张"}
        for who in ("pa", "ag"):
            v = self.views(who, a, self.SA)
            for x in (v["row"], v["detail"]):
                self.assertEqual((x["acked_by"], x["closed_by"], x["assignee"]), (self.login["pa"], pa, pa), who)
            self.assertEqual({(e["actor_id"], e["actor_login"]) for e in v["events"] if e["actor_id"] is not None},
                             {(self.uid["pa"], self.login["pa"])}, who)
            asg = [e["detail"] for e in v["events"] if e["kind"] == "assigned"]
            self.assertEqual([(d["from"], d["to"], d["from_user"], d["to_user"]) for d in asg],
                             [(None, self.uid["pa"], None, pa), (self.uid["pa"], self.uid["op"], pa, {
                                 "id": self.uid["op"], "login": self.login["op"], "display_name": self.login["op"]}),
                              (self.uid["op"], self.uid["pa"], {"id": self.uid["op"], "login": self.login["op"],
                                                                 "display_name": self.login["op"]}, pa)], who)
            self.assertEqual({w["id"]: (w["created_by_login"], w["ended_by_login"]) for w in v["windows"]},
                             {w1: (self.login["pa"], None), w2: (self.login["pa"], self.login["pa"])}, who)
            self.assertEqual(v["det_windows"][0]["created_by_login"], self.login["pa"], who)
            self.assertIn(self.login["pa"], json.dumps(v, ensure_ascii=False))

    # ---------- 3. 混合角色：甲站代理商管理员不遮，乙站运维员遮 ----------
    def test_03_mixed_role_per_station(self):
        a, _, _ = self.platform_world()
        b = self.ins(station=self.SB)
        wb = self.ok("pa", "POST", "/api/admin/maintenance-windows",
                     json={"station_id": self.SB, "ends_at": self.later(1), "reason": REASON + " 乙站"})["id"]
        self.handle("pa", b, [self.uid["pa"]], "乙站平台备注")
        va = self.views("mix", a, self.SA)
        self.assertEqual((va["row"]["acked_by"], va["row"]["assignee"]["login"]), (self.login["pa"], self.login["pa"]))
        self.assertIn(self.login["pa"], json.dumps(va["events"], ensure_ascii=False))
        vb = self.views("mix", b, self.SB)
        self.assert_hidden(vb, ("pa",), "mix @ 乙站")
        self.assertEqual((vb["row"]["acked_by"], vb["row"]["assignee"], vb["detail"]["closed_by"]), (LABEL, MASKED, MASKED))
        self.assertEqual({w["id"]: w["created_by_login"] for w in vb["windows"]}, {wb: LABEL})
        self.assertIsNone(vb["row"]["agent_id"])   # 同一判断：乙站按客户口径裁 agent_id
        self.assertIsNotNone(va["row"]["agent_id"])
        # 同一个列表请求里两站各按各的
        rows = {x["id"]: x for x in self.ok("mix", "GET", "/api/admin/alarms", params={"q": QL, "page_size": 100})["items"]}
        self.assertEqual((rows[str(a)]["acked_by"], rows[str(b)]["acked_by"]), (self.login["pa"], LABEL))

    # ---------- 4. 前平台管理员（授权已撤）、对不上账号的历史确认人：客户侧也遮 ----------
    def test_04_former_admin_and_unmatched(self):
        su = self.su
        a = self.ins()   # 前平台管理员确认、当负责人、建窗口（直接写库：他的授权已过期，登录不了接口）
        su.execute("UPDATE alarm SET acked_at = now(), acked_by = %s, acked_by_id = %s, assignee_id = %s WHERE id = %s",
                   (self.login["fpa"], self.uid["fpa"], self.uid["fpa"], a))
        su.execute("INSERT INTO alarm_event (alarm_id, station_id, kind, actor_id, actor_login, detail) VALUES (%s, %s, 'assigned', %s, %s, %s)",
                   (a, self.SA, self.uid["fpa"], self.login["fpa"], json.dumps({"from": None, "to": self.uid["fpa"]})))
        w = su.execute("INSERT INTO maintenance_window (tenant_id, station_id, starts_at, ends_at, planned_ends_at, reason, created_by, "
                       "created_by_login) VALUES (%s, %s, now(), now() + interval '1 hour', now() + interval '1 hour', %s, %s, %s) RETURNING id",
                       (self.tenant, self.SA, REASON + " 前平台", self.uid["fpa"], self.login["fpa"])).fetchone()[0]
        # 回填的历史确认：只有登录名，对不上账号；历史窗口同样只有登录名
        g = self.ins(subj="ghost")
        su.execute("UPDATE alarm SET acked_at = now(), acked_by = %s, acked_by_id = NULL WHERE id = %s", (QL + "-ghost", g))
        wg = su.execute("INSERT INTO maintenance_window (tenant_id, station_id, starts_at, ends_at, planned_ends_at, reason, created_by, "
                        "created_by_login) VALUES (%s, %s, now() - interval '2 hour', now() - interval '1 hour', now() - interval '1 hour', "
                        "%s, NULL, %s) RETURNING id", (self.tenant, self.SA, REASON + " 历史", QL + "-ghost")).fetchone()[0]
        self.login["ghost"] = QL + "-ghost"
        f2 = self.ins(subj="fpa2")
        su.execute("UPDATE alarm SET acked_at = now(), acked_by = %s, acked_by_id = %s, assignee_id = %s WHERE id = %s",
                   (self.login["fpa2"], self.uid["fpa2"], self.uid["fpa2"], f2))
        for who in CUSTOMERS:
            v = self.views(who, a, self.SA)
            self.assert_hidden(v, ("fpa",), who)
            self.assertEqual((v["row"]["acked_by"], v["row"]["assignee"]), (LABEL, MASKED), who)
            self.assertEqual({x["id"]: x["created_by_login"] for x in v["windows"]}, {w: LABEL, wg: LABEL}, who)
            vg = self.views(who, g, self.SA)
            self.assertNotIn(QL + "-ghost", json.dumps(vg, ensure_ascii=False), who)
            self.assertEqual(vg["row"]["acked_by"], LABEL, who)
            acked = next(e for e in vg["events"] if e["kind"] == "acked")
            self.assertEqual((acked["actor_id"], acked["actor_login"]), (None, LABEL), who)
            v2 = self.views(who, f2, self.SA)
            self.assert_hidden(v2, ("fpa2",), who)
            self.assertEqual((v2["row"]["acked_by"], v2["row"]["assignee"]), (LABEL, MASKED), who)
        v = self.views("pa", a, self.SA)
        self.assertEqual((v["row"]["acked_by"], v["row"]["assignee"]["id"]), (self.login["fpa"], self.uid["fpa"]))
        self.assertEqual(self.views("ag", g, self.SA)["row"]["acked_by"], QL + "-ghost")

    # ---------- 5. 客户侧指派给平台 / 代理商的人 → 422，什么都不写；取消指派照常 ----------
    def test_05_customer_cannot_assign_internal(self):
        a = self.ins()

        def state():
            su = self.su
            return (su.execute("SELECT assignee_id FROM alarm WHERE id = %s", (a,)).fetchone()[0],
                    su.execute("SELECT count(*) FROM alarm_event WHERE alarm_id = %s", (a,)).fetchone()[0],
                    su.execute("SELECT count(*) FROM audit_log WHERE action = 'alarm.assign' AND target_id = %s", (str(a),)).fetchone()[0])
        self.ok("op", "POST", f"/api/admin/alarms/{a}/assign", json={"assignee_id": self.uid["sm"]})
        for who in ("ta", "sm", "op"):
            for to in ("pa", "ag", "fpa", "la", "mix"):
                before = state()
                r = self.req(who, "POST", f"/api/admin/alarms/{a}/assign", json={"assignee_id": self.uid[to]})
                self.assertEqual((r.status_code, r.json()["code"]), (422, "invalid_assignee"), f"{who} → {to}: {r.text}")
                self.assertNotIn(self.login[to], r.text)
                self.assertEqual(state(), before, f"{who} → {to}")
        # 平台 / 本站代理商可以指派给内部的人
        self.ok("ag", "POST", f"/api/admin/alarms/{a}/assign", json={"assignee_id": self.uid["pa"]})
        self.ok("pa", "POST", f"/api/admin/alarms/{a}/assign", json={"assignee_id": self.uid["ag"]})
        # 取消指派不受限（负责人是代理商的人也能取消）
        n = state()[1]
        r = self.ok("op", "POST", f"/api/admin/alarms/{a}/assign", json={"assignee_id": None})
        self.assertIsNone(r["assignee"])
        self.assertEqual(state()[0], None)
        self.assertEqual(state()[1], n + 1)

    # ---------- 6. assignee_lost ----------
    def test_06_assignee_lost(self):
        su = self.su
        a = self.ins()
        c = self.ins(station=self.SC)
        n = self.ins(subj="none")
        self.ok("sm", "POST", f"/api/admin/alarms/{a}/assign", json={"assignee_id": self.uid["lo"]})
        self.ok("pa", "POST", f"/api/admin/alarms/{c}/assign", json={"assignee_id": self.uid["la"]})

        def lost(aid, station=None):
            row = next(x for x in self.ok("pa", "GET", "/api/admin/alarms", params={"q": QL, "page_size": 100})["items"]
                       if x["id"] == str(aid))
            det = self.ok("pa", "GET", f"/api/admin/alarms/{aid}")
            self.assertEqual(row["assignee_lost"], det["assignee_lost"], aid)
            return det["assignee_lost"]
        self.assertEqual((lost(a), lost(c), lost(n)), (False, False, False))
        lo = self.uid["lo"]
        cases = {
            "停用": ("UPDATE users SET status = 'disabled' WHERE id = %s", "UPDATE users SET status = 'active' WHERE id = %s"),
            "撤销": ("UPDATE user_scopes SET expires_at = now() WHERE user_id = %s",
                   "UPDATE user_scopes SET expires_at = NULL WHERE user_id = %s"),
            "过期": ("UPDATE user_scopes SET expires_at = now() - interval '1 day' WHERE user_id = %s",
                   "UPDATE user_scopes SET expires_at = NULL WHERE user_id = %s"),
            "降成巡查员": ("UPDATE user_scopes SET role = 'viewer' WHERE user_id = %s",
                      "UPDATE user_scopes SET role = 'operator' WHERE user_id = %s"),
        }
        for name, (off, on) in cases.items():
            su.execute(off, (lo,))
            self.assertTrue(lost(a), name)
            r = self.ok("pa", "GET", f"/api/admin/alarms/{a}")
            self.assertEqual(r["assignee"]["id"], lo, f"{name}：负责人不清")
            su.execute(on, (lo,))
            self.assertFalse(lost(a), f"{name} 恢复后")
        # 所属代理商停用：丙站负责人（丙代理商管理员）失权
        su.execute("UPDATE agent SET status = 'disabled' WHERE id = %s", (self.agC,))
        try:
            self.assertTrue(lost(c), "代理商停用")
        finally:
            su.execute("UPDATE agent SET status = 'active' WHERE id = %s", (self.agC,))
        self.assertFalse(lost(c), "代理商恢复后")
        # 已关闭的恒为 false（负责人照样失权）
        su.execute("UPDATE users SET status = 'disabled' WHERE id = %s", (lo,))
        try:
            su.execute("UPDATE alarm SET ended_at = now() WHERE id = %s", (a,))
            self.ok("sm", "POST", f"/api/admin/alarms/{a}/close", json={"reason": "fixed"})
            self.assertFalse(lost(a), "已关闭")
        finally:
            su.execute("UPDATE users SET status = 'active' WHERE id = %s", (lo,))
        self.assertFalse(lost(n), "没有负责人")

    # ---------- 7. assigned 事件带 from_user / to_user（读时解析，库里不改） ----------
    def test_07_assigned_event_users(self):
        a = self.ins()
        self.ok("sm", "POST", f"/api/admin/alarms/{a}/assign", json={"assignee_id": self.uid["op"]})
        self.ok("pa", "POST", f"/api/admin/alarms/{a}/assign", json={"assignee_id": self.uid["pa"]})
        self.ok("pa", "POST", f"/api/admin/alarms/{a}/assign", json={"assignee_id": None})
        raw = [r[0] for r in self.su.execute("SELECT detail FROM alarm_event WHERE alarm_id = %s AND kind = 'assigned' ORDER BY id",
                                             (a,)).fetchall()]
        self.assertEqual(raw, [{"from": None, "to": self.uid["op"]}, {"from": self.uid["op"], "to": self.uid["pa"]},
                               {"from": self.uid["pa"], "to": None}])   # 库里的事件没变
        op = {"id": self.uid["op"], "login": self.login["op"], "display_name": self.login["op"]}
        pa = {"id": self.uid["pa"], "login": self.login["pa"], "display_name": QL + " 平台张"}

        def got(who):
            return [e["detail"] for e in self.ok(who, "GET", f"/api/admin/alarms/{a}")["events"] if e["kind"] == "assigned"]
        self.assertEqual(got("pa"), [{"from": None, "to": self.uid["op"], "from_user": None, "to_user": op},
                                     {"from": self.uid["op"], "to": self.uid["pa"], "from_user": op, "to_user": pa},
                                     {"from": self.uid["pa"], "to": None, "from_user": pa, "to_user": None}])
        self.assertEqual(got("vw"), [{"from": None, "to": self.uid["op"], "from_user": None, "to_user": op},
                                     {"from": self.uid["op"], "to": None, "from_user": op, "to_user": MASKED},
                                     {"from": None, "to": None, "from_user": MASKED, "to_user": None}])


if __name__ == "__main__":
    unittest.main()
