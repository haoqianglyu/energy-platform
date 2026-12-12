// 孪生图编辑器 F2：接口位置表、管道的改动层运算（编辑器设计 §4.2、§4.6、§4.8 单元测试）。
// 接口位置表对着后端生成的 tests/fixtures/twin_template_ports.json（= templates.yaml 里会进 2D 的模板的接口，test_twin_editor_cases.py 钉住）；
// 合并规则（manual 管道、自动时隐藏一进一出的设备接通）的前后端一致在 twin-editor-model.vitest.js 的共用样例里。
import { describe, test, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { PORTS, templatePorts, portSide, portOffset, anchorsOf, inlinePorts, routes2D, box2D, portLabel, insertSpot } from '../src/twin/ports.js'
import { freeze2D, routePts, pipes2D, port } from '../src/twin/state.js'
import {
  OVERLAY_SCHEMA, emptyOverlay, applyOverlay, takeover, isManual, currentPipes, canConnect, connectPipe, deletePipe, swapPipe, setPipeMedium,
  giveBackPipes, splitPipe, deleteElement, addElement, hideNode, restoreNode, usedPorts, pipesNow, newPipeId,
} from '../src/admin/twin-editor/model.js'
import { initHistory, commit, undo } from '../src/admin/twin-editor/history.js'

const read = (p) => JSON.parse(readFileSync(resolve(__dirname, p), 'utf8'))
const { _note, ...TPL } = read('../../tests/fixtures/twin_template_ports.json')
const FX = read('../../tests/fixtures/twin_editor_cases.json')
const AIR = FX.stations['st-demo-01'], OWN = FX.ports['st-demo-01']
const deepFreeze = (o) => { if (o && typeof o === 'object') { Object.freeze(o); Object.values(o).forEach(deepFreeze) } return o }
// 编译后的布局（前端即时合并的输入）：样例站只留了 id / a / b，补上 from / to / medium（同后端编译后的管道）
const air = () => { const l = structuredClone(AIR); l.topology.pipes = l.topology.pipes.map((p) => ({ ...p, from: p.a.join(':'), to: p.b.join(':'), medium: 'air', kind: 'pipe' })); return l }
const lay = (ov = emptyOverlay()) => applyOverlay(air(), ov, undefined, OWN)
const FILTER = { id: 'm-filt0001', template: 'filter.line', name: '过滤器' }
const SHOP = { id: 'm-shop0001', template: 'zone.workshop', name: '喷涂车间' }
const ctx = { auto: AIR, layout: AIR, freeze: () => freeze2D(AIR) }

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
  test('流向对调过的管道（从进口画到出口）：路线不变，只是倒过来（流向动画跟着反）', () => {
    const L = frozen(), before = routes2D(L).find((x) => x.p.id === 'p4').pts
    const q = L.topology.pipes.find((p) => p.id === 'p4'); [q.a, q.b] = [q.b, q.a]; L.links = L.links.map(([a, b]) => (a === 'v1' && b === 'hdr' ? ['hdr', 'v1'] : [a, b]))
    expect(routes2D(L).find((x) => x.p.id === 'p4').pts).toEqual([...before].reverse())
  })
})

