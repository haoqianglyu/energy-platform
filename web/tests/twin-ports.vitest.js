// 孪生图接口位置表和按接口走线（ports.js；编辑器设计 §2.1、§4.6、§4.8）：看板 2D 组件和编辑器共用。
// 接口位置表对着后端生成的 tests/fixtures/twin_template_ports.json（= templates.yaml 里会进 2D 的模板的接口，test_twin_template_ports.py 钉住）；
// 看板现有的图走线不变见 twin-routes-golden.vitest.js
import { describe, test, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount } from '@vue/test-utils'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import { PORTS, templatePorts, portSide, portOffset, anchorsOf, inlinePorts, routes2D, box2D, portLabel, insertSpot } from '../src/twin/ports.js'
import { freeze2D, routePts, pipes2D, port } from '../src/twin/state.js'

const read = (p) => JSON.parse(readFileSync(resolve(__dirname, p), 'utf8'))
const { _note, ...TPL } = read('../../tests/fixtures/twin_template_ports.json')
const AIR = read('../../tests/fixtures/twin_editor_cases.json').stations['st-demo-01']
// 编译后的布局：样例站只留了 id / a / b，补上 from / to / medium（同后端编译后的管道）
const air = () => { const l = structuredClone(AIR); l.topology.pipes = l.topology.pipes.map((p) => ({ ...p, from: p.a.join(':'), to: p.b.join(':'), medium: 'air', kind: 'pipe' })); return l }

describe('接口位置表（§4.6、§4.8：模板加了接口而表里没有 → 失败）', () => {
  test('templates.yaml 里会进 2D 的每个模板的每个接口都有位置，顺序同模板，没有多出来的', () => {
    for (const [name, t] of Object.entries(TPL)) {
      if (!t.ports.length) { expect(Object.keys(PORTS[name] || {}), name).toEqual([]); continue }
      expect(Object.keys(PORTS[name] || {}), name).toEqual(t.ports)
      const dev = { id: 'x', template: name, type: t.type }
      for (const p of t.ports) {
        expect(['in', 'out'], `${name}.${p}`).toContain(portSide(dev, p))
        expect(portOffset(dev, p, box2D(dev, true)), `${name}.${p}`).toEqual([expect.any(Number), expect.any(Number)])
        expect(portLabel(dev, p)).not.toMatch(/^接口 /)   // 都有中文名
      }
    }
    expect(Object.keys(PORTS).filter((k) => !(k in TPL))).toEqual([])   // 表里没有 yaml 里已经没有的模板
  })
  test('空压站画好的图元：接口位置 = 渲染器原来的进 / 出偏移（看板现有的图一个像素不变）；同一侧几个口合成一个接入点', () => {
    for (const [tpl, type] of [['compressor.screw', 'compressor'], ['tank.vertical', 'tank'], ['filter.line', 'filter'], ['dryer.refrigerated', 'dryer'], ['header.air', 'header'], ['zone.workshop', 'workshop']]) {
      const d = { template: tpl, type }
      for (const p of templatePorts(d)) expect(portOffset(d, p)).toEqual([port(type, 'h')[portSide(d, p) === 'in' ? 0 : 1], 0])
    }
    const tank = anchorsOf({ id: 'v1', template: 'tank.vertical', type: 'tank', name: '湿罐' }, [300, 200], { w: 130, h: 300 })
    expect(tank).toEqual([{ x: 272, y: 200, side: 'in', ports: ['in1', 'in2', 'in3', 'in4', 'in5', 'in6', 'in7', 'in8'], label: '进口' }, { x: 328, y: 200, side: 'out', ports: ['out'], label: '出口' }])
    // 收窄过的只出能用的口；冷机四个口四个位置
    expect(anchorsOf({ id: 'v1', template: 'tank.vertical', type: 'tank' }, [0, 0], {}, ['in1', 'out'])[0].ports).toEqual(['in1'])
    expect(anchorsOf({ id: 'ch', template: 'chiller.screw', type: 'chiller' }, [0, 0], { w: 196, h: 106 }).map((a) => [a.x, a.y, a.label]))
      .toEqual([[-98, 24, '冷冻水进'], [98, 24, '冷冻水出'], [-98, -24, '冷却水进'], [98, -24, '冷却水出']])
  })
  test('分集水器 4 进 4 出加旁通：每个口各占一处、都在占位以内，隔得开；原来两进两出的位置没动', () => {
    const h = { id: 'sh', template: 'header.water', type: 'water_header' }, b = box2D(h, false), as = anchorsOf(h, [0, 0], b)
    expect(as.map((a) => a.ports)).toEqual([['in1'], ['in2'], ['in3'], ['in4'], ['out1'], ['out2'], ['out3'], ['out4'], ['bp']])
    for (const s of ['in', 'out']) { const ys = as.filter((a) => a.side === s).map((a) => a.y).sort((x, y) => x - y); for (const y of ys) expect(Math.abs(y)).toBeLessThan(b.h / 2); ys.slice(1).forEach((y, i) => expect(y - ys[i]).toBeGreaterThanOrEqual(18)) }
    expect(['in1', 'in2', 'out1', 'out2', 'bp'].map((p) => portOffset(h, p, b)[1])).toEqual([-20, 20, -20, 20, 0])
  })
  test('一进一出：过滤器、冷干机、球阀是；储气罐、总管、车间不是', () => {
    expect(inlinePorts({ template: 'filter.line' })).toEqual({ in: 'in', out: 'out' })
    expect(inlinePorts({ template: 'valve.vent' })).toEqual({ in: 'a', out: 'b' })
    for (const t of ['tank.vertical', 'header.air', 'zone.workshop', 'manifold.block']) expect(inlinePorts({ template: t })).toBeNull()
  })
  test('没带模板的设备（看板模拟数据）按类型取默认模板', () => {
    expect(templatePorts({ type: 'header' })).toEqual(['a', 'b', 'b2', 'b3', 'b4'])
  })
})

