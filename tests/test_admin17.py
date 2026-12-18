"""第 17 段：模型库 / 平台设置 / 操作日志顶层页（筛选 + 导出）。

纯逻辑用例直接跑；库用例要 TEST_DB_DSN（同 tests/test_admin_db.py，scripts/test-db.sh / CI 建临时库）。
"""
import csv
import io
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from fastapi import HTTPException

from newco import api  # noqa: F401  先加载 api（api_admin 与 api 互相引用）
from newco import api_admin, api_settings, audit

from tests import test_admin_db as base   # 不能 import 类名：会被 discover 在本模块再跑一遍父类全部用例

SIX = base.SIX

DSN = os.environ.get("TEST_DB_DSN")
BJ = timezone(timedelta(hours=8))


class AuditFilterTest(unittest.TestCase):
    def run_f(self, customer=False, **kw):
        conds, args = [], {}
        api_admin.audit_filters(conds, args, customer, **{"category": None, "result": None, "actor": None, **kw})
        return conds, args

    def test_category(self):
        conds, args = self.run_f(category="license")
        self.assertEqual(args["cat_like"], ["license.%"])
        self.assertIn("LIKE ANY", conds[0])
        with self.assertRaises(HTTPException) as e:
            self.run_f(category="nope")
        self.assertEqual(e.exception.status_code, 400)
        self.assertTrue(set(api_admin.CUSTOMER_CATEGORIES) <= set(api_admin.AUDIT_CATEGORIES))

    def test_result(self):
        conds, args = self.run_f(result="fail")
        self.assertEqual(args["fail_results"], ["failed", "denied"])   # 库里没有 'fail' 这个值
        self.assertEqual(self.run_f(result="ok")[0], ["l.result = 'ok'"])
        with self.assertRaises(HTTPException):
            self.run_f(result="maybe")

    def test_actor_escape_and_customer_mask(self):
        conds, args = self.run_f(actor=" Ad%m_ ")
        self.assertEqual(args["actor_like"], "%ad\\%m\\_%")
        self.assertEqual(len(conds), 1)
        conds, _ = self.run_f(customer=True, actor="admin")
        self.assertIn("l.actor_role <> 'platform_admin'", conds)
        self.assertEqual(self.run_f(actor="  "), ([], {}))
        conds, _ = self.run_f(actor="admin", full_sql="(l.agent_id = ANY(%(mine)s))")   # 混合角色：客户侧那部分行照样屏蔽
        self.assertIn("((l.agent_id = ANY(%(mine)s)) OR l.actor_role <> 'platform_admin')", conds)
        self.assertEqual(len(self.run_f(actor="admin", full_sql="TRUE")[0]), 1)

    def test_system_logins(self):
        self.assertEqual(self.run_f(system=True), ([], {}))
        conds, args = self.run_f(system=False)
        self.assertEqual(args["system_logins"], ["ai-agent", "ai-chat"])
        self.assertEqual(len(conds), 1)

    def test_full_view_mixed_roles(self):
        from tests.test_admin_caps import USER, principal, row
        from newco import authz
        self.assertEqual(api_admin.audit_full_view(principal("platform_admin"), False), "TRUE")
        self.assertEqual(api_admin.audit_full_view(principal("agent_admin"), False), "TRUE")
        self.assertEqual(api_admin.audit_full_view(principal("viewer"), False), "FALSE")
        mixed = authz.from_rows(USER, [row("agent_admin", ag_id=3, sids=(1,)), row("viewer", sids=(2,))])
        _, args, strip = api_admin.audit_scope(mixed, False)
        self.assertFalse(strip)
        self.assertIn("%(mine)s", api_admin.audit_full_view(mixed, False))
        self.assertIn("mine", args)

    def test_naive_dates_and_order(self):
        naive = datetime(2026, 11, 1)
        self.assertEqual(api_admin._aware(naive).utcoffset(), timedelta(hours=8))
        from tests.test_admin_caps import principal
        with self.assertRaises(HTTPException) as e:
            api_admin._audit_where(principal("platform_admin"), mine=False, agent_id=None, target_type=None, target_id=None,
                                   station_id=None, action=None, since=datetime(2026, 11, 2, tzinfo=BJ), until=naive,
                                   category=None, result=None, actor=None)
        self.assertEqual(e.exception.status_code, 400)

    def test_csv_cell(self):
        for v, want in (("=1+1", "'=1+1"), ("+86", "'+86"), ("-x", "'-x"), ("@a", "'@a"), ("ok", "ok"), (None, ""), (3, "3"),
                        ("\t=1+1", "'\t=1+1"), ("\r=1", "'\r=1"), ("\n@x", "'\n@x")):
            self.assertEqual(api_admin.csv_cell(v), want)
        self.assertEqual(api_admin.csv_cell({"a": "中"}), '{"a": "中"}')

    def test_labels(self):
        self.assertEqual(audit.action_name("settings.update"), "修改平台设置")
        self.assertEqual(audit.action_name("x.unknown"), "x.unknown")


