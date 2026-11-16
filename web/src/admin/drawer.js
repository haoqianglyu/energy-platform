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
  let pushed = false
  const to = (id) => ({ query: { ...route.query, open: id == null ? undefined : String(id) } })
  function open(id) {
    if (openId.value === String(id)) return
    if (openId.value == null) { pushed = true; router.push(to(id)) } else router.replace(to(id))
  }
  function close() {
    if (openId.value == null) return
    if (pushed && window.history.state?.back) router.back(); else router.replace(to(null))
    pushed = false
  }
  watch(openId, (v) => { if (v == null) pushed = false })
  const index = () => (list.value || []).findIndex((x) => String(x.id) === openId.value)
  if (page && size) watch([openId, () => list.value?.length], () => { const i = index(); if (i >= 0) page.value = Math.floor(i / size) + 1 }, { immediate: true })
  function step(d) {
    const l = list.value || []; if (!l.length) return
    const i = index(), n = l[i < 0 ? 0 : Math.min(l.length - 1, Math.max(0, i + d))]
    if (!n || String(n.id) === openId.value) return
    open(n.id)
    nextTick(() => [...document.querySelectorAll(`[data-open-id="${CSS.escape(String(n.id))}"]`)].find((el) => el.offsetParent)?.scrollIntoView({ block: 'nearest' }))   // 手机卡片和桌面表格各有一份，只滚看得见的那份
  }
  function onKey(e) {
    if (openId.value == null || e.defaultPrevented || e.altKey || e.metaKey || e.ctrlKey) return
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
    onClick: () => open(x.id), onKeydown: (e) => { if (e.key === 'Enter' && e.target === e.currentTarget) open(x.id) } })
  return { openId, current, open, close, step, isOpen, rowAttrs, narrow }
}
