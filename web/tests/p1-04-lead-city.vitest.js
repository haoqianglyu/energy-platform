// P1-04 报备省市必填（规划条目 23 省市部分；问题 21 按建议 A）：
// 报备抽屉：省市必填；地址失焦后调后端解析，把省市预先选上；用户改过就不再覆盖，只提示不一致；提交带 city_code。
// 审核页：所选与地址不一致标红，两个市都显示；跨区文字两个市都写。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { readFileSync } from 'node:fs'
import { resolve as resolvePath } from 'node:path'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['stationTypes', 'resolveCity', 'submitApplication', 'applications', 'application', 'agents', 'gateways', 'licenses'].map((k) => [k, fw(k)])) } }
})
import { me } from '../src/admin/me.js'
import { mockAdmin } from '../src/api/mock.js'
import ApplicationDrawer from '../src/admin/components/ApplicationDrawer.vue'
import Applications from '../src/admin/views/Applications.vue'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
let w, anim
async function mountAt(C, path, props = {}) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push(path); await router.isReady()
  w = mount(C, { props, attachTo: document.body, global: { plugins: [router] } }); await settle(); return w
}
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined   // 抽屉动画在 happy-dom 里不跑完
  api.stationTypes = vi.fn(async () => [{ code: 'air_compressor', name: '空压站', sort: 10, status: 'active' }])
  api.resolveCity = vi.fn(async (a) => (a.includes('常州') ? '320400' : a.includes('无锡') ? '320200' : null))
  api.submitApplication = vi.fn(async (b) => ({ ...b, id: 9, flags: {} }))
  toast.success.mockClear(); toast.error.mockClear()
  Object.assign(api, { applications: async () => ({ items: [], total: 0 }), gateways: async () => ({ counts: { offline: 0 } }), licenses: async () => ({ total: 0 }) })   // 侧栏角标刷新
})
afterEach(() => { w?.unmount(); w = null; document.body.innerHTML = ''; me.value = null; Element.prototype.animate = anim })

async function drawer() {
  me.value = fixtureMe('agent_admin')
  await mountAt(ApplicationDrawer, '/projects', { open: false })
  await w.setProps({ open: true }); await settle()
  const vm = w.vm.$.setupState
  Object.assign(vm.f, { customer_name: '客户', project_name: '一号站' })
  return vm
}
const typeAddr = async (vm, addr) => { vm.f.address = addr; await nextTick(); $('ap-address').dispatchEvent(new Event('blur')); await settle() }

