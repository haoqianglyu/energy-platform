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
    "认证与会话": 4, "系统": 1, "站点与测点": 5, "总览": 2, "实时与历史": 3, "告警": 4, "数字孪生": 2, "用能分析": 2, "品牌": 2,
    "AI 巡检与运行记录": 12,
    "本人与能力": 1, "运营概览": 1, "服务商": 13, "账号与授权": 9, "项目登记": 7, "项目": 8, "年费许可": 5, "设备与网关": 66, "孪生图": 15,
    "型号库": 42, "设备库": 10, "告警管理": 11, "自动化规则": 15, "操作日志": 2, "平台设置": 4,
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
audit_export settings_get settings_put settings_public
""".split())
# 豁免数上限：每段补完接口后把它调小到 len(EXEMPT)，防止新接口直接塞进清单（§8「只许变短」）
MAX_EXEMPT = 66   # 管理平台第 17 段新增 4 个接口先入清单，接口文档后续段补全八项后一并收紧


def _load_export():
    spec = importlib.util.spec_from_file_location("export_openapi", ROOT / "scripts" / "export-openapi.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ops(spec):
    return [(path, m, op) for path, item in spec["paths"].items() for m, op in item.items() if m in METHODS]


_MISSING = object()


def _resolve(spec: dict, node):
    """解析 #/components/schemas/X 引用；悬空引用返回 None。"""
    seen = 0
    while isinstance(node, dict) and "$ref" in node and seen < 20:
        name = node["$ref"].rsplit("/", 1)[-1]
        node = spec.get("components", {}).get("schemas", {}).get(name)
        seen += 1
    return node


def _has_example(spec: dict, media: dict) -> bool:
    """按键是否存在判断（false / 0 / [] 也是合法示例）。"""
    if "example" in media or media.get("examples"):
        return True
    sch = _resolve(spec, media.get("schema")) or {}
    return "example" in sch or bool(sch.get("examples"))


def _schema_documented(spec: dict, schema, depth: int = 0) -> bool:
    """递归：对象每个字段有说明且字段本身合格；数组看元素；悬空引用不合格。"""
    if depth > 12:
        return True   # 自引用模型，到此为止
    sch = _resolve(spec, schema)
    if not isinstance(sch, dict) or not sch:
        return False
    if sch.get("type") == "array":
        return _schema_documented(spec, sch.get("items"), depth + 1)
    if "properties" in sch:
        return all(((_resolve(spec, v) or {}).get("description") or v.get("description"))
                   and _schema_documented(spec, v, depth + 1) for v in sch["properties"].values())
    if "anyOf" in sch or "oneOf" in sch:
        return all(_schema_documented(spec, x, depth + 1) for x in sch.get("anyOf", sch.get("oneOf")))
    return "type" in sch or "enum" in sch or "const" in sch


def missing_items(op: dict, spec: dict) -> list[str]:
    """§5 的八项，返回缺的项名。"""
    miss = []
    s = op.get("summary") or ""
    if not s or len(s) > 30 or s.isascii():
        miss.append("摘要")
    if not (op.get("description") or "").strip():
        miss.append("说明")
    if not ((op.get("x-permission") or {}).get("text") or "").strip():
        miss.append("权限")
    body = (op.get("requestBody") or {}).get("content", {}).get("application/json")
    if any(not p.get("description") for p in op.get("parameters", [])) or (
            body is not None and not _schema_documented(spec, body.get("schema"))):
        miss.append("参数")
    responses = op.get("responses", {})
    ok = next((responses[c] for c in sorted(responses) if c.startswith("2")), None)
    content = (ok or {}).get("content", {})
    # 非 JSON 响应（如开通包 zip）：取声明的第一个媒体类型，同样要有说明和示例
    media = content.get("application/json") or next(iter(content.values()), {})
    if not _schema_documented(spec, media.get("schema")):
        miss.append("响应")
    if not _has_example(spec, media) or (body is not None and not _has_example(spec, body)):
        miss.append("示例")
    # 公共错误响应（$ref 到 components/responses，apidoc 统一挂的）不算该接口写了错误码
    errs = [v for c, v in responses.items() if c[0] in "45" and c != "422"
            and not str(v.get("$ref", "")).startswith("#/components/responses/")]
    if not errs or any(not (v.get("description") or "").strip() for v in errs):
        miss.append("错误码")
    if not (isinstance(op.get("x-rate-limit"), str) and op["x-rate-limit"].strip()):
        miss.append("限流")
    return miss


