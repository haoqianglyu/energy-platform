// 管理平台 3D 预览的入口判断（components/TwinView3D.vue）。不引 three：页面只用它决定给不给「3D」按钮，three 等点了才加载。
// 规则和看板总览卡片一样（twin/quality.js §2.7）：没有 WebGL 不给；手机宽度按手机档算（内存 / 核数不够也不给）。
import { envNow, qualityOf } from '@/twin/quality.js'

// 不从 twin/useTwin.js 引 webglAvailable：那个文件带着看板的 store 和接口客户端
function webglAvailable() {
  try { const c = document.createElement('canvas'); return !!(window.WebGLRenderingContext && (c.getContext('webgl2') || c.getContext('webgl'))) } catch { return false }
}
let env
/** 浏览器环境（探测一次）；没有 WebGL 时 null */
export function env3d() {
  if (env === undefined) env = webglAvailable() ? envNow() : null
  return env
}
/** 这台设备给不给 3D 预览入口；phone = 页面是手机宽度 */
export function twin3dOk(phone = false) {
  const e = env3d()
  return !!e && !!qualityOf({ ...e, phone: e.phone || phone })
}
