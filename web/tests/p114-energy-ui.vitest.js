// P1-14 用电分类前端：页签显隐（开关、角色）、逐块编辑和批量的提交体、总表置灰清空、细分过滤、就地新建区域 / 细分、
// 报错（批量整批没生效、409 第二块总表、删区域 409）、手机卡片、添加设备 / 设备「配置」对话框里的字段。真组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0, counts: {} })) }) }
})
import { me } from '../src/admin/me.js'
import { ApiError } from '../src/admin/api.js'
import ProjectDetail from '../src/admin/views/ProjectDetail.vue'
import EnergyTab from '../src/admin/components/EnergyTab.vue'
import AddDeviceDialog from '../src/admin/components/AddDeviceDialog.vue'
import DeviceConfigTab from '../src/admin/components/DeviceConfigTab.vue'
import MultiTotalConfirm from '../src/admin/components/MultiTotalConfirm.vue'
import { canSeeEnergy, canEditEnergy, canEditEnergyDict, energyErr, meterBody, batchBody, areaTree, subOptions, multiTotalsOf, multiAsk, askMultiTotal } from '../src/admin/energy.js'
import { isChoice, setChoice, choiceLabels, valOf } from './choice-helper.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const type = async (s, v) => { const e = $(s); if (isChoice(e)) setChoice(e, v); else { e.value = v; e.dispatchEvent(new Event('input')) } await settle() }
const choose = async (s, v) => { const e = $(s); if (isChoice(e)) setChoice(e, v); else { e.value = String(v); e.dispatchEvent(new Event('change')) } await settle() }
const check = async (el, on = true) => { el.checked = on; el.dispatchEvent(new Event('change')); await settle() }
// 对话框关的时候有退场动画，节点会多留一会儿：按 data-state 判断
const shown = (s) => { const el = $(s); return !!el && el.getAttribute('data-state') !== 'closed' }
const opts = (s) => choiceLabels($(s))
// 角色：caps.devices 照后端 authz.py（平台、服务商管理员 rw；fixture 里平台还是 ro，这里按后端改）
const as = (role, { flag = true, devices } = {}) => {
  const m = fixtureMe(role)
  if (role === 'platform_admin' || role === 'agent_admin') m.caps.devices = { access: 'rw', scope: role === 'platform_admin' ? 'platform' : 'agent' }
  if (devices) m.caps.devices = devices
  me.value = { ...m, features: { project_device_config: true, energy_config: flag } }
}
const S = (id, category_code, name, station_id = null) => ({ id, category_code, name, station_id, std_code: null })
const CATS = () => [
  { code: 'hvac', name: '暖通空调', std_code: null, sort: 10, status: 'active', subitems: [S(1, 'hvac', '主机'), S(2, 'hvac', '水泵')] },
  { code: 'power', name: '动力', std_code: null, sort: 40, status: 'active', subitems: [S(5, 'power', '空压')] },
  { code: 'office', name: '办公', std_code: null, sort: 50, status: 'disabled', subitems: [] }]
const M = (device_id, code, o = {}) => ({ device_id, code, name: `${code} 名称`, status: 'active', configured: false, is_total: false, category_code: null, category_name: null, category_status: null,
  subitem_id: null, subitem_name: null, area_id: null, measures_device_id: null, max_kw: null, updated_at: null, ...o })
const METERS = () => [
  M(101, 'meter-a', { configured: true, category_code: 'hvac', category_name: '暖通空调', category_status: 'active', subitem_id: 1, subitem_name: '主机', area_id: 2, measures_device_id: 50, max_kw: 220 }),
  M(102, 'meter-y', { configured: true, is_total: true }),
  M(103, 'meter-new'),
  M(104, 'meter-old', { status: 'retired', configured: true, category_code: 'office', category_name: '办公', category_status: 'disabled' })]
const DEVS = [{ id: 101, code: 'meter-a', name: 'A 表', kind: 'meter', managed_by: 'db', status: 'active' }, { id: 102, code: 'meter-y', name: 'Y 表', kind: 'meter', managed_by: 'yaml', status: 'active' },
  { id: 50, code: 'ch-1', name: '1 号冷机', kind: 'other', managed_by: 'db', status: 'active' }, { id: 51, code: 'pump-1', name: '1 号泵', kind: 'other', managed_by: 'db', status: 'retired' }]
function energyApi() {
  let nid = 1000
  Object.assign(api, {
    energyCategories: vi.fn(async () => ({ items: CATS() })), energySubitems: async () => ({ station_id: 9, items: [S(900, 'hvac', '本项目冷机', 9), S(901, 'power', '本项目注塑', 9)] }),
    energyAreas: async () => ({ station_id: 9, items: [{ id: 1, parent_id: null, name: '1 号楼', kind: 'building' }, { id: 2, parent_id: 1, name: '1 层', kind: 'floor' }] }),
    configDevices: vi.fn(async () => ({ items: DEVS, page: 1, page_size: 100, total: DEVS.length })), energyMeters: vi.fn(async () => ({ station_id: 9, items: METERS() })),
    updateEnergyMeter: vi.fn(async (sid, did, b) => ({ ...METERS().find((m) => m.device_id === did), ...b, configured: true })),
    batchEnergyMeters: vi.fn(async () => ({ station_id: 9, items: METERS() })),
    createEnergySubitem: vi.fn(async (sid, b) => ({ id: ++nid, station_id: sid, std_code: null, ...b })),
    createEnergyArea: vi.fn(async (sid, b) => ({ id: ++nid, kind: 'other', parent_id: null, ...b })),
    deleteEnergyArea: vi.fn(async () => ({})),
  })
}
const mounted = []
const defer = () => { let res, rej; const p = new Promise((a, b) => { res = a; rej = b }); return { p, res, rej } }
const mnt = async (C, props) => { const w = mount(C, { props, attachTo: document.body }); mounted.push(w); await settle(); return w }
async function route(path, comp, pattern = path.split('?')[0]) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: pattern, component: comp }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle(); return w
}
const P9 = { id: 9, code: 'st-9', name: '项目 9', tenant: { id: 1, name: '客户' }, agent: { id: 2, name: '服务商', is_direct: false }, status: 'online', stage: null, created_at: '2026-11-01T00:00:00+08:00' }
const row = (code) => document.body.querySelector(`[data-testid=energy-table] [data-code="${code}"]`)
const editRow = async (code) => { row(code).querySelector('[data-testid=energy-edit]').click(); await settle() }
let anim
beforeEach(() => { for (const k of Object.keys(api)) delete api[k]; Object.values(toast).forEach((f) => f.mockReset()); anim = Element.prototype.animate; Element.prototype.animate = undefined; energyApi(); as('platform_admin') })
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = ''; Element.prototype.animate = anim })