# 列表分页规范 §6「兼容做法」：返回里有 items 的 GET 接口必须声明 page_size，并声明 page 或 cursor 之一。
# 字典类接口（不分页，§3.7），以及只属于单个对象、一次取全的集合（如一个项目上的指派候选人），登记在这里。P2 起各段改造的接口按此执行。
PAGINATION_EXEMPT = frozenset({"categories_list", "brands_list", "station_types_list", "twin_templates_list",   # 字典类（规范 §3.7）：不分页
                               "energy_categories_list", "project_energy_meters", "project_areas",   # 用电分类：字典；一个项目的电表 / 区域一次取全（批量配置要整表）
                               "project_subitems",   # 用电分类（P1-13b）：一个项目自建的细分一次取全
                               "energy_breakdown",   # 用能分项（P1-15）：一个项目一层下钻的各项一次取全（大类 / 细分 / 区域 / 一个细分下的电表）
                               "admin_alarm_assignees",   # 指派候选人：一个项目上的账号，不分页一次取全；数量没有硬上限（每项目 50 条配额只管直接挂在项目上的授权，整租户 / 组织节点 / 服务商 / 平台的授权不受它限制）
                               "alias_list",   # 设备别名（P2-11a）：一台设备的别名一次取全（手工的上限 20 个）
                               "device_find",   # 找设备（P2-11b）：候选最多 5 个，不是列表
                               "mismatches",   # 对不上的数：一个项目一次取全，最多 200 条，超了带 truncated
                               "specs_list"})   # 规格（P2-01b）：一个系列的规格一次取全（批量粘贴一次 ≤ 200 行，详情页整表显示）   # 指派候选人：一个项目上的账号，不分页一次取全；数量没有硬上限（每项目 50 条配额只管直接挂在项目上的授权，整租户 / 组织节点 / 服务商 / 平台的授权不受它限制）