describe('按接口走线（ports.routes2D，渲染器和编辑器共用）', () => {
  const frozen = () => { const l = air(); l.view2d = { nodes: freeze2D(l) }; return l }
  test('空压站固化后：每根管道的折线和以前按类型走线（routePts 不带接口）逐点相同', () => {
    const L = frozen(), N = L.view2d.nodes, T = Object.fromEntries(L.devices.map((d) => [d.id, d]))
    const B = (id) => ({ x: N[id][0], y: N[id][1], ...box2D(T[id], true) }), obs = L.devices.map((d) => B(d.id))
    const r = routes2D(L)
    expect(r.length).toBe(pipes2D(L).length)
    for (const { p, pts } of r) expect(pts).toEqual(routePts(B(p.a[0]), B(p.b[0]), 'h', T[p.a[0]].type, T[p.b[0]].type, obs))
  })
  test('手画管道的图（pipes_mode = manual）：流向对调过的管道（从进口画到出口）路线不变，只是倒过来（流向动画跟着反）', () => {
    const L = frozen(); L.topology.pipes_mode = 'manual'
    const before = routes2D(L).find((x) => x.p.id === 'p4').pts
    const q = L.topology.pipes.find((p) => p.id === 'p4'); [q.a, q.b] = [q.b, q.a]; L.links = L.links.map(([a, b]) => (a === 'v1' && b === 'hdr' ? ['hdr', 'v1'] : [a, b]))
    expect(routes2D(L).find((x) => x.p.id === 'p4').pts).toEqual([...before].reverse())
  })
})

