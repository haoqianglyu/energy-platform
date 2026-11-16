// 列表分页的纯函数（列表分页规范 §7.2、§7.3），useServerList / ListPager / 模拟数据共用；不依赖 Vue，node --test 直接测。
export const PAGE_SIZES = [20, 50, 100]
export const MIN_PAGE_SIZE = PAGE_SIZES[0]
const BJ = '+08:00'

// 页码按钮折叠（§7.2）：总页数 ≤ 7 全显示；否则固定 7 格，首末页常驻，'…' 占一格
export function pagerSlots(page, pages) {
  pages = Math.max(1, pages | 0)
  page = Math.min(Math.max(1, page | 0), pages)
  const r = (a, b) => Array.from({ length: b - a + 1 }, (_, i) => a + i)
  if (pages <= 7) return r(1, pages)
  if (page <= 4) return [...r(1, 5), '…', pages]
  if (page >= pages - 3) return [1, '…', ...r(pages - 4, pages)]
  return [1, '…', page - 1, page, page + 1, '…', pages]
}

// 跳页输入：只认正整数，越界夹到 1–pages；空 / 非数字返回 null（不跳、不报错）
export function parseJump(raw, pages) {
  const s = String(raw ?? '').trim()
  if (!/^\d+$/.test(s)) return null
  return Math.min(Math.max(1, Number(s)), Math.max(1, pages | 0))
}

export const digitsOnly = (s) => String(s ?? '').replace(/\D+/g, '').slice(0, 6)

// 分页条显示规则（§7.2「其他」）。返回 'none' | 'info'（只有文字和每页条数）| 'full'
export function pagerShow({ mode, embedded, total, pages, page, hasNext, anchor, ascending }) {
  if (mode === 'cursor') return page === 1 && !hasNext && !anchor && !ascending ? 'none' : 'full'
  if (embedded) return pages > 1 ? 'full' : 'none'
  if ((total ?? 0) <= MIN_PAGE_SIZE) return 'none'
  return pages > 1 ? 'full' : 'info'
}

export const isDate = (s) => typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(s + 'T00:00:00Z')) && new Date(s + 'T00:00:00Z').toISOString().slice(0, 10) === s   // 2026-02-31 不算
export function todayBJ(now = Date.now()) { return new Date(now + 8 * 3600e3).toISOString().slice(0, 10) }
export function fmtTotal(total, capped) { return total == null ? '' : capped ? '1 万+ 条' : `共 ${total} 条` }

// ---------- 模拟数据公共函数（§7.3）：按与后端相同的参数对数组做筛选、排序、分页，返回同样的形状 ----------
// cfg: { mode: 'page'|'cursor', sorts: { 名: [[字段, desc], ...] }（末尾是唯一键）, defaultSort, search: [字段], filters: { 参数: 字段 }, facets: [参数] }
const b64 = (o) => (typeof btoa === 'function' ? btoa(unescape(encodeURIComponent(JSON.stringify(o)))) : Buffer.from(JSON.stringify(o)).toString('base64'))
const unb64 = (s) => JSON.parse(typeof atob === 'function' ? decodeURIComponent(escape(atob(s))) : Buffer.from(s, 'base64').toString())
const cmpVal = (a, b) => (a < b ? -1 : a > b ? 1 : 0)
const isTime = (v) => typeof v === 'string' && /^\d{4}-\d{2}-\d{2}T/.test(v)
const val = (v) => (isTime(v) ? Date.parse(v) : typeof v === 'boolean' ? Number(v) : v)

export class MockListError extends Error { constructor(code, msg) { super(msg); this.code = code; this.status = 400 } }

