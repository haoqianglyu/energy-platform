// 孪生图编辑器 E2：存草稿（编辑器设计 §3.4、§3.6 的 draft_rev 表）。E2 只有手动保存；E3 的自动保存在同一个对象上调 save()。
// - 内容和上次存的一样（键的顺序不算）就不发请求；同一时间只发一个，期间再要存的排到这次之后，存的是那时的最新内容。
// - 成功：换上返回的 draft_rev，「已存的内容」记成发出时的那份（发出后又改的仍算没保存）。
// - 409 draft_conflict：本地改动不动，记下对方信息（status = 'conflict'），由界面弹冲突窗；「用我的覆盖」带 409 里给的 draft_rev 再存。
// put(draft_rev, content) → { draft_rev, at }；current() → 当前改动层；sent()：真的发出请求那一刻调一下（E3b 记下发出时的改动序号）。
import { shallowReactive } from 'vue'
import { same as sameOverlay } from '../same.js'   // 不从 model.js 拿：规则搭建页也用这个保存器，别把孪生图的代码带进去
import { draftConflict } from '../api.js'

export function makeSaver(put, current, sent = () => {}) {
  const s = shallowReactive({ rev: 0, saved: null, at: null, busy: false, again: false, status: 'idle', conflict: null, error: null })
  /** 打开 / 载入对方的：draft_rev 一律用草稿接口给的；saved = 打开时的改动层（没改过不存） */
  s.open = (rev, overlay, at = null) => Object.assign(s, { rev, saved: overlay, at, again: false, status: 'idle', conflict: null, error: null })
  s.dirty = () => !sameOverlay(current(), s.saved)
  let pending = Promise.resolve('same')
  /** 在途那次（连同排在它后面的那次）的结果；没有在途的就是上一次的 */
  s.settled = () => pending
  s.save = (rev = s.rev) => {
    if (s.busy) { s.again = true; return Promise.resolve('queued') }
    return (pending = run(rev))
  }
  async function run(rev) {
    const body = current()
    if (rev === s.rev && sameOverlay(body, s.saved)) return 'same'
    s.busy = true; sent()
    try {
      const r = await put(rev, body)
      Object.assign(s, { rev: r.draft_rev, saved: body, at: r.at || new Date().toISOString(), status: 'saved', conflict: null, error: null })
    } catch (e) {
      const c = draftConflict(e)
      Object.assign(s, c ? { status: 'conflict', conflict: c } : { status: 'error', error: e }, { again: false })
      return c ? 'conflict' : 'error'
    } finally { s.busy = false }
    if (s.again) { s.again = false; return s.save() }
    return 'ok'
  }
  /** 用我的覆盖 / 把我的改动存成新草稿：带 409 里库里最新的 draft_rev；再 409（对方又存了）就再弹一次 */
  s.overwrite = () => s.save(s.conflict?.draft_rev ?? s.rev)
  return s
}
