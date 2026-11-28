// 跨站链接。本地 / 预览从 /admin.html 打开，看板就在同源 /；线上管理子域的 /go/dashboard 由 Caddy 跳到看板域名（不写死域名）
const viaFile = typeof location !== 'undefined' && location.pathname.startsWith('/admin.html')
export const DASHBOARD_URL = import.meta.env.VITE_DASHBOARD_URL || (import.meta.env.DEV || viaFile ? '/' : '/go/dashboard')
/** 看板里的某一页（如 '/library'）：本地同源；线上走 /go/dashboard/<path>，由 Caddy 跳到看板域名的同一路径 */
export const dashboardUrl = (path = '/') => {
  const p = path.startsWith('/') ? path : '/' + path
  if (import.meta.env.VITE_DASHBOARD_URL) return import.meta.env.VITE_DASHBOARD_URL.replace(/\/$/, '') + p
  return import.meta.env.DEV || viaFile ? p : '/go/dashboard' + p
}
/** 看板 → 管理平台的某一页（如 '/alarms/12'）：本地开发是同源 /admin.html#<path>（管理平台本地走 hash 路由）；
 *  线上走看板域名的 /go/admin/<path>，由 Caddy 原样带路径和查询串跳到管理子域（不写死域名）。两站各自登录，没登录先到登录页、登录后回到这里 */
export const adminUrl = (path = '/') => {
  const p = path.startsWith('/') ? path : '/' + path
  return import.meta.env.DEV ? '/admin.html#' + p : '/go/admin' + p
}
