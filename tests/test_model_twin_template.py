"""型号的 3D 图元模板改下拉（P1-05）：模板清单接口 + 保存时校验。不连数据库（库层流程见 test_registry.py 的库测试）。"""
import re
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from newco import api, auth, authz, twin_site
from newco import api_admin_models as M

USER = {"id": 7, "login": "t-user", "display_name": "", "tenant_id": None}
OLD = {"id": 3, "category_code": "power_meter", "category_name": "电表", "brand_id": 1, "brand_name": "x", "model_no": "M-1",
       "name": "", "rated": {}, "status": "draft", "verify": "manual", "twin_template": "legacy.gone", "note": "",
       "latest_version": None, "profile_count": 0, "variant_count": 0}
NEW = {"category_code": "power_meter", "brand_id": 1, "model_no": "M-2"}


def principal(role: str | None) -> authz.Principal:
    scopes = [{"role": role, "tenant_id": None}] if role else []
    return authz.Principal(user=USER, stations={}, is_platform_admin=role == "platform_admin", agent_ids=frozenset(), scopes=scopes)


class TwinTemplateApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(api.app)

    def call(self, role, method, path, **kw):
        self.pool = mock.MagicMock()
        with mock.patch.object(api, "_session_user", return_value=USER), mock.patch.object(api, "pool", self.pool), \
             mock.patch.object(authz, "load", return_value=principal(role)), \
             mock.patch.object(M, "_model", return_value=dict(OLD)), \
             mock.patch.object(M, "_clash", return_value=None), mock.patch.object(M, "_refs_allowed"), \
             mock.patch.object(M.registry, "spec_no_taken", return_value=None):   # 规格型号查重（P2-01b）：假连接上查不出东西
            self.client.cookies.clear()
            return self.client.request(method, path, cookies={auth.COOKIE: "x"}, **kw)

    def sql(self, word: str) -> list:
        """连接上执行过的、含 word 的 SQL 调用。"""
        conn = self.pool.connection.return_value.__enter__.return_value
        return [c for c in conn.execute.call_args_list if word in c.args[0]]

    def test_list_order_and_fields(self):
        r = self.call("platform_admin", "GET", "/api/admin/models/twin-templates")
        self.assertEqual(r.status_code, 200)
        items = r.json()["items"]
        raw = twin_site.load_templates()
        self.assertEqual([t["name"] for t in items], list(raw))   # yaml 顺序
        self.assertEqual(items[0], {"name": "compressor.oilfree", "label": raw["compressor.oilfree"]["label"], "type": "compressor"})
        self.assertTrue(all(set(t) == {"name", "label", "type"} for t in items))   # 不带测点 / 3D 参数

    def test_list_permission_models_write(self):
        # 最小权限：只有能新建 / 编辑型号的人（型号库写）用得到；服务商管理员只读 → 403
        for role in authz.ROLE_ORDER:
            with self.subTest(role=role):
                want = 200 if authz.ADMIN_CAPS["models"].get(role) == "rw" else 403
                self.assertEqual(self.call(role, "GET", "/api/admin/models/twin-templates").status_code, want)
        self.assertEqual(self.call("agent_admin", "GET", "/api/admin/models/twin-templates").status_code, 403)
        self.assertEqual(self.call(None, "GET", "/api/admin/models/twin-templates").status_code, 403)

    def test_create_unknown_400(self):
        r = self.call("platform_admin", "POST", "/api/admin/models", json={**NEW, "twin_template": "no.such"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("不在模板清单", r.json()["detail"])
        self.assertEqual(self.sql("INSERT INTO device_model"), [])

    def test_create_known_and_empty_pass(self):
        for value, stored in (("panel.distribution", "panel.distribution"), ("", None), (None, None)):
            with self.subTest(value=value):
                r = self.call("platform_admin", "POST", "/api/admin/models", json={**NEW, "twin_template": value})
                self.assertEqual(r.status_code, 201, r.text)
                (ins,) = self.sql("INSERT INTO device_model")
                self.assertEqual(ins.args[1]["twin_template"], stored)

    def test_patch_unknown_400_known_and_clear_pass(self):
        r = self.call("platform_admin", "PATCH", "/api/admin/models/3", json={"twin_template": "no.such"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.sql("UPDATE device_model"), [])
        for value in ("panel.distribution", None, ""):
            with self.subTest(value=value):
                r = self.call("platform_admin", "PATCH", "/api/admin/models/3", json={"twin_template": value})
                self.assertEqual(r.status_code, 200, r.text)
                (upd,) = self.sql("UPDATE device_model")
                self.assertEqual(upd.args[1]["twin_template"], value or None)

    def test_patch_keeps_legacy_value(self):
        # 库里已有清单外的旧值：不改它（原样带回或不传）就不因它失败；改别的字段照常保存
        r = self.call("platform_admin", "PATCH", "/api/admin/models/3", json={"twin_template": "legacy.gone", "note": "改备注"})
        self.assertEqual(r.status_code, 200, r.text)
        (upd,) = self.sql("UPDATE device_model")
        self.assertNotIn("twin_template", upd.args[0])
        self.assertEqual(self.call("platform_admin", "PATCH", "/api/admin/models/3", json={"note": "x"}).status_code, 200)


class MockTwinListInSync(unittest.TestCase):
    def test_mock_list_equals_templates_yaml(self):
        # 前端假数据（web/src/api/mockModels.js 的 TWIN）必须和 templates.yaml 一致：同名字 / 中文名 / 类型、同顺序
        src = (Path(__file__).resolve().parent.parent / "web/src/api/mockModels.js").read_text(encoding="utf-8")
        block = src[src.index("const TWIN = ["):src.index("].map(([name, type, label])")]
        mock_items = [{"name": n, "type": t, "label": lb} for n, t, lb in re.findall(r"\['([^']+)', '([^']*)', '([^']*)'\]", block)]
        want = [{"name": k, "type": v.get("type") or "", "label": v.get("label") or k} for k, v in twin_site.load_templates().items()]
        self.assertEqual(mock_items, want)


if __name__ == "__main__":
    unittest.main()
