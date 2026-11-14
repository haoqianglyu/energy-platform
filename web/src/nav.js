// planned：规划中页面（节能对比；11-12 用户决定保留在菜单里给老板看规划，菜单项带「规划」小标）
// 诊断报告 11-14 起 = AI 日报（站点未启用 AI 时页面内仍显示规划页）
export const NAV = [
  { path: '/', name: 'overview', title: '总览', short: '总览' },
  { path: '/realtime', name: 'realtime', title: '实时监控', short: '监控' },
  { path: '/history', name: 'history', title: '历史曲线', short: '历史' },
  { path: '/report', name: 'report', title: '诊断报告', short: '报告' },
  { path: '/savings', name: 'savings', title: '节能对比', short: '对比', planned: true },
  { path: '/alarms', name: 'alarms', title: '告警', short: '告警' },
  // 只给平台管理员：菜单不显示、路由守卫拦截；数据接口后端再校验一次（/api/admin/model-library → 403）
  { path: '/library', name: 'library', title: '模型库', short: '模型库', roles: ['platform_admin'] },
  // 代理商管理（刻度云 → 代理商 → 站点）：只给平台管理员；接口 /api/admin/agents 后端再校验
  { path: '/agents', name: 'agents', title: '代理商', short: '代理商', roles: ['platform_admin'] },
]

/** 当前用户能看到的菜单项 */
export const canSee = (n, user) => !n.roles || !!user?.roles?.some((r) => n.roles.includes(r))
export const navFor = (user) => NAV.filter((n) => canSee(n, user))