describe('手画管道的图里串进竖着的管道不绕圈（走线：上下错开的两台先试 L、再试缝里的 Z）', () => {
  const A = { x: 100, y: 100, w: 80, h: 40 }
  test('侧口可以竖着进出：对得上直接竖着下去；进口在出口左边就从两台之间的缝里横过去；不给接口表（按类型画）照旧绕行', () => {
    expect(routePts(A, { x: 150, y: 250, w: 40, h: 30 }, 'h', 'header', 'filter', [], { o: [40, 0], i: [-20, 0] })).toEqual([[140, 100], [140, 177.5], [130, 177.5], [130, 250]])
    expect(routePts(A, { x: 180, y: 250, w: 40, h: 30 }, 'h', 'header', 'filter', [], { o: [40, 0], i: [-20, 0] })).toHaveLength(4)   // 不重叠：照旧 Z
    expect(routePts(A, { x: 150, y: 250, w: 40, h: 30 }, 'h', 'header', 'filter', [])).toHaveLength(6)   // 没给接口：绕行
    // 左右并排（上下有重叠）、或者缝里有别的设备：绕行
    expect(routePts(A, { x: 90, y: 120, w: 40, h: 30 }, 'h', 'header', 'filter', [], { o: [40, 0], i: [-20, 0] })).toHaveLength(6)
    expect(routePts(A, { x: 150, y: 250, w: 40, h: 30 }, 'h', 'header', 'filter', [{ x: 135, y: 177, w: 60, h: 20 }], { o: [40, 0], i: [-20, 0] })).toHaveLength(6)
  })
  test('拖过滤器到总管 → 车间那根竖段上：放到两半都走得直的位置，串进去以后两根管都不出两端围成的框', () => {
    const devs = [{ id: 'hdr', type: 'header', template: 'header.air', name: '总管' }, { id: 'shop', type: 'workshop', template: 'zone.workshop', name: '车间' }, { id: 'f', template: 'filter.line', type: 'filter', name: '过滤器' }]
    const P = (id, a, b) => ({ id, from: a.join(':'), to: b.join(':'), a, b, medium: 'air', kind: 'pipe' })
    const before = { devices: devs.slice(0, 2), links: [['hdr', 'shop']], topology: { pipes_mode: 'manual', pipes: [P('p1', ['hdr', 'b'], ['shop', 'a'])] }, view2d: { nodes: { hdr: [300, 100], shop: [500, 640] } } }
    const seg = routes2D(before)[0].pts
    expect(seg[1][0]).toBe(seg[2][0])   // 有一段竖的
    const at = insertSpot(before, 'p1', devs[2], [seg[1][0] + 3, 190])
    expect(at[1]).toBeGreaterThan(190)   // 离总管太近：往下挪出缝
    const after = { devices: devs, links: [['hdr', 'f'], ['f', 'shop']], topology: { pipes_mode: 'manual', pipes: [P('p1', ['hdr', 'b'], ['f', 'in']), P('p2', ['f', 'out'], ['shop', 'a'])] }, view2d: { nodes: { ...before.view2d.nodes, f: at } } }
    for (const { pts } of routes2D(after)) {
      expect(pts.length).toBeLessThanOrEqual(4)
      for (const [x, y] of pts) { expect(x).toBeGreaterThanOrEqual(seg[0][0]); expect(x).toBeLessThanOrEqual(seg[3][0]); expect(y).toBeGreaterThanOrEqual(100); expect(y).toBeLessThanOrEqual(640) }
    }
    // 左右放不下（车间就在总管右下方不远）：出口对着车间进口，和总管之间留缝；两半都不超过两个弯、不出框
    const tight = { ...before, view2d: { nodes: { hdr: [300, 100], shop: [430, 560] } } }
    const ts = routes2D(tight)[0].pts, at2 = insertSpot(tight, 'p1', devs[2], [ts[1][0], 200])
    const after2 = { ...after, view2d: { nodes: { ...tight.view2d.nodes, f: at2 } } }
    for (const { pts } of routes2D(after2)) {
      expect(pts.length).toBeLessThanOrEqual(4)
      for (const [x, y] of pts) { expect(x).toBeGreaterThanOrEqual(at2[0] - 30); expect(x).toBeLessThanOrEqual(ts[ts.length - 1][0]); expect(y).toBeGreaterThanOrEqual(100); expect(y).toBeLessThanOrEqual(560) }
    }
    // 落在横段上：上下对齐到那一段
    expect(insertSpot(before, 'p1', devs[2], [320, 108])).toEqual([320, 100])
    expect(insertSpot(before, 'nope', devs[2], [1, 2])).toEqual([1, 2])
  })
})

