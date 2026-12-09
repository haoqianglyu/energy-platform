import { test } from 'node:test'
import assert from 'node:assert/strict'
import { reactive, nextTick, effectScope } from 'vue'
import { pagerSlots, parseJump, digitsOnly, pagerShow, mockList, fmtTotal, withDaySeparators, isDate } from '../src/lib/listing.js'
import { useServerList } from '../src/lib/useServerList.js'

const tick = () => new Promise((r) => setTimeout(r, 0))
const rows = Array.from({ length: 95 }, (_, i) => ({ id: i + 1, kind: i % 3 ? 'a' : 'b', name: `dev${i + 1}`, at: new Date(Date.parse('2026-11-01T00:30:00+08:00') + i * 6 * 3600e3).toISOString() }))
const PCFG = { sorts: { id: [['id', false]], '-id': [['id', true]] }, defaultSort: 'id', search: ['name'], filters: { kind: 'kind' }, facets: ['kind'] }
const CCFG = { mode: 'cursor', sorts: { '-at': [['at', true], ['id', true]], at: [['at', false], ['id', false]], '-kind': [['kind', true], ['at', true], ['id', true]] }, defaultSort: '-kind' }

test('pagerSlots：7 页内全显示，> 7 页固定 7 格', () => {
  assert.deepEqual(pagerSlots(1, 7), [1, 2, 3, 4, 5, 6, 7])
  assert.deepEqual(pagerSlots(1, 8), [1, 2, 3, 4, 5, '…', 8])
  assert.deepEqual(pagerSlots(1, 10), [1, 2, 3, 4, 5, '…', 10])
  assert.deepEqual(pagerSlots(4, 10), [1, 2, 3, 4, 5, '…', 10])
  assert.deepEqual(pagerSlots(5, 10), [1, '…', 4, 5, 6, '…', 10])
  assert.deepEqual(pagerSlots(7, 10), [1, '…', 6, 7, 8, 9, 10])
  assert.deepEqual(pagerSlots(10, 10), [1, '…', 6, 7, 8, 9, 10])
  assert.deepEqual(pagerSlots(1, 1), [1])
  for (let p = 1; p <= 30; p++) assert.equal(pagerSlots(p, 30).length, 7)
})

test('parseJump：越界夹取，空 / 非数字不跳', () => {
  assert.equal(parseJump('0', 10), 1)
  assert.equal(parseJump('99', 10), 10)
  assert.equal(parseJump(' 3 ', 10), 3)
  for (const s of ['', '  ', 'abc', '2.5', '-1', null]) assert.equal(parseJump(s, 10), null)
  assert.equal(digitsOnly('1a2-3'), '123')
})

test('pagerShow：一页时的显示规则', () => {
  assert.equal(pagerShow({ mode: 'page', embedded: true, total: 8, pages: 1 }), 'none')
  assert.equal(pagerShow({ mode: 'page', embedded: true, total: 30, pages: 3 }), 'full')
  assert.equal(pagerShow({ mode: 'page', total: 20, pages: 1 }), 'none')
  assert.equal(pagerShow({ mode: 'page', total: 60, pages: 1 }), 'info')   // 选了 100 也能改回 20
  assert.equal(pagerShow({ mode: 'page', total: 60, pages: 3 }), 'full')
  assert.equal(pagerShow({ mode: 'cursor', page: 1, hasNext: false }), 'none')
  assert.equal(pagerShow({ mode: 'cursor', page: 1, hasNext: false, anchor: '2026-11-01' }), 'full')
  assert.equal(pagerShow({ mode: 'cursor', page: 1, hasNext: true }), 'full')
  assert.equal(fmtTotal(10000, true), '1 万+ 条')
})

test('mockList：游标逐页翻到底每条恰好一次；anchor 语义同后端', () => {
  for (const sort of Object.keys(CCFG.sorts)) {
    const seen = []; let cursor
    do { const r = mockList(rows, { sort, page_size: 7, cursor }, CCFG); seen.push(...r.items.map((x) => x.id)); cursor = r.next_cursor } while (cursor)
    assert.deepEqual([...seen].sort((a, b) => a - b), rows.map((r) => r.id), sort)
  }
  const d = mockList(rows, { sort: '-at', anchor: '2026-11-03', page_size: 3 }, CCFG).items
  assert.ok(d[0].at < '2026-11-03T16:00:00.000Z' && d[0].at >= '2026-11-02T16:00:00.000Z')
  const a = mockList(rows, { sort: 'at', anchor: '2026-11-03', page_size: 3 }, CCFG).items
  assert.ok(a[0].at >= '2026-11-02T16:00:00.000Z')
  assert.throws(() => mockList(rows, { sort: '-kind', anchor: '2026-11-03' }, CCFG), { code: 'invalid_anchor' })
  const p = mockList(rows, { page: 99, kind: 'a', facets: 'kind' }, PCFG)
  assert.deepEqual([p.items.length, p.total, p.facets.kind], [0, 63, { a: 63, b: 32 }])   // 本维度不应用自己的筛选
})

