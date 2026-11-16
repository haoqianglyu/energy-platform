// P4 设备库 / 型号库（列表分页规范 §8 P4）：真 vue-router（内存历史）+ 真 useServerList / ListPager，只 mock 接口。
// 覆盖：翻页、点页码、跳页、首末页、每页条数、切筛选回第一页、地址栏双向同步、型号库多值筛选进请求。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({ assets: null, models: null }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, assets: (...a) => api.assets(...a), models: (...a) => api.models(...a), agents: async () => [],
    modelCategories: async () => [{ code: 'power_meter', name: '电表', group_name: '计量', status: 'active' }, { code: 'pump', name: '水泵', group_name: '动力', status: 'active' }],
    modelBrands: async () => [{ id: 1, code: 'acme', name: 'ACME', status: 'active' }] } }
})
import { me } from '../src/admin/me.js'
import Registry from '../src/admin/views/Registry.vue'
import Models from '../src/admin/views/Models.vue'

const ASSETS = Array.from({ length: 95 }, (_, i) => ({ id: 1000 - i, sn: `SN-${String(i + 1).padStart(3, '0')}`, asset_code: `KD-${i}`, status: 'allocated', model: { id: 1, model_no: 'M1', name: '电表' }, agent: null, project: null }))
const MODELS = Array.from({ length: 130 }, (_, i) => ({ id: i + 1, model_no: `X-${String(i + 1).padStart(3, '0')}`, name: `型号 ${i + 1}`, category_code: 'power_meter', category_name: '电表', brand_id: 1, brand_name: 'ACME', status: 'active', verify: 'manual', variant_count: 1, latest_version: 1 }))
const pageOf = (rows, p, facets) => {
  const size = Number(p.page_size || 20), page = Number(p.page || 1)
  return { items: rows.slice((page - 1) * size, page * size), page, page_size: size, total: rows.length, ...(p.facets ? { facets } : {}) }
}
const listCalls = (fn) => fn.mock.calls.map((c) => c[0]).filter((p) => Number(p.page_size) !== 1)   // 去掉统计卡 / facets 的 page_size=1 请求
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const mounted = []
async function setup(path) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/registry', component: Registry }, { path: '/models', component: Models }, { path: '/models/:id', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w)
  await settle()
  return { w, router, q: () => router.currentRoute.value.query }
}
beforeEach(() => {
  me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  api.assets = vi.fn(async (p) => (p.status === 'online' ? { items: [], page: 1, page_size: 1, total: 3 } : pageOf(ASSETS, p, { status: { allocated: 95 } })))
  api.models = vi.fn(async (p) => pageOf(MODELS, p, { category: { power_meter: 130 }, brand: { 1: 130 }, status: { active: 130 } }))
})
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = '' })

describe('设备库（Registry）', () => {
  test('首屏 page=1 / page_size=20；下一页、点页码、末页、首页都发请求并写地址栏', async () => {
    const { w, q } = await setup('/registry')
    expect(listCalls(api.assets).at(-1)).toMatchObject({ page: 1, page_size: 20 })
    expect(w.text()).toContain('SN-001')
    await w.get('[data-testid="pager-next"]').trigger('click'); await settle()
    expect(listCalls(api.assets).at(-1).page).toBe(2)
    expect(q().page).toBe('2')
    expect(w.text()).toContain('SN-021')
    await w.get('[data-testid="pager-p3"]').trigger('click'); await settle()
    expect(listCalls(api.assets).at(-1).page).toBe(3)
    await w.get('[data-testid="pager-last"]').trigger('click'); await settle()
    expect(listCalls(api.assets).at(-1).page).toBe(5)
    expect(w.text()).toContain('SN-095')
    await w.get('[data-testid="pager-first"]').trigger('click'); await settle()
    expect(listCalls(api.assets).at(-1).page).toBe(1)
    expect(q().page).toBeUndefined()
  })

  test('跳页：输入页码回车跳过去；超出末页按末页', async () => {
    const { w, q } = await setup('/registry')
    const jump = w.get('[data-testid="pager-jump"]')
    jump.element.value = '4'; await jump.trigger('input'); await jump.trigger('keydown', { key: 'Enter' }); await settle()
    expect(listCalls(api.assets).at(-1).page).toBe(4)
    expect(q().page).toBe('4')
    jump.element.value = '99'; await jump.trigger('input'); await jump.trigger('keydown', { key: 'Enter' }); await settle()
    expect(listCalls(api.assets).at(-1).page).toBe(5)
  })

  test('切状态页签回第一页并进地址栏；地址栏带的页码 / 状态 / 每页条数首屏就生效', async () => {
    const { w, q } = await setup('/registry?page=3&status=allocated&page_size=50')
    expect(listCalls(api.assets)[0]).toMatchObject({ page: 3, status: 'allocated', page_size: 50 })
    await w.get('[data-testid="st-installed"]').trigger('click'); await settle()
    expect(listCalls(api.assets).at(-1)).toMatchObject({ page: 1, status: 'installed', page_size: 50 })
    expect(q()).toMatchObject({ status: 'installed', page_size: '50' })
    expect(q().page).toBeUndefined()
  })

  test('统计卡：生命周期数量来自一次 facets=status，在线另取 total', async () => {
    const { w } = await setup('/registry')
    const ps = api.assets.mock.calls.map((c) => c[0])
    expect(ps.filter((p) => p.facets === 'status')).toHaveLength(1)
    expect(ps.some((p) => p.status === 'online' && p.page_size === 1)).toBe(true)
    expect(w.get('[data-testid="count-allocated"]').text()).toContain('95')
    expect(w.get('[data-testid="count-online"]').text()).toContain('3')
  })
})

describe('型号库（Models）', () => {
  test('型号页签分页 + facets；多值筛选从地址栏进请求', async () => {
    const { w, q } = await setup('/models?category=power_meter,pump')
    const first = listCalls(api.models)[0]
    expect(first).toMatchObject({ page: 1, page_size: 20, category: 'power_meter,pump' })
    expect(first.facets).toContain('category')
    expect(w.get('[data-testid="tab-models"]').text()).toContain('130')
    await w.get('[data-testid="pager-last"]').trigger('click'); await settle()
    expect(listCalls(api.models).at(-1).page).toBe(7)
    expect(q()).toMatchObject({ page: '7', category: 'power_meter,pump' })
    expect(w.text()).toContain('X-130')
  })
})
