// P2-10b 平台审核型号（前端）：列表、详情、通过、驳回。真挂载组件，只 mock 接口。菜单和开关见 admin-nav.test.mjs。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const api = vi.hoisted(() => ({})), NAMES = ['modelSubmissions', 'modelSubmission', 'approveSubmission', 'rejectSubmission', 'modelBrands']
vi.mock('../src/admin/api.js', async (orig) => { const m = await orig(); return { ...m, api: { ...m.api, ...Object.fromEntries(NAMES.map((k) => [k, (...a) => api[k](...a)])) } } })
vi.mock('../src/auth.js', async (orig) => ({ ...(await orig()), ensureUser: async () => ({ username: 'u' }) }))
import { ApiError } from '../src/admin/api.js'
import { me } from '../src/admin/me.js'
import { fixtureMe } from './admin-me-fixtures.mjs'
import ModelReview from '../src/admin/views/ModelReview.vue'
import ModelReviews from '../src/admin/views/ModelReviews.vue'
import ReviewDialog from '../src/admin/components/ReviewDialog.vue'
import Combobox from '../src/components/form/Combobox.vue'
import { DECIDE_POLL, pointRow, proofOf } from '../src/admin/modelReview.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const click = async (t) => { const e = $(t); expect(e, t).not.toBeNull(); e.click(); await settle() }
const shown = (t) => !!$(t) && $(t).dataset.state !== 'closed'
const write = async (v) => { const e = document.querySelector('#rv-comment'); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
const PT = { key: 'p_total', ratio: 0.9999, samples: 17000, bad_ratio: 0.0001, min: 1, max: 600, range: [0, 500], in_range: false }
const PROF = { profile_id: 3, variant: 'default', version: 2, latest: true, verified: true, incomplete: false, overridden_devices: 1, fresh_devices: 0, simulated_devices: 0, devices: [{ device_id: 1, code: 'm1', name: '总表', station_name: '示范厂', ok: true, points: [PT] }] }
const det = (x) => ({ id: 5, model_id: 41, model_no: 'XN-50', agent_id: 2, agent_name: '示例服务商', status: 'pending', submitted_at: '2026-12-15T01:00:00Z', reviewed_at: null, review_comment: '', problems: [],
  lint_report: [{ profile_id: 3, variant: 'default', version: 2, items: [{ level: 'warn', msg: '出处里看不出手册版本' }] }], evidence: { thresholds: { min_devices: 1, min_ratio: 0.95 }, from: '2026-12-14T01:00:00Z', to: '2026-12-15T01:00:00Z', profiles: [PROF] },
  snapshot: { model: { name: '', note: '给某某厂用的' }, brand: { name: '锡能', aliases: ['某某厂专供'] }, specs: [{ suffix: '', model_no: 'XN-50' }, { suffix: '-H', model_no: 'XN-50-H' }], variants: [{ code: 'default', name: '默认接线', note: '' }] },
  changed: [], brand_private: false, similar: [], profile_notes: [{ profile_id: 3, variant: 'default', version: 2, note: '按手册录入' }], ...x })
let w, router, anim
async function open(x, path = '/model-reviews/5', view = ModelReview) {
  w?.unmount(); document.body.innerHTML = ''
  api.modelSubmission = vi.fn(async () => det(x))
  const c = { render: () => null }
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/model-reviews/:id', name: 'model-review', component: c }, { path: '/:p(.*)*', component: c }] })
  await router.push(path); await router.isReady()
  w = mount(view, { attachTo: document.body, global: { plugins: [router] } }); await settle()
}
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
})
afterEach(() => { Element.prototype.animate = anim; w?.unmount(); w = null; document.body.innerHTML = '' })