describe('报备抽屉 · 所在省市', () => {
  test('省市必填：不选不提交，显示必填提示', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江阴市澄江街道 1 号')            // 解析不出市
    expect(vm.f.city_code).toBe('')
    await vm.submit(); await settle()
    expect(api.submitApplication).not.toHaveBeenCalled()
    expect(vm.errors.city_code).toBe('请选择项目所在省市')
    expect($('ap-city-field').textContent).toContain('请选择项目所在省市')
  })

  test('输完地址自动选上解析出的省市，提交带 city_code', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    expect(api.resolveCity).toHaveBeenCalledWith('江苏省无锡市新吴区长江路 7 号')
    expect([vm.f.prov, vm.f.city_code]).toEqual(['320000', '320200'])
    expect($('ap-city-auto')).not.toBeNull()
    await vm.submit(); await settle()
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320200' }))
  })

  test('用户改过省市后不再自动覆盖，地址不一致时提示', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江苏省无锡市新吴区')
    vm.f.city_code = '320500'; vm.pickCity(); await settle()   // 手动改成苏州
    await typeAddr(vm, '江苏省常州市武进区')
    expect(vm.f.city_code).toBe('320500')
    expect($('ap-city-mismatch').textContent).toContain('常州')
    await vm.submit(); await settle()
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320500' }))
  })

  test('自动选上后改地址、失焦即点提交：应按新地址的市提交', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    vm.f.address = '江苏省常州市武进区湖塘镇 1 号'; await nextTick()
    $('ap-address').dispatchEvent(new Event('blur'))
    await vm.submit(); await settle()
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320400' }))
  })

  test('自动选上后改地址、没失焦就提交（回车）：提交时解析一次，按新地址的市提交', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    vm.f.address = '江苏省常州市武进区湖塘镇 1 号'; await nextTick()
    await vm.submit(); await settle()
    expect(api.resolveCity).toHaveBeenLastCalledWith('江苏省常州市武进区湖塘镇 1 号')
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320400' }))
  })

  test('自动选上后把地址改成解析不出的：不应再显示「已按地址选上」', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    await typeAddr(vm, '某某工业园区 1 号')
    expect($('ap-city-auto')).toBeNull()
    expect([vm.f.prov, vm.f.city_code, vm.city.parsed]).toEqual(['', '', null])
    await vm.submit(); await settle()
    expect(api.submitApplication).not.toHaveBeenCalled()             // 让用户自己选
  })

  test('解析请求失败：清掉自动选上的省市和旧解析结果；提交时再试一次', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    api.resolveCity = vi.fn(async () => { throw new Error('net') })
    await typeAddr(vm, '江苏省常州市武进区')
    expect([vm.f.city_code, vm.city.parsed, vm.city.auto]).toEqual(['', null, false])
    expect($('ap-city-auto')).toBeNull()
    api.resolveCity = vi.fn(async () => '320400')
    await vm.submit(); await settle()
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320400' }))
  })

  test('手选过后：解析不出 / 请求失败都不清掉手选的市', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江苏省无锡市新吴区')
    vm.f.city_code = '320500'; vm.pickCity(); await settle()
    await typeAddr(vm, '某某工业园区 1 号')
    api.resolveCity = vi.fn(async () => { throw new Error('net') })
    await typeAddr(vm, '某某工业园区 2 号')
    expect(vm.f.city_code).toBe('320500')
    await vm.submit(); await settle()
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320500' }))
  })

  test('提交后说明：只有「省市不一致」时语句完整', async () => {
    const vm = await drawer()
    api.submitApplication = vi.fn(async (b) => ({ ...b, id: 9, flags: { cross_region: false, city_mismatch: true, address_city: '320400', duplicate_hint: null } }))
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    await vm.submit(); await settle()
    expect($('application-done-note').textContent).toContain('平台审核时会核对所选省市和地址是否一致。')
    vm.done.flags = { cross_region: true, city_mismatch: true, duplicate_hint: 'x' }; await nextTick()
    expect($('application-done-note').textContent).toContain('核对负责区域、所选省市和地址是否一致和是否已有同一客户的项目。')
  })

  test('慢的旧解析结果不覆盖新地址', async () => {
    const vm = await drawer()
    let slow; api.resolveCity = vi.fn((a) => (a.includes('常州') ? new Promise((r) => { slow = r }) : Promise.resolve('320200')))
    vm.f.address = '江苏省常州市'; vm.resolveAddr()
    await typeAddr(vm, '江苏省无锡市')
    slow('320400'); await settle()
    expect(vm.f.city_code).toBe('320200')
  })
})

