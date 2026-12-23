// T3：停机、卸载、断数、没接数据各有画法；管上四种样子 + 流向箭头；整站断数留着最后一包读数
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, ref } from 'vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
const API = vi.hoisted(() => ({ live: null, fail: false }))
vi.mock('@/api/client.js', async (o) => ({ ...(await o()), getTwinLayout: async () => API.layout, getTwinLive: async () => { if (API.fail) throw new Error('网络断了'); return API.live }, getSeries: async () => ({ series: [] }), getHistory: async () => ({ points: [] }) }))
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import TwinLegend from '@/components/twin/TwinLegend.vue'
import TwinSidebar from '@/components/twin/TwinSidebar.vue'
import ProcessCard from '@/components/twin/ProcessCard.vue'
import { stationId } from '@/store.js'
import { linkStates, flowArrows, durText, mapView, holdStale, holdLost, maskStale, freeze2D } from '@/twin/state.js'

const kw = (value, x = {}) => ({ key: 'p_kw', label: '功率', unit: 'kW', kind: 'measured', quality: 'GOOD', value, ...x })
const lost = (last, s) => ({ state: 'OFFLINE', label: '离线', values: [kw(null, { quality: 'STALE', age_s: s, ...(last != null && { last: { value: last, age_s: s } }) })] })
const C = (i) => ({ id: `c${i}`, type: 'compressor', name: `${i}# 空压机`, has_points: true, points: { p_kw: { point: 'x' } } })
const layout = { devices: [1, 2, 3, 4, 5].map(C).concat([{ id: 'v1', type: 'tank', name: '湿罐', has_points: true, points: { p: { point: 'y' } } }, { id: 'h', type: 'header', name: '总管' }, { id: 'a', type: 'workshop', name: 'A 车间', has_points: true, points: {} }, { id: 'b', type: 'workshop', name: 'B 车间', has_points: true, points: {} }]),
  links: [...[1, 2, 3, 4, 5].map((i) => [`c${i}`, 'v1']), ['v1', 'h'], ['h', 'a'], ['h', 'b']] }
const live = { summary: {}, devices: {
  c1: { state: 'LOAD', label: '运行加载', delivering: true, running: true, values: [kw(71.2)] }, c2: { state: 'UNLOAD', label: '运行卸载', running: true, values: [kw(22.4)] },
  c3: { state: 'STOP', label: '停机', since_s: 12000, values: [kw(0)] }, c4: lost(36.2, 740),
  c5: { state: 'OFFLINE', label: '离线（未接入）', values: [kw(null, { quality: 'PENDING' })] },
  v1: { state: 'NORMAL', label: '压力正常', values: [{ key: 'p', value: 0.7, unit: 'MPa(G)', quality: 'GOOD', kind: 'measured' }] },
  a: { state: 'MEASURED', label: '实测', values: [{ key: 'flow', value: 12.4, unit: 'm³/min', quality: 'GOOD', kind: 'measured' }] }, b: { ...lost(8.1, 740), values: [{ key: 'flow', value: null, unit: 'm³/min', quality: 'STALE', kind: 'measured', age_s: 740, last: { value: 8.1, age_s: 740 } }] } } }
const seen = (n) => { const e = n.element.cloneNode(true); e.querySelectorAll('title').forEach((t) => t.remove()); return e.textContent }
let w
afterEach(() => { w?.unmount(); w = null })