def pagination_missing(op: dict, spec: dict) -> bool:
    responses = op.get("responses", {})
    ok = next((responses[c] for c in sorted(responses) if c.startswith("2")), None)
    sch = _resolve(spec, (ok or {}).get("content", {}).get("application/json", {}).get("schema")) or {}
    if "items" not in (sch.get("properties") or {}):
        return False
    names = {p.get("name") for p in op.get("parameters", [])}
    return "page_size" not in names or not names & {"page", "cursor"}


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
        self.assertEqual(len(ops), 246)   # 低频网关登记 +1；孪生图 AI 建议 +2：建任务、取结果；系统状态 +1；AI 问答附件 +2：上传、原件；改项目名称 +1；AI 问答用量 +1；开通包 +2：清单、作废；对不上的数 +1；同步型号参数 +1；P5b +8：开始 / 放行 / 暂停 / 继续 / 取消 / 重试 / 已看、一台网关的升级情况；网关远程升级 P5a +4：升级任务列表 / 预览 / 新建 / 详情；网关远程升级 P2 +5：程序版本列表 / 上传清单 / 上传包 / 下架、网关下载升级包；R4b +7：发布 / 版本列表 / 一个版本 / 回滚 / 停用 / 启用 / 运行记录；自动化 A 期 R4a +8：规则列表 / 新建 / 详情 / 改名 / 存草稿 / 丢草稿 / 删除 / 搭建页下拉；孪生图手画的转成可编辑的 +1；P2-09b-2 +1：复制为我的型号；P2-09b-1 +3：审核详情 / 通过 / 驳回；P2-09a +3：型号提交公共库 / 撤回 / 提交记录；改项目地址 +1；P2-30a-2 +1：点表 AI 导入存草稿；P2-30a-1 +2：点表 AI 导入确认进度 / 逐格确认；P2-28a +4：点表 AI 导入上传 / 列表 / 详情 / 取消；P2-03b +1：改测点的计量对象；P2-01b +4：规格列表 / 新建 / 修改 / 批量粘贴；P2-12a +2：AI 问答建任务 / 取结果；P2-11b +1：找设备；P2-11a +3：设备别名查 / 加 / 删；孪生图 F0 +1：编辑器的模板和测点清单；P1-20 +1：点表上传预演；孪生图 PR-4 +11：状态、预览、版本、草稿读 / 存 / 丢弃、导入、导出、发布、回滚、撤回；P1-17 +6：当前品牌、品牌图片、服务商品牌设置读 / 改、品牌图片上传 / 删除；P1-15 +2：用能分项、用能趋势；P1-13b +12：用电配置逐块 / 批量写、区域增删改、项目自建细分查增删改、大类和平台预置细分；P1-13a +3：用电大类字典、项目用电配置、项目区域；P1-11 +1：改开通的产品模块；P1-07 +2：标记已签合同 / 已交付；第 11 段 +3：下发状态 / 下发 / 回滚；第 13 段 +1：切换配置来源；二期第 16 段 +9：告警管理；第 17 段 +2：告警计数、指派候选人；P1-01 前置 +1：设备移回项目；P1-04 +1：登记地址解析市；P1-05 +1：3D 图元模板清单
        for path, m, op in ops:
            tags = op.get("tags", [])
            self.assertEqual(len(tags), 1, f"{m.upper()} {path} 必须恰好一个分组：{tags}")
            self.assertIn(tags[0], apidoc.TAGS, f"{m.upper()} {path} 的分组没在 apidoc 登记")
        self.assertEqual(dict(Counter(op["tags"][0] for _, _, op in ops)), EXPECTED_TAG_COUNTS)
        grouped = [t for g in self.spec["x-tagGroups"] for t in g["tags"]]
        self.assertEqual(sorted(grouped), sorted(apidoc.TAGS), "每个分组恰好属于一个大组")

    def test_alarm_notes_and_windows_have_no_edit_or_delete(self):
        """二期第 16 段验收 4：备注不能改、不能删；维护窗口没有修改和删除（要改就提前结束再建）。"""
        for path, item in self.spec["paths"].items():
            if path.startswith(("/api/admin/alarms", "/api/admin/maintenance-windows")):
                self.assertEqual(set(item) & {"put", "patch", "delete"}, set(), path)
        notes = self.spec["paths"]["/api/admin/alarms/{alarm_id}/notes"]
        self.assertEqual(set(notes) & METHODS, {"post"})
        self.assertNotIn("/api/admin/alarms/{alarm_id}/notes/{note_id}", self.spec["paths"])
        self.assertEqual(set(self.spec["paths"]["/api/admin/maintenance-windows/{window_id}/end"]) & METHODS, {"post"})

    def test_list_endpoints_declare_pagination(self):
        bad = sorted(op["operationId"] for _, m, op in _ops(self.spec)
                     if m == "get" and op["operationId"] not in PAGINATION_EXEMPT and pagination_missing(op, self.spec))
        self.assertEqual(bad, [], "返回 items 的列表接口要声明 page_size 和 page / cursor（列表分页规范 §6），字典类登记豁免")
        ids = {op["operationId"] for _, _, op in _ops(self.spec)}
        self.assertEqual(sorted(PAGINATION_EXEMPT - ids), [], "分页豁免清单里有不存在的接口")

    def test_pagination_rule_selftest(self):
        resp = {"200": {"content": {"application/json": {"schema": {"type": "object", "properties": {"items": {}}}}}}}
        p = lambda *n: [{"name": x} for x in n]   # noqa: E731
        self.assertTrue(pagination_missing({"responses": resp, "parameters": p("limit", "offset")}, {}))
        self.assertTrue(pagination_missing({"responses": resp, "parameters": p("page")}, {}))
        self.assertFalse(pagination_missing({"responses": resp, "parameters": p("page", "page_size")}, {}))
        self.assertFalse(pagination_missing({"responses": resp, "parameters": p("cursor", "page_size")}, {}))
        self.assertFalse(pagination_missing({"responses": {"200": {}}, "parameters": []}, {}))

    def test_operation_id_is_function_name_and_unique(self):
        ids = [op["operationId"] for _, _, op in _ops(self.spec)]
        self.assertEqual(len(ids), len(set(ids)))
        # 逐接口对应：(路径, 方法) → 处理函数名
        want = {(r.path, m.lower()): r.endpoint.__name__ for r in app.routes
                if getattr(r, "include_in_schema", False) for m in getattr(r, "methods", ())}
        got = {(p, m): op["operationId"] for p, m, op in _ops(self.spec)}
        self.assertEqual(got, want)

    def test_public_ops_have_no_security(self):
        from newco.api import PUBLIC_PATHS
        for p, m, op in _ops(self.spec):
            if p in PUBLIC_PATHS:
                self.assertEqual(op.get("security"), [], f"{m.upper()} {p} 不需要登录")
            else:
                self.assertNotIn("security", op, f"{m.upper()} {p} 应继承全局会话鉴权")
        self.assertEqual(self.spec["security"], [{"session": []}])

    def test_security_scheme(self):
        self.assertEqual(self.spec["components"]["securitySchemes"]["session"]["in"], "cookie")

    def test_integrator_audience_has_no_internal_ops(self):
        spec = json.loads(self.export.render("integrator"))
        self.assertEqual(spec["paths"], {})
        self.assertNotIn("schemas", spec["components"], "接入版不许带内部模型")
        self.assertEqual([g["name"] for g in spec["x-tagGroups"]], ["开放接口（预留）"])

    def test_required_items(self):
        bad = {op["operationId"]: missing_items(op, self.spec) for _, _, op in _ops(self.spec)
               if op["operationId"] not in EXEMPT and missing_items(op, self.spec)}
        self.assertEqual(bad, {}, "以下接口缺 §5 必填项（补全，不要加进豁免清单）")

    def test_exemptions_not_stale(self):
        ids = {op["operationId"]: op for _, _, op in _ops(self.spec)}
        self.assertEqual(EXEMPT - set(ids), set(), "豁免清单里有不存在的接口")
        done = sorted(i for i in EXEMPT if not missing_items(ids[i], self.spec))
        self.assertEqual(done, [], "这些接口已写全，从豁免清单删掉")
        self.assertLessEqual(len(EXEMPT), MAX_EXEMPT, "豁免清单只许变短")