// Codex 第 2 轮必须修 1：解析请求一直不返回时提交不能一直「提交中」；建议 1：等待期间地址框只读，等完地址变了再解析
describe('报备抽屉 · 提交时等解析', () => {
  afterEach(() => { vi.useRealTimers() })
  const hang = () => new Promise(() => {})   // 永不 resolve / reject

  test('解析一直不返回：5 秒超时后不提交、清掉自动值、提示手选，busy 复位；手选后能提交', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    expect(vm.f.city_code).toBe('320200')
    vi.useFakeTimers()
    api.resolveCity = vi.fn(hang)
    vm.f.address = '江苏省常州市武进区湖塘镇 1 号'; await nextTick()
    const sub = vm.submit(); await settle()
    expect(vm.busy).toBe(true)
    expect($('ap-submit').textContent).toContain('提交中')
    await vi.advanceTimersByTimeAsync(4999)
    expect(vm.busy).toBe(true)
    await vi.advanceTimersByTimeAsync(1); await sub; await settle()
    expect(vm.busy).toBe(false)
    expect(api.submitApplication).not.toHaveBeenCalled()
    expect([vm.f.prov, vm.f.city_code, vm.city.auto]).toEqual(['', '', false])
    expect($('form-error').textContent).toContain('没能按地址自动识别省市，请手动选择后再提交')
    expect($('ap-submit').disabled).toBe(false)
    vm.f.prov = '320000'; vm.pickProv(); vm.f.city_code = '320400'; vm.pickCity(); await settle()
    await vm.submit(); await settle()
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320400', address: '江苏省常州市武进区湖塘镇 1 号' }))
  })

  test('失焦发出的解析一直不返回，紧接着提交：同样 5 秒内结束', async () => {
    const vm = await drawer()
    vi.useFakeTimers()
    api.resolveCity = vi.fn(hang)
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    const sub = vm.submit(); await settle()
    await vi.advanceTimersByTimeAsync(5000); await sub; await settle()
    expect(vm.busy).toBe(false)
    expect(api.submitApplication).not.toHaveBeenCalled()
    expect($('form-error').textContent).toContain('请手动选择')
  })

  test('等待期间关闭再打开：busy 复位，表单清空，旧提交作废', async () => {
    const vm = await drawer()
    api.resolveCity = vi.fn(hang)
    vm.f.address = '江苏省常州市武进区湖塘镇 1 号'; await nextTick()
    vm.submit(); await settle()
    expect(vm.busy).toBe(true)
    await w.setProps({ open: false }); await settle()
    await w.setProps({ open: true }); await settle()
    expect(vm.busy).toBe(false)
    expect([vm.f.address, vm.f.city_code, vm.formErr]).toEqual(['', '', ''])
    expect($('ap-submit').disabled).toBe(false)
    expect($('ap-submit').textContent).toContain('提交报备')
    // 新表单正常提交
    api.resolveCity = vi.fn(async () => '320200')
    Object.assign(vm.f, { customer_name: '客户', project_name: '一号站' })
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    await vm.submit(); await settle()
    expect(api.submitApplication).toHaveBeenCalledTimes(1)
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320200' }))
  })

  test('等待期间地址框只读、省市下拉禁用，结束后恢复', async () => {
    const vm = await drawer()
    let done; api.resolveCity = vi.fn(() => new Promise((r) => { done = r }))
    vm.f.address = '江苏省常州市武进区湖塘镇 1 号'; await nextTick()
    const sub = vm.submit(); await settle()
    expect($('ap-address').readOnly).toBe(true)
    expect($('ap-prov').disabled).toBe(true)
    expect($('ap-city').disabled).toBe(true)
    done('320400'); await sub; await settle()
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320400' }))
    expect($('application-done')).not.toBeNull()
    expect(vm.busy).toBe(false)
  })

  test('兜底：等待期间地址仍被改了（绕过只读），按新地址再解析一次再提交', async () => {
    const vm = await drawer()
    const pend = []; api.resolveCity = vi.fn((a) => new Promise((r) => pend.push([a, r])))
    vm.f.address = '江苏省常州市武进区湖塘镇 1 号'; await nextTick()
    const sub = vm.submit(); await settle()
    vm.f.address = '江苏省无锡市新吴区长江路 7 号'; await nextTick()   // 只读挡住了界面输入，这里直接改值
    pend[0][1]('320400'); await settle()
    expect(api.submitApplication).not.toHaveBeenCalled()
    expect(pend.map(([a]) => a)).toEqual(['江苏省常州市武进区湖塘镇 1 号', '江苏省无锡市新吴区长江路 7 号'])
    pend[1][1]('320200'); await sub; await settle()
    expect(api.submitApplication).toHaveBeenCalledTimes(1)
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ address: '江苏省无锡市新吴区长江路 7 号', city_code: '320200' }))
  })

  test('兜底：重新解析时地址又改了，不提交并提示确认', async () => {
    const vm = await drawer()
    const pend = []; api.resolveCity = vi.fn((a) => new Promise((r) => pend.push([a, r])))
    vm.f.address = '江苏省常州市武进区湖塘镇 1 号'; await nextTick()
    const sub = vm.submit(); await settle()
    vm.f.address = '江苏省无锡市新吴区长江路 7 号'; await nextTick()
    pend[0][1]('320400'); await settle()
    vm.f.address = '江苏省苏州市工业园区星湖街'; await nextTick()
    pend[1][1]('320200'); await sub; await settle()
    expect(api.submitApplication).not.toHaveBeenCalled()
    expect(vm.busy).toBe(false)
    expect($('form-error').textContent).toContain('请确认省市后再提交')
  })
})

