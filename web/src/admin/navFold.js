// 管理平台侧栏分组折叠：纯函数，便于单测。folded = { 组名: true(已折叠) }，存 localStorage
export const FOLD_KEY = 'newco.admin.navFolded'

export function loadFolded(storage) {
  try { const v = JSON.parse(storage?.getItem(FOLD_KEY)); return v && typeof v === 'object' ? v : {} } catch { return {} }
}
export function saveFolded(storage, folded) {
  try { storage?.setItem(FOLD_KEY, JSON.stringify(folded)) } catch { /* 隐私模式 */ }
}
export const groupOf = (groups, name) => groups.find((g) => g.items.some((it) => it.name === name))
// 任何组都能折叠，包括当前页所在的组
export const setOpen = (folded, label, open) => ({ ...folded, [label]: !open })
// 跳转到新页面：目标页所在的组若被折叠则展开；没变化时原样返回（调用方据此决定是否写存储）
export function unfoldFor(folded, groups, name) {
  const g = groupOf(groups, name)
  return g && folded[g.label] ? { ...folded, [g.label]: false } : folded
}