function harness(opts) {
  const calls = []
  const route = reactive({ query: { ...(opts.query || {}) } })
  const router = { replace: ({ query }) => { route.query = query; router.n++ }, n: 0 }
  const cfg = opts.mode === 'cursor' ? CCFG : PCFG
  let src = rows
  const fetch = async (p, { signal }) => {
    calls.push({ ...p }); await tick(); await tick()
    if (signal.aborted) { const e = new Error('abort'); e.name = 'AbortError'; throw e }
    return mockList(src, p, cfg)
  }
  const scope = effectScope()
  const list = scope.run(() => useServerList({ fetch, url: true, router, route, ...opts }))
  return { list, calls, route, router, scope, setRows: (r) => { src = r } }
}
const settle = async () => { for (let i = 0; i < 8; i++) await tick() }

test('useServerList 1、3：筛选 / 排序 / 每页条数变化回第一页、清勾选，状态进地址栏', async () => {
  const { list, calls, route } = harness({ filters: { q: '', kind: [] }, sort: 'id', facets: ['kind'] })
  await settle()
  assert.equal(calls[0].facets, 'kind')
  list.goto(3); await settle()
  assert.equal(route.query.page, '3')
  list.selected = new Set([1])
  list.filters.kind = ['a']; await settle()
  assert.deepEqual([list.page, list.selected.size, route.query.kind, route.query.page], [1, 0, 'a', undefined])
  list.goto(2); list.setPageSize(50); await settle()
  assert.deepEqual([list.page, route.query.page_size], [1, '50'])
  list.sort = '-id'; await settle()
  assert.equal(route.query.sort, '-id')
  assert.equal(calls.at(-1).facets, 'kind')   // 7：筛选变化重新要 facets
})

test('useServerList 2：只认最后一次请求（前一个 abort）', async () => {
  const { list } = harness({ filters: { kind: [] } })
  await settle()
  list.goto(2); list.goto(3); list.goto(4)
  await settle()
  assert.equal(list.page, 4)
  assert.equal(list.items[0].id, 61)
})

test('useServerList 3：从地址栏恢复；page 非法按 1；anchor 进地址栏、游标不进', async () => {
  const h = harness({ filters: { kind: [] }, query: { page: 'x', kind: 'b' } })
  await settle()
  assert.deepEqual([h.list.page, h.list.filters.kind], [1, ['b']])
  const c = harness({ mode: 'cursor', sort: '-kind', timeSort: { desc: '-at', asc: 'at' }, pageSize: 10, query: { anchor: '2026-11-05' } })
  await settle()
  assert.equal(c.calls[0].anchor, '2026-11-05')
  c.list.next(); await settle()
  assert.equal(c.route.query.cursor, undefined)
  assert.equal(c.calls.at(-1).anchor, undefined)   // 有游标时不带 anchor
  assert.ok(c.calls.at(-1).cursor)
  c.route.query = { page: '2' }; await settle()     // 浏览器后退：以地址栏为准
  assert.equal(c.list.anchor, null)
})

test('useServerList 4、7：游标上一页用记住的游标；with_total / facets 只在第一页', async () => {
  const { list, calls } = harness({ mode: 'cursor', sort: '-at', timeSort: { desc: '-at', asc: 'at' }, pageSize: 10 })
  await settle()
  const p1 = list.items.map((r) => r.id)
  assert.equal(calls[0].with_total, 1)
  list.next(); await settle(); list.next(); await settle()
  assert.equal(calls.at(-1).with_total, undefined)
  const p3 = list.items.map((r) => r.id)
  list.prev(); await settle(); list.next(); await settle()
  assert.deepEqual(list.items.map((r) => r.id), p3)
  list.first(); await settle()
  assert.deepEqual(list.items.map((r) => r.id), p1)
  assert.equal(list.total, 95)
})

test('useServerList 5：翻页时保留当前行（不清空）', async () => {
  const { list } = harness({ filters: { kind: [] } })
  await settle()
  list.next()
  assert.equal(list.loading, true)
  assert.equal(list.items.length, 20)
  assert.equal(list.initial, false)
  await settle()
})

test('useServerList 6：当前页被删空 → 退到最后一页；goto 夹取', async () => {
  const h = harness({ filters: { kind: [] } })
  await settle()
  h.list.goto(99); await settle()
  assert.equal(h.list.page, 5)
  h.list.goto('abc'); await settle()
  assert.equal(h.list.page, 5)
  h.setRows(rows.slice(0, 30)); h.list.reload(); await settle()
  assert.deepEqual([h.list.page, h.list.pages], [2, 2])
  h.list.first(); await settle(); h.list.last(); await settle()
  assert.equal(h.list.page, 2)
})

