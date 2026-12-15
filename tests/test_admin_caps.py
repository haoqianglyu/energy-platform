"""管理平台能力表（authz.ADMIN_CAPS / require_admin_scope / admin_me）与操作日志范围（api_admin.audit_scope）纯逻辑测试。
期望矩阵按计划 §1.3（11-15 二改：租户管理员「用户与权限」可写；运维员 / 巡查员可看操作日志）独立抄写，逐格比对。
库里的端到端结果见 tests/test_admin_db.py。"""
import os
import unittest
from unittest import mock

from fastapi import HTTPException

from newco import api, authz  # noqa: F401  先导入 api（api_admin 由它挂载，直接先导会循环导入）
from newco import api_admin

ROLES = ("platform_admin", "agent_admin", "tenant_admin", "site_manager", "operator", "viewer")
W, R, N = "rw", "ro", None
EXPECTED = {   # 列顺序同 ROLES
    "overview": (R, R, N, N, N, N),
    "agents":   (W, R, N, N, N, N),
    "projects": (W, W, R, R, R, R),
    "users":    (W, W, W, W, N, N),
    "devices":  (W, W, R, R, R, R),
    "gateways": (W, W, R, R, R, R),   # 二期第 6 段：平台登记 / 生成账号 / 停用；第 11 段：服务商下发（本服务商项目）
    "audit":    (R, R, R, R, R, R),
    "licenses": (W, R, R, R, R, R),
    "models":   (W, R, N, N, N, N),
    "models_own": (W, W, N, N, N, N),   # P2-06b：服务商写自己的私有型号（接口里判），开关 AGENT_MODELS 关时 admin_me 不出
    "registry": (W, W, N, N, N, N),
    "alarms":   (W, W, W, W, W, R),   # 二期第 16 段 §6.2：告警中心；巡查员（含 AI 巡检账号）只读
    "maintenance": (W, W, W, W, W, R),   # 维护窗口（时长上限按角色在接口里判）
    "notify_channels": (W, W, W, W, R, N),   # 自动化 A 期 N4：开关 NOTIFY_CHANNELS 关时 admin_me 不出
    "settings": (W, N, N, N, N, N),
    "brand":    (W, W, N, N, N, N),   # P1-17 贴牌：服务商只能写自己的（接口里判），开通 / 关闭只给平台
    "twin_models": (R, N, N, N, N, N),
    "twin_layout": (W, W, R, R, R, R),   # 组态孪生图计划 §2.1 / §2.2（Q2 = B）：平台 + 服务商编辑发布，客户侧只读
    "account":  (W, W, W, W, W, W),
}
KIND = {"platform_admin": "platform", "agent_admin": "agent", "tenant_admin": "tenant",
        "site_manager": "station", "operator": "station", "viewer": "station"}
USER = {"id": 7, "login": "u", "display_name": "U", "tenant_id": "t-demo"}


def row(role, tid="t-demo", st_code=None, ag_id=None, sids=()):
    tid = None if role in ("platform_admin", "agent_admin") else tid
    return (role, role + "-name", tid, "示例集团" if tid else None, None, st_code, st_code, ag_id,
            "示例服务商" if ag_id else None, list(sids))


def principal(role, sids=(1, 2)):
    return authz.from_rows(USER, [row(role, ag_id=3 if role == "agent_admin" else None, sids=sids)])


def status(fn):
    try:
        fn()
    except HTTPException as e:
        return e.status_code
    return 200


