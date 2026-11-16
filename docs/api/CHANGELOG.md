# 接口变更记录

`docs/api/openapi.json` 快照每次有变化，在这里加一行（接口文档计划 §11.2 第 6 条）。
删接口、删字段、改类型等破坏性变更写在「破坏性变更」小节，并注明谁同意的。

## 未发布

- 2026-11-16 列表分页 P1：阅读指引加「分页约定」一节；错误码表新增 `invalid_sort`、`invalid_filter`、`invalid_cursor`、`invalid_anchor`（400）。只是文档与公共件（`newco/listing.py`），没有接口挂上，接口路径、参数、响应都不变。
- 2026-11-15 第 2 段：所有错误响应加顶层 `code`（`detail` 形状不变）；新增 `ErrorResponse` 模型和公共 401 / 403 / 422 响应（`components/responses`），422 不再引用 `HTTPValidationError`；阅读指引加「错误格式」和由 `newco/errors.py` 生成的错误码表。状态码不变；未捕获异常的 500 响应从纯文本变成同格式的 JSON。
- 2026-11-15 新增 `GET /api/admin/overview`（运营概览，管理平台首页）；新分组「运营概览」；能力表新增 `overview`（平台管理员、代理商管理员只读）。八项文档已写全，不入豁免清单。
- 新增 4 个接口（管理平台第 17 段）：`GET /api/admin/audit/export`、`GET/PUT /api/admin/settings`、`GET /api/admin/settings/public`；新分组「平台设置」。`GET /api/admin/audit` 新增 `category` / `result` / `actor` 筛选与 `action_name` 字段。八项文档未补，暂入豁免清单。

## 0.1.0

- 2026-11-15 第 1 段：首次导出快照。62 个接口加分组（tags）和 operationId（= 处理函数名）；接口行为无变化。
- 2026-11-15 第 1 段评审修正：登录、健康检查标 `security: []`；阅读指引补上退出登录例外。接口行为无变化。

### 破坏性变更

- 无
