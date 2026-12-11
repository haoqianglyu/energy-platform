// 孪生图编辑器 E3b：自动保存的节奏和本地副本（编辑器设计 §3.4）。
// - 最后一次改动后 30 秒存（存得太勤会刷满操作日志）；没存上自动重试 3 次，间隔 2、5、15 秒；冲突时停（等人在冲突窗里选）。
// - 同一时间只发一个保存请求、期间的改动排在下一次：由 saver.js 管，这里只决定什么时候调 save()。
// - 本地副本：没保存的改动按项目 + 账号写一份到浏览器（崩了、登录过期、误关页面，再进来时问要不要恢复）。
export const DELAY = 30000, RETRY = [2000, 5000, 15000]

/** save() → 'ok' | 'same' | 'queued' | 'error' | 'conflict' */
export function makeAutosave(save) {
  let t = 0, n = 0
  const stop = () => { clearTimeout(t); t = 0 }
  async function fire() {
    stop()
    const r = await save()
    if (r === 'error' && n < RETRY.length) t = setTimeout(fire, RETRY[n++])
    else n = 0
    return r
  }
  return {
    /** 有新改动：从头计 30 秒（重试中也重来：新改动跟着下一次一起存） */
    touch() { n = 0; stop(); t = setTimeout(fire, DELAY) },
    /** 马上存（切走标签页时） */
    now: fire,
    stop,
    pending: () => !!t,
  }
}

const KEY = (sid, user) => `newco.twinEditor.local.${sid}.${user || '-'}`
const ls = (f) => { try { return f(globalThis.localStorage) } catch { return null } }   // 存不了（隐私模式、满了）就不存，不影响编辑
/** 本地副本：{ overlay, rev（改的时候基于的 draft_rev）, count（几处改动）, at } */
export const local = {
  read: (sid, user) => ls((s) => { const v = JSON.parse(s.getItem(KEY(sid, user)) || 'null'); return v?.overlay ? v : null }),
  write: (sid, user, v) => ls((s) => s.setItem(KEY(sid, user), JSON.stringify({ ...v, at: new Date().toISOString() }))),
  clear: (sid, user) => ls((s) => s.removeItem(KEY(sid, user))),
}