// #99 第 3 轮评审遗留：过时结果清缓存；代次守卫（seq / epoch，防旧请求回写）的时序用例；提交中不让关抽屉
describe('报备抽屉 · 过时结果与代次守卫', () => {
  afterEach(() => { vi.useRealTimers() })
  const pending = () => { const pend = []; api.resolveCity = vi.fn((a) => new Promise((ok, no) => pend.push({ a, ok, no }))); return pend }
  const reopen = async () => { await w.setProps({ open: false }); await settle(); await w.setProps({ open: true }); await settle() }   // 父组件关再开（界面上提交中关不掉）
  const fill = async (vm) => { Object.assign(vm.f, { customer_name: '新客户', project_name: '二号站', address: '江苏省苏州市工业园区星湖街' }); vm.f.prov = '320000'; vm.pickProv(); vm.f.city_code = '320500'; vm.pickCity(); await settle() }

  test('过时的解析结果不留在缓存：地址改走再改回，提交时重新解析、按地址的市提交', async () => {
    const vm = await drawer()
    const pend = pending()
    await typeAddr(vm, '江苏省常州市武进区湖塘镇 1 号')         // 失焦发出解析，还没返回
    vm.f.address = '江苏省无锡市新吴区'; await nextTick()        // 改了地址没失焦
    pend[0].ok('320400'); await settle()                       // 旧结果回来：过时，丢掉
    vm.f.address = '江苏省常州市武进区湖塘镇 1 号'; await nextTick()   // 改回原样
    api.resolveCity = vi.fn(async () => '320400')
    await vm.submit(); await settle()
    expect(vm.formErr).toBe('')
    expect(api.resolveCity).toHaveBeenCalledWith('江苏省常州市武进区湖塘镇 1 号')
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320400' }))
  })

  // 守卫 1：旧请求（成功但过时 / 失败）只清自己的缓存，不清后发的
  test.each([['成功', (p) => p.ok('320400')], ['失败', (p) => p.no(new Error('net'))]])('旧解析%s回来时不清掉新地址的缓存（提交不重复解析）', async (_, settleOld) => {
    const vm = await drawer()
    const pend = pending()
    await typeAddr(vm, '江苏省常州市武进区湖塘镇 1 号')
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    settleOld(pend[0]); await settle()
    pend[1].ok('320200'); await settle()
    await vm.submit(); await settle()
    expect(api.resolveCity).toHaveBeenCalledTimes(2)
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320200' }))
  })

  // 守卫 2：地址改走又改回原样，先发的旧请求最后回来，不覆盖后发请求的结果
  test('地址改回原样后，先发的旧解析晚回来不覆盖', async () => {
    const vm = await drawer()
    const pend = pending()
    await typeAddr(vm, '江苏省常州市武进区湖塘镇 1 号')
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号'); pend[1].ok('320200'); await settle()
    await typeAddr(vm, '江苏省常州市武进区湖塘镇 1 号'); pend[2].ok('320400'); await settle()
    expect(vm.f.city_code).toBe('320400')
    pend[0].ok('320500'); await settle()
    expect([vm.f.city_code, vm.city.parsed]).toEqual(['320400', '320400'])
  })

  // 守卫 3：等解析期间抽屉被关掉重开，旧提交等完解析后不提交新表单
  test('等解析期间重开、新表单填好：旧提交不会把新表单提交出去', async () => {
    const vm = await drawer()
    const pend = pending()
    vm.f.address = '江苏省常州市武进区湖塘镇 1 号'; await nextTick()
    const sub = vm.submit(); await settle()
    await reopen(); await fill(vm)
    pend[0].ok('320400'); await sub; await settle()
    expect(api.submitApplication).not.toHaveBeenCalled()
    expect([vm.formErr, vm.busy, vm.f.city_code]).toEqual(['', false, '320500'])
  })

  // 守卫 4：提交请求返回时抽屉已重开——结果不盖到新表单上（toast 告诉用户），busy 不被旧请求复位
  test('提交请求成功返回时已重开：新表单不变成「已提交」，toast 提示结果', async () => {
    const vm = await drawer()
    let ok; api.submitApplication = vi.fn((b) => new Promise((r) => { ok = () => r({ ...b, id: 9, flags: {} }) }))
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    const sub = vm.submit(); await settle()
    await reopen()
    ok(); await sub; await settle()
    expect(vm.done).toBeNull()
    expect($('application-done')).toBeNull()
    expect(w.emitted('submitted')).toHaveLength(1)                   // 列表照常刷新
    expect(toast.success).toHaveBeenCalledWith(expect.stringContaining('客户 / 一号站'), { duration: 8000 })
  })

  test('提交请求失败返回时已重开：错误不显示在新表单上，toast 提示', async () => {
    const vm = await drawer()
    let no; api.submitApplication = vi.fn(() => new Promise((_, r) => { no = () => r(Object.assign(new Error('x'), { detail: 'city_code bad' })) }))
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    const sub = vm.submit(); await settle()
    await reopen()
    no(); await sub; await settle()
    expect([vm.formErr, vm.touched.city_code]).toEqual(['', undefined])
    expect(toast.error).toHaveBeenCalledTimes(1)
  })

  // Codex #113 第 1 轮必须修 1：类型停用后的刷新也要在返回后再查代次
  test('提交返回类型已停用、刷新类型列表卡住，期间重开填好新表单：旧刷新返回不改新表单的类型和错误', async () => {
    const vm = await drawer()
    api.submitApplication = vi.fn(async () => { throw Object.assign(new Error('x'), { code: 'station_type_disabled', detail: '站房类型已停用' }) })
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    let oldTypes; api.stationTypes = vi.fn(() => new Promise((r) => { oldTypes = r }))
    vi.useFakeTimers()
    const sub = vm.submit(); await vi.advanceTimersByTimeAsync(0)
    expect(api.stationTypes).toHaveBeenCalledTimes(1)                // 旧提交在刷新类型，卡住
    await vi.advanceTimersByTimeAsync(15000)
    expect(vm.closeLocked).toBe(false)                                // 15 秒后放开关闭
    vi.useRealTimers()
    api.stationTypes = vi.fn(async () => [{ code: 'air_compressor', name: '空压站', sort: 10, status: 'active' }, { code: 'boiler', name: '锅炉房', sort: 20, status: 'active' }])
    await reopen(); await fill(vm); vm.f.station_type = 'boiler'; await settle()
    oldTypes([{ code: 'air_compressor', name: '空压站', sort: 10, status: 'active' }]); await sub; await settle()
    expect([vm.f.station_type, vm.formErr, vm.types.map((t) => t.code)]).toEqual(['boiler', '', ['air_compressor', 'boiler']])
  })

  test('打开时加载类型卡住，关了再开：旧的加载结果不覆盖新一次的', async () => {
    const vm = await drawer()
    let oldTypes; api.stationTypes = vi.fn(() => new Promise((r) => { oldTypes = r }))
    await reopen()                                                     // 第一次打开（卡住）
    api.stationTypes = vi.fn(async () => [{ code: 'boiler', name: '锅炉房', sort: 20, status: 'active' }])
    await reopen()
    expect([vm.f.station_type, vm.types.map((t) => t.code)]).toEqual(['boiler', ['boiler']])
    oldTypes([{ code: 'air_compressor', name: '空压站', sort: 10, status: 'active' }]); await settle()
    expect([vm.f.station_type, vm.types.map((t) => t.code), vm.typesErr]).toEqual(['boiler', ['boiler'], ''])
  })

  test('旧提交请求返回时新表单正在提交：busy 和「提交中」不被旧请求复位', async () => {
    const vm = await drawer()
    const oks = []; api.submitApplication = vi.fn((b) => new Promise((r) => oks.push(() => r({ ...b, id: 9, flags: {} }))))
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    const sub = vm.submit(); await settle()
    await reopen(); await fill(vm)
    const sub2 = vm.submit(); await settle()
    expect(vm.busy).toBe(true)
    oks[0](); await sub; await settle()
    expect([vm.busy, vm.closeLocked]).toEqual([true, true])
    expect($('ap-submit').textContent).toContain('提交中')
    oks[1](); await sub2; await settle()
    expect($('application-done')).not.toBeNull()
  })
})

