// P2-10 型号提交公共库（前端）。开关 MODEL_REVIEW 只认 /api/admin/me 的 features.model_review === true，另要 agent_models。真挂载组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { toast } from 'vue-sonner'
import { createRouter, createMemoryHistory } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({})), NAMES = ['model', 'modelSubmissions', 'submitModel', 'withdrawSubmission', 'copyModel']
vi.mock('../src/admin/api.js', async (orig) => { const m = await orig(); return { ...m, api: { ...m.api, ...Object.fromEntries(NAMES.map((k) => [k, (...a) => api[k](...a)])) } } })
import { ApiError } from '../src/admin/api.js'
import { me } from '../src/admin/me.js'
import ModelDetail from '../src/admin/views/ModelDetail.vue'
import { LOST_POLL, reviewErrText, reviewOn } from '../src/admin/modelReview.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const click = async (t) => { const e = $(t); expect(e, t).not.toBeNull(); e.click(); await settle() }
const shown = (t) => !!$(t) && $(t).dataset.state !== 'closed'   // 关掉的弹窗在 jsdom 里可能还留着（等收起动画）
const MINE = { visibility: 'private', mine: true, owner_id: 2 }, PUB = { visibility: 'public', mine: false, owner_id: null }
const PROF = { id: 3, variant_id: 2, version: 1, status: 'published', transport: 'modbus', published_at: '2026-12-01T00:00:00Z', content: { polls: [], points: [], alarms: [] }, errors: [] }
const detail = (x, profiles = [PROF]) => ({ model: { id: 7, category_code: 'power_meter', category_name: '电表', brand_id: 1, brand_name: '正泰', model_no: 'XN-50', name: '', status: 'active', verify: 'manual', twin_template: null, note: '', ...x },
  variants: [{ id: 2, code: 'default', name: '默认', profiles }], profiles })
const sub = (status, x) => ({ id: 11, model_id: 7, status, submitted_at: '2026-12-15T01:00:00Z', reviewed_at: null, review_comment: '', problems: [], ...x })
const mounted = []
let router, anim
async function open(x, subs, { features = { agent_models: true, model_review: true }, role = 'agent_admin', profiles } = {}) {
  while (mounted.length) mounted.pop().unmount()
  me.value = { ...fixtureMe(role), features }
  api.model = vi.fn(async () => detail(x, profiles)); api.modelSubmissions = vi.fn(async () => ({ items: subs, total: subs.length }))
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', name: 'model', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/models/7'); await router.isReady()
  mounted.push(mount(ModelDetail, { attachTo: document.body, global: { plugins: [router] } })); await settle()
}
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = '' })

