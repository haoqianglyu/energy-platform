// 孪生图编辑器 E1：撤销 / 重做（编辑器设计 §3.3）。存整份状态（改动层最大 512 KB，100 步够用），纯函数、不改入参。
// 一次操作 = 一步：第一次拖动时「固化 + 挪这一台」由调用方算好一份新状态再 commit 一次，撤销就回到完全自动排布。
// label 是悬停撤销按钮时的说明（「移动 喷涂车间」）。「载入对方的」之后用 initHistory 清空。

export const LIMIT = 100

export const initHistory = (state) => ({ past: [], present: state, future: [] })

/** 做了一步：present 换成 state，旧的进撤销栈（超过 limit 丢最早的），重做栈清空。state 和 present 是同一个对象时不算一步 */
export function commit(h, state, label = '', limit = LIMIT) {
  if (state === h.present) return h
  return { past: [...h.past, { state: h.present, label }].slice(-limit), present: state, future: [] }
}

export function undo(h) {
  const last = h.past.at(-1)
  if (!last) return h
  return { past: h.past.slice(0, -1), present: last.state, future: [{ state: h.present, label: last.label }, ...h.future] }
}

export function redo(h) {
  const next = h.future[0]
  if (!next) return h
  return { past: [...h.past, { state: h.present, label: next.label }], present: next.state, future: h.future.slice(1) }
}

export const canUndo = (h) => h.past.length > 0
export const canRedo = (h) => h.future.length > 0
export const undoLabel = (h) => h.past.at(-1)?.label ?? null
export const redoLabel = (h) => h.future[0]?.label ?? null