export function mockList(rows, params = {}, cfg) {
  const { mode = 'page', sorts, defaultSort, search = [], filters = {}, facets: facetDims = [] } = cfg
  const sort = params.sort || defaultSort
  if (!sorts[sort]) throw new MockListError('invalid_sort', `unknown sort ${sort}`)
  const keys = sorts[sort]
  const size = Math.min(Math.max(1, Number(params.page_size) || 20), 100)
  const conds = {}
  for (const [p, field] of Object.entries(filters)) {
    const raw = params[p]
    if (raw == null || raw === '') continue
    const set = new Set(String(raw).split(','))
    conds[p] = (r) => set.has(String(r[field]))
  }
  if (cfg.timeField && (params.since || params.until)) {   // 时间范围 [since, until)，同后端 time_range
    const ms = (s) => Date.parse(isDate(s) ? s + 'T00:00:00' + BJ : s)
    const a = params.since ? ms(params.since) : -Infinity, b = params.until ? ms(params.until) : Infinity
    conds.__time = (r) => { const v = Date.parse(r[cfg.timeField]); return v >= a && v < b }
  }
  const q = String(params.q ?? '').trim().toLowerCase()
  const qOk = (r) => !q || search.some((f) => String(r[f] ?? '').toLowerCase().includes(q))
  const pass = (r, skip) => qOk(r) && Object.entries(conds).every(([p, f]) => p === skip || f(r))
  const cmp = (a, b) => { for (const [f, desc] of keys) { const c = cmpVal(val(a[f]), val(b[f])); if (c) return desc ? -c : c } return 0 }
  let list = rows.filter((r) => pass(r)).sort(cmp)
  const out = {}
  if (params.facets) {
    out.facets = {}
    for (const d of String(params.facets).split(',')) {
      if (!facetDims.includes(d)) throw new MockListError('invalid_filter', `unknown facet ${d}`)
      const f = filters[d], m = {}
      for (const r of rows) if (pass(r, d)) m[r[f]] = (m[r[f]] || 0) + 1
      out.facets[d] = m
    }
  }
  if (mode === 'page') {
    const page = Math.max(1, Number(params.page) || 1)
    return { items: list.slice((page - 1) * size, page * size), page, page_size: size, total: list.length, ...out }
  }
  const total = list.length
  if (params.cursor && params.anchor) throw new MockListError('invalid_anchor', 'anchor and cursor are exclusive')
  if (params.cursor) {
    let c
    try { c = unb64(params.cursor) } catch { throw new MockListError('invalid_cursor', 'bad cursor') }
    if (c.s !== sort) throw new MockListError('invalid_cursor', 'sort mismatch')
    const ref = Object.fromEntries(keys.map(([f], i) => [f, c.k[i]]))
    list = list.filter((r) => cmp(r, ref) > 0)
  } else if (params.anchor) {
    const [f, desc] = keys[0]
    if (keys.length !== 2 || !isTime(rows[0]?.[f] ?? '2000-01-01T') ) throw new MockListError('invalid_anchor', 'not a time sort')
    const dOnly = isDate(params.anchor)
    const t = Date.parse(dOnly ? params.anchor + 'T00:00:00' + BJ : params.anchor)
    if (Number.isNaN(t)) throw new MockListError('invalid_anchor', 'bad anchor')
    list = list.filter((r) => { const v = Date.parse(r[f]); return desc ? (dOnly ? v < t + 86400e3 : v <= t) : v >= t })
  }
  const pageRows = list.slice(0, size)
  const last = pageRows[pageRows.length - 1]
  const res = { items: pageRows, page_size: size, next_cursor: list.length > size ? b64({ v: 1, s: sort, k: keys.map(([f]) => last[f]) }) : null, ...out }
  if (params.with_total) Object.assign(res, { total: Math.min(total, 10000), total_capped: total > 10000 })
  return res
}

// 时间序列表按北京时间日期插分隔行（规范 §7.2）：相邻两条跨天时在后一条前插 { day: 'YYYY-MM-DD' }。
export function withDaySeparators(items, field) {
  const out = []
  let prev = null
  for (const r of items) {
    const ms = Date.parse(r?.[field])
    if (Number.isNaN(ms)) { out.push({ row: r }); continue }
    const d = new Date(ms + 8 * 3600e3).toISOString().slice(0, 10)
    if (prev && d !== prev) out.push({ day: d })
    out.push({ row: r }); prev = d
  }
  return out
}
