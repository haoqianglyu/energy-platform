"""二期第 16 段 PR-B：告警中心与维护窗口接口（newco/api_admin_alarms.py）的数据库测试，以 newco_api 库账号经真实中间件跑。
没设 TEST_DB_DSN 时跳过（CI python-tests 有临时库）。编号对应方案 §6 PR-B 的验收 1–11（12 = test_admin_caps / test_openapi）；
test_12–test_15 是第 17 段 PR-E（告警计数接口、时间线取最新 500 条，s17-rescope §1.1 验收 1–4；验收 5 = test_openapi / test_admin_caps）。

写的东西都带 zz-s16b 前缀（账号、告警规则 zz_s16b*、窗口原因、租户 / 站），每个用例结束 clean() 收拾；审计只追加，留在临时库。
「项目甲」= st-lab-01（无锡示例服务商，agent_demo 管），「项目乙」= st-demo-01（直营）。"""
import os
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

DSN = os.environ.get("TEST_DB_DSN")
P = "zz_s16b"
TITLE = "zz-s16b"
REASON = "zz-s16b 测试窗口"
H, D = 3600, 86400
ITEM_KEYS = {"id", "station_id", "station_name", "rule", "rule_name", "subject", "severity", "title", "desc", "value", "threshold",
             "started_at", "ended_at", "active", "duration_s", "acked", "acked_at", "acked_by", "rule_text", "can_ack"}
ADMIN_KEYS = ITEM_KEYS | {"station_code", "agent_id", "closed", "closed_at", "closed_by", "close_reason", "close_note", "assignee",
                          "assignee_lost",   # 二期第 18 段 PR-G 新增字段
                          "device_id", "suppressed", "in_maintenance", "repeat_count", "prev_alarm_id", "source", "can_write"}
# 越权矩阵的 7 列：6 个角色 + AI 巡检账号；另加只读演示账号 demo-admin（租户管理员）
COLS = ("pa", "ag", "ta", "sm", "op", "vw", "ai")
LOGIN = {"pa": "platform-admin", "ag": "agent_demo", "ta": "zz-s16b-ta", "sm": "zz-s16b-sm", "op": "zz-s16b-op",
         "vw": "zz-s16b-vw", "ai": "ai-agent", "ro": "demo-admin", "op2": "zz-s16b-op2", "mix": "zz-s16b-mix",
         "dis": "zz-s16b-dis", "ta2": "zz-s16b-ta2", "exp": "zz-s16b-exp"}