describe('服务商提交型号到公共库', () => {
  test('开关关、平台账号：不出提交和复制，也不请求提交记录', async () => {
    for (const o of [{ features: { agent_models: true } }, { features: { model_review: true } }, { role: 'platform_admin' }]) {
      for (const x of [MINE, PUB]) {
        await open(x, [], o)
        expect([$('submission'), $('model-copy'), api.modelSubmissions.mock.calls.length]).toEqual([null, null, 0])
      }
    }
    expect(reviewOn({ features: { model_review: true } })).toBe(false)
  })
  test('提交：先确认；检查没过列出原因，过了变待审核并收起编辑入口；撤回后能再改', async () => {
    await open(MINE, [])
    expect($('model-edit')).not.toBeNull()
    api.submitModel = vi.fn(async () => sub('need_fix', { problems: ['没写量程', '没写出处'] }))
    await click('sub-submit'); expect(api.submitModel).not.toHaveBeenCalled(); expect($('sub-dialog').textContent).toContain('备注也会公开')
    await click('sub-ok')
    expect(api.submitModel.mock.calls).toEqual([[7]]); expect([...$('sub-problems').children].map((e) => e.textContent)).toEqual(['没写量程', '没写出处']); expect($('model-edit')).not.toBeNull()
    api.submitModel = async () => sub('pending'); await click('sub-submit'); await click('sub-ok')
    expect($('sub-status').textContent).toBe('待审核'); expect([$('model-edit'), $('variant-new'), $('retire'), $('sub-submit')]).toEqual([null, null, null, null])
    api.withdrawSubmission = vi.fn(async () => sub('withdrawn')); await click('sub-withdraw'); await click('sub-ok')
    expect(api.withdrawSubmission.mock.calls).toEqual([[11]]); expect($('model-edit')).not.toBeNull(); expect($('sub-submit')).not.toBeNull()
  })
  test('报错先重读提交记录：状态变了关掉对话框，没变的原话留在对话框里', async () => {
    await open(MINE, [])
    api.submitModel = async () => { throw new ApiError(409, '这个型号已经在待审核了', 'already_exists') }; api.modelSubmissions = vi.fn(async () => ({ items: [sub('pending')], total: 1 }))
    await click('sub-submit'); await click('sub-ok')
    expect(shown('sub-dialog')).toBe(false); expect($('sub-status').textContent).toBe('待审核')
    expect(reviewErrText(new ApiError(503, '实测数据没查完，请过几分钟再提交', 'service_unavailable'))).toContain('没查完'); expect(reviewErrText(new TypeError('x'))).toContain('没收到')
    for (const c of [502, 503]) expect(reviewErrText(new ApiError(c, `HTTP ${c}`))).toContain('没收到')
  })
  test('平台刚通过时点撤回（403）、提交没收到回复：重读后显示真实状态', async () => {
    await open(MINE, [sub('pending')])
    api.withdrawSubmission = async () => { throw new ApiError(403, '只能撤回自己的提交', 'out_of_scope') }
    api.modelSubmissions = async () => ({ items: [sub('approved', { reviewed_at: '2026-12-15T02:00:00Z' })] }); api.model = vi.fn(async () => detail(PUB))
    await click('sub-withdraw'); await click('sub-ok')
    expect([shown('sub-dialog'), $('submission'), !!$('sub-approved'), !!$('model-copy')]).toEqual([false, null, true, true])
    await open(MINE, [])
    api.submitModel = vi.fn(async () => { throw new TypeError('network') })
    await click('sub-submit')
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    const tick = async (n) => { for (let i = 0; i < n; i++) await vi.advanceTimersByTimeAsync(LOST_POLL.ms) }
    try {
      $('sub-ok').click(); await tick(2)   // 还没有记录：后台可能还在检查，接着查，不让再交
      expect([$('sub-ok').disabled, $('sub-ok').textContent]).toEqual([true, '没收到回复，正在查结果…'])
      api.modelSubmissions = async () => ({ items: [sub('need_fix', { problems: ['没写量程'] })] }); await tick(1)
      expect([shown('sub-dialog'), $('sub-problems').textContent, api.submitModel.mock.calls.length]).toEqual([false, '没写量程', 1])
      api.modelSubmissions = async () => ({ items: [sub('need_fix', { problems: ['没写量程'] })] }); $('sub-submit').click(); await tick(1)
      $('sub-ok').click(); await tick(LOST_POLL.total / LOST_POLL.ms + 1)   // 一直没查到新的记录：可以再试
      expect([$('sub-ok').disabled, $('sub-dialog').textContent.includes('也没查到这次提交')]).toEqual([false, true])
    } finally { vi.useRealTimers() }
    expect(LOST_POLL.total).toBeGreaterThan(30000)
  })
  test('提交的回复断了、记录也读不出来：不让重交，只能再查一次；读记录有时限', async () => {
    await open(MINE, []); expect(api.modelSubmissions.mock.calls[0][1].signal).toBeInstanceOf(AbortSignal)
    api.submitModel = vi.fn(async () => null); api.modelSubmissions = async () => { throw new TypeError('network') }   // 201 但正文断了
    await click('sub-submit')
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    try { $('sub-ok').click(); for (let i = 0; i < LOST_POLL.total / LOST_POLL.ms; i++) { expect([shown('sub-dialog'), $('sub-ok').disabled]).toEqual([true, i > 0]); await vi.advanceTimersByTimeAsync(LOST_POLL.ms) } } finally { vi.useRealTimers() }
    await settle(); expect([$('sub-ok').textContent, $('sub-ok').disabled, $('sub-dialog').textContent.includes('不知道交上了没有')]).toEqual(['再查一次', false, true])
    await click('sub-ok'); expect($('sub-ok').textContent).toBe('再查一次')
    api.modelSubmissions = async () => ({ items: [sub('pending')] }); await click('sub-ok')
    expect([shown('sub-dialog'), $('sub-status').textContent, api.submitModel.mock.calls.length]).toEqual([false, '待审核', 1])
  })
  test('每次重读都等到超时：按总时长收尾，不会一直锁着', async () => {
    await open(MINE, []); api.submitModel = async () => { throw new TypeError('network') }
    await click('sub-submit'); vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    try {
      const limit = vi.spyOn(AbortSignal, 'timeout').mockImplementation((ms) => ({ ms }))   // 假时钟管不到真的 AbortSignal.timeout
      api.modelSubmissions = (_, { signal }) => new Promise((ok, no) => { setTimeout(() => no(new TypeError('timeout')), signal.ms) })
      $('sub-ok').click(); await vi.advanceTimersByTimeAsync(30000); expect($('sub-ok').disabled).toBe(true)
      await vi.advanceTimersByTimeAsync(LOST_POLL.total - 30000); limit.mockRestore(); expect([$('sub-ok').textContent, $('sub-ok').disabled]).toEqual(['再查一次', false])
    } finally { vi.useRealTimers() }
  })
  test('太频繁（429）也重读记录；撤回没收到回复说再试一次', async () => {
    await open(MINE, [])
    api.submitModel = async () => { throw new ApiError(429, '提交太频繁', 'rate_limited') }; api.modelSubmissions = async () => ({ items: [sub('need_fix', { problems: ['没写量程'] })] })
    await click('sub-submit'); await click('sub-ok'); expect([shown('sub-dialog'), $('sub-problems').textContent]).toEqual([false, '没写量程'])
    await open(MINE, [sub('pending')]); api.withdrawSubmission = async () => { throw new TypeError('network') }
    await click('sub-withdraw'); await click('sub-ok'); expect($('sub-dialog').textContent).toContain('没收到服务器的回复，请再试一次')
  })
  test('提交、撤回的回复在切型号之后才到：不提示，也不盖新型号的状态', async () => {
    for (const [kind, subs, done] of [['submit', [], 'pending'], ['withdraw', [sub('pending')], 'withdrawn']]) {
      await open(MINE, subs)
      let reply; api[kind === 'submit' ? 'submitModel' : 'withdrawSubmission'] = () => new Promise((f) => { reply = f })
      const ok = vi.spyOn(toast, 'success'); await click(`sub-${kind}`); await click('sub-ok')
      api.modelSubmissions = async () => ({ items: [] }); api.model = async () => detail({ ...MINE, id: 8 }); await router.push('/models/8'); await settle()
      reply(sub(done)); await settle()
      expect([ok.mock.calls.length, $('sub-status'), !!$('sub-submit')]).toEqual([0, null, true]); ok.mockRestore()
    }
  })
  test('切型号：复制框关掉、编辑入口恢复，慢的旧请求不盖新的；开关关时旧内容留到新的回来', async () => {
    for (const on of [true, false]) {
      await open(on ? PUB : MINE, [], on ? {} : { features: { agent_models: true } })
      if (on) await click('model-copy')
      const wait = {}; api.model = vi.fn((id) => new Promise((r) => { wait[id] = r }))
      await router.push('/models/8'); await settle(); expect(!!$('model-status')).toBe(!on)
      await router.push('/models/9'); await settle()
      wait[9](detail({ ...MINE, id: 9, model_no: 'NINE' })); await settle(); wait[8](detail({ ...PUB, id: 8, model_no: 'EIGHT' })); await settle()
      expect(document.querySelector('h1').textContent).toBe('NINE'); expect([shown('copy-dialog'), !!$('model-edit')]).toEqual([false, true])
    }
    await open(MINE, [sub('pending')]); expect($('model-edit')).toBe(null)
    api.modelSubmissions = async () => ({ items: [] }); api.model = async () => detail({ ...MINE, id: 8 }); await router.push('/models/8'); await settle(); expect($('model-edit')).not.toBeNull()
  })
  test('没启用、没发布点表不能提交；驳回看得到原因；通过后的公共型号留一句说明', async () => {
    await open({ ...MINE, status: 'draft' }, []); expect([$('sub-submit'), !!$('sub-notready')]).toEqual([null, true])
    await open(MINE, [], { profiles: [{ ...PROF, status: 'draft' }] }); expect($('sub-submit')).toBe(null)
    await open(MINE, [sub('rejected', { review_comment: '手册版本不对' })]); expect($('sub-comment').textContent).toContain('手册版本不对'); expect($('sub-submit')).not.toBeNull()
    await open(PUB, [sub('approved', { reviewed_at: '2026-12-15T02:00:00Z' })]); expect($('sub-approved')).not.toBeNull(); expect($('submission')).toBe(null)
    await open(PUB, []); expect($('sub-approved')).toBe(null)
  })
  test('复制为我的型号：型号号默认相同可以改，成功跳到新型号；撞号原话提示', async () => {
    await open(PUB, [])
    api.copyModel = vi.fn(async () => { throw new ApiError(409, '你在该品牌下已有这个型号：XN-50', 'already_exists') })
    await click('model-copy'); const i = document.querySelector('#copy-no'); expect(i.value).toBe('XN-50')
    await click('copy-ok'); expect($('copy-dialog').textContent).toContain('已有这个型号：XN-50')
    i.value = 'XN-51'; i.dispatchEvent(new Event('input', { bubbles: true })); await settle()
    api.copyModel = vi.fn(async () => ({ id: 9 })); await click('copy-ok')
    expect(api.copyModel.mock.calls).toEqual([[7, 'XN-51']]); expect(router.currentRoute.value.path).toBe('/models/9')
  })
})
