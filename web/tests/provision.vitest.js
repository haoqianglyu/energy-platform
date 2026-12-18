// 开通包页：真组件，只 mock 接口
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick, ref, toRaw } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/auth.js', async (orig) => ({ ...(await orig()), ensureUser: async () => ({ username: 'u' }) }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => api[k](...a) }) }))
import { ApiError } from '../src/admin/api.js'
import { me } from '../src/admin/me.js'
import Provision from '../src/admin/views/Provision.vue'
import Combobox from '@/components/form/Combobox.vue'
import GatewayCredDialogs from '../src/admin/components/GatewayCredDialogs.vue'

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
    await open(); await click('pv-revoke-gw-c'); expect($('confirm-danger').textContent).toContain('作废后网关立即掉线、数据中断，会产生网关离线告警。恢复要重新生成开通包并到现场重装。'); expect($('confirm-ok').disabled).toBe(true)
    await type('gw-a'); expect($('confirm-ok').disabled).toBe(true); await type('gw-c'); await click('confirm-ok')
    expect(api.revokeGatewayCredentials).toHaveBeenCalledWith('gw-c', 'gw-c'); expect($('pv-said').textContent).toBe('GW-C 已作废，网关几秒内掉线。'); expect(api.gatewayProvisions).toHaveBeenCalledTimes(2)
  })
  test('作废了但没同步到 broker：说网关暂时还能连，不说已掉线', async () => {
    api.revokeGatewayCredentials = vi.fn(async () => ({ broker_sync: { ok: false } })); await open(); await click('pv-revoke-gw-c'); await type('gw-c'); await click('confirm-ok')
    expect($('pv-said').textContent).toContain('暂时还能连'); expect($('pv-said').textContent).not.toContain('几秒内掉线')
  })
  test('作废失败：原因写在确认框里，框不关', async () => {
    api.revokeGatewayCredentials = vi.fn(async () => { throw new ApiError(409, '这台网关没有有效账号，可能已经作废，请刷新', 'state_changed') }); await open(); await click('pv-revoke-gw-c'); await type('gw-c'); await click('confirm-ok')
    expect($('confirm-danger').textContent).toContain('可能已经作废'); expect($('pv-said')).toBe(null); expect($('confirm-danger').querySelector('[role=alert]').textContent).toContain('可能已经作废')
  })
  test('生成并下载：下载后提醒只出现一次；地址用完就收回，不留 Blob', async () => {
    const make = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x'), drop = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {}); vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    api.gateway = vi.fn(async () => ({ credentials: [] })); await open(); await click('pv-issue-gw-b'); expect($('confirm-danger').textContent).toContain('生成开通包'); await type('gw-b'); await click('confirm-ok')
    expect(api.gatewayCredentials).toHaveBeenCalledWith('gw-b', 'gw-b'); expect(make).toHaveBeenCalledTimes(1); expect($('gw-cred-done').textContent).toContain('只出现这一次'); expect($('gw-cred-done').textContent).toContain('newco-gw-b-provision.zip')
    await vi.waitFor(() => expect(drop).toHaveBeenCalledWith('blob:x'), { timeout: 2000 }); expect(document.body.innerHTML).not.toContain('zip-secret')
  })
  test('下载完组件里不留 Blob：组件状态和发给父组件的事件里都没有', async () => {
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x'); vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {}); vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    await open(); await click('pv-issue-gw-b'); await type('gw-b'); await click('confirm-ok')
    const c = mounted.at(-1).findComponent(GatewayCredDialogs), page = mounted.at(-1).findComponent(Provision)
    const hasBlob = (v, seen = new Set()) => { const x = toRaw(v?.__v_isRef ? v.value : v); if (x instanceof Blob) return true; if (!x || typeof x !== 'object' || x instanceof Node || seen.has(x)) return false; seen.add(x); return Object.values(x).some((y) => hasBlob(y, seen)) }
    expect(hasBlob({ a: ref([new Blob(['x'])]) })).toBe(true)   // 找得到才算数
    const state = (w) => Object.fromEntries(Object.entries(toRaw(w.vm.$.devtoolsRawSetupState ?? w.vm.$.setupState)).filter(([, v]) => typeof v !== 'function'))
    expect(Object.keys(state(c))).toContain('pack'); expect(hasBlob(state(c).pack)).toBe(false)
    for (const k of Object.keys(state(c))) expect(hasBlob(state(c)[k]), k).toBe(false)
    for (const k of ['target', 'kind', 'said', 'hist', 'meta']) expect(hasBlob(state(page)[k]), k).toBe(false)
    expect(c.emitted('done')).toHaveLength(1); expect(hasBlob(c.emitted('done'))).toBe(false)
  })
  test('签发记录：先点 A 再点 B，A 晚到不盖 B；关掉以后才回来的不再弹出', async () => {
    const wait = {}; api.gateway = vi.fn((id) => new Promise((f) => { wait[id] = f })); const one = (by) => ({ credentials: [{ id: 1, issued_at: T, issued_by: by, revoked_at: null }] })
    await open(); await click('pv-hist-gw-a'); await click('pv-hist-gw-c'); wait['gw-c'](one('人丙')); await settle(); wait['gw-a'](one('人甲')); await settle()
    expect($('pv-history').textContent).toContain('GW-C'); expect($('pv-history').textContent).toContain('人丙'); expect($('pv-history').textContent).not.toContain('人甲')
    await click('pv-hist-gw-d'); document.body.querySelector('[data-testid="pv-history"] [data-slot="dialog-close"]').click(); await settle(); wait['gw-d'](one('人丁')); await settle()
    expect(document.body.textContent).not.toContain('人丁'); const d = $('pv-history'); expect(!d || d.getAttribute('data-state') === 'closed').toBe(true)
  })
  test('账号改动没同步到 broker：清单上一直提示，同步好了或没开库账号就不提', async () => {
    for (const [o, want] of [[{ broker_ok: false }, true], [{ broker_ok: true }, false], [{ broker_ok: null }, false], [{}, false], [{ broker_ok: false, mqtt_db_auth: false }, false]]) {
      api.gatewayProvisions = vi.fn(async () => PAGE(o)); await open(); expect(!!$('pv-broker'), JSON.stringify(o)).toBe(want); mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    }
  })
  test('直接输入地址：开关关、服务商和客户账号都送回落地页，平台开着才进得去', async () => {
    const { router: real } = await import('../src/admin/router.js')
    for (const [role, features, want] of [['platform_admin', {}, false], ['agent_admin', { gateway_provision: true }, false], ['site_manager', { gateway_provision: true }, false], ['platform_admin', { gateway_provision: true }, true]]) {
      me.value = { ...fixtureMe(role), username: 'u', features }; await real.push('/account'); await real.push('/gateway-provisions'); expect(real.currentRoute.value.path === '/gateway-provisions', role).toBe(want)
      if (want) expect(real.currentRoute.value.matched.at(-1).components.default).toBeTruthy()
    }
    me.value = null
  })
  test('搜索和按项目筛都进请求', async () => {
    api.stations = vi.fn(async () => [{ id: 3, name: '三号站', code: 's3' }, { id: 4, name: '四号站', code: 's4' }]); await open()
    const i = $('pv-search'); i.value = '泵房'; i.dispatchEvent(new Event('input')); await new Promise((r) => setTimeout(r, 350)); await settle(); expect(api.gatewayProvisions.mock.calls.at(-1)[0]).toMatchObject({ q: '泵房' })
    const box = mounted.at(-1).findComponent(Combobox); expect(box.props('options').map((o) => o.label)).toEqual(['三号站', '四号站']); box.vm.$emit('update:modelValue', '4'); await settle()
    expect(api.gatewayProvisions.mock.calls.at(-1)[0]).toMatchObject({ q: '泵房', station_id: '4' })
  })
  test('手上有清单时又读失败：说出来、能重试，旧清单留着', async () => {
    await open(); api.gatewayProvisions = vi.fn(async () => { throw new ApiError(500, 'x') }); await click('pv-revoke-gw-c'); await type('gw-c'); await click('confirm-ok')
    expect($('pv-said').textContent).toContain('已作废'); expect($('pv-stale').textContent).toContain('加载失败'); expect($('pv-card-gw-c')).not.toBe(null)
    api.gatewayProvisions = vi.fn(async () => PAGE()); $('pv-stale').querySelector('button').click(); await settle(); expect($('pv-stale')).toBe(null)
  })
  test('作废没成（可能别人已经作废）：清单重新取', async () => {
    api.revokeGatewayCredentials = vi.fn(async () => { throw new ApiError(409, '可能已经作废', 'state_changed') }); await open(); await click('pv-revoke-gw-c'); await type('gw-c'); await click('confirm-ok'); expect(api.gatewayProvisions).toHaveBeenCalledTimes(2)
  })
  test('清单开久了别人已经生成过：打开「生成」时再问一次，改说重置；问不到就按清单', async () => {
    await open(); await click('pv-issue-gw-b'); expect(api.gateway).toHaveBeenCalledWith('gw-b'); expect($('confirm-danger').textContent).toContain('旧密码会被吊销')
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; api.gateway = vi.fn(async () => { throw new ApiError(500, 'x') }); await open(); await click('pv-issue-gw-b'); expect($('confirm-danger').textContent).toContain('生成开通包')
  })
  test('还在核对有没有账号时点不了确认：不会按「生成」的提示去重置；核对期间换了一台，晚到的不算', async () => {
    const wait = {}; api.gateway = vi.fn((id) => new Promise((f) => { wait[id] = f })); await open(); await click('pv-issue-gw-b'); await type('gw-b')
    expect($('confirm-ok').disabled).toBe(true); expect($('gw-cred-checking')).not.toBe(null); $('confirm-ok').click(); document.body.querySelector('#confirm-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); await settle(); expect(api.gatewayCredentials).not.toHaveBeenCalled()
    await click('confirm-cancel'); await click('pv-issue-gw-d'); wait['gw-b']({ credentials: [{ id: 1, revoked_at: null }] }); await settle(); await type('gw-d'); expect($('confirm-ok').disabled).toBe(true)
    wait['gw-d']({ credentials: [] }); await settle(); expect($('confirm-danger').textContent).toContain('生成开通包'); expect($('confirm-ok').disabled).toBe(false)
  })
  test('停用的、还没上线过的作废时不说立即掉线；停用的写明要先启用', async () => {
    await open(); await click('pv-revoke-gw-e'); expect($('confirm-danger').textContent).not.toContain('立即掉线'); expect($('confirm-danger').textContent).toContain('先启用'); await type('gw-e'); await click('confirm-ok'); expect($('pv-said').textContent).toBe('GW-E 已作废，这份开通包不能再用了。')
    await click('pv-revoke-gw-a'); expect($('confirm-danger').textContent).not.toContain('数据中断'); expect($('confirm-danger').textContent).toContain('如果网关刚上线，会立即掉线'); expect($('confirm-danger').textContent).toContain('现场重装')
  })
  test('处理中关不掉确认框；没同步上的提示不重复说两遍', async () => {
    let ok; api.revokeGatewayCredentials = vi.fn(() => new Promise((f) => { ok = f })); await open(); await click('pv-revoke-gw-c'); await type('gw-c'); await click('confirm-ok'); await click('confirm-cancel'); expect($('confirm-danger').getAttribute('data-state')).toBe('open')
    api.gatewayProvisions = vi.fn(async () => PAGE({ broker_ok: false })); ok({ broker_sync: { ok: false } }); await settle(); expect($('pv-said').textContent).toContain('暂时还能连'); expect($('pv-broker')).toBe(null)
  })
  test('每行的按钮读屏听得出是哪台', async () => {
    await open(); for (const el of [$('pv-card-gw-c'), $('pv-row-gw-c')]) for (const b of [...el.querySelectorAll('button')].filter((x) => x.textContent.trim() !== '三号站')) expect(b.getAttribute('aria-label')).toContain('gw-c 网关')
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
    const m = Object.fromEntries([...$('pv-card-gw-c').querySelectorAll('button')].map((b) => [b.textContent.trim(), b.disabled])); expect(m).toEqual({ 重置并下载: true, 作废: true, 签发记录: false })   // 手机卡片一样
  })
  test('状态筛选进请求和地址栏；空的和读失败的分开说', async () => {
    const router = await open(); await click('pv-seg-waiting'); expect(api.gatewayProvisions.mock.calls.at(-1)[0]).toMatchObject({ state: 'waiting' }); expect(router.currentRoute.value.query.state).toBe('waiting')
    api.gatewayProvisions = vi.fn(async () => PAGE({ items: [], total: 0 })); await click('pv-reset'); expect($('pv-cards').textContent).toContain('还没有登记网关')
    api.gatewayProvisions = vi.fn(async () => { throw new ApiError(500, 'x') }); await click('pv-seg-none'); expect($('pv-cards').textContent).toContain('加载失败'); expect($('pv-cards').textContent).not.toContain('还没有登记网关')
  })
})
