// 列表抽屉（开发计划「决定」第 8 条）：地址栏 ?open=<id> 是唯一真源，可分享；从无到有 push、换行 replace，所以浏览器后退一次就关闭。
// 非模态：开着时点别的行直接换内容；↑↓ 换上一行 / 下一行（窄屏全屏时不支持），Esc 关闭。其它弹层（确认框、编辑抽屉、菜单）开着时不抢键。
import { computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMediaQuery } from '@vueuse/core'

/** list：当前可见顺序（筛选后）；all：按 id 找对象的全集；page / size：分页列表跟着翻到当前行 */
export function useListDrawer(list, { all, page, size } = {}) {
  const route = useRoute(), router = useRouter()
  const narrow = useMediaQuery('(max-width: 767.98px)')
  const openId = computed(() => (typeof route.query.open === 'string' && route.query.open ? route.query.open : null))
  const current = computed(() => (openId.value == null ? null : ((all || list).value || []).find((x) => String(x.id) === openId.value) || null))
  let pushed = false, pushedRest = null
  const to = (id) => ({ query: { ...route.query, open: id == null ? undefined : String(id) } })
  const rest = (q) => JSON.stringify(Object.entries(q).filter(([k]) => k !== 'open').sort())
  const rowEl = (id) => [...document.querySelectorAll(`[data-open-id="${CSS.escape(String(id))}"]`)].find((el) => el.offsetParent)
  function open(id) {
    if (openId.value === String(id)) return Promise.resolve()
    if (openId.value == null) { pushed = true; pushedRest = rest(route.query); return router.push(to(id)) }
    return router.replace(to(id))
  }
  function close() {
    if (openId.value == null) return
    // 只有其它参数（筛选等）没变时才后退一步；变了就只去掉 open，免得后退把旧筛选带回来（codex）
    if (pushed && window.history.state?.back && pushedRest === rest(route.query)) router.back(); else router.replace(to(null))
    pushed = false
  }
  // 关闭后（按钮、Esc、浏览器后退）焦点回到原来那一行（fable）；等手机全屏的 inert 撤掉再聚焦
  watch(openId, (v, old) => { if (v == null) { pushed = false; if (old != null) nextTick(() => setTimeout(() => rowEl(old)?.focus({ preventScroll: true }))) } })
  // ?open= 指向不存在 / 无权限的对象：数据到了仍找不到就去掉，免得抽屉没开却吞掉 ↑↓（fable）
  watch([openId, () => ((all || list).value || []).length], ([v, n]) => { if (v != null && n && !current.value) router.replace(to(null)) })
  const index = () => (list.value || []).findIndex((x) => String(x.id) === openId.value)
  if (page && size) watch([openId, () => list.value?.length], () => { const i = index(); if (i >= 0) page.value = Math.floor(i / size) + 1 }, { immediate: true })
  function step(d) {
    const l = list.value || []; if (!l.length) return
    const i = index(), n = l[i < 0 ? 0 : Math.min(l.length - 1, Math.max(0, i + d))]
    if (!n || String(n.id) === openId.value) return
    open(n.id).then(() => nextTick()).then(() => rowEl(n.id)?.scrollIntoView({ block: 'nearest' }))   // 等翻页渲染完再滚；手机卡片和桌面表格各有一份，只滚看得见的那份
  }
  function onKey(e) {
    if (!current.value || e.defaultPrevented || e.altKey || e.metaKey || e.ctrlKey) return
    const t = e.target
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return
    if (document.querySelector('[role=dialog][data-state=open],[role=alertdialog][data-state=open],[role=menu][data-state=open],[role=listbox]')) return
    if (e.key === 'Escape') { e.preventDefault(); close() }
    else if (!narrow.value && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) { e.preventDefault(); step(e.key === 'ArrowDown' ? 1 : -1) }
  }
  onMounted(() => window.addEventListener('keydown', onKey))
  onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
  const isOpen = (x) => String(x.id) === openId.value
  /** 行上的属性：高亮、定位、键盘可达 */
  const rowAttrs = (x) => ({ 'data-state': isOpen(x) ? 'selected' : undefined, 'data-open-id': x.id, 'aria-current': isOpen(x) ? 'true' : undefined, tabindex: 0,
    onClick: () => open(x.id), onKeydown: (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target === e.currentTarget) { e.preventDefault(); open(x.id) } } })
  return { openId, current, open, close, step, isOpen, rowAttrs, narrow }
}
