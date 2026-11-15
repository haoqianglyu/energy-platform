// 登录页的两件本地小事（会话本身仍是后端的 HttpOnly cookie，这里不碰它）：
// 1. 「登录已过期」：登录成功时记一笔，之后访问任何页面发现未登录，就说明会话过期了（而不是从没登录过）。
//    回到登录页时清掉这笔，所以主动退出不会被当成过期。
// 2. 「在此设备上保持登录」默认不勾：不勾时只在本次浏览器会话内有效，关掉浏览器再打开会先退出一次。
const KEEP = 'newco.admin.keep', ALIVE = 'newco.admin.alive'
const get = (s, k) => { try { return s.getItem(k) } catch { return null } }
const set = (s, k, v) => { try { v == null ? s.removeItem(k) : s.setItem(k, v) } catch { /* 隐私模式 */ } }

export function markLogin(keep) { set(localStorage, KEEP, keep ? '1' : '0'); set(sessionStorage, ALIVE, '1') }
export function clearMark() { set(localStorage, KEEP, null); set(sessionStorage, ALIVE, null) }
/** 本机登录过、还没回到登录页 → 现在未登录就是过期 */
export const hadSession = () => get(localStorage, KEEP) != null
/** 上次没勾「保持登录」，而且这是新开的浏览器会话 */
export const shouldDropOnClose = () => get(localStorage, KEEP) === '0' && !get(sessionStorage, ALIVE)
