// 点表 AI 导入：整表字节序卡（真挂载 ImportReview.vue，只 mock 接口）。没有卡时页面不变，由 p2-30b2-import-review.vitest.js 原样通过来保证
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig(), fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['importReview', 'reviewImport', 'reviewImportCard', 'saveImportDraft'].map((k) => [k, fw(k)])) } }
})
import { ApiError } from '../src/admin/api.js'
import { me } from '../src/admin/me.js'
import ImportReview from '../src/admin/components/ImportReview.vue'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const c = (v, b, more = {}) => ({ v, conf: 0.9, src: b == null ? [] : [{ b }], ...more })
const row = (i, order, o) => ({ cells: { name: c(`点${i}`, i), addr: c(String(i * 2), i), type: c('float32', i), order }, issues: [], point: { order: o } })
const ROWS = [row(0, c('ABCD', 4), 'ABCD'), row(1, c('ABCD', 4), 'ABCD'), row(2, c('ABCD', 4, { alt: null, flag: ['disagree'] }), 'ABCD'), row(3, c(null, null, { alt: 'ABCD', flag: ['disagree'] }), null)]
const BLOCKS = ['点0', '点1', '点2', '点3', '注：字节序 ABCD'].map((text, i) => ({ page: 3, line: i * 3 + 1, text }))
const P = (r, f, sig = 's') => ({ row: r, field: f, sig })
const CARD = (o = {}) => ({ id: 'order', kind: 'order', case: 'B', read: 'ABCD', by_hand: false, n: 2, rows: [0, 1, 2, 3], agreed: 2, one_side: 2, not_in_text: 0, src: [{ b: 4 }], choices: ['ABCD', 'CDAB', 'BADC', 'DCBA'], allow_blank: false, gsig: 'g1', ...o })
const BLANK = (o = {}) => CARD({ case: 'A', read: null, n: 4, agreed: 0, one_side: 0, src: [], allow_blank: true, ...o })
const REV = (o = {}) => ({ status: 'need_review', rows: ROWS, issues: [], pending: [P(2, 'order'), P(3, 'order'), P(0, 'unit')], errors: [], review: {}, cards: [CARD()], ...o })
const mounted = []
async function open(rev = REV()) {
  api.importReview = vi.fn(async () => rev)
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: ImportReview, props: { job: { id: 31, extracted: { blocks: BLOCKS }, result: { rows: ROWS } } } }] })
  await router.push('/'); await router.isReady()
  mounted.push(mount({ template: '<router-view />' }, { attachTo: document.body, global: { plugins: [router] } })); await settle()
}
const click = async (s) => { $(s).click(); await settle() }
const ok = () => $('order-card-ok')
beforeEach(() => {
  me.value = { role: 'platform_admin', caps: { models: { access: 'rw', scope: 'platform' } }, features: { profile_ai_import: true } }
  Object.assign(api, { reviewImport: vi.fn(async () => REV()), reviewImportCard: vi.fn(async () => REV({ pending: [P(0, 'unit')], cards: [] })), saveImportDraft: vi.fn() })
})
afterEach(() => { mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' })

describe('整表字节序卡', () => {
  test('没有卡（开关关，或响应里没有 cards）就不出', async () => {
    await open(REV({ cards: [] })); expect($('order-card')).toBe(null); expect($('review-summary').textContent).not.toContain('一次确认')
    mounted.pop().unmount(); document.body.innerHTML = ''; const { cards, ...old } = REV(); await open(old); expect(cards).toHaveLength(1); expect($('order-card')).toBe(null)   // eslint-disable-line no-unused-vars
  })
  test('读到一种：写出读到的值、几行一致、出处原文加亮；不预选，没选不能点', async () => {
    await open(); const t = $('order-card-text').textContent
    expect(t).toContain('AI 读到的是 ABCD'); expect(t).toContain('2 行整理两遍都一样'); expect(t).toContain('2 行只有一遍写了')
    expect([...$('order-card-source').querySelectorAll('[data-hot]')].map((e) => e.textContent)).toEqual(['注：字节序 ABCD'])
    expect($('order-card').querySelectorAll('input:checked')).toHaveLength(0); expect(ok().disabled).toBe(true); expect($('order-pick-blank')).toBe(null)
    expect($('review-summary').textContent).toContain('3 处等你核对，其中 2 处在下面的卡片里一次确认'); expect($('order-card-guess')).toBe(null); expect($('order-card-warn').textContent).toBe('')
  })
  test('选读到的：只带 gsig 和值；点完卡片消失、剩下的照旧逐格', async () => {
    await open(); await click('order-pick-ABCD'); expect(ok().textContent).toContain('确认是 ABCD'); expect($('order-card-warn').textContent).toBe(''); await click('order-card-ok')
    expect(api.reviewImportCard).toHaveBeenCalledExactlyOnceWith(31, { id: 'order', gsig: 'g1', v: 'ABCD' }); expect(api.reviewImport).not.toHaveBeenCalled()
    expect($('order-card')).toBe(null); expect($('review-summary').textContent).toContain('1 处等你核对。')
  })
  test('选了别的：按钮写清改几行，并提醒已经写着别的也会改', async () => {
    await open(); await click('order-pick-CDAB'); expect(ok().textContent).toContain('把 4 行都写成 CDAB'); expect($('order-card-warn').textContent).toContain('和 AI 读到的不一样：已经写着别的字节序的 3 行也会改成 CDAB')
    await click('order-card-ok'); expect(api.reviewImportCard).toHaveBeenLastCalledWith(31, { id: 'order', gsig: 'g1', v: 'CDAB' })
  })
  test('读到的值只在另一遍里：选它也会写进去，按钮照实说', async () => {
    const rows = ROWS.map((r) => ({ ...r, cells: { ...r.cells, order: c(null, null, { alt: 'ABCD', flag: ['disagree'] }) }, point: { order: null } }))
    await open(REV({ rows, cards: [CARD({ n: 4, agreed: 0, one_side: 4 })] })); await click('order-pick-ABCD'); expect(ok().textContent).toContain('把 4 行都写成 ABCD'); expect($('order-card-warn').textContent).toBe('')
  })
  test('键盘能选：同一组单选框，各有自己的名字', async () => {
    await open(); const rs = [...$('order-card').querySelectorAll('fieldset input[type=radio]')]
    expect(rs.map((r) => r.labels[0].textContent.trim())).toEqual(['ABCD', 'CDAB', 'BADC', 'DCBA']); expect(new Set(rs.map((r) => r.name)).size).toBe(1); expect($('order-card').querySelector('legend').textContent).toBe('选字节序')
  })
  test('原文没写：多一个「先空着」，发 null', async () => {
    await open(REV({ cards: [BLANK()] })); expect($('order-card-text').textContent).toContain('原文没写'); expect($('order-card-source')).toBe(null); expect($('order-card-nosrc')).toBe(null)
    expect($('order-card').querySelectorAll('input:checked')).toHaveLength(0); expect(ok().disabled).toBe(true)
    await click('order-pick-blank'); expect(ok().textContent).toContain('先空着，这 4 处不再问'); await click('order-card-ok')
    expect(api.reviewImportCard).toHaveBeenLastCalledWith(31, { id: 'order', gsig: 'g1', v: null })
  })
  test('推断的、没出处的、人改出来的都说清楚', async () => {
    await open(REV({ cards: [CARD({ not_in_text: 2, src: [] })] })); expect($('order-card-guess').textContent).toContain('2 处在原文里找不到'); expect($('order-card-nosrc')).not.toBe(null)
    mounted.pop().unmount(); document.body.innerHTML = ''; await open(REV({ cards: [CARD({ by_hand: true, src: [] })] }))
    expect($('order-card-text').textContent).toContain('已经有人改成 ABCD'); expect($('order-card-text').textContent).not.toContain('AI 读到'); expect($('order-card-nosrc')).toBe(null)
  })
  test('人改的、人逐格核对过的、没写的，各说各的，不说成两遍一样', async () => {
    const rs = [row(0, c('CDAB', null, { edited: true }), 'CDAB'), ...[1, 2, 3, 4].map((i) => row(i, c(null, null), null))]
    await open(REV({ rows: rs, cards: [CARD({ read: 'CDAB', by_hand: true, n: 4, rows: [0, 1, 2, 3, 4], agreed: 1, one_side: 0, src: [] })] })); await click('order-pick-ABCD')
    expect($('order-card').textContent).not.toMatch(/两遍(都一样|一致)/); expect($('order-card-text').textContent).toContain('5 个 32 位的点里，1 行是人改的，4 行没写')
    mounted.pop().unmount(); document.body.innerHTML = ''   // 只有一遍写了、逐格核对过两行：标记还在，照旧说只有一遍写了；两遍写法不同但意思一样的不说「只有一遍」
    const half = [0, 1, 2, 3].map((i) => row(i, c('ABCD', 4, { alt: i === 3 ? '大端' : null, flag: ['disagree'] }), 'ABCD'))
    await open(REV({ rows: half, cards: [CARD({ agreed: 2 })] })); expect($('order-card-text').textContent).toContain('3 行只有一遍写了，1 行两遍写法不同、意思一样。'); expect($('order-card-text').textContent).not.toContain('都一样')
  })
  test('AI 读到过、被人改成别的：不说 AI 没读到，请人对着说明书核对；提醒里说的是改过的', async () => {
    const rs = [row(0, c('CDAB', 4, { alt: null, edited: true }), 'CDAB'), ...[1, 2, 3].map((i) => row(i, c(null, null), null))]
    await open(REV({ rows: rs, cards: [CARD({ read: 'CDAB', by_hand: true, n: 3, agreed: 1, one_side: 0, src: [{ b: 4 }] })] }))
    expect($('order-card-source').textContent).toContain('字节序 ABCD'); expect($('order-card-text').textContent).not.toContain('AI'); expect($('order-card-text').textContent).toContain('请对着说明书核对再选')
    await click('order-pick-ABCD'); expect($('order-card-warn').textContent).toContain('和改过的不一样：已经写着别的字节序的 1 行也会改成 ABCD'); expect(ok().textContent).toContain('把 4 行都写成 ABCD')
  })
  test('正在提交：按钮点不了', async () => {
    await open(); await click('order-pick-ABCD'); let done; api.reviewImportCard = vi.fn(() => new Promise((r) => { done = r }))
    await click('order-card-ok'); expect(ok().disabled).toBe(true); done(REV({ cards: [] })); await settle(); expect($('order-card')).toBe(null)
  })
  test('409：重读，卡变了就清掉刚才的选择，请人再看一眼', async () => {
    await open(); await click('order-pick-ABCD')
    api.reviewImportCard = vi.fn(async () => { throw new ApiError(409, '这张卡已变化或已确认过，请刷新', 'conflict') }); api.importReview = vi.fn(async () => REV({ cards: [CARD({ read: 'CDAB', gsig: 'g2' })] }))
    await click('order-card-ok'); expect($('review-error').textContent).toContain('已重新读取，请再看一眼'); expect($('order-card-text').textContent).toContain('CDAB')
    expect($('order-card').querySelectorAll('input:checked')).toHaveLength(0); expect(ok().disabled).toBe(true)
  })
  test('有一行改了没保存：卡先点不了', async () => {
    await open(); await click('order-pick-ABCD'); await click('review-open-0')
    const e = $('cell-name').querySelector('input'); e.value = '改名'; e.dispatchEvent(new Event('input', { bubbles: true })); await settle()
    expect(ok().disabled).toBe(true); expect($('order-card').textContent).toContain('先保存再点')
  })
  test('自定义点合成的整表一条：用现成的按钮确认', async () => {
    const x = { code: 'custom_off', level: 'warn', row: null, field: 'key', msg: '自定义点开关 CUSTOM_POINTS 没开：这份表有 3 个自定义点' }
    const must = { code: 'required_missing', level: 'error', row: null, field: 'key', msg: '必须有标准测点 p_total' }   // 同一字段上必须改的那条没有「核对过了」
    await open(REV({ cards: [], issues: [must, x], errors: [must], pending: [{ row: null, field: 'key', sig: 'k' }] })); expect(document.querySelectorAll('[data-testid=table-ok-key]')).toHaveLength(1); expect($('table-issues').children[0].querySelector('button')).toBe(null)
    await click('table-ok-key')
    expect(api.reviewImport).toHaveBeenCalledWith(31, [{ row: null, field: 'key', sig: 'k' }])
  })
})
