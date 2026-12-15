// P2-10b 平台审核型号（前端）：列表、详情、通过、驳回。真挂载组件，只 mock 接口。菜单和开关见 admin-nav.test.mjs。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const api = vi.hoisted(() => ({})), NAMES = ['modelSubmissions', 'modelSubmission', 'approveSubmission', 'rejectSubmission', 'modelBrands']
vi.mock('../src/admin/api.js', async (orig) => { const m = await orig(); return { ...m, api: { ...m.api, ...Object.fromEntries(NAMES.map((k) => [k, (...a) => api[k](...a)])) } } })
import { ApiError } from '../src/admin/api.js'
import ModelReview from '../src/admin/views/ModelReview.vue'
import ModelReviews from '../src/admin/views/ModelReviews.vue'
import ReviewDialog from '../src/admin/components/ReviewDialog.vue'
import Combobox from '../src/components/form/Combobox.vue'
import { pointRow, proofOf } from '../src/admin/modelReview.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const click = async (t) => { const e = $(t); expect(e, t).not.toBeNull(); e.click(); await settle() }
const shown = (t) => !!$(t) && $(t).dataset.state !== 'closed'
const write = async (v) => { const e = document.querySelector('#rv-comment'); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
const PT = { key: 'p_total', ratio: 0.9999, samples: 17000, bad_ratio: 0.0001, min: 1, max: 600, range: [0, 500], in_range: false }
const PROF = { profile_id: 3, variant: 'default', version: 2, latest: true, verified: true, incomplete: false, overridden_devices: 1, fresh_devices: 0, simulated_devices: 0, devices: [{ device_id: 1, code: 'm1', name: '总表', station_name: '示范厂', ok: true, points: [PT] }] }
const det = (x) => ({ id: 5, model_id: 41, model_no: 'XN-50', agent_id: 2, agent_name: '示例服务商', status: 'pending', submitted_at: '2026-12-15T01:00:00Z', reviewed_at: null, review_comment: '', problems: [],
  lint_report: [{ profile_id: 3, variant: 'default', version: 2, items: [{ level: 'warn', msg: '出处里看不出手册版本' }] }], evidence: { thresholds: { min_devices: 1, min_ratio: 0.95 }, from: '2026-12-14T01:00:00Z', to: '2026-12-15T01:00:00Z', profiles: [PROF] },
  snapshot: { model: { name: '', note: '给某某厂用的' }, brand: { name: '锡能' }, specs: [{ suffix: '', model_no: 'XN-50' }, { suffix: '-H', model_no: 'XN-50-H' }], variants: [{ code: 'default', note: '' }] },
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
    for (const t of ['给某某厂用的', '按手册录入', 'XN-50-H']) expect($('rv-public').textContent).toContain(t)
    expect($('rv-similar').textContent).toContain('型号号相同'); expect($('rv-approve').disabled).toBe(false)
    await open({ changed: ['规格', '已发布的点表'] })
    expect($('rv-changed').textContent).toContain('规格、已发布的点表'); expect([$('rv-approve').disabled, $('rv-reject').disabled]).toEqual([true, false])
    await open({ status: 'approved', reviewed_at: '2026-12-15T02:00:00Z', review_comment: '可以' }); expect([$('rv-approve'), $('rv-reject')]).toEqual([null, null]); expect($('rv-result').textContent).toContain('可以')
    await open({ status: 'need_fix', evidence: null, problems: ['没写量程'] }); expect($('rv-evidence').textContent).toContain('没有取实测数据')
  })
  test('驳回：原因必填，去掉首尾空白；办完重读', async () => {
    await open({}); await click('rv-reject'); expect($('rv-ok').disabled).toBe(true); await write('  '); expect($('rv-ok').disabled).toBe(true)
    await write(' 手册版本不对 '); api.rejectSubmission = vi.fn(async () => ({})); api.modelSubmission = vi.fn(async () => det({ status: 'rejected', reviewed_at: '2026-12-15T02:00:00Z' }))
    await click('rv-ok'); expect(api.rejectSubmission.mock.calls).toEqual([[5, '手册版本不对']]); expect([shown('rv-dialog'), $('rv-status').textContent]).toEqual([false, '被驳回'])
  })
  test('通过：公共品牌不问品牌；私有品牌必须选，并入的品牌下有同号就不让过', async () => {
    api.approveSubmission = vi.fn(async () => ({}))
    await open({}); await click('rv-approve'); expect($('rv-brand')).toBe(null); await click('rv-ok'); expect(api.approveSubmission.mock.calls.at(-1)).toEqual([5, {}])
    api.modelBrands = async () => [{ id: 1, name: '正泰', code: 'chint', status: 'active', visibility: 'public' }, { id: 2, name: '私牌', code: 'p', status: 'active', visibility: 'private' }, { id: 3, name: '停用', code: 'x', status: 'retired', visibility: 'public' }]
    await open({ brand_private: true }); await click('rv-approve'); expect($('rv-ok').disabled).toBe(true)
    await click('rv-publish'); await click('rv-ok'); expect(api.approveSubmission.mock.calls.at(-1)).toEqual([5, { brand: 'publish' }])
    await open({ brand_private: true }); await click('rv-approve'); await click('rv-merge'); expect($('rv-ok').disabled).toBe(true)
    const box = w.findComponent(ReviewDialog).findComponent(Combobox); expect(box.props('options').map((o) => o.value)).toEqual([1])
    api.modelSubmission = vi.fn(async () => det({ brand_private: true, similar: [{ id: 9, model_no: 'XN 50', brand_id: 1, same_no: true }] }))
    box.vm.$emit('update:modelValue', 1); await settle(); expect(api.modelSubmission.mock.calls).toEqual([[5, 1]]); expect($('rv-same').textContent).toContain('XN 50'); expect($('rv-ok').disabled).toBe(true)
    api.modelSubmission = vi.fn(async () => det({ brand_private: true })); box.vm.$emit('update:modelValue', null); await settle(); box.vm.$emit('update:modelValue', 1); await settle()
    await click('rv-ok'); expect(api.approveSubmission.mock.calls.at(-1)).toEqual([5, { brand: 'merge', brand_id: 1 }])
  })
  test('通过时已被撤回、没收到回复：重读，不是待审核了关掉框；撞号的原话留在框里', async () => {
    for (const e of [new ApiError(409, '这张提交单不是待审核状态', 'state_changed'), new TypeError('network')]) {
      await open({}); await click('rv-approve'); api.approveSubmission = async () => { throw e }; api.modelSubmission = async () => det({ status: 'withdrawn' })
      await click('rv-ok'); expect([shown('rv-dialog'), $('rv-status').textContent, $('rv-approve')]).toEqual([false, '已撤回', null])
    }
    await open({}); await click('rv-approve'); api.approveSubmission = async () => { throw new ApiError(409, '公共库里「锡能」已有同号的型号或规格：XN-50', 'already_exists') }
    await click('rv-ok'); expect(shown('rv-dialog')).toBe(true); expect($('rv-err').textContent).toContain('已有同号')
  })
  test('测点行：有效率往下取整，坏值往上取整，没数据、没量程写清', () => {
    expect(pointRow(PT)).toMatchObject({ ratio: '99.9%', bad: '0.1%', seen: '1 到 600', out: true })
    expect(pointRow({ key: 'x', ratio: 0, bad_ratio: 0, min: null, max: null, range: null, in_range: null })).toMatchObject({ ratio: '0%', bad: '', seen: '没有好数据', range: '没写', out: false })
    expect([{ verified: true }, { incomplete: true }, {}].map((p) => proofOf(p)[0])).toEqual(['已实测', '没查完', '未实测'])
  })
})
