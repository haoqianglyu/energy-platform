// 用户与权限页的纯逻辑（无 DOM，tests/admin-users.test.mjs 覆盖）。规则照计划 §1.3 细则 2 和 authz.GRANTABLE；
// 后端仍是最终裁决（can_grant / can_manage_user），前端只决定显示哪些选项和按钮。
export const PROJECT_ROLES = ['site_manager', 'operator', 'viewer']
const OPS = ['operator', 'viewer']

/** 我在这个站上能授哪些角色。st = /api/stations 的 flat 项（roles = 我在该站持有的角色）。 */
export function grantableRoles(me, st) {
  if (me?.caps?.users?.access !== 'rw') return []
  if (me.caps.users.scope === 'platform') return PROJECT_ROLES
  const r = st?.roles || []
  if (r.includes('agent_admin') || r.includes('tenant_admin')) return PROJECT_ROLES
  if (r.includes('site_manager')) return OPS
  return []
}

/** 建账号 / 追加授权时项目下拉可选的站：只出我能授至少一种角色的站。 */
export const grantStations = (me, stations) => (stations || []).filter((s) => grantableRoles(me, s).length)

/** 一个账号行的「更多」菜单项；空数组 = 不出「更多」按钮（动不了的行）。 */
export function rowActions(me, u, stations) {
  if (me?.caps?.users?.access !== 'rw') return []
  const out = []
  const live = (u.grants || []).filter((g) => g.editable)
  if (u.status === 'active' && grantStations(me, stations).length && u.login !== me.username) out.push({ key: 'grant', label: '追加项目授权', section: 'top' })
  // 授权按站分组：组标题 = 站名 · 角色，组内只放短项；只有账号级的重置密码 / 停用标红
  for (const g of live) {
    const group = `${g.station_name || '整个组织'} · ${g.role_name}`, section = `g${g.id}`
    out.push({ key: 'expiry', grant: g, label: '改到期日', group, section })
    out.push({ key: 'revoke', grant: g, label: '撤销授权', group, section })
  }
  if (u.manageable) {
    out.push({ key: 'reset', label: '重置密码', danger: true, section: 'account' })
    out.push(u.status === 'active' ? { key: 'disable', label: '停用账号', danger: true, section: 'account' } : { key: 'enable', label: '启用账号', section: 'account' })
  }
  if (!live.length && !u.manageable) return []
  return out
}

/** 按角色筛选（'' = 全部）和关键字（姓名 / 登录名 / 项目名）。 */
export function filterUsers(users, role, q) {
  const k = (q || '').trim().toLowerCase()
  return (users || []).filter((u) => (!role || u.grants.some((g) => g.role === role))
    && (!k || [u.display_name, u.login, ...u.grants.map((g) => g.station_name)].some((v) => (v || '').toLowerCase().includes(k))))
}
