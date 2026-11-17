// 列表抽屉（开发计划「决定」第 8 条）：地址栏 ?open=<id> 是唯一真源，可分享；从无到有 push、换行 replace，所以浏览器后退一次就关闭。
// 非模态：开着时点别的行直接换内容（点同一行保持）；↑↓ 换上一行 / 下一行（窄屏全屏时不支持），Esc 关闭。其它弹层（确认框、编辑抽屉、菜单）开着时不抢键。
// 点抽屉外的空白处收起（fable）：按下和松开都在空白处才算；按钮 / 链接 / 输入框 / 行 / 弹层不算，有弹层开着、拖选了文字、抽屉里有请求在提交（aria-busy）时都不关；窄屏全屏时不适用。
import { computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMediaQuery } from '@vueuse/core'

// 弹层（reka-ui 都 Teleport 到 body）和可交互元素：点到它们不算「空白处」
const POP = '[data-reka-popper-content-wrapper],[role=dialog],[role=alertdialog],[role=menu],[role=listbox],[data-sonner-toaster]'
const POP_OPEN = '[role=dialog][data-state=open],[role=alertdialog][data-state=open],[role=menu][data-state=open],[role=listbox],[data-reka-popper-content-wrapper]'
const SKIP = `[data-testid=list-drawer],[data-open-id],a,button,input,select,textarea,label,summary,[contenteditable],[role=button],[role=link],[role=tab],[role=checkbox],[role=radio],[role=switch],[role=option],[role=combobox],[role=menuitem],${POP}`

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
  // 点外面收起：pointerdown 记起点，click 再判一次，两次都在空白处才关；抽屉里的输入不是持久草稿，直接关不提示（fable）
  let downOut = false, upOut = false
  const outside = (t) => t instanceof Element && t.isConnected && !t.closest(SKIP)
  const popOpen = () => !!document.querySelector(POP_OPEN)
  const blocked = () => !current.value || narrow.value || popOpen()
  function onDown(e) { downOut = !e.button && !blocked() && outside(e.target); upOut = false }
  // 外→内拖动时 click 的 target 是共同祖先（body），只能靠 pointerup 的落点判断（codex）
  function onUp(e) { upOut = outside(e.target) }
  function onClick(e) {
    const ok = downOut && upOut; downOut = upOut = false
    if (!ok || e.button || e.defaultPrevented || blocked() || !outside(e.target)) return
    if (String(window.getSelection?.() || '')) return
    if (document.querySelector('[data-testid=list-drawer] [aria-busy=true]')) return
    close()
  }
  onMounted(() => { window.addEventListener('keydown', onKey); document.addEventListener('pointerdown', onDown, true); document.addEventListener('pointerup', onUp, true); document.addEventListener('click', onClick) })
  onBeforeUnmount(() => { window.removeEventListener('keydown', onKey); document.removeEventListener('pointerdown', onDown, true); document.removeEventListener('pointerup', onUp, true); document.removeEventListener('click', onClick) })
  const isOpen = (x) => String(x.id) === openId.value
  /** 行上的属性：高亮、定位、键盘可达 */
  const rowAttrs = (x) => ({ 'data-state': isOpen(x) ? 'selected' : undefined, 'data-open-id': x.id, 'aria-current': isOpen(x) ? 'true' : undefined, tabindex: 0,
    onClick: () => open(x.id), onKeydown: (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target === e.currentTarget) { e.preventDefault(); open(x.id) } } })
  return { openId, current, open, close, step, isOpen, rowAttrs, narrow }
}
