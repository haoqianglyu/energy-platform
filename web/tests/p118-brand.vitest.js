// P1-18 贴牌前端：brand.js 被 /api/brand 覆盖 / 回退、切项目重取（旧响应不覆盖新的）、联系方式为空保留原文案、「技术支持：刻度云」、
// 品牌设置页权限（服务商看不到开通 / 技术支持字样的可改控件，提交也不带）、上传前检查和后端 422 原话、mock 接口口径。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
const board = vi.hoisted(() => ({ getBrand: null }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({})) }) }
})
vi.mock('../src/api/client.js', async (orig) => ({ ...(await orig()), getBrand: (...a) => board.getBrand(...a) }))

import { brand, applyBrand, loadBrand, resetBrand, brandTitle, showPoweredBy, renewContact, supportText, PLATFORM, POWERED_BY } from '../src/brand.js'
import { bannerFor } from '../src/license.js'
import { contactLine } from '../src/admin/support.js'
import { checkPng, toBase64 } from '../src/admin/brandImage.js'
import { me } from '../src/admin/me.js'
import { ApiError } from '../src/admin/api.js'
import { stationId, selectStation, stopPolling } from '../src/store.js'
import LicenseNote from '../src/components/LicenseNote.vue'
import SiteFooter from '../src/components/icp/SiteFooter.vue'
import { FILINGS } from '../src/icp.js'
import BrandLogo from '../src/components/BrandLogo.vue'
import BrandPanel from '../src/admin/components/BrandPanel.vue'
import { mockAdmin } from '../src/api/mock.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const deferred = () => { let res; const p = new Promise((r) => { res = r }); return { p, res } }
const AGENT = { source: 'agent', name: '锡能云', tagline: '空压站节能服务', logo_light_url: '/api/brand/logo/2/logo_light?v=1', logo_dark_url: null, icon_url: null,
  support: { name: '客服中心', phone: '0510-8000 0512', email: null, hours: '工作日 9:00–18:00' }, show_powered_by: true }
const NO_CONTACT = { ...AGENT, support: { name: null, phone: null, email: null, hours: null } }
// 最小的「PNG」：签名 + IHDR 长度 / 类型 + 宽高（前端只看这些）
const png = (w, h, pad = 0) => { const b = new Uint8Array(33 + pad); b.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13, 73, 72, 68, 82]); const dv = new DataView(b.buffer); dv.setUint32(16, w); dv.setUint32(20, h); return b }
const mounted = []
const mnt = async (C, props) => { const w = mount(C, { props, attachTo: document.body }); mounted.push(w); await settle(); return w }
beforeEach(() => { resetBrand(); for (const k of Object.keys(api)) delete api[k]; Object.values(toast).forEach((f) => f.mockReset()) })
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = '' })

describe('brand.js：接口覆盖与回退', () => {
  test('服务商的牌子覆盖名称 / 副标题 / logo / 客服；平台缺省或结果不像样 → 刻度云', () => {
    applyBrand(AGENT)
    expect([brand.source, brand.name, brand.en, brandTitle(), brand.logo_light_url]).toEqual(['agent', '锡能云', '', '锡能云 · 空压站节能服务', AGENT.logo_light_url])
    applyBrand({ ...AGENT, tagline: null })
    expect(brandTitle()).toBe('锡能云')
    for (const x of [null, { source: 'default', name: '刻度云' }, { source: 'agent', name: '' }]) {
      applyBrand(AGENT); applyBrand(x)
      expect([brand.source, brand.name, brand.en, brand.logo_light_url, showPoweredBy()]).toEqual(['default', PLATFORM.name, PLATFORM.en, null, false])
    }
  })
  test('取失败 = 平台缺省；退出登录复位，路上的请求作废', async () => {
    applyBrand(AGENT)
    await loadBrand(() => Promise.reject(new Error('HTTP 403')), 9)
    expect(brand.name).toBe('刻度云')
    const d = deferred()
    const p = loadBrand(() => d.p)
    resetBrand(); d.res(AGENT); expect(await p).toBe(false)
    expect(brand.source).toBe('default')
  })
  test('先发的请求后回来，不覆盖后发的', async () => {
    const a = deferred(), b = deferred()
    const pa = loadBrand(() => a.p, 1), pb = loadBrand(() => b.p, 2)
    b.res({ source: 'default', name: '刻度云' }); await pb
    a.res(AGENT); expect(await pa).toBe(false)
    expect(brand.source).toBe('default')
  })
  test('「技术支持：刻度云」只在服务商贴牌且没关掉时显示', () => {
    applyBrand(AGENT); expect(showPoweredBy()).toBe(true)
    applyBrand({ ...AGENT, show_powered_by: false }); expect(showPoweredBy()).toBe(false)
    applyBrand({ source: 'default', name: '刻度云', show_powered_by: true }); expect(showPoweredBy()).toBe(false)
  })
})