describe('平台审核型号', () => {
  test('列表：默认只看待审核，换页签重新请求，全部不带 status', async () => {
    api.modelSubmissions = vi.fn(async () => ({ items: [det()], total: 1, page: 1, page_size: 20 }))
    await open({}, '/model-reviews', ModelReviews)
    expect(api.modelSubmissions.mock.calls.at(-1)[0]).toMatchObject({ status: 'pending' }); expect($('rv-row-5').textContent).toContain('示例服务商')
    await click('rv-tab-rejected'); expect(api.modelSubmissions.mock.calls.at(-1)[0]).toMatchObject({ status: 'rejected' })
    await click('rv-tab-all'); expect(api.modelSubmissions.mock.calls.at(-1)[0]).not.toHaveProperty('status')
  })
  test('详情：实测、规范检查、会公开的备注都摆出来；提交后被改过不能通过，还能驳回', async () => {
    await open({ similar: [{ id: 9, model_no: 'XN-50', name: '', status: 'active', brand_id: 1, brand_name: '锡能', same_no: true }] })
    expect($('rv-evidence').textContent).toContain('超量程'); expect($('rv-evidence').textContent).toContain('1 台改过倍率'); expect($('rv-lint').textContent).toContain('看不出手册版本')
    expect($('rv-more').textContent).toContain('手册出处'); for (const t of ['给某某厂用的', '按手册录入', 'XN-50-H', '某某厂专供', '默认接线']) expect($('rv-public').textContent).toContain(t)
    expect($('rv-similar').textContent).toContain('型号号相同'); expect($('rv-approve').disabled).toBe(false)
    await open({ changed: ['规格', '已发布的点表'] })
    expect($('rv-changed').textContent).toContain('规格、已发布的点表'); expect([$('rv-approve').disabled, $('rv-reject').disabled]).toEqual([true, false])
    await open({ status: 'approved', reviewed_at: '2026-12-15T02:00:00Z', review_comment: '可以' }); expect([$('rv-approve'), $('rv-reject')]).toEqual([null, null]); expect($('rv-result').textContent).toContain('可以')
    await open({ status: 'need_fix', evidence: null, problems: ['没写量程'] }); expect($('rv-evidence').textContent).toContain('没有取实测数据')
  })
  test('驳回：原因必填，去掉首尾空白；办完重读', async () => {
    await open({}); await click('rv-reject'); expect($('rv-ok').disabled).toBe(true); await write('  '); expect($('rv-ok').disabled).toBe(true)
    await write(' 手册版本不对 '); api.rejectSubmission = vi.fn(async () => det({ status: 'rejected' })); api.modelSubmission = vi.fn(async () => det({ status: 'rejected', reviewed_at: '2026-12-15T02:00:00Z' }))
    await click('rv-ok'); expect(api.rejectSubmission.mock.calls).toEqual([[5, '手册版本不对']]); expect([shown('rv-dialog'), $('rv-status').textContent]).toEqual([false, '被驳回'])
  })
  test('通过：公共品牌不问品牌；私有品牌必须选，并入的品牌下有同号就不让过', async () => {
    api.approveSubmission = vi.fn(async () => det({ status: 'approved' }))
    await open({}); await click('rv-approve'); expect($('rv-brand')).toBe(null); await click('rv-ok'); expect(api.approveSubmission.mock.calls.at(-1)).toEqual([5, {}])
    api.modelBrands = async () => [{ id: 1, name: '正泰', code: 'chint', status: 'active', visibility: 'public' }, { id: 2, name: '私牌', code: 'p', status: 'active', visibility: 'private' }, { id: 3, name: '停用', code: 'x', status: 'retired', visibility: 'public' }]
    await open({ brand_private: true }); await click('rv-approve'); expect($('rv-ok').disabled).toBe(true)
    await click('rv-publish'); await click('rv-ok'); expect(api.approveSubmission.mock.calls.at(-1)).toEqual([5, { brand: 'publish' }])
    await open({ brand_private: true }); await click('rv-approve'); await click('rv-merge'); expect($('rv-ok').disabled).toBe(true)
    const box = w.findComponent(ReviewDialog).findComponent(Combobox); expect(box.props('options').map((o) => o.value)).toEqual([1])
    api.modelSubmission = vi.fn(async () => det({ brand_private: true, similar: [{ id: 9, model_no: 'XN 50', brand_id: 1, same_no: true, status: 'active' }, { id: 8, model_no: '别家的', brand_id: 4, same_no: true, status: 'active' }] }))
    box.vm.$emit('update:modelValue', 1); await settle(); expect(api.modelSubmission.mock.calls[0]).toMatchObject([5, { brand_id: 1 }]); expect($('rv-same').textContent).toContain('XN 50'); expect($('rv-ok').disabled).toBe(true)
    api.modelSubmission = vi.fn(async () => det({ brand_private: true })); box.vm.$emit('update:modelValue', null); await settle(); box.vm.$emit('update:modelValue', 1); await settle()
    await click('rv-ok'); expect(api.approveSubmission.mock.calls.at(-1)).toEqual([5, { brand: 'merge', brand_id: 1 }])
  })
  test('并入的品牌：只有相近的列出来提醒、不拦；查的时候不让点通过；换品牌后慢的旧结果不算；没查到说明白', async () => {
    api.modelBrands = async () => [1, 4].map((id) => ({ id, name: `牌${id}`, code: `b${id}`, status: 'active', visibility: 'public' }))
    await open({ brand_private: true }); expect($('rv-similar').textContent).toContain('选了并入的品牌才查得到'); await click('rv-approve'); await click('rv-merge')
    const box = w.findComponent(ReviewDialog).findComponent(Combobox), wait = {}, near = (id, no) => det({ similar: [{ id: 9, model_no: no, name: '', brand_id: id, same_no: false, status: 'active' }] })
    api.modelSubmission = vi.fn((_, { brand_id }) => new Promise((f, no) => { wait[brand_id] = { f, no } }))
    box.vm.$emit('update:modelValue', 4); await settle(); expect($('rv-ok').disabled).toBe(true)
    box.vm.$emit('update:modelValue', 1); await settle(); wait[1].f(near(1, 'XN-50A')); await settle(); wait[4].f(near(4, 'XN-50Z')); await settle()
    expect($('rv-near').textContent).toContain('XN-50A'); expect($('rv-near').textContent).not.toContain('XN-50Z'); expect($('rv-ok').disabled).toBe(false)
    box.vm.$emit('update:modelValue', 4); await settle(); wait[4].no(new TypeError('network')); await settle(); expect($('rv-brand').textContent).toContain('相近的型号没查到')
  })
  test('通过时已被撤回（409）：重读后关掉框；撞号的原话留在框里；品牌刚转成公共的（422）重读后不再带品牌', async () => {
    await open({}); await click('rv-approve'); api.approveSubmission = async () => { throw new ApiError(409, '这张提交单不是待审核状态', 'state_changed') }; api.modelSubmission = async () => det({ status: 'withdrawn' })
    await click('rv-ok'); expect([shown('rv-dialog'), $('rv-status').textContent, $('rv-approve')]).toEqual([false, '已撤回', null])
    await open({}); await click('rv-approve'); api.approveSubmission = async () => { throw new ApiError(409, '公共库里「锡能」已有同号的型号或规格：XN-50', 'already_exists') }
    await click('rv-ok'); expect(shown('rv-dialog')).toBe(true); expect($('rv-err').textContent).toContain('已有同号')
    api.modelBrands = async () => []; await open({ brand_private: true }); await click('rv-approve'); await click('rv-publish')
    api.approveSubmission = vi.fn(async () => { throw new ApiError(422, '型号已经在公共品牌下，不用选品牌怎么处理', 'validation_failed') }); api.modelSubmission = async () => det({ brand_private: false })
    await click('rv-ok'); expect([shown('rv-dialog'), $('rv-brand')]).toEqual([true, null])
    api.approveSubmission = vi.fn(async () => det({ status: 'approved' })); await click('rv-ok'); expect(api.approveSubmission.mock.calls).toEqual([[5, {}]])
  })
  test('没收到回复（断网、正文断了）：先查结果，查明前按钮锁着；办成了关框，还是待审核才让再试；读不出来留住框和填的字', async () => {
    for (const lost of [async () => null, async () => { throw new TypeError('network') }]) {
      for (const [late, want] of [[async () => det({ status: 'approved' }), 'done'], [async () => det(), '还是待审核'], [async () => { throw new TypeError('network') }, '不知道办成了没有']]) {
        await open({}); await click('rv-approve'); await write('看过了'); api.approveSubmission = vi.fn(lost); api.modelSubmission = vi.fn(async () => det())
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
        try {
          $('rv-ok').click(); await vi.advanceTimersByTimeAsync(DECIDE_POLL.ms); expect([$('rv-ok').disabled, $('rv-ok').textContent]).toEqual([true, '没收到回复，正在查结果…'])
          api.modelSubmission = vi.fn(late); await vi.advanceTimersByTimeAsync(DECIDE_POLL.total + DECIDE_POLL.ms)
        } finally { vi.useRealTimers() }
        await settle(); expect(api.approveSubmission.mock.calls.length).toBe(1)
        if (want === 'done') expect([shown('rv-dialog'), $('rv-status').textContent]).toEqual([false, '已通过'])
        else expect([shown('rv-dialog'), $('rv-err').textContent.includes(want), $('rv-ok').disabled, document.querySelector('#rv-comment').value]).toEqual([true, true, false, '看过了'])
      }
    }
  })
  test('结果不明时只能再查一次：关了框换成驳回也一样，读到还是待审核才放开；查询按总时长收尾', async () => {
    await open({}); await click('rv-approve'); api.approveSubmission = vi.fn(async () => { throw new TypeError('network') }); api.rejectSubmission = vi.fn()
    const limit = vi.spyOn(AbortSignal, 'timeout').mockImplementation((ms) => ({ ms }))   // 每次读取都等到超时
    api.modelSubmission = (_, { signal }) => new Promise((ok, no) => { setTimeout(() => no(new TypeError('timeout')), signal?.ms ?? 0) })
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    try { $('rv-ok').click(); await vi.advanceTimersByTimeAsync(DECIDE_POLL.total); expect([$('rv-ok').textContent, $('rv-ok').disabled]).toEqual(['再查一次', false]) } finally { vi.useRealTimers(); limit.mockRestore() }
    await w.findComponent(ReviewDialog).vm.$emit('update:kind', ''); await settle(); await click('rv-reject'); expect([$('rv-ok').textContent, $('rv-ok').disabled]).toEqual(['再查一次', false])
    api.modelSubmission = async () => det({ status: 'approved' }); await click('rv-ok')
    expect([shown('rv-dialog'), $('rv-status').textContent, api.approveSubmission.mock.calls.length, api.rejectSubmission.mock.calls.length]).toEqual([false, '已通过', 1, 0])
  })
  test('前面读到待审核、最后一次被掐断：按待审核算，按钮恢复；「再查一次」读到待审核马上放开', async () => {
    const limit = vi.spyOn(AbortSignal, 'timeout').mockImplementation((ms) => ({ ms })), slow = (ms) => (_, { signal } = {}) => new Promise((f, no) => { setTimeout(() => (signal && signal.ms < ms ? no(new TypeError('timeout')) : f(det())), Math.min(ms, signal?.ms ?? 0)) })
    try {
      await open({}); await click('rv-approve'); api.approveSubmission = vi.fn(async () => { throw new TypeError('network') })
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
      api.modelSubmission = vi.fn(slow(3000)); $('rv-ok').click(); await vi.advanceTimersByTimeAsync(DECIDE_POLL.total)   // 0–3、5–8 读到，10–12 被掐断
      expect([api.modelSubmission.mock.calls.length, $('rv-ok').textContent, $('rv-err').textContent.includes('还是待审核')]).toEqual([3, '通过', true])
      api.modelSubmission = async () => { throw new TypeError('network') }; $('rv-ok').click(); await vi.advanceTimersByTimeAsync(DECIDE_POLL.total); expect($('rv-ok').textContent).toBe('再查一次')
      api.modelSubmission = vi.fn(slow(2000)); $('rv-ok').click(); await vi.advanceTimersByTimeAsync(2000); expect([api.modelSubmission.mock.calls.length, $('rv-ok').textContent, $('rv-ok').disabled]).toEqual([1, '通过', false])
      expect(api.approveSubmission.mock.calls.length).toBe(2)
    } finally { vi.useRealTimers(); limit.mockRestore() }
  })
  test('重读失败留着页面；单号不存在说中文；切换提交单时慢的旧请求不盖新的', async () => {
    await open({}); await click('rv-approve'); api.approveSubmission = async () => { throw new ApiError(409, '型号正被其他操作使用，请稍后重试', 'state_changed') }; api.modelSubmission = async () => { throw new TypeError('network') }
    await click('rv-ok'); expect([shown('rv-dialog'), !!$('rv-status'), document.body.textContent.includes('加载失败')]).toEqual([true, true, true])
    await open({}); api.modelSubmission = async () => { throw new ApiError(404, 'submission not found', 'not_found') }; await router.push('/model-reviews/99'); await settle(); expect(document.body.textContent).toContain('没有这张提交单')
    const wait = {}; api.modelSubmission = (id) => new Promise((f) => { wait[id] = f })
    await router.push('/model-reviews/6'); await settle(); await router.push('/model-reviews/7'); await settle()
    wait[7](det({ id: 7, model_no: 'SEVEN' })); await settle(); wait[6](det({ id: 6, model_no: 'SIX' })); await settle(); expect(document.querySelector('h1').textContent).toContain('SEVEN')
  })
  test('直接输入地址：开关关、服务商账号都送回落地页，平台开着才进得去', async () => {
    const { router: real } = await import('../src/admin/router.js')
    for (const [role, features, want] of [['platform_admin', {}, false], ['agent_admin', { agent_models: true, model_review: true }, false], ['platform_admin', { agent_models: true, model_review: true }, true]]) {
      me.value = { ...fixtureMe(role), username: 'u', features }
      for (const p of ['/model-reviews', '/model-reviews/5']) { await real.push('/account'); await real.push(p); expect(real.currentRoute.value.path === p, `${role} ${p}`).toBe(want) }
    }
    me.value = null
  })
  test('测点行：有效率往下取整，坏值往上取整，没数据、没量程写清', () => {
    expect(pointRow(PT)).toMatchObject({ ratio: '99.9%', bad: '0.1%', seen: '1 到 600', out: true })
    expect(pointRow({ key: 'x', ratio: 0, bad_ratio: 0, min: null, max: null, range: null, in_range: null })).toMatchObject({ ratio: '0%', bad: '', seen: '没有好数据', range: '没写', out: false })
    expect(pointRow({ ...PT, min: 1234567.8, max: 100000400, range: [0, 1e8] })).toMatchObject({ seen: '1234567.8 到 100000400', range: '0 到 100000000' }); expect(pointRow({ ...PT, max: 100.00001, range: [0, 100] }).seen).toBe('1 到 100.00001')
    expect(pointRow({ ...PT, min: 49.900001525, max: 0.000123456789, in_range: true }).seen).toBe('49.9 到 0.000123457')
    expect([{ verified: true }, { incomplete: true }, {}].map((p) => proofOf(p)[0])).toEqual(['已实测', '没查完', '未实测'])
  })
})