describe('报备抽屉 · 提交中不让关', () => {
  afterEach(() => { vi.useRealTimers() })
  const close = () => document.body.querySelector('[data-slot="sheet-close"]')
  const tryClose = async () => {
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); await settle()
    const ov = document.body.querySelector('[data-slot="sheet-overlay"]')
    ov.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })); ov.click(); await settle()
    close().click(); await settle()
    $('ap-cancel')?.click(); await settle()
  }
  const closes = () => (w.emitted('update:open') || []).filter(([v]) => v === false).length

  test('提交请求进行中：Esc、点遮罩、关闭按钮、取消都关不掉，按钮显示「提交中」；返回后能看到结果、能关', async () => {
    const vm = await drawer()
    let ok; api.submitApplication = vi.fn((b) => new Promise((r) => { ok = () => r({ ...b, id: 9, flags: {} }) }))
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    const sub = vm.submit(); await settle()
    expect($('ap-submit').textContent).toContain('提交中')
    expect([close().disabled, $('ap-cancel').disabled]).toEqual([true, true])
    await tryClose()
    expect(closes()).toBe(0)
    ok(); await sub; await settle()
    expect($('application-done')).not.toBeNull()
    expect(close().disabled).toBe(false)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); await settle()
    expect(closes()).toBe(1)                                         // 同样的操作，不在提交中就能关
  })

  test('等地址解析期间（提交中）同样关不掉', async () => {
    const vm = await drawer()
    api.resolveCity = vi.fn(() => new Promise(() => {}))
    vm.f.address = '江苏省常州市武进区湖塘镇 1 号'; await nextTick()
    vm.submit(); await settle()
    expect(close().disabled).toBe(true)
    await tryClose()
    expect(closes()).toBe(0)
  })

  test('提交请求 15 秒还没返回：放开关闭；关掉后才返回的结果用 toast 告诉用户', async () => {
    const vm = await drawer()
    let ok; api.submitApplication = vi.fn((b) => new Promise((r) => { ok = () => r({ ...b, id: 9, flags: {} }) }))
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    vi.useFakeTimers()
    const sub = vm.submit(); await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(14999)
    expect(close().disabled).toBe(true)
    await vi.advanceTimersByTimeAsync(1)
    expect([close().disabled, vm.busy]).toEqual([false, true])
    vi.useRealTimers()
    close().click(); await settle()
    expect(closes()).toBe(1)
    await w.setProps({ open: false }); await settle()
    ok(); await sub; await settle()
    expect(toast.success).toHaveBeenCalledWith(expect.stringContaining('等待审核'), { duration: 8000 })
  })

  test('提交中抽屉被卸载（如后退离开页面）：返回后结果用 toast 告诉用户；失败的 toast 不自动消失', async () => {
    for (const fails of [false, true]) {
      toast.success.mockClear(); toast.error.mockClear()
      const vm = await drawer()
      let fin; api.submitApplication = vi.fn((b) => new Promise((ok, no) => { fin = () => (fails ? no(new Error('net')) : ok({ ...b, id: 9, flags: {} })) }))
      await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
      const sub = vm.submit(); await settle()
      w.unmount(); w = null
      fin(); await sub; await settle()
      if (fails) expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('没有提交成功'), expect.objectContaining({ duration: Infinity }))
      else expect(toast.success).toHaveBeenCalledWith(expect.stringContaining('等待审核'), { duration: 8000 })
      document.body.innerHTML = ''
    }
  })
})

