// P2-30b 点表 AI 导入：入口开关、上传对话框、任务页的轮询 / 取消 / 晚到响应、「AI 整理，未实测」标记（真挂载，只 mock 接口）
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig(), fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['model', 'profileImports', 'profileImport', 'uploadProfileImport', 'cancelProfileImport', 'importReview'].map((k) => [k, fw(k)])) } }
})
import { api as realApi, ApiError } from '../src/admin/api.js'
import { me } from '../src/admin/me.js'
import ModelDetail from '../src/admin/views/ModelDetail.vue'
import ProfileImport from '../src/admin/views/ProfileImport.vue'
import { fileProblem, importErrText, importOn, replyLost, sizeText, costText } from '../src/admin/profileImport.js'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const defer = () => { let res, rej; const p = new Promise((a, b) => { res = a; rej = b }); return { p, res, rej } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const meOf = (more = {}) => ({ role: 'platform_admin', caps: { models: { access: 'rw', scope: 'platform' } }, features: { profile_ai_import: true }, ...more })
const JOB = (o = {}) => ({ id: 31, model_id: 7, variant_id: 9, filename: 'a.pdf', size: 2048, scope: null, status: 'uploaded', cost_cny: 0, error: null, created_at: '2026-12-15T10:00:00+08:00', ...o })
const page = (items) => ({ items, page: 1, page_size: 20, total: items.length })
const MODEL = (o = {}) => ({ model: { id: 7, model_no: 'M7', name: '', brand_name: '通用', category_name: '电表', status: 'active', verify: 'manual' }, profiles: [],
  variants: [{ id: 9, code: 'default', name: '全点表', status: 'active', profiles: [{ id: 1, version: 1, status: 'draft', transport: 'modbus', note: '', content: { polls: [], points: [] }, errors: [], ...o.profile }] }], ...o.top })
const mounted = []
async function at(path) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id(\\d+)', name: 'model', component: ModelDetail },
    { path: '/models/:id(\\d+)/imports/:iid(\\d+)', name: 'profile-import', component: ProfileImport }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push(path); await router.isReady()
  const w = mount({ template: '<router-view />' }, { attachTo: document.body, global: { plugins: [router] } }); mounted.push(w)
  await settle(); return router
}
const file = (name = '说明书.pdf', n = 10) => new File([new Uint8Array(n)], name)
async function choose(f) { const e = $('import-file'); Object.defineProperty(e, 'files', { value: [f], configurable: true }); e.dispatchEvent(new Event('change', { bubbles: true })); await settle() }
async function agree() { $('import-agree').checked = true; $('import-agree').dispatchEvent(new Event('change', { bubbles: true })); await settle() }
async function send() { $('import-submit').closest('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); await settle() }
let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined; me.value = meOf()
  Object.assign(api, { model: vi.fn(async () => MODEL()), profileImports: vi.fn(async () => page([])), profileImport: vi.fn(async () => JOB()),
    uploadProfileImport: vi.fn(async () => JOB()), cancelProfileImport: vi.fn(async () => JOB({ status: 'cancelled' })),
    importReview: vi.fn(async () => ({ status: 'need_review', rows: [], issues: [], pending: [], errors: [], review: {} })) })
})
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' })

describe('开关和文案', () => {
  test('只认 features.profile_ai_import === true，而且要是平台管理员', () => {
    expect(importOn(me.value)).toBe(true)
    me.value = meOf({ features: {} }); expect(importOn(me.value)).toBe(false)
    me.value = meOf({ role: 'agent_admin' }); expect(importOn(me.value)).toBe(false)
  })
  test('开关关：型号详情没有入口，也不发请求；任务页只说没开', async () => {
    me.value = meOf({ features: {} }); await at('/models/7')
    expect($('profile-imports')).toBeNull(); expect(api.profileImports).not.toHaveBeenCalled()
    await at('/models/7/imports/31'); expect($('import-off')).toBeTruthy(); expect(api.profileImport).not.toHaveBeenCalled()
  })
  test('本地先拦的文件', () => {
    expect(fileProblem(file('a.xls'))).toMatch('另存为 .xlsx'); expect(fileProblem(file('a.xlsm'))).toMatch('带宏')
    expect(fileProblem(file('a.png'))).toMatch('只收'); expect(fileProblem(file('a.pdf', 0))).toMatch('空的')
    expect(fileProblem({ name: 'a.pdf', size: 9 * 1024 * 1024 })).toMatch('9.0 MB'); expect(fileProblem(file('A.PDF'))).toBe('')
  })
  test('报错原话不被关键词翻译误伤（上限 50 次、code）', () => {
    const msg = '点表 AI 导入今天已传 50 次（全平台每天最多 50 次），明天再传'
    expect(importErrText(new ApiError(429, msg, 'daily_quota_exceeded'))).toBe(msg)
    expect(importErrText(new TypeError('Failed to fetch'))).toMatch('连不上服务器')
    expect(sizeText(482113)).toBe('471 KB'); expect(costText(0.004)).toBe('不到 0.01 元')
  })
  test('型号和版本都显示「AI 整理，未实测」', async () => {
    api.model = vi.fn(async () => MODEL({ top: { ai_mark: 'AI 整理，未实测' }, profile: { ai_mark: 'AI 整理，未实测' } })); await at('/models/7')
    expect($('model-ai-mark').textContent).toBe('AI 整理，未实测'); expect($('profile-ai-mark').textContent).toBe('AI 整理，未实测')
  })
})