describe('看板现有的图不按接口走（只有手画管道的图按接口）', () => {
  const lay = (manual) => ({
    devices: [{ id: 'ch', type: 'chiller', template: 'chiller.screw', name: '冷机' }, { id: 'pu', type: 'pump', template: 'pump.vsd', name: '泵' }],
    links: [['ch', 'pu']], view2d: { nodes: { ch: [100, 100], pu: [500, 300] } },
    topology: { ...(manual && { pipes_mode: 'manual' }), pipes: [{ id: 'w1', from: 'ch:evapOut', to: 'pu:suction', a: ['ch', 'evapOut'], b: ['pu', 'suction'], medium: 'chw', kind: 'pipe' }] },
  })
  test('冷机没有折线的管道：照看板原来按类型的进 / 出偏移走；手画的图从冷冻水出口（下面 24）出来', () => {
    const L = lay(false), B = (id) => ({ x: L.view2d.nodes[id][0], y: L.view2d.nodes[id][1], ...box2D(L.devices.find((d) => d.id === id), false) })
    expect(routes2D(L)[0].pts).toEqual(routePts(B('ch'), B('pu'), 'h', 'chiller', 'pump', [B('ch'), B('pu')]))
    const m = routes2D(lay(true))[0].pts
    expect(m[0]).toEqual([100 + 98, 100 + 24])
    expect(m).not.toEqual(routes2D(L)[0].pts)
  })
  test('手画的图里同一对设备的两根管道都画；不是手画的照旧只画一根', () => {
    const H = (id) => ({ id, template: 'header.water', type: 'water_header', name: id })
    const pipes = [{ id: '1', a: ['a', 'out1'], b: ['b', 'in1'], medium: 'chw_s' }, { id: '2', a: ['a', 'out2'], b: ['b', 'in2'], medium: 'chw_s' }]
    const L = { devices: [H('a'), H('b')], topology: { pipes_mode: 'manual', pipes }, view2d: { nodes: { a: [200, 200], b: [700, 300] } } }
    const r = routes2D(L)
    expect(r.map((x) => x.p.id)).toEqual(['1', '2']); expect(r[0].pts).not.toEqual(r[1].pts)
    expect(routes2D({ ...L, topology: { pipes } }).map((x) => x.p.id)).toEqual(['1'])
  })
  test('绕行时避开柜子、传感器卡片和编辑器的未摆放框（占位尺寸搬进 ports.js 后照旧）', () => {
    expect(box2D({ id: 'x', type: 'panel' }, false)).toMatchObject({ w: 220, h: 104 })
    expect(box2D({ id: 'x', type: 'sensor' }, false)).toMatchObject({ w: 220, h: 86 })
    const L = lay(false); L.view2d.nodes = { ch: [900, 300], pu: [200, 300], x: [550, 300] }   // 冷机在泵右边：绕行；中间挡着一张卡片
    const lane = (type) => routes2D({ ...L, devices: [...L.devices, { id: 'x', type, name: 'x' }] })[0].pts[2][1]
    expect(lane('panel')).toBe(300 - 52 - 56); expect(lane('sensor')).toBe(300 - 43 - 56)
    const w = mount(TwinSchematic2D, { props: { layout: L, live: null, avoid: [{ x: 550, y: 300, w: 200, h: 300, go: 40 }] } }), d = w.find('path.tsc-pipe').attributes('d')
    w.unmount()
    expect(Math.min(...[...d.matchAll(/[\d.]+,([\d.]+)/g)].map((m) => +m[1]))).toBe(300 - 150 - 40)
  })
  test('从发布到看板：后端合并、编译出来的手画布局（tests/test_twin_manual_routes.py 生成），看板画的管道从冷冻水出口出来、接到泵的吸入口', () => {
    const { _note: _n, ...L } = read('../../tests/fixtures/twin_manual_published.json')
    const N = L.view2d.nodes, at = (lay) => { const w = mount(TwinSchematic2D, { props: { layout: lay, live: null } }), d = w.findAll('path.tsc-pipe').map((p) => p.attributes('d')); w.unmount(); return d }
    const d = at(L)
    expect(d).toHaveLength(1)
    const n = d[0].match(/-?[\d.]+/g).map(Number)
    expect(n.slice(0, 2)).toEqual([N['ch-1'][0] + 98, N['ch-1'][1] + 24])
    expect(n.slice(-2)).toEqual([N['chwp-1'][0] - 30, N['chwp-1'][1]])
    const auto = structuredClone(L); delete auto.topology.pipes_mode
    expect(at(auto)[0].match(/-?[\d.]+/g).map(Number)[1]).toBe(N['ch-1'][1])   // 没有标记：照原来从中间出
  })
})
