// 产品模块（P1-11 / P1-12，规划 3.4 条目 1）：energy 能源管理 / ops 设备运维，记在许可上。
// - 每个项目开通哪些：GET /api/stations 每站的 products（没有许可行的项目后端也按两个都开）。
// - 页面归属：GET /api/stations 的 product_pages（{ 页面名: 模块 }，后端 newco/products.py PAGE_PRODUCT 一处定义）。
//   页面名 = 看板路由名（nav.js 的 name）；不在表里 = 公共页。站点列表还没取到时用下面这份同样的缺省值（测试核对与 mock 一致）。
// - product_enforced：后端开关 PRODUCT_ENFORCE。关 = 只是菜单不显示，知道地址照常能打开；开 = 没开通的页面接口 403 product_not_enabled。
// 这里只放纯函数，不引 store（入口包和管理平台也用）。
export const PRODUCTS = ['energy', 'ops']
export const PRODUCT_NAME = { energy: '能源管理', ops: '设备运维' }
export const PRODUCT_PAGES = { energy_analysis: 'energy', realtime: 'ops', report: 'ops' }
export const NOT_ENABLED = 'product_not_enabled'

/** 去掉不认识的值、去重、按 energy、ops 排 */
export const normProducts = (v) => PRODUCTS.filter((p) => (v || []).includes(p))
/** 站点列表里某站开通的模块；找不到站 / 没给 = 两个都开（同后端 products.effective） */
export function stationProducts(list, id) {
  const ps = normProducts(list?.stations?.find((s) => s.id === id)?.products)
  return ps.length ? ps : [...PRODUCTS]
}
export const pagesOf = (list) => list?.product_pages || PRODUCT_PAGES
/** 页面所需模块；null = 公共页 */
export const needOf = (page, pages = PRODUCT_PAGES) => pages?.[page] || null
export const productsText = (ps) => (ps?.length ? normProducts(ps).map((p) => PRODUCT_NAME[p]).join('、') : '—')
export const notEnabledText = (p) => `该项目未开通${PRODUCT_NAME[p] || ''}模块`
