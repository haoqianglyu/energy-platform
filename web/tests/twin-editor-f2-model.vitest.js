// 孪生图编辑器 F2：管道的改动层运算（编辑器设计 §4.2、§4.6、§4.8 单元测试）。
// 接口位置表、按接口走线、串进管道放哪（insertSpot）的测试在 twin-ports.vitest.js；
// 合并规则（manual 管道、自动时隐藏一进一出的设备接通）的前后端一致在 twin-editor-model.vitest.js 的共用样例里。
import { describe, test, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { freeze2D } from '../src/twin/state.js'
import { routes2D, templatePorts, portOffset } from '../src/twin/ports.js'
import {
  OVERLAY_SCHEMA, emptyOverlay, applyOverlay, takeover, isManual, currentPipes, canConnect, connectPipe, deletePipe, swapPipe, setPipeMedium,
  giveBackPipes, splitPipe, deleteElement, addElement, hideNode, restoreNode, usedPorts, pipesNow, newPipeId, livePipes, brokenPipes, dropBroken, openOverlay, moveNode, setRoute, followRoutes,
} from '../src/admin/twin-editor/model.js'
import { moveBend, isOrtho } from '../src/admin/twin-editor/bends.js'
import { initHistory, commit, undo } from '../src/admin/twin-editor/history.js'

const read = (p) => JSON.parse(readFileSync(resolve(__dirname, p), 'utf8'))
const FX = read('../../tests/fixtures/twin_editor_cases.json')
const AIR = FX.stations['st-demo-01'], OWN = FX.ports['st-demo-01']
const deepFreeze = (o) => { if (o && typeof o === 'object') { Object.freeze(o); Object.values(o).forEach(deepFreeze) } return o }
// 编译后的布局（前端即时合并的输入）：样例站只留了 id / a / b，补上 from / to / medium（同后端编译后的管道）
const air = () => { const l = structuredClone(AIR); l.topology.pipes = l.topology.pipes.map((p) => ({ ...p, from: p.a.join(':'), to: p.b.join(':'), medium: 'air', kind: 'pipe' })); return l }
const lay = (ov = emptyOverlay()) => applyOverlay(air(), ov, undefined, OWN)
const FILTER = { id: 'm-filt0001', template: 'filter.line', name: '过滤器' }
const SHOP = { id: 'm-shop0001', template: 'zone.workshop', name: '喷涂车间' }
const ctx = { auto: AIR, layout: AIR, freeze: () => freeze2D(AIR) }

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
  test('管道归人管时隐藏本站设备：连着它的管道留在改动层里，图上不画、不占接口；恢复后原样回来（不靠本次打开的记录，重新打开也一样）', () => {
    const m = takeover(emptyOverlay(), lay()), { overlay: o } = hideNode(m, 'hdr')
    expect(o.topology.pipes).toEqual(m.topology.pipes)
    expect(lay(o).topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3'])
    expect(livePipes(o, lay(o)).map((p) => p.id)).toEqual(['p1', 'p2', 'p3'])
    expect(brokenPipes(o, lay(o))).toEqual([])
    expect(restoreNode(o, 'hdr', undefined, AIR, OWN)).toEqual(m)
    // 两台相连的都隐藏，先后恢复：管道都回来
    const two = hideNode(hideNode(m, 'hdr').overlay, 'ws').overlay
    expect(lay(restoreNode(restoreNode(two, 'hdr'), 'ws')).topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p4', 'p5'])
    expect(hideNode(emptyOverlay(), 'hdr').overlay.topology).toBeUndefined()
    // 自动时隐藏一进一出的总管：即时合并把储气罐直接接到车间（同后端 _bridge）
    expect(lay(hideNode(emptyOverlay(), 'hdr').overlay).topology.pipes.at(-1)).toMatchObject({ id: 'p4+p5', a: ['v1', 'out'], b: ['ws', 'a'] })
  })
  test('隐藏期间它那头的口接了别的管：恢复时让着新管，旧管不要了', () => {
    const add = addElement(emptyOverlay(), SHOP, [1200, 300], ctx), o = hideNode(takeover(add, lay(add)), 'hdr').overlay
    const c = connectPipe(o, lay(o), { id: 'q', from: { id: 'v1', port: 'out' }, to: { id: SHOP.id, port: 'a' } }, OWN)
    expect(lay(c).topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'q'])
    expect(restoreNode(c, 'hdr', undefined, AIR, OWN).topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p5', 'q'])
  })
  test('管道自动时隐藏总管，再动管道接管，再恢复总管：替它接通的那根换回原来的两根', () => {
    const h0 = hideNode(emptyOverlay(), 'hdr').overlay, t = setPipeMedium(takeover(h0, lay(h0), AIR), lay(h0), 'p1', 'water')
    expect(lay(t).topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p4+p5'])
    const r = restoreNode(t, 'hdr', undefined, AIR, OWN)
    expect(lay(r).topology.pipes.map((p) => p.id).sort()).toEqual(['p1', 'p2', 'p3', 'p4', 'p5'])
    expect(r.topology.pipes.find((p) => p.id === 'p1').medium).toBe('water')
  })
  test('串进过滤器 → 隐藏总管 → 删过滤器 → 恢复总管：储气罐直接接回总管，没有断头管道占着口', () => {
    const add = addElement(emptyOverlay(), FILTER, [800, 300], ctx), s = splitPipe(add, lay(add), 'p4', FILTER, 'p-new')
    const r = restoreNode(deleteElement(hideNode(s, 'hdr').overlay, FILTER.id), 'hdr', undefined, AIR, OWN)
    expect(r.topology.pipes).toEqual(takeover(emptyOverlay(), lay()).topology.pipes)
  })
  test('断头管道（设备清单里删了一头）：不占接口，能清掉；清掉后别的管道不动', () => {
    const o = takeover(emptyOverlay(), lay())
    o.topology.pipes[4] = { ...o.topology.pipes[4], to: 'gone-1:a' }
    expect(brokenPipes(o, lay(o)).map((p) => p.id)).toEqual(['p5'])
    expect(canConnect(o, lay(o), { id: 'hdr', port: 'b' }, { id: 'ws', port: 'a' })).toEqual({ ok: true })
    const d = dropBroken(o, lay(o))
    expect(d.topology.pipes.map((p) => p.id)).toEqual(['p1', 'p2', 'p3', 'p4']); expect(brokenPipes(d, lay(d))).toEqual([])
  })
  test('手画的图合并后带 pipes_mode（走线按接口）：对调只是流向反过来、路线不绕圈；同一对设备的两根都画', () => {
    const ov = emptyOverlay(), full = (o) => { const l = lay(o); return { ...l, view2d: { ...l.view2d, nodes: freeze2D(AIR) } } }
    expect(lay(ov).topology.pipes_mode).toBeUndefined()
    const t = takeover(ov, lay()), s = swapPipe(ov, lay(), 'p4'), at = (o, id) => routes2D(full(o)).find((r) => r.p.id === id)?.pts
    expect(lay(t).topology.pipes_mode).toBe('manual')
    expect(at(s, 'p4')).toEqual([...at(t, 'p4')].reverse())
    const H = (id) => ({ id, template: 'header.water', type: 'water_header' })
    const L = { devices: [H('a'), H('b')], topology: { pipes_mode: 'manual', pipes: [{ id: '1', a: ['a', 'out1'], b: ['b', 'in1'] }, { id: '2', a: ['a', 'out2'], b: ['b', 'in2'] }] }, view2d: { nodes: { a: [100, 100], b: [500, 100] } } }
    expect(routes2D(L).map((r) => r.p.id)).toEqual(['1', '2'])
    expect(routes2D({ ...L, topology: { pipes: L.topology.pipes } }).map((r) => r.p.id)).toEqual(['1'])
    // 空压站样子的图（按工艺连线画的那种）也一样：两只储气罐之间接两根，两根都在
    const A = { devices: [{ id: 'c', type: 'compressor', template: 'compressor.screw' }, { id: 'v', type: 'tank', template: 'tank.vertical' }, { id: 'w', type: 'tank', template: 'tank.vertical' }], links: [['v', 'w']],
      topology: { pipes_mode: 'manual', pipes: [{ id: '1', a: ['v', 'out'], b: ['w', 'in1'] }, { id: '2', a: ['v', 'in3'], b: ['w', 'in2'] }] }, view2d: { nodes: { c: [0, 100], v: [200, 100], w: [500, 100] } } }
    expect(routes2D(A).map((r) => r.p.id)).toEqual(['1', '2'])
    expect(routes2D({ ...A, topology: { pipes: A.topology.pipes } }).map((r) => r.p.id)).toEqual(['1'])
  })
  test('交还自动：手画时加宽过的接口一起收回，改过的名字留着', () => {
    const add = addElement(emptyOverlay(), SHOP, [1200, 300], ctx)
    const o = connectPipe({ ...add, assets: { ...add.assets, patch: { hdr: { name: '主管' } } } }, lay(add), { id: 'q', from: { id: 'hdr', port: 'b2' }, to: { id: SHOP.id, port: 'a' } }, OWN)
    expect(o.assets.patch.hdr.ports).toEqual(['a', 'b', 'b2'])
    expect(giveBackPipes(o).assets.patch).toEqual({ hdr: { name: '主管' } })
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


describe('恢复隐藏设备时不抢接口（#211 Opus 第 1 轮建议 1）', () => {
  // 两头都在图上的管道，一个接口只能有一根
  const clash = (o) => { const hid = new Set(o.assets?.hide || []), es = (o.topology?.pipes || []).filter((p) => ![p.from, p.to].some((e) => hid.has(e.split(':')[0]))).flatMap((p) => [p.from, p.to]); return es.filter((e, i) => es.indexOf(e) !== i) }
  const back = (o, id) => restoreNode(o, id, undefined, air(), OWN)
  test('两台相连的先后隐藏、倒着恢复：留后画的那根，旧的不要了', () => {
    let o = hideNode({ ...takeover(emptyOverlay(), lay(), air()), assets: { add: [SHOP] } }, 'ws').overlay
    o = connectPipe(o, lay(o), { id: 'p-new', from: { id: 'hdr', port: 'b' }, to: { id: SHOP.id, port: 'a' } }, OWN)
    expect(o.topology.pipes.map((p) => p.id)).toContain('p-new')
    o = back(back(hideNode(o, 'hdr').overlay, 'ws'), 'hdr')
    expect(clash(o)).toEqual([]); expect(o.topology.pipes.map((p) => p.id)).toContain('p-new'); expect(o.topology.pipes.map((p) => p.id)).not.toContain('p5')
    expect(lay(o).topology.pipes.map((p) => p.id)).toContain('p-new'); expect(brokenPipes(o, lay(o))).toEqual([])
  })
  // 清单里少了某台设备时的自动底图
  const less = (...drop) => { const l = air(); l.devices = l.devices.filter((d) => !drop.includes(d.id)); l.links = l.links.filter((e) => !e.some((x) => drop.includes(x))); l.topology.pipes = l.topology.pipes.filter((q) => !drop.includes(q.a[0]) && !drop.includes(q.b[0])); return l }
  const on = (o, A) => applyOverlay(A, o).topology.pipes.map((q) => q.id), join = (o, A, id, from, to) => connectPipe(o, applyOverlay(A, o), { id, from: { id: from[0], port: from[1] }, to: { id: to[0], port: to[1] } }, OWN)
  test('清单变过之后恢复别的设备：没画出来的管道不挤掉正画着的（#221 自审必改 1）', () => {
    let o = takeover(emptyOverlay(), lay(), air()), A = less('c2')
    o = join(deletePipe(o, applyOverlay(A, o), 'p1'), A, 'n', ['c1', 'out'], ['v1', 'in2']); expect(on(o, A)).toContain('n')
    A = less('c1'); o = hideNode(o, 'ws').overlay; expect(on(o, A)).toEqual(['p2', 'p3', 'p4'])
    o = restoreNode(o, 'ws', undefined, A, OWN); expect(on(o, A)).toEqual(['p2', 'p3', 'p4', 'p5'])
    // 隐藏 c1，它的口接给 c2，c2 又从清单没了：恢复 c1 时口其实空着
    o = hideNode(takeover(emptyOverlay(), lay(), air()), 'c1').overlay; o = join(deletePipe(o, lay(o), 'p2'), air(), 'n', ['c2', 'out'], ['v1', 'in1']); expect(on(o, air())).toContain('n')
    A = less('c2'); expect(on(restoreNode(o, 'c1', undefined, A, OWN), A)).toContain('p1')
  })
  test('隐藏之后又从清单删掉的设备：连着它的管道算接不上，能清掉', () => {
    const o = hideNode(takeover(emptyOverlay(), lay(), air()), 'c1').overlay, A = less('c1'), L = applyOverlay(A, o)
    expect(brokenPipes(o, lay(o), air())).toEqual([]); expect(brokenPipes(o, L, A).map((q) => q.id)).toEqual(['p1']); expect(dropBroken(o, L, A).topology.pipes.map((q) => q.id)).toEqual(['p2', 'p3', 'p4', 'p5'])
  })
  test('绕行的管道：存下来的走线两头接在接口上；隐藏再恢复不丢拐点（#221 Opus 第 1 轮建议 1）', () => {
    const A = air(), cx = (o) => ({ auto: A, layout: full(o), freeze: () => freeze2D(A) }), full = (o) => applyOverlay(A, o), XY = (o) => full(o).view2d.nodes
    let o = moveNode(takeover(emptyOverlay(), lay(), A), 'hdr', [60, 600], { auto: A, layout: A, freeze: () => freeze2D(A) })
    const free = routes2D(full(o)).find((r) => r.p.id === 'p4').pts, v = XY(o).v1, out = [v[0] + portOffset(full(o).devices.find((d) => d.id === 'v1'), 'out', { w: 0 })[0], v[1]]
    expect(free[0][0]).toBeGreaterThan(out[0] + 10)   // 自动走线绕行时从外框边上起笔
    o = setRoute(o, 'p4', moveBend(free, 1, [free[1][0] + 20, free[1][1]]), cx(o)); const P = o.views['2d'].pipes.p4
    expect(P[0]).toEqual(out); expect(isOrtho(P)).toBe(true); expect(P[1][0]).toBe(free[1][0] + 20)
    const h = hideNode(o, 'hdr'), b = restoreNode(h.overlay, 'hdr', h.stash, A, OWN), r = followRoutes(b, XY(h.overlay), XY(b), full(b))
    expect(r.lost).toEqual([]); expect(r.overlay.views['2d'].pipes.p4).toEqual(P)
  })
  test('从没挪过设备的站：第一次拖绕行管道的拐点，线头也接到接口上', () => {
    const A = air(), full = (o) => { const l = applyOverlay(A, o); return { ...l, view2d: { ...l.view2d, nodes: l.view2d?.nodes || freeze2D(l) } } }
    let o = takeover(emptyOverlay(), lay(), A); o = connectPipe(o, applyOverlay(A, o), { id: 'n', from: { id: 'hdr', port: 'b2' }, to: { id: 'v1', port: 'in4' } }, OWN); const id = 'p4', f = routes2D(full(o)).find((r) => r.p.id === id)?.pts
    const L = applyOverlay(A, o); expect(L.view2d?.nodes).toBeUndefined()
    const s = setRoute(o, id, moveBend(f, 1, [f[1][0] + 20, f[1][1]]), { auto: A, layout: L, freeze: () => freeze2D(L) }), d = L.devices.find((x) => x.id === 'v1')
    expect(f[0][0]).not.toBe(freeze2D(L).v1[0] + portOffset(d, 'out', { w: 0 })[0]); expect(s.views['2d'].pipes[id][0]).toEqual([freeze2D(L).v1[0] + portOffset(d, 'out', { w: 0 })[0], f[0][1]])
  })
  test('没写 id 的管道：打开时按原位置补编号，少一台设备也不往前串', () => {
    const t = takeover(emptyOverlay(), lay()), bare = { ...t, topology: { ...t.topology, pipes: t.topology.pipes.map(({ id, ...q }) => q) } }
    expect(on(bare, less('c1'))).toEqual(['p2', 'p3', 'p4', 'p5'])
    expect(openOverlay({ mode: 'overlay', draft_rev: 1, content: bare }).overlay).toEqual(t)
    // 没画出来的那根，走线按补过的编号去掉，同后端（#221 Codex 第 1 轮建议）
    expect(Object.keys(applyOverlay(less('c1'), { ...bare, views: { '2d': { pipes: { p1: [[0, 0], [9, 0]], p4: [[5, 0], [6, 0]] } } } }).view2d.pipes)).toEqual(['p4'])
    const q = t.topology.pipes, mix = (pipes) => ({ ...t, topology: { ...t.topology, pipes } }), { id: _, ...p2 } = q[1]
    expect(on(mix([q[0], q[2], p2, q[3], q[4]]), less('c1'))).toEqual(['p3', 'p3_', 'p4', 'p5'])   // 撞了写明的编号：让开（同后端）
    expect(on(mix([{ ...q[0], id: ['q'] }, ...q.slice(1), { ...q[0], id: [] }]), air())).toEqual(['p2', 'p3', 'p4', 'p5'])   // id 是数组：整根不要
  })
  test('随机隐藏、恢复、连、删、清单增减：没有抢接口的，恢复不会挤掉画着的，画不出来的都算得出来', () => {
    let s = 11; const rnd = (n) => { s = (s * 1103515245 + 12345) % 2147483648; return (s >> 8) % n }, IDS = ['c1', 'c2', 'c3', 'v1', 'hdr', 'ws']
    for (let k = 0; k < 400; k++) {
      let o = { ...takeover(emptyOverlay(), lay(), air()), assets: { add: [SHOP, FILTER] } }, A = air()
      for (let j = 0; j < 14; j++) {
        const op = rnd(5), id = IDS[rnd(6)], L = applyOverlay(A, o), hid = (o.assets.hide || []).filter((x) => A.devices.some((d) => d.id === x))
        if (op === 0 && !hid.includes(id) && A.devices.some((d) => d.id === id)) o = hideNode(o, id).overlay
        else if (op === 1 && hid.length) { const was = L.topology.pipes.map((q) => q.id); o = restoreNode(o, hid[rnd(hid.length)], undefined, A, OWN); expect(on(o, A), JSON.stringify(o)).toEqual(expect.arrayContaining(was)) }
        else if (op === 2 && L.topology.pipes.length) o = deletePipe(o, L, L.topology.pipes[rnd(L.topology.pipes.length)].id)
        else if (op === 3) A = less(...IDS.slice(0, 3).filter(() => rnd(3) === 0))
        else { const a = L.devices[rnd(L.devices.length)], z = L.devices[rnd(L.devices.length)], P = templatePorts(a), Q = templatePorts(z), c = { from: { id: a.id, port: P[rnd(P.length)] }, to: { id: z.id, port: Q[rnd(Q.length)] } }
          if (canConnect(o, L, c.from, c.to).ok) o = connectPipe(o, L, { id: `n${k}-${j}`, ...c }, OWN) }
        const M = applyOverlay(A, o), drawn = new Set(M.topology.pipes.map((q) => q.id)), h = new Set((o.assets.hide || []).filter((x) => A.devices.some((d) => d.id === x))), es = M.topology.pipes.flatMap((q) => [q.from, q.to])
        expect(new Set(es).size).toBe(es.length)
        expect(o.topology.pipes.filter((q) => !drawn.has(q.id) && ![q.from, q.to].some((e) => h.has(e.split(':')[0]))).map((q) => q.id)).toEqual(brokenPipes(o, M, A).map((q) => q.id))
      }
    }
  })
})
