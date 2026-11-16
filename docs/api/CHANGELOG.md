# 接口变更记录

`docs/api/openapi.json` 快照每次有变化，在这里加一行（接口文档计划 §11.2 第 6 条）。
删接口、删字段、改类型等破坏性变更写在「破坏性变更」小节，并注明谁同意的。

## 2026-11-17 · 列表分页 P2：告警游标分页

- `GET /api/alarms` 改为游标分页（列表分页规范 §3）：新增 `cursor`、`page_size`（默认 20，上限 100）、`with_total`、`anchor`、`sort`（`active` 默认 / `-started_at` / `started_at` / `-severity`）、`q`（标题、对象）。响应新增 `page_size`、`next_cursor`；`total` / `total_capped` 只在 `with_total=1` 时出现。
- 兼容：`limit`（deprecated）：不带 `cursor` / `anchor` 时按旧语义走 offset 分页、保留原条数（≤ 500，不返回 `next_cursor`）；与 `cursor` 同用时作为 `page_size` 别名（超过 100 按 100）；`offset` 继续可用（deprecated，不返回 `next_cursor`）；`since` / `until` 纯数字仍按毫秒，另接受 ISO 8601 / `YYYY-MM-DD`；没带 `cursor` 也没带 `with_total` 的旧式请求照旧返回精确 `total`。
- **不兼容**：`severity` 里不认识的值不再悄悄丢掉，返回 400 `invalid_filter`；不带 `limit` 时默认每页从 200 条变为 20 条。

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
