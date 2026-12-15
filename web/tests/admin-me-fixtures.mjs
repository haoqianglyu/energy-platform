// 六个角色的 GET /api/admin/me 样例（模拟数据），能力表照 newco/authz.py ADMIN_CAPS（计划 §1.3，11-15 二改）。
// tests/admin-nav.test.mjs 和截图脚本共用。
const RO = 'ro', RW = 'rw', NO = 'none'
const KIND = { platform_admin: 'platform', agent_admin: 'agent', tenant_admin: 'tenant' }
// 功能顺序：agents projects users devices gateways audit licenses models settings account overview twin_models registry alarms maintenance brand twin_layout
const MATRIX = {
  platform_admin: [RW, RW, RW, RO, RO, RO, RW, RW, RW, RW, RO, RO, RW, RW, RW, RW, RW],
  agent_admin:    [RO, RW, RW, RW, RO, RO, RO, RO, NO, RW, RO, NO, RW, RW, RW, RW, RW],
  tenant_admin:   [NO, RO, RW, RO, RO, RO, RO, NO, NO, RW, NO, NO, NO, RW, RW, NO, RO],
  site_manager:   [NO, RO, RW, RO, RO, RO, RO, NO, NO, RW, NO, NO, NO, RW, RW, NO, RO],
  operator:       [NO, RO, NO, RO, RO, RO, RO, NO, NO, RW, NO, NO, NO, RW, RW, NO, RO],
  viewer:         [NO, RO, NO, RO, RO, RO, RO, NO, NO, RW, NO, NO, NO, RO, RO, NO, RO],   // 告警中心 / 维护窗口：巡查员只读（authz.py ADMIN_CAPS，二期第 16 段）
}
const FEATURES = ['agents', 'projects', 'users', 'devices', 'gateways', 'audit', 'licenses', 'models', 'settings', 'account', 'overview', 'twin_models', 'registry', 'alarms', 'maintenance', 'brand', 'twin_layout']
const NAMES = { platform_admin: '平台管理员', agent_admin: '服务商管理员', tenant_admin: '租户管理员', site_manager: '管理员', operator: '运维员', viewer: '巡查员' }
const SCOPES = {
  platform_admin: [{ kind: 'platform', tenant_id: null, label: '全部（整个平台）' }],
  agent_admin: [{ kind: 'agent', tenant_id: null, label: '服务商「示例服务商（无锡）」名下全部站点', agent: { id: 2, name: '示例服务商（无锡）' } }],
  tenant_admin: [{ kind: 'tenant', tenant_id: 'demo', label: '刻度云演示（整个租户）' }],
  site_manager: [{ kind: 'station', tenant_id: 'lab', station: 'st-lab-01', label: '刻度云实验室 / 实验台空压站' }],
  operator: [{ kind: 'station', tenant_id: 'lab', station: 'st-lab-01', label: '刻度云实验室 / 实验台空压站' },
    { kind: 'station', tenant_id: 'lab', station: 'lab-chiller', label: '刻度云实验室 / 实验台冷站' }],
  viewer: [{ kind: 'station', tenant_id: 'lab', station: 'st-lab-01', label: '刻度云实验室 / 实验台空压站' }],
}
const LOGIN = { platform_admin: 'admin', agent_admin: 'agent_demo', tenant_admin: 'demo-admin', site_manager: 'lab', operator: 'east', viewer: 'viewer' }

export const ROLES = Object.keys(MATRIX)
export function fixtureMe(role) {
  const caps = Object.fromEntries(FEATURES.map((f, i) => {
    const access = MATRIX[role][i]
    return [f, { access, scope: access === NO ? null : f === 'account' ? 'self' : KIND[role] || 'station' }]
  }))
  if (role === 'platform_admin' || role === 'agent_admin') caps.models_own = { access: RW, scope: KIND[role] }   // P2-06b：后端只在 AGENT_MODELS 开时给；前端先看 features.agent_models
  return {
    username: LOGIN[role], display_name: `${NAMES[role]}（模拟）`, tenant_id: SCOPES[role][0].tenant_id,
    roles: [role], role, role_name: NAMES[role], customer_side: !KIND[role] || role === 'tenant_admin',
    scopes: SCOPES[role].map((s) => ({ role, role_name: NAMES[role], org_unit: null, station: null, ...s })), caps,
  }
}
