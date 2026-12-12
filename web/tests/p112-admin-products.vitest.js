// P1-12 管理平台的产品模块：签合同 / 续费对话框勾模块（至少一个、缺省值、提交体）、许可卡片显示模块、「改开通模块」只给平台管理员；
// mock：签合同读 products，实验台在看板和管理平台站码一致（st-lab-01），减成单模块 → 看板站点列表和菜单跟着变。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0, counts: {} })) }) }
})
import { me } from '../src/admin/me.js'
import StageBar from '../src/admin/components/StageBar.vue'
import LicenseCard from '../src/admin/components/LicenseCard.vue'
import { mockAdmin, mockStations, _mockTestDb } from '../src/api/mock.js'
import { navFor } from '../src/nav.js'
import { stationProducts, pagesOf } from '../src/products.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const type = async (el, v) => { el.value = v; el.dispatchEvent(new Event('input')); await settle() }
const tick = async (id) => { $(id).querySelector('input').click(); await settle() }
const checked = (id) => $(id).querySelector('input').checked
const P = (id, stage) => ({ id, code: `st-${id}`, name: `项目 ${id}`, stage, stage_name: '', signed_on: null, lead_days: null, lead_overdue: false })
const LIC = (o = {}) => ({ station_id: 9, code: 'st-9', name: '项目 9', enforced: false, state: 'active', starts_on: '2026-01-01', ends_on: '2027-01-01', days_left: 30, reminder: null, blocked: false,
  kind: 'paid', note: null, license_id: 5, products: ['ops'], history: [{ id: 5, kind: 'paid', starts_on: '2026-01-01', ends_on: '2027-01-01', note: null, created_by: 'x', created_at: '2026-01-01T09:00:00+08:00', products: ['ops'] }], ...o })
const mounted = []
const mnt = async (C, props) => { const w = mount(C, { props, attachTo: document.body }); mounted.push(w); await settle(); return w }
let anim
beforeEach(() => {
  for (const k of Object.keys(api)) delete api[k]
  Object.values(toast).forEach((f) => f.mockReset())
  me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })
})
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = ''; Element.prototype.animate = anim })

describe('标记已签合同：勾选模块', () => {
  test('缺省两个都勾；都去掉 = 不能提交、提示至少选一个；提交体带 products', async () => {
    api.signProject = vi.fn(async () => ({ stage: 'signed' }))
    await mnt(StageBar, { project: P(9, 'lead') })
    $('stage-sign').click(); await settle()
    expect([checked('sign-products-energy'), checked('sign-products-ops')]).toEqual([true, true])
    await type($('sign-contract'), 'HT-9'); await type($('stage-confirm'), 'st-9')
    await tick('sign-products-energy'); await tick('sign-products-ops')
    expect($('stage-ok').disabled).toBe(true)
    expect($('sign-products-hint').textContent).toBe('至少选一个模块')
    expect($('stage-missing').textContent).toContain('产品模块')
    await tick('sign-products-ops')
    expect($('stage-ok').disabled).toBe(false)
    $('stage-ok').click(); await settle()
    expect(api.signProject.mock.calls[0][1]).toMatchObject({ contract_no: 'HT-9', products: ['ops'], confirm: 'st-9' })
  })
})