describe('页签显隐：开关 + 角色', () => {
  test.each([['platform_admin', true, true], ['agent_admin', true, true], ['platform_admin', false, false], ['agent_admin', false, false],
    ['tenant_admin', true, false], ['site_manager', true, false], ['viewer', true, false]])('%s，开关 %s → 页签 %s', async (role, flag, shown) => {
    as(role, { flag }); api.project = async () => P9
    await route('/projects/9', ProjectDetail, '/projects/:id')
    expect(!!$('tab-energy')).toBe(shown)
  })
  test('me 里没有 features（旧后端）当关；只读设备权限能看不能改；字典只给平台管理员改', () => {
    expect(canSeeEnergy({ caps: { devices: { access: 'rw', scope: 'platform' } } })).toBe(false)
    const ro = { features: { energy_config: true }, caps: { devices: { access: 'ro', scope: 'platform' } }, role: 'platform_admin' }
    expect([canSeeEnergy(ro), canEditEnergy(ro), canEditEnergyDict(ro)]).toEqual([true, false, false])
    expect(canEditEnergyDict({ ...ro, caps: { devices: { access: 'rw', scope: 'agent' } }, role: 'agent_admin' })).toBe(false)
    expect(canEditEnergyDict({ ...ro, caps: { devices: { access: 'rw', scope: 'platform' } } })).toBe(true)
  })
  test('?tab=energy 打开即显示本页签；开关关时回落基本信息、不去取用电配置', async () => {
    api.project = async () => P9
    await route('/projects/9?tab=energy', ProjectDetail, '/projects/:id')
    expect($('energy-tab')).not.toBeNull(); expect(api.energyMeters).toHaveBeenCalledWith(9)
    mounted.pop().unmount(); document.body.innerHTML = ''; api.energyMeters.mockClear(); as('platform_admin', { flag: false })
    await route('/projects/9?tab=energy', ProjectDetail, '/projects/:id')
    expect($('energy-tab')).toBeNull(); expect(api.energyMeters).not.toHaveBeenCalled()
  })
})

