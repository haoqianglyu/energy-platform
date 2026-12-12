"""newco/authz.py 纯逻辑：SCOPE_SQL 结果行 → Principal；断言的状态码口径（管理员 404、其他人 403）；me 结构；请求内缓存。
库里的真实可见范围见 tests/test_agent_org_db.py（需要 TEST_DB_DSN）。"""
import unittest
from types import SimpleNamespace

from fastapi import HTTPException

from newco import authz

USER = {"id": 7, "login": "u", "display_name": "U", "tenant_id": "t-demo"}


def row(role, role_name, tid=None, tname=None, ou=None, st_code=None, st_name=None, ag_id=None, ag_name=None, sids=()):
    return (role, role_name, tid, tname, ou, st_code, st_name, ag_id, ag_name, list(sids))


class FakeConn:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def execute(self, sql, args):
        self.calls.append((sql, args))
        return SimpleNamespace(fetchall=lambda: self.rows)


class PrincipalTest(unittest.TestCase):
    def test_merge_roles_and_scopes(self):
        p = authz.from_rows(USER, [
            row("viewer", "只读", "t-demo", "示例集团", ou="华东一厂", sids=[1, 4]),
            row("operator", "操作员", "t-demo", "示例集团", st_code="st-demo-01", st_name="1 号站", sids=[1]),
        ])
        self.assertEqual(p.stations, {1: {"viewer", "operator"}, 4: {"viewer"}})
        self.assertFalse(p.is_platform_admin)
        self.assertEqual(p.agent_ids, frozenset())
        self.assertEqual([s["kind"] for s in p.scopes], ["org_unit", "station"])
        self.assertEqual(p.scopes[0]["label"], "示例集团 / 华东一厂（含下级）")
        self.assertEqual(p.scopes[1]["label"], "示例集团 / 1 号站")
        self.assertNotIn("agent", p.scopes[0])

    def test_agent_and_platform(self):
        p = authz.from_rows(USER, [row("agent_admin", "服务商管理员", ag_id=3, ag_name="示例服务商", sids=[2, 5])])
        self.assertEqual(p.agent_ids, frozenset({3}))
        self.assertEqual(p.scopes[0]["kind"], "agent")
        self.assertEqual(p.scopes[0]["agent"], {"id": 3, "name": "示例服务商"})
        self.assertEqual(p.scopes[0]["label"], "服务商「示例服务商」名下全部站点")
        a = authz.from_rows(USER, [row("platform_admin", "平台管理员", sids=[1, 2])])
        self.assertTrue(a.is_platform_admin)
        self.assertEqual(a.scopes[0]["label"], "全部（整个平台）")
        t = authz.from_rows(USER, [row("tenant_admin", "租户管理员", "t-demo", "示例集团", sids=())])
        self.assertEqual((t.scopes[0]["kind"], t.stations), ("tenant", {}))

    def test_me_shape(self):
        me = authz.from_rows(USER, [row("viewer", "只读", "t-demo", "示例集团", ou="华东一厂", sids=[1])]).me()
        self.assertEqual(list(me), ["username", "display_name", "tenant_id", "roles", "scopes"])
        self.assertEqual(list(me["scopes"][0]), ["role", "role_name", "kind", "tenant_id", "org_unit", "station", "label"])
        self.assertEqual((me["username"], me["roles"]), ("u", ["viewer"]))
        self.assertEqual(authz.from_rows(USER, []).me()["roles"], [])

    def status(self, fn):
        with self.assertRaises(HTTPException) as cm:
            fn()
        return cm.exception.status_code

    def test_require_station_status_codes(self):
        user = authz.from_rows(USER, [row("viewer", "只读", "t-demo", "示例集团", sids=[1])])
        admin = authz.from_rows(USER, [row("platform_admin", "平台管理员", sids=[1, 2])])
        self.assertEqual(user.require_station(1, "x"), {"viewer"})
        self.assertEqual(self.status(lambda: user.require_station(None, "x")), 403)   # 不存在：非管理员 403
        self.assertEqual(self.status(lambda: admin.require_station(None, "x")), 404)  # 不存在：管理员 404
        self.assertEqual(self.status(lambda: user.require_station(2, "x")), 403)      # 存在但越权
        self.assertEqual(self.status(lambda: user.require_station(1, "x", authz.ACK_ROLES)), 403)  # viewer 不能确认
        self.assertEqual(admin.require_station(2, "x", authz.ACK_ROLES), {"platform_admin"})
        self.assertEqual(self.status(user.require_platform_admin), 403)
        admin.require_platform_admin()
        self.assertEqual((user.missing_status(), admin.missing_status()), (403, 404))

    def test_one_query_and_request_cache(self):
        self.assertIn("expires_at IS NULL OR expires_at > now()", authz.SCOPE_SQL)
        c = FakeConn([row("viewer", "只读", "t-demo", "示例集团", sids=[1])])
        req = SimpleNamespace(state=SimpleNamespace(user=USER))
        p = authz.principal(c, req)
        self.assertIs(authz.principal(c, req), p)
        self.assertEqual(len(c.calls), 1)
        self.assertEqual(c.calls[0][1], {"u": 7})
        req.state.user = {**USER, "id": 8}   # 换了用户（同一 state 对象）不复用
        authz.principal(c, req)
        self.assertEqual(len(c.calls), 2)


if __name__ == "__main__":
    unittest.main()