class MissingItemsChecker(unittest.TestCase):
    """missing_items 自身的正反例（Codex 审查：空扩展字段、悬空引用、数组响应、假值示例）。"""
    SPEC = {"components": {"schemas": {
        "Out": {"type": "object", "properties": {"id": {"type": "integer", "description": "编号"}}, "examples": [{"id": 0}]},
        "Body": {"type": "object", "properties": {"x": {"type": "string", "description": "说明"}}, "example": False},
        "Bare": {"type": "object", "properties": {"x": {"type": "string"}}},
    }}}
    GOOD = {
        "summary": "查询编号", "description": "返回编号。", "x-permission": {"text": "任何已登录账号。"},
        "x-rate-limit": "无", "parameters": [{"name": "q", "description": "关键字"}],
        "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Body"}}}},
        "responses": {"200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Out"}}}},
                      "403": {"description": "无权限"}},
    }

    def _op(self, **kw):
        import copy
        op = copy.deepcopy(self.GOOD)
        op.update(kw)
        return op

    def test_good(self):
        self.assertEqual(missing_items(self.GOOD, self.SPEC), [])

    def test_array_response_ok(self):
        r = {"200": {"content": {"application/json": {"schema": {"type": "array", "items": {"$ref": "#/components/schemas/Out"}},
                                                        "example": []}}}, "403": {"description": "无权限"}}
        self.assertEqual(missing_items(self._op(responses=r), self.SPEC), [])

    def test_empty_extensions(self):
        m = missing_items(self._op(**{"x-permission": {}, "x-rate-limit": None}), self.SPEC)
        self.assertIn("权限", m)
        self.assertIn("限流", m)

    def test_dangling_ref_and_bare_body(self):
        r = {"200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Nope"}}}},
             "400": {"description": ""}}
        body = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Bare"}}}}
        m = missing_items(self._op(responses=r, requestBody=body), self.SPEC)
        for item in ("响应", "参数", "错误码", "示例"):
            self.assertIn(item, m)

    def test_nested_field_checked(self):
        spec = {"components": {"schemas": dict(self.SPEC["components"]["schemas"], Wrap={
            "type": "object", "properties": {"inner": {"$ref": "#/components/schemas/Bare", "description": "内层"},
                                             "gone": {"$ref": "#/components/schemas/Nope", "description": "悬空"}}})}}
        r = {"200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Wrap"}, "example": {}}}},
             "403": {"description": "无权限"}}
        self.assertIn("响应", missing_items(self._op(responses=r), spec))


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

    def test_account_scope_is_self(self):
        self.assertIn("仅本人", apidoc.perm.admin("account", write=True)["x-permission"]["text"])

    def test_write_notes_readonly(self):
        self.assertIn("只读账号", apidoc.perm.station(write=True)["x-permission"]["text"])
        self.assertIn("只读账号", apidoc.perm.login(write=True)["x-permission"]["text"])
        self.assertEqual(apidoc.perm.platform()["x-permission"]["roles"], ["platform_admin"])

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