describe('看板：切项目带 station_id 重取', () => {
  beforeEach(() => { const m = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }) })
  afterEach(() => { stopPolling(); vi.unstubAllGlobals() })
  test('选中项目 → getBrand(站)；再切 → 带新站重取；旧站的响应晚到不覆盖', async () => {
    const calls = []
    board.getBrand = (sid) => { const d = deferred(); calls.push({ sid, d }); return d.p }
    stationId.value = 2; await settle()
    selectStation(3); await settle()
    expect(calls.map((c) => c.sid)).toEqual([2, 3])
    calls[1].d.res({ source: 'default', name: '刻度云' }); await settle()
    calls[0].d.res(AGENT); await settle()
    expect(brand.source).toBe('default')
    selectStation(2); await settle()
    calls[2].d.res(AGENT); await settle()
    expect(brand.name).toBe('锡能云')
    stopPolling(); await settle()
    expect(brand.name).toBe('刻度云')   // 退出：回到平台缺省
  })
})

describe('续费提示：服务商联系方式', () => {
  test('LicenseNote：有联系方式接在后面；为空保留原文案、不出空行；平台缺省也是原文案', async () => {
    applyBrand(AGENT)
    let w = await mnt(LicenseNote, { what: '日报' })
    expect(w.text()).toContain('续费请联系服务商：客服中心 0510-8000 0512 · 工作日 9:00–18:00。')
    applyBrand(NO_CONTACT); await settle()
    expect(w.text()).toContain('续费请联系服务商。'); expect(w.find('[data-testid=renew-contact]').exists()).toBe(false)
    resetBrand(); await settle()
    expect(w.text()).toContain('续费请联系服务商。')
  })
  test('看板横幅：bannerFor 第三个参数有值才接联系方式', () => {
    const l = { state: 'expiring', kind: 'paid', ends_on: '2027-01-01', days_left: 10 }
    expect(bannerFor(l, ['site_manager']).text).toContain('请联系服务商续费；')
    expect(bannerFor(l, ['site_manager'], '0510-8000 0512').text).toContain('请联系服务商续费（0510-8000 0512）；')
    expect(bannerFor({ ...l, state: 'suspended' }, [], '').text).not.toContain('联系')
    applyBrand(NO_CONTACT); expect(renewContact()).toBe('')
    applyBrand({ source: 'default', name: '刻度云', support: { phone: '400-820-1234' } }); expect(renewContact()).toBe('')   // 平台缺省：现有页面不变
  })
  test('管理平台客服行：服务商 →「品牌名客服：…」；服务商没填 → 不显示（不回退平台）；平台缺省 → 平台客服', () => {
    const plat = { name: '平台客服', phone: '400-820-1234', email: '', hours: '' }
    expect(contactLine(AGENT, plat)).toBe('锡能云客服：客服中心 0510-8000 0512 · 工作日 9:00–18:00')
    expect(contactLine(NO_CONTACT, plat)).toBe('')
    expect(contactLine({ source: 'default' }, plat)).toBe('平台客服：平台客服 400-820-1234')
    expect(supportText({ email: 'a@b.cn' })).toBe('a@b.cn')
  })
  test('页脚「技术支持：刻度云」跟 show_powered_by', async () => {
    applyBrand(AGENT)
    const w = await mnt(SiteFooter, { hostname: 'localhost' })
    expect(w.find('[data-testid=powered-by]').text()).toBe(POWERED_BY)
    applyBrand({ ...AGENT, show_powered_by: false }); await settle()
    expect(w.find('[data-testid=powered-by]').exists()).toBe(false)
  })
  test('有备案号的域名（页脚一定渲染）：平台缺省、贴牌关掉时没有技术支持行，贴牌开着有（Codex 第 1 轮必须修）', async () => {
    const host = FILINGS[0].domain
    resetBrand()
    const w = await mnt(SiteFooter, { hostname: host })
    expect(w.find('[data-testid=site-icp-foot]').exists()).toBe(true)
    expect(w.find('[data-testid=powered-by]').exists()).toBe(false)
    applyBrand({ ...AGENT, show_powered_by: false }); await settle()
    expect(w.find('[data-testid=powered-by]').exists()).toBe(false)
    applyBrand(AGENT); await settle()
    expect(w.find('[data-testid=powered-by]').text()).toBe(POWERED_BY)
  })
  test('BrandLogo：平台缺省是 K；服务商有横版 logo 用 logo，没有用图标，都没有用首字；platform 固定 K', async () => {
    const mode = (w) => w.find('[data-brand-mode]').attributes('data-brand-mode')
    expect(mode(await mnt(BrandLogo, { wide: true }))).toBe('platform')
    applyBrand(AGENT); expect(mode(await mnt(BrandLogo, { wide: true }))).toBe('wide')
    expect(mode(await mnt(BrandLogo, {}))).toBe('letter')
    applyBrand({ ...AGENT, icon_url: '/i.png' }); expect(mode(await mnt(BrandLogo, {}))).toBe('icon')
    expect(mode(await mnt(BrandLogo, { platform: true }))).toBe('platform')
  })
})

