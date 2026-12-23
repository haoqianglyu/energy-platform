// 站点配置 schema 2 → 3D 场景（通用模型库 twin/library 拼装）。
//
// 配置（后端 newco/twin_site.py 编译后的 layout）里和 3D 有关的部分：
//   devices[].model3d  { type, params }：库模型类型 + 参数（mm）；null = 一体机的一部分，由宿主（part_of）模型画
//   devices[].part_of / select / status_of / label_mode
//   topology.pipes     端口到端口的管路：internal（机内）/ direct（直接拧上，按端口自动对接）/ nipple（对丝短接）/ hose（软管）/ pipe（硬管，正交走线）
//   scene.place[id]    手工摆放（少量）：
//       { pos: [x, z], y?, rot? }                       落地（mm，rot 绕 Y 的角度）
//       { on, slot: 'levelN', at: [u, v], rot? }       放在层板上（u 沿 X，v 沿 +Z 朝前）
//       { on, slot: 'board' | 'sideL' | …, at: [u, v], standoff? }  挂在竖直安装面（v = 离安装面原点的高度）
//       { on, slot: 'rail' | 'railN', at: [u] }         卡在 DIN 导轨上（u = 离导轨中心）
//       { on, port, as, gap? }                          端口对接（as = 本设备的接口名）
//     没写 place 的设备：先按拓扑里 direct / nipple 的管路自动对接到已摆好的设备；还摆不了的落地排在前面（自动布局）。
//   scene.pipes[id]    软管 / 硬管的走线覆盖（via 中间点 mm）
//   scene.cables[]     线缆走向示意（from / to 设备，via 中间点 mm，kind 决定颜色粗细）
//
// opt.nodes2d（Map id → 2D 中心坐标，见 place3d.js 的 nodes2dOf）：没写 place 的设备按 2D 推落地位置（组态孪生图-3D方案 §3），
//   串在管上的小件放到上下游接口之间；手写的 place 优先。不给就和以前一样（落到场地前沿兜底）。
//
// 返回 plant：{ root, devices: Map(id → x), links: [{ key, objs }], bbox, center, size, issues, dispose() }
//   x = { d, model, holder, lod, box(世界 Box3), anchor(世界 Vector3), host?, meshes? }
import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { pipeOD } from './library/models.js'
import { derivePlace, longSite } from './place3d.js'
import { devView } from './state.js'
import { areasOf } from './marks.js'

const MM = 0.001
const v3 = (a, s = MM) => new THREE.Vector3(a[0] * s, a[1] * s, a[2] * s)
const UP = new THREE.Vector3(0, 1, 0)
const DEG = Math.PI / 180

/** LOD：超过这个距离换成外廓盒子 + 状态灯（m）。按本体对角线的 14 倍，至少 1.2 m（小件在全景里只有几个像素） */
export const lodDistance = (diag) => Math.max(1.2, diag * 14)

const DNS = [15, 20, 25, 32, 40, 50, 65, 80, 100, 125, 150, 200, 250, 300]
const CABLE = {
  power: { r: 3.2, color: 0x24282c }, eth: { r: 2.6, color: 0x3c78c8 }, rs485: { r: 2.6, color: 0x9aa1a8 },
  dc24: { r: 2.2, color: 0xb04a3c }, usb: { r: 2.4, color: 0x1b1e21 }, signal: { r: 2, color: 0x6f7a84 },
}

/** 折线 + 圆角（半径 r m，受相邻段长限制）：线缆贴着立柱 / 背板走直段，拐角有弯曲半径，不像样条那样在长直段过冲 */
export function roundedPath(pts, r = 0.025) {
  const path = new THREE.CurvePath()
  if (pts.length === 2) { path.add(new THREE.LineCurve3(pts[0], pts[1])); return path }
  let cur = pts[0].clone()
  for (let i = 1; i < pts.length - 1; i++) {
    const p = pts[i], a = pts[i - 1], b = pts[i + 1]
    const la = p.distanceTo(a), lb = p.distanceTo(b)
    const rr = Math.min(r, la * 0.45, lb * 0.45)
    const p1 = p.clone().addScaledVector(a.clone().sub(p).normalize(), rr)
    const p2 = p.clone().addScaledVector(b.clone().sub(p).normalize(), rr)
    if (cur.distanceTo(p1) > 1e-5) path.add(new THREE.LineCurve3(cur, p1))
    if (rr > 1e-5) path.add(new THREE.QuadraticBezierCurve3(p1, p.clone(), p2))
    cur = p2
  }
  path.add(new THREE.LineCurve3(cur, pts[pts.length - 1].clone()))
  return path
}

