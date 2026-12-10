// 组态孪生图 PR-10b：画质分档、静态网格合并（绘制量早期提示）、支架 / 箭头、分区、车间墙、减少动态效果、舞台（地台 / 分区标题避让）、3D 图例。
// 不建 WebGLRenderer：绘制量按「看得见的网格 + 描边线」数（阴影图只在建场景时画一次，平时每帧没有阴影通道），只作早期提示，预算以真机读数为准（PR 正文）
import { test, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { mount } from '@vue/test-utils'
import * as THREE from 'three'

HTMLCanvasElement.prototype.getContext = function () {
  return new Proxy({}, { get: (t, k) => (k in t ? t[k] : k === 'measureText' ? () => ({ width: 200 }) : () => ({ addColorStop() {}, width: 0 })), set: (t, k, v) => ((t[k] = v), true) })
}
const { createLibrary } = await import('@/twin/library/models.js')
const { buildScene } = await import('@/twin/scene.js')
const { nodes2dOf } = await import('@/twin/place3d.js')
const { fromLegacy } = await import('@/twin/legacy3d.js')
const { layout2D, linkFlows } = await import('@/twin/state.js')
const { qualityOf, buildStage } = await import('@/twin/stage3d.js')
const TwinLegend = (await import('@/components/twin/TwinLegend.vue')).default

const read = (p) => JSON.parse(readFileSync(p, 'utf8'))
const SITES = {
  chiller: () => read('tests/fixtures/twin-chiller-01.json').layout,
  'st-demo-01': () => read('../config/twin/st-demo-01.json'),
  'st-demo-02': () => read('../config/twin/st-demo-02.json'),
  'st-demo-03': () => read('../config/twin/st-demo-03.json'),
  'auto-air': () => read('../docs/platform-plan/组态孪生图-3D效果图/src/data/auto-air.json').layout,
}
function build(name, opt = {}) {
  const L0 = SITES[name](), L = L0.scene ? L0 : fromLegacy(L0), lib = createLibrary({ theme: 'light', ...opt })
  return { L, lib, P: buildScene(L, lib, { nodes2d: nodes2dOf(L0, layout2D) }) }
}
const shown = (o) => { for (let p = o; p; p = p.parent) if (!p.visible) return false; return true }
function draws(root) {
  let n = 0, tris = 0
  root.traverse((o) => {
    if (!shown(o) || !(o.isMesh || o.isLine)) return
    n++
    if (o.isMesh) { const g = o.geometry; tris += ((g.index ? g.index.count : g.attributes.position.count) / 3) * (o.isInstancedMesh ? o.count : 1) }
  })
  return { n, tris: Math.round(tris) }
}

test('画质分档：桌面高档；手机低档（像素比 ≤ 1.5、关实时阴影、30 帧、标签 ≤ 8）；没有 WebGL2 / 内存 < 4 GB / 核数 < 6 的手机不给 3D', () => {
  expect(qualityOf({ dpr: 3 })).toEqual({ tier: 'high', pixelRatio: 2, shadows: true, fps: 0, labels: Infinity })
  const low = qualityOf({ phone: true, dpr: 3, memory: 8, cores: 8 })
  expect(low.tier).toBe('low'); expect(low.shadows).toBe(false); expect(low.pixelRatio).toBeLessThanOrEqual(1.5); expect(low.fps).toBe(30); expect(low.labels).toBe(8)
  expect(qualityOf({ phone: true, webgl2: false })).toBeNull()
  expect(qualityOf({ phone: true, memory: 2, cores: 8 })).toBeNull()
  expect(qualityOf({ phone: true, memory: 8, cores: 4 })).toBeNull()
  expect(qualityOf({ phone: true }).tier).toBe('low')           // 浏览器不报内存 / 核数（iOS Safari）：不算不够
  expect(qualityOf({ memory: 2, cores: 2, webgl2: false }).tier).toBe('high')   // 桌面不按这三条拦（照旧：有 WebGL 就给）
})

test('静态网格合并：三角面不变；冷站、旧格式空压站的绘制量（网格 + 描边）早期提示 ≤ 400（不合并时冷站 800+）', () => {
  for (const name of Object.keys(SITES)) {
    const a = draws(build(name).P.root), b = draws(build(name, { merge: false }).P.root)
    expect(a.tris, name).toBeGreaterThan(b.tris * 0.98)
    expect(a.tris, name).toBeLessThan(b.tris * 1.02 + 2000)   // 多出来的只有支架 / 箭头
    expect(a.n, `${name}：${a.n}（合并前 ${b.n}）`).toBeLessThanOrEqual(400)
    if (name === 'chiller') expect(b.n).toBeGreaterThan(800)
  }
})

test('合并后照旧：每台设备能点中；离线变暗、无灯件告警染色落到合并后的网格上；风扇照转；门照开', () => {
  const { P, lib } = build('chiller')
  for (const [id, x] of P.devices) if (!x.host && x.d.type !== 'workshop') {
    let hit = false
    x.holder.traverse((o) => { if (o.isMesh && o.userData.id && shown(o)) hit = true })
    expect(hit, id).toBe(true)
  }
  const ch = P.devices.get('ch1').model
  const merged = []
  ch.traverse((o) => { if (o.isMesh && o.userData.merged) merged.push(o) })
  expect(merged.length).toBeGreaterThan(0)
  ch.setStatus('offline')
  for (const o of merged) expect(o.material, '离线变暗').not.toBe(o.userData.baseMat)
  ch.setStatus('run')
  for (const o of merged) expect(o.material).toBe(o.userData.baseMat)
  // 冷却塔风扇（转动件不并）：tick 之后有网格的世界矩阵变了
  const ct = P.devices.get('ct1').model
  ct.setStatus('run'); ct.updateMatrixWorld(true)
  const before = []; ct.traverse((o) => { if (o.isMesh) before.push([o, o.matrixWorld.clone()]) })
  lib.tick(0.5); ct.updateMatrixWorld(true)
  expect(before.some(([o, m]) => !o.matrixWorld.equals(m))).toBe(true)
  // 配电柜门（门里的件跟着门一起并，门本身还能开）
  const cab = [...P.devices.values()].find((x) => x.model.userData.lib.type === 'controlCabinet')?.model
  if (cab) { const b0 = cab.userData.lib.bbox.clone(); cab.setDoor(true); expect(cab.userData.lib.bbox.equals(b0)).toBe(false) }
})

test('减少动态效果：lib.motion = false 时流向纹理不滚动', () => {
  const lib = createLibrary({ theme: 'light' })
  const t = lib.flowMat.air.map, y0 = t.offset.y
  lib.motion = false; lib.tick(1)
  expect(t.offset.y).toBe(y0)
  lib.motion = true; lib.tick(1)
  expect(t.offset.y).not.toBe(y0)
})

test('支架：一个实例化网格；门形（两根立柱 + 一根横梁），立柱不落进设备；冷站并排的管共用一榀（横梁比单管长）', () => {
  for (const name of ['chiller', 'st-demo-01']) {
    const { P } = build(name)
    const im = P.root.getObjectByName('supports')
    expect(im?.isInstancedMesh, name).toBe(true)
    expect(im.count % 3, name).toBe(0)
    const posts = im.count / 3 * 2, m = new THREE.Matrix4(), p = new THREE.Vector3(), q = new THREE.Quaternion(), s = new THREE.Vector3()
    const bodies = [...P.devices.values()].filter((x) => !x.host).map((x) => x.box)
    let wide = 0
    for (let i = 0; i < im.count; i++) {
      im.getMatrixAt(i, m); m.decompose(p, q, s)
      if (i < posts) expect(bodies.some((b) => b.containsPoint(new THREE.Vector3(p.x, 0.05, p.z))), `${name} 立柱 ${i}`).toBe(false)
      else if (Math.max(s.x, s.z) > 0.8) wide++
    }
    if (name === 'chiller') expect(wide).toBeGreaterThan(0)
  }
})

test('流向箭头：按通断着色（有流量白，没流量灰）', () => {
  const { L, P } = build('st-demo-01')
  expect(P.arrows.count).toBeGreaterThan(0)
  const off = new Map(), on = new Map(P.links.map((l) => [l.key, true]))
  const c = new THREE.Color()
  P.arrows.set(on); P.arrows.mesh.getColorAt(0, c); expect(c.getHex()).toBe(0xffffff)
  P.arrows.set(off); P.arrows.mesh.getColorAt(0, c); expect(c.getHex()).not.toBe(0xffffff)
  expect(linkFlows(L, {})).toBeTruthy()
})

test('分区：冷站取 2D 的区域框（冷冻机房 / 屋面），旧格式取「空压机区 / 后处理区」', () => {
  expect(build('chiller').P.zones.map((z) => z.label).sort()).toEqual(['冷冻机房', '屋面 / 室外 · 冷却塔'].sort())
  expect(build('st-demo-01').P.zones.map((z) => z.label)).toEqual(['空压机区', '后处理区'])
})

test('车间墙比进车间的管高出 0.6 m（管从墙面穿进去，不从墙顶越过）', () => {
  for (const name of ['st-demo-01', 'st-demo-02', 'st-demo-03', 'auto-air']) {
    const { P } = build(name)
    const ws = [...P.devices.values()].find((x) => x.d.type === 'workshop')
    const wall = P.root.children.find((o) => o.isMesh && o.userData.id === ws.d.id && o.geometry.type === 'BoxGeometry')
    const top = new THREE.Box3().setFromObject(wall).max.y
    ws.holder.updateMatrixWorld(true)
    const pipeY = ws.model.ports.b.pos.clone().applyMatrix4(ws.holder.matrixWorld).y
    expect(top, name).toBeGreaterThanOrEqual(Math.max(2.2, pipeY + 0.6) - 1e-6)
    expect(top, name).toBeGreaterThanOrEqual(pipeY + 0.6 - 1e-6)
  }
})

test('舞台：地台盖住全部设备；分区标题不压在设备脚下、也不躲在高设备后面（st-demo-01「后处理区」和 CP-01）', () => {
  const lights = { hemi: new THREE.HemisphereLight(), sun: new THREE.DirectionalLight(), fill: new THREE.DirectionalLight() }
  for (const theme of ['warm', 'light', 'dark']) for (const name of ['st-demo-01', 'chiller']) {
    const { P, lib } = build(name)
    const st = buildStage({ scene: new THREE.Scene(), renderer: {}, plant: P, theme, lights, lib })
    P.root.updateMatrixWorld(true)
    const plat = new THREE.Box3().setFromObject(P.root.getObjectByName('platform'))
    for (const x of P.devices.values()) if (!x.host && x.model.userData.lib.mount === 'floor') {
      expect(plat.min.x <= x.box.min.x && plat.max.x >= x.box.max.x && plat.min.z <= x.box.min.z && plat.max.z >= x.box.max.z, `${theme} ${name} ${x.d.id}`).toBe(true)
    }
    const labels = P.root.children.filter((o) => o.userData.zone)
    expect(labels.length, name).toBe(P.zones.length)
    for (const l of labels) {
      const b = new THREE.Box3().setFromObject(l)
      for (const x of P.devices.values()) {
        if (x.host || !x.box || x.box.isEmpty()) continue
        const occ = x.box.min.x < b.max.x && x.box.max.x > b.min.x && x.box.min.z - x.box.max.y * 0.8 < b.max.z && x.box.max.z > b.min.z
        expect(occ, `${theme} ${name}「${l.userData.zone}」被 ${x.d.id} 挡住`).toBe(false)
      }
    }
    st.dispose()
  }
})

test('3D 图例：空压站有「机身灯带黄 = 卸载」，冷站（water）没有；2D 图例没有', () => {
  const L = SITES['st-demo-01']()
  const a = mount(TwinLegend, { props: { layout: L, is3d: true } })
  expect(a.find('[data-testid=twl-unload]').text()).toContain('卸载')
  expect(mount(TwinLegend, { props: { layout: L, is3d: true, water: true } }).find('[data-testid=twl-unload]').exists()).toBe(false)
  expect(mount(TwinLegend, { props: { layout: L } }).find('[data-testid=twl-unload]').exists()).toBe(false)
})

// 自审补测：库里每个型号，合并 / 不合并两份，同样开门、开阀、转表针、运行、转几帧，看得见的网格世界包围盒和三角面数一致（合并没吞掉动件、没把矩阵乘两遍）；离线变暗落到合并网格上
test('静态网格合并：库里每个型号在开门 / 开阀 / 表针 / 运行 / 转动之后，和不合并的外形一致；离线变暗照旧', () => {
  const A = createLibrary({ theme: 'light' }), B = createLibrary({ theme: 'light', merge: false })
  const shape = (root) => {
    root.updateMatrixWorld(true)
    const box = new THREE.Box3(), tmp = new THREE.Box3()
    let tris = 0
    root.traverse((o) => {
      if (!o.isMesh || !shown(o)) return
      if (!o.geometry.boundingBox) o.geometry.computeBoundingBox()
      box.union(tmp.copy(o.geometry.boundingBox).applyMatrix4(o.matrixWorld))
      const g = o.geometry; tris += ((g.index ? g.index.count : g.attributes.position.count) / 3) * (o.isInstancedMesh ? o.count : 1)
    })
    return { box, tris: Math.round(tris) }
  }
  let mergedTypes = 0
  for (const type of Object.keys(A.SPECS)) {
    const a = A.create(type, {}), b = B.create(type, {})
    for (const m of [a, b]) { m.setDoor?.(true); m.setValve?.(0.3); m.setReading?.(0.7); m.setStatus('run'); m.userData.tick?.(0.37) }
    const sa = shape(a), sb = shape(b)
    expect(sa.tris, type).toBe(sb.tris)
    for (const k of ['min', 'max']) for (const ax of ['x', 'y', 'z']) expect(sa.box[k][ax], `${type} ${k}.${ax}`).toBeCloseTo(sb.box[k][ax], 2)   // 不合并的一边按几何包围盒变换（旋转件会松一点），差几毫米以内
    const merged = []
    a.traverse((o) => { if (o.isMesh && o.userData.merged) merged.push(o) })
    if (merged.length) mergedTypes++
    a.setStatus('offline')
    for (const o of merged) if (!o.userData.aux) expect(o.material, `${type} 离线变暗落到合并网格`).not.toBe(o.userData.baseMat)
    a.setStatus('run')
  }
  expect(mergedTypes).toBeGreaterThan(10)
})

test('管道跨管合并后：通 / 断只换流光那一段，合并网格的材质不变；手机档（不画描边）冷站绘制量 ≤ 250', () => {
  const { P, lib } = build('chiller')
  const pipes = []
  P.root.traverse((o) => { if (o.userData.pipes) pipes.push([o, o.material]) })
  expect(pipes.length).toBeGreaterThan(0)
  for (const l of P.links) for (const o of l.objs) { o.setStatus('stop'); o.setFlow(false) }
  for (const [o, m] of pipes) expect(o.material).toBe(m)
  for (const l of P.links) for (const o of l.objs) { o.setStatus('run'); o.setFlow(true) }
  for (const [o, m] of pipes) expect(o.material).toBe(m)
  lib.mat.edge.visible = false
  let n = 0
  P.root.traverse((o) => { if (shown(o) && (o.isMesh || o.isLine) && o.material?.visible !== false) n++ })
  expect(n).toBeLessThanOrEqual(250)
})
