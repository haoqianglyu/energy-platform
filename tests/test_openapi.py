"""接口文档守卫（接口文档计划 §5、§8 第 1、2 道；第 1 段验收）。不需要数据库。"""
from __future__ import annotations

import importlib.util
import json
import unittest
from collections import Counter
from pathlib import Path

from fastapi.testclient import TestClient

from newco import apidoc, authz
from newco.api import app

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "docs" / "api" / "openapi.json"
METHODS = {"get", "post", "put", "patch", "delete"}

# 计划 §4.1 的分组表：显示名 → 接口数
EXPECTED_TAG_COUNTS = {
    "认证与会话": 4, "系统": 1, "站点与测点": 5, "总览": 1, "实时与历史": 3, "告警": 4, "数字孪生": 2,
    "AI 巡检与运行记录": 5,
    "本人与能力": 1, "代理商": 9, "账号与授权": 9, "项目报备": 6, "项目": 4, "年费许可": 4, "设备与网关": 3,
    "操作日志": 1,
}

# 必填项豁免清单（§8 第 2 道）：还没写全 §5 八项的接口。只许变短，第 6 段结束时清空。
# 接口补全后必须从这里删掉（否则 test_exemptions_not_stale 报红）。
EXEMPT = frozenset("""
login logout change_password me health stations points series latest point_series overview realtime history
history_points ack_alarm alarms alarm_detail ack_many twin_layout twin_live ai_latest ai_patrols ai_daily ai_feedback
runs admin_me agents_list agent_detail agent_create agent_update agent_disable agent_enable agent_attach agent_detach
agent_user_create users_list user_create grant_create grant_update grant_revoke user_disable user_enable
user_reset_password station_access application_submit applications_list application_detail application_withdraw
application_approve application_reject projects_list project_detail project_change_agent project_retention
licenses_list license_detail license_renew license_end_date devices_list gateways_list model_library audit_list
""".split())


def _load_export():
    spec = importlib.util.spec_from_file_location("export_openapi", ROOT / "scripts" / "export-openapi.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ops(spec):
    return [(path, m, op) for path, item in spec["paths"].items() for m, op in item.items() if m in METHODS]


def _has_example(schema_holder: dict) -> bool:
    return bool(schema_holder.get("example") or schema_holder.get("examples")
                or (schema_holder.get("schema") or {}).get("examples"))


def missing_items(op: dict) -> list[str]:
    """§5 的八项，返回缺的项名。"""
    miss = []
    s = op.get("summary") or ""
    if not s or len(s) > 30 or s.isascii():
        miss.append("摘要")
    if not (op.get("description") or "").strip():
        miss.append("说明")
    if "x-permission" not in op:
        miss.append("权限")
    if any(not p.get("description") for p in op.get("parameters", [])):
        miss.append("参数")
    responses = op.get("responses", {})
    ok = next((responses[c] for c in sorted(responses) if c.startswith("2")), None)
    content = (ok or {}).get("content", {}).get("application/json", {})
    if not (content.get("schema") or {}).get("$ref") and not (content.get("schema") or {}).get("properties"):
        miss.append("响应")
    if not _has_example(content):
        miss.append("示例")
    if not any(c[0] in "45" for c in responses if c != "422"):
        miss.append("错误码")
    if "x-rate-limit" not in op:
        miss.append("限流")
    return miss


class OpenAPISnapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.export = _load_export()
        cls.text = cls.export.render("internal")
        cls.spec = json.loads(cls.text)

    def test_snapshot_up_to_date(self):
        self.assertTrue(SNAPSHOT.exists(), "docs/api/openapi.json 不存在，先跑 python scripts/export-openapi.py")
        self.assertEqual(SNAPSHOT.read_text(encoding="utf-8"), self.text,
                         "快照与代码不一致：本地跑 python scripts/export-openapi.py 并提交快照")

    def test_deterministic(self):
        self.assertEqual(self.text, self.export.render("internal"))

    def test_operation_count_and_groups(self):
        ops = _ops(self.spec)
        self.assertEqual(len(ops), 62)
        for path, m, op in ops:
            tags = op.get("tags", [])
            self.assertEqual(len(tags), 1, f"{m.upper()} {path} 必须恰好一个分组：{tags}")
            self.assertIn(tags[0], apidoc.TAGS, f"{m.upper()} {path} 的分组没在 apidoc 登记")
        self.assertEqual(dict(Counter(op["tags"][0] for _, _, op in ops)), EXPECTED_TAG_COUNTS)
        grouped = [t for g in self.spec["x-tagGroups"] for t in g["tags"]]
        self.assertEqual(sorted(grouped), sorted(apidoc.TAGS), "每个分组恰好属于一个大组")

    def test_operation_id_is_function_name_and_unique(self):
        ids = [op["operationId"] for _, _, op in _ops(self.spec)]
        self.assertEqual(len(ids), len(set(ids)))
        names = {r.name for r in app.routes if getattr(r, "include_in_schema", False)}
        self.assertEqual(set(ids), names)

    def test_security_scheme(self):
        self.assertEqual(self.spec["components"]["securitySchemes"]["session"]["in"], "cookie")

    def test_integrator_audience_has_no_internal_ops(self):
        spec = json.loads(self.export.render("integrator"))
        self.assertEqual(spec["paths"], {})
        self.assertEqual([g["name"] for g in spec["x-tagGroups"]], ["开放接口（预留）"])

    def test_required_items(self):
        bad = {op["operationId"]: missing_items(op) for _, _, op in _ops(self.spec)
               if op["operationId"] not in EXEMPT and missing_items(op)}
        self.assertEqual(bad, {}, "以下接口缺 §5 必填项（补全，不要加进豁免清单）")

    def test_exemptions_not_stale(self):
        ids = {op["operationId"]: op for _, _, op in _ops(self.spec)}
        self.assertEqual(EXEMPT - set(ids), set(), "豁免清单里有不存在的接口")
        done = sorted(i for i in EXEMPT if not missing_items(ids[i]))
        self.assertEqual(done, [], "这些接口已写全，从豁免清单删掉")


class BuiltinDocsClosed(unittest.TestCase):
    """FastAPI 自带的文档入口保持关闭（计划 §0 第 3 条）。不触发 lifespan，不连库。"""

    def test_404(self):
        client = TestClient(app)
        for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
            self.assertEqual(client.get(path).status_code, 404, path)


class PermHelper(unittest.TestCase):
    def test_admin_write_follows_caps(self):
        x = apidoc.perm.admin("agents", write=True)["x-permission"]
        self.assertEqual(x["roles"], [r for r, c in authz.ADMIN_CAPS["agents"].items() if c == "rw"])
        self.assertIn("平台管理员", x["text"])
        self.assertIn("只读账号", x["text"])

    def test_admin_read_includes_ro(self):
        x = apidoc.perm.admin("agents")["x-permission"]
        self.assertEqual(set(x["roles"]), set(authz.ADMIN_CAPS["agents"]))

    def test_station_roles(self):
        x = apidoc.perm.station(roles=authz.ACK_ROLES)["x-permission"]
        self.assertNotIn("viewer", x["roles"])

    def test_unknown_rejected(self):
        with self.assertRaises(ValueError):
            apidoc.perm.admin("nope")
        with self.assertRaises(ValueError):
            apidoc.perm.station(roles={"root"})


if __name__ == "__main__":
    unittest.main()