const WATER_PORTS = ['in1', 'in2', 'in3', 'in4', 'out1', 'out2', 'out3', 'out4', 'bp']
export function buildScene(layout, lib, { lod = 'auto', nodes2d = null } = {}) {
  if (lod === 'auto') lod = layout.devices.length > 60   // 小场景（实验台几十件）不换代理盒，小件在全景里也认得出
  const sc = layout.scene || {}
  let place = sc.place || {}
  const root = new THREE.Group()
  root.name = 'site'
  const issues = []
  const own = { geos: [], mats: [] }
  const devices = new Map()
  const byId = new Map(layout.devices.map((d) => [d.id, d]))

  // ---------- 1. 建模型 ----------
  for (const d of layout.devices) {
    if (!d.model3d) continue
    let model
    let params = d.model3d.params || {}
    if (d.model3d.type === 'airTank') {   // 管路接的是 in1…inN（自动图几台空压机各一个进口）→ 罐建出这么多个进口
      const n = Math.max(0, ...(layout.topology?.pipes || []).flatMap((p) => [p.pa, p.pb]).filter((e) => e[0] === d.id && /^in\d+$/.test(e[1])).map((e) => +e[1].slice(2)))
      if (n) params = { ...params, inlets: n }
    }
    if (d.model3d.type === 'waterHeader') {   // 接了哪几个口就出哪几根管，一个没接就没有；写死的接管照写的，后来又接了别的口就加在后面。多了把筒体加长，法兰不挤在一起
      const on = new Set((layout.topology?.pipes || []).flatMap((p) => [p.pa, p.pb]).filter((e) => e[0] === d.id).map((e) => e[1])), own = Array.isArray(params.nozzles) ? params.nozzles : [], more = WATER_PORTS.filter((p) => on.has(p) && !own.includes(p))
      if (more.length || !params.nozzles) params = { ...params, nozzles: [...own, ...more], length: Math.max(params.length || 3000, 600 + (own.length + more.length) * 500) }
    }
    try { model = lib.create(d.model3d.type, params) } catch (e) {
      issues.push(`${d.id}：模型 ${d.model3d.type} 创建失败（${e.message}）`)
      continue
    }
    const holder = new THREE.Group()
    holder.name = d.id
    let lodObj = null
    const size = model.userData.lib.size
    if (lod) {
      lodObj = new THREE.LOD()
      lodObj.addLevel(model, 0)
      lodObj.addLevel(model.makeProxy(), lodDistance(size.length()))
      holder.add(lodObj)
    } else holder.add(model)
    root.add(holder)
    devices.set(d.id, { d, model, holder, lod: lodObj, placed: false })
  }

  // ---------- 2. 摆放 ----------
  const pipes = layout.topology?.pipes || []
  let fl = sc.floor || {}
  if (nodes2d) {
    const sizeOf = (d) => {
      const lb = devices.get(d.id)?.model.userData.lib
      if (!lb) return { w: 0, d: 0, cx: 0, cz: 0 }
      const s = lb.bbox.getSize(new THREE.Vector3()), c = lb.bbox.getCenter(new THREE.Vector3())
      return { w: s.x / MM, d: s.z / MM, cx: c.x / MM, cz: c.z / MM, inline: lb.mount === 'inline', path: lb.mount === 'path' }
    }
    place = { ...derivePlace(layout, nodes2d, sizeOf).place, ...place }
  }
  const derived = Object.values(place).some((p) => p.derived || p.between || p.follow)
  const portWorld = (x, name) => {
    const p = x.model.ports?.[name]
    if (!p) return null
    x.holder.updateMatrixWorld(true)
    const m = x.holder.matrixWorld
    return { pos: p.pos.clone().applyMatrix4(m), dir: p.dir.clone().transformDirection(m) }
  }
  function frontOf(x) { return new THREE.Vector3(0, 0, 1).applyQuaternion(x.holder.quaternion) }
  /** 端口对接：child 的 as 接口贴到 parent 的 port 上（方向相反），gap mm 间隙；绕接口轴把正面转到和 parent 正面一致 */
  function portMount(x, parent, port, as, gap = 0) {
    const P = portWorld(parent, port)
    const c = x.model.ports?.[as]
    if (!P || !c) { issues.push(`${x.d.id}：接口对接失败（${parent.d.id}:${port} → ${as}）`); return false }
    const q = new THREE.Quaternion().setFromUnitVectors(c.dir.clone().normalize(), P.dir.clone().negate())
    const axis = P.dir.clone().normalize()
    const proj = (v) => v.clone().sub(axis.clone().multiplyScalar(v.dot(axis)))
    const f = proj(new THREE.Vector3(0, 0, 1).applyQuaternion(q)), want = proj(frontOf(parent))
    if (f.lengthSq() > 1e-4 && want.lengthSq() > 1e-4) {
      f.normalize(); want.normalize()
      const ang = Math.atan2(f.clone().cross(want).dot(axis), f.dot(want))
      q.premultiply(new THREE.Quaternion().setFromAxisAngle(axis, ang))
    }
    x.holder.quaternion.copy(q)
    x.holder.position.copy(P.pos).addScaledVector(P.dir, gap * MM).sub(c.pos.clone().applyQuaternion(q))
    return true
  }
  function slotMount(x, parent, spec) {
    const s = parent.model.slots?.[spec.slot]
    if (!s) { issues.push(`${x.d.id}：${parent.d.id} 没有挂载点 ${spec.slot}`); return false }
    const at = spec.at || [0, 0]
    const local = new THREE.Matrix4()
    const pos = s.pos.clone()
    const kind = s.kind
    const xm = x.model.userData.lib
    if (kind === 'board') {
      const n = s.normal.clone(), u = UP.clone().cross(n).normalize()
      pos.addScaledVector(u, (at[0] || 0) * MM).addScaledVector(UP, (at[1] || 0) * MM)
      // 卡导轨的件（导轨本身、导轨器件）直接装板上：导轨帽深 7.5 mm；管路件给 standoff
      const off = (spec.standoff ?? (xm.mount === 'din' ? 7.5 : 0)) * MM
      pos.addScaledVector(n, off)
      local.makeBasis(u, UP, n)
    } else if (kind === 'surface') {
      pos.x += (at[0] || 0) * MM; pos.z += (at[1] || 0) * MM
      local.makeRotationY((spec.rot || 0) * DEG)
    } else if (kind === 'din') {
      pos.x += (at[0] || 0) * MM
    }
    local.setPosition(pos)
    parent.holder.updateMatrixWorld(true)
    const world = parent.holder.matrixWorld.clone().multiply(local)
    world.decompose(x.holder.position, x.holder.quaternion, x.holder.scale)
    return true
  }
  /** 串在管上的小件（place3d 推出的 between）：放在上下游接口引出点之间、沿主方向均分，高度取上游；进出口轴对准管线 */
  function lineMount(x, spec) {
    const [ea, eb] = spec.between
    if (!devices.has(ea[0]) || !devices.has(eb[0]) || !resolve(ea[0]) || !resolve(eb[0])) return false
    const PA = portWorld(devices.get(ea[0]), ea[1]), PB = portWorld(devices.get(eb[0]), eb[1])
    const pi = x.model.ports?.[spec.ports[0]], po = x.model.ports?.[spec.ports[1]]
    if (!PA || !PB || !pi || !po) { issues.push(`${x.d.id}：管路上的接口对不上，未能串在管上`); return false }
    const a = PA.pos.clone().addScaledVector(PA.dir, 0.15), b = PB.pos.clone().addScaledVector(PB.dir, 0.15)
    const dx = b.x - a.x, dz = b.z - a.z, alongX = Math.abs(dx) >= Math.abs(dz), t = (spec.i + 1) / (spec.n + 1)
    const at = alongX ? new THREE.Vector3(a.x + dx * t, a.y, a.z) : new THREE.Vector3(a.x, a.y, a.z + dz * t)
    const want = alongX ? (dx < 0 ? Math.PI : 0) : Math.atan2(Math.sign(dz) || 1, 0)
    const v = po.pos.clone().sub(pi.pos)
    x.holder.rotation.set(0, Math.atan2(v.z, v.x) - want, 0)
    x.holder.position.copy(at).sub(pi.pos.clone().add(po.pos).multiplyScalar(0.5).applyEuler(x.holder.rotation))
    return true
  }
  /** 管段件（place3d 推出的 follow）：本件接口对着上游出口、沿出口的水平方向隔 gap 接上；出口朝上（冷干机）时沿 +X */
  function followMount(x, spec) {
    const [uid, uport] = spec.follow
    if (!devices.has(uid) || !resolve(uid)) return false
    const P = portWorld(devices.get(uid), uport), c = x.model.ports?.[spec.port]
    if (!P || !c) { issues.push(`${x.d.id}：接不到上游 ${uid}:${uport}`); return false }
    const d = new THREE.Vector3(P.dir.x, 0, P.dir.z)
    if (d.lengthSq() < 0.04) d.set(1, 0, 0)
    d.normalize()
    x.holder.rotation.set(0, Math.atan2(c.dir.z, c.dir.x) - Math.atan2(-d.z, -d.x), 0)
    const at = P.pos.clone().addScaledVector(d, 0.3 + spec.gap * MM).setY(P.pos.y + Math.max(0, P.dir.y) * 0.15)
    x.holder.position.copy(at).sub(c.pos.clone().applyEuler(x.holder.rotation))
    return true
  }
  /** 推出来的管段件（自动图的总管、车间管，模型原点在管轴上）：摆的时候就抬到上游接口高度、同一行的再对齐 z，管是直的；
   *  在解析时做（不是摆完再挪），挂在它上面 / 串在它和别的设备之间的件随后按新位置解析 */
  function alignToUpstream(x) {
    const p = pipes.find((q) => q.pb[0] === x.d.id && q.kind !== 'internal' && q.kind !== 'direct' && devices.has(q.pa[0]) && !resolving.has(q.pa[0]))
    if (!p || !resolve(p.pa[0])) return
    const a = portWorld(devices.get(p.pa[0]), p.pa[1]), b = portWorld(x, p.pb[1])
    if (!a || !b) return
    x.holder.position.y += a.pos.y - b.pos.y
    if (Math.abs(a.pos.z - b.pos.z) < 0.9) x.holder.position.z += a.pos.z - b.pos.z
  }
  const resolving = new Set()
  function resolve(id) {
    const x = devices.get(id)
    if (!x || x.placed) return !!x
    if (resolving.has(id)) { issues.push(`${id}：挂载关系成环`); return false }
    resolving.add(id)
    const spec = place[id]
    let ok = false
    if (spec?.pos) {
      x.holder.position.set(spec.pos[0] * MM, (spec.y || 0) * MM, spec.pos[1] * MM)
      x.holder.rotation.set(0, (spec.rot || 0) * DEG, 0)
      if (spec.derived && x.model.userData.lib.mount === 'path') alignToUpstream(x)
      ok = true
    } else if (spec?.between) {
      ok = lineMount(x, spec)
    } else if (spec?.follow) {
      ok = followMount(x, spec)
    } else if (spec?.on) {
      const parent = devices.get(spec.on)
      if (parent && resolve(spec.on)) ok = spec.port ? portMount(x, parent, spec.port, spec.as, spec.gap || 0) : slotMount(x, parent, spec)
      else issues.push(`${id}：挂载目标 ${spec.on} 不存在或摆不了`)
    } else {
      // 自动：拓扑里直接拧上 / 对丝连着一个能摆的设备 → 端口对接
      for (const p of pipes) {
        if (p.kind !== 'direct' && p.kind !== 'nipple') continue
        const [me, other] = p.pa[0] === id ? [p.pa, p.pb] : p.pb[0] === id ? [p.pb, p.pa] : [null, null]
        if (!me || !devices.has(other[0]) || resolving.has(other[0])) continue
        if (!resolve(other[0])) continue
        ok = portMount(x, devices.get(other[0]), other[1], me[1], p.kind === 'nipple' ? p.length_mm || 20 : 0)
        if (ok) break
      }
    }
    resolving.delete(id)
    x.placed = ok
    return ok
  }
  for (const id of devices.keys()) resolve(id)
  // 第 2 路起的出口：总管的模型只有一个出口，接不上去。挨着已经接上的那个车间并排放，不扔到场地前沿（那里挨着干燥机，标签看着像别人的读数）
  // 支路上串着过滤器、流量计这类小件的，往上跳过它们找到总管
  const upOf = (id, seen = new Set()) => pipes.filter((p) => p.pb?.[0] === id && !seen.has(p.pa[0])).flatMap((p) => { const u = p.pa[0]; seen.add(u); return devices.get(u)?.model.userData.lib.mount === 'inline' ? upOf(u, seen) : [u] }), LANE = 1.1
  for (const x of devices.values()) {
    if (x.placed || x.d.type !== 'workshop') continue
    const ups = upOf(x.d.id), sib = [...devices.values()].find((y) => y.placed && !y.beside && y.d.type === 'workshop' && upOf(y.d.id).some((u) => ups.includes(u)))
    if (!sib) continue
    const n = [...devices.values()].filter((y) => y.beside === sib.d.id).length, side = -(n + 1) * LANE   // 按出口先后往里排
    sib.holder.updateMatrixWorld(true)
    x.holder.rotation.copy(sib.holder.rotation)
    x.holder.position.copy(sib.holder.position).add(new THREE.Vector3(0, 0, side).applyEuler(sib.holder.rotation))
    x.beside = sib.d.id; x.placed = true
  }
  if ([...devices.values()].some((x) => x.beside)) for (const x of devices.values()) {   // 挂在这些车间上的件跟过去；串在支路上的小件贴着车间进口（总管的模型没有第 2 个出口，两头对不上）
    if (x.placed) continue
    const sp = place[x.d.id], dn = sp?.between && devices.get(sp.between[1][0])
    if (dn?.beside) x.placed = portMount(x, dn, sp.between[1][1], sp.ports[1], 200 + (sp.n - 1 - sp.i) * 500)
    else resolve(x.d.id)
  }
  // 还没位置的：一次落地一台（没写 on 的根设备）排在场地前沿，再重新解析挂在它上面 / 和它对接的件（自动布局兜底）
  let ax = 0
  for (;;) {
    const pending = [...devices.values()].filter((x) => !x.placed)
    if (!pending.length) break
    const x = pending.find((y) => !place[y.d.id]?.on) || pending[0]
    const s = x.model.userData.lib.size
    x.holder.position.set(((fl.center?.[0] || 0) - (fl.size?.[0] || 3000) / 2) * MM + 0.3 + ax + s.x / 2, 0, ((fl.center?.[1] || 0) + (fl.size?.[1] || 2000) / 2) * MM - 0.4)
    x.holder.rotation.set(0, 0, 0)
    ax += s.x + 0.25
    x.placed = true
    issues.push(`${x.d.id}：没有摆放信息，已自动放在场地前沿`)
    for (const y of pending) if (y !== x && !place[y.d.id]?.pos) resolve(y.d.id)
  }
  root.updateMatrixWorld(true)

  // ---------- 3. 拾取 id / 包围盒 / 标签锚点 ----------
  for (const x of devices.values()) {
    const pickId = x.d.select && byId.has(x.d.select) ? x.d.select : x.d.id
    x.holder.traverse((o) => { if (o.isMesh) { o.userData.id = pickId; o.userData.part = x.d.id } })
    const lb = x.model.userData.lib
    // 显示包围盒（取景 / 高亮）= 本体 + 打开的门（左铰链开约 112°，门扇伸到前左方）；不含电源线等附件，免得全景取景被拉远
    const bb = lb.bodyBox.clone()
    if (x.model.getDoor?.()) {
      const W = bb.max.x - bb.min.x
      bb.expandByPoint(new THREE.Vector3(bb.min.x - 0.37 * W, bb.min.y, bb.max.z + 0.93 * W))
    }
    x.box = bb.applyMatrix4(x.holder.matrixWorld)
    x.anchor = (x.model.anchors.label || x.box.getCenter(new THREE.Vector3()).setY(x.box.max.y)).clone().applyMatrix4(x.holder.matrixWorld)
    if (x.d.type === 'header' && x.model.ports?.a && [...devices.values()].some((y) => y.beside)) x.anchor.lerp(portWorld(x, 'a').pos, 0.7)   // 出口并排放时，总管的标签靠进气那头，不夹在几个车间标签中间
  }
  // 车间（旧格式 / 自动图里是一段管）：管尾加一块半透明的「车间」墙，同旧套件和 2D 的车间图块，只是个终点
  for (const x of devices.values()) {
    const b = x.d.type === 'workshop' && x.model.userData.lib.mount === 'path' && x.model.ports?.b && portWorld(x, 'b')
    if (!b) continue
    const H = Math.max(2.2, b.pos.y + 0.6)                         // 比管高出 0.6 m：管子从墙面穿进去，不从墙顶上越过
    const g = new THREE.BoxGeometry(0.4, H, 2.2)
    own.geos.push(g)
    const wall = new THREE.Mesh(g, lib.mat.glass)
    wall.position.copy(b.pos).addScaledVector(b.dir, -0.25).setY(H / 2)   // 管尾穿进墙里（管子进车间），墙离总管近一点，全景不用为它缩小整站
    wall.rotation.y = Math.atan2(-b.dir.z, b.dir.x)
    wall.userData.id = wall.userData.part = x.d.id
    root.add(wall)
    wall.updateMatrixWorld(true)
    x.anchor = wall.position.clone().setY(H + 0.1)
    x.box.union(new THREE.Box3().setFromObject(wall))
    x.wall = new THREE.Box3().setFromCenterAndSize(x.anchor, new THREE.Vector3(0.6, 0.3, 0.6))   // 全景要把「用气车间」标签框进来（Twin3D homeBoxes）
    x.wallBox = new THREE.Box3().setFromObject(wall)                // 整块墙（Twin3D 选全景方向时要求它整块在画内）
  }
  // 一体机里的件（自带储气罐）：宿主模型里 userData.part = 槽名 的网格归它
  for (const d of layout.devices) {
    if (d.model3d || !d.part_of) continue
    const host = devices.get(d.part_of)
    if (!host) continue
    const slot = d.slot || d.type
    const meshes = [], box = new THREE.Box3()
    host.model.traverse((o) => {
      let p = o, hit = false
      while (p && p !== host.model) { if (p.userData.part === slot) { hit = true; break } p = p.parent }
      if (hit && o.isMesh) { o.userData.id = d.id; o.userData.part = d.id; meshes.push(o); box.expandByObject(o) }
    })
    if (!meshes.length) { issues.push(`${d.id}：宿主 ${d.part_of} 的模型里没有 ${slot} 部分`); continue }
    const a = host.model.anchors[slot]
    devices.set(d.id, {
      d, model: host.model, holder: host.holder, host: d.part_of, meshes, placed: true, box,
      anchor: a ? a.clone().applyMatrix4(host.holder.matrixWorld) : box.getCenter(new THREE.Vector3()),
    })
  }

  // ---------- 4. 管路 ----------
  const links = new Map()
  const addLink = (a, b, obj) => { const k = `${a}>${b}`; if (!links.has(k)) links.set(k, { key: k, objs: [] }); links.get(k).objs.push(obj) }
  const route = sc.pipes || {}
  const dbox = new THREE.Box3(), bodies = []
  for (const x of devices.values()) if (!x.host && x.box && !x.box.isEmpty()) { dbox.union(x.box); bodies.push(x.box) }
  const dsize = dbox.isEmpty() ? new THREE.Vector3() : dbox.getSize(new THREE.Vector3())
  // 站房尺度（占地 > 5 m，空压站、冷站）：最小可见管径 = 场景高度 2.5%，水平段不穿设备、共线重叠的错开。
  // 实验台（货架上几十件小件，管子 DN8）不套用：最小管径会把气管画成水管，包围盒避让会被货架本身挡住
  const site = Math.max(dsize.x, dsize.z) > 5
  const minOd = site ? dsize.y * 0.025 / MM : 0
  const drawn = [], out = {}   // drawn：画出来的硬管（支架、箭头用）；out.arrows：流向箭头（applyLive 按通断着色）
  const runs = []   // 已画的水平段：{ axis, c（另一水平坐标）, lo, hi, y, r }
  const segsOf = (a1, b1, xz) => (xz
    ? [{ axis: 'x', c: a1.z, lo: Math.min(a1.x, b1.x), hi: Math.max(a1.x, b1.x) }, { axis: 'z', c: b1.x, lo: Math.min(a1.z, b1.z), hi: Math.max(a1.z, b1.z) }]
    : [{ axis: 'z', c: a1.x, lo: Math.min(a1.z, b1.z), hi: Math.max(a1.z, b1.z) }, { axis: 'x', c: b1.z, lo: Math.min(a1.x, b1.x), hi: Math.max(a1.x, b1.x) }]
  ).filter((g) => g.hi - g.lo > 0.01)
  /** 水平段标高：落进设备包围盒就抬到盒顶 + 300 mm；和已画的水平段共线重叠就抬 2 × 半径 + 80 mm（不做通用避障） */
  function clearRun(H, rad, a1, b1, xz) {
    const segs = segsOf(a1, b1, xz)
    const own = bodies.filter((b) => b.clone().expandByScalar(rad).containsPoint(a1) || b.clone().expandByScalar(rad).containsPoint(b1))
    for (let k = 0; k < 8; k++) {
      let up = H
      for (const g of segs) {
        const [ax, cx] = g.axis === 'x' ? ['x', 'z'] : ['z', 'x']
        for (const b of bodies) {
          if (own.includes(b) || H < b.min.y - rad || H > b.max.y + rad || g.c < b.min[cx] - rad || g.c > b.max[cx] + rad || g.hi < b.min[ax] || g.lo > b.max[ax]) continue
          up = Math.max(up, b.max.y + 0.3 + rad)
        }
        for (const q of runs) if (q.axis === g.axis && Math.abs(q.c - g.c) < q.r + rad && Math.abs(q.y - H) < q.r + rad && Math.min(q.hi, g.hi) - Math.max(q.lo, g.lo) > 0.01) up = Math.max(up, q.y + q.r + rad + 0.08)
      }
      if (up === H) break
      H = up
    }
    for (const g of segs) runs.push({ ...g, y: H, r: rad })
    return H
  }
  for (const p of pipes) {
    if (p.kind === 'internal' || p.kind === 'direct') continue
    const A = devices.get(p.pa[0]), B = devices.get(p.pb[0])
    const PA = A && portWorld(A, p.pa[1]), PB = B && portWorld(B, p.pb[1])
    if (!PA || !PB) { issues.push(`管路 ${p.id}：端点没有 3D 接口，未画`); continue }
    const r = route[p.id] || {}
    const mm = (v) => [v.x / MM, v.y / MM, v.z / MM]
    let obj
    try {
      if (p.kind === 'hose') {
        const lead = (r.lead ?? 60) * MM
        const path = [mm(PA.pos), mm(PA.pos.clone().addScaledVector(PA.dir, lead)), ...(r.via || []), mm(PB.pos.clone().addScaledVector(PB.dir, lead)), mm(PB.pos)]
        obj = lib.create('hose', { path, od: r.od || 10, medium: p.medium || 'air' })
      } else {
        let dn = r.dn || p.dn || 8
        if (p.kind !== 'nipple' && pipeOD(dn) < minOd) dn = DNS.find((n) => pipeOD(n) >= minOd) || DNS[DNS.length - 1]
        let path
        if (p.kind === 'nipple' || r.straight) path = [mm(PA.pos), mm(PB.pos)]
        else {
          const lead = (r.lead ?? 150) * MM
          const a1 = PA.pos.clone().addScaledVector(PA.dir, lead), b1 = PB.pos.clone().addScaledVector(PB.dir, lead)
          // 管廊走法（冷站，11-12）：配置了 scene.rack（按介质的管廊标高 mm）→ 两端先竖直到管廊标高，再沿 z、x 正交走，再竖直落到接口；
          // r.y 可单独指定这根管的标高，r.order 'xz' 先沿 x 走
          const rackY = r.y ?? sc.rack?.[p.medium] ?? sc.rack?.default
          // 没配管廊的站：水平段走两端引出点里较高的那个标高（以前先水平再斜着落到另一端）
          let mid
          if (r.via) mid = r.via.map((v) => v3(v))
          else {
            const xz = r.order === 'xz'
            let H = rackY != null ? rackY * MM : Math.max(a1.y, b1.y)
            if (site) H = clearRun(H, (pipeOD(dn) / 2 + (p.medium === 'chw_s' || p.medium === 'chw_r' ? 50 : 0)) * MM, a1, b1, xz)
            mid = xz
              ? [new THREE.Vector3(a1.x, H, a1.z), new THREE.Vector3(b1.x, H, a1.z), new THREE.Vector3(b1.x, H, b1.z)]
              : [new THREE.Vector3(a1.x, H, a1.z), new THREE.Vector3(a1.x, H, b1.z), new THREE.Vector3(b1.x, H, b1.z)]
          }
          path = [PA.pos, a1, ...mid, b1, PB.pos].map(mm)
        }
        obj = lib.create('pipe', { path, dn, flanges: p.kind === 'nipple' || dn < 50 ? 'none' : 'ends', medium: p.medium || 'air', bendRadius: 1.5 })
      }
    } catch (e) { issues.push(`管路 ${p.id}：${e.message}`); continue }
    obj.traverse((o) => { if (o.isMesh) o.userData.pipe = p.id })
    root.add(obj)
    addLink(p.a[0], p.b[0], obj)
    if (p.kind !== 'hose' && p.kind !== 'nipple') drawn.push({ key: `${p.a[0]}>${p.b[0]}`, pts: obj.userData.lib.params.path.map((v) => v3(v)), r: pipeOD(obj.userData.lib.params.dn) / 2 * MM })
  }
  if (site) decorate(root, drawn, bodies, lib.theme === 'dark', own, out)

  // 管道的不动件（法兰、螺栓、弯头外的管件）跨管合并：管道只有通 / 断两种状态，只换流光那一段的材质，别的件材质不变
  root.updateMatrixWorld(true)
  const inv = root.matrixWorld.clone().invert(), pg = new Map()
  const shown = (o, top) => { for (let p = o; p; p = p.parent) { if (!p.visible) return false; if (p === top) return true } return true }
  for (const l of links.values()) for (const obj of l.objs) obj.traverse((o) => {
    if (!(o.isMesh || o.isLineSegments) || o.userData.flowMedium || o.userData.lamp || o.material.transparent || (o.isLineSegments && !o.userData.edge) || !shown(o, obj)) return
    const k = (o.isMesh ? 'm' : 'l') + o.material.uuid + o.castShadow + o.receiveShadow
    if (!pg.has(k)) pg.set(k, [])
    pg.get(k).push(o)
  })
  for (const list of pg.values()) {
    if (list.length < 2) continue
    const geos = list.map((o) => {
      const g = o.geometry.index ? o.geometry.toNonIndexed() : o.geometry.clone()
      for (const n of Object.keys(g.attributes)) if (n !== 'position' && !(n === 'normal' && o.isMesh)) g.deleteAttribute(n)
      return g.applyMatrix4(inv.clone().multiply(o.matrixWorld))
    })
    const g = mergeGeometries(geos, false)
    geos.forEach((x) => x.dispose())
    if (!g) continue
    const f = list[0], m = f.isMesh ? new THREE.Mesh(g, f.material) : new THREE.LineSegments(g, f.material)
    m.castShadow = f.castShadow; m.receiveShadow = f.receiveShadow; m.raycast = () => {}; m.userData = { pipes: true, edge: f.userData.edge }
    for (const o of list) o.removeFromParent()
    own.geos.push(g); root.add(m)
  }

  // ---------- 5. 线缆示意 ----------
  const cableMats = new Map()
  const cableMat = (kind) => {
    if (!cableMats.has(kind)) {
      const m = new THREE.MeshStandardMaterial({ color: (CABLE[kind] || CABLE.signal).color, roughness: 0.7, metalness: 0.05 })
      own.mats.push(m); cableMats.set(kind, m)
    }
    return cableMats.get(kind)
  }
  const endPoint = (id) => { const x = devices.get(id); return x ? x.box.getCenter(new THREE.Vector3()) : null }
  for (const c of sc.cables || []) {
    const pts = []
    const a = c.from && endPoint(c.from), b = c.to && endPoint(c.to)
    if (a) pts.push(a)
    for (const v of c.via || []) pts.push(v3(v))
    if (b) pts.push(b)
    if (pts.length < 2) continue
    const curve = roundedPath(pts, (c.bend ?? 25) * MM)
    const n = Math.min(240, Math.max(16, Math.round(curve.getLength() / 0.02)))
    const g = new THREE.TubeGeometry(curve, n, (CABLE[c.kind] || CABLE.signal).r * MM, 6, false)
    own.geos.push(g)
    const mesh = new THREE.Mesh(g, cableMat(c.kind))
    mesh.castShadow = true
    mesh.userData.cable = c.id
    mesh.raycast = () => {}
    root.add(mesh)
  }

  // ---------- 6. 地面 ----------
  const bbox = new THREE.Box3()
  for (const x of devices.values()) if (x.box && !x.box.isEmpty()) bbox.union(x.box)
  if (bbox.isEmpty()) bbox.set(new THREE.Vector3(-1, 0, -1), new THREE.Vector3(1, 2, 1))
  // 有从 2D 推出来的设备：场地 = 落地设备占地四周各留 1 m（管段件伸出去的管尾不算；混合站再并上手写的场地）；
  // 没有手写场地时只接阴影、不画灰板，底色就是页面主题背景
  if (derived) {
    const fb = new THREE.Box3()
    for (const x of devices.values()) if (!x.host && x.model.userData.lib.mount === 'floor') fb.union(x.box)
    if (fb.isEmpty()) fb.copy(bbox)
    const r = [fb.min.x - 1, fb.min.z - 1, fb.max.x + 1, fb.max.z + 1].map((v) => v / MM)
    if (sc.floor) {
      const c = sc.floor.center || [0, 0], z = sc.floor.size || [3000, 2000]
      r[0] = Math.min(r[0], c[0] - z[0] / 2); r[1] = Math.min(r[1], c[1] - z[1] / 2); r[2] = Math.max(r[2], c[0] + z[0] / 2); r[3] = Math.max(r[3], c[1] + z[1] / 2)
    }
    fl = { ...sc.floor, center: [(r[0] + r[2]) / 2, (r[1] + r[3]) / 2], size: [r[2] - r[0], r[3] - r[1]] }
  }
  const shadowOnly = derived && !sc.floor
  const fsize = (fl.size || [3000, 2000]).map((v) => v * MM), fc = (fl.center || [0, 0]).map((v) => v * MM)
  const floorGeo = new THREE.PlaneGeometry(fsize[0], fsize[1])
  const dark = lib.theme === 'dark'
  const floorMat = shadowOnly ? new THREE.ShadowMaterial({ opacity: dark ? 0.4 : 0.14 })
    : new THREE.MeshStandardMaterial({ color: dark ? 0x12171c : 0xe6e9ec, roughness: 0.95, metalness: 0 })
  own.geos.push(floorGeo); own.mats.push(floorMat)
  const floor = new THREE.Mesh(floorGeo, floorMat)
  floor.name = 'floor'
  floor.rotation.x = -Math.PI / 2; floor.position.set(fc[0], 0, fc[1]); floor.receiveShadow = true; floor.raycast = () => {}
  root.add(floor)
  if (!shadowOnly) {
    const step = (fl.grid || 100) * MM
    const grid = new THREE.GridHelper(Math.max(fsize[0], fsize[1]), Math.round(Math.max(fsize[0], fsize[1]) / step), dark ? 0x27303a : 0xc9d0d6, dark ? 0x1c232a : 0xd6dce1)
    grid.position.set(fc[0], 0.0015, fc[1])
    grid.material.transparent = true; grid.material.opacity = dark ? 0.55 : 0.7
    own.geos.push(grid.geometry); own.mats.push(grid.material)
    grid.raycast = () => {}
    root.add(grid)
  }
  // 地面分区：scene.zones（按设备类型，旧格式的「空压机区 / 后处理区」）+ 2D 的区域框 view2d.areas（冷站「冷冻机房 / 屋面」）。
  // 这里只算每块的范围，画法跟主题走（Twin3D 的地台，stage3d.js）
  const zones = []
  for (const z of sc.zones || []) {
    const zb = new THREE.Box3()
    for (const x of devices.values()) if (!x.host && z.types.includes(x.d.type)) zb.union(x.box)
    if (!zb.isEmpty()) zones.push({ label: z.name || '', box: zb.expandByVector(new THREE.Vector3((z.pad ?? 900) * MM, 0, (z.pad ?? 900) * MM)) })
  }
  for (const { m: a } of areasOf(layout.view2d)) {   // 同 2D：写坏的项跳过
    const [ax, ay, aw, ah] = a.rect, zb = new THREE.Box3()
    for (const [id, n] of nodes2d || []) if (n.x >= ax && n.x <= ax + aw && n.y >= ay && n.y <= ay + ah && devices.get(id) && !devices.get(id).host) zb.union(devices.get(id).box)
    if (!zb.isEmpty()) zones.push({ label: String(a.label ?? ''), box: zb.expandByVector(new THREE.Vector3(0.6, 0, 0.6)) })
  }

  const center = bbox.getCenter(new THREE.Vector3())
  return {
    kind: 'lib', root, devices, links: [...links.values()], bbox, center, size: bbox.getSize(new THREE.Vector3()), issues, zones, arrows: out.arrows || null, lod: !!lod,
    dispose() {
      for (const x of devices.values()) if (!x.host) x.model.dispose()
      for (const l of links.values()) for (const o of l.objs) o.dispose()
      for (const g of own.geos) g.dispose()
      for (const m of own.mats) m.dispose()
      root.removeFromParent()
    },
  }
}