WRITERS = ("pa", "ag", "ta", "sm", "op")
SEVERITIES = ("critical", "warning", "info")
BJ = ZoneInfo("Asia/Shanghai")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AdminAlarmsDbTest(unittest.TestCase):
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
        cls.devA = su.execute("SELECT id, code FROM device WHERE station_id = %s ORDER BY id LIMIT 2", (cls.SA,)).fetchall()
        cls.devB = su.execute("SELECT id, code FROM device WHERE station_id = %s ORDER BY id LIMIT 1", (cls.SB,)).fetchone()
        direct = su.execute("SELECT id FROM agent WHERE code = 'ag-direct'").fetchone()[0]
        # 另一个租户的项目（租户隔离）
        su.execute("INSERT INTO tenant (id, name) VALUES ('zz-s16b-t2', 'zz-s16b 乙租户')")
        ou = su.execute("INSERT INTO org_unit (tenant_id, name, kind) VALUES ('zz-s16b-t2', 'zz-s16b 乙厂', 'site') RETURNING id").fetchone()[0]
        cls.ST2 = su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES ('zz-s16b-t2', %s, 'zz-s16b-st2', "
                             "'zz-s16b 乙租户站', %s) RETURNING id", (ou, direct)).fetchone()[0]

        def user(key, grants, tenant="t-demo", status="active"):
            uid = su.execute("INSERT INTO users (tenant_id, login, display_name, status) VALUES (%s, %s, %s, %s) RETURNING id",
                             (tenant, LOGIN[key], LOGIN[key], status)).fetchone()[0]
            for role, station in grants:
                su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, %s, %s)",
                           (uid, tenant, role, station))
        user("ta", [("tenant_admin", None)])
        user("ta2", [("tenant_admin", None)], tenant="zz-s16b-t2")
        user("sm", [("site_manager", cls.SA)])
        user("op", [("operator", cls.SA)])
        user("op2", [("operator", cls.SB)])
        user("vw", [("viewer", cls.SA)])
        user("mix", [("operator", cls.SA), ("site_manager", cls.SA)])
        user("dis", [("operator", cls.SA)], status="disabled")
        user("exp", [("operator", cls.SA)])   # 唯一的授权已过期 = 没有有效授权
        su.execute("UPDATE user_scopes SET expires_at = now() - interval '1 minute' WHERE user_id = "
                   "(SELECT id FROM users WHERE login = %s)", (LOGIN["exp"],))
        cls.uid = {k: su.execute("SELECT id FROM users WHERE login = %s", (v,)).fetchone()[0] for k, v in LOGIN.items()}
        cls.tokens = {}
        for k in LOGIN:
            if k != "dis":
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
        su.execute("DELETE FROM maintenance_window WHERE reason LIKE 'zz-s16b%'")
        su.execute("DELETE FROM alarm WHERE rule LIKE %s", (P + "%",))
        su.execute("DELETE FROM auth_session WHERE user_id IN (SELECT id FROM users WHERE login LIKE 'zz-s16b-%')")
        su.execute("DELETE FROM user_scopes WHERE user_id IN (SELECT id FROM users WHERE login LIKE 'zz-s16b-%')")
        su.execute("DELETE FROM users WHERE login LIKE 'zz-s16b-%'")   # audit_log 没有外键（只追加，留在临时库）
        su.execute("DELETE FROM station WHERE code = 'zz-s16b-st2'")
        su.execute("DELETE FROM org_unit WHERE tenant_id = 'zz-s16b-t2'")
        su.execute("DELETE FROM tenant WHERE id = 'zz-s16b-t2'")

    @classmethod
    def tearDownClass(cls):
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        cls.clean_all()
        cls.su.close()

    def tearDown(self):
        self.su.execute("DELETE FROM maintenance_window WHERE reason LIKE 'zz-s16b%'")
        self.su.execute("DELETE FROM alarm WHERE rule LIKE %s", (P + "%",))

    # ---------- 工具 ----------
    def req(self, who, method, path, **kw):
        self.client.cookies.clear()
        return self.client.request(method, path, cookies={self.auth.COOKIE: self.tokens[who]}, **kw)

    def ins(self, station=None, rule=P, subj="zz", sev="warning", started="now() - interval '1 hour'", ended=None, title=TITLE, **cols):
        """超级用户直接 INSERT 一行（触发器照常跑：device_id 按 subject 填、窗口内标 suppressed）。started / ended 是 SQL 表达式。"""
        station = station or self.SA
        tid = self.su.execute("SELECT tenant_id FROM station WHERE id = %s", (station,)).fetchone()[0]
        names = ", ".join(["tenant_id", "station_id", "rule", "subject", "severity", "title", "started_at", "ended_at", *cols])
        vals = ", ".join(["%s"] * 6 + [started, ended or "NULL"] + ["%s"] * len(cols))
        return self.su.execute(f"INSERT INTO alarm ({names}) VALUES ({vals}) RETURNING id",
                               (tid, station, rule, subj, sev, title, *cols.values())).fetchone()[0]

    def recover(self, aid, at="now() - interval '1 minute'"):
        self.su.execute(f"UPDATE alarm SET ended_at = {at} WHERE id = %s", (aid,))

    def col(self, aid, cols):
        return self.su.execute(f"SELECT {cols} FROM alarm WHERE id = %s", (aid,)).fetchone()

    def kinds(self, aid):
        return [r[0] for r in self.su.execute("SELECT kind FROM alarm_event WHERE alarm_id = %s ORDER BY at, id", (aid,)).fetchall()]

    def audits(self, action, target):
        return self.su.execute("SELECT count(*) FROM audit_log WHERE action = %s AND target_id = %s", (action, str(target))).fetchone()[0]

    def biz(self, aid):
        """业务写入的指纹：告警行 + 事件数 + 审计数 + 窗口数（失败的请求前后应相同）。"""
        return (self.col(aid, "acked_at, acked_by_id, closed_at, close_reason, assignee_id, suppressed"),
                self.su.execute("SELECT count(*) FROM alarm_event WHERE alarm_id = %s", (aid,)).fetchone()[0],
                self.su.execute("SELECT count(*) FROM audit_log WHERE target_type = 'alarm' AND target_id = %s", (str(aid),)).fetchone()[0],
                self.su.execute("SELECT count(*) FROM maintenance_window WHERE reason LIKE 'zz-s16b%'").fetchone()[0])

    def world(self):
        """全库业务指纹（失败的写请求前后应逐字相同，Codex #55 必须修 1）：全部维护窗口的各字段、zz 告警行、它们的事件数、
        alarm.* / maintenance.* 审计按动作计数。"""
        su = self.su
        return (su.execute("SELECT id, tenant_id, station_id, device_id, starts_at, ends_at, planned_ends_at, ended_early_at, ended_by, "
                           "reason, source_alarm_id, created_by FROM maintenance_window ORDER BY id").fetchall(),
                su.execute("SELECT id, acked_at, acked_by, acked_by_id, closed_at, closed_by, close_reason, close_note, assignee_id, "
                           "suppressed, updated_at FROM alarm WHERE rule LIKE %s ORDER BY id", (P + "%",)).fetchall(),
                su.execute("SELECT count(*) FROM alarm_event e JOIN alarm a ON a.id = e.alarm_id WHERE a.rule LIKE %s",
                           (P + "%",)).fetchone()[0],
                su.execute("SELECT action, count(*) FROM audit_log WHERE action LIKE 'alarm.%' OR action LIKE 'maintenance.%' "
                           "GROUP BY action ORDER BY action").fetchall())

    @contextmanager
    def no_write(self, msg=None):
        before = self.world()
        yield
        self.assertEqual(self.world(), before, msg)

    def now(self):
        return self.su.execute("SELECT now()").fetchone()[0]

    def win(self, who, hours=None, seconds=None, station=None, start_in_s=60, **kw):
        t0 = self.now() + timedelta(seconds=start_in_s)
        body = {"station_id": station or self.SA, "starts_at": t0.isoformat(),
                "ends_at": (t0 + timedelta(seconds=seconds if seconds is not None else (hours or 1) * H)).isoformat(),
                "reason": REASON, **kw}
        return self.req(who, "POST", "/api/admin/maintenance-windows", json={k: v for k, v in body.items() if v is not None})

    def fire(self, rule, subj="zz", merge=600):
        from newco.diag_task import apply_alarms
        k = (rule, subj)
        with self.su.transaction():
            return apply_alarms(self.su, {"id": self.SA, "tenant": self.tenant},
                                {k: {"severity": "warning", "title": TITLE, "desc": "d", "value": 1.0, "threshold": 0.5}},
                                {}, {}, 10_000.0, rules={rule: {"min_duration_s": 0, "_module": "aircomp"}}, first_true={k: 0.0},
                                merge_window_s=merge)

    def clear(self, rule, subj="zz"):
        from newco.diag_task import apply_alarms
        aid = self.su.execute("SELECT id FROM alarm WHERE rule = %s AND subject = %s AND ended_at IS NULL", (rule, subj)).fetchone()[0]
        with self.su.transaction():
            apply_alarms(self.su, {"id": self.SA, "tenant": self.tenant}, {}, {(rule, subj): aid}, {}, 10_000.0, rules={}, first_true={})
        return aid

    # ---------- 1. 关闭 ----------
    def test_01_close(self):
        aid = self.ins()
        before = self.biz(aid)
        r = self.req("op", "POST", f"/api/admin/alarms/{aid}/close", json={"reason": "fixed"})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "alarm_active"), r.text)
        self.assertIn("maintenance", r.json()["detail"])
        self.assertEqual(self.biz(aid), before)
        self.recover(aid)
        for body in ({"reason": "expired"}, {"reason": "legacy"}, {"reason": "auto_recovered"}, {"reason": "other"},
                     {"reason": "other", "note": "  "}, {"reason": "fixed", "note": "x" * 1001}, {"reason": "fixed", "x": 1}):
            with self.no_write(body):
                r = self.req("op", "POST", f"/api/admin/alarms/{aid}/close", json=body)
            self.assertEqual(r.status_code, 422, (body, r.text))
        before = self.biz(aid)
        r = self.req("op", "POST", f"/api/admin/alarms/{aid}/close", json={"reason": "other", "note": "客户临时停产"})
        self.assertEqual(r.status_code, 200, r.text)
        b = r.json()
        self.assertEqual(set(b), ADMIN_KEYS)
        self.assertEqual((b["closed"], b["close_reason"], b["close_note"], b["closed_by"]["login"]),
                         (True, "other", "客户临时停产", LOGIN["op"]))
        self.assertEqual(self.col(aid, "closed_by, close_reason"), (self.uid["op"], "other"))
        self.assertEqual(self.kinds(aid).count("closed"), 1)
        ev = self.su.execute("SELECT actor_id, detail->>'reason' FROM alarm_event WHERE alarm_id = %s AND kind = 'closed'", (aid,)).fetchone()
        self.assertEqual(ev, (self.uid["op"], "other"))
        self.assertEqual(self.audits("alarm.close", aid), 1)
        a = self.su.execute("SELECT actor_login, station_id, detail FROM audit_log WHERE action = 'alarm.close' AND target_id = %s",
                            (str(aid),)).fetchone()
        self.assertEqual(a, (LOGIN["op"], self.SA, {"reason": "other"}))
        before = self.biz(aid)
        r = self.req("op", "POST", f"/api/admin/alarms/{aid}/close", json={"reason": "fixed"})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "alarm_closed"))
        self.assertEqual(self.biz(aid), before)

    # ---------- 2. 关闭后在合并窗口内再触发 → 新建并带 prev_alarm_id（真调 apply_alarms） ----------
    def test_02_closed_then_retrigger(self):
        rule = P + "_e2e"
        self.fire(rule)
        old = self.clear(rule)
        r = self.req("sm", "POST", f"/api/admin/alarms/{old}/close", json={"reason": "fixed"})
        self.assertEqual(r.status_code, 200, r.text)
        self.fire(rule)
        rows = self.su.execute("SELECT id, ended_at IS NULL, prev_alarm_id FROM alarm WHERE rule = %s ORDER BY id", (rule,)).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][:2], (old, False))
        self.assertEqual(rows[1][1:], (True, old))
        self.assertEqual(self.col(old, "close_reason, repeat_count"), ("fixed", 0))
        d = self.req("op", "GET", f"/api/admin/alarms/{rows[1][0]}").json()
        self.assertEqual((d["prev_alarm_id"], d["prev"]["id"], d["prev"]["close_reason"]), (old, old, "fixed"))
        self.assertEqual(self.req("op", "GET", f"/api/admin/alarms/{old}").json()["next"]["id"], rows[1][0])
        # 对照：未关闭的在窗口内再触发 → 原行重开（PR-A 行为不变）
        rule2 = P + "_e2e2"
        self.fire(rule2)
        a2 = self.clear(rule2)
        self.fire(rule2)
        self.assertEqual(self.su.execute("SELECT count(*) FROM alarm WHERE rule = %s", (rule2,)).fetchone()[0], 1)
        self.assertEqual(self.col(a2, "repeat_count, ended_at"), (1, None))

    # ---------- 3. 指派 ----------
    def test_03_assign(self):
        aid = self.ins()
        r = self.req("sm", "POST", f"/api/admin/alarms/{aid}/assign", json={"assignee_id": self.uid["op"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["assignee"], {"id": self.uid["op"], "login": LOGIN["op"], "display_name": LOGIN["op"]})
        ev = self.su.execute("SELECT actor_id, detail FROM alarm_event WHERE alarm_id = %s AND kind = 'assigned'", (aid,)).fetchall()
        self.assertEqual(ev, [(self.uid["sm"], {"from": None, "to": self.uid["op"]})])
        a = self.su.execute("SELECT detail FROM audit_log WHERE action = 'alarm.assign' AND target_id = %s", (str(aid),)).fetchall()
        self.assertEqual(a, [({"from": None, "to": self.uid["op"]},)])
        for bad in ("vw", "op2", "dis", "ai"):
            before = self.biz(aid)
            r = self.req("sm", "POST", f"/api/admin/alarms/{aid}/assign", json={"assignee_id": self.uid[bad]})
            self.assertEqual((r.status_code, r.json()["code"]), (422, "invalid_assignee"), (bad, r.text))
            self.assertEqual(self.biz(aid), before)
        r = self.req("sm", "POST", f"/api/admin/alarms/{aid}/assign", json={"assignee_id": 10 ** 12})
        self.assertEqual(r.json()["code"], "invalid_assignee")
        r = self.req("op", "POST", f"/api/admin/alarms/{aid}/assign", json={"assignee_id": self.uid["sm"]})   # 管理员也行
        self.assertEqual(r.status_code, 200, r.text)
        r = self.req("op", "POST", f"/api/admin/alarms/{aid}/assign", json={"assignee_id": None})
        self.assertEqual((r.status_code, r.json()["assignee"]), (200, None))
        self.assertIsNone(self.col(aid, "assignee_id")[0])
        self.assertEqual(self.su.execute("SELECT detail FROM alarm_event WHERE alarm_id = %s AND kind = 'assigned' ORDER BY id DESC LIMIT 1",
                                         (aid,)).fetchone()[0], {"from": self.uid["sm"], "to": None})
        self.recover(aid)
        self.req("op", "POST", f"/api/admin/alarms/{aid}/close", json={"reason": "fixed"})
        before = self.biz(aid)
        r = self.req("op", "POST", f"/api/admin/alarms/{aid}/assign", json={"assignee_id": self.uid["op"]})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "alarm_closed"))
        self.assertEqual(self.biz(aid), before)

    # ---------- 4. 备注 ----------
    def test_04_notes(self):
        aid = self.ins(ended="now() - interval '30 minutes'")
        r1 = self.req("op", "POST", f"/api/admin/alarms/{aid}/notes", json={"text": "第一条"})
        self.assertEqual(r1.status_code, 201, r1.text)
        self.assertEqual((r1.json()["kind"], r1.json()["detail"], r1.json()["actor_login"]), ("note", {"text": "第一条"}, LOGIN["op"]))
        self.req("op", "POST", f"/api/admin/alarms/{aid}/close", json={"reason": "fixed"})
        r2 = self.req("sm", "POST", f"/api/admin/alarms/{aid}/notes", json={"text": "  关闭后补一条  "})   # 已关闭也能加
        self.assertEqual(r2.status_code, 201, r2.text)
        for bad in ({"text": ""}, {"text": "   "}, {"text": "x" * 1001}, {}):
            with self.no_write(bad):
                self.assertEqual(self.req("op", "POST", f"/api/admin/alarms/{aid}/notes", json=bad).status_code, 422)
        ev = self.req("vw", "GET", f"/api/admin/alarms/{aid}").json()["events"]
        self.assertEqual([e["at"] for e in ev], sorted(e["at"] for e in ev))
        self.assertEqual([e["detail"]["text"] for e in ev if e["kind"] == "note"], ["第一条", "关闭后补一条"])
        self.assertEqual([e["kind"] for e in ev], ["triggered", "note", "closed", "note"])
        a = self.su.execute("SELECT detail FROM audit_log WHERE action = 'alarm.note' AND target_id = %s ORDER BY id", (str(aid),)).fetchall()
        self.assertEqual([x[0]["length"] for x in a], [3, 6])
        self.assertTrue(all("text" not in x[0] for x in a))
        for m in ("PUT", "PATCH", "DELETE"):
            self.assertIn(self.req("pa", m, f"/api/admin/alarms/{aid}/notes").status_code, (404, 405))

    # ---------- 5. 窗口时长 ----------
    def test_05_window_limits(self):
        cases = (("op", 24 * H), ("mix", 7 * D), ("sm", 7 * D), ("ta", 7 * D), ("ag", 7 * D), ("pa", 30 * D))
        for who, cap in cases:
            with self.subTest(who=who):
                with self.no_write(who):
                    r = self.win(who, seconds=cap + 1, device_id=self.devA[0][0])
                self.assertEqual((r.status_code, r.json()["code"]), (422, "window_too_long"), r.text)
                self.assertEqual(r.json()["detail"][0]["max_s"], cap)
                r = self.win(who, seconds=cap, device_id=self.devA[0][0])
                self.assertEqual(r.status_code, 201, r.text)
                self.assertEqual(self.audits("maintenance.create", r.json()["id"]), 1)
        now = self.now()
        bad = ({"ends_at": (now - timedelta(minutes=1)).isoformat()},                                   # 已过
               {"starts_at": (now + timedelta(hours=2)).isoformat(), "ends_at": (now + timedelta(hours=1)).isoformat()},
               {"starts_at": (now - timedelta(minutes=10)).isoformat(), "ends_at": (now + timedelta(hours=1)).isoformat()},
               {"ends_at": (now + timedelta(hours=1)).isoformat(), "reason": "   "},
               {"ends_at": (now + timedelta(hours=1)).isoformat(), "device_id": self.devB[0]},          # 设备不属于该站
               {"ends_at": "2026-11-27T10:00:00"})                                                      # 不带偏移
        for b in bad:
            body = {"station_id": self.SA, "reason": REASON, **b}
            with self.no_write(b):
                r = self.req("op", "POST", "/api/admin/maintenance-windows", json=body)
            self.assertEqual(r.status_code, 422, (b, r.text))
        r = self.req("op", "POST", "/api/admin/maintenance-windows",
                     json={"station_id": self.SA, "reason": REASON, "starts_at": (now - timedelta(minutes=2)).isoformat(),
                           "ends_at": (now + timedelta(hours=1)).isoformat()})   # 早 5 分钟以内可以
        self.assertEqual(r.status_code, 201, r.text)

    # ---------- 6. 快捷屏蔽 ----------
    def test_06_quick_mask(self):
        dev_id, dev_code = self.devA[1]
        aid = self.ins(subj=f"{dev_code}:p1")
        self.assertEqual(self.col(aid, "device_id, suppressed"), (dev_id, False))
        r = self.req("op", "POST", "/api/admin/maintenance-windows",
                     json={"alarm_id": aid, "ends_at": (self.now() + timedelta(hours=2)).isoformat(), "reason": REASON + " 屏蔽 2 小时"})
        self.assertEqual(r.status_code, 201, r.text)
        w = r.json()
        self.assertEqual((w["station_id"], w["device_id"], w["device_code"], w["source_alarm_id"], w["state"]),
                         (self.SA, dev_id, dev_code, aid, "active"))
        self.assertFalse(self.col(aid, "suppressed")[0])   # 已在触发的这条不改 suppressed
        items = self.req("op", "GET", "/api/admin/alarms", params={"q": TITLE}).json()["items"]
        it = next(x for x in items if x["id"] == str(aid))
        self.assertEqual((it["suppressed"], it["in_maintenance"]), (False, True))
        new = self.ins(rule=P + "_new", subj=dev_code, started="now()")
        other = self.ins(rule=P + "_new", subj=self.devA[0][1], started="now()")
        self.assertEqual(self.col(new, "suppressed")[0], True)
        self.assertEqual(self.col(other, "suppressed")[0], False)   # 设备级窗口只屏蔽该设备
        self.assertIn("suppressed", self.kinds(new))
        d = self.req("op", "GET", f"/api/admin/alarms/{new}").json()
        self.assertEqual([x["id"] for x in d["windows"]], [w["id"]])
        # 站和告警不一致 / 另填设备 → 422；告警看不见（运维员乙）→ 403
        for b in ({"station_id": self.SB}, {"device_id": self.devA[0][0]}):
            with self.no_write(b):
                r = self.req("op", "POST", "/api/admin/maintenance-windows",
                             json={"alarm_id": aid, "ends_at": (self.now() + timedelta(hours=1)).isoformat(), "reason": REASON, **b})
            self.assertEqual(r.status_code, 422, r.text)
        with self.no_write("op2"):
            r = self.req("op2", "POST", "/api/admin/maintenance-windows",
                         json={"alarm_id": aid, "ends_at": (self.now() + timedelta(hours=1)).isoformat(), "reason": REASON})
        self.assertEqual(r.status_code, 403)

    # ---------- 7. 提前结束 ----------
    def test_07_end(self):
        r = self.win("op", hours=2, start_in_s=-30)
        wid = r.json()["id"]
        aid = self.ins(rule=P + "_in", subj="zz", started="now()")
        self.assertTrue(self.col(aid, "suppressed")[0])
        rec = self.ins(rule=P + "_in", subj="zz2", started="now()")
        self.recover(rec, "now()")
        r = self.req("op", "POST", f"/api/admin/maintenance-windows/{wid}/end")
        self.assertEqual(r.status_code, 200, r.text)
        b = r.json()
        self.assertEqual((b["state"], b["ended_by_login"]), ("ended", LOGIN["op"]))
        ends, planned, early = self.su.execute("SELECT ends_at, planned_ends_at, ended_early_at FROM maintenance_window WHERE id = %s",
                                               (wid,)).fetchone()
        self.assertLess(abs((ends - self.now()).total_seconds()), 5)
        self.assertGreater(planned, ends)
        self.assertIsNotNone(early)
        self.assertFalse(self.col(aid, "suppressed")[0])   # 仍在触发的解除屏蔽
        self.assertEqual(self.kinds(aid)[-1], "unsuppressed")
        self.assertTrue(self.col(rec, "suppressed")[0])    # 窗口内已恢复的保持
        self.assertEqual(self.audits("maintenance.end", wid), 1)
        with self.no_write("409"):
            r = self.req("op", "POST", f"/api/admin/maintenance-windows/{wid}/end")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "window_ended"))
        self.assertEqual(self.audits("maintenance.end", wid), 1)
        # 未开始的窗口：取消（ends_at = starts_at，永不生效），库层 CHECK 不违反
        r = self.win("pa", seconds=30 * D, start_in_s=2 * D)
        up = r.json()["id"]
        self.assertEqual(r.json()["state"], "upcoming")
        r = self.req("pa", "POST", f"/api/admin/maintenance-windows/{up}/end")
        self.assertEqual((r.status_code, r.json()["state"]), (200, "ended"), r.text)
        s, e = self.su.execute("SELECT starts_at, ends_at FROM maintenance_window WHERE id = %s", (up,)).fetchone()
        self.assertEqual(s, e)
        lst = self.req("op", "GET", "/api/admin/maintenance-windows", params={"station_id": self.SA, "state": "ended"}).json()
        self.assertTrue({wid, up} <= {x["id"] for x in lst["items"]})
        for st in ("active", "upcoming"):
            got = self.req("op", "GET", "/api/admin/maintenance-windows", params={"station_id": self.SA, "state": st}).json()
            self.assertFalse({wid, up} & {x["id"] for x in got["items"]}, st)

    def test_07b_end_only_own_station(self):
        """提前结束只解除本站的屏蔽；别的站刚到期的不算进 unsuppressed、不在本次处理（Opus #55 建议 1）。"""
        wa = self.win("op", hours=2, start_in_s=-30).json()["id"]
        wb = self.win("pa", hours=2, start_in_s=-30, station=self.SB).json()["id"]
        a = self.ins(rule=P + "_own", subj="zz", started="now()")
        b = self.ins(station=self.SB, rule=P + "_own", subj="zz", started="now()")
        self.assertEqual((self.col(a, "suppressed")[0], self.col(b, "suppressed")[0]), (True, True))
        self.su.execute("UPDATE maintenance_window SET ends_at = now() WHERE id = %s", (wb,))   # 乙站窗口刚到期，60 秒任务还没跑
        r = self.req("pa", "POST", f"/api/admin/maintenance-windows/{wa}/end")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(self.col(a, "suppressed")[0])
        self.assertTrue(self.col(b, "suppressed")[0])
        self.assertNotIn("unsuppressed", self.kinds(b))
        det = self.su.execute("SELECT detail FROM audit_log WHERE action = 'maintenance.end' AND target_id = %s", (str(wa),)).fetchone()[0]
        self.assertEqual(det, {"cancelled": False, "unsuppressed": 1})

    # ---------- 8. 越权矩阵 ----------
    def test_08_matrix(self):
        fails, table = [], {}
        nid = 10 ** 12

        def cell(who, name, method, path, want, **kw):
            before = self.world() if method != "GET" else None
            st = self.req(who, method, path, **kw).status_code
            table.setdefault(name, {})[who] = st
            ok = want(st) if callable(want) else st == want
            if not ok:
                fails.append(f"{who} {name}: {st}")
            if before is not None and st >= 400 and self.world() != before:   # 失败的写请求：窗口 / 告警 / 事件 / 审计都不动
                fails.append(f"{who} {name}: {st} but wrote something")

        allowed = lambda s: s not in (401, 403) and s < 500   # noqa: E731
        a = self.ins(subj="mx")                                   # 项目甲，触发中（关闭 → 409，不写）
        b = self.ins(station=self.SB, subj="mx")                  # 项目乙
        t2 = self.ins(station=self.ST2, subj="mx")                # 乙租户
        wa = self.win("pa", hours=1, device_id=self.devA[0][0]).json()["id"]
        wb = self.win("pa", hours=1, station=self.SB, device_id=self.devB[0]).json()["id"]
        ends = (self.now() + timedelta(hours=1)).isoformat()
        for who in (*COLS, "ro"):
            writer = who in WRITERS
            w = allowed if writer else 403
            cell(who, "list", "GET", "/api/admin/alarms", 200, params={"q": TITLE, "page_size": 100})
            cell(who, "detail", "GET", f"/api/admin/alarms/{a}", 200)
            cell(who, "windows", "GET", "/api/admin/maintenance-windows", 200, params={"page_size": 100})
            cell(who, "ack", "POST", f"/api/admin/alarms/{a}/ack", w)
            cell(who, "assign", "POST", f"/api/admin/alarms/{a}/assign", w, json={"assignee_id": None})
            cell(who, "notes", "POST", f"/api/admin/alarms/{a}/notes", w, json={"text": f"matrix {who}"})
            cell(who, "close", "POST", f"/api/admin/alarms/{a}/close", 409 if writer else 403, json={"reason": "fixed"})
            cell(who, "win_create", "POST", "/api/admin/maintenance-windows", 201 if writer else 403,
                 json={"station_id": self.SA, "device_id": self.devA[0][0], "ends_at": ends, "reason": REASON})
            cell(who, "win_end", "POST", f"/api/admin/maintenance-windows/{self.win('pa', hours=1, device_id=self.devA[0][0]).json()['id']}/end",
                 200 if writer else 403)
            # 读接口只含本范围
            ids = {int(x["id"]) for x in self.req(who, "GET", "/api/admin/alarms", params={"q": TITLE, "page_size": 100}).json()["items"]}
            sees_b, sees_t2 = who in ("pa", "ta", "ro"), who == "pa"
            if (a in ids, b in ids, t2 in ids) != (True, sees_b, sees_t2):
                fails.append(f"{who} list scope: a={a in ids} b={b in ids} t2={t2 in ids}")
            wins = {x["id"] for x in self.req(who, "GET", "/api/admin/maintenance-windows", params={"page_size": 100}).json()["items"]}
            if (wa in wins, wb in wins) != (True, sees_b):
                fails.append(f"{who} windows scope: a={wa in wins} b={wb in wins}")
        # 越过范围：运维员甲 / 服务商甲 碰项目乙 → 403；租户管理员碰乙租户 → 403
        for who, aid, wid, sid in (("op", b, wb, self.SB), ("ag", b, wb, self.SB), ("ta", t2, None, self.ST2), ("op2", a, wa, self.SA)):
            before = self.biz(aid)
            cell(who, "x_detail", "GET", f"/api/admin/alarms/{aid}", 403)
            cell(who, "x_ack", "POST", f"/api/admin/alarms/{aid}/ack", 403)
            cell(who, "x_assign", "POST", f"/api/admin/alarms/{aid}/assign", 403, json={"assignee_id": None})
            cell(who, "x_notes", "POST", f"/api/admin/alarms/{aid}/notes", 403, json={"text": "x"})
            cell(who, "x_close", "POST", f"/api/admin/alarms/{aid}/close", 403, json={"reason": "fixed"})
            cell(who, "x_win_create", "POST", "/api/admin/maintenance-windows", 403,
                 json={"station_id": sid, "ends_at": ends, "reason": REASON})
            if wid:
                cell(who, "x_win_end", "POST", f"/api/admin/maintenance-windows/{wid}/end", 403)
            if self.biz(aid) != before:
                fails.append(f"{who} cross-scope wrote something on alarm {aid}")
        self.assertIsNone(self.su.execute("SELECT ended_early_at FROM maintenance_window WHERE id = %s", (wb,)).fetchone()[0])
        # 不存在的 id：平台 404，其他 403
        for who in (*COLS, "op2"):
            want = 404 if who == "pa" else 403
            cell(who, "nx_detail", "GET", f"/api/admin/alarms/{nid}", want)
            if who in WRITERS:
                cell(who, "nx_ack", "POST", f"/api/admin/alarms/{nid}/ack", want)
                cell(who, "nx_assign", "POST", f"/api/admin/alarms/{nid}/assign", want, json={"assignee_id": None})
                cell(who, "nx_notes", "POST", f"/api/admin/alarms/{nid}/notes", want, json={"text": "x"})
                cell(who, "nx_close", "POST", f"/api/admin/alarms/{nid}/close", want, json={"reason": "fixed"})
                cell(who, "nx_end", "POST", f"/api/admin/maintenance-windows/{nid}/end", want)
                cell(who, "nx_station", "POST", "/api/admin/maintenance-windows", want,
                     json={"station_id": nid, "ends_at": ends, "reason": REASON})
                cell(who, "nx_quick", "POST", "/api/admin/maintenance-windows", want,
                     json={"alarm_id": nid, "ends_at": ends, "reason": REASON})
        # 只读 / 巡查员 / AI 写了什么？
        n = self.su.execute("SELECT count(*) FROM alarm_event WHERE alarm_id = %s AND kind = 'note' AND detail->>'text' = ANY(%s)",
                            (a, ["matrix vw", "matrix ai", "matrix ro"])).fetchone()[0]
        if n:
            fails.append(f"viewer / ai / readonly wrote {n} notes")
        for name, row in table.items():
            print(f"{name:14s}", " ".join(f"{k}={v}" for k, v in row.items()))
        self.assertEqual(fails, [])

    # ---------- 9. 列表 ----------
    def test_09_list_filters(self):
        su = self.su
        rule2 = P + "_f2"
        dev_id, dev_code = self.devA[0]
        f = {}
        f["crit_active"] = self.ins(subj="f1", sev="critical", started="now() - interval '3 hours'")
        f["warn_rec_acked"] = self.ins(subj="f2", ended="now() - interval '10 minutes'", started="now() - interval '5 hours'")
        su.execute("UPDATE alarm SET acked_at = now(), acked_by = 'x' WHERE id = %s", (f["warn_rec_acked"],))
        f["info_closed"] = self.ins(rule=rule2, subj="f3", sev="info", started="now() - interval '2 days'",
                                    ended="now() - interval '1 day'")
        su.execute("UPDATE alarm SET closed_at = ended_at, close_reason = 'fixed' WHERE id = %s", (f["info_closed"],))
        f["dev_assigned"] = self.ins(subj=f"{dev_code}:k", started="now() - interval '20 minutes'")
        su.execute("UPDATE alarm SET assignee_id = %s WHERE id = %s", (self.uid["op"], f["dev_assigned"]))
        f["suppressed"] = self.ins(rule=rule2, subj="f5", started="now() - interval '30 minutes'")
        su.execute("UPDATE alarm SET suppressed = true WHERE id = %s", (f["suppressed"],))
        f["other_station"] = self.ins(station=self.SB, subj="f6", started="now() - interval '40 minutes'")
        f["other_tenant"] = self.ins(station=self.ST2, subj="f7", started="now() - interval '50 minutes'")
        meta = {k: su.execute("SELECT a.station_id, s.agent_id, a.tenant_id, a.severity, a.ended_at IS NULL, a.acked_at IS NOT NULL, "
                              "a.closed_at IS NOT NULL, a.rule, a.device_id, a.assignee_id, a.suppressed, a.started_at, a.subject "
                              "FROM alarm a JOIN station s ON s.id = a.station_id WHERE a.id = %s", (v,)).fetchone() for k, v in f.items()}
        ag_wuxi = meta["crit_active"][1]
        t_mid = self.now() - timedelta(hours=4)

        def got(who="pa", **params):
            r = self.req(who, "GET", "/api/admin/alarms", params={"q": TITLE, "page_size": 100, **params})
            self.assertEqual(r.status_code, 200, (params, r.text))
            return {k for k, v in f.items() if str(v) in {x["id"] for x in r.json()["items"]}}

        def want(pred):
            return {k for k, m in meta.items() if pred(m)}

        cases = [
            ({"station_id": self.SA}, lambda m: m[0] == self.SA),
            ({"agent_id": ag_wuxi}, lambda m: m[1] == ag_wuxi),
            ({"tenant_id": "zz-s16b-t2"}, lambda m: m[2] == "zz-s16b-t2"),
            ({"severity": "critical,info"}, lambda m: m[3] in ("critical", "info")),
            ({"cond": "active"}, lambda m: m[4]),
            ({"cond": "recovered"}, lambda m: not m[4]),
            ({"acked": "1"}, lambda m: m[5]), ({"acked": "0"}, lambda m: not m[5]),
            ({"closed": "1"}, lambda m: m[6]), ({"closed": "0"}, lambda m: not m[6]),
            ({"rule": rule2}, lambda m: m[7] == rule2), ({"rule": f"{P},{rule2}"}, lambda m: True),
            ({"device_id": dev_id}, lambda m: m[8] == dev_id),
            ({"assignee_id": str(self.uid["op"])}, lambda m: m[9] == self.uid["op"]),
            ({"suppressed": "1"}, lambda m: m[10]), ({"suppressed": "0"}, lambda m: not m[10]),
            ({"since": t_mid.isoformat()}, lambda m: m[11] >= t_mid),
            ({"until": t_mid.isoformat()}, lambda m: m[11] < t_mid),
            ({"q": "f3"}, lambda m: m[12] == "f3"),
            # 组合
            ({"station_id": self.SA, "closed": "0", "cond": "active", "severity": "warning"},
             lambda m: m[0] == self.SA and not m[6] and m[4] and m[3] == "warning"),
            ({"rule": rule2, "suppressed": "0"}, lambda m: m[7] == rule2 and not m[10]),
        ]
        for params, pred in cases:
            with self.subTest(params=params):
                self.assertEqual(got(**params), want(pred))
        self.assertEqual(got("op", assignee_id="me"), {"dev_assigned"})
        self.assertEqual(got("sm", assignee_id="me"), set())
        # 范围：服务商只见本服务商、租户管理员只见本租户、乙租户管理员只见乙租户
        self.assertEqual(got("ag"), want(lambda m: m[1] == ag_wuxi))
        self.assertEqual(got("ta"), want(lambda m: m[2] == self.tenant))
        self.assertEqual(got("ta2"), {"other_tenant"})
        self.assertEqual(got("op", station_id=self.SB), set())   # 筛选不放宽范围
        # agent_id 字段：客户侧为 null；客户侧不能按服务商筛
        items = self.req("op", "GET", "/api/admin/alarms", params={"q": TITLE}).json()["items"]
        self.assertTrue(items and all(x["agent_id"] is None for x in items))
        items = self.req("ag", "GET", "/api/admin/alarms", params={"q": TITLE}).json()["items"]
        self.assertTrue(items and all(x["agent_id"] == ag_wuxi for x in items))
        r = self.req("op", "GET", "/api/admin/alarms", params={"agent_id": ag_wuxi})
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_filter"))
        # 服务商只能筛自己管辖的服务商（Opus #55 建议 2）；平台不限
        direct = su.execute("SELECT id FROM agent WHERE code = 'ag-direct'").fetchone()[0]
        self.assertEqual(got("ag", agent_id=ag_wuxi), want(lambda m: m[1] == ag_wuxi))
        for bad in (direct, 10 ** 12):
            r = self.req("ag", "GET", "/api/admin/alarms", params={"q": TITLE, "agent_id": bad})
            self.assertEqual((r.status_code, r.json().get("code")), (400, "invalid_filter"), bad)
        self.assertEqual(got("pa", agent_id=direct), want(lambda m: m[1] == direct))
        for p, code in (({"severity": "nope"}, "invalid_filter"), ({"sort": "title"}, "invalid_sort"), ({"cursor": "zzz"}, "invalid_cursor"),
                        ({"anchor": "2026-11-27"}, "invalid_anchor"), ({"anchor": "2026-11-27", "sort": "-severity"}, "invalid_anchor"),
                        ({"since": "2026-11-28", "until": "2026-11-27"}, "invalid_time_range"), ({"assignee_id": "x"}, "invalid_filter")):
            r = self.req("pa", "GET", "/api/admin/alarms", params=p)
            self.assertEqual((r.status_code, r.json()["code"]), (400, code), p)
        for s in ("-started_at", "started_at"):
            self.assertEqual(self.req("pa", "GET", "/api/admin/alarms", params={"anchor": "2026-11-27", "sort": s}).status_code, 200)

    def test_09b_cursor_300(self):
        rule = P + "_page"
        self.su.execute(
            "INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at) "
            "SELECT %s, %s, %s, 'p' || g, (ARRAY['critical','warning','info'])[1 + g %% 3], %s, now() - g * interval '1 minute' "
            "- (g %% 7) * interval '1 second', CASE WHEN g %% 4 = 0 THEN NULL ELSE now() END FROM generate_series(1, 300) g",
            (self.tenant, self.SA, rule, TITLE))
        want = {r[0] for r in self.su.execute("SELECT id FROM alarm WHERE rule = %s", (rule,)).fetchall()}
        self.assertEqual(len(want), 300)
        for sort in ("active", "-started_at", "started_at", "-severity"):
            with self.subTest(sort=sort):
                seen, cur, pages = [], None, 0
                while True:
                    p = {"rule": rule, "page_size": 100, "sort": sort, **({"cursor": cur} if cur else {"with_total": 1})}
                    b = self.req("op", "GET", "/api/admin/alarms", params=p).json()
                    if not cur:
                        self.assertEqual((b["total"], b["total_capped"]), (300, False))
                    seen += [int(x["id"]) for x in b["items"]]
                    pages += 1
                    cur = b["next_cursor"]
                    if not cur:
                        break
                self.assertEqual(len(seen), 300)
                self.assertEqual(set(seen), want)
                self.assertEqual(pages, 3)

    # ---------- 10. 审计：成功恰好一条；租户管理员在操作日志里看得到 ----------
    def test_10_audit_and_customer_log(self):
        aid = self.ins(ended="now() - interval '5 minutes'")
        for path, body, action in ((f"/api/admin/alarms/{aid}/ack", None, "alarm.ack"),
                                   (f"/api/admin/alarms/{aid}/assign", {"assignee_id": self.uid["op"]}, "alarm.assign"),
                                   (f"/api/admin/alarms/{aid}/notes", {"text": "n"}, "alarm.note"),
                                   (f"/api/admin/alarms/{aid}/close", {"reason": "fixed"}, "alarm.close")):
            n = self.audits(action, aid)
            r = self.req("op", "POST", path, json=body)
            self.assertIn(r.status_code, (200, 201), r.text)
            self.assertEqual(self.audits(action, aid), n + 1, action)
        r = self.req("op", "POST", f"/api/admin/alarms/{aid}/ack")   # 幂等确认也记一条（同看板）
        self.assertEqual(self.audits("alarm.ack", aid), 2)
        self.assertEqual(self.kinds(aid).count("acked"), 1)
        r = self.win("op", hours=1)
        wid = r.json()["id"]
        self.assertEqual(self.audits("maintenance.create", wid), 1)
        det = self.su.execute("SELECT detail, station_id FROM audit_log WHERE action = 'maintenance.create' AND target_id = %s",
                              (str(wid),)).fetchone()
        self.assertEqual(set(det[0]), {"device_id", "starts_at", "ends_at", "reason"})
        self.assertEqual(det[1], self.SA)
        self.req("op", "POST", f"/api/admin/maintenance-windows/{wid}/end")
        self.assertEqual(self.audits("maintenance.end", wid), 1)
        for who in ("ta", "op", "vw"):
            r = self.req(who, "GET", "/api/admin/audit", params={"station_id": self.SA, "page_size": 100, "category": "alarm"})
            self.assertEqual(r.status_code, 200, r.text)
            acts = {(x["action"], x["target_id"]) for x in r.json()["items"]}
            self.assertIn(("alarm.close", str(aid)), acts, who)
            self.assertIn(("alarm.note", str(aid)), acts, who)
            r = self.req(who, "GET", "/api/admin/audit", params={"station_id": self.SA, "page_size": 100, "category": "maintenance"})
            self.assertEqual(r.status_code, 200, r.text)
            acts = {(x["action"], x["target_id"]) for x in r.json()["items"]}
            self.assertIn(("maintenance.create", str(wid)), acts, who)
            self.assertIn(("maintenance.end", str(wid)), acts, who)

    # ---------- 11. 看板回归 ----------
    def test_11_dashboard_unchanged(self):
        a1, a2 = self.ins(subj="d1"), self.ins(subj="d2")
        r = self.req("op", "POST", f"/api/alarms/{a1}/ack")
        self.assertEqual(r.status_code, 200, r.text)
        b = r.json()
        self.assertEqual(set(b), {"id", "acked", "acked_at"})
        self.assertEqual(self.col(a1, "acked_by, acked_by_id"), (LOGIN["op"], self.uid["op"]))
        self.assertEqual(self.req("sm", "POST", f"/api/alarms/{a1}/ack").json(), b)   # 幂等：原确认人 / 时间
        self.assertEqual(self.col(a1, "acked_by, acked_by_id"), (LOGIN["op"], self.uid["op"]))
        r = self.req("op", "POST", "/api/alarms/ack", json={"ids": [a1, a2]})
        self.assertEqual(r.json(), {"acked": [str(a1), str(a2)], "skipped": []})
        self.assertEqual(self.kinds(a1).count("acked"), 1)
        self.assertEqual(self.req("vw", "POST", f"/api/alarms/{a2}/ack").status_code, 403)
        self.assertEqual(self.req("vw", "POST", "/api/alarms/ack", json={"ids": [a2]}).json(), {"acked": [], "skipped": [str(a2)]})
        # 管理平台确认与看板确认响应同形
        a3 = self.ins(subj="d3")
        r = self.req("op", "POST", f"/api/admin/alarms/{a3}/ack")
        self.assertEqual(set(r.json()), {"id", "acked", "acked_at"})
        self.assertEqual(self.col(a3, "acked_by, acked_by_id"), (LOGIN["op"], self.uid["op"]))
        r = self.req("op", "GET", "/api/alarms", params={"station_id": str(self.SA), "q": TITLE, "status": "all"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["items"])
        self.assertEqual({k for x in r.json()["items"] for k in x}, ITEM_KEYS)
        r = self.req("op", "GET", f"/api/alarms/{a1}")
        self.assertEqual(set(r.json()), ITEM_KEYS | {"window", "series", "points"})

    # ---------- 第 17 段 PR-E：告警计数 ----------
    COUNT_FILTERS = {"open": {}, "active": {"cond": "active"}, "unacked": {"acked": "0"}, "critical": {"severity": "critical"},
                     "mine": {"assignee_id": "me"}}

    def counts(self, who):
        r = self.req(who, "GET", "/api/admin/alarm-counts")
        self.assertEqual(r.status_code, 200, (who, r.text))
        self.assertEqual(set(r.json()), set(self.COUNT_FILTERS))
        return r.json()

    def list_totals(self, who):
        out = {}
        for k, extra in self.COUNT_FILTERS.items():
            r = self.req(who, "GET", "/api/admin/alarms", params={"closed": "0", "suppressed": "0", "with_total": 1, "page_size": 1, **extra})
            self.assertEqual(r.status_code, 200, (who, k, r.text))
            self.assertFalse(r.json()["total_capped"])
            out[k] = r.json()["total"]
        return out

    def test_12_counts_same_as_list(self):
        """验收 1、2：五个数 = 列表带对应筛选的 total；各账号只数到自己可见的站（按 zz 告警的增量逐个算）。"""
        su = self.su
        vis = {"pa": {self.SA, self.SB, self.ST2}, "ta": {self.SA, self.SB}, "ro": {self.SA, self.SB}, "ag": {self.SA},
               "sm": {self.SA}, "op": {self.SA}, "vw": {self.SA}, "ai": {self.SA}, "mix": {self.SA}, "op2": {self.SB},
               "ta2": {self.ST2}}
        base = {who: self.counts(who) for who in vis}
        stations = (self.SA, self.SB, self.ST2)
        assignees = (None, self.uid["op"], self.uid["sm"], self.uid["pa"], self.uid["op2"])
        rows, i = [], 0
        for active, closed in ((True, False), (False, False), (False, True)):
            for acked in (False, True):
                for supp in (False, True):
                    for sev in SEVERITIES:
                        for asg in assignees:
                            st = stations[i % 3]
                            aid = self.ins(station=st, subj=f"c{i}", sev=sev, ended=None if active else "now() - interval '5 minutes'")
                            su.execute("UPDATE alarm SET acked_at = CASE WHEN %s THEN now() END, suppressed = %s, assignee_id = %s, "
                                       "closed_at = CASE WHEN %s THEN ended_at END, close_reason = CASE WHEN %s THEN 'fixed' END "
                                       "WHERE id = %s", (acked, supp, asg, closed, closed, aid))
                            rows.append((st, active, closed, acked, supp, sev, asg))
                            i += 1
        self.assertEqual(len(rows), 180)
        fails = []
        for who, sts in vis.items():
            me = self.uid[who]
            mine = [r for r in rows if r[0] in sts and not r[2] and not r[4]]
            want = {"open": len(mine), "active": sum(r[1] for r in mine), "unacked": sum(not r[3] for r in mine),
                    "critical": sum(r[5] == "critical" for r in mine), "mine": sum(r[6] == me for r in mine)}
            got = self.counts(who)
            delta = {k: got[k] - base[who][k] for k in got}
            if delta != want:
                fails.append(f"{who} delta {delta} != {want}")
            totals = self.list_totals(who)
            if got != totals:
                fails.append(f"{who} counts {got} != list totals {totals}")
        self.assertEqual(fails, [])
        # 明确的非零检查：数据真的覆盖到了每个数
        d = {k: self.counts("pa")[k] - base["pa"][k] for k in self.COUNT_FILTERS}
        self.assertEqual(d, {"open": 60, "active": 30, "unacked": 30, "critical": 20, "mine": 12})
        self.assertGreater(self.counts("op")["mine"] - base["op"]["mine"], 0)

    def test_12b_counts_asymmetric(self):
        """active / unacked 各自钉住：open 里 触发中 2 条、已恢复 1 条；未确认 1 条、已确认 2 条（Opus 第 1 轮必须修 1）。"""
        b = self.counts("op")
        self.ins(subj="y1")                                                                          # 触发中、未确认
        self.su.execute("UPDATE alarm SET acked_at = now() WHERE id = %s", (self.ins(subj="y2"),))   # 触发中、已确认
        self.su.execute("UPDATE alarm SET acked_at = now() WHERE id = %s",
                        (self.ins(subj="y3", ended="now() - interval '5 minutes'"),))                 # 已恢复、已确认
        got = self.counts("op")
        self.assertEqual({k: got[k] - b[k] for k in got}, {"open": 3, "active": 2, "unacked": 1, "critical": 0, "mine": 0})
        self.assertEqual(got, self.list_totals("op"))

    def test_13_counts_scope_and_auth(self):
        """验收 2：运维员甲看不到项目乙的告警进数；没有有效授权 403；未登录 401。"""
        before = {who: self.counts(who) for who in ("op", "op2", "ag", "ta", "ta2", "pa")}
        self.ins(station=self.SB, subj="s1", sev="critical")
        after = {who: self.counts(who) for who in before}
        for who in ("op", "ag", "ta2"):
            self.assertEqual(after[who], before[who], who)
        for who in ("op2", "ta", "pa"):
            self.assertEqual((after[who]["open"] - before[who]["open"], after[who]["critical"] - before[who]["critical"]), (1, 1), who)
        r = self.req("exp", "GET", "/api/admin/alarm-counts")
        self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"), r.text)
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/api/admin/alarm-counts").status_code, 401)

    def test_14_counts_follow_lifecycle(self):
        """验收 3：关闭已恢复的 → open -1；开维护窗口后新触发的 → open 不变；指派给本人 → mine +1，取消 → -1。"""
        bid = self.ins(subj="l3")
        c2, s2 = self.counts("op"), self.counts("sm")
        self.assertEqual(self.req("op", "POST", f"/api/admin/alarms/{bid}/assign", json={"assignee_id": self.uid["op"]}).status_code, 200)
        self.assertEqual(self.counts("op"), {**c2, "mine": c2["mine"] + 1})
        self.assertEqual(self.counts("sm"), s2)   # 同站的其他人：只有 mine 跟本人走，这里不变
        self.assertEqual(self.req("op", "POST", f"/api/admin/alarms/{bid}/assign", json={"assignee_id": None}).status_code, 200)
        self.assertEqual(self.counts("op"), c2)
        aid = self.ins(subj="l1", ended="now() - interval '5 minutes'")
        c0 = self.counts("op")
        r = self.req("op", "POST", f"/api/admin/alarms/{aid}/close", json={"reason": "fixed"})
        self.assertEqual(r.status_code, 200, r.text)
        c1 = self.counts("op")
        self.assertEqual(c1["open"], c0["open"] - 1)
        self.assertEqual(self.win("op", hours=1, start_in_s=-1).status_code, 201)
        self.fire(P + "_l2")
        new = self.su.execute("SELECT id, suppressed FROM alarm WHERE rule = %s", (P + "_l2",)).fetchone()
        self.assertTrue(new[1])
        self.assertEqual(self.counts("op"), c1)
        self.assertEqual(self.counts("pa")["open"], self.list_totals("pa")["open"])

    # ---------- 第 17 段 PR-E：时间线取最新 500 条 ----------
    def test_15_timeline_latest_500(self):
        su = self.su
        aid = self.ins(subj="t1")
        # 600 条备注；每两条同一时刻（按 id 定序）
        su.execute("INSERT INTO alarm_event (alarm_id, station_id, at, kind, detail) "
                   "SELECT %s, %s, now() + (g / 2) * interval '1 second', 'note', jsonb_build_object('text', 'n' || g) "
                   "FROM generate_series(1, 600) g", (aid, self.SA))
        all_ids = [r[0] for r in su.execute("SELECT id FROM alarm_event WHERE alarm_id = %s ORDER BY at, id", (aid,)).fetchall()]
        self.assertGreater(len(all_ids), 600)
        d = self.req("vw", "GET", f"/api/admin/alarms/{aid}").json()
        self.assertEqual([e["id"] for e in d["events"]], all_ids[-500:])
        self.assertTrue(d["events_truncated"])
        self.assertEqual(d["events"][-1]["detail"], {"text": "n600"})
        # 不到 500 条：内容和旧写法（正序取前 500）逐条相同
        bid = self.ins(subj="t2")
        self.req("op", "POST", f"/api/admin/alarms/{bid}/notes", json={"text": "a"})
        self.req("op", "POST", f"/api/admin/alarms/{bid}/ack")
        old = su.execute("SELECT id, at, kind, actor_id, actor_login, detail FROM alarm_event WHERE alarm_id = %s "
                         "ORDER BY at, id LIMIT 500", (bid,)).fetchall()
        d = self.req("vw", "GET", f"/api/admin/alarms/{bid}").json()
        self.assertFalse(d["events_truncated"])
        self.assertEqual(d["events"], [{"id": r[0], "at": r[1].astimezone(BJ).isoformat(timespec="seconds"), "kind": r[2],
                                        "actor_id": r[3], "actor_login": r[4], "detail": r[5] or {}} for r in old])
        self.assertEqual([e["kind"] for e in d["events"]], ["triggered", "note", "acked"])
        # 恰好 500 条：不截断
        cid = self.ins(subj="t3")
        n = su.execute("SELECT count(*) FROM alarm_event WHERE alarm_id = %s", (cid,)).fetchone()[0]
        su.execute("INSERT INTO alarm_event (alarm_id, station_id, kind, detail) SELECT %s, %s, 'note', '{}' FROM generate_series(1, %s)",
                   (cid, self.SA, 500 - n))
        d = self.req("vw", "GET", f"/api/admin/alarms/{cid}").json()
        self.assertEqual((len(d["events"]), d["events_truncated"]), (500, False))


if __name__ == "__main__":
    unittest.main()