const APP = { id: 7, status: 'pending', agent_id: 3, agent: { id: 3, name: '测试代理商', code: 'ag-3' }, customer_name: '客户', project_name: '一号站',
  credit_code: null, address: '江苏省常州市武进区', city_code: '320200', station_type: 'air_compressor', station_type_name: '空压站', contact_name: null, contact_phone: null, note: null,
  flags: { cross_region: true, city_source: 'manual', address_city: '320400', city_mismatch: true, duplicates: [] }, created_at: '2026-12-09T01:00:00Z', updated_at: '2026-12-09T01:00:00Z',
  reviewed_at: null, submitted_by_login: 'agent', station_code: null }

describe('审核页 · 所选与地址不一致', () => {
  test('标红并显示两个市，跨区文字两个市都写', async () => {
    me.value = { role: 'platform_admin', caps: { projects: { scope: 'platform', access: 'rw' } } }
    Object.assign(api, { applications: async () => ({ items: [APP], page: 1, page_size: 20, total: 1, facets: { status: { pending: 1 } }, summary: { pending: 1 } }),
      application: async () => APP, agents: async () => ({ items: [{ id: 3, region_codes: ['320200'] }] }), gateways: async () => ({ counts: { offline: 0 } }), licenses: async () => ({ total: 0 }) })
    await mountAt(Applications, '/projects/applications')
    expect($('app-row-7').querySelector('[data-testid="flag-city"]').textContent).toContain('省市不一致')
    $('app-row-7').click(); await settle()
    const box = $('app-city-mismatch')
    expect(box.className).toContain('destructive')
    expect(box.textContent).toContain('江苏 · 无锡')
    expect(box.textContent).toContain('江苏 · 常州')
    expect($('app-flags').textContent).toContain('所选江苏 · 无锡、地址江苏 · 常州')
  })
})

