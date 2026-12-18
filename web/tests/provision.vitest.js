// 开通包页：真组件，只 mock 接口
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => api[k](...a) }) }))
import { ApiError } from '../src/admin/api.js'
import { me } from '../src/admin/me.js'
import Provision from '../src/admin/views/Provision.vue'

const NAMES = { waiting: '已生成未上线', none: '未生成', in_use: '使用中', revoked: '已作废', disabled: '网关已停用', static: '静态账号' }
const T = '2026-12-18T09:30:00+08:00'
const G = (id, state, x = {}) => ({ id, display_code: id.toUpperCase(), name: `${id} 网关`, project: { id: 3, code: 's3', name: '三号站' }, tenant_name: '客户', config_source: 'db', state, state_name: NAMES[state], issued_at: null, issued_by: null, revoked_at: null, revoked_by: null, first_seen_at: null, last_data_at: null, ...x })
const on = { issued_at: T, issued_by: 'platform-admin' }
const ROWS = [G('gw-a', 'waiting', on), G('gw-b', 'none'), G('gw-c', 'in_use', on), G('gw-d', 'revoked', { ...on, revoked_at: T, revoked_by: 'boss' }), G('gw-e', 'disabled', on), G('gw-f', 'disabled'), G('gw-s', 'static')]
const PAGE = (o = {}) => ({ items: ROWS, page: 1, page_size: 20, total: 7, counts: { waiting: 1, none: 1, in_use: 1, revoked: 1, disabled: 2, static: 1 }, mqtt_db_auth: true, ...o })
const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`), click = async (s) => { $(s).click(); await settle() }
const acts = (id) => [...$(`pv-card-${id}`).querySelectorAll('button')].map((b) => b.textContent.trim())
const type = async (v) => { const i = document.body.querySelector('#confirm-input'); i.value = v; i.dispatchEvent(new Event('input')); await settle() }
const mounted = []; let anim
async function open(path = '/gateway-provisions') {
  me.value = { ...fixtureMe('platform_admin'), features: { gateway_provision: true } }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/gateway-provisions', component: Provision }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push(path); await router.isReady(); mounted.push(mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })); await settle(); return router
}
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  Object.assign(api, { gatewayProvisions: vi.fn(async () => PAGE()), stations: vi.fn(async () => []), revokeGatewayCredentials: vi.fn(async () => ({ broker_sync: { ok: true } })), gatewayCredentials: vi.fn(async () => ({ blob: new Blob(['zip-secret']), filename: 'newco-gw-b-provision.zip', action: 'issued', brokerSync: 'ok' })),
    gateway: vi.fn(async () => ({ credentials: [{ id: 2, issued_at: T, issued_by: 'platform-admin', revoked_at: null }, { id: 1, issued_at: T, issued_by: null, revoked_at: T }] })) })
})
afterEach(() => { mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; Element.prototype.animate = anim; vi.restoreAllMocks() })

describe('开通包页', () => {
  test('每种状态能做什么：静态账号没有按钮；停用的不能生成，还有账号就能作废；没账号的不出作废', async () => {
    await open()
    expect(Object.fromEntries(ROWS.map((g) => [g.id, acts(g.id)]))).toEqual({ 'gw-a': ['重置并下载', '作废', '签发记录'], 'gw-b': ['生成并下载'], 'gw-c': ['重置并下载', '作废', '签发记录'], 'gw-d': ['生成并下载', '签发记录'], 'gw-e': ['作废', '签发记录'], 'gw-f': [], 'gw-s': [] })
    for (const g of ROWS) for (const [k, t] of [['issue', /下载/], ['revoke', /作废/], ['hist', /记录/]]) expect(!!$(`pv-${k}-${g.id}`), `${g.id} ${k}`).toBe(acts(g.id).some((x) => t.test(x)))   // 电脑上的表和手机卡片一致
    expect($('pv-card-gw-s').textContent).toContain('这里不能操作'); expect($('pv-card-gw-e').textContent).toContain('启用，才能生成')
    expect($('pv-seg-all').textContent).toBe('全部7'); expect($('pv-seg-disabled').textContent).toBe('网关已停用2')
  })
  test('作废：要输对网关编号才能点；成功后说清楚并刷新', async () => {
    await open(); await click('pv-revoke-gw-c'); expect($('confirm-danger').textContent).toContain('作废后网关立即掉线、数据中断'); expect($('confirm-ok').disabled).toBe(true)
    await type('gw-a'); expect($('confirm-ok').disabled).toBe(true); await type('gw-c'); await click('confirm-ok')
    expect(api.revokeGatewayCredentials).toHaveBeenCalledWith('gw-c', 'gw-c'); expect($('pv-said').textContent).toBe('GW-C 已作废，网关几秒内掉线。'); expect(api.gatewayProvisions).toHaveBeenCalledTimes(2)
  })
  test('作废了但没同步到 broker：说网关暂时还能连，不说已掉线', async () => {
    api.revokeGatewayCredentials = vi.fn(async () => ({ broker_sync: { ok: false } })); await open(); await click('pv-revoke-gw-c'); await type('gw-c'); await click('confirm-ok')
    expect($('pv-said').textContent).toContain('暂时还能连'); expect($('pv-said').textContent).not.toContain('几秒内掉线')
  })
  test('作废失败：原因写在确认框里，框不关', async () => {
    api.revokeGatewayCredentials = vi.fn(async () => { throw new ApiError(409, '这台网关没有有效账号，可能已经作废，请刷新', 'state_changed') }); await open(); await click('pv-revoke-gw-c'); await type('gw-c'); await click('confirm-ok')
    expect($('confirm-danger').textContent).toContain('可能已经作废'); expect($('pv-said')).toBe(null)
  })
  test('生成并下载：下载后提醒只出现一次；地址用完就收回，不留 Blob', async () => {
    const make = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x'), drop = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {}); vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    await open(); await click('pv-issue-gw-b'); expect($('confirm-danger').textContent).toContain('生成开通包'); await type('gw-b'); await click('confirm-ok')
    expect(api.gatewayCredentials).toHaveBeenCalledWith('gw-b', 'gw-b'); expect(make).toHaveBeenCalledTimes(1); expect($('gw-cred-done').textContent).toContain('只出现这一次'); expect($('gw-cred-done').textContent).toContain('newco-gw-b-provision.zip')
    await vi.waitFor(() => expect(drop).toHaveBeenCalledWith('blob:x'), { timeout: 2000 }); expect(document.body.innerHTML).not.toContain('zip-secret')
  })
  test('已有账号的叫重置，写明旧密码会失效', async () => {
    await open(); await click('pv-issue-gw-a'); expect($('confirm-danger').textContent).toContain('重置账号并下载开通包'); expect($('confirm-danger').textContent).toContain('旧密码会被吊销')
  })
  test('签发记录：点开才取；没读出来能重试', async () => {
    await open(); expect(api.gateway).not.toHaveBeenCalled(); await click('pv-hist-gw-a'); expect(api.gateway).toHaveBeenCalledWith('gw-a')
    expect([...$('pv-history').querySelectorAll('li')].map((l) => l.textContent.includes('有效'))).toEqual([true, false]); expect($('pv-history').querySelectorAll('li')[1].textContent).toContain('已吊销')
  })
  test('签发记录读失败', async () => {
    api.gateway = vi.fn(async () => { throw new ApiError(500, 'x') }); await open(); await click('pv-hist-gw-a'); expect($('pv-history').textContent).toContain('没读出来')
    api.gateway = vi.fn(async () => ({ credentials: [] })); [...$('pv-history').querySelectorAll('button')].find((b) => b.textContent.trim() === '重试').click(); await settle(); expect($('pv-history').textContent).not.toContain('没读出来')
  })
  test('服务端没开库生成账号：说明原因，生成和作废都点不了', async () => {
    api.gatewayProvisions = vi.fn(async () => PAGE({ mqtt_db_auth: false })); await open(); expect($('pv-noauth').textContent).toContain('MQTT_DB_AUTH=0')
    expect($('pv-issue-gw-b').disabled).toBe(true); expect($('pv-revoke-gw-c').disabled).toBe(true); expect($('pv-hist-gw-c').disabled).toBe(false)
  })
  test('状态筛选进请求和地址栏；空的和读失败的分开说', async () => {
    const router = await open(); await click('pv-seg-waiting'); expect(api.gatewayProvisions.mock.calls.at(-1)[0]).toMatchObject({ state: 'waiting' }); expect(router.currentRoute.value.query.state).toBe('waiting')
    api.gatewayProvisions = vi.fn(async () => PAGE({ items: [], total: 0 })); await click('pv-reset'); expect($('pv-cards').textContent).toContain('还没有登记网关')
    api.gatewayProvisions = vi.fn(async () => { throw new ApiError(500, 'x') }); await click('pv-seg-none'); expect($('pv-cards').textContent).toContain('加载失败'); expect($('pv-cards').textContent).not.toContain('还没有登记网关')
  })
})
