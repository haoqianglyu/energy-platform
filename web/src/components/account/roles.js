// 看板「谁能看我的数据」入口给谁：与后端 GET /api/stations/{id}/access 的放行口径一致（站的管理员、服务商管理员、平台管理员）。
// 只是角色代码判断入口显隐，显示名仍取接口 role_name。
export const ACCESS_ROLES = ['site_manager', 'tenant_admin', 'agent_admin', 'platform_admin']
