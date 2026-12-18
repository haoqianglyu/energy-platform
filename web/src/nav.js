// planned：规划中页面（节能对比；11-12 用户决定保留在菜单里给老板看规划，顶部导航不再带「规划」小标（省空间，11-16）；手机「更多」里文案仍带（规划））
// 诊断报告 11-14 起 = AI 日报（站点未启用 AI 时页面内仍显示规划页）
// 分组和所需模块（P1-12，规划 3.4 条目 1）：不在这里写死，按 /api/stations 的 product_pages（键 = 这里的 name）算：
//   不在归属表里 = 公共；在表里 = 所属模块的组（能源管理 / 设备运维），项目没开通就不显示。只给平台管理员的工具（roles）排在最后。页头只用竖线分组、不写组名（12-11）。
// tab：手机底栏的候选顺序（取前 4 个能看到的，其余进「更多」）
// feature：页面还跟后端功能开关（用能分析 = ENERGY_CONFIG，/api/stations 的 energy_config；缺字段按关）
import { PRODUCTS, PRODUCT_NAME, PRODUCT_PAGES, needOf } from './products.js'

export const NAV = [
  { path: '/', name: 'overview', title: '总览', short: '总览', tab: 1 },
  // 能源全景（3D 厂区 + 实时统计）：只在有 3D 厂区的项目下出（store.features.pano，见 pano/sites.js）
  { path: '/pano', name: 'pano', title: '全景', short: '全景', feature: 'pano' },
  { path: '/history', name: 'history', title: '历史曲线', short: '历史', tab: 3 },
  { path: '/alarms', name: 'alarms', title: '告警', short: '告警', tab: 4 },
  { path: '/savings', name: 'savings', title: '节能对比', short: '对比', planned: true },
  { path: '/realtime', name: 'realtime', title: '实时监控', short: '监控', tab: 2 },
  { path: '/report', name: 'report', title: '诊断报告', short: '报告' },
  { path: '/energy', name: 'energy_analysis', title: '用能分析', short: '用能', feature: 'energy' },
  // 只给平台管理员：菜单不显示、路由守卫拦截；数据接口后端再校验一次（/api/admin/model-library → 403）
  { path: '/library', name: 'library', title: '3D 图元库', short: '3D 图元库', roles: ['platform_admin'] },
]
// 组顺序；title = 组名（页头不显示，组之间只画竖线，12-11）
export const GROUPS = [{ key: 'common', title: null }, ...PRODUCTS.map((p) => ({ key: p, title: PRODUCT_NAME[p] })), { key: 'tools', title: null }]

/** 当前用户能看到的菜单项（只看角色） */
export const canSee = (n, user) => !n.roles || !!user?.roles?.some((r) => n.roles.includes(r))
export const groupOf = (n, pages = PRODUCT_PAGES) => (n.roles ? 'tools' : needOf(n.name, pages) || 'common')
/** 项目开通的模块里有这一页所需的（公共页总是有） */
export const productOk = (n, products = PRODUCTS, pages = PRODUCT_PAGES) => { const need = needOf(n.name, pages); return !need || products.includes(need) }
/** 后端功能开关开着（features = { energy: true }；关 / 缺字段 = 不出） */
export const featureOk = (n, features) => !n.feature || features?.[n.feature] === true

/** 分组菜单：[{ key, title, items }]，没有可见项的组不出 */
export function navGroups(user, products = PRODUCTS, pages = PRODUCT_PAGES, features = {}) {
  const items = NAV.filter((n) => canSee(n, user) && productOk(n, products, pages) && featureOk(n, features))
  return GROUPS.map((g) => ({ ...g, items: items.filter((n) => groupOf(n, pages) === g.key) })).filter((g) => g.items.length)
}
export const navFor = (user, products, pages, features) => navGroups(user, products, pages, features).flatMap((g) => g.items)

/** 手机底栏：main = 带 tab 的前 4 个（按 tab 排），more = 其余（规划中的排最后；平台工具不进底栏） */
export function tabsFor(user, products, pages, features) {
  const all = navFor(user, products, pages, features).filter((n) => !n.roles)
  const main = all.filter((n) => n.tab).sort((a, b) => a.tab - b.tab).slice(0, 4)
  return { main, more: all.filter((n) => !main.includes(n)).sort((a, b) => !!a.planned - !!b.planned) }   // 规划中的排最后
}
