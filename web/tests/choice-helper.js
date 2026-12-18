// ChoiceSelect（src/components/form/ChoiceSelect.vue）的测试小工具：页面上拿到的是触发按钮，按它往上找到组件实例来读值、改值。
// 原生 select 已经全换掉了，这几个函数照原来 select 的用法（.value 是字符串、选项文字列表、选一个值）。
export function choiceOf(el) { let c = el?.__vueParentComponent; while (c && c.type.__name !== 'ChoiceSelect') c = c.parent; return c || null }
export const isChoice = (el) => !!choiceOf(el)
/** 当前值：读触发按钮上显示的那一项（data-value，没选 = ''），和原生 select 的 .value 一样是字符串 */
export function choiceValue(el) { choiceOf(el); return el.dataset.value ?? '' }
export const choiceLabels = (el) => choiceOf(el).exposed.labels().map((t) => String(t).trim())
export const choiceValues = (el) => choiceOf(el).exposed.values().map((v) => (v == null ? '' : String(v)))
/** 选值为 v（按字符串比）的那一项；没有这一项就报错 */
// 走组件自己的选中逻辑（按下标对应、禁用项不选、值没变不发 change），不直接 emit
export function setChoice(el, v) {
  const c = choiceOf(el), vals = c.exposed.values(), i = vals.findIndex((x) => String(x ?? '') === String(v))
  if (i < 0) throw new Error(`ChoiceSelect 没有值 ${v}：${vals.join(',')}`)
  if (!c.exposed.pick(i)) throw new Error(`ChoiceSelect 的 ${v} 是禁用的，选不了`)
}
/** 原生控件和 ChoiceSelect 通用：读值 */
export const valOf = (el) => (isChoice(el) ? choiceValue(el) : el.value)
/** 按选项文字选；没有这一项返回 false */
export function pickLabel(el, text) {
  const i = choiceLabels(el).indexOf(text)
  return i >= 0 && choiceOf(el).exposed.pick(i)
}
