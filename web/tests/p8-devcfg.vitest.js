// 二期第 8 段 PR #35 必改 11 项：设备配置页签 + 添加设备对话框（真挂载，只 mock 接口）
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['gateways', 'gatewayConfig', 'configDevices', 'gatewayConfigs', 'gatewayConfigAt', 'model', 'models', 'assets', 'modelCategories', 'assignDevice', 'updateConfigDevice', 'submitGatewayConfig'].map((k) => [k, fw(k)])) } }
})
import { me } from '../src/admin/me.js'
import DeviceConfigTab from '../src/admin/components/DeviceConfigTab.vue'
import AddDeviceDialog from '../src/admin/components/AddDeviceDialog.vue'
import { buildOverrides, diffConfigs, latestOnly, STALE, hasCt, matchSn, isModbus } from '../src/admin/devcfg.js'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const defer = () => { let res; const p = new Promise((r) => (res = r)); return { p, res } }
const page = (items, total = items.length) => ({ items, page: 1, page_size: 20, total })
const mounted = []
async function mountIt(C, props) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/'); await router.isReady()
  const w = mount(C, { props, attachTo: document.body, global: { plugins: [router] } }); mounted.push(w)
  await settle(); return w
}
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const set = async (t, v) => { const e = $(t); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
const $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
let anim
beforeEach(() => { anim = Element.prototype.animate; Element.prototype.animate = undefined; me.value = { caps: { devices: { scope: 'platform', access: 'rw' } } }; vi.useRealTimers() })
afterEach(() => { Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' })

describe('纯函数', () => {
  test('1/6 latestOnly：旧请求晚到返回 STALE', async () => {
    const a = defer(), b = defer(), f = latestOnly((d) => d.p)
    const x = f(a), y = f(b); b.res('B'); a.res('A')
    expect(await y).toBe('B'); expect(await x).toBe(STALE)
  })
  test('2 保存合并原覆盖：range、其它 params、点表外的点都保留', () => {
    const orig = { params: { ct_ratio: 40, pt_ratio: 10 }, points: { i_a: { scale: 0.01, range: [0, 100] }, ghost: { disabled: true } }, extra: 1 }
    const ov = buildOverrides({ ct_ratio: 60, byte_order: '', points: { i_a: { scale: '', interval_s: 10, disabled: false } } }, [{ key: 'i_a', scale: 0.001 }], orig)
    expect(ov).toEqual({ params: { ct_ratio: 60, pt_ratio: 10 }, points: { i_a: { range: [0, 100], interval_s: 10 }, ghost: { disabled: true } }, extra: 1 })
    expect(buildOverrides({ ct_ratio: '', points: {} }, [], { params: { ct_ratio: 40 } }, { ct: false })).toEqual({ params: { ct_ratio: 40 } })
  })
  test('9 改一个 CT：模板分叉不算整表删 + 增，只出变了的字段', () => {
    const pts = Array.from({ length: 13 }, (_, i) => ({ key: `p${i}`, addr: i, scale: 1 }))
    const a = { schema: 1, templates: { 'profile-31': { points: pts } }, devices: [{ id: 'meter-c2', bus: 'b1', unit_id: 4, template: 'profile-31' }] }
    const b = { schema: 1, templates: { 'profile-31@meter-c2': { params: { ct_ratio: 60 }, points: pts } }, devices: [{ id: 'meter-c2', bus: 'b1', unit_id: 4, template: 'profile-31@meter-c2' }] }
    expect(diffConfigs(a, b)).toEqual([{ path: 'devices[meter-c2].template.params.ct_ratio', kind: 'added', from: null, to: '60' }])
  })
  test('4/5/10 精确 SN、Modbus、CT 判定', () => {
    const r = [{ sn: 'EM-1', asset_code: 'A1' }, { sn: 'EM-10', asset_code: 'A2' }]
    expect(matchSn(r, 'em-1').hit.sn).toBe('EM-1'); expect(matchSn(r, 'EM').hit).toBe(null); expect(matchSn(r, 'EM').candidates).toHaveLength(2)
    expect(isModbus('modbus_rtu')).toBe(true); expect(isModbus('lorawan_ug65')).toBe(false)
    expect(hasCt({ kind: 'power_meter' })).toBe(false); expect(hasCt({ kind: 'pump' }, { params: { ct_ratio: 1 } })).toBe(false); expect(hasCt({ kind: 'pump', overrides: { params: { ct_ratio: 40 } } })).toBe(true)
  })
})

const CFG = (g, bus = 'rs485-a', driver = 'modbus_rtu') => ({ gateway: g, config_source: 'db', buses: [{ code: bus, driver, params: { port: '/dev/ttyS1' }, devices: 1 }], draft: { ok: true, errors: [], cfg_version: 'v2' }, latest: { id: 2, seq: 2, cfg_version: 'v1' } })
function tabApi({ kind = 'power_meter', driver = 'modbus_rtu', model } = {}) {
  const dev = { id: 101, code: 'meter-c2', name: '2 号机电表', kind, status: 'active', managed_by: 'db', model_id: 12, profile_id: 31, bus: 'rs485-a', conn: { unit_id: 4 },
    overrides: { params: { ct_ratio: 40, pt_ratio: 10 }, points: { i_a: { range: [0, 100] } } } }
  Object.assign(api, { gateways: async ({ station_id }) => ({ items: [{ id: `gw-${station_id}`, name: `网关 ${station_id}` }] }), gatewayConfig: async (g) => CFG(g, 'rs485-a', driver),
    configDevices: async () => page([dev]), gatewayConfigs: async () => page([{ id: 2, seq: 2, cfg_version: 'v1' }, { id: 1, seq: 1, cfg_version: 'v0' }]),
    model: model || (async () => ({ profiles: [{ id: 31, content: { points: [{ key: 'i_a', scale: 0.001 }] } }] })), updateConfigDevice: vi.fn(async () => ({})) })
  return dev
}

describe('设备配置页签', () => {
  test('1 切网关：旧网关的晚到响应不覆盖新网关', async () => {
    tabApi(); const slow = defer()
    api.gatewayConfig = (g) => (g === 'gw-1' ? slow.p : Promise.resolve(CFG(g, 'bus-new')))
    const w = await mountIt(DeviceConfigTab, { project: { id: 1 } })
    await w.setProps({ project: { id: 2 } }); await settle()
    slow.res(CFG('gw-1', 'bus-old')); await settle()
    expect(w.text()).toContain('bus-new'); expect(w.text()).not.toContain('bus-old')
  })
  test('3 点表没加载完不能保存；2 保存合并原覆盖；5 非 Modbus 按驱动要 dev_eui', async () => {
    const m = defer(); tabApi({ driver: 'lorawan_ug65', model: () => m.p })
    const w = await mountIt(DeviceConfigTab, { project: { id: 1 } })
    $('edit-device').click(); await settle()
    expect($('override-save').disabled).toBe(true); expect($('points-loading')).toBeTruthy()
    m.res({ profiles: [{ id: 31, content: { points: [{ key: 'i_a', scale: 0.001 }] } }] }); await settle()
    expect(w.text()).not.toContain('从站地址')
    await set('edit-conn-dev_eui', ''); await settle()
    expect($('override-save').disabled).toBe(true); expect($('edit-conn-error-dev_eui').textContent).toMatch('必填')
    await set('edit-conn-dev_eui', '24e124128c147502'); await settle()
    expect($('override-save').disabled).toBe(false)
    $('override-save').click(); await settle()
    const [, body] = api.updateConfigDevice.mock.calls[0]
    expect(body.conn).toEqual({ dev_eui: '24e124128c147502' })
    expect(body.overrides).toEqual({ params: { ct_ratio: 40, pt_ratio: 10 }, points: { i_a: { range: [0, 100] } } })
  })
  test('5 Modbus 带 unit_id；10 CT 暂不参与换算：已有值只读、保存原样保留、可清除', async () => {
    tabApi()
    const w = await mountIt(DeviceConfigTab, { project: { id: 1 } })
    expect(w.text()).toContain('CT 40（暂未参与采集换算）')
    $('edit-device').click(); await settle()
    expect($('ct-input')).toBeFalsy(); expect($('ct-value').textContent).toBe('40'); expect($('ct-note').textContent).toMatch('暂未参与采集换算')
    $('override-save').click(); await settle()
    let [, body] = api.updateConfigDevice.mock.calls[0]
    expect(body.conn).toEqual({ unit_id: 4 }); expect(body.overrides.params).toEqual({ ct_ratio: 40, pt_ratio: 10 })
    $('edit-device').click(); await settle()
    $('ct-clear').click(); await settle(); expect($('ct-value').textContent).toMatch('已清除')
    $('override-save').click(); await settle()
    ;[, body] = api.updateConfigDevice.mock.calls.at(-1)
    expect(body.overrides.params).toEqual({ pt_ratio: 10 })
  })
  test('10 没覆盖过 CT 的设备（电表也一样）：不给设 CT 变比', async () => {
    for (const kind of ['pump', 'power_meter']) {
      const dev = tabApi({ kind }); dev.overrides = {}
      const w = await mountIt(DeviceConfigTab, { project: { id: 1 } })
      $('edit-device').click(); await settle()
      expect($('ct-input')).toBeFalsy(); expect($('ct-readonly')).toBeFalsy()
      w.unmount(); document.body.innerHTML = ''
    }
  })
  test('8 版本表：看得见的勾选框 + 表头提示；只有最新版标「最新」，没有「已提交」列', async () => {
    tabApi()
    const w = await mountIt(DeviceConfigTab, { project: { id: 1 } })
    expect($('pick-hint').textContent).toContain('勾两版对比')
    const boxes = $$('ver-pick'); expect(boxes).toHaveLength(2); expect(boxes[0].getAttribute('role')).toBe('checkbox')
    expect($$('ver-latest')).toHaveLength(1); expect(w.find('[data-seq="2"]').text()).toContain('最新')
    expect(w.text()).not.toContain('已提交')
    boxes[0].click(); boxes[1].click(); await settle()
    expect($('compare').disabled).toBe(false)
  })
})

const A = (id, sn, mid, status = 'allocated') => ({ id, sn, asset_code: `AS-${id}`, status, category: { code: 'power_meter', name: '电表' }, brand: { id: 1, name: '正泰' }, model: { id: mid, model_no: `M${mid}`, name: `型号${mid}电表` } })
const MODELS = [{ id: 12, brand_id: 1, brand_name: '正泰', model_no: 'M12', name: '型号12电表' }, { id: 13, brand_id: 1, brand_name: '正泰', model_no: 'M13', name: '型号13电表' }]
function dlgApi(rows) {
  Object.assign(api, { modelCategories: async () => [{ code: 'power_meter', name: '电表' }], models: async () => page(MODELS, 240),
    assets: async (p) => (p.q != null && !p.model_id ? page(rows.filter((a) => a.sn.toLowerCase().includes(p.q.toLowerCase()))) : page(rows.filter((a) => a.model.id === p.model_id), 80)),
    assignDevice: vi.fn(async (_, b) => ({ code: b.code })) })
}
async function lookup(w, k) { await set('sn-input', k); $('sn-input').form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); await settle() }
async function dlg(buses) { const w = await mountIt(AddDeviceDialog, { open: false, project: { id: 1, agent: { id: 3 } }, gateway: 'gw-1', buses }); await w.setProps({ open: true }); await settle(); return w }

describe('添加设备', () => {
  test('4 SN 精确匹配才自动填；只有相近的列候选', async () => {
    dlgApi([A(1, 'EM-1', 12), A(2, 'EM-10', 13)])
    const w = await dlg([{ code: 'b1', driver: 'modbus_rtu' }])
    await lookup(w, 'em-1'); expect($('sn-msg').textContent).toContain('已定位'); expect($('sn-cands')).toBeFalsy()
    await lookup(w, 'EM'); expect($$('sn-cand')).toHaveLength(2); expect($('sn-msg').textContent).toContain('相近')
    $$('sn-cand')[1].click(); await settle(); expect($('sn-msg').textContent).toContain('M13')
  })
  test('11 名称跟着 SN 反查走，手改后不再覆盖', async () => {
    dlgApi([A(1, 'EM-1', 12), A(2, 'EM-2', 13)])
    const w = await dlg([{ code: 'b1', driver: 'modbus_rtu' }])
    await lookup(w, 'EM-1'); expect($('dev-name').value).toBe('型号12电表')
    await lookup(w, 'EM-2'); expect($('dev-name').value).toBe('型号13电表')
    await set('dev-name', '2 号机电表')
    await lookup(w, 'EM-1'); expect($('dev-name').value).toBe('2 号机电表')
  })
  test('Fable② 编辑侧清空从站地址不能保存，就地提示', async () => {
    tabApi({ driver: 'modbus_rtu', model: () => Promise.resolve({ profiles: [{ id: 31, content: { points: [] } }] }) })
    await mountIt(DeviceConfigTab, { project: { id: 1 } })
    $('edit-device').click(); await settle()
    await set('edit-conn-unit_id', ''); await settle()
    expect($('override-save').disabled).toBe(true); expect($('edit-conn-error-unit_id').textContent).toMatch('必填')
    await set('edit-conn-unit_id', '0'); await settle(); expect($('edit-conn-error-unit_id').textContent).toMatch('1–247')
  })
  test('5 非 Modbus 总线不要 unit_id、要 dev_eui；Modbus 提交 unit_id', async () => {
    dlgApi([A(1, 'EM-1', 12)])
    let w = await dlg([{ code: 'lora', driver: 'lorawan_ug65' }])
    await lookup(w, 'EM-1'); expect($('dev-unit')).toBeFalsy()
    await set('dev-code', 'm1'); await settle()
    expect($('add-save').disabled).toBe(true); expect($('add-missing').textContent).toContain('DevEUI')
    await set('dev-conn-dev_eui', '24E124128C147502'); await settle()
    $('add-save').click(); await settle()
    expect(api.assignDevice.mock.calls[0][1].conn).toEqual({ dev_eui: '24E124128C147502' })
    w.unmount(); mounted.length = 0; document.body.innerHTML = ''
    w = await dlg([{ code: 'b1', driver: 'modbus_rtu' }])
    await lookup(w, 'EM-1'); await set('dev-code', 'm1'); await set('dev-unit', '7'); await settle()
    $('add-save').click(); await settle()
    expect(api.assignDevice.mock.calls[1][1].conn).toEqual({ unit_id: 7 })
  })
  test('7 型号 / 设备超出一页：显示搜索框和「缩小范围」提示，搜索走后端 q', async () => {
    dlgApi([A(1, 'EM-1', 12)]); const spy = vi.spyOn(api, 'models')
    const w = await dlg([{ code: 'b1', driver: 'modbus_rtu' }])
    await lookup(w, 'EM-1')
    expect($('models-more').textContent).toContain('缩小范围'); expect($('assets-more').textContent).toContain('缩小范围')
    await set('model-q', 'M13'); await new Promise((r) => setTimeout(r, 350)); await settle()
    expect(spy.mock.calls.at(-1)[0]).toMatchObject({ q: 'M13', category: 'power_meter' })
  })
  test('12 客户原有设备：选到型号、填好位号就能配入，配入后关对话框；缺项就地列出', async () => {
    dlgApi([])
    const w = await dlg([{ code: 'b1', driver: 'modbus_rtu' }])
    expect($('add-missing').textContent).toContain('具体设备')
    $('mode-customer').dispatchEvent(new MouseEvent('mousedown', { bubbles: true, button: 0 })); await settle(); const st = w.vm.$.setupState
    expect($('add-missing').textContent).toContain('型号')
    st.cat = 'power_meter'; await settle(); st.brand = String(MODELS[0].brand_id); await settle(); st.model = String(MODELS[0].id); await settle()
    expect($('dev-name').value).toBe(MODELS[0].name)
    expect($('add-missing').textContent).toBe('还差：位号、从站地址（1–247）'); expect($('add-save').disabled).toBe(true)
    await set('dev-code', 'meter-c2'); await set('dev-unit', '300'); expect($('add-missing').textContent).toContain('从站地址')
    await set('dev-unit', '9'); expect($('add-missing')).toBeFalsy(); expect($('add-save').disabled).toBe(false)
    $('add-save').click(); await settle()
    expect(api.assignDevice.mock.calls[0][1]).toMatchObject({ code: 'meter-c2', gateway_id: 'gw-1', bus: 'b1', conn: { unit_id: 9 }, customer: { model_id: MODELS[0].id, sn: null } })
    expect(w.emitted('saved')).toHaveLength(1); expect(w.emitted('update:open').at(-1)).toEqual([false])
  })
  test('6 级联：先发的反查晚到，不覆盖后一次的结果', async () => {
    dlgApi([A(1, 'EM-1', 12), A(2, 'EM-2', 13)]); const slow = defer(); let n = 0
    api.models = () => (++n === 1 ? slow.p : Promise.resolve(page(MODELS)))
    const w = await dlg([{ code: 'b1', driver: 'modbus_rtu' }])
    await set('sn-input', 'EM-1'); $('sn-input').form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); await settle()
    await lookup(w, 'EM-2'); slow.res(page(MODELS)); await settle()
    expect($('sn-msg').textContent).toContain('M13'); expect($('dev-name').value).toBe('型号13电表')
  })
})

// Fable 复审必修：后端形状的配置包、编辑侧地址校验、非 Modbus 总线的地址字段
import { inlineTemplates as _inl, diffConfigs as _diff, connErrors as _ce, buildConn as _bc, connFields as _cf } from '../src/admin/devcfg.js'
describe('Fable 必修', () => {
  // 照 newco/siteconf.py build_pack：templates 是套过覆盖的点表（params 并到顶层），profiles 是溯源，两者同 key
  const pts = Array.from({ length: 13 }, (_, i) => ({ key: `p${i}`, addr: i, scale: 1 }))
  const base = (key, tpl) => ({ schema: 1, gateway: { id: 'gw-1', tenant: 't', site: 's' }, data_source: 'field', simulator: {},
    buses: [{ id: 'b1', driver: 'modbus_rtu', link: 'serial', port: '/dev/x' }],
    templates: { [key]: tpl, 'profile-9': { points: [] } }, profiles: { [key]: { profile_id: 31, model_id: 5, version: 2 }, 'profile-9': { profile_id: 9, model_id: 1, version: 1 } },
    devices: [{ id: 'meter-c2', bus: 'b1', unit_id: 4, template: key }, { id: 'pump-1', bus: 'b1', unit_id: 5, template: 'profile-9' }] })
  test('后端形状包改一个 CT 只出 1 行', () => {
    const a = base('profile-31', { transport: 'modbus', points: pts }), b = base('profile-31@meter-c2', { transport: 'modbus', ct_ratio: 60, points: pts })
    expect(_diff(a, b)).toEqual([{ path: 'devices[meter-c2].template.ct_ratio', kind: 'added', from: null, to: '60' }])
    const x = _inl(a)
    expect(x.devices[0].profile).toEqual({ profile_id: 31, model_id: 5, version: 2 }); expect(x.templates).toBeUndefined(); expect(x.profiles).toBeUndefined()
  })
  test('编辑侧：清空 / 0 / 248 的从站地址不能存', () => {
    expect(_ce('modbus_rtu', { unit_id: '' }).unit_id).toMatch('必填'); expect(_ce('modbus_tcp', { unit_id: 0 }).unit_id).toMatch('1–247')
    expect(_ce('modbus_rtu', { unit_id: '248' }).unit_id).toMatch('1–247'); expect(_ce('modbus_rtu', { unit_id: '12' })).toEqual({})
    expect(_bc('modbus_rtu', { unit_id: '12', dev_eui: 'x' })).toEqual({ unit_id: 12 })
  })
  test('非 Modbus：LoRaWAN 要 dev_eui、米家要 host', () => {
    expect(_cf('lorawan_ug65').map((f) => f.key)).toEqual(['dev_eui']); expect(_ce('lorawan_ug65', {}).dev_eui).toMatch('必填')
    expect(_ce('lorawan_ug65', { dev_eui: 'zz' }).dev_eui).toMatch('16 位'); expect(_ce('lorawan_ug65', { dev_eui: '24E124128C147502' })).toEqual({})
    expect(Object.keys(_ce('miot_plug', {}))).toEqual(['host']); expect(_ce('miot_plug', { host: '10.0.0.3', port: '70000' }).port).toMatch('65535')
    expect(_bc('miot_plug', { host: ' 10.0.0.3 ', port: '', token_env: '' })).toEqual({ host: '10.0.0.3' })
  })
})

// Codex 第 3 轮必改：对比请求钉住网关 + 序号丢旧回包；SN 回填先清旧实物、回填完前不能配入
describe('Codex 第 3 轮必改', () => {
  const V = (seq, ver) => ({ seq, cfg_version: ver, content: { schema: 1, devices: [] } })
  test('对比：再点一次后，先发的慢回包不覆盖后一次结果', async () => {
    tabApi(); const slow = defer(); let n = 0
    api.gatewayConfigAt = vi.fn((g, s) => (++n <= 2 ? slow.p.then(() => V(s, `old-${s}`)) : Promise.resolve(V(s, `new-${s}`))))
    const w = await mountIt(DeviceConfigTab, { project: { id: 1 } }); const st = w.vm.$.setupState
    const first = st.compare(1, 2); await st.compare(1, 2); await settle()
    expect(st.diff.a.cfg_version).toBe('new-1'); expect(st.dBusy).toBe(false)
    slow.res(); await first; await settle()
    expect(st.diff.a.cfg_version).toBe('new-1'); expect(st.dBusy).toBe(false)
  })
  test('对比：发起后切网关，旧网关的回包丢掉，请求钉在发起时的网关', async () => {
    tabApi(); const slow = defer()
    api.gatewayConfigAt = vi.fn((g, s) => slow.p.then(() => V(s, `${g}-${s}`)))
    const w = await mountIt(DeviceConfigTab, { project: { id: 1 } }); const st = w.vm.$.setupState
    const p = st.compare(1, 2); await settle()
    await w.setProps({ project: { id: 2 } }); await settle(); expect(st.gid).toBe('gw-2')
    slow.res(); await p; await settle()
    expect(api.gatewayConfigAt.mock.calls.map((c) => c[0])).toEqual(['gw-1', 'gw-1'])
    expect(st.diff).toBe(null)
  })
  test('SN 回填：先清掉上一次选的实物，回填完之前「配入草稿」不可点', async () => {
    dlgApi([A(1, 'EM-1', 12), A(2, 'EM-2', 13)])
    const w = await dlg([{ code: 'b1', driver: 'modbus_rtu' }]); const st = w.vm.$.setupState
    await lookup(w, 'EM-1'); await set('dev-code', 'meter-c2'); await set('dev-unit', '9')
    expect(st.asset).toBe('1'); expect($('add-save').disabled).toBe(false)
    const slow = defer(); api.models = () => slow.p
    await lookup(w, 'EM-2')
    expect(st.asset).toBe(''); expect($('add-save').disabled).toBe(true)
    slow.res(page(MODELS)); await settle(); await new Promise((r) => setTimeout(r, 5)); await settle()
    expect(st.asset).toBe('2'); expect($('add-save').disabled).toBe(false)
  })
  test('Codex 第 4 轮：旧对比先回、新对比还在等，忙状态不被旧请求提前清掉', async () => {
    tabApi(); const a = defer(), b = defer(); let n = 0
    api.gatewayConfigAt = vi.fn((g, s) => { const k = ++n; return (k <= 2 ? a.p : b.p).then(() => V(s, `v${k}-${s}`)) })
    const w = await mountIt(DeviceConfigTab, { project: { id: 1 } }); const st = w.vm.$.setupState
    const p1 = st.compare(1, 2); const p2 = st.compare(1, 2)
    a.res(); await p1; await settle(); expect(st.dBusy).toBe(true); expect(st.diff).toBe(null)
    b.res(); await p2; await settle(); expect(st.dBusy).toBe(false); expect(st.diff.a.cfg_version).toBe('v3-1')
  })
  test('Codex 第 4 轮：对比未回就切网关，新网关立刻能对比；A→B→A 后旧请求也不回写', async () => {
    tabApi(); const slow = defer()
    api.gatewayConfigAt = vi.fn(() => slow.p)
    const w = await mountIt(DeviceConfigTab, { project: { id: 1 } }); const st = w.vm.$.setupState
    const p = st.compare(1, 2); await settle(); expect(st.dBusy).toBe(true)
    await w.setProps({ project: { id: 2 } }); await settle(); expect(st.gid).toBe('gw-2'); expect(st.dBusy).toBe(false)
    await w.setProps({ project: { id: 1 } }); await settle(); expect(st.gid).toBe('gw-1')
    slow.res(V(1, 'old')); await p; await settle()
    expect(st.diff).toBe(null); expect(st.dBusy).toBe(false)
  })
  test('Codex 第 4 轮：A 回填未完又查 B，A 的晚到回包不重新选中 A、不解除禁用', async () => {
    const rows = [A(1, 'EM-1', 12), A(2, 'EM-2', 13)]; dlgApi(rows)
    const base = api.assets, slowA = defer(); api.assets = (p) => (p.model_id === 12 ? slowA.p : base(p))
    const w = await dlg([{ code: 'b1', driver: 'modbus_rtu' }]); const st = w.vm.$.setupState
    await set('dev-code', 'meter-c2'); await set('dev-unit', '9')
    await lookup(w, 'EM'); $$('sn-cand')[0].click(); await settle()
    const slowB = defer(); api.models = () => slowB.p
    await lookup(w, 'EM-2')
    slowA.res(page([rows[0]])); await settle(); await new Promise((r) => setTimeout(r, 5)); await settle()
    expect(st.asset).toBe(''); expect($('add-save').disabled).toBe(true)
    slowB.res(page(MODELS)); await settle(); await new Promise((r) => setTimeout(r, 5)); await settle()
    expect(st.asset).toBe('2'); expect($('add-save').disabled).toBe(false)
  })
})