describe('品牌设置页', () => {
  const D = (o = {}) => ({ agent_id: 2, agent_name: '示例服务商', is_direct: false, configured: true, enabled: true, brand_name: '锡能云', tagline: null,
    support: { name: null, phone: '0510-8000 0512', email: null, hours: null }, show_powered_by: true, images: { logo_light: null, logo_dark: null, icon: null },
    updated_at: null, updated_by: null, can_set_enabled: false, can_set_powered_by: false, ...o })
  const type = async (id, v) => { const el = $(id); el.value = v; el.dispatchEvent(new Event('input')); await settle() }
  const upload = async (kind, bytes) => { const el = $(`brand-file-${kind}`); Object.defineProperty(el, 'files', { configurable: true, value: [new File([bytes], 'x.png', { type: 'image/png' })] }); el.dispatchEvent(new Event('change')); await settle() }

  test('服务商：开通 / 技术支持字样只读显示、没有可改的控件；保存体不带这两项', async () => {
    me.value = { ...fixtureMe('agent_admin') }
    api.agentBrand = vi.fn(async () => D())
    api.saveAgentBrand = vi.fn(async (_, b) => D({ tagline: b.tagline }))
    api.currentBrand = vi.fn(async () => AGENT)
    await mnt(BrandPanel, { agentId: 2 })
    expect($('brand-enabled')).toBeNull(); expect($('brand-powered')).toBeNull()
    expect($('brand-enabled-ro').textContent).toContain('已开通'); expect($('brand-powered-ro').textContent).toContain('显示')
    await type('brand-tagline', '空压站节能服务')
    $('brand-save').click(); await settle()
    expect(api.saveAgentBrand.mock.calls[0]).toEqual([2, { tagline: '空压站节能服务' }])
    expect(api.currentBrand).toHaveBeenCalled()   // 侧栏 / 标题跟着刷新
  })
  test('平台：能开通 / 关闭、改技术支持字样；改了才带', async () => {
    me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
    api.agentBrand = vi.fn(async () => D({ enabled: false, can_set_enabled: true, can_set_powered_by: true }))
    api.saveAgentBrand = vi.fn(async () => D())
    await mnt(BrandPanel, { agentId: 2 })
    $('brand-enabled').click(); $('brand-powered').click(); await settle()
    $('brand-save').click(); await settle()
    expect(api.saveAgentBrand.mock.calls[0][1]).toEqual({ enabled: true, show_powered_by: false })
  })
  test('客服电话为空时提示；开通状态下清空名称不能保存；后端错误原话显示', async () => {
    me.value = { ...fixtureMe('agent_admin') }
    api.agentBrand = vi.fn(async () => D({ support: { name: null, phone: null, email: null, hours: null } }))
    api.saveAgentBrand = vi.fn(async () => { throw new ApiError(422, '客服邮箱：邮箱格式不对', 'brand_invalid') })
    await mnt(BrandPanel, { agentId: 2 })
    expect($('brand-no-phone').textContent).toBe('未填客服电话，客户将看不到联系方式')
    await type('brand-brand_name', '')
    expect($('brand-save').disabled).toBe(true)
    await type('brand-brand_name', '锡能云'); await type('brand-support_hours', '全天')
    $('brand-save').click(); await settle()
    expect($('brand-save-err').textContent).toBe('客服邮箱：邮箱格式不对')
  })
  test('上传：不是 PNG / 太大 / 图标不是正方形 → 前端先提示、不发请求；后端 422 → 显示原话', async () => {
    me.value = { ...fixtureMe('agent_admin') }
    api.agentBrand = vi.fn(async () => D())
    api.putBrandImage = vi.fn(async () => { throw new ApiError(422, '浅色底 logo：PNG 校验和不对（文件损坏）', 'brand_invalid') })
    await mnt(BrandPanel, { agentId: 2 })
    await upload('logo_light', new TextEncoder().encode('<svg xmlns="http://www.w3.org/2000/svg"></svg>'))
    expect($('brand-img-err-logo_light').textContent).toContain('只能传 PNG')
    await upload('icon', png(64, 32))
    expect($('brand-img-err-icon').textContent).toBe('方形图标：必须是正方形（现在是 64×32）')
    const read = vi.spyOn(File.prototype, 'arrayBuffer')
    await upload('logo_dark', png(360, 96, 300 * 1024))
    expect($('brand-img-err-logo_dark').textContent).toContain('超过 256 KB')
    expect(read).not.toHaveBeenCalled()   // 太大的先按 file.size 拦下，不读进内存
    read.mockRestore()
    expect(api.putBrandImage).not.toHaveBeenCalled()
    await upload('logo_light', png(360, 96))
    expect(api.putBrandImage.mock.calls[0][0]).toBe(2)
    expect(api.putBrandImage.mock.calls[0][2]).toBe(toBase64(png(360, 96)))
    expect($('brand-img-err-logo_light').textContent).toBe('浅色底 logo：PNG 校验和不对（文件损坏）')
  })
  test('只读账号：输入框禁用、没有保存和上传按钮', async () => {
    me.value = { ...fixtureMe('agent_admin'), caps: { ...fixtureMe('agent_admin').caps, brand: { access: 'ro', scope: 'agent' } } }
    api.agentBrand = vi.fn(async () => D())
    await mnt(BrandPanel, { agentId: 2 })
    expect($('brand-brand_name').disabled).toBe(true); expect($('brand-save')).toBeNull(); expect($('brand-file-icon')).toBeNull()
  })
})