describe('上传', () => {
  test('没勾选不能传；传完带着范围、跳到任务页', async () => {
    const r = await at('/models/7'); $('import-new').click(); await settle()
    await choose(file()); expect($('import-submit').disabled).toBe(true)
    await send(); expect(api.uploadProfileImport).not.toHaveBeenCalled()
    $('import-scope').value = ' 12-15 '; $('import-scope').dispatchEvent(new Event('input', { bubbles: true })); await agree(); await send()
    expect(api.uploadProfileImport.mock.calls[0][0]).toEqual({ model_id: 7, variant_id: 9, filename: '说明书.pdf', scope: '12-15' })
    expect(r.currentRoute.value.path).toBe('/models/7/imports/31')
  })
  test('不合格的文件换掉之前选好的；额度用完的原话显示出来、能再试', async () => {
    await at('/models/7'); $('import-new').click(); await settle(); await agree()
    await choose(file()); await choose(file('a.xls')); expect($('import-error').textContent).toMatch('另存为'); expect($('import-submit').disabled).toBe(true)
    api.uploadProfileImport = vi.fn(async () => { throw new ApiError(429, '今日额度已用 9.80 元，明天再传', 'daily_quota_exceeded') })
    await choose(file()); await send(); expect($('import-error').textContent).toMatch('明天再传'); expect($('import-submit').disabled).toBe(false)
  })
  test('范围按文件类型问：pdf 问页、xlsx 问工作表，csv / docx 不问；换文件就清掉', async () => {
    await at('/models/7'); $('import-new').click(); await settle(); expect($('import-scope')).toBeNull()
    await choose(file()); $('import-scope').value = '12-15'; $('import-scope').dispatchEvent(new Event('input', { bubbles: true })); await settle()
    await choose(file('a.xlsx')); expect($('import-scope').placeholder).toMatch('工作表'); expect($('import-scope').value).toBe('')
    await choose(file('a.docx')); expect($('import-scope')).toBeNull()
  })
  test('没收到回复：提醒先看导入记录，并重读一次记录', async () => {
    await at('/models/7'); $('import-new').click(); await settle(); await choose(file()); await agree()
    api.uploadProfileImport = vi.fn(async () => { throw new TypeError('Failed to fetch') }); const n = api.profileImports.mock.calls.length
    await send(); expect($('import-error').textContent).toMatch('可能已经传上去'); expect(api.profileImports.mock.calls.length).toBe(n + 1)
  })
  test('422 是 [{loc, msg}] 时只显示原话，不带字段名；502 和没回复一样处理', async () => {
    const raw = (await vi.importActual('../src/admin/api.js')).api
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ detail: [{ loc: ['body', 'file'], msg: '文件加密了，不收；请去掉密码再传', type: 'value_error' }], code: 'validation_failed' }), { status: 422, headers: { 'content-type': 'application/json' } })))
    const e = await raw.uploadProfileImport({ model_id: 7 }, file()).catch((x) => x); expect(importErrText(e)).toBe('文件加密了，不收；请去掉密码再传')
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"id": 3', { status: 201, headers: { 'content-type': 'application/json' } })))
    expect(replyLost(await raw.uploadProfileImport({ model_id: 7 }, file()).catch((x) => x))).toBe(true)
    expect(replyLost(new ApiError(502, 'HTTP 502'))).toBe(true); expect(replyLost(new ApiError(429, 'x'))).toBe(false)
  })
  test('导入记录先列 5 次，点「全部显示」再要后面的', async () => {
    const all = Array.from({ length: 7 }, (_, i) => JOB({ id: 50 - i })); api.profileImports = vi.fn(async (q) => ({ ...page(all.slice(0, q.page_size)), total: 7 }))
    await at('/models/7'); expect($('import-row-44')).toBeNull(); $('import-more').click(); await settle(); expect($('import-row-44')).toBeTruthy(); expect($('import-more')).toBeNull()
  })
  test('请求体是文件本身，confirm 在查询串里', async () => {
    const f = file(), fetch = vi.fn(async () => new Response(JSON.stringify(JOB()), { status: 201, headers: { 'content-type': 'application/json' } })); vi.stubGlobal('fetch', fetch)
    const { api: raw } = await vi.importActual('../src/admin/api.js'); expect(realApi).not.toBe(raw)
    await raw.uploadProfileImport({ model_id: 7, variant_id: 9, filename: 'a&b.pdf', scope: '' }, f)
    const [url, o] = fetch.mock.calls[0], q = new URL(url, 'http://x').searchParams
    expect([q.get('confirm'), q.get('filename'), q.has('scope'), o.body, o.headers['Content-Type']]).toEqual(['true', 'a&b.pdf', false, f, 'application/octet-stream'])
  })
})