class CapsMatrixTest(unittest.TestCase):
    def test_table_matches_plan(self):
        self.assertEqual(set(authz.ADMIN_CAPS), set(EXPECTED))
        for f, row_ in EXPECTED.items():
            self.assertEqual({r: v for r, v in zip(ROLES, row_) if v}, authz.ADMIN_CAPS[f], f)

    def test_every_cell_six_roles(self):
        for f, row_ in EXPECTED.items():
            for role, want in zip(ROLES, row_):
                with self.subTest(feature=f, role=role):
                    P = principal(role)
                    self.assertEqual(P.admin_access(f), want)
                    self.assertEqual(status(lambda: P.require_admin_scope(f)), 200 if want else 403)
                    self.assertEqual(status(lambda: P.require_admin_scope(f, write=True)), 200 if want == W else 403)
                    if want:
                        sc = P.require_admin_scope(f)
                        self.assertEqual(sc.kind, KIND[role])
                        self.assertEqual(sc.station_ids, None if role == "platform_admin" else {1, 2})
                        self.assertEqual(sc.agent_ids, {3} if role == "agent_admin" else set())
                        self.assertEqual(sc.tenant_ids, {"t-demo"} if role == "tenant_admin" else set())

    def test_unknown_feature_and_no_scopes_denied(self):
        self.assertEqual(status(lambda: principal("platform_admin").require_admin_scope("nope")), 403)
        P = authz.from_rows(USER, [])
        for f in EXPECTED:
            self.assertEqual(status(lambda: P.require_admin_scope(f)), 403)
        self.assertEqual({v["access"] for v in P.admin_me()["caps"].values()}, {"none"})

    def test_multi_role_per_feature(self):
        """细则 9：甲站管理员 + 乙站巡查员 → 用户与权限只到甲站，项目 / 设备看甲乙两站。"""
        P = authz.from_rows(USER, [row("site_manager", st_code="a", sids=[1]), row("viewer", st_code="b", sids=[2])])
        self.assertEqual(P.require_admin_scope("users", write=True).station_ids, {1})
        self.assertEqual(P.require_admin_scope("projects").station_ids, {1, 2})
        self.assertEqual(P.require_admin_scope("devices").roles, {"site_manager", "viewer"})
        self.assertFalse(P.require_admin_scope("users").sees_station(2))
        self.assertTrue(principal("platform_admin").require_admin_scope("users").sees_station(99))

    @mock.patch.dict(os.environ, {"AGENT_MODELS": "1", "NOTIFY_CHANNELS": "1"})
    def test_admin_me_six_roles(self):
        for role in ROLES:
            with self.subTest(role=role):
                me = principal(role).admin_me()
                self.assertEqual((me["role"], me["role_name"]), (role, role + "-name"))
                self.assertEqual(me["customer_side"], role in authz.CUSTOMER_ROLES)
                for f, row_ in EXPECTED.items():
                    want = row_[ROLES.index(role)]
                    self.assertEqual(me["caps"][f]["access"], want or "none", f)
                    scope = "self" if f == "account" else (KIND[role] if want else None)
                    self.assertEqual(me["caps"][f]["scope"], scope, f)
                self.assertIn("scopes", me)


class AuditScopeTest(unittest.TestCase):
    def test_six_roles(self):
        for role in ROLES:
            with self.subTest(role=role):
                conds, args, strip = api_admin.audit_scope(principal(role), mine=False)
                if role == "platform_admin":
                    self.assertEqual((conds, args, strip), ([], {}, False))
                elif role == "agent_admin":
                    self.assertEqual((args["mine"], strip), ([3], False))
                    self.assertNotIn("cust_like", args)
                else:   # 客户侧四个角色：本范围的站 + 客户可见类，裁字段
                    self.assertEqual(args["cust_sids"], [1, 2])
                    self.assertEqual(args["cust_like"], ["user.%", "grant.%", "alarm.ack%", "alarm.assign%", "alarm.note%",
                                                         "alarm.close%", "maintenance.create%", "maintenance.end%", "license.%"])
                    self.assertNotIn("mine", args)
                    self.assertTrue(strip)
                    self.assertIn("l.station_id = ANY(%(cust_sids)s)", conds[0])

    def test_customer_whitelist_excludes_internal(self):
        like = api_admin._like(api_admin.CUSTOMER_AUDIT_PREFIXES)
        hit = lambda a: any(a.startswith(p[:-1]) for p in like)
        for a in ("alarm.ack", "alarm.assign", "alarm.note", "alarm.close", "maintenance.create", "maintenance.end",
                  "user.create", "grant.revoke", "license.renew"):
            self.assertTrue(hit(a), a)
        for a in ("project.review", "project.submit", "agent.attach_station", "agent.update", "agent.create_user",
                  "auth.login", "auth.login_failed", "alarm.internal_x", "alarm.reopen", "maintenance.purge"):
            self.assertFalse(hit(a), a)

    def test_mine(self):
        for role in ROLES:
            with self.subTest(role=role):
                conds, args, strip = api_admin.audit_scope(principal(role), mine=True)
                self.assertEqual(args["me"], 7)
                self.assertIn("l.actor_id = %(me)s", conds)
                self.assertEqual(strip, role in authz.CUSTOMER_ROLES)
        self.assertEqual(status(lambda: api_admin.audit_scope(authz.from_rows(USER, []), mine=True)), 403)

    def test_customer_view(self):
        it = {"id": 1, "actor_id": 9, "actor_login": "platform-admin", "actor_role": "platform_admin",
              "actor_agent_id": None, "agent_id": 3, "ip": "1.2.3.4", "action": "alarm.ack"}
        out = api_admin.customer_view(dict(it))
        self.assertEqual((out["actor_login"], out["actor_id"]), ("刻度云平台运维", None))
        for k in ("ip", "agent_id", "actor_agent_id"):
            self.assertNotIn(k, out)
        out = api_admin.customer_view({**it, "actor_role": "site_manager", "actor_login": "lab"})
        self.assertEqual((out["actor_login"], out["actor_id"]), ("lab", 9))


