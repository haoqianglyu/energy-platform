// 登录状态。会话在 HttpOnly cookie 里（前端读不到），用 GET /api/auth/me 判断是否已登录。
// 本地开发（import.meta.env.DEV）后端不可用时给一个模拟用户，配合 api/client.js 的模拟数据回退；线上没有这条路。
import { ref } from 'vue'

const BASE = import.meta.env.VITE_API_BASE || '/api'
const DEV = import.meta.env.DEV

/** null = 未登录 / 未知；否则 { username, display_name, roles, scopes, mock? } */
export const user = ref(null)
let checked = false, checkedAt = 0
let onUnauthorized = () => {}

/** main.js 注入：收到 401 时怎么跳登录页（避免 auth ↔ router 循环引用） */
export function setUnauthorizedHandler(fn) { onUnauthorized = fn }

/** 任何接口返回 401 时调用：清掉本地用户，跳登录页 */
export function notifyUnauthorized() {
  user.value = null
  onUnauthorized()
}

async function post(path, body) {
  return fetch(BASE + path, {
    method: 'POST', credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: body == null ? undefined : JSON.stringify(body),
  })
}

/** 确认登录状态（路由守卫用）。返回 user 或 null */
export async function ensureUser() {
  if (user.value) return user.value
  // 刚确认过未登录（如 / → 重定向到 /login 的第二次守卫）：2 s 内不重复请求，高延迟线路上省一个往返
  if (checked && Date.now() - checkedAt < 2000) return null
  try {
    // index.html 在下载 JS 的同时已经发出了 /auth/me（window.__me），首次直接用它的结果，省一个往返
    const early = !checked && BASE === '/api' ? window.__me : null
    window.__me = null
    const res = (early && (await early)) || await fetch(BASE + '/auth/me', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
    if (res.ok && (res.headers.get('content-type') || '').includes('json')) user.value = await res.json()
    else if (res.status !== 401 && DEV) user.value = devUser()
    else user.value = null
  } catch {
    user.value = DEV ? devUser() : null
  }
  checked = true
  checkedAt = Date.now()
  return user.value
}

const devUser = () => ({ username: 'dev', display_name: '本地开发（模拟数据）', roles: ['platform_admin'], scopes: [], mock: true })

/** 登录。remember = 勾了「记住我 / 在此设备上保持登录」：这台设备 30 天免登录，不勾 12 小时（时长以后端为准）。
 *  成功返回 null，失败返回给用户看的错误文字 */
export async function login(username, password, remember = false) {
  let res
  try {
    res = await post('/auth/login', { username, password, remember: !!remember })
  } catch {
    return '无法连接服务器，请稍后再试'
  }
  if (res.ok) { user.value = await res.json(); checked = true; return null }
  if (res.status === 401) return '用户名或密码错误'
  if (res.status === 429) {
    const s = Number(res.headers.get('Retry-After')) || 300
    return `失败次数过多，请 ${Math.ceil(s / 60)} 分钟后再试`
  }
  if (res.status === 422) return '请输入用户名和密码'
  return `登录失败（HTTP ${res.status}）`
}

export async function logout() {
  try { await post('/auth/logout') } catch { /* 无论如何都清本地状态 */ }
  user.value = null
}
