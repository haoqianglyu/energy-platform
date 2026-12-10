// 画质分档和浏览器环境探测（组态孪生图-3D方案 §2.7）。单独一个文件、不引 three：2D 页面（总览卡片）要用它决定给不给 3D 入口，不能因此把 three 拉进首屏
/**
 * 画质分档（纯函数，§2.7）。env：{ phone, webgl2, memory（navigator.deviceMemory，GB，可能没有）, cores, dpr }
 * → null（不给 3D）| { tier: 'high' | 'low', pixelRatio, shadows, fps（0 = 不限）, labels（标签上限） }
 * 手机：没有 WebGL2、内存 < 4 GB、核数 < 6 不给 3D（浏览器不报内存 / 核数的不算不够）；给的话是低档。
 */
export function qualityOf({ phone = false, webgl2 = true, memory, cores, dpr = 1 } = {}) {
  if (phone && (!webgl2 || (memory != null && memory < 4) || (cores != null && cores < 6))) return null
  return phone
    ? { tier: 'low', pixelRatio: Math.min(dpr, 1.5), shadows: false, fps: 30, labels: 8 }
    : { tier: 'high', pixelRatio: Math.min(dpr, 2), shadows: true, fps: 0, labels: Infinity }
}
let gl2 = null   // 探测一次就够；探测完立刻释放上下文（浏览器对同时存在的 WebGL 上下文有上限）
function hasWebgl2() {
  if (gl2 != null) return gl2
  try { const g = document.createElement('canvas').getContext('webgl2'); gl2 = !!g; g?.getExtension('WEBGL_lose_context')?.loseContext() } catch { gl2 = false }
  return gl2
}
/** 当前浏览器的 env（手机 = 粗指针且窄边 < 760） */
export function envNow() {
  const webgl2 = hasWebgl2()
  const phone = matchMedia('(pointer: coarse)').matches && Math.min(screen.width, screen.height) < 760
  return { phone, webgl2, memory: navigator.deviceMemory, cores: navigator.hardwareConcurrency, dpr: window.devicePixelRatio || 1 }
}