class SettingsPureTest(unittest.TestCase):
    def test_confirm_strict_bool(self):
        from pydantic import ValidationError
        for bad in (1, "true", "yes"):
            with self.assertRaises(ValidationError):
                api_settings.SettingsBody(values={}, confirm=bad)
        self.assertIs(api_settings.SettingsBody(values={}, confirm=True).confirm, True)

    def test_readonly_whitelist_no_secrets(self):
        items = api_settings.readonly_items()
        keys = {i["key"] for i in items}
        self.assertIn("LICENSE_ENFORCE", keys)
        self.assertFalse(keys & set(api_settings.EDITABLE))
        text = repr(items).lower()
        for bad in ("password", "secret", "token", "dsn"):
            self.assertNotIn(bad, text)
        for k, v in os.environ.items():   # 环境里任何像密钥的值都不能出现在只读项里
            if any(s in k.upper() for s in ("PASSWORD", "SECRET", "TOKEN", "KEY", "DSN")) and len(v) >= 6:
                self.assertNotIn(v, repr(items), k)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class Admin17DbTest(base.AdminDbTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.su.execute("DELETE FROM platform_setting")

    def test_model_library_scope(self):
        for who in SIX:
            r = self.req(who, "GET", "/api/admin/model-library")
            self.assertEqual(r.status_code, 200 if who == "platform-admin" else 403, who)   # 旧 3D 图元模板页仍只给平台管理员（cap twin_models）
        from newco import twin_site
        self.assertEqual(len(self.req("platform-admin", "GET", "/api/admin/model-library").json()["templates"]),
                         len(twin_site.load_templates()))

    def test_settings_scope_and_update(self):
        for who in SIX:
            self.assertEqual(self.req(who, "GET", "/api/admin/settings").status_code, 200 if who == "platform-admin" else 403, who)
            self.assertEqual(self.req(who, "PUT", "/api/admin/settings", json={"values": {"support.phone": "1"}, "confirm": True}).status_code,
                             200 if who == "platform-admin" else 403, who)
            self.assertEqual(self.req(who, "GET", "/api/admin/settings/public").status_code, 200, who)
        self.su.execute("DELETE FROM platform_setting")
        url = "/api/admin/settings"
        n0 = self.su.execute("SELECT count(*) FROM audit_log WHERE action = 'settings.update'").fetchone()[0]
        self.assertEqual(self.req("platform-admin", "PUT", url, json={"values": {"LICENSE_ENFORCE": "0"}, "confirm": True}).status_code, 400)
        self.assertEqual(self.req("platform-admin", "PUT", url, json={"values": {"support.phone": "0510-1234"}}).status_code, 400)
        self.assertEqual(self.req("platform-admin", "PUT", url,
                                  json={"values": {"support.phone": "0510", "support.email": "a@b@c"}, "confirm": True}).status_code, 400)
        self.assertEqual(self.su.execute("SELECT count(*) FROM platform_setting").fetchone()[0], 0)
        r = self.req("platform-admin", "PUT", url, json={"values": {"support.phone": " 0510-8888 8888 "}, "confirm": True})
        self.assertEqual(r.status_code, 200, r.text)
        phone = next(i for i in self.req("platform-admin", "GET", url).json()["editable"] if i["key"] == "support.phone")
        self.assertEqual((phone["value"], phone["updated_by"]), ("0510-8888 8888", "platform-admin"))
        a = self.last_audit("settings.update")
        self.assertEqual(a[10], {"before": {"support.phone": ""}, "after": {"support.phone": "0510-8888 8888"}})
        self.req("platform-admin", "PUT", url, json={"values": {"support.phone": "0510-8888 8888"}, "confirm": True})
        n1 = self.su.execute("SELECT count(*) FROM audit_log WHERE action = 'settings.update'").fetchone()[0]
        self.assertEqual(n1 - n0, 1)   # 值没变不再记
        self.assertEqual(self.req("viewer", "GET", "/api/admin/settings/public").json()["support"]["phone"], "0510-8888 8888")
        # 只读账号（demo-admin 默认在 ADMIN_READONLY_LOGINS 里）就算有平台管理员授权也不能写：这里只验证非平台角色 403（上面）
        body = self.req("platform-admin", "GET", url).text
        for k, v in os.environ.items():
            if any(s in k.upper() for s in ("PASSWORD", "SECRET", "TOKEN", "DSN")) and len(v) >= 6:
                self.assertNotIn(v, body, k)
        self.su.execute("DELETE FROM platform_setting")

    def test_migration_idempotent(self):
        sql = open(os.path.join(os.path.dirname(__file__), "..", "deploy", "db", "init", "99j-settings.sql"), encoding="utf-8").read()
        self.su.execute(sql)
        self.su.execute(sql)

    def test_audit_filters_and_export(self):
        since = (datetime.now(BJ) - timedelta(days=30)).isoformat()
        for who in SIX:
            r = self.req(who, "GET", "/api/admin/audit", params={"since": since, "page_size": 1})
            self.assertEqual(r.status_code, 200, who)
            total = r.json()["total"]
            e = self.req(who, "GET", "/api/admin/audit/export", params={"since": since})
            self.assertEqual(e.status_code, 200, f"{who}: {e.text[:200]}")
            self.assertTrue(e.content.startswith("﻿".encode()))
            rows = list(csv.reader(io.StringIO(e.content.decode("utf-8-sig"))))
            self.assertEqual(len(rows) - 1, total, who)
            self.assertEqual("IP" in rows[0], who in ("platform-admin", "agent_demo"), who)
            for x in r.json()["items"]:
                self.assertIn("action_name", x)
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/audit?category=zzz").status_code, 400)
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/audit?result=x").status_code, 400)
        r = self.req("platform-admin", "GET", "/api/admin/audit", params={"category": "auth", "page_size": 200})
        self.assertTrue(all(x["action"].startswith("auth.") for x in r.json()["items"]))
        r = self.req("platform-admin", "GET", "/api/admin/audit", params={"result": "ok", "page_size": 200})
        self.assertTrue(all(x["result"] == "ok" for x in r.json()["items"]))
        # 客户侧按平台管理员真实登录名搜：0 行
        self.req("platform-admin", "PUT", "/api/admin/settings", json={"values": {"support.hours": "zz-t17"}, "confirm": True})
        self.assertEqual(self.req("viewer", "GET", "/api/admin/audit", params={"actor": "platform-admin"}).json()["total"], 0)
        self.su.execute("DELETE FROM platform_setting")
        old = (datetime.now(BJ) - timedelta(days=100)).isoformat()
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/audit/export", params={"since": old}).status_code, 400)
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/audit/export").status_code, 422)
        a = self.last_audit("audit.export")
        self.assertIn("rows", a[10])

    def test_system_logins_hidden_by_default(self):
        """巡检账号每小时登录：默认不列、不导出；登录失败、别人的登录、mine=1 照常。登录类的「对象」写登录名。"""
        since = datetime.now(BJ) - timedelta(minutes=5)
        me = self.su.execute("SELECT id FROM users WHERE login = 'platform-admin'").fetchone()[0]
        ids = {}
        for k, (login, role, act, res, detail) in {
                "巡检登录": ("ai-agent", "viewer", "auth.login", "ok", "{}"), "问答登录": ("ai-chat", "", "auth.login", "ok", "{}"),
                "巡检失败": ("ai-agent", "", "auth.login_failed", "failed", '{"login": "ai-agent"}'), "巡检别的动作": ("ai-agent", "viewer", "auth.logout", "ok", "{}"),
                "普通登录": ("zz-someone", "viewer", "auth.login", "ok", "{}"), "本人": ("ai-agent", "platform_admin", "auth.login", "ok", "{}")}.items():
            ids[k] = self.su.execute("INSERT INTO audit_log (actor_id, actor_login, actor_role, action, target_type, target_id, detail, result) "
                                     "VALUES (%s, %s, %s, %s, 'user', '987654', %s::jsonb, %s) RETURNING id",
                                     (me if k == "本人" else None, login, role, act, detail, res)).fetchone()[0]

        def seen(**kw):
            r = self.req("platform-admin", "GET", "/api/admin/audit", params={"since": since.isoformat(), "target_id": "987654", "page_size": 100, **kw})
            self.assertEqual(r.status_code, 200, r.text)
            return {k for k, i in ids.items() if i in {x["id"] for x in r.json()["items"]}}
        self.assertEqual(seen(), {"巡检失败", "巡检别的动作", "普通登录"})
        self.assertEqual(seen(system=1), set(ids))
        self.assertEqual(seen(mine=1), {"本人"})

        def export(**kw):
            r = self.req("platform-admin", "GET", "/api/admin/audit/export", params={"since": since.isoformat(), "target_id": "987654", **kw})
            return sorted(x[6] for x in list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))[1:])
        self.assertEqual(export(), ["ai-agent", "ai-agent", "zz-someone"])
        self.assertEqual(len(export(system=1)), 6)
        self.assertEqual(self.last_audit("audit.export")[10]["filters"].get("system"), True)

    def test_system_logins_same_rows_every_way(self):
        """总数、翻页、跳日期和各范围用的是同一个条件：系统账号登录成功的行哪种取法都不出现，也不占名额。"""
        tag, t0 = "987655", datetime.now(BJ) - timedelta(days=3)
        want, every = [], []
        for i in range(12):   # 一小时一条，巡检登录和普通登录隔着来
            sysrow = i % 2 == 0
            every.append(self.su.execute("INSERT INTO audit_log (at, actor_login, actor_role, actor_agent_id, action, target_type, target_id, detail, result) VALUES "
                                         "(%s, %s, 'viewer', (SELECT s.agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1), 'auth.login', 'user', %s, '{}', 'ok') RETURNING id",
                                         (t0 + timedelta(hours=i), "ai-agent" if sysrow else f"zz-{i}", tag)).fetchone()[0])
            want += [] if sysrow else [every[-1]]
        q = {"target_id": tag, "since": (t0 - timedelta(hours=1)).isoformat()}

        def walk(who, **kw):
            got, cur = [], None
            while True:
                r = self.req(who, "GET", "/api/admin/audit", params={**q, "page_size": 2, "with_total": 1, **({"cursor": cur} if cur else {}), **kw}).json()
                self.assertTrue(len(r["items"]) == 2 or not r["next_cursor"], "中间的页不能缺行")
                got += [x["id"] for x in r["items"]]
                cur = r["next_cursor"]
                if not cur:
                    return got, r
        for who in ("platform-admin", "agent_demo"):
            rows = self.req(who, "GET", "/api/admin/audit", params={**q, "page_size": 100}).json()
            self.assertEqual((rows["total"], [x["id"] for x in rows["items"]]), (6, want[::-1]), who)
            self.assertEqual(self.req(who, "GET", "/api/admin/audit", params={**q, "page_size": 4, "page": 2}).json()["total"], 6)
            self.assertEqual(walk(who)[0], want[::-1], who)
            self.assertEqual(walk(who, sort="at", system=1)[0], every, who)
        first = self.req("platform-admin", "GET", "/api/admin/audit", params={**q, "page_size": 2, "with_total": 1}).json()
        self.assertEqual(first["total"], 6)
        r = self.req("platform-admin", "GET", "/api/admin/audit", params={**q, "sort": "at", "page_size": 100, "anchor": (t0 + timedelta(hours=5, minutes=30)).isoformat()}).json()
        self.assertEqual([x["id"] for x in r["items"]], want[3:])

    def test_real_login_not_leaked_to_customers(self):
        """平台操作人的登录类记录：客户侧范围本来就看不到；就算经客户侧的样子给出去，登录名也全去掉。"""
        sid = self.req("viewer", "GET", "/api/stations").json()["stations"][0]["id"]
        self.su.execute("INSERT INTO audit_log (actor_login, actor_role, action, target_type, target_id, station_id, detail, result) "
                        "VALUES ('zz-real-admin', 'platform_admin', 'auth.login_failed', 'user', '987656', %s, '{\"login\": \"zz-real-admin\"}', 'failed')", (sid,))
        since = (datetime.now(BJ) - timedelta(hours=1)).isoformat()
        for shown, prefixes in ((False, api_admin.CUSTOMER_AUDIT_PREFIXES), (True, ("auth.",))):   # 第二遍假装以后把登录类放给客户看：名字照样脱敏
            with mock.patch.object(api_admin, "CUSTOMER_AUDIT_PREFIXES", prefixes):
                for url in ("/api/admin/audit", "/api/admin/audit/export"):
                    r = self.req("viewer", "GET", url, params={"since": since, "target_id": "987656", "system": 1})
                    self.assertEqual(r.status_code, 200)
                    self.assertNotIn("zz-real-admin", r.text, (shown, url))
                    self.assertEqual("刻度云平台运维" in r.text, shown, url)
            if shown:
                self.assertEqual(list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))[1][6], "刻度云平台运维")
        row = {"action": "auth.login_failed", "actor_role": "platform_admin", "actor_login": "zz-real-admin", "actor_id": 1, "detail": {"login": "zz-real-admin", "reason": "x"}}
        self.assertEqual(api_admin.customer_view(row), {"action": "auth.login_failed", "actor_role": "platform_admin", "actor_login": "刻度云平台运维", "actor_id": None, "detail": {"reason": "x"}})

    def test_export_row_cap(self):
        orig = api_admin.EXPORT_MAX_ROWS
        api_admin.EXPORT_MAX_ROWS = 0
        try:
            since = (datetime.now(BJ) - timedelta(days=30)).isoformat()
            r = self.req("platform-admin", "GET", "/api/admin/audit/export", params={"since": since})
            self.assertEqual(r.status_code, 400)
        finally:
            api_admin.EXPORT_MAX_ROWS = orig

    def test_export_formula_escape(self):
        self.su.execute("INSERT INTO audit_log (actor_login, actor_role, action, target_type, target_id, detail, result) "
                        "VALUES ('=cmd', 'platform_admin', 'agent.update', 'agent', '=1+1', '{}', 'ok')")
        r = self.req("platform-admin", "GET", "/api/admin/audit/export",
                     params={"since": (datetime.now(BJ) - timedelta(hours=1)).isoformat(), "actor": "=cmd"})
        rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
        self.assertEqual((rows[1][1], rows[1][6]), ("'=cmd", "'=1+1"))


for _name in dir(base.AdminDbTest):   # 只跑本类自己的用例
    if _name.startswith("test_") and _name not in Admin17DbTest.__dict__:
        setattr(Admin17DbTest, _name, None)