if __name__ == "__main__":
    unittest.main()


class GrantMatrixTest(unittest.TestCase):
    """第 8 段：authz.GRANTABLE / can_grant / can_manage_user（纯逻辑；库测试见 tests/test_admin_db.AccountsDbTest）。"""
    def p(self, stations, scopes, uid=7, login="u", agents=()):
        from newco import authz
        return authz.Principal(user={"id": uid, "login": login, "display_name": "U", "tenant_id": "t-demo"},
                               stations={k: frozenset(v) for k, v in stations.items()},
                               is_platform_admin="platform_admin" in scopes, agent_ids=frozenset(agents),
                               scopes=[{"role": r, "tenant_id": "t-demo"} for r in scopes])

    def test_cells(self):
        sm = self.p({1: {"site_manager"}, 2: {"viewer"}}, ["site_manager", "viewer"])
        self.assertTrue(sm.can_grant("operator", 1) and sm.can_grant("viewer", 1))
        self.assertFalse(sm.can_grant("site_manager", 1))       # 管理员授管理员
        self.assertFalse(sm.can_grant("operator", 2))           # 别的项目（只是巡查员）
        self.assertFalse(sm.can_grant("tenant_admin", 1) or sm.can_grant("agent_admin", None))
        ta = self.p({1: {"tenant_admin"}, 3: {"tenant_admin"}}, ["tenant_admin"])
        self.assertTrue(all(ta.can_grant(r, 3) for r in ("site_manager", "operator", "viewer")))
        self.assertFalse(ta.can_grant("tenant_admin", 3) or ta.can_grant("site_manager", 9))
        ag = self.p({5: {"agent_admin"}}, ["agent_admin"], agents=[1])
        self.assertTrue(ag.can_grant("site_manager", 5))
        self.assertFalse(ag.can_grant("site_manager", 6) or ag.can_grant("agent_admin", None))   # 服务商甲给乙的站
        pa = self.p({1: {"platform_admin"}}, ["platform_admin"])
        self.assertTrue(pa.can_grant("agent_admin", None) and pa.can_grant("viewer", 99))
        self.assertFalse(pa.can_grant("platform_admin", None) or pa.can_grant("tenant_admin", 1))
        for r in ("operator", "viewer"):
            self.assertFalse(self.p({1: {r}}, [r]).can_grant("viewer", 1))
        demo = self.p({1: {"tenant_admin"}}, ["tenant_admin"], login="demo-admin")   # 只读演示账号
        self.assertFalse(demo.can_grant("viewer", 1))
        self.assertIsNone(demo.admin_scope("users", write=True))
        self.assertEqual(demo.admin_access("users"), "ro")

    def test_manage_user(self):
        sm = self.p({1: {"site_manager"}}, ["site_manager"])
        self.assertTrue(sm.can_manage_user(8, [("operator", 1), ("viewer", 1)]))
        self.assertFalse(sm.can_manage_user(8, [("operator", 1), ("viewer", 2)]))   # 别的项目也有授权
        self.assertFalse(sm.can_manage_user(8, [("site_manager", 1)]))
        self.assertFalse(sm.can_manage_user(8, [("operator", None)]))              # 组织 / 租户级授权
        self.assertFalse(sm.can_manage_user(8, []) or sm.can_manage_user(7, [("viewer", 1)]))   # 无授权 / 自己
        pa = self.p({1: {"platform_admin"}}, ["platform_admin"])
        self.assertTrue(pa.can_manage_user(8, [("tenant_admin", None)]))
        self.assertFalse(pa.can_manage_user(8, [("platform_admin", None)]) or pa.can_manage_user(7, []))


class PrivilegedLicenceFieldsTest(unittest.TestCase):
    """关口 D（Codex 高）：许可备注 / 历史 / 服务商内部字段按站判，混合角色的乙站按客户口径。"""

    def sc(self, kind, agent_ids=()):
        return authz.AdminScope("licenses", "ro", kind, None if kind == "platform" else frozenset({1, 2}),
                                frozenset(agent_ids), frozenset(), frozenset())

    def test_per_station(self):
        self.assertTrue(api_admin._privileged(self.sc("platform"), None))
        self.assertTrue(api_admin._privileged(self.sc("agent", {3}), 3))
        self.assertFalse(api_admin._privileged(self.sc("agent", {3}), 4))     # 甲站服务商管理员看乙站（只是巡查员）
        self.assertFalse(api_admin._privileged(self.sc("agent", {3}), None))
        for k in ("tenant", "station"):
            self.assertFalse(api_admin._privileged(self.sc(k, {3}), 3))