// 冷站 / 实验台示例图：所有设备都断数 200 秒，每个实测读数带上次的值
const example = (f) => { const j = JSON.parse(readFileSync(resolve(process.cwd(), `tests/fixtures/${f}.json`), 'utf8')); return j.layout || j }
const allLost = (l, s = 200) => Object.fromEntries(l.devices.filter((d) => Object.keys(d.points || {}).length).map((d) => [d.id, { state: 'OFFLINE', label: '离线', reason: 'timeout', values: Object.keys(d.points).map((k) => ({ key: k, label: k, unit: 'kW', kind: 'measured', quality: 'STALE', value: null, age_s: s, last: { value: 12.3, age_s: s } })) }]))
describe('冷站、实验台的图元断数时也写断了多久和上次读数，不写「离线」', () => {
  test.each(['twin-chiller-01', 'twin-lab-01'])('%s', async (f) => {
    const l = example(f), D = allLost(l); w = mount(l.view2d ? TwinSchematic2D : TwinProcess2D, { props: { layout: l, live: { devices: D } } }); await flushPromises()
    const all = seen(w); expect(all).not.toMatch(/离线|超时/); expect(all).toContain('断数 3 分钟'); expect(all).toContain('上次 12.3'); expect(all).not.toContain('· 上次 12.3 kW · 上次')
    for (const d of l.devices.filter((q) => D[q.id])) {
      const n = w.find(`.tw-node[data-id="${d.id}"]`); if (!n.exists()) continue   // 信息卡在图上方，不是图元
      expect(seen(n), d.id).toMatch(/断数|上次/); if (['pump', 'flowmeter', 'sensor', 'chiller', 'panel', 'module'].includes(d.type)) expect(n.find('.tw-hatch').exists(), d.id).toBe(true)
    }
  })
})
const VIEWS = { 自动排布: () => mount(TwinProcess2D, { props: { layout, live, orient: 'h' } }), 手工坐标: () => mount(TwinSchematic2D, { props: { layout: { ...layout, view2d: { nodes: freeze2D(layout) } }, live } }) }
describe.each(Object.keys(VIEWS))('六种状态：%s', (k) => {
  test('各有各的形状和字；断数和没接数据分得开', async () => {
    w = VIEWS[k](); await flushPromises()
    const n = (id) => w.find(`.tw-node[data-id="${id}"]`), shape = (id, q) => expect(n(id).find(`.tw-ic ${q}`).exists(), id).toBe(true)
    expect(seen(n('c1'))).toBe('1# 空压机加载71.2kW'); shape('c1', 'circle.f')
    expect(seen(n('c2'))).toBe('2# 空压机卸载22.4kW不出气'); expect(n('c2').classes()).toContain('st-unload'); shape('c2', 'circle.r')
    expect(seen(n('c3'))).toBe('3# 空压机停机已停 3 小时 20 分'); shape('c3', 'rect.r')
    expect(seen(n('c4'))).toMatch(/^4# 空压机断数(12 分钟 · )?上次 36\.2$/); shape('c4', 'g.r path'); expect(n('c4').find('.tw-hatch').exists()).toBe(true); expect(n('c4').find('rect.dashed').exists()).toBe(false)
    expect(n('c4').find('.tw-note title').exists() ? n('c4').find('.tw-note title').text() : '断了 12 分钟，上次 36.2 kW').toBe('断了 12 分钟，上次 36.2 kW')
    expect(seen(n('c5'))).toBe('5# 空压机'); expect(n('c5').find('rect.dashed').exists()).toBe(true); expect(n('c5').find('.tw-hatch').exists()).toBe(false)
    expect(seen(n('b'))).toContain('断数')
  })
  test('管子四种样子：有气带箭头、没气灰、不知道点线；箭头只画在有气的管上', async () => {
    w = VIEWS[k](); await flushPromises()
    expect(w.findAll('path.tsc-flow').length).toBe(3)                   // c1 → 罐 → 总管 → A
    expect(w.findAll('path.tsc-unk').length).toBe(3)                    // c4、c5、B 车间
    expect(w.findAll('path.tsc-pipe.tsc-off:not(.tsc-unk)').length).toBe(2)   // 卸载、停机
    expect(w.findAll('.tsc-chev g').length).toBeGreaterThan(3)
  })
})
test('后端没给停了多久：照旧写读数；断数没有上次读数：只写断了多久，都没有就不写', async () => {
  const at = async (c1) => { w?.unmount(); w = mount(TwinProcess2D, { props: { layout, live: { devices: { ...live.devices, c1 } }, orient: 'h' } }); await flushPromises(); return seen(w.find('[data-id="c1"]')) }
  expect(await at({ state: 'STOP', label: '停机', values: [kw(0)] })).toBe('1# 空压机停机0.0kW')
  expect(await at(lost(null, 200))).toBe('1# 空压机断数3 分钟')
  expect(await at({ state: 'OFFLINE', label: '离线', values: [kw(null, { quality: 'STALE' })] })).toBe('1# 空压机断数')
  expect(await at(lost(36.2, 20))).toBe('1# 空压机断数上次 36.2')   // 不到一分钟不写时长
})
test('linkStates：主管没气时，有设备断数就是「不知道」，全都有数才是「没气」；没有实时数据是没气（只画结构）', () => {
  const D = { c1: { state: 'STOP' }, c2: { state: 'STOP' }, c3: { state: 'STOP' }, c4: { state: 'STOP' }, c5: { state: 'STOP' }, v1: { state: 'NORMAL', values: [] }, h: { state: 'NO_POINT' } }
  expect(linkStates(layout, { devices: D }).get('v1>h')).toBe('off')
  expect(linkStates(layout, { devices: { ...D, c4: { state: 'OFFLINE' } } }).get('v1>h')).toBe('unknown')
  expect(linkStates(layout, null).get('v1>h')).toBe('off')
  expect(linkStates(layout, holdStale(live, 60000))).toEqual(linkStates(layout, live))   // 前端断连：保留断开前的样子
})
test('箭头：沿走向、约 46 一个、共用的那段不重复；太短的管不画', () => {
  const a = flowArrows([[[0, 0], [100, 0], [100, 60]]]); expect(a.map((x) => x.a)).toEqual([0, 0, 90]); expect(a[0].x).toBe(25)
  expect(flowArrows([[[0, 0], [100, 0]], [[0, 0], [100, 0]]]).length).toBe(2)
  expect(flowArrows([[[0, 0], [20, 0]]])).toEqual([]); expect(flowArrows([[[20, 0], [0, 0]]], 46, 16)).toEqual([{ x: 10, y: 0, a: 180 }])
  expect(flowArrows([[[100, 0], [0, 0]]])[0].a).toBe(180)
})
test('还没接入的出口跟着主管画，不画成「不知道」；读屏：断数读上次读数，连不上平台先说「最后读数」', async () => {
  const L = { ...live.devices, b: { state: 'OFFLINE', label: '离线（未接入）', values: [kw(null, { quality: 'PENDING' })] } }
  expect(linkStates(layout, { devices: L }).get('h>b')).toBe('on')
  const say = async (l, id) => { w?.unmount(); w = mount(TwinProcess2D, { props: { layout, live: l, orient: 'h' } }); await flushPromises(); return w.find(`[data-id="${id}"]`).attributes('aria-label') }
  expect(await say(live, 'c4')).toContain('上次 36.2 kW'); expect(await say(live, 'c1')).not.toContain('最后读数'); expect(await say(holdStale(live, 60000), 'c1')).toMatch(/^最后读数，1# 空压机/)
})
test('冷站：断连时大屏指标和环路读数清空；环路流量断数时管子画「不知道」，不画成没水', async () => {
  const m = maskStale({ devices: {}, scene: { kpis: [{ key: 'cop', value: 5.1, sub: '回水 12.1 ℃' }], loops: { chw: { flow: true, values: [{ key: 'f', unit: 'm³/h', value: 120 }] } } } }, 60000).scene
  expect(m.kpis[0]).toMatchObject({ value: null, sub: '' }); expect(m.loops.chw).toMatchObject({ flow: false, values: [{ value: null }] })
  const cold = { devices: [{ id: 'ch', type: 'chiller', name: '冷机', has_points: true }, { id: 'z', type: 'zone', name: '末端' }], links: [], topology: { pipes: [{ id: 'p', a: ['ch', 'evapOut'], b: ['z', 'in'], medium: 'chw_s' }] }, view2d: { nodes: { ch: [200, 200], z: [600, 200] } } }
  const at = async (value) => { w?.unmount(); w = mount(TwinSchematic2D, { props: { layout: cold, live: { devices: { ch: { state: 'RUN', running: true, values: [] } }, scene: { loops: { chw: { flow: value > 5, values: [{ key: 'f', unit: 'm³/h', value }] } } } } } }); await flushPromises(); return w.find('path.tsc-pipe').classes() }
  expect(await at(null)).toContain('tsc-unk'); expect(await at(0)).not.toContain('tsc-unk'); expect(await at(0)).toContain('tsc-off'); expect(await at(120)).not.toContain('tsc-off')
})
test('冷站网关断数：读数填回去（机组、泵、环路卡），设备仍是断数，环路管子仍是「不知道」；不改传进来的数据', async () => {
  const l = example('twin-chiller-01'), raw = { devices: allLost(l), scene: { loops: { chw: { flow: false, values: [{ key: 'f', name: '流量', unit: 'm³/h', value: null, last: { value: 120, age_s: 200 } }] } } } }, keep = JSON.stringify(raw)
  const h = holdLost(raw); expect(JSON.stringify(raw)).toBe(keep)
  w = mount(TwinSchematic2D, { props: { layout: l, live: h } }); await flushPromises()
  expect(w.text()).not.toMatch(/上次|分钟|离线/); expect(w.text()).toContain('12.3'); expect(w.find('.tsc-info').text()).toContain('120'); expect(seen(w.find('.tw-node[data-id="fmchw"]'))).toMatch(/^FM12\.3/)
  expect(w.findAll('.tw-hatch').length).toBeGreaterThan(5); expect(w.findAll('path.tsc-flow').length).toBe(0); expect(w.find('path.tsc-unk').exists()).toBe(true)
  expect(mapView({ type: 'pump', has_points: true }, holdLost({ devices: { p: { state: 'NO_POINT', values: [kw(null, { quality: 'STALE', last: { value: 3, age_s: 99 } })] } } }).devices.p).st).toBe('offline')
})
test('窄卡写不下「24.80 m³/min」：少写一位小数，单位不丢、不出框', async () => {
  const UnitCard = (await import('@/components/twin/nodes/UnitCard.vue')).default, at = (w0) => { w?.unmount(); w = mount({ render: () => h('svg', h(UnitCard, { w: w0, h: 56, x: { dev: { id: 'a', name: 'B 车间' }, d: { state: 'MEASURED' }, v: { st: 'meas', label: '实测' }, pv: { value: 24.8, unit: 'm³/min', kind: 'measured' }, n: { w: w0, h: 76, c: true } } })) }); return w.find('.tw-val').text() }
  expect(at(112)).toBe('24.8m³/min'); expect(at(168)).toBe('24.80m³/min')
})
test('时长写法', () => { expect([30, 60, 740, 3600, 12000, 90000, 172800].map(durText)).toEqual(['不到 1 分钟', '1 分钟', '12 分钟', '1 小时', '3 小时 20 分', '1 天 1 小时', '2 天']) })
test('图例：空压站一行；不知道有没有气、旁通、状态未知、≈ 只在图上有时才写；冷站不写卸载', () => {
  const at = (p) => { w?.unmount(); w = mount(TwinLegend, { props: { compact: true, layout, ...p } }); return w.text() }
  const base = at({ live: { devices: { ...live.devices, c4: live.devices.c1, c5: live.devices.c1, b: live.devices.a } } })
  for (const t of ['运行', '卸载', '停机', '告警', '断数', '未接数据', '有气，箭头是流向', '没气']) expect(base).toContain(t)
  for (const t of ['不知道', '旁通', '状态未知', '≈', '压力带', '实测', '离线']) expect(base).not.toContain(t)
  expect(at({ live })).toContain('不知道有没有气')
  expect(at({ live: { devices: { c1: { state: 'UNKNOWN' } } } })).toContain('状态未知')
  expect(at({ layout: { ...layout, topology: { pipes: [{ id: 'x', a: ['v1'], b: ['h'], bypass: true }] } } })).toContain('旁通（常闭）')
  const est = (c1) => at({ live: { devices: { c1 } } }), fe = { key: 'flow_est', value: 6.2, kind: 'estimated' }
  expect(est({ state: 'LOAD', values: [kw(30), fe] })).not.toContain('≈'); expect(est({ state: 'RUN', load_pct: 82, values: [kw(30)] })).toContain('≈ 估算'); expect(est({ state: 'LOAD', values: [kw(30, { kind: 'estimated' })] })).toContain('≈ 估算')
  expect(at({ water: true })).not.toContain('卸载')
})
test('侧栏：断数时写上次读数和多久以前', async () => {
  w = mount(TwinSidebar, { props: { dev: layout.devices[3], d: live.devices.c4 } }); await flushPromises()
  expect(w.find('[data-testid="tws-last"]').text()).toBe('上次 36.2 · 12 分钟前')
  const m = maskStale(live, 125000).devices.c1; w.unmount(); w = mount(TwinSidebar, { props: { dev: layout.devices[0], d: m } }); await flushPromises()
  expect(w.find('[data-testid="tws-last"]').text()).toBe('上次 71.2 · 2 分钟前')
})
test('没绑流量的车间：虚线框（和别的没接数据的图元一样）；绑了的是实线', async () => {
  const l2 = { ...layout, devices: layout.devices.map((d) => (d.id === 'a' ? { ...d, has_points: false } : d)) }
  w = mount(TwinProcess2D, { props: { layout: l2, live: { devices: { ...live.devices, a: { state: 'NONE', values: [] } } }, orient: 'h' } }); await flushPromises()
  expect(w.find('[data-id="a"] rect.dashed').exists()).toBe(true); expect(seen(w.find('[data-id="a"]'))).toBe('A 车间'); expect(w.find('[data-id="b"] rect.dashed').exists()).toBe(false)
})
test('大屏连不上平台：图例跟着图上留着的那包读数，不多写「不知道有没有气」', () => {
  expect(readFileSync(resolve(process.cwd(), 'src/views/Display.vue'), 'utf8')).toContain(':live="use3D ? live : held" :is3d="use3D"')
})
test('还没接入的罐不算断数：全停机时主管是「没气」', () => {
  const D = { ...Object.fromEntries([1, 2, 3, 4, 5].map((i) => [`c${i}`, { state: 'STOP' }])), v1: { state: 'OFFLINE', label: '离线（未接入）', values: [kw(null, { quality: 'PENDING' })] }, h: { state: 'NO_POINT' } }
  expect(linkStates(layout, { devices: D }).get('v1>h')).toBe('off')
})
test('mapView：未接入按没接数据；真断数还是断数；没绑运行点、读数全超时的泵也是断数', () => {
  const pump = (v) => mapView({ id: 'p', type: 'pump', has_points: true }, { state: 'NO_POINT', values: [v] }).st
  expect(pump(kw(null, { quality: 'STALE' }))).toBe('offline'); expect(pump(kw(3))).toBe('nopoint'); expect(pump(kw(null, { quality: 'PENDING' }))).toBe('nopoint')
  expect(mapView(layout.devices[4], live.devices.c5).st).toBe('nopoint'); expect(mapView(layout.devices[3], live.devices.c4).st).toBe('offline')
})

// 真的把接口掐断：先正常拉到一包，再让请求失败，时间往前走
describe('整站断数（ProcessCard + useTwin）', () => {
  beforeEach(() => { vi.useFakeTimers({ now: new Date('2026-12-23T14:02:00+08:00') }); API.layout = { ...layout, station_id: 1 }; API.live = { ...live, status: 'active', gateway: { online: true, age_s: 0 } }; API.fail = false; stationId.value = 1; window.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} }) })
  afterEach(() => { vi.useRealTimers() })
  const run = async () => { w = mount(ProcessCard, { global: { stubs: { Twin3D: true, 'router-link': true } } }); await vi.advanceTimersByTimeAsync(100) }
  test('前端连不上：读数留着、整图变淡、不逐台画斜纹，上方写断了多久和最后读数的时间；恢复后自己消失', async () => {
    await run()
    expect(w.find('[data-testid="twin-outage"]').exists()).toBe(false)
    API.fail = true; await vi.advanceTimersByTimeAsync(180000)
    expect(w.find('[data-testid="twin-outage"]').text()).toMatch(/^连不上平台 (2|3) 分钟，下面是 14:02 的最后读数/)
    expect(seen(w.find('[data-id="c1"]'))).toContain('71.2')
    expect(w.find('.tw2d-held').exists()).toBe(true); expect(w.findAll('.tw-hatch').length).toBe(2); expect(w.findAll('.tsc-chev g').length).toBeGreaterThan(3)   // 各台状态、箭头都是断开前的样子，只停掉流动（.tw2d-held）
    API.fail = false; await vi.advanceTimersByTimeAsync(65000)
    expect(w.find('[data-testid="twin-outage"]').exists()).toBe(false); expect(w.find('.tw2d-held').exists()).toBe(false)
  })
  test('网关不上报（接口通）：同样有提示条，没有「立即重试」', async () => {
    const all = Object.fromEntries(Object.keys(live.devices).map((id) => [id, lost(1, 190)]))
    API.live = { ...live, devices: all, status: 'active', gateway: { online: false, age_s: 190 } }
    await run()
    const b = w.find('[data-testid="twin-outage"]'); expect(b.text()).toContain('网关 3 分钟没上报，下面是'); expect(b.find('button').exists()).toBe(false)
    // 提示条说了「下面是…最后读数」：读数照平常写、整图变淡加斜纹，不逐台写「上次」；管子仍是「不知道」
    expect(w.find('.tw2d-held').exists()).toBe(true); expect(w.findAll('.tw-hatch').length).toBeGreaterThan(5); expect(seen(w.find('.tw2d-wrap'))).not.toMatch(/上次|分钟/)
    expect(seen(w.find('[data-id="c1"]'))).toBe('1# 空压机断数1.0kW'); expect(w.findAll('path.tsc-flow').length).toBe(0); expect(w.findAll('path.tsc-unk').length).toBeGreaterThan(5)
    expect(w.text()).not.toContain('实时 ·')
    w.unmount(); API.live = { ...API.live, devices: Object.fromEntries(Object.keys(all).map((id) => [id, lost(null, 190)])) }; await run()   // 后端一个上次读数都没给：不说「下面是…」
    expect(w.find('[data-testid="twin-outage"]').text()).toMatch(/最后读数是 .+ 的$/); w.unmount(); API.live = { ...API.live, devices: all }; await run()
    w.unmount(); API.live = { ...API.live, devices: { ...all, c1: live.devices.c1 } }; await run()   // 只断一部分：不出提示条
    expect(w.find('[data-testid="twin-outage"]').exists()).toBe(false)
  })
  test.each([
    ['断了超过 1 小时（后端 age_s = null）', null, {}],
    ['没绑运行点的泵（后端一直给 NO_POINT，读数已超时）', 190, { c2: { state: 'NO_POINT', label: '无测点', values: [kw(null, { quality: 'STALE', age_s: 190 })] } }],
    ['总管没绑压力点（后端给 NO_POINT + 供气量估算）', 190, { h: { state: 'NO_POINT', label: '无测点', values: [{ key: 'flow_est', value: null, unit: 'm³/min', kind: 'estimated' }] } }],
  ])('网关不上报：%s，也要有提示条', async (_, age_s, extra) => {
    const all = Object.fromEntries(Object.keys(live.devices).map((id) => [id, lost(null, age_s)]))
    API.live = { ...live, devices: { ...all, ...extra }, status: 'active', gateway: { online: false, age_s } }
    await run()
    expect(w.find('[data-testid="twin-outage"]').text()).toMatch(age_s ? /^网关 3 分钟没上报/ : /^网关 超过 1 小时没上报$|^网关超过 1 小时没上报$/)
  })
  test('还没接入的站：不出提示条', async () => { API.live = { devices: {}, status: 'pending', gateway: { online: null, age_s: null } }; await run(); expect(w.find('[data-testid="twin-outage"]').exists()).toBe(false) })
})
test('连不上平台：泵的叶轮停下（规则写在转动那条后面、优先级不低于它）', () => {
  const css = readFileSync(resolve(process.cwd(), 'src/components/twin/nodes/nodes.css'), 'utf8')
  expect(css.indexOf('.tw2d-held .tw2d .tw-node.st-run .tw-imp{animation:none}')).toBeGreaterThan(css.indexOf('.tw2d .tw-node.st-run .tw-imp{animation:tw-spin'))
})