test('useServerList jumpTo / latest / oldest', async () => {
  const { list, calls, route } = harness({ mode: 'cursor', sort: '-kind', timeSort: { desc: '-at', asc: 'at' } })
  await settle()
  assert.equal(list.atLatest, true)
  list.next?.(); await settle()
  list.jumpTo('2026-11-10'); await settle()
  assert.deepEqual([calls.at(-1).sort, calls.at(-1).anchor, calls.at(-1).cursor, list.page], ['at', '2026-11-10', undefined, 1])   // 默认跳转后正序
  assert.deepEqual([route.query.anchor, route.query.sort], ['2026-11-10', 'at'])
  list.filters.x = undefined
  list.oldest(); await settle()
  assert.deepEqual([calls.at(-1).sort, calls.at(-1).anchor, list.ascending, list.atLatest], ['at', undefined, true, false])
  list.jumpTo('2026-11-03'); await settle()
  assert.equal(calls.at(-1).sort, 'at')
  list.sort = '-at'; await settle()       // 手动换回倒序：保留 anchor
  assert.deepEqual([calls.at(-1).sort, calls.at(-1).anchor, list.anchor], ['-at', '2026-11-03', '2026-11-03'])
  list.sort = '-kind'; await settle()     // 换成非时间序 → 清 anchor
  assert.equal(list.anchor, null)
  list.latest(); await settle()
  assert.deepEqual([calls.at(-1).sort, list.atLatest, route.query.anchor], ['-kind', true, undefined])
})

test('useServerList 8：轮询只在第一页、没有 anchor 时', async () => {
  const { list, calls, scope } = harness({ mode: 'cursor', sort: '-at', timeSort: { desc: '-at', asc: 'at' }, pageSize: 10, poll: 15, url: false })
  // 断言失败也要停轮询：15 ms 的定时器不清，这个测试文件的进程不退出，node --test 会一直等（CI 上卡过 15 分钟）
  try {
    await settle()
    await new Promise((r) => setTimeout(r, 50))
    const n1 = calls.length
    assert.ok(n1 >= 2)
    // 轮询的请求还没回来时 next() 不翻页（useServerList 里上一页没回来就不翻），先等它回来，不靠墙上时间碰运气
    while (list.loading) await tick()
    list.next(); await settle()
    assert.equal(list.page, 2)
    const n2 = calls.length
    await new Promise((r) => setTimeout(r, 50))
    assert.equal(calls.length, n2)
    list.jumpTo('2026-11-05'); await settle()
    const n3 = calls.length
    await new Promise((r) => setTimeout(r, 50))
    assert.equal(calls.length, n3)
  } finally {
    scope.stop()
  }
})

test('useServerList anchorDir=desc（告警）：跳转后保持倒序，sort 仍写进地址栏', async () => {
  const { list, calls, route } = harness({ mode: 'cursor', sort: '-at', timeSort: { desc: '-at', asc: 'at' }, anchorDir: 'desc' })
  await settle()
  list.jumpTo('2026-11-03'); await settle()
  assert.deepEqual([calls.at(-1).sort, calls.at(-1).anchor, list.ascending, route.query.sort], ['-at', '2026-11-03', false, '-at'])
  list.latest(); await settle()
  assert.deepEqual([list.anchor, route.query.sort, route.query.anchor], [null, undefined, undefined])
})

test('withDaySeparators：跨天插分隔行（北京时间）', () => {
  const r = withDaySeparators([{ at: '2026-11-03T15:00:00Z' }, { at: '2026-11-03T15:59:00Z' }, { at: '2026-11-03T16:00:00Z' }], 'at')
  assert.deepEqual(r.map((x) => x.day ?? 'r'), ['r', 'r', '2026-11-04', 'r'])
})

test('useServerList 游标：加载中连点下一页只翻一页；失败回滚页号', async () => {
  const { list, calls } = harness({ mode: 'cursor', sort: '-at', timeSort: { desc: '-at', asc: 'at' }, pageSize: 10 })
  await settle()
  const n = calls.length
  list.next(); list.next(); await settle()
  assert.deepEqual([list.page, calls.length - n], [2, 1])
  assert.ok(calls.at(-1).cursor)
})

test('审查修复：null 筛选、键顺序、空列表退第 1 页、isDate、mockList 时间范围', async () => {
  const a = harness({ mode: 'cursor', sort: '-at', timeSort: { desc: '-at', asc: 'at' }, filters: { agent_id: null } })
  await settle()
  assert.equal(a.calls[0].agent_id, undefined)
  const b = harness({ mode: 'cursor', sort: '-at', timeSort: { desc: '-at', asc: 'at' }, pageSize: 10, filters: { kind: [] }, query: { sort: 'at', kind: 'a' } })
  await settle()
  b.list.next(); await settle()
  b.route.query = { kind: 'a', sort: 'at', open: '1' }; await settle()
  assert.equal(b.list.page, 2)
  const c = harness({ query: { page: '4' } })
  c.setRows([]); await settle()
  assert.equal(c.list.page, 1)
  assert.equal(isDate('2026-02-31'), false)
  const r = mockList([{ id: 1, at: '2026-11-01T02:00:00Z' }, { id: 2, at: '2026-11-03T02:00:00Z' }], { sort: '-at', since: '2026-11-02', with_total: 1 }, { ...CCFG, timeField: 'at' })
  assert.deepEqual([r.items.map((x) => x.id), r.total], [[2], 1])
})