/** 全部从 2D 推出来的站的默认视角：只按落地设备的占地判断（管段件、小件、车间墙不算），'long' = 细长站，从长轴一端斜看 */
export function derivedView(plant) {
  const boxes = [...plant.devices.values()].filter((x) => !x.host && x.model.userData.lib.mount === 'floor' && x.d.type !== 'workshop').map((x) => x.box)
  return longSite(boxes) ? 'long' : 'wide'
}

/** 设备 + 实时数据 → 库模型状态。按 devView 的显示状态走（和 2D、标签、侧边栏同一个来源）：
 *  状态未知、无测点不再并进停机（组态孪生图-3D方案 2.4）；其余按后端状态细分（加载 / 卸载、超上限算卸载色） */
export function libStatusOf(dev, d) {
  const st = devView(dev, d).st
  if (st === 'nopoint' || st === '') return 'nopoint'
  if (st === 'unknown') return 'unknown'
  return libStatus(d?.state)
}

/** 孪生状态 → 库模型状态（灯带 / 指示灯颜色、离线变暗） */
export function libStatus(state) {
  switch (state) {
    case 'LOAD': case 'RUN': case 'NORMAL': case 'MEASURED': return 'run'
    case 'UNLOAD': case 'HIGH': return 'unload'
    case 'OFFLINE': return 'offline'
    case 'FAULT': case 'LOW': return 'alarm'
    default: return 'stop'
  }
}

