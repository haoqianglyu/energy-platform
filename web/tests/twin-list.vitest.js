// T4：手机清单（twin/list.js、TwinList.vue）。一行一台、全名、左边一根管；并联框在一起，没接数据的连续几项并成一行；冷站、横屏、展示模式仍用原图
import { describe, test, expect, afterEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import TwinList from '@/components/twin/TwinList.vue'
import { twinList, canList } from '@/twin/list.js'
import { freeze2D, holdStale } from '@/twin/state.js'

const D = (id, type, name, on = false, template) => ({ id, type, name, ...(template && { template }), has_points: on, points: on ? { p: { point: 'x' } } : {} })
const V = (key, value, unit, x = {}) => ({ key, value, unit, kind: 'measured', quality: 'GOOD', ...x })
const PIPES = [['v1', 'f1'], ['f1', 's1'], ['s1', 's2'], ['s1', 'm2', true], ['s2', 'd1'], ['s2', 'd2'], ['d1', 'm1'], ['d2', 'm1'], ['m1', 'm2'], ['m2', 'f2'], ['f2', 'v2'], ['v2', 'h'], ['h', 'a'], ['h', 'b']]
const lay = { devices: [1, 2, 3, 4].map((i) => D(`c${i}`, 'compressor', `${i}# 空压机`, true)).concat([D('v1', 'tank', '湿罐', true), D('f1', 'filter', '前置过滤'), D('s1', 'joint', '接头'), D('s2', 'joint', '接头'), D('d1', 'dryer', '冷干机', true, 'dryer.refrigerated'), D('d2', 'dryer', '吸干机', true, 'dryer.adsorption'),
  D('m1', 'joint', '接头'), D('m2', 'joint', '接头'), D('f2', 'filter', '后置过滤'), D('v2', 'tank', '干罐'), D('h', 'header', '供气总管', true), D('a', 'workshop', 'A 车间', true), D('b', 'workshop', 'B 车间', true), D('cc', 'controller', '联控柜')]),
links: [...[1, 2, 3, 4].map((i) => [`c${i}`, 'v1']), ...PIPES.filter((p) => !p[2]).map((p) => p.slice(0, 2))], topology: { pipes: PIPES.filter((p) => p[2]).map((p) => ({ id: 'bp', a: [p[0]], b: [p[1]], bypass: true })) } }
const live = { summary: { treatment_drop: { from: 'v1', to: 'h', value: 0.031, warn: false } }, devices: {
  c1: { state: 'LOAD', label: '运行加载', delivering: true, running: true, values: [V('p_kw', 71.2, 'kW')] }, c2: { state: 'UNLOAD', label: '运行卸载', running: true, values: [V('p_kw', 22.4, 'kW')] },
  c3: { state: 'RUN', label: '运行', delivering: true, running: true, load_pct: 82, values: [V('p_kw', 38.6, 'kW')] }, c4: { state: 'STOP', label: '停机', since_s: 12000, values: [V('p_kw', 0, 'kW')] },
  v1: { state: 'MEASURED', label: '实测', values: [V('p', 0.72, 'MPa(G)')] }, d1: { state: 'RUN', label: '运行', running: true, values: [V('p_kw', 4.1, 'kW')] }, d2: { state: 'RUN', label: '运行', running: true, values: [V('dew_c', -40, '℃')] },
  h: { state: 'MEASURED', label: '实测', values: [V('p', 0.69, 'MPa(G)')] }, a: { state: 'MEASURED', label: '实测', values: [V('flow', 12.4, 'm³/min')] },
  b: { state: 'OFFLINE', label: '离线', values: [V('flow', null, 'm³/min', { quality: 'STALE', age_s: 740, last: { value: 8.1, age_s: 740 } })] } } }
let w
afterEach(() => { w?.unmount(); w = null })
const text = (n) => n.text().replace(/\s+/g, ' ')

describe('排法', () => {
  const L = twinList(lay, live), kinds = L.rows.map((r) => (r.kind === 'dev' ? r.x.dev.id : r.kind === 'idle' ? r.devs.map((d) => d.id).join('+') : r.kind === 'title' ? `#${r.zone}` : `[${r.xs.map((x) => x.dev.id)}]`))
  test('顺序、分组、合并：图 02 那座站', () => {
    expect(kinds).toEqual(['#src', 'c1', 'c2', 'c3', 'c4', '#post', 'v1', 'f1', '[d1,d2]', 'f2+v2', '#out', 'h', 'a', 'b'])
    expect(L.rows.find((r) => r.kind === 'group')).toMatchObject({ label: '干燥 · 两台并联', bypass: '关' }); expect(L.extra.map((x) => x.dev.id)).toEqual(['cc'])
  })
  test('左边的管：从第一台开始、到最后一台结束；卸载、停机的短管灰；断数那一路点线，主管不受影响', () => {
    const at = (id) => L.rows[kinds.indexOf(id)]
    expect(at('c1')).toMatchObject({ up: null, down: 'on', stub: 'on' }); expect(at('c2')).toMatchObject({ up: 'on', down: 'on', stub: 'off' }); expect(at('c4').stub).toBe('off')
    expect(at('h')).toMatchObject({ up: 'on', down: 'on' }); expect(at('a')).toMatchObject({ up: 'on', down: 'unknown', stub: 'on' }); expect(at('b')).toMatchObject({ up: 'unknown', down: null, stub: 'unknown' })
  })
  test('第一台停着、第二台在供气：第一台到第二台之间是灰的', () => {
    const r = twinList(lay, { devices: { ...live.devices, c1: { state: 'STOP' }, c2: { state: 'LOAD', delivering: true } } }).rows
    expect(r[1]).toMatchObject({ down: 'off', stub: 'off' }); expect(r[2]).toMatchObject({ up: 'off', down: 'on', stub: 'on' })
  })
  test('只有空压机、没有连线、空布局：不报错', () => {
    expect(twinList({ devices: [D('c1', 'compressor', 'x', true)], links: [] }, null)).toMatchObject({ rows: [], extra: [{ dev: { id: 'c1' } }] }); expect(twinList({ devices: [], links: [] }, null)).toEqual({ rows: [], extra: [] })
    expect(canList({ devices: [] })).toBe(false); expect(canList(lay)).toBe(true); expect(canList({ devices: [...lay.devices, { id: 'ch', type: 'chiller' }] })).toBe(false); expect(canList({ devices: [{ id: 't', type: 'tank' }] })).toBe(false)
  })
})
describe('画出来', () => {
  const row = (id) => w.find(`button[data-id="${id}"]`)
  test('每行全名、状态写成字、一个数；断数写多久和上次；总管最大、带压降', () => {
    w = mount(TwinList, { props: { layout: lay, live } })
    expect(text(row('c1'))).toBe('1# 空压机加载71.2kW'); expect(text(row('c2'))).toBe('2# 空压机卸载 · 不出气22.4kW'); expect(text(row('c3'))).toBe('3# 空压机运行 ≈82%38.6kW'); expect(text(row('c4'))).toBe('4# 空压机停机已停 3 小时 20 分')
    expect(text(row('b'))).toBe('B 车间断数 12 分钟上次 8.10'); expect(row('b').classes()).toContain('lost'); expect(text(row('h'))).toBe('供气总管比湿罐低 0.030.69MPa'); expect(row('h').classes()).toContain('big'); expect(text(row('d2'))).toBe('吸干机运行-40.0°C')
    expect(w.text()).toContain('空压机 · 运行 3 / 4 台'); expect(w.text()).toContain('旁通：关'); expect(w.text()).toContain('后置过滤、干罐'); expect(w.text()).not.toContain('接头')
  })
  test('告警三级；点一行抛设备 id；读屏标签；连不上平台整块变淡', async () => {
    const al = (severity) => ({ devices: { ...live.devices, c1: { ...live.devices.c1, alarm: { severity, title: '1# 空压机超温' } } } })
    w = mount(TwinList, { props: { layout: lay, live: al('critical') } }); expect(text(row('c1'))).toContain('告警 · 超温'); expect(row('c1').classes()).toContain('al-critical')
    await w.setProps({ live: al('info') }); expect(text(row('c1'))).toBe('1# 空压机加载71.2kW'); expect(row('c1').find('.tw-sev-info').exists()).toBe(true)
    await row('c1').trigger('click'); expect(w.emitted('select')).toEqual([['c1']]); expect(row('b').attributes('aria-label')).toBe('B 车间：断数 12 分钟，上次 8.10')
    await w.setProps({ live: holdStale(live, 60000) }); expect(w.find('.twg-held').exists()).toBe(true); expect(row('c1').attributes('aria-label')).toMatch(/^最后读数，/)
  })
  test('告警行分两行：名字长也看得到告警原因；并 3 台以上写「等 N 台」', async () => {
    const l = { ...lay, devices: lay.devices.map((d) => (d.id === 'v1' ? { ...d, name: '储气罐 · 罐压（一二三四五六七八）' } : d)) }
    w = mount(TwinList, { props: { layout: l, live: { devices: { ...live.devices, v1: { ...live.devices.v1, alarm: { severity: 'warning', title: '压力超上限' } } } } } })
    expect(row('v1').find('.nt .t').text()).toBe('警告 · 压力超上限'); expect(text(row('v1'))).toContain('0.72MPa')
    await w.setProps({ live: { devices: { ...live.devices, v1: { ...live.devices.v1, state: 'HIGH', label: '超上限' } } } }); expect(row('v1').find('.nt .t').text()).toBe('超上限')   // 没有告警、只是超限的同样写全
    const chain = { devices: [D('c1', 'compressor', '1# 空压机', true), D('f1', 'filter', '前置过滤'), D('d1', 'dryer', '冷干机'), D('f2', 'filter', '后置过滤'), D('h', 'header', '总管')], links: [['c1', 'f1'], ['f1', 'd1'], ['d1', 'f2'], ['f2', 'h']] }
    w.unmount(); w = mount(TwinList, { props: { layout: chain, live: null } }); expect(w.text()).toContain('前置过滤等 3 台')
  })
  test('不在气路上的多于 2 台：先收成一行，点开才列；有告警的直接列出来', async () => {
    const l = { ...lay, devices: [...lay.devices, D('g1', 'gateway', '网关', true), D('m9', 'module', '模块', true), D('s9', 'sensor', '温湿度', true)] }
    w = mount(TwinList, { props: { layout: l, live } }); expect(row('g1').exists()).toBe(false); expect(w.find('[data-testid="twg-more"]').text()).toContain('4 台不在气路上')
    await w.find('[data-testid="twg-more"]').trigger('click'); expect(row('g1').exists()).toBe(true); expect(w.find('[data-testid="twg-more"]').exists()).toBe(false); w.unmount()
    w = mount(TwinList, { props: { layout: l, live: { devices: { ...live.devices, g1: { state: 'MEASURED', values: [], alarm: { severity: 'critical', title: '网关掉线' } } } } } }); expect(row('g1').text()).toContain('告警 · 掉线')
  })
  test('没接数据的行也点得开：一台直接开详情，几台先展开成一行一台；展开后焦点在第一台', async () => {
    w = mount(TwinList, { props: { layout: lay, live }, attachTo: document.body }); await row('f1').trigger('click'); expect(w.emitted('select')).toEqual([['f1']])
    const b = w.findAll('button.idle').find((x) => x.text().includes('后置过滤、干罐')); expect(b.attributes('aria-expanded')).toBe('false'); await b.trigger('click'); await flushPromises()
    expect(document.activeElement.dataset.id).toBe('f2'); await row('v2').trigger('click'); expect(w.emitted('select').at(-1)).toEqual(['v2'])
  })
  test('没绑运行点、只绑了功率的泵：照写读数，不并进「未接数据」', () => {
    const l = { ...lay, devices: lay.devices.map((d) => (d.id === 'f1' ? { ...d, type: 'pump', name: '增压泵', has_points: true, points: { p_kw: { point: 'x' } } } : d)) }
    w = mount(TwinList, { props: { layout: l, live: { devices: { ...live.devices, f1: { state: 'NO_POINT', label: '无测点', values: [V('p_kw', 11.2, 'kW')] } } } } }); expect(text(row('f1'))).toContain('11.2kW'); expect(text(row('f1'))).not.toContain('未接')
  })
  test('没绑压力的总管：不把估算的供气量当大数写', () => {
    w = mount(TwinList, { props: { layout: lay, live: { devices: { ...live.devices, h: { state: 'NO_POINT', label: '无测点', values: [V('flow_est', 12.4, 'm³/min', { kind: 'estimated' })] } } } } }); expect(text(row('h'))).toBe('供气总管未接数据')
  })
  test('两条并列的支路照样框成并联；空压机和没有上游的罐同一深度时不框', () => {
    const l = { devices: [D('c1', 'compressor', 'a', true), D('v', 'tank', '罐', true), D('f1', 'filter', '过滤 1'), D('f2', 'filter', '过滤 2'), D('d1', 'dryer', '干燥 1'), D('d2', 'dryer', '干燥 2'), D('h', 'header', '总管')], links: [['c1', 'v'], ['v', 'f1'], ['v', 'f2'], ['f1', 'd1'], ['f2', 'd2'], ['d1', 'h'], ['d2', 'h']] }
    expect(twinList(l, null).rows.filter((r) => r.kind === 'group').map((r) => r.label)).toEqual(['过滤 · 两台并联', '干燥 · 两台并联'])
    const m = { devices: [D('c1', 'compressor', 'a', true), D('t', 'tank', '罐', true), D('h', 'header', '总管')], links: [['c1', 'h'], ['t', 'h']] }; expect(twinList(m, null).rows.some((r) => r.kind === 'group')).toBe(false)
  })
  test('两条互不相连的气路：同一深度的罐不写「并联」', () => {
    const l = { devices: [D('c1', 'compressor', 'a', true), D('c2', 'compressor', 'b', true), D('t1', 'tank', '罐 1', true), D('t2', 'tank', '罐 2', true)], links: [['c1', 't1'], ['c2', 't2']] }
    expect(twinList(l, null).rows.some((r) => r.kind === 'group')).toBe(false); expect(twinList({ ...l, links: [['c1', 't1'], ['c1', 't2'], ['c2', 't1'], ['c2', 't2']] }, null).rows.some((r) => r.kind === 'group')).toBe(true)
  })
  test('宽度在 640 附近：清单没有内边距、图有 16，换了之后量出来的宽度变了也不来回切', async () => {
    const RO = globalThis.ResizeObserver, gcs = globalThis.getComputedStyle; let fire, el
    const pad = () => (el.classList.contains('tw-canvas') ? 8 : 0)
    globalThis.ResizeObserver = class { constructor(cb) { fire = () => cb([{ contentRect: { width: 654 - 2 * pad() } }]) } observe(e) { el = e; fire() } disconnect() {} }
    vi.stubGlobal('getComputedStyle', (e, x) => (e === el ? { paddingLeft: `${pad()}px`, paddingRight: `${pad()}px` } : gcs(e, x)))
    try { w = mount(TwinProcess2D, { props: { live, layout: lay } }); for (let i = 0; i < 6; i++) { await flushPromises(); fire() } await flushPromises(); expect(w.emitted('list').length).toBeLessThanOrEqual(2); expect(w.emitted('list').at(-1)).toEqual([true]) }
    finally { globalThis.ResizeObserver = RO; vi.unstubAllGlobals() }
  })
  test('什么时候用清单：手机宽度的空压站（手工摆过的也用）；冷站、给了 orient / fit 的不用', async () => {
    const RO = globalThis.ResizeObserver, cold = JSON.parse(readFileSync(resolve(process.cwd(), 'tests/fixtures/twin-chiller-01.json'), 'utf8')).layout
    const at = async (props, width = 332) => { globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width } }]) } disconnect() {} }; w?.unmount(); w = mount(TwinProcess2D, { props: { live, ...props } }); await flushPromises(); return w.find('[data-testid=twin-list]').exists() }
    try {
      expect(await at({ layout: lay })).toBe(true); expect(w.emitted('list').at(-1)).toEqual([true]); expect(await at({ layout: { ...lay, view2d: { nodes: freeze2D(lay) } } })).toBe(true)
      expect(await at({ layout: cold })).toBe(false); expect(await at({ layout: lay, orient: 'v' })).toBe(false); expect(await at({ layout: lay, fit: true })).toBe(false); expect(await at({ layout: lay }, 700)).toBe(false); expect(w.emitted('list').at(-1)).toEqual([false])
    } finally { globalThis.ResizeObserver = RO }
  })
})