describe('许可卡片', () => {
  test('显示开通了哪些模块，历史每行也写', async () => {
    api.projectLicense = async () => LIC({ products: ['energy', 'ops'] })
    await mnt(LicenseCard, { project: P(9, 'delivered') })
    expect($('lic-模块').textContent).toBe('能源管理、设备运维')
    expect($('lic-history').textContent).toContain('设备运维')
  })
  test('客户侧也显示模块（只读、没有改模块入口）；未开通（跟进阶段）不显示模块', async () => {
    me.value = { ...fixtureMe('site_manager'), username: 'lab' }
    api.projectLicense = async () => { const { kind, note, license_id, history, ...x } = LIC(); return x }
    await mnt(LicenseCard, { project: P(9, 'delivered') })
    expect($('lic-模块').textContent).toBe('设备运维'); expect($('lic-products')).toBeNull()
    mounted.pop().unmount(); document.body.innerHTML = ''
    me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
    api.projectLicense = async () => ({ ...LIC(), state: 'not_activated', products: null, starts_on: null, ends_on: null, license_id: null, history: [] })
    await mnt(LicenseCard, { project: P(9, 'lead') })
    expect($('lic-模块')).toBeNull(); expect($('lic-products')).toBeNull()
  })
  test('「改开通模块」只给平台管理员：服务商看不到', async () => {
    api.projectLicense = async () => LIC()
    await mnt(LicenseCard, { project: P(9, 'delivered') })
    expect($('lic-products')).not.toBeNull()
    mounted.pop().unmount(); document.body.innerHTML = ''
    me.value = { ...fixtureMe('agent_admin'), username: 'agent_demo' }
    await mnt(LicenseCard, { project: P(9, 'delivered') })
    expect($('lic-模块').textContent).toBe('设备运维'); expect($('lic-products')).toBeNull(); expect($('lic-renew')).toBeNull()
  })
  test('改开通模块：缺省沿用当前、和当前相同不能提交、说明到期日不变；提交只带模块和站码', async () => {
    api.projectLicense = async () => LIC()
    api.setLicenseProducts = vi.fn(async (id, b) => LIC({ products: b.products }))
    await mnt(LicenseCard, { project: P(9, 'delivered') })
    $('lic-products').click(); await settle()
    expect([checked('lic-prods-energy'), checked('lic-prods-ops')]).toEqual([false, true])
    expect($('confirm-danger').textContent).toContain('到期日不变（2027-01-01）')
    await type(document.body.querySelector('#confirm-input'), 'st-9')
    expect($('confirm-ok').disabled).toBe(true)   // 没改
    await tick('lic-prods-energy')
    expect($('confirm-ok').disabled).toBe(false)
    $('confirm-ok').click(); await settle()
    expect(api.setLicenseProducts).toHaveBeenCalledWith(9, { products: ['energy', 'ops'], note: null, confirm: 'st-9' })
    expect($('lic-模块').textContent).toBe('能源管理、设备运维')
    expect(toast.success.mock.calls[0][0]).toContain('到期日不变')
  })
  test('续费：模块缺省沿用当前，提交体带 products；都去掉不能提交', async () => {
    api.projectLicense = async () => LIC()
    api.renewLicense = vi.fn(async () => LIC())
    await mnt(LicenseCard, { project: P(9, 'delivered') })
    $('lic-renew').click(); await settle()
    expect([checked('renew-products-energy'), checked('renew-products-ops')]).toEqual([false, true])
    await type(document.body.querySelector('#confirm-input'), 'st-9')
    await tick('renew-products-ops'); expect($('confirm-ok').disabled).toBe(true)
    await tick('renew-products-energy'); expect($('confirm-ok').disabled).toBe(false)
    $('confirm-ok').click(); await settle()
    expect(api.renewLicense.mock.calls[0][1]).toMatchObject({ products: ['energy'], confirm: 'st-9' })
  })
})

describe('mock 一致性', () => {
  const plat = () => ({ ...fixtureMe('platform_admin'), username: 'admin', display_name: '平台' })
  test('签合同读请求里的 products；不带 = 两个都开；坏值 422', () => {
    const s = _mockTestDb.stations.find((x) => x.id === 62), snap = { ...s }, n = _mockTestDb.licenses.length
    const body = { contract_no: 'HT-1', signed_on: '2026-12-09', license_starts_on: '2026-12-09', license_ends_on: '2027-12-08', confirm: s.code }
    try {
      expect(mockAdmin('POST', '/admin/projects/62/sign', { ...body, products: ['x'] }, plat()).status).toBe(422)
      expect(mockAdmin('POST', '/admin/projects/62/sign', { ...body, products: ['ops', 'ops'] }, plat()).status).toBe(200)
      expect(mockAdmin('GET', '/admin/projects/62/license', undefined, plat()).json.products).toEqual(['ops'])
      Object.assign(s, snap); _mockTestDb.licenses.splice(n)
      expect(mockAdmin('POST', '/admin/projects/62/sign', body, plat()).status).toBe(200)
      expect(mockAdmin('GET', '/admin/projects/62/license', undefined, plat()).json.products).toEqual(['energy', 'ops'])
    } finally { Object.assign(s, snap); _mockTestDb.licenses.splice(n) }
  })
  test('实验台两边站码一致：管理平台减成只开能源 → 看板站点列表和菜单跟着变；加回两个又出来', () => {
    const n = _mockTestDb.licenses.length
    const st = () => mockStations()
    const lab = () => st().stations.find((x) => x.name === '实验台空压站')
    try {
      expect(lab().code).toBe(_mockTestDb.stations.find((x) => x.id === 11).code)
      expect(mockAdmin('POST', '/admin/projects/11/license/products', { products: ['energy'], confirm: lab().code }, plat()).status).toBe(200)
      expect(lab().products).toEqual(['energy'])
      const menu = () => navFor({ roles: [] }, stationProducts(st(), lab().id), pagesOf(st())).map((x) => x.name)
      expect(menu()).not.toContain('realtime'); expect(menu()).not.toContain('report')
      expect(mockAdmin('POST', '/admin/projects/11/license/products', { products: ['energy', 'ops'], confirm: lab().code }, plat()).status).toBe(200)
      expect(lab().products).toEqual(['energy', 'ops']); expect(menu()).toContain('realtime')
    } finally { _mockTestDb.licenses.splice(n) }
  })
})
