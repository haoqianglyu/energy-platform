# 接口变更记录

`docs/api/openapi.json` 快照每次有变化，在这里加一行（接口文档计划 §11.2 第 6 条）。
删接口、删字段、改类型等破坏性变更写在「破坏性变更」小节，并注明谁同意的。

## 未发布

- 新增 4 个接口（管理平台第 17 段）：`GET /api/admin/audit/export`、`GET/PUT /api/admin/settings`、`GET /api/admin/settings/public`；新分组「平台设置」。`GET /api/admin/audit` 新增 `category` / `result` / `actor` 筛选与 `action_name` 字段。八项文档未补，暂入豁免清单。

## 0.1.0

- 2026-11-15 第 1 段：首次导出快照。62 个接口加分组（tags）和 operationId（= 处理函数名）；接口行为无变化。
- 2026-11-15 第 1 段评审修正：登录、健康检查标 `security: []`；阅读指引补上退出登录例外。接口行为无变化。

### 破坏性变更

- 无
