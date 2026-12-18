// 组态孪生图 PR-10a：场景图断言（不建 WebGLRenderer、不渲染，只建 three 对象）+ 状态映射 + 标签 / 侧边栏状态图标。
// 模型库建材质要画 canvas 贴图，happy-dom 的 getContext('2d') 是 null：先装一个什么都不画的 2D 桩
import { test, expect, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { mount } from '@vue/test-utils'
import * as THREE from 'three'

HTMLCanvasElement.prototype.getContext = function () {
  return new Proxy({}, { get: (t, k) => (k in t ? t[k] : () => ({ addColorStop() {}, width: 0 })), set: (t, k, v) => ((t[k] = v), true) })
}
vi.mock('@/api/client.js', async (orig) => ({ ...(await orig()), getSeries: async () => ({ series: [] }), getHistory: async () => ({ points: [] }) }))
const { createLibrary, pipeOD } = await import('@/twin/library/models.js')
const { buildScene, libStatusOf, derivedView } = await import('@/twin/scene.js')
const { nodes2dOf } = await import('@/twin/place3d.js')
const { fromLegacy } = await import('@/twin/legacy3d.js')
const { layout2D } = await import('@/twin/state.js')
const { stateIconSvg } = await import('@/components/twin/stateIconSvg.js')
const StateIcon = (await import('@/components/twin/StateIcon.vue')).default
const TwinSidebar = (await import('@/components/twin/TwinSidebar.vue')).default

const read = (p) => JSON.parse(readFileSync(p, 'utf8'))
const DATA = '../docs/platform-plan/组态孪生图-3D效果图/src/data/'
const SITES = {
  'auto-air': () => read(DATA + 'auto-air.json').layout,
  'st-demo-01': () => read('../config/twin/st-demo-01.json'),
  'st-demo-02': () => read('../config/twin/st-demo-02.json'),
  'st-demo-03': () => read('../config/twin/st-demo-03.json'),
  'demo-b': () => read('../tests/fixtures/twin_demo_site.json'),
  'auto-chiller': () => read('tests/fixtures/twin-auto-chiller.json').layout,
  'st-chiller-01': () => read('tests/fixtures/twin-chiller-01.json').layout,
  'st-lab-01': () => read('tests/fixtures/twin-lab-01.json').layout,
}
// 和 Twin3D.vue 同一条路：旧格式先转，2D 坐标取原布局
function build(name) {
  const L0 = SITES[name](), L = L0.scene ? L0 : fromLegacy(L0)
  return { L, P: buildScene(L, createLibrary({ theme: 'light' }), { nodes2d: nodes2dOf(L0, layout2D) }) }
}
const pipesOf = (L) => (L.topology?.pipes || []).filter((p) => p.kind !== 'internal' && p.kind !== 'direct')
// 画出来的管道路径（mm，世界坐标）：所有 links 里的管道对象
const paths = (P) => P.links.flatMap((l) => l.objs).map((o) => ({ path: o.userData.lib.params.path, od: pipeOD(o.userData.lib.params.dn), id: o.getObjectByProperty('isMesh', true).userData.pipe }))

test.each(['auto-air', 'st-demo-01', 'st-demo-02', 'st-demo-03', 'demo-b', 'auto-chiller'])('从 2D 推的站 %s：每台有模型的设备都在场景里、没有「没有摆放信息」，每根管道都画出来，场景提示 0 条', (name) => {
  const { L, P } = build(name)
  expect(P.issues).toEqual([])
  for (const d of L.devices) if (d.model3d) expect(P.devices.has(d.id), d.id).toBe(true)
  expect(P.links.reduce((n, l) => n + l.objs.length, 0)).toBe(pipesOf(L).length)
})

test('自动图空压站：3 台空压机各一根支路接到储气罐 in1…in3；设备按 2D 行列摆开（不是一条线）', () => {
  const { L, P } = build('auto-air')
  const tank = P.devices.get('v1').model
  expect(Object.keys(tank.ports).filter((k) => /^in\d$/.test(k)).sort()).toEqual(['in1', 'in2', 'in3'])
  expect(tank.ports.in).toBeUndefined()
  expect(pipesOf(L).filter((p) => p.pb[0] === 'v1').map((p) => p.pb[1]).sort()).toEqual(['in1', 'in2', 'in3'])
  const c = ['c1', 'c2', 'c3'].map((id) => P.devices.get(id).holder.position)
  expect(new Set(c.map((v) => v.x.toFixed(3))).size).toBe(1)        // 2D 里一列 → 3D 一列
  expect(c[0].z).toBeLessThan(c[1].z); expect(c[1].z).toBeLessThan(c[2].z)
  const { P: Q } = build('auto-chiller')
  const pos = [...Q.devices.values()].map((x) => x.holder.position)
  expect(new Set(pos.map((v) => v.z.toFixed(1))).size).toBeGreaterThan(1)
  expect(new Set(pos.map((v) => v.x.toFixed(1))).size).toBeGreaterThan(1)
})

test('旧格式转换以转换前为准：每台设备都在场景里（表里没有的类型、generic.card 画成机柜），每条连接要么画出来、要么有场景提示', () => {
  const L0 = read('../config/twin/st-demo-01.json')
  L0.devices.push({ id: 'vt', type: 'vent', name: '排风' }, { id: 'ch', type: 'chiller', name: '冷机', size: [2, 1, 1.8] }, { id: 'gc', type: 'sensor', template: 'generic.card', name: '卡片' })
  L0.links.push(['hdr', 'vt'], ['gc', 'ch'])
  const L = fromLegacy(L0)
  const P = buildScene(L, createLibrary({ theme: 'light' }), { nodes2d: nodes2dOf(L0, layout2D) })
  for (const d of L0.devices) expect(P.devices.has(d.id), d.id).toBe(true)
  for (const id of ['vt', 'ch', 'gc']) expect(L.devices.find((d) => d.id === id).model3d.type).toBe('controlCabinet')
  const drawn = new Set(P.links.map((l) => l.key))
  L0.links.forEach(([a, b], i) => expect(drawn.has(`${a}>${b}`) || P.issues.some((t) => t.includes(`l${i + 1}`)), `${a}>${b}`).toBe(true))
  expect(P.issues.length).toBe(2)   // 连到机柜兜底件的两条，各一条提示（不悄悄消失）
})

test('旧格式和自动图的场地：落地设备四周留 1 m（面积 ≤ 落地设备占地 2 倍且盖住全部落地设备），只接阴影不画灰板；默认视角按落地设备判断', () => {
  for (const name of ['st-demo-01', 'st-demo-02', 'st-demo-03', 'auto-air']) {
    const { P } = build(name)
    P.root.updateMatrixWorld(true)
    const floor = P.root.getObjectByName('floor')
    expect(floor.material.type, name).toBe('ShadowMaterial')
    expect(P.root.children.some((o) => o.type === 'GridHelper'), name).toBe(false)
    const fb = new THREE.Box3().setFromObject(floor)
    const foot = new THREE.Box3()
    for (const x of P.devices.values()) if (!x.host && x.model.userData.lib.mount === 'floor') foot.union(x.box)
    for (const x of P.devices.values()) if (!x.host && x.model.userData.lib.mount === 'floor') {
      expect(x.box.min.x, `${name}/${x.d.id}`).toBeGreaterThanOrEqual(fb.min.x - 1e-6); expect(x.box.max.x).toBeLessThanOrEqual(fb.max.x + 1e-6)
      expect(x.box.min.z, `${name}/${x.d.id}`).toBeGreaterThanOrEqual(fb.min.z - 1e-6); expect(x.box.max.z).toBeLessThanOrEqual(fb.max.z + 1e-6)
    }
    const area = (b) => (b.max.x - b.min.x) * (b.max.z - b.min.z)
    expect(area(fb) / area(foot), name).toBeLessThanOrEqual(2)
    if (name.startsWith('st-demo')) expect(derivedView(P), name).toBe('wide')
  }
})

test('旧格式还原旧套件的地面分区和车间：「空压机区 / 后处理区」两块、车间墙在车间管尾', () => {
  const { L, P } = build('st-demo-01')
  expect(L.scene.zones.map((z) => z.name)).toEqual(['空压机区', '后处理区'])
  expect(P.zones.map((z) => z.label)).toEqual(['空压机区', '后处理区'])   // 地块怎么画跟主题走（stage3d.js），这里只出范围
  const ws = P.devices.get('ws'), wall = P.root.children.find((o) => o.isMesh && o.userData.id === 'ws')
  expect(wall).toBeTruthy()
  expect(ws.box.containsPoint(wall.position)).toBe(true)
})

test('小场景（实验台尺度，占地 ≤ 5 m）的硬管不套最小管径', () => {
  const L = read('tests/fixtures/twin-lab-01.json').layout
  const ids = new Set(L.devices.map((d) => d.id))
  const hard = L.topology.pipes.find((p) => p.kind === 'hose' && ids.has(p.pa[0]) && ids.has(p.pb[0]))
  hard.kind = 'pipe'; hard.dn = 8
  const P = buildScene(L, createLibrary({ theme: 'light' }))
  const o = P.links.flatMap((l) => l.objs).find((x) => x.getObjectByProperty('isMesh', true).userData.pipe === hard.id)
  expect(o.userData.lib.params.dn).toBe(8)
})

test('旧格式 st-demo-01 走模型库：过滤器串在管上（在上下游之间、和上游出口同高），总管抬到上游接口高度', () => {
  const { P } = build('st-demo-01')
  const X = (id) => P.devices.get(id).holder.position
  expect(X('f1').x).toBeGreaterThan(X('v1').x); expect(X('f1').x).toBeLessThan(X('d1').x)
  expect(X('f1').y).toBeGreaterThan(0.5)
  expect(X('hdr').y).toBeGreaterThan(0.5)
})

test.each(['auto-air', 'st-demo-01', 'st-chiller-01'])('%s：管道水平段不穿设备本体，也不和别的管共线重叠；站房尺度的管不细于场景高度 2.5%%', (name) => {
  const { P, L } = build(name)
  const bodies = [...P.devices.values()].filter((x) => !x.host && x.box && !x.box.isEmpty())
  const via = new Set(Object.entries(L.scene?.pipes || {}).filter(([, r]) => r.via || r.straight).map(([id]) => id))
  const runs = []
  const pipes = new Map(pipesOf(L).map((p) => [p.id, p]))
  for (const { path, od, id } of paths(P)) {
    const p = pipes.get(id), ends = new Set([p.pa[0], p.pb[0]])
    if (p.kind !== 'nipple') expect(od, id).toBeGreaterThanOrEqual(P.size.y * 25 - 0.5)
    if (via.has(id) || path.length < 4) continue   // 手写 via 的走线照配置，不改
    // 两端引出点之间的段（掐掉头尾各一段：接口 → 引出点）
    for (let i = 1; i < path.length - 2; i++) {
      const a = new THREE.Vector3(...path[i]).multiplyScalar(0.001), b = new THREE.Vector3(...path[i + 1]).multiplyScalar(0.001)
      if (Math.abs(a.y - b.y) > 1e-4 || a.distanceTo(b) < 0.02) continue
      for (let k = 1; k < 10; k++) {
        const q = a.clone().lerp(b, k / 10)
        for (const x of bodies) if (!ends.has(x.d.id) && x.box.clone().expandByScalar(-0.01).containsPoint(q)) throw new Error(`${name} 管 ${id} 穿过 ${x.d.id}`)
      }
      const axis = Math.abs(a.x - b.x) > 1e-4 ? 'x' : 'z', c = axis === 'x' ? a.z : a.x
      const lo = Math.min(a[axis], b[axis]), hi = Math.max(a[axis], b[axis]), r = od / 2000
      for (const g of runs) {
        const overlap = g.axis === axis && Math.abs(g.c - c) < (g.r + r) * 0.9 && Math.abs(g.y - a.y) < (g.r + r) * 0.9 && Math.min(g.hi, hi) - Math.max(g.lo, lo) > 0.02
        expect(overlap, `${name}：${g.id} 和 ${id} 共线重叠`).toBe(false)
      }
      runs.push({ axis, c, lo, hi, y: a.y, r, id })
    }
  }
})

test('混合站：一台手写、其余从 2D 推 → 推出来的都在手写设备 +X 外侧、互不重叠，场地放大盖住落地设备', () => {
  const L = SITES['auto-air']()
  L.scene = { ...L.scene, place: { c1: { pos: [0, 0] } }, floor: { center: [0, 0], size: [3000, 3000] } }
  const P = buildScene(L, createLibrary({ theme: 'light' }), { nodes2d: nodes2dOf(L, layout2D) })
  expect(P.issues).toEqual([])
  const c1 = P.devices.get('c1')
  expect(c1.holder.position.toArray()).toEqual([0, 0, 0])
  const xs = [...P.devices.values()].filter((x) => x.d.id !== 'c1')
  for (const x of xs) expect(x.box.min.x, x.d.id).toBeGreaterThan(c1.box.max.x)
  const floor = P.root.children.find((o) => o.isMesh && o.geometry.type === 'PlaneGeometry')
  P.root.updateMatrixWorld(true); floor.geometry.computeBoundingBox()
  const fb = floor.geometry.boundingBox.clone().applyMatrix4(floor.matrixWorld)
  for (const x of P.devices.values()) if (x.model.userData.lib.mount === 'floor') { expect(x.box.max.x).toBeLessThan(fb.max.x); expect(x.box.min.x).toBeGreaterThan(fb.min.x) }
  expect(floor.material.type).toBe('MeshStandardMaterial')   // 有手写场地：照旧画地面
  const all = [...P.devices.values()]
  for (let i = 0; i < all.length; i++) for (let j = i + 1; j < all.length; j++) {
    const a = all[i].box.clone().expandByScalar(-0.01), b = all[j].box.clone().expandByScalar(-0.01)
    // 管段件（总管、车间管）是细长的，只要求它们和落地设备的占地不交
    expect(a.intersectsBox(b), `${all[i].d.id} / ${all[j].d.id}`).toBe(false)
  }
})

test('手写摆位的站（实验台、冷站）：每台设备的世界坐标和合并前（664f5f1）的快照相同（误差 < 1 mm）', () => {
  const snap = read('tests/fixtures/twin-hand-place-664f5f1.json')
  for (const name of ['st-chiller-01', 'st-lab-01']) {
    const { P } = build(name)
    const ids = Object.keys(snap[name])
    expect([...P.devices.keys()].filter((id) => !P.devices.get(id).host).sort()).toEqual(ids.sort())
    for (const id of ids) {
      const x = P.devices.get(id).holder, [px, py, pz, qy, qw] = snap[name][id]
      expect(Math.hypot(x.position.x * 1000 - px, x.position.y * 1000 - py, x.position.z * 1000 - pz), `${name}/${id}`).toBeLessThan(1)
      expect(Math.abs(x.quaternion.y - qy) + Math.abs(x.quaternion.w - qw), `${name}/${id} 转角`).toBeLessThan(2e-3)
    }
  }
})

test('六种状态各自独立：按 devView 映射，状态未知 / 无测点不再并进停机；无测点灯带不亮', () => {
  const pt = { id: 'c', type: 'compressor', has_points: true }, np = { id: 'f', type: 'filter', has_points: false }
  const got = {
    run: libStatusOf(pt, { state: 'LOAD' }), stop: libStatusOf(pt, { state: 'STOP' }), alarm: libStatusOf(pt, { state: 'FAULT' }),
    offline: libStatusOf(pt, { state: 'OFFLINE' }), unknown: libStatusOf(pt, { state: 'UNKNOWN' }), nopoint: libStatusOf(np, undefined),
  }
  expect(got).toEqual({ run: 'run', stop: 'stop', alarm: 'alarm', offline: 'offline', unknown: 'unknown', nopoint: 'nopoint' })
  expect(libStatusOf(pt, undefined)).toBe('unknown')   // 有测点但没有实时数据：判不出
  expect(libStatusOf({ type: 'workshop' }, undefined)).toBe('nopoint')
  const lib = createLibrary({ theme: 'dark' }), m = lib.create('screwCompressor', {})
  const lamp = (s) => (m.setStatus(s), m.lamps[0].material)
  const mats = new Set(Object.keys(got).map(lamp))
  expect(mats.size).toBe(6)
  expect(lamp('nopoint').emissiveIntensity).toBeLessThan(lamp('stop').emissiveIntensity)
  expect(lamp('run').emissiveIntensity).toBeLessThan(0.9)   // 深色主题灯带降了自发光
})

test('3D 标签图标就是 StateIcon 渲染结果；侧边栏无测点设备写「无测点」、用虚线环', () => {
  for (const st of ['run', 'stop', 'alarm', 'offline', 'nopoint', 'unknown']) {
    const icon = mount(StateIcon, { props: { st }, attachTo: document.createElementNS('http://www.w3.org/2000/svg', 'svg') })
    expect(stateIconSvg(st)).toContain(icon.html().replace(/\s*\n\s*/g, ''))
    expect(stateIconSvg(st)).toContain(`st-${st}`)
    icon.unmount()
  }
  const sb = mount(TwinSidebar, { props: { dev: { id: 'f1', tag: 'F-01', name: '过滤器', type: 'filter', has_points: false }, d: undefined } })
  expect(sb.find('.tws-state').text()).toContain('无测点')
  expect(sb.find('.tws-state .tw-ic').classes()).toContain('st-nopoint')
  sb.unmount()
})

test('写坏的区域框：3D 场景不抛错，好的框仍在（#224 Opus 第 1 轮老问题）', () => {
  const scene = (areas) => { const L = SITES['st-chiller-01'](); L.view2d = { ...L.view2d, areas }; return buildScene(L, createLibrary({ theme: 'light' }), { nodes2d: nodes2dOf(L, layout2D) }).zones }
  const good = { rect: [-1e4, -1e4, 1e5, 1e5], label: '机房' }, one = scene([good]).length
  expect(scene([good]).map((z) => z.label)).toContain('机房')
  const z = scene([null, { rect: 5 }, 5, good, { ...good, label: { toString: 0, valueOf: 0 } }]); expect(z.length).toBe(one + 1); expect(z.every((x) => typeof x.label === 'string')).toBe(true)
  expect(() => scene(5)).not.toThrow()
})

test('分集水器没写接管：接了哪几个口就出哪几根（多了筒体加长，法兰不叠），每根管都画得出来；写了的照写的', () => {
  const P = (n) => ({ id: `p${n}`, kind: 'pipe', medium: 'chw_s', dn: 200, pa: [`a${n}`, 'out'], pb: ['sh', `in${n}`], a: [`a${n}`, 'out'], b: ['sh', `in${n}`] })
  const L = (k, params) => ({ devices: [{ id: 'sh', type: 'water_header', name: '分水器', model3d: { type: 'waterHeader', params: { length: 3000, diameter: 600, legHeight: 700, dn: 200, ...params } } },
    ...Array.from({ length: k }, (_, i) => ({ id: `a${i + 1}`, type: 'zone', name: `末端 ${i + 1}`, model3d: { type: 'airHandler', params: {} } }))],
  topology: { pipes: [...Array.from({ length: k }, (_, i) => P(i + 1)), { ...P(1), id: 'o', pa: ['sh', 'out4'], pb: ['a1', 'in'], a: ['sh', 'out4'], b: ['a1', 'in'] }] },
  scene: { place: { sh: { pos: [0, 0] }, ...Object.fromEntries(Array.from({ length: k }, (_, i) => [`a${i + 1}`, { pos: [i * 5000 - 8000, 6000] }])) } } })
  const mk = (l) => buildScene(l, createLibrary({ theme: 'light' }), {}), sh = (p) => p.devices.get('sh').model
  const four = mk(L(4)); expect(Object.keys(sh(four).ports)).toEqual(['in1', 'in2', 'in3', 'in4', 'out4']); expect(four.issues).toEqual([])
  expect(new Set(paths(four).map((x) => x.id)).size).toBe(5)
  const xs = Object.values(sh(four).ports).map((p) => p.pos.x).sort((a, b) => a - b); xs.slice(1).forEach((x, i) => expect(x - xs[i]).toBeGreaterThan(0.34))   // DN200 法兰外径 340
  expect(Object.keys(sh(mk(L(1))).ports)).toEqual(['in1', 'out4'])
  // 9 个口全接：筒体不加长的话间距只有 267 mm，法兰会叠
  const gap = (m) => { const x = Object.values(m.ports).map((p) => p.pos.x).sort((a, b) => a - b); return Math.min(...x.slice(1).map((v, i) => v - x[i])) }
  const full = L(4), W = ['in1', 'in2', 'in3', 'in4', 'out1', 'out2', 'out3', 'out4', 'bp']; full.topology.pipes = W.map((p, i) => ({ ...P(1), id: `w${i}`, pa: [`a${(i % 4) + 1}`, 'out'], pb: ['sh', p] }))
  const nine = sh(mk(full)); expect(Object.keys(nine.ports)).toEqual(W); expect(gap(nine)).toBeGreaterThan(0.34)
  const none = L(1); none.topology.pipes = []; expect(Object.keys(sh(mk(none)).ports)).toEqual([])   // 一根没接：不画没有的接管
  // 写死了接管的：照写的、筒体不变；后来又接了没写的口，加在后面
  const fix = { nozzles: ['bp', 'in1', 'out4'] }, kept = sh(mk(L(1, fix))); expect(Object.keys(kept.ports)).toEqual(['bp', 'in1', 'out4']); expect(gap(kept)).toBeCloseTo((3 - 0.6) / 3, 3)
  expect(Object.keys(sh(mk(L(2, fix))).ports)).toEqual(['bp', 'in1', 'out4', 'in2'])
})

test('现有的图只有 st-chiller-01 有分集水器，接管和筒体长度照文件写的，一点不变', () => {
  for (const [name, f] of Object.entries(SITES)) {
    const L = f(), hs = (L.devices || []).filter((d) => d.type === 'water_header'); if (name !== 'st-chiller-01') { expect(hs, name).toEqual([]); continue }
    const P = buildScene(L, createLibrary({ theme: 'light' }), { nodes2d: nodes2dOf(L, layout2D) }); expect(hs).toHaveLength(5)
    for (const d of hs) { const m = P.devices.get(d.id).model, p = d.model3d.params, ref = createLibrary({ theme: 'light' }).create('waterHeader', p); expect(Object.entries(m.ports).map(([k, v]) => [k, v.pos.toArray()]), d.id).toEqual(Object.entries(ref.ports).map(([k, v]) => [k, v.pos.toArray()])) }
  }
})