// ---------- 支架 + 流向箭头（站房尺度，3D 方案 §2.3；各一个实例化网格，一次绘制） ----------
const _m = new THREE.Matrix4(), _q = new THREE.Quaternion(), _p = new THREE.Vector3(), _s = new THREE.Vector3(), _Y = new THREE.Vector3(0, 1, 0)
/** 水平段（离地 > 0.45 m）：同方向、相邻（间距 < 1.2 m）的几根管共用一排门形支架（两根立柱 + 一根横梁，横梁托在最低那根管下面），
 *  每隔约 4.5 m 一榀，立柱落进设备占地就跳过。箭头：每个水平段每 2.6 m 一个（至少一个），贴在管顶，按通断着色（setArrows） */
function decorate(root, drawn, bodies, dark, own, out) {
  const segs = []
  for (const d of drawn) for (let i = 0; i < d.pts.length - 1; i++) {
    const a = d.pts[i], b = d.pts[i + 1]
    if (Math.abs(a.y - b.y) > 1e-3 || a.distanceTo(b) < 0.05) continue
    const ax = Math.abs(a.x - b.x) > Math.abs(a.z - b.z) ? 'x' : 'z', cx = ax === 'x' ? 'z' : 'x'
    segs.push({ d, a, b, ax, c: a[cx], lo: Math.min(a[ax], b[ax]), hi: Math.max(a[ax], b[ax]), y: a.y, r: d.r })
  }
  // 支架
  const posts = [], beams = []
  for (const ax of ['x', 'z']) {
    const list = segs.filter((g) => g.ax === ax && g.y - g.r > 0.45 && g.hi - g.lo > 1.2).sort((p, q) => p.c - q.c)
    const used = new Set()
    for (const g of list) {
      if (used.has(g)) continue
      const bank = [g]; used.add(g)
      for (const h of list) if (!used.has(h) && h.c - bank[bank.length - 1].c < 1.2 && Math.min(h.hi, g.hi) - Math.max(h.lo, g.lo) > 0.6) { bank.push(h); used.add(h) }
      const lo = Math.min(...bank.map((h) => h.lo)), hi = Math.max(...bank.map((h) => h.hi)), n = Math.max(1, Math.round((hi - lo) / 4.5))
      for (let k = 0; k < n; k++) {
        const s = lo + (hi - lo) * (k + 0.5) / n, on = bank.filter((h) => s > h.lo + 0.3 && s < h.hi - 0.3)
        if (!on.length) continue
        const c0 = Math.min(...on.map((h) => h.c)) - 0.22, c1 = Math.max(...on.map((h) => h.c)) + 0.22
        const top = Math.min(...on.map((h) => h.y - h.r)) - 0.02
        const at = (c, y) => (ax === 'x' ? new THREE.Vector3(s, y, c) : new THREE.Vector3(c, y, s))
        const foot = (c) => { const p = at(c, 0); return new THREE.Box3(p.clone().addScalar(-0.1), p.clone().addScalar(0.1).setY(top)) }
        if (bodies.some((b) => b.intersectsBox(foot(c0)) || b.intersectsBox(foot(c1)))) continue
        for (const c of [c0, c1]) posts.push([at(c, top / 2), new THREE.Vector3(0.05, top, 0.05)])
        beams.push([at((c0 + c1) / 2, top - 0.025), ax === 'x' ? new THREE.Vector3(0.06, 0.05, c1 - c0 + 0.05) : new THREE.Vector3(c1 - c0 + 0.05, 0.05, 0.06)])
      }
    }
  }
  const parts = [...posts, ...beams]
  if (parts.length) {
    const g = new THREE.BoxGeometry(1, 1, 1), m = new THREE.MeshStandardMaterial({ color: dark ? 0x5b646c : 0x9b9a94, metalness: 0.3, roughness: 0.6 })
    const im = new THREE.InstancedMesh(g, m, parts.length)
    parts.forEach(([p, sz], i) => im.setMatrixAt(i, _m.compose(p, _q.identity(), sz)))
    im.castShadow = im.receiveShadow = true; im.raycast = () => {}; im.name = 'supports'
    own.geos.push(g); own.mats.push(m); root.add(im)
  }
  // 箭头
  const arr = []
  for (const g of segs) {
    const len = g.hi - g.lo
    if (len < g.r * 8 || len < 0.4) continue
    const k = Math.max(1, Math.floor(len / 2.6)), dir = g.b.clone().sub(g.a).normalize()
    for (let j = 1; j <= k; j++) arr.push({ key: g.d.key, pos: g.a.clone().lerp(g.b, k === 1 ? 0.7 : j / (k + 1)).add(new THREE.Vector3(0, g.r + 0.006, 0)), dir, sz: Math.max(0.09, g.r * 1.7) })
  }
  if (!arr.length) return
  const sh = new THREE.Shape(); sh.moveTo(0.5, 0); sh.lineTo(-0.5, 0.42); sh.lineTo(-0.22, 0); sh.lineTo(-0.5, -0.42); sh.closePath()
  const ag = new THREE.ShapeGeometry(sh).rotateX(-Math.PI / 2), am = new THREE.MeshBasicMaterial({ color: 0xffffff, side: THREE.DoubleSide })
  const im = new THREE.InstancedMesh(ag, am, arr.length)
  arr.forEach((a, i) => { im.setMatrixAt(i, _m.compose(a.pos, _q.setFromAxisAngle(_Y, Math.atan2(-a.dir.z, a.dir.x)), _s.set(a.sz, 1, a.sz))); im.setColorAt(i, new THREE.Color(0xffffff)) })
  im.raycast = () => {}; im.renderOrder = 2; im.name = 'arrows'
  own.geos.push(ag); own.mats.push(am); root.add(im)
  const off = new THREE.Color(dark ? 0x6b747c : 0xa69c86), on = new THREE.Color(0xffffff)
  out.arrows = { mesh: im, count: arr.length, set(flows) { arr.forEach((a, i) => im.setColorAt(i, flows.get(a.key) ? on : off)); im.instanceColor.needsUpdate = true } }
}
