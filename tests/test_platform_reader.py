"""P2-12c 全站只读账号（不连库）：authz 的纯逻辑、写拦截中间件、迁移 / 反向 SQL / compose / 密码脚本的形状。
连库的六组验收在 tests/test_platform_reader_db.py。"""
import re
import unittest
from pathlib import Path
from unittest import mock

import yaml
from fastapi.testclient import TestClient

from newco import api, authz

ROOT = Path(__file__).resolve().parents[1]
MIG = ROOT / "deploy/db/init/99zt-platform-reader.sql"
RB = ROOT / "deploy/db/rollback/99zt-platform-reader.sql"
READER = {"id": 9, "login": "ai-chat", "display_name": "", "tenant_id": None, "platform_reader": True}


class FakeConn:
    def __init__(self, rows):
        self.rows, self.sql = rows, []

    def execute(self, sql, args=None):
        self.sql.append(sql)
        return mock.Mock(fetchall=lambda: self.rows)


class AuthzTest(unittest.TestCase):
    def test_marker_not_in_role_tables(self):
        r = authz.PLATFORM_READER
        self.assertNotIn(r, authz.ROLE_ORDER)
        self.assertNotIn(r, authz.ACK_ROLES)
        self.assertNotIn(r, authz.CUSTOMER_ROLES)
        self.assertNotIn(r, authz.GRANTABLE)
        self.assertFalse(any(r in caps for caps in authz.ADMIN_CAPS.values()))

    def test_principal(self):
        P = authz.platform_reader(READER, [1, 2, 3])
        self.assertEqual(P.stations, {s: frozenset({"platform_reader"}) for s in (1, 2, 3)})
        self.assertFalse(P.is_platform_admin)
        self.assertEqual((P.scopes, P.agent_ids, P.top_role()), ([], frozenset(), ""))
        for f in authz.ADMIN_CAPS:
            self.assertIsNone(P.admin_scope(f), f)
            self.assertIsNone(P.admin_scope(f, write=True), f)
        me = P.admin_me()
        self.assertIsNone(me["role"])
        self.assertTrue(all(v == {"access": "none", "scope": None} for v in me["caps"].values()))
        self.assertFalse(P.can_grant("viewer", 1))
        self.assertFalse(P.can_manage_user(1, []))
        self.assertEqual(P.require_station(2, "x"), frozenset({"platform_reader"}))
        with self.assertRaises(Exception):
            P.require_station(2, "x", authz.ACK_ROLES)   # 确认 / 处置告警这类按角色判的一律拒绝
        self.assertEqual(P.missing_status(), 403)

    def test_load_one_query(self):
        """登记账号：只查一次站表（代替 SCOPE_SQL，不多一次查询）；普通账号：只跑 SCOPE_SQL，与合并前相同。"""
        c = FakeConn([(5,), (7,)])
        P = authz.load(c, READER)
        self.assertEqual(set(P.stations), {5, 7})
        self.assertEqual(len(c.sql), 1)
        self.assertNotIn("user_scopes", c.sql[0])
        c = FakeConn([])
        P = authz.load(c, {"id": 1, "login": "x", "display_name": "", "tenant_id": None})
        self.assertEqual((c.sql, P.stations), ([authz.SCOPE_SQL], {}))
        c = FakeConn([])
        authz.load(c, {**READER, "platform_reader": False})
        self.assertEqual(c.sql, [authz.SCOPE_SQL])


