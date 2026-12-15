// 孪生图编辑器 F6：旋转（编辑器设计 §4.6）。接口位置和朝向跟着图元转，转过的接口自动走线从朝向直着出来
import { describe, test, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { rotOf, portOffset, portDir, anchorsOf, turnRoute, barTurn, barRoute, routes2D, box2D } from '../src/twin/ports.js'
import { canTurn, autoLook, freeze2D, frame2D } from '../src/twin/state.js'
import { OVERLAY_SCHEMA, applyOverlay, rotateNodes, moveNode, takeover, setRoute, routesOf, duplicateElement, followRoutes } from '../src/admin/twin-editor/model.js'
import Canvas from '../src/admin/twin-editor/Canvas.vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'

const PUMP = { id: 'p', type: 'pump', template: 'pump.vsd' }, BOX = { w: 60, h: 60 }
describe('接口跟着转', () => {
  test('水泵四个方向：出口右 → 下 → 左 → 上（同图元里的管嘴），进口在对面', () => {
    expect([0, 90, 180, 270].map((r) => portOffset(PUMP, 'discharge', { ...BOX, rot: r }))).toEqual([[30, 0], [0, 30], [-30, 0], [0, -30]])
    expect([0, 90, 180, 270].map((r) => portOffset(PUMP, 'suction', { ...BOX, rot: r }))).toEqual([[-30, 0], [0, -30], [30, 0], [0, 30]])
    expect([0, 90, 180, 270].map((r) => portDir(PUMP, 'suction', r))).toEqual([[-1, 0], [0, -1], [1, 0], [0, 1]])
  })
  test('朝向的写法：-90 = 270，450 = 90，不是 90 的倍数、不是数的当 0', () => {
    expect([[0, 0], [0, 0, -90], [0, 0, 450], [0, 0, 45], [0, 0, 'x'], null].map(rotOf)).toEqual([0, 270, 90, 0, 0, 0])
  })
  test('接入点：坐标按朝向，名字不变', () => {
    expect(anchorsOf(PUMP, [100, 200, 90], { ...BOX, rot: 90 }).map((a) => [a.x, a.y, a.label])).toEqual([[100, 170, '吸入口'], [100, 230, '排出口']])
  })
})

const ortho = (p) => p.every((q, i) => !i || q[0] === p[i - 1][0] || q[1] === p[i - 1][1])
describe('走线', () => {
  test('正对着：一根直线；错开：两个弯；同向：绕一下，都不倒插', () => {
    expect(turnRoute([0, 0], [0, 1], [0, 100], [0, -1])).toEqual([[0, 0], [0, 100]])
    expect(turnRoute([0, 0], [0, 1], [60, 100], [0, -1])).toEqual([[0, 0], [0, 50], [60, 50], [60, 100]])
    expect(turnRoute([0, 0], [0, 1], [100, 60], [-1, 0])).toEqual([[0, 0], [0, 60], [100, 60]])
  })
  test('两头背对着、在一条线上：绕出去，不原路折回', () => {
    for (const [P, Q] of [[[100, 0], [0, 0]], [[60, 0], [20, 0]]]) {
      const r = turnRoute(P, [1, 0], Q, [-1, 0], [{ x: P[0] - 10, y: 0, w: 20, h: 20 }, { x: Q[0] + 10, y: 0, w: 20, h: 20 }]), v = r.slice(1).map((q, i) => [Math.sign(q[0] - r[i][0]), Math.sign(q[1] - r[i][1])])
      v.slice(1).forEach((d, i) => expect(d[0] === -v[i][0] && d[1] === -v[i][1], JSON.stringify(r)).toBe(false))
    }
  })
  test('随机摆：横平竖直，从接口朝外出、朝里进，端点不动', () => {
    let s = 5; const rnd = (n) => { s = (s * 1103515245 + 12345) % 2147483648; return s % n }, D = [[1, 0], [0, 1], [-1, 0], [0, -1]]
    for (let k = 0; k < 600; k++) {
      const A = { x: 0, y: 0, w: 60, h: 60 }, B = { x: rnd(800) - 400, y: rnd(800) - 400, w: 60, h: 60 }
      if (Math.abs(B.x) < 130 && Math.abs(B.y) < 130) continue
      const a = D[rnd(4)], b = D[rnd(4)], P = [a[0] * 30, a[1] * 30], Q = [B.x + b[0] * 30, B.y + b[1] * 30], r = turnRoute(P, a, Q, b, [A, B])
      expect(r, JSON.stringify([a, b, B])).not.toBeNull(); expect(ortho(r)).toBe(true); expect([r[0], r.at(-1)]).toEqual([P, Q])
      expect([Math.sign(r[1][0] - P[0]), Math.sign(r[1][1] - P[1])], JSON.stringify(r)).toEqual(a.map((v) => v + 0))
      expect([Math.sign(r.at(-2)[0] - Q[0]), Math.sign(r.at(-2)[1] - Q[1])], JSON.stringify(r)).toEqual(b.map((v) => v + 0))
    }
  })
  test('接长母管：从接口出线；正对着母管直连，背着、侧着的绕一下，都落在母管上', () => {
    const bar = [[0, 300], [400, 300]], go = (rot, x = 200) => barTurn(bar, { x, y: 200, w: 60, h: 60, rot }, PUMP, 'discharge')
    expect(go(90)).toEqual([[200, 230], [200, 300]])
    for (const r of [0, 180, 270]) { const q = go(r); expect(ortho(q), r).toBe(true); expect(q[0]).toEqual([[230, 200], 0, [170, 200], [200, 170]][r / 90]); expect(q.at(-1)[1]).toBe(300); expect(q.at(-2)[0]).toBe(q.at(-1)[0]) }
    expect(barTurn([[0, 240], [400, 240]], { x: 200, y: 200, w: 60, h: 60, rot: 90 }, PUMP, 'discharge')).toEqual([[200, 230], [200, 240]])   // 离母管很近也直连
    expect(go(90, 600).at(-1)).toEqual([400, 300]); expect(barTurn([[0, 230], [400, 230]], { x: 200, y: 200, w: 60, h: 60, rot: 90 }, PUMP, 'discharge')).toBeNull()
  })
  test('冷站转一台泵：吸入口和集水器那根从泵的左边接出来', () => {
    const a = JSON.parse(readFileSync('tests/fixtures/twin-chiller-01.json', 'utf8')).layout, o = rotateNodes(takeover(OV(), applyOverlay(a, OV())), ['chwp1'], ctx(a, OV())).overlay; o.views['2d'].pipes = {}
    const r = routes2D(applyOverlay(a, o)).find((x) => x.p.id === 'p1').pts; expect(r.at(-1)).toEqual([490, 505]); expect(r[0][1]).toBe(a.view2d.bars.rh[0][1])
  })
  test('没写过朝向的图元接长母管：走线和 barRoute 一样，两头方向、每种能转的图元都比', () => {
    for (const [type, template, o, i] of [['pump', 'pump.vsd', 'discharge', 'suction'], ['sensor', 'flowmeter.emf', 'b', 'a'], ['filter', 'filter.line', 'out', 'in'], ['regulator', 'regulator.frl', 'out', 'in'], ['vent', 'valve.vent', 'b', 'a'], ['header', 'header.air', 'b', 'a']]) {
      const d = { id: 'x', type, template }, bar = [[0, 400], [400, 400]], pipes = [{ id: 'p1', a: ['x', o], b: ['m', 'in1'], medium: 'water' }, { id: 'p2', a: ['m', 'out1'], b: ['x', i], medium: 'water' }]
      const go = (at) => { const L = { devices: [d, { id: 'm', type: 'water_header', template: 'header.water' }, { id: 'ch', type: 'chiller', template: 'chiller.screw' }], view2d: { nodes: { x: at, m: [200, 400], ch: [900, 100] }, bars: { m: bar } }, topology: { pipes_mode: 'manual', pipes } }; return routes2D(L).map((r) => r.pts) }
      const box = { x: 200, y: 200, ...box2D(d, false, [200, 200]) }
      expect(go([200, 200]), type).toEqual([barRoute(box, { bar }), barRoute({ bar }, box)]); const q = go([200, 200, 180]); expect(q[0], type).toEqual(barTurn(bar, { ...box, ...box2D(d, false, [200, 200, 180]) }, d, o)); expect(q[1], type).toEqual([...barTurn(bar, { ...box, ...box2D(d, false, [200, 200, 180]) }, d, i)].reverse()); for (const k of [0, 1]) expect(q[k], type).not.toEqual(go([200, 200])[k])
    }
  })
  test('手画管道的图：转过的泵从管嘴出线；没归人管的也一样', () => {
    const L = (mode) => ({ devices: [PUMP, { id: 'q', type: 'chiller', template: 'chiller.screw' }], links: [['p', 'q']], topology: { ...(mode && { pipes_mode: mode }), pipes: [{ id: 'a', a: ['p', 'discharge'], b: ['q', 'condIn'] }] }, view2d: { nodes: { p: [100, 100, 90], q: [400, 400] } } })
    const r = routes2D(L('manual'))[0].pts; expect(r[0]).toEqual([100, 130]); expect(r[1][0]).toBe(100); expect(r.at(-1)).toEqual([302, 376])
    expect(routes2D(L())[0].pts).toEqual(r)
    const none = L(); none.view2d.nodes.p = [100, 100]; expect(routes2D(none)[0].pts[0]).toEqual([120, 100])   // 没转过的照旧走
  })
})

const FX = JSON.parse(readFileSync('../tests/fixtures/twin_editor_cases.json', 'utf8')), AIR = () => { const l = JSON.parse(JSON.stringify(FX.stations['st-demo-01']).replaceAll('"hdr"', '"f1"')), d = l.devices.find((x) => x.id === 'f1'); Object.assign(d, { type: 'filter', template: 'filter.line' }); const P = l.topology.pipes; P[3].b[1] = 'in'; P[4].a[1] = 'out'; return l }, OV = (o = {}) => ({ schema: OVERLAY_SCHEMA, ...o })
const ctx = (auto, ov) => ({ auto, layout: applyOverlay(auto, ov), freeze: freeze2D })
const nodes = (ov) => ov.views['2d'].nodes
describe('哪些能转', () => {
  test('泵、流量计、过滤器、调压阀、放气阀、总管能转；罐、空压机、冷干机、冷机、读数卡片不转，存了朝向也当没有', () => {
    const d = (type, template) => ({ id: 'x', type, template })
    for (const x of [d('pump', 'pump.vsd'), d('sensor', 'flowmeter.emf'), d('filter', 'filter.line'), d('regulator', 'regulator.frl'), d('vent', 'valve.vent'), d('header', 'header.air')]) expect(canTurn(x, false), x.type).toBe(true)
    for (const x of [d('tank', 'tank.vertical'), d('compressor', 'compressor.screw'), d('dryer', 'dryer.refrigerated'), d('chiller', 'chiller.screw'), d('filter', 'generic.card'), d('workshop', 'zone.workshop'), undefined]) { expect(canTurn(x, false)).toBe(false); if (x) expect(box2D(x, false, [0, 0, 90]).rot).toBeUndefined() }
    expect(canTurn(d('pump', 'pump.vsd'), true)).toBe(false)   // 空压站样子的图里泵是卡片
  })
  test('过滤器竖着：接口在上、下，270° 反过来，180° 左右对调；占位跟着换', () => {
    const f = { id: 'f', type: 'filter', template: 'filter.line' }, at = (r, p) => portOffset(f, p, box2D(f, true, [0, 0, r]))
    expect([0, 90, 180, 270].map((r) => at(r, 'in'))).toEqual([[-22, 0], [0, -28], [22, 0], [0, 28]]); expect(at(90, 'out')).toEqual([0, 28])
    expect(box2D(f, true, [0, 0, 90])).toMatchObject({ w: 260, h: 80 }); expect(box2D(f, true, [0, 0, 180]).h).toBe(box2D(f, true).h)
    const v = { id: 'v', type: 'vent', template: 'valve.vent' }; expect([90, 270].map((r) => portOffset(v, 'b', box2D(v, true, [0, 0, r])))).toEqual([[0, 48], [0, -48]])
  })
})
describe('转一次', () => {
  test('自动排布的图先固化，别的设备不动；转四次回到原样的坐标；挪动不丢朝向', () => {
    const a = AIR(), r = rotateNodes(OV(), ['f1'], ctx(a, OV())), xy = freeze2D(a); expect(r.n).toBe(1)
    expect(nodes(r.overlay).f1).toEqual([...xy.f1.map(Math.round), 90]); expect(Object.keys(nodes(r.overlay)).length).toBe(Object.keys(xy).length)
    let o = r.overlay; for (let i = 0; i < 3; i++) o = rotateNodes(o, ['f1'], ctx(a, o)).overlay; expect(nodes(o).f1.length).toBe(2)
    expect(nodes(moveNode(r.overlay, 'f1', [500, 500], ctx(a, r.overlay))).f1).toEqual([500, 500, 90])
  })
  test('几台一起转：不能转的跳过；一台都不能转时原样', () => {
    const a = AIR(), r = rotateNodes(OV(), ['f1', 'v1', 'c1'], ctx(a, OV())); expect(r.n).toBe(1); expect(nodes(r.overlay).v1.length).toBe(2)
    const ov = OV(); expect(rotateNodes(ov, ['v1'], ctx(a, ov))).toEqual({ overlay: ov, n: 0, lost: 0 })
  })
  test('底图带朝向（冷站的泵 −90）：接着转到 0；转回底图的朝向就不存', () => {
    const a = JSON.parse(readFileSync('tests/fixtures/twin-chiller-01.json', 'utf8')).layout, one = rotateNodes(OV(), ['chwp1'], ctx(a, OV())).overlay; expect(nodes(one)).toEqual({ chwp1: [520, 505, 0] })
    let o = one; for (let i = 0; i < 3; i++) o = rotateNodes(o, ['chwp1'], ctx(a, o)).overlay; expect(o).toEqual(OV())
  })
  test('手画图、管道没归人管时转一台泵，再第一次动管道：接它的旧走线不抄过来', () => {
    const a = JSON.parse(readFileSync('tests/fixtures/twin-chiller-01.json', 'utf8')).layout, doc = JSON.parse(readFileSync('../config/twin/st-chiller-01.json', 'utf8'))
    const ov = { ...OV(), base: doc }, o = rotateNodes(ov, ['chwp1'], ctx(a, ov)).overlay, L = applyOverlay(a, o); L.view2d.pipes = { ...doc.views['2d'].pipes }
    const R = routesOf(takeover(o, L, a)); expect(R).not.toHaveProperty('p3'); expect(R).toHaveProperty('p4')
  })
  test('接在上面的手工走线回到自动，从转过的接口出线；没接在上面的留着', () => {
    const a = AIR(); let o = takeover(OV(), applyOverlay(a, OV())); const P = o.topology.pipes, on = P.find((p) => p.from.startsWith('f1:')), far = P.find((p) => !/f1:/.test(p.from + p.to))
    o.views = { '2d': { nodes: Object.fromEntries(Object.entries(freeze2D(a)).map(([k, v]) => [k, v.map(Math.round)])), pipes: { [on.id]: [[0, 0], [9, 0]], [far.id]: [[1, 1], [9, 1]] } } }
    const r = rotateNodes(o, ['f1'], ctx(a, o)); expect(r.lost).toBe(1); expect(Object.keys(routesOf(r.overlay))).toEqual([far.id])
    const L = applyOverlay(a, r.overlay), at = L.view2d.nodes.f1; expect(routes2D(L).find((x) => x.p.id === on.id).pts[0]).toEqual([at[0], at[1] + 28])
  })
})
describe('图上', () => {
  const draw = (r, look = true) => { const L = applyOverlay(AIR(), OV()); L.view2d = { nodes: Object.fromEntries(Object.entries(freeze2D(AIR())).map(([k, v]) => [k, k === 'f1' ? [...v, r] : v])) }; const w = mount(TwinSchematic2D, { props: { layout: L, live: null } }), h = w.find('[data-id=f1]').html(); w.unmount(); return { h, L } }
  test('过滤器竖着用竖的画法；文字都不转；画布框得下', () => {
    expect(draw(0).h).toContain('width="44"'); const v = draw(90); expect(v.h).toContain('width="40"'); expect(v.h).not.toContain('rotate('); expect(draw(180).h).toContain('scale(-1,1)')
    const f = frame2D(v.L), at = v.L.view2d.nodes.f1; expect(f.x + f.w).toBeGreaterThanOrEqual(at[0] + 130)
  })
  test('调压阀、放气阀、总管：180° 左右对调，270° 的放气阀朝上；竖着的字描底色；0° 什么都不加', () => {
    const html = (type, template, r) => { const L = { devices: [{ id: 'x', name: '甲', type, template, points: {} }], links: [], view2d: { nodes: { x: [300, 300, r] }, size: [900, 600] } }, w = mount(TwinSchematic2D, { props: { layout: L, live: null } }), h = w.find('[data-id=x]').html(); w.unmount(); return h }
    for (const [t, k] of [['regulator', 'regulator.frl'], ['vent', 'valve.vent']]) { expect(html(t, k, 180), t).toContain('scale(-1,1)'); expect(html(t, k, 0), t).not.toContain('scale(-1,1)') }
    expect(html('vent', 'valve.vent', 270)).toContain('rotate(-90)'); expect(html('vent', 'valve.vent', 90)).toContain('rotate(90)')
    for (const r of [0, 90, 180, 270]) expect(html('header', 'header.air', r).includes('tw-turned'), r).toBe(r % 180 !== 0)
  })
  test('画布的范围、编辑器的选框都按转过以后的占位', () => {
    const one = (r) => ({ devices: [{ id: 'x', name: '甲', type: 'vent', template: 'valve.vent', points: {} }], links: [], view2d: { nodes: { x: [300, 300, r] } } })
    expect(frame2D(one(90)).h).toBeGreaterThan(frame2D(one(0)).h)
    const w = mount(Canvas, { props: { layout: one(90) } }), b = w.vm.$.setupState.boxes[0]; w.unmount(); expect([b.w, b.h]).toEqual([240, 150])
  })
  test('冷站那种图：不能转的图元存了朝向也照横着画；放气阀存 -90 按 270 画；泵照旧按原样转', () => {
    const draw = (type, template, r) => { const L = { devices: [{ id: 'x', name: '甲', type, template, points: {} }, { id: 'ch', name: '冷机', type: 'chiller', template: 'chiller.screw', points: {} }], links: [], view2d: { nodes: { x: [300, 300, r], ch: [700, 300] }, size: [900, 600] } }
      expect(autoLook(L)).toBe(false); const w = mount(TwinSchematic2D, { props: { layout: L, live: null } }), h = w.find('[data-id=x]').html(); w.unmount(); return h }
    for (const [t, k] of [['tank', 'tank.vertical'], ['compressor', 'compressor.screw'], ['dryer', 'dryer.refrigerated'], ['workshop', 'zone.workshop'], ['tower', 'tower.crossflow']]) for (const r of [90, -90, 180, 45]) expect(draw(t, k, r), `${t} ${r}`).toBe(draw(t, k, 0))
    expect(draw('vent', 'valve.vent', -90)).toBe(draw('vent', 'valve.vent', 270)); expect(draw('filter', 'filter.line', -180)).toContain('scale(-1,1)'); expect(draw('pump', 'pump.vsd', 45)).toContain('rotate(45)')
  })
  test('接口圈、拖过的线头、再来一个都跟着转', () => {
    const L = { devices: [{ id: 'x', name: '甲', type: 'filter', template: 'filter.line', points: {} }], links: [], view2d: { nodes: { x: [300, 300, 90] } } }
    const w = mount(Canvas, { props: { layout: L } }), a = w.vm.$.setupState.anchors.map((q) => [q.x, q.y]); w.unmount(); expect(a).toEqual([[300, 272], [300, 328]])
    const auto = AIR(), el = { ...OV(), assets: { add: [{ id: 'm-1', template: 'filter.line', name: '滤' }] }, views: { '2d': { nodes: { ...freeze2D(auto), 'm-1': [300, 900, 90] } } } }
    expect(nodes(duplicateElement(el, 'm-1', 'm-2', '滤 2', [340, 940], ctx(auto, el)))['m-2']).toEqual([340, 940, 90])
  })
  test('转过以后再拖拐点：存下来的两头都在接口上；挪设备时线头跟着走（转过的在起点、在终点都比）', () => {
    for (const turn of [1, 2, 3]) {
      const a = AIR(); let o = takeover(OV(), applyOverlay(a, OV())); for (let i = 0; i < turn; i++) o = rotateNodes(o, ['f1'], ctx(a, o)).overlay
      o = moveNode(o, 'f1', [nodes(o).f1[0], 900], ctx(a, o))
      const ends = o.topology.pipes.filter((p) => /^f1:/.test(p.from) || /^f1:/.test(p.to)); expect(ends.length).toBe(2)
      for (const p of ends) {
        const C = ctx(a, o), start = p.from.startsWith('f1:'), pts = routes2D(C.layout).find((r) => r.p.id === p.id).pts.map((q) => [...q])
        const port = (ov) => { const L = applyOverlay(a, ov), d = L.devices.find((x) => x.id === 'f1'), n = L.view2d.nodes.f1, q = portOffset(d, (start ? p.from : p.to).split(':')[1], box2D(d, true, n)); return [n[0] + q[0], n[1] + q[1]] }
        const k = pts.length >> 1, v = pts[k - 1][0] === pts[k][0] ? 0 : 1; if (k > 1 && k < pts.length - 1) { pts[k - 1][v] += 10; pts[k][v] += 10 }
        const kept = setRoute(o, p.id, pts, C), line = routesOf(kept)[p.id], end = (l) => (start ? l[0] : l.at(-1)); expect(end(line), `${turn} ${p.id}`).toEqual(port(kept))
        const B = applyOverlay(a, kept).view2d.nodes, moved = moveNode(kept, 'f1', [B.f1[0] + 20, B.f1[1] + 30], ctx(a, kept)), N = applyOverlay(a, moved), f = followRoutes(moved, B, N.view2d.nodes, N)
        if (f.lost.includes(p.id)) expect(routesOf(f.overlay)[p.id]).toBeUndefined(); else expect(end(routesOf(f.overlay)[p.id]), `${turn} ${p.id}`).toEqual(port(f.overlay))
      }
    }
  })
  test('挪走转一圈再挪回原位：朝向写法不同（270 和 -90）也算没动', () => {
    const doc = JSON.parse(readFileSync('../config/twin/st-chiller-01.json', 'utf8')), a = JSON.parse(readFileSync('tests/fixtures/twin-chiller-01.json', 'utf8')).layout, ov = { ...OV(), base: doc, views: { '2d': { nodes: { chwp1: [520, 505, 270] } } } }
    expect(applyOverlay(a, ov).view2d.pipes).toHaveProperty('p3')
  })
  test('离得远的设备不影响走线（只看两头 160 以内的）；挡在中间的照样绕开', () => {
    const A = { x: 0, y: 0, w: 60, h: 60 }, B = { x: 300, y: 300, w: 60, h: 60 }, go = (...o) => turnRoute([0, 30], [0, 1], [300, 270], [0, -1], [A, B, ...o])
    expect(go({ x: 1000, y: 150, w: 60, h: 60 })).toEqual(go()); const r = go({ x: 150, y: 150, w: 60, h: 60 }); expect(r).not.toEqual(go()); expect(ortho(r)).toBe(true)
  })
})