describe('用电分类页签', () => {
  test('列出全部电表：未配置、已停用大类、YAML、已移出、总表都标出来；说明「只录其中一级」', async () => {
    await mnt(EnergyTab, { project: P9 })
    expect($$('energy-table').length).toBe(1)
    expect(row('meter-new').querySelector('[data-testid=badge-unset]')).not.toBeNull()
    expect(row('meter-a').querySelector('[data-testid=badge-unset]')).toBeNull()
    expect(row('meter-old').querySelector('[data-testid=cat-off]').textContent).toBe('已停用')
    expect(row('meter-old').textContent).toContain('已移出'); expect(row('meter-y').textContent).toContain('YAML')
    expect(row('meter-a').textContent).toContain('1 号楼 / 1 层'); expect(row('meter-a').textContent).toContain('ch-1 · 1 号冷机')
    expect($('energy-note').textContent).toContain('只录其中一级')
  })
  test('手机卡片：每块表一张，多选框和按钮可点区域 40px；表格在窄屏藏起来', async () => {
    await mnt(EnergyTab, { project: P9 })
    expect($$('energy-card').map((c) => c.dataset.card)).toEqual(['meter-a', 'meter-y', 'meter-new', 'meter-old'])
    expect($('energy-cards').className).toContain('md:hidden'); expect($('energy-table').closest('.md\\:block').className).toContain('hidden')
    expect($$('card-pick')[0].closest('label').className).toContain('min-h-10 min-w-10'); expect($$('card-pick')[0].className).toContain('sr-only')
    expect($$('card-energy-edit')[0].className).toContain('h-10')
    expect(document.body.querySelector('[data-card=meter-y] [data-testid=badge-total]')).not.toBeNull()
  })
  test('逐块编辑：只提交改了的字段；没有配置行的表保存即确认（带 is_total）', async () => {
    await mnt(EnergyTab, { project: P9 })
    await editRow('meter-a')
    await choose('ef-area', 1); await type('ef-kw', '300')
    $('energy-save').click(); await settle()
    expect(api.updateEnergyMeter).toHaveBeenLastCalledWith(9, 101, { area_id: 1, max_kw: 300 })
    expect(shown('energy-edit-dialog')).toBe(false)
    await editRow('meter-new'); $('energy-save').click(); await settle()
    expect(api.updateEnergyMeter).toHaveBeenLastCalledWith(9, 103, { is_total: false })
    expect(row('meter-new').querySelector('[data-testid=badge-unset]')).toBeNull()
  })
  test('勾总表：大类、细分置灰并清空，提交体不带大类细分', async () => {
    await mnt(EnergyTab, { project: P9 })
    await editRow('meter-a')
    expect(valOf($('ef-cat'))).toBe('hvac'); expect(valOf($('ef-sub'))).toBe('1')
    await check($('ef-total'))
    expect($('ef-cat').disabled).toBe(true); expect($('ef-sub').disabled).toBe(true)
    expect(valOf($('ef-cat'))).toBe(''); expect(valOf($('ef-sub'))).toBe('')
    $('energy-save').click(); await settle()
    expect(api.updateEnergyMeter).toHaveBeenLastCalledWith(9, 101, { is_total: true })
  })
  test('细分按大类过滤（平台预置 + 本项目自建），换大类清掉细分；停用大类只在原值上列出', async () => {
    await mnt(EnergyTab, { project: P9 })
    await editRow('meter-a')
    expect(opts('ef-sub')).toEqual(['不细分', '主机', '水泵', '本项目冷机（本项目）'])
    expect(opts('ef-cat')).toEqual(['未归类', '暖通空调', '动力'])
    await choose('ef-cat', 'power')
    expect(opts('ef-sub')).toEqual(['不细分', '空压', '本项目注塑（本项目）']); expect(valOf($('ef-sub'))).toBe('')
    $('energy-save').click(); await settle()
    expect(api.updateEnergyMeter).toHaveBeenLastCalledWith(9, 101, { category_code: 'power', subitem_id: null })
    await editRow('meter-old')
    expect(opts('ef-cat')).toContain('办公（已停用）'); expect(valOf($('ef-cat'))).toBe('office')
  })
  test('计量对象：只列本项目非电表设备，不列自己；已移出的标出来', async () => {
    await mnt(EnergyTab, { project: P9 })
    await editRow('meter-a')
    expect(opts('ef-measures')).toEqual(['不填', 'ch-1 · 1 号冷机', 'pump-1 · 1 号泵（已移出）'])
    expect($('ef-measures-cap')).toBeNull()   // 没超 2000 台不出搜索
  })
  test('计量对象：项目设备超过 2000 台只拉前 2000 台，说明并能按位号搜到再选（Codex r1 建议 3）', async () => {
    api.configDevices = vi.fn(async (sid, q) => (q.q ? { items: [{ id: 99001, code: 'pump-far', name: '远处水泵', kind: 'other', status: 'active' }], total: 1 }
      : { items: Array.from({ length: 100 }, (_, i) => ({ id: q.page * 1000 + i, code: `d-${q.page}-${i}`, name: '设备', kind: 'other', status: 'active' })), page: q.page, page_size: 100, total: 2500 }))
    await mnt(EnergyTab, { project: P9 })
    expect(api.configDevices).toHaveBeenCalledTimes(20)
    await editRow('meter-a')
    expect($('ef-measures-cap').textContent).toContain('下拉只列前 2000 台'); expect(opts('ef-measures')).not.toContain('pump-far · 远处水泵')
    await type('ef-measures-q', 'pump-far'); $('ef-measures-find').click(); await settle()
    expect(api.configDevices).toHaveBeenLastCalledWith(9, { q: 'pump-far', page: 1, page_size: 100 })
    expect(opts('ef-measures')).toContain('pump-far · 远处水泵'); expect($('ef-measures-note').textContent).toContain('找到 1 台')
    await choose('ef-measures', 99001); $('energy-save').click(); await settle()
    expect(api.updateEnergyMeter).toHaveBeenCalledWith(9, 101, { measures_device_id: 99001 })
  }, 60000)   // 2000 个选项，机器忙时 5 秒不够；CI 上 12-18 两次超过 20 s
  test('就地新建细分（属于所选大类）和区域（选上级），建好直接选上', async () => {
    await mnt(EnergyTab, { project: P9 })
    await editRow('meter-a')
    $('ef-new-sub').click(); await settle(); await type('ef-sub-name', ' 冷却水 '); $('ef-sub-save').click(); await settle()
    expect(api.createEnergySubitem).toHaveBeenCalledWith(9, { category_code: 'hvac', name: '冷却水' })
    expect(valOf($('ef-sub'))).toBe('1001'); expect(opts('ef-sub')).toContain('冷却水（本项目）')
    $('ef-new-area').click(); await settle(); await type('ef-area-name', '2 层'); await choose('ef-area-parent', 1); $('ef-area-save').click(); await settle()
    expect(api.createEnergyArea).toHaveBeenCalledWith(9, { name: '2 层', kind: 'other', parent_id: 1 })
    expect(valOf($('ef-area'))).toBe('1002'); expect(opts('ef-area')).toContain('1 号楼 / 2 层')
    $('energy-save').click(); await settle()
    expect(api.updateEnergyMeter).toHaveBeenLastCalledWith(9, 101, { subitem_id: 1001, area_id: 1002 })
  })
  test('就地新建细分 409 重名：就地提示后端原话', async () => {
    api.createEnergySubitem = vi.fn(async () => { throw new ApiError(409, '大类 hvac 下已有细分「主机」', 'already_exists') })
    await mnt(EnergyTab, { project: P9 })
    await editRow('meter-a'); $('ef-new-sub').click(); await settle(); await type('ef-sub-name', '主机'); $('ef-sub-save').click(); await settle()
    expect($('ef-new-err').textContent).toContain('已有细分「主机」')
  })
  test('409 multi_total_confirm：弹确认框列出现有总表，取消不保存并说明；确认后带 confirm_multi_total 重发', async () => {
    const MT = '本项目已有总表 meter-y、meter-z，多路进线请确认后再设'
    api.updateEnergyMeter = vi.fn(async (sid, did, b) => {
      if (!b.confirm_multi_total) throw new ApiError(409, MT, 'multi_total_confirm', undefined, ['meter-y', 'meter-z'])
      return { ...METERS().find((m) => m.device_id === did), ...b, configured: true }
    })
    await mnt(MultiTotalConfirm); await mnt(EnergyTab, { project: P9 })
    await editRow('meter-new'); await check($('ef-total')); $('energy-save').click(); await settle()
    expect(shown('multi-total-confirm')).toBe(true); expect(shown('energy-edit-dialog')).toBe(true)
    expect([...$('multi-total-list').querySelectorAll('li')].map((x) => x.textContent)).toEqual(['meter-y', 'meter-z'])
    expect($('multi-total-warn').textContent).toContain('分表之和超过总表')
    $('multi-total-cancel').click(); await settle()
    expect(shown('multi-total-confirm')).toBe(false); expect(shown('energy-edit-dialog')).toBe(true)
    expect($('energy-edit-error').textContent).toBe(`${MT}。没有确认，这次没有保存`)
    expect(api.updateEnergyMeter.mock.calls.map((c) => c[2])).toEqual([{ is_total: true }])
    $('energy-save').click(); await settle(); $('multi-total-ok').click(); await settle()
    expect(api.updateEnergyMeter.mock.calls.slice(1).map((c) => c[2])).toEqual([{ is_total: true }, { is_total: true, confirm_multi_total: true }])
    expect(shown('energy-edit-dialog')).toBe(false); expect(multiAsk.resolve).toBe(null)
    // 响应没带列表时从 detail 里取；别的 409 不弹框
    expect(multiTotalsOf(new ApiError(409, MT, 'multi_total_confirm'))).toEqual(['meter-y', 'meter-z'])
    expect(multiTotalsOf(new ApiError(409, 'x', 'meter_conflict'))).toBe(null)
    await editRow('meter-a')
    api.updateEnergyMeter = vi.fn(async () => { throw new ApiError(409, '设备 #50 已有在用的电表 meter-a（同一台设备两块在用电表会重复计电量）', 'meter_conflict') })
    await type('ef-kw', '230')
    $('energy-save').click(); await settle()
    expect($('energy-edit-error').textContent).toBe('设备 #50 已有在用的电表 meter-a（同一台设备两块在用电表会重复计电量）')
  })
  test('批量 409 multi_total_confirm：确认后整批带 confirm_multi_total 重发', async () => {
    api.batchEnergyMeters = vi.fn(async (sid, b) => {
      if (!b.confirm_multi_total) throw new ApiError(409, '电表 meter-a：本项目已有总表 meter-y，多路进线请确认后再设；整批没有生效', 'multi_total_confirm', undefined, ['meter-y'])
      return { station_id: 9, items: METERS() }
    })
    await mnt(MultiTotalConfirm); await mnt(EnergyTab, { project: P9 })
    await check(row('meter-a').querySelector('[data-testid=row-pick]'))
    $('energy-batch').click(); await settle(); await choose('ef-cat', 'power'); $('energy-batch-save').click(); await settle()
    expect([...$('multi-total-list').querySelectorAll('li')].map((x) => x.textContent)).toEqual(['meter-y'])
    $('multi-total-ok').click(); await settle()
    expect(api.batchEnergyMeters.mock.calls.map((c) => c[1].confirm_multi_total)).toEqual([undefined, true])
    expect(shown('energy-batch-dialog')).toBe(false)
  })
  test('确认框开着时切页面（浏览器后退）按取消处理，不会在别的页面把请求发出去', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    router.push('/a'); await router.isReady()
    const w = mount(MultiTotalConfirm, { attachTo: document.body, global: { plugins: [router] } }); mounted.push(w); await settle()
    const ans = askMultiTotal(['meter-y'])
    await settle()
    expect(shown('multi-total-confirm')).toBe(true)
    await router.push('/b'); await settle()
    expect(await ans).toBe(false)
    expect(multiAsk.resolve).toBe(null)
  })
  test('批量：多选后设大类，总表不带大类；提交体整批一次', async () => {
    await mnt(EnergyTab, { project: P9 })
    expect($('energy-batch').disabled).toBe(true)
    for (const c of ['meter-a', 'meter-y', 'meter-new']) await check(row(c).querySelector('[data-testid=row-pick]'))
    $('energy-batch').click(); await settle()
    expect(opts('ef-cat')[0]).toBe('不改'); expect($('ef-measures')).toBeNull(); expect($('ef-total')).toBeNull()
    await choose('ef-cat', 'power'); await choose('ef-sub', 5)
    expect($('batch-total-note').textContent).toContain('1 块是总表')
    $('energy-batch-save').click(); await settle()
    expect(api.batchEnergyMeters).toHaveBeenCalledWith(9, { items: [{ device_id: 101, category_code: 'power', subitem_id: 5 }, { device_id: 103, category_code: 'power', subitem_id: 5 }] })
    expect(shown('energy-batch-dialog')).toBe(false)
  })
  test('批量只改区域：每块都带区域、不带大类；全选', async () => {
    await mnt(EnergyTab, { project: P9 })
    await check($('pick-all')); $('energy-batch').click(); await settle()
    await choose('ef-area', 2); $('energy-batch-save').click(); await settle()
    expect(api.batchEnergyMeters.mock.calls[0][1].items).toEqual([101, 102, 103, 104].map((device_id) => ({ device_id, area_id: 2 })))
  })
  test('批量一次最多 500 块：选了 501 块按钮灰并说明，少选一块就能用（Codex r1 建议 3）', async () => {
    api.energyMeters = vi.fn(async () => ({ station_id: 9, items: Array.from({ length: 501 }, (_, i) => M(2000 + i, `m-${i}`)) }))
    await mnt(EnergyTab, { project: P9 })
    await check($('pick-all'))
    expect($('energy-batch').disabled).toBe(true); expect($('energy-batch-limit').textContent).toContain('一次最多批量设置 500 块，已选 501 块')
    await check(row('m-0').querySelector('[data-testid=row-pick]'), false)
    expect($('energy-batch').disabled).toBe(false); expect($('energy-batch-limit')).toBeNull()
  }, 20000)   // 渲染 501 行：本机约 1–2 s，CI 负载高时超过过默认 5 s（偶发红一次）
  test.each([['成功', (d) => d.res({ ...METERS()[0], max_kw: 300 })], ['失败', (d) => d.rej(new ApiError(422, '区域 #9 不存在', 'energy_invalid'))]])(
    '逐块编辑保存中：字段只读、取消和别的行都灰；万一切到了 B，A 晚到的%s不落到 B 上（Codex r1 建议 2）', async (_, finish) => {
      const dd = defer(); api.updateEnergyMeter = vi.fn(() => dd.p)
      const w = await mnt(EnergyTab, { project: P9 }), st = w.vm.$.setupState
      const title = () => $('energy-edit-dialog').querySelector('[data-slot=dialog-title]').textContent
      await editRow('meter-a'); await type('ef-kw', '300'); $('energy-save').click(); await settle()
      expect($('energy-fields').disabled).toBe(true); expect($('energy-edit-cancel').disabled).toBe(true)
      expect(row('meter-new').querySelector('[data-testid=energy-edit]').disabled).toBe(true)
      st.openEdit(METERS()[2]); await settle(); expect(title()).toContain('meter-a')   // 按钮之外 openEdit 本身也拦
      st.eBusy = false; st.openEdit(METERS()[2]); await settle(); expect(title()).toContain('meter-new')   // 直接制造序号变化
      finish(dd); await settle()
      expect(shown('energy-edit-dialog')).toBe(true); expect(title()).toContain('meter-new')
      expect($('energy-edit-error')).toBeNull(); expect(toast.success).not.toHaveBeenCalled(); expect(row('meter-a').textContent).not.toContain('300')
    })
  test('切项目：上一个项目晚到的批量结果丢掉，对话框关掉（评审 r1 建议 4）', async () => {
    const dd = defer(); api.batchEnergyMeters = vi.fn(() => dd.p)
    const w = await mnt(EnergyTab, { project: P9 })
    await check(row('meter-new').querySelector('[data-testid=row-pick]')); $('energy-batch').click(); await settle()
    await choose('ef-cat', 'power'); $('energy-batch-save').click(); await settle()
    api.energyMeters = vi.fn(async () => ({ station_id: 10, items: [M(301, 'meter-b10')] }))
    await w.setProps({ project: { ...P9, id: 10 } }); await settle()
    expect(shown('energy-batch-dialog')).toBe(false)
    dd.res({ station_id: 9, items: METERS() }); await settle()
    expect(row('meter-b10')).not.toBeNull(); expect(row('meter-a')).toBeNull()
  })
  test('批量失败：显示哪块表、整批没生效；表格不变', async () => {
    api.batchEnergyMeters = vi.fn(async () => { throw new ApiError(422, '电表 meter-new：细分 #5 不存在或不属于本项目；整批没有生效', 'energy_invalid') })
    await mnt(EnergyTab, { project: P9 })
    await check(row('meter-new').querySelector('[data-testid=row-pick]')); $('energy-batch').click(); await settle()
    await choose('ef-cat', 'power'); $('energy-batch-save').click(); await settle()
    expect($('energy-batch-error').textContent).toBe('电表 meter-new：细分 #5 不存在或不属于本项目；整批没有生效')
    expect(row('meter-new').querySelector('[data-testid=badge-unset]')).not.toBeNull()
    api.batchEnergyMeters = vi.fn(async () => { throw new ApiError(400, 'items 里 device_id 重复', 'bad_request') })
    $('energy-batch-save').click(); await settle()
    expect($('energy-batch-error').textContent).toBe('items 里 device_id 重复；整批没有生效')
  })
  test('区域管理：树形显示；删有下级 / 有设备的 409 提示先移走', async () => {
    api.deleteEnergyArea = vi.fn(async () => { throw new ApiError(409, '区域「1 号楼」下还有 1 个下级区域', 'in_use') })
    await mnt(EnergyTab, { project: P9 })
    expect([...document.body.querySelectorAll('[data-area]')].map((x) => x.dataset.area)).toEqual(['1 号楼', '1 层'])
    $$('area-del')[0].click(); await settle(); $('area-del-ok').click(); await settle()
    expect(api.deleteEnergyArea).toHaveBeenCalledWith(9, 1)
    expect($('area-del-error').textContent).toContain('下还有 1 个下级区域'); expect($('area-del-error').textContent).toContain('先把下级区域或设备移到别处')
    expect(document.body.querySelector('[data-area="1 号楼"]')).not.toBeNull()
  })
  test('改区域的上级：不能选自己和自己的下级', async () => {
    await mnt(EnergyTab, { project: P9 })
    $$('area-edit')[0].click(); await settle()
    expect(opts('area-parent')).toEqual(['顶层（没有上级）'])
  })
  test('只读（设备只读权限）：没有编辑、多选、新建区域', async () => {
    as('platform_admin', { devices: { access: 'ro', scope: 'platform' } })
    await mnt(EnergyTab, { project: P9 })
    expect(row('meter-a')).not.toBeNull()
    for (const t of ['energy-edit', 'row-pick', 'energy-batch', 'area-new', 'area-del', 'card-energy-edit']) expect($(t), t).toBeNull()
  })
})

