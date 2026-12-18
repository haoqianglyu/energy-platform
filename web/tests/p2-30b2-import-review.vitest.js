// P2-30b-2 点表 AI 导入：左右对照、逐格核对 / 修改、不导入、存草稿、409、晚到响应（真挂载，只 mock 接口）
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig(), fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['profileImport', 'profileImports', 'importReview', 'reviewImport', 'saveImportDraft', 'cancelProfileImport'].map((k) => [k, fw(k)])) } }
})
import { ApiError } from '../src/admin/api.js'
import { me } from '../src/admin/me.js'
import ProfileImport from '../src/admin/views/ProfileImport.vue'
import { contextLines, editValue, flagText, sourceLines } from '../src/admin/importReview.js'
import { isChoice, setChoice, valOf } from './choice-helper.js'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const defer = () => { let res, rej; const p = new Promise((a, b) => { res = a; rej = b }); return { p, res, rej } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const c = (v, b, more = {}) => ({ v, conf: 0.9, src: b == null ? [] : [{ b }], ...more })
const row = (name, b, more = {}) => ({ cells: { name: c(name, b), key: c('u_a', b), addr: c('0x0000', b), type: c('uint16', b), scale: c(0.1, b), unit: c('V', b), rw: c('r', 0), ...more } })
const RAW = [row('电压', 1), row('电流', 2, { scale: c(0.01, 2, { flag: ['disagree'], alt: 0.001, alt_src: [{ b: 3 }] }), unit: c('A', 2, { flag: ['low_conf'] }) })]
const BLOCKS = ['表头', '0 电压', '1 电流', '1 电流 0.001'].map((text, i) => ({ page: 3, line: i + 1, text }))
const P = (f, sig = `s-${f}`, r = 1) => ({ row: r, field: f, sig })
const REV = (o = {}) => ({ status: 'need_review', rows: RAW.map((r) => ({ ...r, issues: [], point: {} })), issues: [], pending: [P('scale'), P('unit')], errors: [], review: {}, ...o })
const JOB = (o = {}) => ({ id: 31, model_id: 7, variant_id: 9, filename: 'a.pdf', size: 2048, status: 'need_review', created_at: '2026-12-15T10:00:00+08:00', extracted: { blocks: BLOCKS }, result: { rows: RAW }, ...o })
const mounted = []; let router
async function open() {
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id(\\d+)/imports/:iid(\\d+)', name: 'profile-import', component: ProfileImport }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/models/7/imports/31'); await router.isReady()
  mounted.push(mount({ template: '<router-view />' }, { attachTo: document.body, global: { plugins: [router] } })); await settle()
}
const click = async (s) => { $(s).click(); await settle() }
const type = async (f, v) => { const e = $(`cell-${f}`).querySelector('input, [data-slot=select-trigger]'); if (isChoice(e)) setChoice(e, v); else { e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })) } await settle() }
const submit = async (s) => { $(s).closest('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); await settle() }
beforeEach(() => {
  me.value = { role: 'platform_admin', caps: { models: { access: 'rw', scope: 'platform' } }, features: { profile_ai_import: true } }
  Object.assign(api, { profileImport: vi.fn(async () => JOB()), profileImports: vi.fn(), importReview: vi.fn(async () => REV()), reviewImport: vi.fn(async () => REV({ pending: [] })), saveImportDraft: vi.fn(async () => JOB({ status: 'saved', profile_id: 5 })), cancelProfileImport: vi.fn() })
})
afterEach(() => { vi.unstubAllGlobals(); mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' })

describe('纯函数', () => {
  test('改值：没改 = 不发，清空 = null，倍率按数字发，别的照原样', () => {
    expect(editValue('scale', '0.1', 0.1)).toBeUndefined(); expect(editValue('scale', ' 0.01 ', 0.1)).toBe(0.01); expect(editValue('scale', '1/10', 0.1)).toBe('1/10')
    expect(editValue('addr', '0010', '0x0')).toBe('0010'); expect(editValue('order', '', 'ABCD')).toBeNull(); expect(editValue('order', '', null)).toBeUndefined()
  })
  test('表格一行的几格合成一行原文；出处前后各带一行，不连着的标出来', () => {
    const s = sourceLines([...[1, 1, 2, 3, 4, 5, 6, 7].map((r, i) => ({ sheet: '表A', row: r, col: i, text: `t${i}` }))])
    expect(s.lines[0]).toEqual({ at: '表A 第 1 行', cells: [{ b: 0, text: 't0' }, { b: 1, text: 't1' }] })
    const l = contextLines(s, { cells: { name: c('x', 0), addr: c('y', 6) } }); expect(l.map((x) => [x.at.slice(-4), x.gap])).toEqual([['第 1 ', false], ['第 2 ', false], ['第 5 ', true], ['第 6 ', false], ['第 7 ', false]].map(([a, g]) => [`${a}行`.slice(-4), g]))
    expect(sourceLines(null).lines).toEqual([])
  })
  test('AI 标的疑点说清楚另一遍是什么', () => { expect(flagText({ flag: ['disagree'], alt: null })[0]).toMatch('「空」'); expect(flagText({})).toEqual([]) })
})

describe('核对', () => {
  test('AI 漏掉的行：上面写着漏了几行，点开说明是照抄原文；改过地址或不导入就不再算', async () => {
    const lost = row('电流 0.001', 3, { addr: c('1', 3, { flag: ['missed'] }) }), rev = (r) => REV({ rows: [RAW[0], r].map((x) => ({ ...x, issues: [], point: {} })), pending: [P('addr')] })
    api.importReview = vi.fn(async () => rev(lost)); await open()
    expect($('review-missed').textContent).toContain('漏了 1 行'); await click('review-open-1'); expect($('cell-addr').textContent).toContain('照抄的是原文')
    api.reviewImport = vi.fn(async () => rev(row('电流', 3))); await type('addr', '2'); await submit('row-save'); expect($('review-missed')).toBe(null)
  })
  test('漏的行补全、核对过了：标记还在，上面不再提', async () => {
    const lost = { ...row('电流', 3, { addr: c('1', 3, { flag: ['missed'] }) }), issues: [], point: {} }
    api.importReview = vi.fn(async () => REV({ rows: [lost], pending: [] })); await open()
    expect($('review-row-0').dataset.state).toBe('ok'); expect($('review-missed')).toBe(null)
  })
  test('点开一行：原文对上、出处加亮；点到某一格只亮那一格的（含另一遍的出处）', async () => {
    await open(); expect($('review-row-0').dataset.state).toBe('ok'); expect($('review-row-1').dataset.state).toBe('pending')
    await click('review-open-1'); const hot = () => [...$('source').querySelectorAll('[data-hot]')].map((e) => e.textContent)
    expect(hot()).toEqual(['表头', '1 电流', '1 电流 0.001'])
    $('cell-addr').dispatchEvent(new Event('focusin', { bubbles: true })); await settle(); expect(hot()).toEqual(['1 电流'])
  })
  test('不用核对的格：值和「把握不大」照样看得到（灰字，没有核对按钮）；要核对的是提醒色', async () => {
    const r = { ...row('电流', 2, { type: c('uint16', 2, { flag: ['low_conf'] }), unit: c('A', 2, { flag: ['low_conf'] }) }), issues: [], point: {} }
    api.importReview = vi.fn(async () => REV({ rows: [r], pending: [P('unit', 's', 0)] })); await open(); await click('review-open-0')
    const tip = (f) => [...$(`cell-${f}`).querySelectorAll('span')].find((e) => e.textContent === 'AI 把握不大').className
    expect(valOf($('cell-type').querySelector('[data-slot=select-trigger]'))).toBe('uint16'); expect(tip('type')).toContain('text-muted-foreground'); expect($('ok-type')).toBe(null)
    expect(tip('unit')).toContain('--ui-warning'); expect($('ok-unit')).not.toBe(null)
  })
  test('核对一格带着看到的签名；一行几处可以一起核对', async () => {
    await open(); await click('review-open-1'); await click('ok-scale'); expect(api.reviewImport).toHaveBeenLastCalledWith(31, [P('scale')])
    expect($('review-row-1').dataset.state).toBe('ok'); api.importReview = vi.fn(async () => REV())
    mounted.pop().unmount(); document.body.innerHTML = ''; await open(); await click('review-open-1'); await click('row-ok'); expect(api.reviewImport).toHaveBeenLastCalledWith(31, [P('scale'), P('unit')])
  })
  test('改值只发改过的格；没保存时不能核对、不能存草稿', async () => {
    await open(); await click('review-open-1'); await click('alt-scale'); expect($('ok-unit').disabled).toBe(true); expect($('review-blocked').textContent).toMatch('还没保存')
    await submit('row-save'); expect(api.reviewImport).toHaveBeenCalledWith(31, [{ row: 1, field: 'scale', v: 0.001 }])
  })
  test('有没保存的修改：换行、离开页面都先问，不放弃就留着', async () => {
    const ask = vi.fn(() => false); vi.stubGlobal('confirm', ask); window.confirm = ask
    await open(); await click('review-open-1'); await type('name', '新名字'); await click('review-open-0')
    expect($('review-detail-1')).toBeTruthy(); await router.push('/models/7'); await settle(); expect(router.currentRoute.value.path).toBe('/models/7/imports/31'); expect(ask).toHaveBeenCalledTimes(2)
    ask.mockReturnValue(true); await click('review-open-0'); expect($('review-detail-0')).toBeTruthy()
  })
  test('409：重读一遍并说明，不把旧签名当成核对过', async () => {
    await open(); await click('review-open-1'); api.reviewImport = vi.fn(async () => { throw new ApiError(409, '第 1 格已变化或已不再标黄，请刷新', 'conflict') })
    api.importReview = vi.fn(async () => REV({ pending: [P('scale', 'new')] })); await click('ok-scale')
    expect($('review-error').textContent).toMatch('请再看一眼'); api.reviewImport = vi.fn(async () => REV({ pending: [] })); await click('ok-scale')
    expect(api.reviewImport).toHaveBeenCalledWith(31, [P('scale', 'new')])
  })
  test('409 重读后：没动过的格跟着别人的新值走，不算我改的；我动过的格撞上别人改的要说出来', async () => {
    const other = { ...RAW[1], issues: [], point: {}, cells: { ...RAW[1].cells, scale: c(0.001, 2), name: c('别人改的', 2) } }
    await open(); await click('review-open-1'); api.importReview = vi.fn(async () => REV({ rows: [REV().rows[0], other], pending: [P('unit', 'n')] }))
    api.reviewImport = vi.fn(async () => { throw new ApiError(409, 'x', 'conflict') }); await click('ok-unit')
    expect($('cell-scale').querySelector('input').value).toBe('0.001'); expect($('ok-unit').disabled).toBe(false); expect($('row-save').disabled).toBe(true)
    await type('name', '我改的'); await submit('row-save'); expect(api.reviewImport).toHaveBeenLastCalledWith(31, [{ row: 1, field: 'name', v: '我改的' }])
    other.cells.name = c('又改了', 2); await submit('row-save'); expect($('clash-name').textContent).toMatch('又改了'); expect($('cell-name').querySelector('input').value).toBe('我改的')
  })
  test('重新读取也失败时不说「已重新读取」；报错就在那一行里', async () => {
    await open(); await click('review-open-1'); api.reviewImport = vi.fn(async () => { throw new ApiError(502, 'x') }); api.importReview = vi.fn(async () => { throw new ApiError(502, 'x') })
    await click('ok-unit'); expect($('review-detail-1').querySelector('[data-testid=review-error]').textContent).toMatch('也没成功')
    api.reviewImport = vi.fn(async () => REV({ pending: [] })); await click('row-drop'); expect(api.reviewImport).not.toHaveBeenCalled()   // 旧结果上不许改
    api.importReview = vi.fn(async () => REV()); await click('row-drop'); expect(api.reviewImport).not.toHaveBeenCalled(); expect($('review-error').textContent).toMatch('请看一眼再点')
    await click('row-drop'); expect(api.reviewImport).toHaveBeenCalledWith(31, [{ row: 1, field: 'rw', v: 'w' }])
  })
  test('存草稿被拒、重读也失败：旧结果不能再存，重新读取成功后才行', async () => {
    api.importReview = vi.fn(async () => REV({ pending: [], errors: [] })); await open(); expect($('review-save').disabled).toBe(false)
    const good = api.importReview; api.saveImportDraft = vi.fn(async () => { throw new ApiError(502, 'x') }); api.importReview = vi.fn(async () => { throw new ApiError(502, 'x') })
    await submit('review-save'); expect($('review-save').disabled).toBe(true); expect($('review-blocked').textContent).toMatch('没读出来')
    api.importReview = good; await click('review-reload'); expect($('review-save').disabled).toBe(false); expect($('review-error')).toBeNull()
  })
  test('下拉里没有的值（另一遍写的 UINT32）点「改用另一遍的」也选得中', async () => {
    api.importReview = vi.fn(async () => REV({ rows: [REV().rows[0], { ...row('x', 2, { type: c('uint16', 2, { flag: ['disagree'], alt: 'UINT32' }) }), issues: [], point: {} }] }))
    await open(); await click('review-open-1'); await click('alt-type'); expect(valOf($('cell-type').querySelector('[data-slot=select-trigger]'))).toBe('UINT32')
  })
  test('有没保存的修改时刷新页面会拦，没有就不拦', async () => {
    const fire = () => { const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented }
    await open(); await click('review-open-1'); expect(fire()).toBe(false); await type('name', 'n'); expect(fire()).toBe(true)
    mounted.pop().unmount(); expect(fire()).toBe(false)
  })
  test('字节序不止一种：核对过也不说可以存，说明要先改', async () => {
    api.importReview = vi.fn(async () => REV({ pending: [], issues: [{ code: 'order_mixed', level: 'warn', row: null, field: 'order', msg: 'm' }] })); await open()
    expect($('review-blocked').textContent).toMatch('同一种'); expect($('review-summary').textContent).not.toMatch('可以存草稿'); expect($('review-save').disabled).toBe(true)
  })
  test('出处再多也全列出来', () => {
    const s = sourceLines(Array.from({ length: 40 }, (_, i) => ({ page: 1, line: i + 1, text: `${i}` })))
    expect(contextLines(s, { cells: { name: { src: Array.from({ length: 30 }, (_, b) => ({ b })) } } }, 14).length).toBe(30)
  })
  test('409 而且任务已被别人存了草稿：切到「已存草稿」', async () => {
    await open(); await click('review-open-1'); api.reviewImport = vi.fn(async () => { throw new ApiError(409, '任务是 saved', 'conflict') })
    api.importReview = vi.fn(async () => REV({ status: 'saved' })); api.profileImport = vi.fn(async () => JOB({ status: 'saved', profile_id: 5 })); await click('ok-scale')
    expect($('import-saved')).toBeTruthy(); expect($('import-review')).toBeNull()
  })
  test('不导入 = 读写改成只写；恢复 = 改回 AI 整理的原值', async () => {
    await open(); await click('review-open-1')
    const skip = { ...RAW[1], cells: { ...RAW[1].cells, rw: { v: 'w', edited: true } }, issues: [{ code: 'write_only', level: 'skip', row: 1, field: 'rw', msg: '写寄存器，不导入' }], point: null }
    api.reviewImport = vi.fn(async () => REV({ rows: [REV().rows[0], skip], pending: [] })); await click('row-drop')
    expect(api.reviewImport).toHaveBeenCalledWith(31, [{ row: 1, field: 'rw', v: 'w' }]); expect($('cell-rw').textContent).toMatch('你选了不导入这一行'); expect($('review-summary').textContent).toMatch('导入 1 行')
    await click('row-restore'); expect(api.reviewImport).toHaveBeenLastCalledWith(31, [{ row: 1, field: 'rw', v: 'r' }])
  })
  test('恢复导入：有记录就用不导入之前的值；刷新过页面用 AI 的原值，原值是只写的写法按只读', async () => {
    const at = (rw, o = {}) => ({ ...RAW[1], cells: { ...RAW[1].cells, rw: c(rw, 0, o) }, issues: [], point: null }), rev = (r) => REV({ rows: [REV().rows[0], r], pending: [] })
    api.importReview = vi.fn(async () => rev(at('rw', { edited: true }))); api.reviewImport = vi.fn(async () => rev(at('w', { edited: true })))
    await open(); await click('review-open-1'); await click('row-drop'); expect($('restore-hint')).toBeNull(); await click('row-restore')
    expect(api.reviewImport).toHaveBeenLastCalledWith(31, [{ row: 1, field: 'rw', v: 'rw' }]); mounted.pop().unmount()
    api.profileImport = vi.fn(async () => JOB({ result: { rows: [RAW[0], at('只写')] } })); api.importReview = vi.fn(async () => rev(at('w', { edited: true })))
    await open(); await click('review-open-1'); expect($('restore-hint')).toBeTruthy(); await click('row-restore'); expect(api.reviewImport).toHaveBeenLastCalledWith(31, [{ row: 1, field: 'rw', v: 'r' }])
  })
  test('自己存的 0.10 丢了回复、重读到 0.1：不说是别人改的', async () => {
    await open(); await click('review-open-1'); await type('scale', '0.10'); api.reviewImport = vi.fn(async () => { throw new ApiError(502, 'x') })
    api.importReview = vi.fn(async () => REV({ rows: [REV().rows[0], { ...RAW[1], cells: { ...RAW[1].cells, scale: c(0.1, 2) }, issues: [], point: {} }] })); await submit('row-save')
    expect($('clash-scale')).toBeNull(); expect($('row-save').disabled).toBe(true)
  })
  test('「下一处」滚到那一行', async () => {
    const f = vi.fn(); await open(); document.getElementById('review-li-1').scrollIntoView = f; await click('review-next'); expect($('review-detail-1')).toBeTruthy(); expect(f).toHaveBeenCalled()
  })
  test('存草稿 422 会重读，新问题马上看得到', async () => {
    api.importReview = vi.fn(async () => REV({ pending: [] })); await open(); api.saveImportDraft = vi.fn(async () => { throw new ApiError(422, 'x') })
    api.importReview = vi.fn(async () => REV({ pending: [], errors: [{ code: 'k', level: 'error', row: 0, field: 'key', msg: 'm' }] })); await submit('review-save'); expect($('review-blocked').textContent).toMatch('1 处必须改')
  })
  test('整张表的问题：提示类能核对，必须改的没有核对按钮', async () => {
    const t = (level, field) => ({ code: level, level, row: null, field, msg: 'm' })
    api.importReview = vi.fn(async () => REV({ issues: [t('warn', 'addr'), t('error', 'key')], pending: [{ row: null, field: 'addr', sig: 'q' }], errors: [t('error', 'key')] })); await open()
    expect($('table-ok-key')).toBeNull(); await click('table-ok-addr'); expect(api.reviewImport).toHaveBeenCalledWith(31, [{ row: null, field: 'addr', sig: 'q' }])
  })
  test('上一个请求没回来时不再发；离开后晚到的「已存草稿」不再去读任务', async () => {
    const d = defer(); await open(); await click('review-open-1'); api.reviewImport = vi.fn(() => d.p); $('ok-scale').click(); $('ok-unit').click(); await settle()
    expect(api.reviewImport).toHaveBeenCalledTimes(1); await router.push('/models/7'); await settle(); const n = api.profileImport.mock.calls.length
    d.res(REV({ status: 'saved' })); await settle(); expect(api.profileImport.mock.calls.length).toBe(n)
  })
})

describe('存草稿', () => {
  test('没核对完不能存；核对完带着说明存，跳去看那一版', async () => {
    await open(); expect($('review-save').disabled).toBe(true); await submit('review-save'); expect(api.saveImportDraft).not.toHaveBeenCalled()
    await click('review-open-1'); await click('row-ok'); const i = document.getElementById('review-note'); i.value = ' V2.1 '; i.dispatchEvent(new Event('input', { bubbles: true })); await settle()
    api.profileImport = vi.fn(async () => JOB({ status: 'saved', profile_id: 5 })); await submit('review-save'); expect(api.saveImportDraft).toHaveBeenCalledWith(31, 'V2.1')
    await click('import-to-draft'); expect(router.currentRoute.value.fullPath).toBe('/models/7?profile=5')
  })
  test('后端 422（字节序不止一种）：原话显示，留在核对页', async () => {
    api.importReview = vi.fn(async () => REV({ pending: [] })); api.saveImportDraft = vi.fn(async () => { throw new ApiError(422, '字节序不止一种（ABCD / CDAB），一份点表只能有一种') })
    await open(); await submit('review-save'); expect($('review-error').textContent).toMatch('字节序不止一种'); expect($('review-save').disabled).toBe(false)
  })
})
