// 跨站链接。本地 / 预览从 /admin.html 打开，看板就在同源 /；线上管理子域的 /go/dashboard 由 Caddy 跳到看板域名（不写死域名）
const viaFile = typeof location !== 'undefined' && location.pathname.startsWith('/admin.html')
export const DASHBOARD_URL = import.meta.env.VITE_DASHBOARD_URL || (import.meta.env.DEV || viaFile ? '/' : '/go/dashboard')