describe('纯函数', () => {
  test('meterBody：没改不提交；换大类带细分；总表不带大类细分', () => {
    const o = METERS()[0]
    expect(meterBody({ ...o, max_kw: 220 }, o)).toEqual({})
    expect(meterBody({ ...o, max_kw: '' }, o)).toEqual({ max_kw: null })
    expect(meterBody({ ...o, category_code: 'power', subitem_id: null }, o)).toEqual({ category_code: 'power', subitem_id: null })
    expect(meterBody({ ...o, is_total: true, category_code: null, subitem_id: null }, o)).toEqual({ is_total: true })
  })
  test('batchBody 去掉只剩 device_id 的项；areaTree 上级缺失当顶层；subOptions 没大类为空', () => {
    expect(batchBody([{ device_id: 1, is_total: true }], { category_code: 'x' })).toEqual({ items: [] })
    expect(areaTree([{ id: 3, parent_id: 99, name: 'B' }, { id: 4, parent_id: 3, name: 'A' }]).map((a) => a.path)).toEqual(['B', 'B / A'])
    expect(subOptions(CATS(), [], null)).toEqual([])
  })
})

describe('对话框里的用电配置字段', () => {
  const MODELS = [{ id: 12, brand_id: 1, brand_name: '正泰', model_no: 'M12', name: '型号12电表' }]
  async function addDlg() {
    Object.assign(api, { modelCategories: async () => [{ code: 'power_meter', name: '电表', legacy_kind: 'meter' }, { code: 'pump', name: '水泵', legacy_kind: 'other' }],
      models: async () => ({ items: MODELS, total: 1 }), assignDevice: vi.fn(async (sid, b) => ({ id: 120, code: b.code, name: b.name })) })
    const w = await mnt(AddDeviceDialog, { open: false, project: P9, gateway: '', buses: [] })
    await w.setProps({ open: true }); await settle(); return w
  }
  const pick = async (w, cat) => { const st = w.vm.$.setupState; st.cat = cat; await settle(); st.brand = '1'; await settle(); st.model = '12'; await settle() }
  test('添加设备：选电表类别才出字段；开关关不出', async () => {
    let w = await addDlg()
    await pick(w, 'pump'); expect($('add-energy')).toBeNull()
    await pick(w, 'power_meter'); expect($('add-energy')).not.toBeNull(); expect($('ef-total')).not.toBeNull()
    w.unmount(); mounted.length = 0; document.body.innerHTML = ''
    as('platform_admin', { flag: false }); w = await addDlg(); await pick(w, 'power_meter'); expect($('add-energy')).toBeNull()
  })
  test('添加电表：配入后存用电配置；用电配置失败说清楚设备已配入，重试只存用电配置', async () => {
    api.updateEnergyMeter = vi.fn(async () => { throw new ApiError(422, '区域 #9 不存在或不属于本项目', 'energy_invalid') })
    const w = await addDlg(); await pick(w, 'power_meter')
    await type('dev-code', 'meter-c9'); await check($('ef-total')); await choose('ef-area', 2)
    $('add-save').click(); await settle()
    expect(api.assignDevice).toHaveBeenCalledTimes(1); expect(w.emitted('saved')[0][0]).toMatchObject({ id: 120 })
    expect(api.updateEnergyMeter).toHaveBeenLastCalledWith(9, 120, { is_total: true, area_id: 2 })
    expect($('add-error').textContent).toContain('设备 meter-c9 已配入草稿，设备部分不能再在这里改；用电配置没有保存：区域 #9 不存在')
    expect($('add-save').textContent).toBe('只重试用电配置')
    expect(w.emitted('update:open')).toBeUndefined()   // 对话框留着
    // 评审 r1 必须修 1：设备部分（位号、类别…）置灰；重试时 max_kw 不合法也不让点
    expect($('add-device-fields').disabled).toBe(true); expect($('add-device-fields').contains($('dev-code'))).toBe(true)
    expect($('add-error').textContent).toContain('设备部分不能再在这里改')
    await type('ef-kw', '-1'); expect($('add-save').disabled).toBe(true); await type('ef-kw', '')
    api.updateEnergyMeter = vi.fn(async () => ({}))
    $('add-save').click(); await settle()
    expect(api.assignDevice).toHaveBeenCalledTimes(1); expect(api.updateEnergyMeter).toHaveBeenCalledTimes(1)
    expect(w.emitted('update:open').at(-1)).toEqual([false])
  })
  test('添加电表保存中不能关；关掉重开后，上一次晚到的失败不落到新表单上（评审 r1 必须修 2）', async () => {
    const dd = defer(); api.updateEnergyMeter = vi.fn(() => dd.p)
    const w = await addDlg(); await pick(w, 'power_meter'); await type('dev-code', 'meter-c9'); await check($('ef-total'))
    $('add-save').click(); await settle()
    expect($('add-cancel').disabled).toBe(true)
    document.body.querySelector('[data-testid=add-device-dialog] [data-slot=dialog-close]').click(); await settle()
    expect(w.emitted('update:open')).toBeUndefined()
    await w.setProps({ open: false }); await settle(); await w.setProps({ open: true }); await settle()   // 父组件硬关再开
    dd.rej(new ApiError(422, '区域 #9 不存在', 'energy_invalid')); await settle()
    expect($('add-error')).toBeNull(); expect($('add-save').textContent).toBe('配入草稿')
  })
  test('添加电表配入中：设备和用电字段只读，存的是点保存那一刻的用电值（Codex r1 建议 1）', async () => {
    const w = await addDlg(); const dd = defer(); api.assignDevice = vi.fn(() => dd.p)
    await pick(w, 'power_meter'); await type('dev-code', 'meter-c9'); await type('ef-kw', '120')
    $('add-save').click(); await settle()
    expect($('add-device-fields').disabled).toBe(true); expect($('energy-fields').disabled).toBe(true)
    await type('ef-kw', '999')   // 绕过只读硬改表单：提交的仍是点保存时的值
    dd.res({ id: 120, code: 'meter-c9', name: 'x' }); await settle()
    expect(api.updateEnergyMeter).toHaveBeenCalledTimes(1); expect(api.updateEnergyMeter.mock.calls[0][2].max_kw).toBe(120)
    expect(w.emitted('update:open')).toEqual([[false]])   // 成功关掉
  })
  test('添加电表：配入途中被父组件强关，设备已配入、用电配置不存，弹提示不静默（评审 r2 建议 2）', async () => {
    const w = await addDlg(); const dd = defer(); api.assignDevice = vi.fn(() => dd.p); api.updateEnergyMeter = vi.fn()
    await pick(w, 'power_meter'); await type('dev-code', 'meter-c9'); await check($('ef-total'))
    $('add-save').click(); await settle()
    await w.setProps({ open: false }); await settle()
    dd.res({ id: 120, code: 'meter-c9', name: 'x' }); await settle()
    expect(api.updateEnergyMeter).not.toHaveBeenCalled()
    expect(toast.warning).toHaveBeenCalledWith(expect.stringContaining('设备 meter-c9 已配入草稿；用电配置没有保存'))
  })
  test('添加电表不填用电配置：只配入，不调用电配置接口', async () => {
    const w = await addDlg(); await pick(w, 'power_meter'); await type('dev-code', 'meter-c9')
    api.updateEnergyMeter = vi.fn()
    $('add-save').click(); await settle()
    expect(api.assignDevice).toHaveBeenCalledTimes(1); expect(api.updateEnergyMeter).not.toHaveBeenCalled()
  })
  function cfgApi() {
    const dev = { id: 101, code: 'meter-a', name: 'A 表', kind: 'meter', status: 'active', managed_by: 'db', model_id: 12, profile_id: 31, bus: 'rs485-a', conn: { unit_id: 4 }, overrides: {} }
    Object.assign(api, { gateways: async () => ({ items: [{ id: 'gw-9', name: '网关' }] }),
      gatewayConfig: async () => ({ config_source: 'db', buses: [{ code: 'rs485-a', driver: 'modbus_rtu', params: {}, devices: 1 }], draft: { ok: true, errors: [], cfg_version: 'v1' }, latest: { id: 1, seq: 1, cfg_version: 'v1' } }),
      configDevices: vi.fn(async (sid, q) => ({ items: q.gateway_id ? [dev] : DEVS, page: 1, page_size: 100, total: q.gateway_id ? 1 : DEVS.length })),
      gatewayConfigs: async () => ({ items: [], total: 0 }), model: async () => ({ profiles: [{ id: 31, content: { points: [] } }] }), updateConfigDevice: vi.fn(async () => ({})) })
  }
  const mntCfg = async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    router.push('/'); await router.isReady()
    const w = mount(DeviceConfigTab, { props: { project: P9 }, attachTo: document.body, global: { plugins: [router] } }); mounted.push(w); await settle(); return w
  }
  test('设备「配置」：断数周期填得比读取快有提示、灰字是点表的；停采能勾、存得进去', async () => {
    cfgApi()
    api.model = async () => ({ profiles: [{ id: 31, content: { polls: [{ fc: 3, start: 0, count: 4, interval_s: 60 }], points: [{ key: 'u', addr: 0, type: 'float32', unit: 'V' }, { key: 'i', addr: 2, type: 'float32', unit: 'A' }] } }] })
    await mntCfg(); $('edit-device').click(); await settle()
    expect($('iv-u').placeholder).toBe('60'); expect($('iv-fast-u')).toBeNull()
    await type('iv-u', '1'); expect($('iv-fast-u').textContent).toContain('至少按 60 秒算')
    expect($('off-i').getAttribute('role')).toBe('checkbox'); $('off-i').click(); await settle()
    $('override-save').click(); await settle()
    expect(api.updateConfigDevice.mock.calls[0][1].overrides.points).toEqual({ u: { interval_s: 1 }, i: { disabled: true } })
  })
  test('设备「配置」：电表带用电配置，先存设备、再存用电配置；后一步失败说清楚、重试不再存设备', async () => {
    cfgApi()
    api.updateEnergyMeter = vi.fn(async () => { throw new ApiError(409, '设备 #50 已有在用的电表 meter-z', 'meter_conflict') })
    await mntCfg()
    $('edit-device').click(); await settle()
    expect($('edit-energy')).not.toBeNull(); expect(valOf($('ef-cat'))).toBe('hvac')
    await type('ef-kw', '250'); $('override-save').click(); await settle()
    expect(api.updateConfigDevice).toHaveBeenCalledTimes(1); expect(api.updateEnergyMeter).toHaveBeenLastCalledWith(9, 101, { max_kw: 250 })
    expect($('override-error').textContent).toContain('设备部分已保存到草稿，不能再在这里改（要改请关掉后重新打开）；用电配置没有保存：设备 #50 已有在用的电表 meter-z')
    // 评审 r1 必须修 1：设备部分整块置灰（改不了，就不会被静默吞掉），按钮写明只重试用电配置
    expect($('edit-device-fields').disabled).toBe(true); expect($('edit-device-fields').contains($('edit-conn-unit_id'))).toBe(true)
    expect($('override-save').textContent).toBe('只重试用电配置')
    api.updateEnergyMeter = vi.fn(async (sid, did, b) => ({ ...METERS()[0], ...b }))
    $('override-save').click(); await settle()
    expect(api.updateConfigDevice).toHaveBeenCalledTimes(1); expect(api.updateEnergyMeter).toHaveBeenCalledTimes(1)
    expect(shown('override-dialog')).toBe(false)
  })
  test('设备「配置」保存中不能关（评审 r1 必须修 2）；同一项目第二次打开不再整页拉设备和字典（建议 7）', async () => {
    cfgApi(); const dd = defer(); api.updateEnergyMeter = vi.fn(() => dd.p)
    await mntCfg()
    $('edit-device').click(); await settle()
    await type('ef-kw', '250'); $('override-save').click(); await settle()
    expect($('override-cancel').disabled).toBe(true)
    document.body.querySelector('[data-testid=override-dialog] [data-slot=dialog-close]').click(); await settle()
    expect(shown('override-dialog')).toBe(true)
    dd.res({ ...METERS()[0], max_kw: 250 }); await settle()
    expect(shown('override-dialog')).toBe(false)
    $('edit-device').click(); await settle()
    expect(api.energyCategories).toHaveBeenCalledTimes(1); expect(api.energyMeters).toHaveBeenCalledTimes(2)
  })
  test('设备「配置」保存中点另一台的「配置」：按钮灰、点了也还是原来那台；完成后设备和用电配置各写一次（评审 r2 必须修 1）', async () => {
    cfgApi()
    const d2 = { id: 102, code: 'meter-y', name: 'Y 表', kind: 'meter', status: 'active', managed_by: 'db', model_id: 12, profile_id: 31, bus: 'rs485-a', conn: { unit_id: 5 }, overrides: {} }
    const base = api.configDevices; api.configDevices = vi.fn(async (sid, q) => { const r = await base(sid, q); return q.gateway_id ? { ...r, items: [...r.items, d2], total: 2 } : r })
    const dd = defer(); api.updateConfigDevice = vi.fn(() => dd.p)
    api.updateEnergyMeter = vi.fn(async (sid, did, b) => ({ ...METERS()[0], ...b }))
    const w = await mntCfg()
    const btns = () => document.body.querySelectorAll('[data-testid=edit-device]')
    btns()[0].click(); await settle()
    await type('ef-kw', '250'); $('override-save').click(); await settle()
    expect(btns()[1].disabled).toBe(true)
    // Codex r1 建议 1：两步保存进行中设备和用电字段都只读；硬改也不影响，用电提交体是点保存时算好的
    expect($('edit-device-fields').disabled).toBe(true); expect($('energy-fields').disabled).toBe(true); await type('ef-kw', '999')
    btns()[1].click(); await settle()
    w.vm.$.setupState.openEdit(d2); await settle()   // 按钮灰之外，openEdit 本身也拦（卡片按钮等其它入口）
    expect($('override-dialog').textContent).toContain('meter-a'); expect($('override-dialog').textContent).not.toContain('meter-y')
    dd.res({}); await settle()
    expect(api.updateConfigDevice).toHaveBeenCalledTimes(1); expect(api.updateConfigDevice.mock.calls[0][0]).toBe(101)
    expect(api.updateEnergyMeter).toHaveBeenCalledTimes(1); expect(api.updateEnergyMeter).toHaveBeenCalledWith(9, 101, { max_kw: 250 })
    expect(shown('override-dialog')).toBe(false); expect(btns()[1].disabled).toBe(false)
  })
  test('设备「配置」保存中切网关（序号变了）：晚到的设备结果丢掉，不再写用电配置，弹提示（评审 r2）', async () => {
    cfgApi()
    api.gateways = async () => ({ items: [{ id: 'gw-9', name: '网关' }, { id: 'gw-8', name: '网关 8' }] })
    const dd = defer(); api.updateConfigDevice = vi.fn(() => dd.p); api.updateEnergyMeter = vi.fn()
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    router.push('/?gw=gw-9'); await router.isReady()
    mounted.push(mount(DeviceConfigTab, { props: { project: P9 }, attachTo: document.body, global: { plugins: [router] } })); await settle()
    $('edit-device').click(); await settle()
    await type('ef-kw', '250'); $('override-save').click(); await settle()
    await router.push('/?gw=gw-8'); await settle()
    dd.res({}); await settle()
    expect(api.updateEnergyMeter).not.toHaveBeenCalled(); expect(shown('override-dialog')).toBe(false)
    expect(toast.warning).toHaveBeenCalledWith(expect.stringContaining('用电配置没有保存（保存中切走了）'))
    // 切网关后「保存中」要复位：新网关下的「配置」按钮能点、能打开（评审 r3）
    expect($('edit-device').disabled).toBe(false)
    $('edit-device').click(); await settle(); expect(shown('override-dialog')).toBe(true)
  })
  test('设备「配置」：未配置的电表只改设备字段 → 不写用电配置；改了用电字段 → 写（带 is_total 确认）', async () => {
    cfgApi(); api.energyMeters = vi.fn(async () => ({ station_id: 9, items: [M(101, 'meter-a')] }))
    await mntCfg()
    $('edit-device').click(); await settle()
    expect($('edit-energy')).not.toBeNull()
    $('override-save').click(); await settle()
    expect(api.updateConfigDevice).toHaveBeenCalledTimes(1); expect(api.updateEnergyMeter).not.toHaveBeenCalled()
    $('edit-device').click(); await settle()
    await choose('ef-area', 2); $('override-save').click(); await settle()
    expect(api.updateConfigDevice).toHaveBeenCalledTimes(2); expect(api.updateEnergyMeter).toHaveBeenLastCalledWith(9, 101, { area_id: 2, is_total: false })
  })
  test('设备「配置」：开关关或不是电表不出字段，也不取用电配置', async () => {
    cfgApi(); as('platform_admin', { flag: false })
    await mntCfg(); $('edit-device').click(); await settle()
    expect($('edit-energy')).toBeNull(); expect(api.energyMeters).not.toHaveBeenCalled()
  })
})