class MiddlewareTest(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(api.app)

    def test_writes_blocked_before_handler(self):
        with mock.patch.object(api, "_session_user", return_value=dict(READER)), \
             mock.patch.object(api, "pool", mock.Mock(**{"connection.side_effect": AssertionError("handler must not run")})):
            for m, p in (("POST", "/api/alarms/1/ack"), ("POST", "/api/auth/password"), ("PATCH", "/api/admin/grants/1"),
                         ("DELETE", "/api/admin/agents/1/stations/1"), ("PUT", "/api/admin/agents/1/stations/1"),
                         ("POST", "/api/sites/st-lab-01/ai/feedback"), ("POST", "/api/no-such-write")):
                r = self.c.request(m, p, json={})
                self.assertEqual((r.status_code, r.json()), (403, {"detail": "read-only account", "code": "readonly_account"}), p)

    def test_other_accounts_unchanged(self):
        """不带登记标记的账号：中间件不拦、不记日志（写请求照常到处理函数，这里到 422 校验为止）。"""
        u = {"id": 1, "login": "someone", "display_name": "", "tenant_id": None}
        with mock.patch.object(api, "_session_user", return_value=u), self.assertNoLogs("newco.platform_reader", "INFO"):
            r = self.c.post("/api/auth/password", json={})
        self.assertEqual(r.status_code, 422)


class FilesTest(unittest.TestCase):
    def test_migration_shape(self):
        sql = MIG.read_text()
        body = re.sub(r"--[^\n]*", "", sql)
        self.assertLess(body.index("SET LOCAL lock_timeout"), body.index("LOCK TABLE users"))
        self.assertEqual(body.count("ON CONFLICT"), 2)
        self.assertEqual(body.count("DO NOTHING"), 2)
        self.assertNotRegex(body, r"(?i)UPDATE\s+users")             # 不回写 status / password_hash
        self.assertNotRegex(body, r"(?i)SET\s+(status|password_hash)")
        self.assertNotRegex(body, r"(?i)(INSERT INTO|UPDATE|DELETE FROM|ALTER TABLE|DROP \w+ IF EXISTS \w+ ON)\s+user_scopes")
        grants = re.findall(r"(?i)GRANT[^;]+;", body)
        self.assertEqual(grants, ["GRANT SELECT ON platform_reader TO newco_api;"])
        self.assertNotIn("newco_agent", body)
        self.assertTrue(body.strip().startswith("BEGIN;") and body.strip().endswith("COMMIT;"))

    def test_rollback_shape(self):
        sql = re.sub(r"--[^\n]*", "", RB.read_text())
        steps = ["platform_reader_backup_99zt", "DELETE FROM auth_session", "SET status = 'disabled'",
                 "DROP TABLE IF EXISTS platform_reader", "DELETE FROM schema_migrations WHERE filename = '99zt-platform-reader.sql'"]
        pos = [sql.index(s) for s in steps]
        self.assertEqual(pos, sorted(pos))
        self.assertTrue(MIG.exists())   # 反向 SQL 不在 deploy/db/init/（那里会被当正向迁移执行）
        self.assertEqual(RB.parent.name, "rollback")

    def test_compose(self):
        text = (ROOT / "compose.yaml").read_text()
        self.assertIn(f"./deploy/db/init/{MIG.name}:/docker-entrypoint-initdb.d/{MIG.name}:ro", text)
        svcs = yaml.safe_load(text)["services"]
        env = svcs["agent"]["environment"]
        self.assertEqual(env["NEWCO_CHAT_API_USER"], "ai-chat")
        self.assertEqual(env["NEWCO_CHAT_API_PASSWORD"], "${AGENT_CHAT_API_PASSWORD:-}")
        self.assertEqual(env["NEWCO_API_USER"], "ai-agent")                       # 巡检账号不变
        self.assertEqual(text.count("AGENT_CHAT_API_PASSWORD"), 2)                 # 只在 agent 服务（含注释一处）
        for name, svc in svcs.items():
            if name != "agent":
                self.assertNotIn("AGENT_CHAT_API_PASSWORD", str(svc.get("environment")), name)

    def test_only_path_from_outside_is_caddy(self):
        """「经 Caddy 的请求都带 X-Forwarded-For」的静态前提：api 不发布端口（外面只能经 Caddy 进来）；Caddyfile 里转给 api 的
        都是不带 header_up 的 reverse_proxy（Caddy 2 的 reverse_proxy 缺省总是写 X-Forwarded-For，不信任外来值时改写成真实客户端 IP），
        也没有任何地方删 / 改这个头。线上实测见 PR 的部署前核对项。"""
        svcs = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]
        self.assertNotIn("ports", svcs["api"])
        self.assertNotIn("network_mode", svcs["api"])
        caddy = (ROOT / "deploy/caddy/Caddyfile").read_text()
        self.assertEqual(re.findall(r"reverse_proxy api:8000[^\n]*", caddy), ["reverse_proxy api:8000", "reverse_proxy api:8000"])
        self.assertNotIn("header_up", caddy)
        self.assertNotRegex(caddy, r"(?i)x-forwarded-for|trusted_proxies")

    def test_password_not_auto_generated(self):
        """没配密码 = 关：init-secrets.sh 只补 .env.example 里 =CHANGE_ME 的项，seed-test-users.sh 的自动生成循环里没有 ai-chat。"""
        ex = (ROOT / ".env.example").read_text()
        self.assertNotRegex(ex, r"(?m)^AGENT_CHAT_API_PASSWORD=")
        seed = (ROOT / "scripts/seed-test-users.sh").read_text()
        loop = re.search(r"for pair in ([^;]+);", seed).group(1)
        self.assertNotIn("ai-chat", loop)
        self.assertIn("ai-agent:AGENT_API_PASSWORD", loop)


if __name__ == "__main__":
    unittest.main()