describe('mock 接口口径（同 newco/api_brand.py）', () => {
  test('服务商：别家 403；改开通 403、带原值照常保存；直营 409；图片不过 422 brand_invalid', () => {
    const ag = fixtureMe('agent_admin'), plat = fixtureMe('platform_admin')
    expect(mockAdmin('GET', '/admin/agents/3/brand', undefined, ag).status).toBe(403)
    expect(mockAdmin('PATCH', '/admin/agents/2/brand', { enabled: false }, ag).status).toBe(403)
    const r = mockAdmin('PATCH', '/admin/agents/2/brand', { enabled: true, show_powered_by: true, tagline: '新副标题' }, ag)
    expect([r.status, r.json.tagline, r.json.can_set_enabled]).toEqual([200, '新副标题', false])
    expect(mockAdmin('PATCH', '/admin/agents/1/brand', { tagline: 'x' }, plat).status).toBe(409)
    const bad = mockAdmin('PUT', '/admin/agents/2/brand/images/icon', { png_base64: toBase64(png(64, 32)) }, ag)
    expect([bad.status, bad.json.code]).toEqual([422, 'brand_invalid'])
    expect(mockAdmin('GET', '/brand', undefined, ag).json.name).toBe('锡能云')
    expect(mockAdmin('GET', '/brand', undefined, plat).json).toMatchObject({ source: 'default', support: { phone: '400-820-1234' } })   // 缺省带平台客服（同后端）
  })
  test('mock：station_id 看不到和不存在是同一个 403 out_of_scope（同后端，Codex 第 1 轮建议）', () => {
    const ag = fixtureMe('agent_admin')
    const deny = [mockAdmin('GET', '/brand?station_id=11', undefined, ag), mockAdmin('GET', '/brand?station_id=99999', undefined, ag)]
    expect(deny.map((r) => [r.status, r.json.code, r.json.detail])).toEqual([[403, 'out_of_scope', 'station_id 不在你的可见范围'], [403, 'out_of_scope', 'station_id 不在你的可见范围']])
    expect(mockAdmin('GET', '/brand?station_id=21', undefined, ag).json.name).toBe('锡能云')
    // 可见项目不在固定种子表里（项目列表的数据源）也要能取（Codex 第 2 轮建议）
    const extra = mockAdmin('GET', '/admin/projects?page_size=200', undefined, ag).json.items.map((p) => p.id).filter((id) => ![11, 12, 21, 22, 31].includes(id))
    for (const id of extra) expect(mockAdmin('GET', `/brand?station_id=${id}`, undefined, ag).status).toBe(200)
    expect(extra.length).toBeGreaterThan(0)
  })
  test('mock：服务商停用 → 其客户看到缺省；重新启用原样恢复', () => {
    const ag = fixtureMe('agent_admin'), plat = { ...fixtureMe('platform_admin'), username: 'admin' }
    expect(mockAdmin('POST', '/admin/agents/2/disable', { confirm: 'agt-wuxi' }, plat).status).toBe(200)
    expect(mockAdmin('GET', '/brand', undefined, ag).json.source).toBe('default')
    expect(mockAdmin('POST', '/admin/agents/2/enable', { confirm: 'agt-wuxi' }, plat).status).toBe(200)
    expect(mockAdmin('GET', '/brand', undefined, ag).json.name).toBe('锡能云')
  })
})
