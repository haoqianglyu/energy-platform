// 服务端列表状态（列表分页规范 §7.1）。管理平台和看板共用。
// 筛选 / 排序 / 每页条数变化 → 回到第一页、丢游标、清勾选；只认最后一次请求；状态同步地址栏（游标不进，anchor 进）。
import { reactive, ref, shallowRef, computed, watch, onScopeDispose, getCurrentScope } from 'vue'
import { isDate, PAGE_SIZES } from './listing.js'
import { chainReplace, queryBusy } from './queryChain.js'

const clone = (o) => (o == null ? null : JSON.parse(JSON.stringify(o)))   // 保留 null（筛选默认值可以是 null）
const enc = (v) => (Array.isArray(v) ? v.join(',') : v == null ? '' : String(v))
const isObj = (o) => !!o && typeof o === 'object' && !Array.isArray(o)
const norm = (o) => (isObj(o) ? Object.keys(o).sort().map((k) => [k, o[k]]) : o)   // 查询对象比较不受键顺序影响
const same = (a, b) => JSON.stringify(norm(a)) === JSON.stringify(norm(b))

export function useServerList(opts) {
  const { fetch, mode = 'page', facets: facetDims = [], url = false, debounce = {}, poll = 0, timeSort = null, anchorDir = 'asc' } = opts
  const defFilters = clone(opts.filters) ?? {}, defSort = opts.sort ?? null, defSize = opts.pageSize ?? 20
  const router = url ? opts.router : null, route = url ? opts.route : null

  const filters = reactive(clone(defFilters))
  const sort = ref(defSort), pageSize = ref(defSize), page = ref(1), anchor = ref(null)
  const items = shallowRef([]), total = ref(null), totalCapped = ref(false), facets = ref(null)
  const loading = ref(false), loaded = ref(false), error = ref(null), nextCursor = ref(null)
  const selected = ref(new Set())
  let cursors = [null], needFirst = true, ctrl = null, seq = 0, qTimer = null, pollTimer = null, onVis = null, lastQuery = null, muted = false

  const anchorSort = () => (anchorDir === 'desc' ? timeSort?.desc : timeSort?.asc)   // 跳到日期后的方向，按列表配置（规范 §3.4）
  const isTimeSort = (s) => !!timeSort && (s === timeSort.desc || s === timeSort.asc)
  const pages = computed(() => (mode === 'page' ? Math.max(1, Math.ceil((total.value || 0) / pageSize.value)) : null))
  const hasPrev = computed(() => page.value > 1)
  const hasNext = computed(() => (mode === 'page' ? page.value < pages.value : !!nextCursor.value))
  const ascending = computed(() => !!timeSort && sort.value === timeSort.asc)
  const atLatest = computed(() => !anchor.value && !ascending.value && page.value === 1 && sort.value === defSort)

  function params() {
    const p = {}
    for (const [k, v] of Object.entries(filters)) { const s = enc(v); if (s !== '') p[k] = s }
    if (sort.value) p.sort = sort.value
    p.page_size = pageSize.value
    if (mode === 'page') p.page = page.value
    else {
      const c = cursors[page.value - 1]
      if (c) p.cursor = c
      else { if (anchor.value) p.anchor = anchor.value; p.with_total = 1 }   // 第 7 条：with_total 只在第一页带
    }
    if (needFirst && facetDims.length) p.facets = facetDims.join(',')
    return p
  }

  async function load() {
    ctrl?.abort()
    const my = ++seq, ac = (ctrl = new AbortController()), p = params(), withFacets = !!p.facets
    loading.value = true
    error.value = null
    try {
      const r = await fetch(p, { signal: ac.signal })
      if (my !== seq) return
      if (mode === 'page' && r.items.length === 0 && r.total != null && page.value > 1) {   // 第 6 条：当前页被删空 → 退到最后一页（0 条退到第 1 页）
        total.value = r.total
        page.value = Math.max(1, Math.ceil(r.total / pageSize.value))
        writeUrl()
        return load()
      }
      items.value = r.items
      if ('total' in r) { total.value = r.total ?? null; totalCapped.value = !!r.total_capped }
      if (withFacets) { facets.value = r.facets ?? null; needFirst = false }
      if (mode === 'cursor') { nextCursor.value = r.next_cursor ?? null; cursors[page.value] = r.next_cursor ?? null }
      loaded.value = true
    } catch (e) {
      if (my === seq && e?.name !== 'AbortError') error.value = e
    } finally {
      if (my === seq) loading.value = false
    }
  }

  // ---- 地址栏 ----
  function toQuery() {
    const q = {}
    for (const [k, v] of Object.entries(filters)) if (!same(v, defFilters[k]) && enc(v) !== '') q[k] = enc(v)
    if (sort.value && (sort.value !== defSort || anchor.value)) q.sort = sort.value   // 带 anchor 时方向显式写进地址栏
    if (mode === 'page' && page.value > 1) q.page = String(page.value)
    if (pageSize.value !== defSize) q.page_size = String(pageSize.value)
    if (anchor.value) q.anchor = anchor.value
    return q
  }
  const OWN = () => [...Object.keys(defFilters), 'sort', 'page', 'page_size', 'anchor']
  function writeUrl() {
    if (!router) return
    const q = toQuery()
    if (same(q, lastQuery)) return
    lastQuery = q
    sent.push(q)
    replaceQuery((cur) => ({ ...Object.fromEntries(Object.entries(cur).filter(([k]) => !OWN().includes(k))), ...q }))
  }
  // 所有地址栏写入串成一条链：上一次 replace 落地（route.query 已更新）后再按最新地址栏算下一次，
  // 页面自己的参数（如告警的 ?id=）和列表参数同一 tick 写入时不会互相用旧 query 覆盖
  // 链是全页共用的（lib/queryChain.js）：页面别处（项目详情 ?tab=、设备配置 ?gw= …）的写入也排在同一条上
  let sent = []   // 本实例排队中的列表参数快照：较早的 replace 落地时不能当成外部导航（Codex 审查 4：否则回滚筛选、丢搜索词）
  // 排队期间已经离开了这一页（换了路径）就不写，同 queryChain.patchQuery：链是共用的，列表的写入可能排在别处没落地的写入后面
  function replaceQuery(build) {
    const path = route.path
    const p = chainReplace(router, () => (route.path === path ? router.replace({ query: build(route.query || {}) }) : undefined))
    p.then(() => { if (!queryBusy(router)) sent = [] })
    return p
  }
  // 页面自有的地址栏参数（不属于列表）：值为 null / undefined 时删掉
  function setQuery(extra) {
    if (!router) return Promise.resolve()
    return replaceQuery((cur) => {
      const q = { ...cur }
      for (const [k, v] of Object.entries(extra)) { if (v == null || v === '') delete q[k]; else q[k] = String(v) }
      return q
    })
  }
  function readUrl(query) {
    clearTimeout(qTimer)   // 地址栏导航优先于还没触发的搜索防抖
    muted = true
    for (const k of Object.keys(defFilters)) {
      const raw = query[k], d = defFilters[k]
      filters[k] = raw == null ? clone(d) : Array.isArray(d) ? String(raw).split(',').filter(Boolean) : typeof d === 'number' ? Number(raw) : String(raw)
    }
    sort.value = query.sort || defSort
    const ps = Number(query.page_size)
    pageSize.value = PAGE_SIZES.includes(ps) || ps === defSize ? ps : defSize   // 只认分页条给的档位（和本列表默认值）；?page_size=1 这类回落默认
    const pg = Number(query.page)
    page.value = mode === 'page' && Number.isInteger(pg) && pg >= 1 ? pg : 1   // 第 3 条：不是正整数按 1
    anchor.value = mode === 'cursor' && isDate(query.anchor) ? query.anchor : null
    if (anchor.value && (!query.sort || !isTimeSort(sort.value))) sort.value = anchorSort() ?? sort.value   // 带 anchor 但没写时间方向：按列表配置
    if (anchor.value && !isTimeSort(sort.value)) anchor.value = null
    cursors = [null]
    needFirst = true
    selected.value = new Set()
    muted = false
    lastQuery = toQuery()
    // 地址栏里的列表参数被归一化过（如 ?page_size=1 → 20、坏 page / anchor）：把规范值写回去，
    // 否则旧值一直留着，之后页面写 ?id= 时 route.query 变化会被当成外部导航，重置到第一页（Fable 审查 PR #32）
    const mine = Object.fromEntries(Object.entries(query).filter(([k]) => OWN().includes(k)))
    if (router && !same(mine, lastQuery)) {
      const q = lastQuery
      sent.push(q)
      replaceQuery((cur) => ({ ...Object.fromEntries(Object.entries(cur).filter(([k]) => !OWN().includes(k))), ...q }))
    }
  }

  // ---- 变化 → 回第一页 ----
  function reset() {
    page.value = 1
    cursors = [null]
    nextCursor.value = null
    needFirst = true
    selected.value = new Set()
    if (anchor.value && !isTimeSort(sort.value)) anchor.value = null   // 第 1 条：anchor 保留，只有换成非时间序时清掉
  }
  const go = () => { writeUrl(); return load() }
  const slow = Object.keys(debounce)
  const fastKey = () => JSON.stringify([Object.entries(filters).filter(([k]) => !slow.includes(k)), sort.value, pageSize.value])
  const slowKey = () => JSON.stringify(slow.map((k) => filters[k]))
  watch(fastKey, () => { if (muted) return; clearTimeout(qTimer); reset(); go() }, { flush: 'sync' })
  watch(slowKey, () => {
    if (muted) return
    clearTimeout(qTimer)
    qTimer = setTimeout(() => { reset(); go() }, Math.max(...slow.map((k) => debounce[k])))
  }, { flush: 'sync' })
  if (route) watch(() => route.query, (q) => {
    const mine = Object.fromEntries(Object.entries(q || {}).filter(([k]) => OWN().includes(k)))
    if (same(mine, lastQuery)) return
    if (queryBusy(router) && sent.some((s) => same(s, mine))) return   // 自己更早的一次写入刚落地，后面还有排队的
    readUrl(q || {})
    load()
  })

  // ---- 翻页与跳转 ----
  const goto = (n) => {
    if (mode !== 'page') return
    const x = Math.trunc(Number(n))
    if (!Number.isFinite(x)) return
    const t = Math.min(Math.max(1, x), pages.value)
    if (t === page.value) return
    page.value = t
    selected.value = new Set()
    return go()
  }
  function next() {
    if (!hasNext.value) return
    if (mode === 'page') return goto(page.value + 1)
    if (loading.value || !cursors[page.value]) return   // 上一页还没回来 / 没有下一页游标：不翻，免得退回成首页请求
    const from = page.value
    page.value++
    selected.value = new Set()
    return go().then(() => { if (error.value && page.value === from + 1) page.value = from })   // 失败回滚页号
  }
  function prev() {
    if (!hasPrev.value) return
    if (mode === 'page') return goto(page.value - 1)
    page.value--   // 第 4 条：用记住的游标重新请求
    selected.value = new Set()
    return go()
  }
  function first() {
    if (mode === 'page') return goto(1)
    page.value = 1
    cursors = [null]
    selected.value = new Set()
    return go()
  }
  const last = () => goto(pages.value)
  function setPageSize(n) { pageSize.value = Number(n) }
  function setSortSilently(s) { muted = true; sort.value = s; muted = false }
  function restart() { reset(); return go() }
  // 页面自己从地址栏恢复列表状态（不开 url 的列表用，如项目详情的设备配置）：筛选和页码一次设好、只请求一次，
  // 不走「筛选变 → 回第一页」，也取消还没到期的搜索防抖（不然防抖到期会把恢复的页码重置成 1）
  function restore({ filters: f = {}, page: pg = 1 } = {}) {
    clearTimeout(qTimer)
    muted = true
    for (const [k, v] of Object.entries(f)) filters[k] = v
    page.value = mode === 'page' && Number.isInteger(pg) && pg >= 1 ? pg : 1
    cursors = [null]
    needFirst = true
    selected.value = new Set()
    muted = false
    return load()
  }
  function jumpTo(date) {
    if (mode !== 'cursor') return
    if (!date) return latest()
    if (!isDate(date)) return
    anchor.value = date
    setSortSilently(anchorSort() ?? sort.value)   // 每次跳转都换成列表配置的方向；之后手动换方向保留 anchor
    return restart()
  }
  function latest() { anchor.value = null; setSortSilently(defSort); return restart() }
  function oldest() { anchor.value = null; setSortSilently(timeSort?.asc ?? defSort); return restart() }

  // ---- 轮询：只在第一页、没有 anchor 时（第 8 条）----
  if (poll > 0) {
    // 页面隐藏不轮询，回前台立即刷新一次（看板轮询优化）
    const due = () => page.value === 1 && !anchor.value && !loading.value
    const hidden = () => typeof document !== 'undefined' && document.hidden   // 纯 Node 测试里没有 document
    pollTimer = setInterval(() => { if (!hidden() && due()) load() }, poll)
    if (typeof document !== 'undefined') {
      onVis = () => { if (!hidden() && due()) load() }
      document.addEventListener('visibilitychange', onVis)
    }
  }
  if (getCurrentScope()) onScopeDispose(() => { clearInterval(pollTimer); clearTimeout(qTimer); ctrl?.abort(); if (onVis) document.removeEventListener('visibilitychange', onVis) })

  if (route) readUrl(route.query || {})
  const ready = load()

  return reactive({
    items, total, totalCapped, facets, loading, loaded, error, page, pages, pageSize, hasPrev, hasNext,
    filters, sort, anchor, atLatest, ascending, selected, mode, ready,
    next, prev, first, last, goto, setPageSize, reload: () => { needFirst = true; return load() }, restore, jumpTo, latest, oldest, setQuery,
    get initial() { return loading.value && !loaded.value },
  })
}
