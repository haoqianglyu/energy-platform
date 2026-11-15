// 管理平台菜单与权限（纯数据，tests/admin-nav.test.mjs 覆盖）。
// 只有平台管理员、代理商管理员能进；代理商管理员只看「项目 / 用户与权限 / 操作日志」。
// 注意：这里的 agent = 代理商（agent_admin），与 AI 巡检（newco/agent/）无关。
export const ADMIN_ROLES = ['platform_admin', 'agent_admin']
const ALL = ADMIN_ROLES
const PA = ['platform_admin']

export const NAV_GROUPS = [
  { label: '运营', items: [
    { name: 'agents', path: '/agents', title: '代理商', icon: 'building', roles: PA, desc: '管理代理商及其名下项目与账号。' },
    { name: 'projects', path: '/projects', title: '项目', icon: 'folder', roles: ALL, desc: '项目报备、审核与归属。' },
    { name: 'users', path: '/users', title: '用户与权限', icon: 'users', roles: ALL, desc: '账号、角色与可见范围。' },
  ] },
  { label: '设备', items: [
    { name: 'devices', path: '/devices', title: '设备台账', icon: 'drive', roles: PA, desc: '全平台设备台账（一期只读）。' },
    { name: 'gateways', path: '/gateways', title: '网关状态', icon: 'router', roles: PA, desc: '边缘网关在线状态（一期只读）。' },
    { name: 'models', path: '/models', title: '模型库', icon: 'box', roles: PA, desc: '设备型号库一期仍在看板维护。' },
  ] },
  { label: '系统', items: [
    { name: 'logs', path: '/logs', title: '操作日志', icon: 'scroll', roles: ALL, desc: '管理操作审计记录。' },
    { name: 'settings', path: '/settings', title: '平台设置', icon: 'settings', roles: PA, desc: '平台级配置。' },
  ] },
]
export const NAV = NAV_GROUPS.flatMap((g) => g.items)

const roleSet = (u) => new Set(u?.roles || [])
export const isAdmin = (u) => { const r = roleSet(u); return ADMIN_ROLES.some((x) => r.has(x)) }
export const canSee = (item, u) => { const r = roleSet(u); return item.roles.some((x) => r.has(x)) }
export const visibleGroups = (u) => NAV_GROUPS.map((g) => ({ ...g, items: g.items.filter((i) => canSee(i, u)) })).filter((g) => g.items.length)
/** 登录后的落地页：能看到的第一个菜单；没有管理权限 → /forbidden */
export const homePath = (u) => (isAdmin(u) ? visibleGroups(u)[0].items[0].path : '/forbidden')
export const roleLabel = (u) => (roleSet(u).has('platform_admin') ? '平台管理员' : roleSet(u).has('agent_admin') ? '代理商管理员' : '无管理权限')