// 假数据（开发 / 演示 / 手机端 e2e 用）与后端对齐：解析规则用 tests/fixtures/resolve_city_cases.json（tests/test_dedup.py 读同一份）；状态码同真实接口
describe('假数据 · resolve-city 与提交', () => {
  const backendCases = () => JSON.parse(readFileSync(resolvePath(__dirname, '../../tests/fixtures/resolve_city_cases.json'), 'utf8')).cases.map((c) => [c.address, c.city_code])
  const resolve = (who, a) => mockAdmin('GET', `/api/admin/applications/resolve-city?address=${encodeURIComponent(a)}`, undefined, fixtureMe(who))

  test('解析结果与后端测试样例一致', () => {
    const cases = backendCases()
    expect(cases.length).toBe(18)
    for (const [a, want] of cases) expect([a, resolve('platform_admin', a).json.city_code]).toEqual([a, want])
  })

  test('客户侧 403，平台 / 代理商 200', () => {
    for (const who of ['tenant_admin', 'site_manager', 'operator', 'viewer']) expect(resolve(who, '江苏省无锡市').status).toBe(403)
    for (const who of ['platform_admin', 'agent_admin']) expect(resolve(who, '江苏省无锡市').status).toBe(200)
  })

  test('提交：缺失 / null → 422；不在字典（含超长）→ 400', () => {
    const body = { customer_name: '客户', address: '江苏省无锡市新吴区长江路 7 号', project_name: '一号站', station_type: 'air_compressor' }
    const post = (b) => mockAdmin('POST', '/api/admin/applications', b, fixtureMe('agent_admin'))
    expect(post(body).status).toBe(422)
    expect(post({ ...body, city_code: null }).status).toBe(422)
    for (const bad of ['320000', '320214', '500200', '999900', '', '1234567']) expect([bad, post({ ...body, city_code: bad }).status]).toEqual([bad, 400])
  })
})
