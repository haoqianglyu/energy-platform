// 设备台账「分级」：项目 → 区域 → 类别。真组件，只 mock 接口
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => api[k](...a) }) }))
import { ApiError } from '../src/admin/api.js'
import { me } from '../src/admin/me.js'
import Devices from '../src/admin/views/Devices.vue'

// 1 号项目：1 号楼（直接 1 台）› 2 层（2 台）、10 层（0 台）；未划 3 台。2 号项目没有区域
const D = (id, sid, kind, area) => ({ id, code: `d${id}`, name: `设备${id}`, kind, kind_name: kind, model: 'M', gateway: null, project: { id: sid, code: `s${sid}`, name: `${sid} 号项目` }, points: 0, last_data_at: null, asset: null, _a: area })
const ALL = [D(1, 1, 'meter', 11), D(2, 1, 'compressor', 12), D(3, 1, 'compressor', 12), D(4, 1, 'compressor', null), D(5, 1, 'compressor', null), D(6, 1, 'sensor', null), D(7, 2, 'meter', null)]
const AREAS = [{ id: 12, parent_id: 11, name: '2 层', kind: 'floor' }, { id: 13, parent_id: 11, name: '10 层', kind: 'floor' }, { id: 11, parent_id: null, name: '1 号楼', kind: 'building' }]
const UNDER = { 11: [11, 12, 13], 12: [12], 13: [13], none: [null] }
function devices(p) {
  const pass = (d, skip) => (skip === 'station_id' || !p.station_id || String(p.station_id).split(',').includes(String(d.project.id))) && (skip === 'kind' || !p.kind || p.kind.split(',').includes(d.kind)) && (skip === 'area_id' || !p.area_id || UNDER[p.area_id].includes(d._a)) && (!p.q || d.name.includes(p.q))
  const count = (dim, f) => ALL.filter((d) => pass(d, dim)).reduce((o, d) => ({ ...o, [f(d)]: (o[f(d)] || 0) + 1 }), {})
  const F = { station_id: (d) => d.project.id, kind: (d) => d.kind, area_id: (d) => d._a ?? 'none' }, rows = ALL.filter((d) => pass(d))
  return { items: rows, total: rows.length, page: 1, page_size: p.page_size, ...(p.facets && { facets: Object.fromEntries(p.facets.split(',').map((k) => [k, count(k, F[k])])) }) }
}
const settle = async () => { for (let i = 0; i < 12; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`), click = async (s) => { $(s).click(); await settle() }
const text = (s) => $(s).textContent.replace(/\s+/g, ' ').trim()
const tree = () => [...$('device-tree').querySelectorAll('li [data-testid]:not([data-testid^=tree-toggle])')].map((e) => e.textContent.replace(/ 台$/, '').trim())
const drill = () => [...$('device-drill').querySelectorAll('[data-testid^=drill-]')].map((e) => e.textContent.trim())
const type = async (v) => { const i = $('device-search'); i.value = v; i.dispatchEvent(new Event('input')); await new Promise((r) => setTimeout(r, 350)); await settle() }
const mains = () => api.devices.mock.calls.map(([p]) => p).filter((p) => p.page_size !== 1)
const on = (v) => $(`device-view-${v}`).getAttribute('aria-pressed') === 'true'
const main = () => api.devices.mock.calls.map(([p]) => p).filter((p) => p.page_size !== 1).at(-1)   // 表格自己的请求（树的台数请求 page_size = 1）
const mounted = []; let router
async function open(path = '/devices', { role = 'platform_admin', energy = true } = {}) {
  const m = fixtureMe(role); me.value = { ...m, features: { ...m.features, energy_config: energy } }
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/devices', component: Devices }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push(path); await router.isReady(); mounted.push(mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })); await settle()
}
const close = () => { mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' }
beforeEach(() => {
  const s = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => s.get(k) ?? null, setItem: (k, v) => s.set(k, String(v)), removeItem: (k) => s.delete(k) })
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  Object.assign(api, { devices: vi.fn(async (p) => devices(p)), stations: vi.fn(async () => [{ id: 2, name: '二号站' }, { id: 1, name: '一号站' }]), energyAreas: vi.fn(async () => ({ items: AREAS })) })
})
afterEach(() => { close(); vi.unstubAllGlobals() })

describe('设备台账分级', () => {
  test('默认还是列表：不出树，请求里没有区域；切到分级后记住，下次进来直接是分级', async () => {
    await open(); expect($('device-tree')).toBe(null); expect(api.devices).toHaveBeenCalledTimes(1); expect(main()).toEqual({ page: 1, page_size: 20, facets: 'kind,station_id' }); expect(api.energyAreas).not.toHaveBeenCalled()
    await click('device-view-tree'); expect($('device-tree')).not.toBe(null); close(); await open(); expect($('device-view-tree').getAttribute('aria-pressed')).toBe('true'); expect($('device-tree')).not.toBe(null)
  })
  test('项目按站序；展开后区域按名字、未划区域最后、空的不出；上级区域的台数含下级；类别从多到少', async () => {
    await open(); await click('device-view-tree'); expect(text('tree-all')).toContain('7'); expect(tree()).toEqual(['二号站1', '一号站6'])
    await click('tree-toggle-1//'); expect(tree()).toEqual(['二号站1', '一号站6', '1 号楼3', '未划区域3'])
    await click('tree-toggle-1/none/'); expect(tree().slice(3)).toEqual(['未划区域3', '空压机2', '传感器1'])
    await click('tree-toggle-1/11/'); expect(tree().slice(2, 6)).toEqual(['1 号楼3', '2 层2', '空压机2', '电表1'])
    await click('tree-toggle-2//'); expect(tree().slice(0, 2)).toEqual(['二号站1', '电表1'])   // 没有设备划了区域：项目下面直接是类别
    expect(tree()).not.toContain('10 层0')
  })
  test('选中「项目 › 区域 › 类别」：表格带三个筛选，也写进地址栏；项目列收起', async () => {
    await open(); await click('device-view-tree'); await click('tree-toggle-1//'); await click('tree-toggle-1/11/'); await click('tree-1/11/compressor')
    expect(main()).toMatchObject({ station_id: '1', area_id: '11', kind: 'compressor' }); expect(router.currentRoute.value.query).toMatchObject({ station_id: '1', area_id: '11', kind: 'compressor' })
    expect($('tree-1/11/compressor').getAttribute('aria-current')).toBe('true'); expect([...document.querySelectorAll('thead th')].map((e) => e.textContent.trim())).not.toContain('项目')
    await click('tree-all'); expect(main()).not.toHaveProperty('station_id'); expect(main()).not.toHaveProperty('area_id')
  })
  test('带区域的链接直接打开分级，一路展开到选中的；切回列表去掉区域、留着项目和类别', async () => {
    await open('/devices?station_id=1&area_id=12&kind=compressor'); expect($('device-view-tree').getAttribute('aria-pressed')).toBe('true'); expect($('tree-1/12/compressor').getAttribute('aria-current')).toBe('true')
    await click('device-view-list'); expect(main()).toMatchObject({ station_id: '1', kind: 'compressor' }); expect(main()).not.toHaveProperty('area_id')
  })
  test('列表里多选了项目再切分级：没有对应的节点，回到全部', async () => {
    await open('/devices?station_id=1,2'); await click('device-view-tree'); expect($('tree-all').getAttribute('aria-current')).toBe('true'); expect(main()).not.toHaveProperty('station_id')
  })
  test('用电分类没开、客户侧账号、区域接口 403：不出区域层，直接是类别', async () => {
    for (const o of [{ energy: false }, { role: 'tenant_admin' }]) { await open('/devices?station_id=1', o); await click('device-view-tree'); expect(api.energyAreas).not.toHaveBeenCalled(); expect(tree()).toContain('空压机4'); expect(tree()).not.toContain('1 号楼3'); close(); localStorage.removeItem('newco.devices.view') }
    api.energyAreas = vi.fn(async () => { throw new ApiError(403, 'forbidden') }); await open('/devices?station_id=1'); await click('device-view-tree'); expect(tree()).toContain('空压机4')
  })
  test('建了区域但一台都没划：不出区域层（只有「未划区域」一项，多点一次没意义），直接是类别', async () => {
    const real = api.devices; api.devices = vi.fn(async (p) => { const r = await real(p); if (r.facets?.area_id) r.facets.area_id = { none: 6 }; return r })
    await open('/devices?station_id=1'); await click('device-view-tree'); expect(tree()).toEqual(['二号站1', '一号站6', '空压机4', '电表1', '传感器1'])
  })
  test('列表看着的时候后退到带区域的地址：切到分级，不留看不见的筛选', async () => {
    await open('/devices?station_id=1&area_id=12'); await click('device-view-list'); expect($('device-tree')).toBe(null)
    await router.push('/devices?station_id=1&area_id=11'); await settle(); expect($('device-view-tree').getAttribute('aria-pressed')).toBe('true'); expect(main()).toMatchObject({ station_id: '1', area_id: '11' })
  })
  test('一层没读出来：说出来、能重试，不当成没有设备', async () => {
    await open(); await click('device-view-tree'); api.energyAreas = vi.fn(async () => { throw new ApiError(500, 'x') }); await click('tree-toggle-1//')
    expect($('device-tree').textContent).toContain('没读出来'); expect(tree()).toEqual(['二号站1', '一号站6']); api.energyAreas = vi.fn(async () => ({ items: AREAS }))
    ;[...$('device-tree').querySelectorAll('button')].find((b) => b.textContent.trim() === '重试').click(); await settle(); expect(tree()).toContain('1 号楼3')
  })
  test('选中的项目没读出来：只请求一次，停在报错和重试，不转圈重发', async () => {
    const wait = (ms) => new Promise((r) => setTimeout(r, ms)); api.energyAreas = vi.fn(async () => { await wait(10); throw new ApiError(500, 'x') })
    localStorage.setItem('newco.devices.view', 'tree'); await open('/devices?station_id=1'); await wait(300)
    expect(api.energyAreas).toHaveBeenCalledTimes(1); expect($('device-tree').textContent).toContain('没读出来')
  })
  test('搜索词刚输入就点重置：词清掉，不再按它搜', async () => {
    await open(); const i = $('device-search'), n = mains().length; i.value = '设备2'; i.dispatchEvent(new Event('input')); await nextTick()
    ;[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === '重置').click(); await new Promise((r) => setTimeout(r, 400)); await settle()
    expect($('device-search').value).toBe(''); expect(mains().slice(n).some((p) => p.q)).toBe(false); expect(router.currentRoute.value.query.q).toBeUndefined()
  })
  test('手机：一级一级点进去，到类别才出设备卡片；面包屑能回上一级；可以直接看这一层全部', async () => {
    await open(); await click('device-view-tree'); expect($('device-cards')).toBe(null); expect(drill()).toEqual(['二号站1 台', '一号站6 台'])
    await click('drill-1//'); expect(drill()).toEqual(['1 号楼3 台', '未划区域3 台']); await click('drill-1/11/'); expect(drill()).toEqual(['2 层2 台', '空压机2 台', '电表1 台']); expect($('device-cards')).toBe(null)
    await click('drill-1/12/'); await click('drill-1/12/compressor'); expect($('device-cards').children).toHaveLength(2); expect(text('device-drill')).toContain('全部项目一号站1 号楼2 层空压机')
    await click('crumb-1'); expect(drill()).toEqual(['1 号楼3 台', '未划区域3 台']); expect($('device-cards')).toBe(null)
    expect($('drill-show').textContent).toContain('6 台'); await click('drill-show'); expect($('device-cards').children).toHaveLength(6); await click('drill-back'); await click('drill-1/none/'); expect($('device-cards')).toBe(null)
  })
  test('手机：搜索时直接出结果、分级列表让开；重置回到根层', async () => {
    await open('/devices?station_id=1&area_id=11'); expect($('device-cards')).toBe(null); await type('设备2')
    expect($('device-cards').children).toHaveLength(1); expect(drill()).toEqual([]); expect(text('device-drill')).toContain('1 号楼')
    ;[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === '重置').click(); await settle()
    expect(main()).toEqual({ page: 1, page_size: 20, facets: 'kind,station_id' }); expect($('tree-all').getAttribute('aria-current')).toBe('true'); expect(drill()).toHaveLength(2)
  })
  test('手机：「看这一层全部」时分级列表让开，能回到分级；没有设备卡片时不出分页条', async () => {
    await open('/devices?station_id=1'); await click('device-view-tree'); await click('drill-show'); expect(drill()).toEqual([]); expect($('device-cards').children).toHaveLength(6)
    await click('drill-back'); expect($('device-cards')).toBe(null); expect(drill()).toHaveLength(2); expect($('drill-back')).toBe(null)
    close(); api.devices = vi.fn(async (p) => ({ ...devices(p), total: 60 })); await open('/devices?station_id=1&area_id=11'); expect($('list-pager').className).toContain('max-md:hidden')
    await click('drill-show'); expect($('list-pager').className).not.toContain('max-md:hidden')
  })
  test('点一个节点只请求一次，不出现「新项目配旧区域」；搜索词留着；后退回到上一个节点', async () => {
    await open('/devices?station_id=1&area_id=12&kind=compressor&q=设备'); await click('tree-toggle-2//'); const n = mains().length; await click('tree-2//meter')
    expect(mains().slice(n)).toEqual([{ q: '设备', station_id: '2', kind: 'meter', page: 1, page_size: 20, facets: 'kind,station_id' }])
    router.back(); await settle(); expect($('tree-1/12/compressor').getAttribute('aria-current')).toBe('true'); expect(main()).toMatchObject({ station_id: '1', area_id: '12', kind: 'compressor' })
  })
  test('手机：点下一级后焦点在面包屑的当前这一级；按返回键回上一级，不离开这一页', async () => {
    await open(); await click('device-view-tree'); await click('drill-1//'); expect(document.activeElement.textContent).toBe('一号站'); await click('drill-1/11/'); expect(document.activeElement.textContent).toBe('1 号楼')
    router.back(); await settle(); expect(router.currentRoute.value.path).toBe('/devices'); expect(drill()).toEqual(['1 号楼3 台', '未划区域3 台'])
  })
  test('记住了分级，但带进来的筛选树上没有节点（按网关、多个项目、只有类别）：用列表看，筛选还在', async () => {
    localStorage.setItem('newco.devices.view', 'tree')
    for (const [q, want] of [['gateway_id=gw-1', { gateway_id: 'gw-1' }], ['gateway=gw-1', { gateway_id: 'gw-1' }], ['station_id=1,2', { station_id: '1,2' }], ['kind=meter', { kind: 'meter' }]]) { await open(`/devices?${q}`); expect(on('list'), q).toBe(true); expect(main(), q).toMatchObject(want); close() }
    await open(); expect(on('tree')).toBe(true)   // 没动过他的选择
  })
  test('按网关筛着切到分级：网关筛选去掉，不留看不见的', async () => {
    await open('/devices?gateway_id=gw-1'); await click('device-view-tree'); expect(on('tree')).toBe(true); expect(main()).not.toHaveProperty('gateway_id'); expect($('device-gw-filter')).toBe(null)
  })
  test('看不到区域的人打开带区域的链接：去掉区域，停在这个项目', async () => {
    await open('/devices?station_id=1&area_id=12', { energy: false }); expect(main()).not.toHaveProperty('area_id'); expect($('tree-1//').getAttribute('aria-current')).toBe('true')
  })
  test('区域接口 404 也跳过区域层；区域名按数字排（2 层在 10 层前）；一台都没有的项目说清楚', async () => {
    api.energyAreas = vi.fn(async () => { throw new ApiError(404, 'x') }); await open('/devices?station_id=1'); await click('device-view-tree'); expect(tree()).toContain('空压机4'); close()
    api.energyAreas = vi.fn(async () => ({ items: AREAS })); const real = api.devices; api.devices = vi.fn(async (p) => { const r = await real(p); if (r.facets?.area_id) r.facets.area_id = { 12: 1, 13: 2, none: 3 }; return r })
    await open('/devices?station_id=1&area_id=11'); expect(tree().filter((t) => t.includes('层'))).toEqual(['2 层1', '10 层2']); close()
    await open('/devices?station_id=9', { energy: false }); await click('device-view-tree'); expect($('device-drill').textContent).toContain('这一层下面没有设备')
  })
})
