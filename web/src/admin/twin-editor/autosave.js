// 孪生图编辑器 E3b：自动保存的节奏和本地副本（编辑器设计 §3.4）。
// - 最后一次改动后 30 秒存（存得太勤会刷满操作日志）；没存上（断网、5xx）自动重试 3 次，间隔 2、5、15 秒；冲突时停（等人在冲突窗里选）。
// - 同一时间只发一个保存请求、期间的改动排在下一次：由 saver.js 管，这里只决定什么时候调 save()。
// - 本地副本：没保存的改动按项目 + 账号写一份到浏览器（崩了、登录过期、误关页面，再进来时问要不要恢复）。
export const DELAY = 30000, RETRY = [2000, 5000, 15000]

/** 值得自动重试的失败：断网 / 超时（没有状态码）、408、429、5xx。401 / 403 / 413 / 422 重试也没用 */
export const retryable = (e) => !e?.status || e.status === 408 || e.status === 429 || e.status >= 500
/** 429 / 503 带的 Retry-After（秒数或 HTTP 日期）换成毫秒，最多等 60 秒；没有、看不懂就是 null（按 2、5、15 秒） */
export const MAX_WAIT = 60000
export function retryAfterMs(e, now = Date.now()) {
  const v = String(e?.retryAfter ?? '').trim()
  if (![429, 503].includes(e?.status) || !v) return null
  const ms = /^\d+$/.test(v) ? Number(v) * 1000 : Date.parse(v) - now
  return Number.isFinite(ms) ? Math.min(Math.max(ms, 0), MAX_WAIT) : null
}

/** save() → 'ok' | 'same' | 'queued' | 'error' | 'conflict'。重试不挂在这里的计时器上，由每次 save() 的结果调 failed() / ok()：
 *  手动保存失败、排在在途那次后面的保存失败，也一样进重试 */
export function makeAutosave(save, delay = DELAY) {
  let t = 0, n = 0
  const stop = () => { clearTimeout(t); t = 0 }
  const arm = (ms) => { stop(); t = setTimeout(fire, ms) }
  async function fire() { stop(); return save() }
  return {
    /** 有新改动：从头计 30 秒（delay；重试中也重来：新改动跟着下一次一起存），重试次数清零 */
    touch() { n = 0; arm(delay) },
    /** 马上存（切走标签页时） */
    now: fire,
    /** 这次没存上：还有重试次数就排一次（2、5、15 秒；服务端说了要等多久（wait）就至少等那么久），用完就停，等人点「重试」或者再改 */
    failed(wait = null) { if (n < RETRY.length) { const d = RETRY[n++]; arm(wait == null ? d : Math.max(d, wait)) } else stop() },
    /** 存上了 / 人点了保存：重试次数清零 */
    reset() { n = 0 },
    stop,
    pending: () => !!t,
  }
}

// 账号用登录名：users.login 全库唯一（deploy/db/init/10-schema.sql）；还没拿到账号（user 为空）时不读不写，不落到共用的键上
const KEY = (sid, user) => `newco.twinEditor.local.${sid}.${user}`
const ls = (f) => { try { return f(globalThis.localStorage) } catch { return null } }   // 存不了（隐私模式、满了）就不存，不影响编辑
/** 本地副本：{ overlay, rev（改的时候基于的 draft_rev）, count（几处改动）, at } */
export const local = {
  read: (sid, user) => user && ls((s) => { const v = JSON.parse(s.getItem(KEY(sid, user)) || 'null'); return v?.overlay ? v : null }),
  write: (sid, user, v) => user && ls((s) => s.setItem(KEY(sid, user), JSON.stringify({ ...v, at: new Date().toISOString() }))),
  clear: (sid, user) => user && ls((s) => s.removeItem(KEY(sid, user))),
}
