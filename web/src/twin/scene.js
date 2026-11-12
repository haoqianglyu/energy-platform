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
// 返回 plant：{ root, devices: Map(id → x), links: [{ key, objs }], bbox, center, size, issues, dispose() }
//   x = { d, model, holder, lod, box(世界 Box3), anchor(世界 Vector3), host?, meshes? }
import * as THREE from 'three'

const MM = 0.001
const v3 = (a, s = MM) => new THREE.Vector3(a[0] * s, a[1] * s, a[2] * s)
const UP = new THREE.Vector3(0, 1, 0)
const DEG = Math.PI / 180

/** LOD：超过这个距离换成外廓盒子 + 状态灯（m）。按本体对角线的 14 倍，至少 1.2 m（小件在全景里只有几个像素） */
export const lodDistance = (diag) => Math.max(1.2, diag * 14)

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

export function buildScene(layout, lib, { lod = 'auto' } = {}) {
  if (lod === 'auto') lod = layout.devices.length > 60   // 小场景（实验台几十件）不换代理盒，小件在全景里也认得出
  const sc = layout.scene || {}
  const place = sc.place || {}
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
    try { model = lib.create(d.model3d.type, d.model3d.params || {}) } catch (e) {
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
      ok = true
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
  // 还没位置的：一次落地一台（没写 on 的根设备）排在场地前沿，再重新解析挂在它上面 / 和它对接的件（自动布局兜底）
  let ax = 0
  const fl = sc.floor || {}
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
        const dn = r.dn || p.dn || 8
        let path
        if (p.kind === 'nipple' || r.straight) path = [mm(PA.pos), mm(PB.pos)]
        else {
          const lead = (r.lead ?? 150) * MM
          const a1 = PA.pos.clone().addScaledVector(PA.dir, lead), b1 = PB.pos.clone().addScaledVector(PB.dir, lead)
          // 管廊走法（冷站，11-12）：配置了 scene.rack（按介质的管廊标高 mm）→ 两端先竖直到管廊标高，再沿 z、x 正交走，再竖直落到接口；
          // r.y 可单独指定这根管的标高，r.order 'xz' 先沿 x 走
          const rackY = r.y ?? sc.rack?.[p.medium] ?? sc.rack?.default
          let mid
          if (r.via) mid = r.via.map((v) => v3(v))
          else if (rackY != null) {
            const H = rackY * MM
            mid = r.order === 'xz'
              ? [new THREE.Vector3(a1.x, H, a1.z), new THREE.Vector3(b1.x, H, a1.z), new THREE.Vector3(b1.x, H, b1.z)]
              : [new THREE.Vector3(a1.x, H, a1.z), new THREE.Vector3(a1.x, H, b1.z), new THREE.Vector3(b1.x, H, b1.z)]
          } else mid = [new THREE.Vector3(a1.x, a1.y, b1.z)]
          path = [PA.pos, a1, ...mid, b1, PB.pos].map(mm)
        }
        obj = lib.create('pipe', { path, dn, flanges: p.kind === 'nipple' || dn < 50 ? 'none' : 'ends', medium: p.medium || 'air', bendRadius: 1.5 })
      }
    } catch (e) { issues.push(`管路 ${p.id}：${e.message}`); continue }
    obj.traverse((o) => { if (o.isMesh) o.userData.pipe = p.id })
    root.add(obj)
    addLink(p.a[0], p.b[0], obj)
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
  const fsize = (fl.size || [3000, 2000]).map((v) => v * MM), fc = (fl.center || [0, 0]).map((v) => v * MM)
  const floorGeo = new THREE.PlaneGeometry(fsize[0], fsize[1])
  const dark = lib.theme === 'dark'
  const floorMat = new THREE.MeshStandardMaterial({ color: dark ? 0x12171c : 0xe6e9ec, roughness: 0.95, metalness: 0 })
  own.geos.push(floorGeo); own.mats.push(floorMat)
  const floor = new THREE.Mesh(floorGeo, floorMat)
  floor.rotation.x = -Math.PI / 2; floor.position.set(fc[0], 0, fc[1]); floor.receiveShadow = true; floor.raycast = () => {}
  root.add(floor)
  const step = (fl.grid || 100) * MM
  const grid = new THREE.GridHelper(Math.max(fsize[0], fsize[1]), Math.round(Math.max(fsize[0], fsize[1]) / step), dark ? 0x27303a : 0xc9d0d6, dark ? 0x1c232a : 0xd6dce1)
  grid.position.set(fc[0], 0.0015, fc[1])
  grid.material.transparent = true; grid.material.opacity = dark ? 0.55 : 0.7
  own.geos.push(grid.geometry); own.mats.push(grid.material)
  grid.raycast = () => {}
  root.add(grid)

  const center = bbox.getCenter(new THREE.Vector3())
  return {
    kind: 'lib', root, devices, links: [...links.values()], bbox, center, size: bbox.getSize(new THREE.Vector3()), issues,
    dispose() {
      for (const x of devices.values()) if (!x.host) x.model.dispose()
      for (const l of links.values()) for (const o of l.objs) o.dispose()
      for (const g of own.geos) g.dispose()
      for (const m of own.mats) m.dispose()
      root.removeFromParent()
    },
  }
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