describe('第一次动管道：接管（§4.6）', () => {
  test('pipes_mode = manual，图上现在的全部管道抄进来、id 不变，再做这次改动；入参不被改', () => {
    const ov = deepFreeze(emptyOverlay())
    const o = connectPipe(ov, lay(), { id: 'p-new', from: { id: 'hdr', port: 'b2' }, to: { id: 'c1', port: 'out' } }, OWN)   // 连不上（c1:out 已用）：原样
    expect(o).toEqual(emptyOverlay())
    const t = takeover(ov, lay())
    expect(isManual(t)).toBe(true)
    expect(t.topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p4', 'p5'])
    expect(t.topology.pipes[0]).toEqual({ id: 'p1', from: 'c1:out', to: 'v1:in1', medium: 'air' })
    // 接管后合并出来的图和接管前一样
    expect(lay(t).topology.pipes.map(({ id, a, b }) => ({ id, a, b }))).toEqual(AIR.topology.pipes)
    expect(lay(t).links).toEqual(AIR.links)
    // 已经是人管的：不重抄
    const t2 = takeover(deletePipe(t, lay(t), 'p5'), lay())
    expect(t2.topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p4'])
  })
  test('接管 + 这次改动是一份新状态：撤销一次回到自动', () => {
    const ov = emptyOverlay(), h = commit(initHistory(ov), deletePipe(ov, lay(), 'p5'), '删管道')
    expect(isManual(h.present)).toBe(true)
    expect(undo(h).present).toBe(ov)
  })
  test('旧布局只有工艺连线（看板模拟数据）：按连线补管道，接口挑两端第一个空着的出口 / 进口', () => {
    const L = { devices: [{ id: 'c1', type: 'compressor' }, { id: 'c2', type: 'compressor' }, { id: 'v1', type: 'tank' }, { id: 'hdr', type: 'header' }], links: [['c1', 'v1'], ['c2', 'v1'], ['v1', 'hdr']] }
    expect(currentPipes(L)).toEqual([{ id: 'c1>v1', from: 'c1:out', to: 'v1:in1', medium: 'air' }, { id: 'c2>v1', from: 'c2:out', to: 'v1:in2', medium: 'air' }, { id: 'v1>hdr', from: 'v1:out', to: 'hdr:a', medium: 'air' }])
    const o = takeover(emptyOverlay(), L), m = applyOverlay({ ...L, topology: {} }, o)
    expect(m.links).toEqual(L.links)
  })
})

describe('连管道的规则（§4.8）', () => {
  const withShop = () => addElement(emptyOverlay(), SHOP, [1200, 300], ctx)
  test('只能接模板的接口；占用的接口不能再接；不能接到自己；不在图上的不行', () => {
    const ov = withShop(), L = lay(ov)
    expect(canConnect(ov, L, { id: 'hdr', port: 'b2' }, { id: SHOP.id, port: 'a' })).toEqual({ ok: true })
    expect(canConnect(ov, L, { id: 'hdr', port: 'b9' }, { id: SHOP.id, port: 'a' })).toEqual({ ok: false, why: 'port' })
    expect(canConnect(ov, L, { id: 'hdr', port: 'b' }, { id: SHOP.id, port: 'a' })).toEqual({ ok: false, why: 'used' })   // b 已接车间
    expect(canConnect(ov, L, { id: 'hdr', port: 'b2' }, { id: 'hdr', port: 'b3' })).toEqual({ ok: false, why: 'self' })
    expect(canConnect(ov, L, { id: 'hdr', port: 'b2' }, { id: 'nope', port: 'a' })).toEqual({ ok: false, why: 'missing' })
    // 连不上：改动层原样（不会因为接管而变成 manual）
    expect(connectPipe(ov, L, { id: 'q', from: { id: 'hdr', port: 'b' }, to: { id: SHOP.id, port: 'a' } }, OWN)).toEqual(ov)
  })
  test('画一根：加进 topology.pipes（介质照给）；用到底图收窄掉的口（总管 b2）把它加回 assets.patch.ports；合并后画得出来', () => {
    const ov = withShop(), o = connectPipe(ov, lay(ov), { id: 'p-x', from: { id: 'hdr', port: 'b2' }, to: { id: SHOP.id, port: 'a' }, medium: 'water' }, OWN)
    expect(o.topology.pipes.at(-1)).toEqual({ id: 'p-x', from: 'hdr:b2', to: `${SHOP.id}:a`, medium: 'water' })
    expect(o.assets.patch).toEqual({ hdr: { ports: ['a', 'b', 'b2'] } })
    const m = lay(o)
    expect(m.topology.pipes.find((p) => p.id === 'p-x')).toMatchObject({ a: ['hdr', 'b2'], b: [SHOP.id, 'a'], medium: 'water' })
    expect(m.links).toContainEqual(['hdr', SHOP.id])
    expect(usedPorts(pipesNow(o, m)).has('hdr:b2')).toBe(true)
  })
  test('新管道 id 不和现有的撞', () => {
    let i = 0; const r = () => [0, 0, 0, 0, 0, 0, 0, 0, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5][i++]
    expect(newPipeId(['p-aaaaaaaa'], r)).toBe('p-ssssssss')
  })
})

describe('删、对调、介质、交还自动', () => {
  test('删管道：连同手工走线；对调：from / to 互换、走线倒过来；改介质：只认六种', () => {
    const ov = { schema: OVERLAY_SCHEMA, views: { '2d': { pipes: { p4: [[0, 0], [5, 0]] } } } }
    const d = deletePipe(ov, lay(ov), 'p4')
    expect(d.topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p5'])
    expect(d.views).toBeUndefined()
    const s = swapPipe(ov, lay(ov), 'p4')
    expect(s.topology.pipes.find((p) => p.id === 'p4')).toMatchObject({ from: 'hdr:a', to: 'v1:out' })
    expect(s.views['2d'].pipes.p4).toEqual([[5, 0], [0, 0]])
    expect(swapPipe(s, lay(s), 'p4').topology.pipes).toEqual(takeover(ov, lay(ov)).topology.pipes)   // 再对调一次回到原样
    expect(setPipeMedium(ov, lay(ov), 'p4', 'chw_s').topology.pipes.find((p) => p.id === 'p4').medium).toBe('chw_s')
    expect(setPipeMedium(ov, lay(ov), 'p4', 'steam').topology.pipes.find((p) => p.id === 'p4').medium).toBe('air')
  })
  test('交还自动：topology 整段删掉、views.2d.pipes 删掉，别的不动；合并后回到自动的管道', () => {
    const ov = { ...deletePipe(emptyOverlay(), lay(), 'p5'), title: '留着', views: { '2d': { pipes: { p1: [[0, 0], [1, 0]] }, nodes: { c1: [1, 2] } } } }
    const g = giveBackPipes(deepFreeze(ov))
    expect(g).toEqual({ schema: OVERLAY_SCHEMA, title: '留着', views: { '2d': { nodes: { c1: [1, 2] } } } })
    expect(lay(g).topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p4', 'p5'])
  })
})

describe('删设备连带删管道；串进管道 = 一根变两根，删掉 = 两根并回一根（§4.8）', () => {
  test('删示意图元：连着它的管道一起删', () => {
    const ov = connectPipe(addElement(emptyOverlay(), SHOP, [1200, 300], ctx), lay(addElement(emptyOverlay(), SHOP, [1200, 300], ctx)), { id: 'q1', from: { id: 'hdr', port: 'b2' }, to: { id: SHOP.id, port: 'a' } }, OWN)
    expect(deleteElement(ov, SHOP.id).topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p4', 'p5'])
  })
  test('管道归人管时隐藏本站设备：连着它的管道拿掉（服务端不会自动收起），恢复时放回去；自动时不动管道（服务端自己收起 / 接通）', () => {
    const m = takeover(emptyOverlay(), lay())
    const { overlay: o, stash } = hideNode(m, 'hdr')
    expect(o.topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3'])
    expect(stash.pipes.map((p) => p.id)).toEqual(['p4', 'p5'])
    expect(restoreNode(o, 'hdr', stash).topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p4', 'p5'])
    expect(hideNode(emptyOverlay(), 'hdr').overlay.topology).toBeUndefined()
    // 自动时隐藏一进一出的总管：即时合并把储气罐直接接到车间（同后端 _bridge）
    expect(lay(hideNode(emptyOverlay(), 'hdr').overlay).topology.pipes.at(-1)).toMatchObject({ id: 'p4+p5', a: ['v1', 'out'], b: ['ws', 'a'] })
  })
  test('过滤器串进储气罐 → 总管那根：p4 接到过滤器进口，新的一根从过滤器出口接到总管；删掉过滤器两根并回原来的 p4', () => {
    const add = addElement(emptyOverlay(), FILTER, [800, 300], ctx)
    const s = splitPipe(add, lay(add), 'p4', FILTER, 'p-new')
    const ps = s.topology.pipes
    expect(ps.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p4', 'p-new', 'p5'])
    expect(ps[3]).toEqual({ id: 'p4', from: 'v1:out', to: `${FILTER.id}:in`, medium: 'air' })
    expect(ps[4]).toEqual({ id: 'p-new', from: `${FILTER.id}:out`, to: 'hdr:a', medium: 'air' })
    expect(lay(s).links).toEqual([['c1', 'v1'], ['c2', 'v1'], ['c3', 'v1'], ['v1', FILTER.id], [FILTER.id, 'hdr'], ['hdr', 'ws']])
    const back = deleteElement(s, FILTER.id)
    expect(back.topology.pipes).toEqual(takeover(emptyOverlay(), lay()).topology.pipes)
    // 储气罐这种多口的不串：原样
    expect(splitPipe(add, lay(add), 'p4', { id: 'v9', template: 'tank.vertical' }, 'p-x').topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p4', 'p5'])
  })
})

describe('串进竖着的管道不绕圈（走线：上下错开的两台先试 L、再试缝里的 Z；看板现有的图不变见 twin-routes-golden）', () => {
  const A = { x: 100, y: 100, w: 80, h: 40 }
  test('侧口可以竖着进出：对得上直接竖着下去；进口在出口左边就从两台之间的缝里横过去；不给接口表（按类型画）照旧绕行', () => {
    expect(routePts(A, { x: 150, y: 250, w: 40, h: 30 }, 'h', 'header', 'filter', [], { o: [40, 0], i: [-20, 0] })).toEqual([[140, 100], [140, 177.5], [130, 177.5], [130, 250]])
    expect(routePts(A, { x: 180, y: 250, w: 40, h: 30 }, 'h', 'header', 'filter', [], { o: [40, 0], i: [-20, 0] })).toBeTruthy()   // 不重叠：照旧 Z
    expect(routePts(A, { x: 150, y: 250, w: 40, h: 30 }, 'h', 'header', 'filter', [])).toHaveLength(6)   // 没给接口：绕行
    // 左右并排（上下有重叠）、或者缝里有别的设备：绕行
    expect(routePts(A, { x: 90, y: 120, w: 40, h: 30 }, 'h', 'header', 'filter', [], { o: [40, 0], i: [-20, 0] })).toHaveLength(6)
    expect(routePts(A, { x: 150, y: 250, w: 40, h: 30 }, 'h', 'header', 'filter', [{ x: 135, y: 177, w: 60, h: 20 }], { o: [40, 0], i: [-20, 0] })).toHaveLength(6)
  })
  test('拖过滤器到总管 → 车间那根竖段上：放到两半都走得直的位置，串进去以后两根管都不出两端围成的框', () => {
    const devs = [{ id: 'hdr', type: 'header', template: 'header.air', name: '总管' }, { id: 'shop', type: 'workshop', template: 'zone.workshop', name: '车间' }, { id: 'f', template: 'filter.line', type: 'filter', name: '过滤器' }]
    const P = (id, a, b) => ({ id, from: a.join(':'), to: b.join(':'), a, b, medium: 'air', kind: 'pipe' })
    const before = { devices: devs.slice(0, 2), links: [['hdr', 'shop']], topology: { pipes: [P('p1', ['hdr', 'b'], ['shop', 'a'])] }, view2d: { nodes: { hdr: [300, 100], shop: [500, 640] } } }
    const seg = routes2D(before)[0].pts
    expect(seg[1][0]).toBe(seg[2][0])   // 有一段竖的
    const at = insertSpot(before, 'p1', devs[2], [seg[1][0] + 3, 190])
    expect(at[1]).toBeGreaterThan(190)   // 离总管太近：往下挪出缝
    const after = { devices: devs, links: [['hdr', 'f'], ['f', 'shop']], topology: { pipes: [P('p1', ['hdr', 'b'], ['f', 'in']), P('p2', ['f', 'out'], ['shop', 'a'])] }, view2d: { nodes: { ...before.view2d.nodes, f: at } } }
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