describe('任务页', () => {
  test('整理中只查列表；变成等核对后读一次详情、不再查', async () => {
    vi.useFakeTimers(); let st = 'running'
    api.profileImport = vi.fn(async () => JOB({ status: st, result: st === 'need_review' ? { rows: [{}, {}] } : null })); api.profileImports = vi.fn(async () => page([JOB({ status: st })]))
    await at('/models/7/imports/31'); expect($('import-waiting')).toBeTruthy()
    await vi.advanceTimersByTimeAsync(3100); await settle(); expect(api.profileImports).toHaveBeenCalledTimes(1); expect(api.profileImport).toHaveBeenCalledTimes(1)
    st = 'need_review'; await vi.advanceTimersByTimeAsync(3100); await settle()
    expect($('import-review')).toBeTruthy(); expect(api.profileImport).toHaveBeenCalledTimes(2)
    const n = api.profileImports.mock.calls.length; await vi.advanceTimersByTimeAsync(20000); expect(api.profileImports.mock.calls.length).toBe(n)
  })
  test('查状态出错：提示在重试，恢复后提示消失', async () => {
    vi.useFakeTimers(); let bad = true
    api.profileImports = vi.fn(async () => { if (bad) throw new TypeError('x'); return page([JOB()]) })
    await at('/models/7/imports/31'); await vi.advanceTimersByTimeAsync(3100); await settle(); expect($('import-stale')).toBeTruthy()
    bad = false; await vi.advanceTimersByTimeAsync(5000); await settle(); expect($('import-stale')).toBeNull()
  })
  test('查状态时会话过期：停下并说原因，不再重试', async () => {
    vi.useFakeTimers(); api.profileImports = vi.fn(async () => { throw new ApiError(401, 'not authenticated', 'not_authenticated') })
    await at('/models/7/imports/31'); await vi.advanceTimersByTimeAsync(3100); await settle(); expect($('import-load-error').textContent).toMatch('重新登录')
    await vi.advanceTimersByTimeAsync(60000); expect(api.profileImports).toHaveBeenCalledTimes(1)
  })
  test('换到另一个任务后，前一个晚到的详情不覆盖', async () => {
    const slow = defer(); api.profileImport = vi.fn((id) => (id === 31 ? slow.p : Promise.resolve(JOB({ id, filename: 'b.pdf', status: 'saved' }))))
    const r = await at('/models/7/imports/31'); await r.push('/models/7/imports/32'); await settle()
    slow.res(JOB({ filename: 'late.pdf' })); await settle(); expect($('import-page').textContent).toMatch('b.pdf'); expect($('import-page').textContent).not.toMatch('late.pdf')
  })
  test('地址里的型号和任务对不上：不显示任务', async () => {
    await at('/models/8/imports/31'); expect($('import-load-error').textContent).toMatch('没有这次导入'); expect($('import-cancel')).toBeNull()
  })
  test('失败显示原因，不能取消', async () => {
    api.profileImport = vi.fn(async () => JOB({ status: 'failed', error: '没有整理出测点' })); await at('/models/7/imports/31')
    expect($('import-failed').textContent).toMatch('没有整理出测点'); expect($('import-cancel')).toBeNull()
  })
  test('取消要确认；别人先存了草稿（409）→ 说明原因并刷新状态', async () => {
    await at('/models/7/imports/31'); $('import-cancel').click(); await settle(); expect(api.cancelProfileImport).not.toHaveBeenCalled()
    api.cancelProfileImport = vi.fn(async () => { throw new ApiError(409, '任务已是 saved，不能取消', 'conflict') }); api.profileImport = vi.fn(async () => JOB({ status: 'saved' }))
    $('import-cancel-ok').click(); await settle(); expect($('import-saved')).toBeTruthy(); expect($('import-cancel-dialog').textContent).toMatch('任务已是「已存草稿」，不能取消')
  })
  test('取消还没回来时轮询重读了详情：取消成功后照样显示已取消', async () => {
    vi.useFakeTimers(); let st = 'running'; const c = defer()
    api.profileImport = vi.fn(async () => JOB({ status: st })); api.profileImports = vi.fn(async () => page([JOB({ status: st })])); api.cancelProfileImport = vi.fn(() => c.p)
    await at('/models/7/imports/31'); $('import-cancel').click(); await settle(); $('import-cancel-ok').click(); await settle()
    st = 'need_review'; await vi.advanceTimersByTimeAsync(3100); await settle(); expect($('import-review')).toBeTruthy()
    st = 'cancelled'; c.res(JOB({ status: st })); await settle(); expect($('import-status').textContent).toBe('已取消')
    expect($('import-cancel-dialog')?.dataset.state ?? 'closed').toBe('closed')   // 假时钟下退场动画不收尾，看状态
  })
})
