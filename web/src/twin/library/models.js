// 刻度云 KEDU · 通用参数化 3D 设备模型库（按设备类型，不按品牌）
//
// 风格与平台 web/src/twin/models3d.js 一致：哑光单色金属漆 + 细描边（EdgesGeometry 35°）、倒角低模、
// 不贴图（细节全是几何：倒角、格栅条、面板缝、铭牌块）；只有状态色（灯带 / 指示灯）和管道流光有颜色。
//
// 约定（详见 README.md）
// - 参数一律 mm；模型输出单位 m（与平台场景一致），Y 向上，正面朝 +Z，管道接口默认沿 ±X。
// - 原点（userData.lib.mount）：floor 落地 = 底面中心；wall 壁挂 = 背面底边中点；din 导轨 = 导轨中心线、器件背面；
//   inline 管路件 = 管轴中心；tap 仪表 = 过程接口（螺纹根部），本体朝 +Y；pole 抱杆 = 杆轴线、盒底高度。
// - 每个工厂返回 THREE.Group，挂统一接口：setStatus / getStatus / setFlow / setDoor / setValve / setReading /
//   getPort / dispose，以及 ports / anchors / lamps；元数据在 group.userData.lib。
// - 资源：几何体按 key 缓存并引用计数（group.dispose() 释放自己那份），材质 / 纹理是库级共享池，lib.dispose() 全部释放。
import * as THREE from 'three'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'

export const MM = 0.001
// unknown 状态未知：灯带灰（同停机）；nopoint 无测点：灯带不亮（组态孪生图-3D方案 2.4，和 2D 的六种状态一一对应）
export const STATUSES = ['run', 'unload', 'stop', 'offline', 'alarm', 'unknown', 'nopoint']
export const STATUS_LABEL = { run: '运行', unload: '卸载/待机', stop: '停机', offline: '离线', alarm: '告警', unknown: '状态未知', nopoint: '无测点' }
// 与平台 Twin3D 的 --st-good / --st-warn / --st-off / --st-crit 一致
export const STATUS_COLORS = { run: 0x0ca30c, unload: 0xfab219, stop: 0x6b747c, offline: 0x30363c, alarm: 0xd03b3b, unknown: 0x6b747c, nopoint: 0x30363c }

// 中性色 4 档：主体漆 body > 次级结构 body2 > 功能件 func > 细节 dark/slot；plastic/plate/face 为浅色细节
// v2（Fable 视觉审稿 ①②）：深色件明度下限 ≈ #3a4048（slot 凹槽略低）；浅色主题白件压到 ≈ #c9cdd2，靠描边分形；
// 描边统一：深色主题比机身亮约 15%，浅色主题比机身暗约 25%
export const THEMES = {
  dark: { body: 0xb9c0c7, body2: 0x5f686f, func: 0x8b949c, dark: 0x3a4048, slot: 0x2a2f35, plastic: 0xd2d6da, plate: 0xe2e5e8,
    face: 0xeceef0, steel: 0x9aa3ab, pipe: 0x8d969e, alu: 0xb3babf, duct: 0xc2c6c1, screen: 0x15303a, screenGlow: 0x0f2a33, glass: 0x9fb3c4,
    edge: 0xd5dde5, edgeOpacity: 0.32, shadow: 0.7 },
  light: { body: 0xc9cdd2, body2: 0x737c84, func: 0x9fa7ae, dark: 0x3a4046, slot: 0x2c3136, plastic: 0xcdd1d5, plate: 0xd8dbde,
    face: 0xdfe2e4, steel: 0xa9b1b8, pipe: 0x98a1a9, alu: 0xb8bec3, duct: 0xc5c9c4, screen: 0x1d3a46, screenGlow: 0x0f2a33, glass: 0x7d93a6,
    edge: 0x7e848a, edgeOpacity: 0.7, shadow: 0.42 },
}
// name: [调色板键, metalness, roughness, 额外参数]
const MAT_DEFS = {
  body: ['body', 0.12, 0.72], body2: ['body2', 0.2, 0.68], func: ['func', 0.3, 0.6], dark: ['dark', 0.1, 0.7],
  slot: ['slot', 0, 0.9], plastic: ['plastic', 0, 0.62], plate: ['plate', 0.1, 0.5], face: ['face', 0, 0.5],
  steel: ['steel', 0.45, 0.42], pipe: ['pipe', 0.45, 0.4], alu: ['alu', 0.5, 0.45], duct: ['duct', 0, 0.75],
  screen: ['screen', 0, 0.3, { emissive: 'screenGlow' }],
  glass: ['glass', 0.1, 0.1, { transparent: true, opacity: 0.18, depthWrite: false }],
}
// 面数分级预算（Fable ⑨）：小件 ≤ 400、中件 ≤ 1500、大件 ≤ 3000
export const TIERS = { s: { label: '小件', budget: 400 }, m: { label: '中件', budget: 1500 }, l: { label: '大件', budget: 3000 } }

// DN → 钢管外径 mm（GB/T 8163 / ISO 常用值）
const DN_OD = [[8, 13.5], [10, 17.2], [15, 21.3], [20, 26.9], [25, 33.7], [32, 42.4], [40, 48.3], [50, 60.3], [65, 76.1],
  [80, 88.9], [100, 114.3], [125, 139.7], [150, 168.3], [200, 219.1], [250, 273], [300, 323.9], [400, 406.4], [500, 508]]
export function pipeOD(dn) {
  if (dn <= DN_OD[0][0]) return DN_OD[0][1] * dn / DN_OD[0][0]
  for (let i = 1; i < DN_OD.length; i++) if (dn <= DN_OD[i][0]) {
    const [a, oa] = DN_OD[i - 1], [b, ob] = DN_OD[i]
    return oa + (ob - oa) * (dn - a) / (b - a)
  }
  return dn * 1.02
}
// PN16 板式法兰（GB/T 9119 / EN 1092-1）：[DN, 外径, 螺栓孔中心圆, 螺栓数, 螺栓直径]；DN50 = Ø165 / 4×M16
const PN16 = [[8, 80, 55, 4, 12], [15, 95, 65, 4, 14], [20, 105, 75, 4, 14], [25, 115, 85, 4, 14], [32, 140, 100, 4, 16], [40, 150, 110, 4, 16],
  [50, 165, 125, 4, 16], [65, 185, 145, 4, 16], [80, 200, 160, 8, 16], [100, 220, 180, 8, 16], [125, 250, 210, 8, 16], [150, 285, 240, 8, 20],
  [200, 340, 295, 12, 20], [250, 405, 355, 12, 24], [300, 460, 410, 12, 24], [400, 580, 525, 16, 27], [500, 715, 650, 20, 30], [600, 840, 770, 20, 33]]
export function flangeSpec(dn) {
  let i = PN16.findIndex((r) => r[0] >= dn)
  if (i < 0) i = PN16.length - 1
  const b = PN16[i], a = PN16[Math.max(0, i - 1)], f = b[0] === a[0] ? 1 : Math.min(1, Math.max(0, (dn - a[0]) / (b[0] - a[0])))
  const lerp = (k) => a[k] + (b[k] - a[k]) * f
  return { od: lerp(1), pcd: lerp(2), n: f > 0.5 ? b[3] : a[3], bolt: lerp(4), t: Math.max(14, 16 + dn * 0.04) }
}
const flangeOD = (dn) => flangeSpec(dn).od
const flangeT = (dn) => flangeSpec(dn).t

// ---------- 合并几何的小工具（单位 mm） ----------
const _m4 = new THREE.Matrix4(), _q = new THREE.Quaternion(), _e = new THREE.Euler(), _p = new THREE.Vector3(), _s = new THREE.Vector3()
function xf(g, x = 0, y = 0, z = 0, rx = 0, ry = 0, rz = 0) {
  _q.setFromEuler(_e.set(rx, ry, rz)); _m4.compose(_p.set(x, y, z), _q, _s.set(1, 1, 1)); g.applyMatrix4(_m4); return g
}
const AX = { y: [0, 0, 0], x: [0, 0, -Math.PI / 2], z: [Math.PI / 2, 0, 0] }
const gBox = (x, y, z, w, h, d, rx = 0, ry = 0, rz = 0) => xf(new THREE.BoxGeometry(w, h, d), x, y, z, rx, ry, rz)
const gCyl = (x, y, z, r, h, axis = 'y', seg = 12, rTop) => xf(new THREE.CylinderGeometry(rTop ?? r, r, h, seg), x, y, z, ...AX[axis])
const gQuad = (x, y, z, w, h, rx = 0, ry = 0) => xf(new THREE.PlaneGeometry(w, h), x, y, z, rx, ry)
function merge(list) {
  const flat = list.flat().filter(Boolean).map((g) => (g.index ? g.toNonIndexed() : g))
  const out = mergeGeometries(flat, false)
  for (const g of list.flat()) g?.dispose()
  return out
}
const k2 = (...a) => a.map((v) => (typeof v === 'number' ? +v.toFixed(2) : String(v))).join(':')

// ---------- 程序化纹理（只有流光和接触阴影用，都是 canvas 现画） ----------
function canvasTex(w, h, draw) {
  const cv = document.createElement('canvas')
  cv.width = w; cv.height = h
  draw(cv.getContext('2d'), w, h)
  const t = new THREE.CanvasTexture(cv)
  t.colorSpace = THREE.SRGBColorSpace
  return t
}

// ---------- 参数校验 ----------
// schema 项：[默认, min, max]（数值，越界钳制）| [默认, ['a','b']]（枚举）| [默认, 'bool'] | [默认, 'array']
const BOOL_STR = { true: true, false: false, 1: true, 0: false, yes: true, no: false, on: true, off: false }
const deepCopy = (v) => (Array.isArray(v) ? v.map(deepCopy) : v)
function normParams(type, schema, params) {
  if (params == null) params = {}
  if (typeof params !== 'object' || Array.isArray(params)) { warn(type, '参数应为对象，全部用默认', 'params:type'); params = {} }
  const out = {}
  for (const [k, sp] of Object.entries(schema)) {
    const [def, a, b] = sp
    let v = Object.hasOwn(params, k) ? params[k] : undefined
    if (v === undefined || v === null) { out[k] = deepCopy(def); continue }
    if (Array.isArray(a)) { if (!a.includes(v)) { warn(type, `${k}=${String(v)} 不在 ${a.join('/')} 中，用默认 ${def}`, `${k}:enum`); v = def } }
    else if (a === 'bool') {
      if (typeof v === 'boolean') { /* ok */ } else if (typeof v === 'number' || typeof v === 'string') {
        const r = BOOL_STR[String(v).trim().toLowerCase()]
        if (r === undefined) { warn(type, `${k} 不是布尔值，用默认 ${def}`, `${k}:bool`); v = def } else v = r
      } else { warn(type, `${k} 不是布尔值，用默认 ${def}`, `${k}:bool`); v = def }
    } else if (a === 'array') { if (!Array.isArray(v)) { warn(type, `${k} 应为数组，用默认`, `${k}:array`); v = def } v = deepCopy(v) }
    else {
      v = typeof v === 'number' || typeof v === 'string' ? Number(v) : NaN
      if (!Number.isFinite(v)) { warn(type, `${k} 不是数字，用默认 ${def}`, `${k}:nan`); v = def }
      if (v < a || v > b) { warn(type, `${k}=${v} 超出 [${a}, ${b}]，已钳制`, `${k}:range`); v = Math.min(b, Math.max(a, v)) }
      if (sp[3] === 'int') v = Math.round(v)
    }
    out[k] = v
  }
  for (const k of Object.keys(params)) if (!Object.hasOwn(schema, k)) warn(type, `未知参数 ${k}（已忽略）`, `unknown:${k.slice(0, 40)}`)
  return out
}
// 告警去重：按「类型 + 字段 + 错误类别」，不含输入值；集合有上限（Codex 7）
const warned = new Set()
function warn(type, msg, key = msg) {
  const k = type + '|' + key
  if (warned.has(k)) return
  if (warned.size > 256) warned.clear()
  warned.add(k); console.warn(`[twin-library] ${type}: ${msg}`)
}

// ---------- 设备登记表（SPECS：类型 → 元数据 + 参数表，README 和陈列页都从这里读） ----------
let _default = null
export const SPECS = {}
const BUILDERS = {}
function def(type, meta, schema, build) {
  const fn = 'create' + type[0].toUpperCase() + type.slice(1)
  const tier = meta.tier || 'm'
  SPECS[type] = { type, fn, ...meta, tier, budget: meta.budget || TIERS[tier].budget, schema }
  BUILDERS[type] = build
}

/**
 * 建一个模型库实例（共享材质池 + 几何缓存）。
 * opts.theme 'dark'|'light'；opts.statusColors / opts.flowColors 覆盖颜色；opts.contactShadows 落地设备带接触阴影；
 * opts.merge = false 不合并静态网格（测试里做合并前后对照用）。
 */
export function createLibrary({ theme = 'dark', statusColors = {}, flowColors = {}, contactShadows = true, merge: mergeOn = true } = {}) {
  let themeName = THEMES[theme] ? theme : 'dark'
  let pal = THEMES[themeName]
  let disposed = false
  const SC = { ...STATUS_COLORS, ...statusColors }
  const FC = { air: '#1a9e93', water: '#3f8fd8', chw_s: '#2f86e8', chw_r: '#8cc2f5', cw_s: '#e58a2c', cw_r: '#f2bd80', ...flowColors }   // 冷冻供 / 回、冷却供 / 回（11-12 冷站）
  const mats = new Set(), texs = new Set()
  const own = (m) => (mats.add(m), m)

  // 基础材质池
  const mat = {}
  for (const [name, [pk, metalness, roughness, extra = {}]] of Object.entries(MAT_DEFS)) {
    const { emissive, ...rest } = extra
    const m = own(new THREE.MeshStandardMaterial({ color: pal[pk], metalness, roughness, ...rest }))
    m.name = name; m.userData.pk = pk; m.userData.ek = emissive
    if (emissive) m.emissive.set(pal[emissive])
    mat[name] = m
  }
  // 水管按介质着色（11-12 冷站审）：冷冻水 = 铝皮保温偏蓝、冷却水 = 刷漆偏橙；供深回浅。静止时也能分辨介质，流光叠在同色底上
  const TINT = { chw_s: ['alu', 0.5], chw_r: ['alu', 0.3], cw_s: ['pipe', 0.62], cw_r: ['pipe', 0.4] }
  const tintCol = (md) => new THREE.Color(pal[TINT[md][0]]).lerp(new THREE.Color(FC[md]), TINT[md][1])
  for (const md of Object.keys(TINT)) {
    const m = own(new THREE.MeshStandardMaterial({ color: tintCol(md), metalness: 0.3, roughness: 0.5 }))
    m.name = 'pipe_' + md; m.userData.tint = md
    mat['pipe_' + md] = m
  }
  mat.edge = own(new THREE.LineBasicMaterial({ color: pal.edge, transparent: true, opacity: pal.edgeOpacity }))
  const shadowTex = canvasTex(128, 128, (g, w, h) => {
    const r = g.createRadialGradient(w / 2, h / 2, 4, w / 2, h / 2, w / 2)
    r.addColorStop(0, 'rgba(0,0,0,0.75)'); r.addColorStop(0.55, 'rgba(0,0,0,0.33)'); r.addColorStop(1, 'rgba(0,0,0,0)')
    g.fillStyle = r; g.fillRect(0, 0, w, h)
  })
  texs.add(shadowTex)
  mat.shadow = own(new THREE.MeshBasicMaterial({ map: shadowTex, transparent: true, depthWrite: false, opacity: pal.shadow }))

  // 状态材质：每种状态一份，全库共享（setStatus 只换材质引用，不新建）
  const statusMat = {}
  // 深色主题：亮色灯带降饱和、降自发光（展厅大屏上 0.9 的纯绿是一块荧光，压过设备本身）；setTheme 时重算
  function tintStatus(s, m) {
    const c = new THREE.Color(SC[s]), lit = s === 'run' || s === 'unload' || s === 'alarm'
    if (themeName === 'dark' && lit) c.lerp(new THREE.Color(0x9aa3ab), 0.22)
    m.color.copy(c); m.emissive.copy(c)
    m.emissiveIntensity = s === 'offline' || s === 'nopoint' ? 0.05 : s === 'stop' || s === 'unknown' ? 0.25 : themeName === 'dark' ? 0.5 : 0.9
  }
  for (const s of STATUSES) tintStatus(s, statusMat[s] = own(new THREE.MeshStandardMaterial({ roughness: 0.4 })))
  // 流向（3D 方案 §2.3，和 2D 管内短划线一致）：有流量的管整根换成介质色，管顶、管底各一道白色短划线沿流向滚动（周期 1050 mm，固定速度）
  const flowTex = [], flowMat = {}
  for (const [medium, col] of Object.entries(FC)) {
    const dash = (glow) => canvasTex(16, 256, (g, w, h) => {
      g.fillStyle = glow ? '#000' : col; g.fillRect(0, 0, w, h)
      g.fillStyle = '#fff'
      for (const [x0, x1] of [[0, 0.06], [0.94, 1], [0.47, 0.53]]) g.fillRect(x0 * w, h * 0.1, (x1 - x0) * w, h * 0.2)
    })
    const map = dash(false), em = dash(true)
    for (const t of [map, em]) { t.wrapS = t.wrapT = THREE.RepeatWrapping; texs.add(t); flowTex.push(t) }
    flowMat[medium] = own(new THREE.MeshStandardMaterial({ map, emissive: 0xffffff, emissiveMap: em, emissiveIntensity: 0.25, metalness: 0.1, roughness: 0.45 }))
    flowMat[medium].userData.flow = true
  }
  // 离线变暗 / 告警染色：按需从基础材质派生，缓存共享
  const dimMap = new Map(), alarmMap = new Map()
  const alarmCol = new THREE.Color(SC.alarm)
  function dimOf(m) {
    let d = dimMap.get(m)
    if (!d) { d = own(m.clone()); dimMap.set(m, d); tintDim(m, d) }
    return d
  }
  function tintDim(src, d) {
    d.color.copy(src.color).lerp(new THREE.Color(themeName === 'dark' ? 0x20252a : 0x8a9096), 0.55)
    if (d.emissive) d.emissive.copy(src.emissive || new THREE.Color(0)).multiplyScalar(0.15)
    if (src.userData.flow) { d.map = null; d.emissiveMap = null; d.emissiveIntensity = 0; d.needsUpdate = true }
  }
  function alarmOf(m) {
    let d = alarmMap.get(m)
    if (!d) { d = own(m.clone()); alarmMap.set(m, d); tintAlarm(m, d) }
    return d
  }
  function tintAlarm(src, d) { d.color.copy(src.color).lerp(alarmCol, 0.45); if (d.emissive) d.emissive.copy(alarmCol); d.emissiveIntensity = 0.25 }

  // ---------- 几何缓存（引用计数） ----------
  const geos = new Map() // key → { g, edges, refs }
  function acquire(key, make) {
    let e = geos.get(key)
    if (!e) { e = { g: make(), edges: null, refs: 0 }; geos.set(key, e) }
    return e
  }
  const edgesOf = (e) => e.edges || (e.edges = new THREE.EdgesGeometry(e.g, 35))
  function release(keys) {
    for (const k of keys) {
      const e = geos.get(k)
      if (!e) continue
      if (--e.refs <= 0) { e.g.dispose(); e.edges?.dispose(); geos.delete(k) }
    }
  }

  const live = new Set() // 有转动件 / 流光的实例（tick 用）
  const noRay = () => {}

  // ---------- 构建器：每个模型一份 ----------
  function builder(type, params, spec) {
    const root = new THREE.Group()
    root.name = type
    const body = new THREE.Group()
    body.scale.setScalar(MM)
    root.add(body)
    const used = new Set(), lamps = [], tintables = [], spinners = [], subs = []
    const ports = {}, anchors = {}, hooks = {}, slots = {}
    let cur = body, auxDepth = 0
    const G = (key, make) => { used.add(key); return acquire(key, make) }

    function add(entry, m, p, scale) {
      const o = new THREE.Mesh(entry.g, m)
      if (scale) o.scale.set(scale[0], scale[1], scale[2])
      o.position.set(p.x || 0, p.y || 0, p.z || 0)
      if (p.axis) o.rotation.set(...AX[p.axis])
      if (p.rx || p.ry || p.rz) o.rotation.set(p.rx || 0, p.ry || 0, p.rz || 0)
      if (p.q) o.quaternion.copy(p.q)
      o.castShadow = p.cast !== false
      o.receiveShadow = true
      if (p.aux || auxDepth) o.userData.aux = true // 附件（天线 / 线缆 / 杆 / 探头）：不计入本体尺寸和取景
      ;(p.parent || cur).add(o)
      if (p.o) {
        const l = new THREE.LineSegments(edgesOf(entry), mat.edge)
        l.raycast = noRay; l.userData.edge = true
        o.add(l)
      }
      if (p.o || p.t) tintables.push(o)
      return o
    }
    // 统一细描边（Fable ②）：未显式指定 o 的主体件（≥ 60 mm、投影件）自动描边；贴面细节（cast:false）不描
    const autoO = (p, size) => (p.o === undefined ? p.cast !== false && size >= 60 : p.o)
    const B = {
      mat, root, body, params,
      /** 盒子；p.r > 0 为倒角盒（RoundedBox，p.rs 段数）；未给 r 的大件（最短边 ≥ 150）自动按最短边 1.25% 倒角 */
      box(w, h, d, m, p = {}) {
        const mn = Math.min(w, h, d), mx = Math.max(w, h, d)
        let r = p.r ?? (p.cast !== false && mn >= 150 ? Math.min(25, mn * 0.0125) : 0)
        const q = { ...p, o: autoO(p, mx) }
        if (r > 0) {
          const rr = Math.min(r, mn / 2 - 0.01), rs = p.rs || 1
          return add(G(k2('rb', w, h, d, rr, rs), () => new RoundedBoxGeometry(w, h, d, rs, rr)), m, q)
        }
        return add(G('box', () => new THREE.BoxGeometry(1, 1, 1)), m, q, [w, h, d])
      },
      /** 圆柱（默认沿 Y；p.axis 'x'|'z'；p.taper 顶 / 底半径比；p.seg 段数；p.open 无盖） */
      cyl(r, h, m, p = {}) {
        const seg = p.seg || 20, t = p.taper ?? 1
        return add(G(k2('cy', seg, t, p.open ? 1 : 0), () => new THREE.CylinderGeometry(0.5 * t, 0.5, 1, seg, 1, !!p.open)), m, { ...p, o: autoO(p, Math.max(2 * r, h)) }, [2 * r, h, 2 * r])
      },
      sph(r, m, p = {}) {
        const seg = p.seg || 16, s = p.s || [1, 1, 1]
        return add(G(k2('sp', seg, p.half ? 1 : 0), () => new THREE.SphereGeometry(1, seg, Math.max(4, seg * 0.6 | 0), 0, Math.PI * 2, 0, p.half ? Math.PI / 2 : Math.PI)), m, p, [r * s[0], r * s[1], r * s[2]])
      },
      tor(R, t, m, p = {}) {
        const arc = p.arc ?? Math.PI * 2
        return add(G(k2('to', R, t, arc, p.seg || 32, p.tseg || 8), () => new THREE.TorusGeometry(R, t, p.tseg || 8, p.seg || 32, arc)), m, p)
      },
      /** 任意几何（make 只在缓存未命中时调用；key 必须唯一描述参数） */
      geo(key, make, m, p = {}) { return add(G(key, make), m, p) },
      lathe(key, pts, m, p = {}) { return add(G('la:' + key, () => new THREE.LatheGeometry(pts().map(([x, y]) => new THREE.Vector2(x, y)), p.seg || 32)), m, p) },
      /** 合并若干小件为一个网格（格栅、网口排、端子片、孔阵…）；list 为空时不建 */
      merged(key, list, m, p = {}) {
        const k = 'mg:' + key
        if (!geos.has(k)) { const L = list().flat().filter(Boolean); if (!L.length) return null; return add(G(k, () => merge(L)), m, p) }
        return add(G(k, () => merge(list())), m, p)
      },
      lamp(o) { o.userData.lamp = true; o.material = statusMat.stop; o.castShadow = false; lamps.push(o); const i = tintables.indexOf(o); if (i >= 0) tintables.splice(i, 1); o.children.filter((c) => c.userData.edge).forEach((c) => o.remove(c)); return o },
      flow(o, medium = 'air') { o.userData.flowMedium = medium; return o },
      spin(o, axis = 'y', speed = 6) { spinners.push({ o, axis, speed }); return o },
      /** 子组：fn 里的件都加到子组（门、转动件、执行器…）；p.axis / p.q 定向；p.aux 整组算附件；返回子组 */
      group(p = {}, fn) {
        const g = new THREE.Group()
        g.position.set(p.x || 0, p.y || 0, p.z || 0)
        if (p.axis) g.rotation.set(...AX[p.axis]); else g.rotation.set(p.rx || 0, p.ry || 0, p.rz || 0)
        if (p.q) g.quaternion.copy(p.q)
        ;(p.parent || cur).add(g)
        const prev = cur; cur = g
        if (p.part) g.userData.part = p.part // 一体机的可单独选中部分（如空压机自带的储气罐）
        if (p.aux) auxDepth++
        try { fn?.(g) } finally { cur = prev; if (p.aux) auxDepth-- }
        return g
      },
      /** 嵌入另一个库模型（单位 m 的根组），位置 mm、相对 body */
      attach(child, x = 0, y = 0, z = 0, ry = 0) {
        child.position.set(x * MM, y * MM, z * MM); child.rotation.y = ry
        root.add(child); if (!subs.includes(child)) subs.push(child); return child
      },
      port(name, pos, dir, dn = 0, medium = 'air') {
        ports[name] = { name, pos: new THREE.Vector3(...pos).multiplyScalar(MM), dir: new THREE.Vector3(...dir).normalize(), dn, medium }
      },
      anchor(name, pos) { anchors[name] = new THREE.Vector3(...pos).multiplyScalar(MM) },
      /**
       * 挂载点（编辑器 / 场景配置用，坐标 mm、本地）：
       * - kind 'surface'：水平面（层板顶面），at = [u, v]，u 沿 +X、v 沿 +Z，原点在面中心
       * - kind 'board'：竖直安装面（洞洞板 / 箱体侧面），法向 normal，u = 上 × 法向，v = 离原点的高度；原点在安装面底边中点
       * - kind 'din'：DIN 导轨，at = [u] 沿导轨（+X）离中心的距离；器件背面贴导轨前沿
       * size：[u 方向长度, v 方向长度]（din 只有长度），range：v 的允许范围（可选）
       */
      slot(name, { kind, pos, normal = [0, 0, 1], size = [0, 0], range = null, step = 0 }) {
        slots[name] = { name, kind, pos: new THREE.Vector3(...pos).multiplyScalar(MM), normal: new THREE.Vector3(...normal).normalize(),
          size: size.map((v) => v * MM), range: range && range.map((v) => v * MM), step: step * MM }
      },
      hook(name, fn) { hooks[name] = fn },
      done(meta = {}) { return finish(meta) },
    }
    B.make = (t, prm) => { const c = create(t, prm); subs.push(c); return c } // 嵌套其他模型（配电箱里的断路器、机柜里的交换机…）
    // ---------- 管路组合件（Fable ⑥）----------
    /** 通径：端面上一块深色内凹圆盘（比所在件厚 1 mm，两面各露 0.5 mm），表示管口 */
    B.bore = (od, len, at = {}) => B.cyl(Math.max(1.5, od / 2 - Math.max(1.2, od * 0.07)), len + 1, mat.slot, { seg: od > 150 ? 14 : 10, cast: false, o: false, ...at })
    /** PN16 法兰：盘 + 螺栓（DN ≥ 50 统一带螺栓）+ 通径；at.axis 'x'|'y'|'z' 或 at.q 定向，中心在 at */
    B.flange = (dn, at = {}) => {
      const f = flangeSpec(dn), t = at.t || f.t, od = pipeOD(dn)
      return B.group({ x: at.x, y: at.y, z: at.z, axis: at.axis || (at.q ? undefined : 'y'), q: at.q }, () => {
        B.cyl(f.od / 2, t, mat.steel, { seg: f.od > 400 ? 24 : f.od > 300 ? 18 : 14, o: true })
        if (dn >= 50) B.merged(k2('fbolt', dn, t), () => Array.from({ length: f.n }, (_, i) => {
          const a = (i / f.n) * PI * 2 + PI / f.n
          return gBox(Math.cos(a) * f.pcd / 2, 0, Math.sin(a) * f.pcd / 2, f.bolt * 1.4, t + f.bolt * 1.6, f.bolt * 1.4, 0, -a, 0)
        }), mat.steel)
        if (at.bore !== false) B.bore(od, t)
      })
    }
    /** 接管：从 pos 沿 dir（'+x' 等）伸出 len，末端法兰（连接面 = 端口）或螺纹六角，登记接口 */
    B.nozzle = (name, pos, dir, dn, len, opt = {}) => {
      const ax = dir[1], s = dir[0] === '-' ? -1 : 1, od = pipeOD(dn)
      const v = [0, 0, 0]; v['xyz'.indexOf(ax)] = s
      const at = (d) => ({ x: pos[0] + v[0] * d, y: pos[1] + v[1] * d, z: pos[2] + v[2] * d })
      const t = opt.flange === false ? 12 : flangeT(dn)
      B.cyl(od / 2, len - t, opt.m || mat.pipe, { axis: ax, seg: 12, ...at((len - t) / 2) })
      if (opt.flange !== false) B.flange(dn, { axis: ax, ...at(len - t / 2) })
      else { B.cyl(od * 0.62, t, mat.steel, { axis: ax, seg: 6, ...at(len - t / 2) }); B.bore(od, t, { axis: ax, ...at(len - t / 2) }) }
      const e = at(len)
      B.port(name, [e.x, e.y, e.z], v, dn, opt.medium || 'air')
    }
    B.plateTag = (w, h, p) => B.box(w, h, 1.2, mat.plate, { cast: false, ...p })

    function finish(meta) {
      for (const k of used) acquire(k, () => { throw new Error('geometry lost ' + k) }).refs++
      // 本体外廓（Fable ⑪ / Codex 11）：关门姿态、不含附件；当前包围盒：初始姿态、含附件
      hooks.door?.(false)
      root.updateMatrixWorld(true)
      const bodyBox = new THREE.Box3(), _b = new THREE.Box3()
      const expandMeshes = (box, rootObj, skipAux) => rootObj.traverse((o) => {
        if (!o.isMesh || o.userData.shadow || (skipAux && o.userData.aux)) return
        o.geometry.boundingBox || o.geometry.computeBoundingBox()
        box.union(_b.copy(o.geometry.boundingBox).applyMatrix4(o.matrixWorld))
      })
      expandMeshes(bodyBox, body, true)
      for (const c of subs) if (c.parent === root) bodyBox.union(c.userData.lib.bodyBox.clone().applyMatrix4(c.matrix))
      if (bodyBox.isEmpty()) bodyBox.set(new THREE.Vector3(), new THREE.Vector3())
      let doorOpen = !!meta.doorOpen
      hooks.door?.(doorOpen)
      root.updateMatrixWorld(true)
      const bb = new THREE.Box3()
      expandMeshes(bb, body, false)
      for (const c of subs) if (c.parent === root) bb.union(c.userData.lib.bbox.clone().applyMatrix4(c.matrix))
      if (bb.isEmpty()) bb.copy(bodyBox)
      const hasAux = (() => { let a = false; body.traverse((o) => { if (o.userData.aux) a = true }); return a })()
      // 接触阴影：只给落地设备
      if (contactShadows && (meta.shadow ?? spec.mount === 'floor')) {
        const sx = (bodyBox.max.x - bodyBox.min.x) * 1.3 + 0.06, sz = (bodyBox.max.z - bodyBox.min.z) * 1.3 + 0.06
        const sh = new THREE.Mesh(G('plane', () => new THREE.PlaneGeometry(1, 1)).g, mat.shadow)
        geos.get('plane').refs++
        sh.rotation.x = -Math.PI / 2; sh.scale.set(sx, sz, 1)
        sh.position.set((bodyBox.min.x + bodyBox.max.x) / 2, 0.003, (bodyBox.min.z + bodyBox.max.z) / 2)
        sh.userData.shadow = true; sh.raycast = noRay; sh.renderOrder = -1
        root.add(sh)
      }
      if (!anchors.label) anchors.label = new THREE.Vector3((bodyBox.min.x + bodyBox.max.x) / 2, bodyBox.max.y + Math.max(0.04, (bodyBox.max.y - bodyBox.min.y) * 0.12), (bodyBox.min.z + bodyBox.max.z) / 2)
      let tris = 0
      root.traverse((o) => { if (o.isMesh && !o.userData.shadow) { const g = o.geometry; tris += (g.index ? g.index.count : g.attributes.position.count) / 3 } })
      let status = 'stop', flowOn = false, valveOpen = 1, proxy = null
      const proxyKeys = []
      function applyProxy() {
        if (!proxy) return
        const off = status === 'offline', alarm = status === 'alarm' && !lamps.length && !inherited
        for (const o of proxy.children) {
          if (o.userData.lamp) o.material = statusMat[status]
          else o.material = off ? dimOf(o.userData.proxyBase) : alarm ? alarmOf(o.userData.proxyBase) : o.userData.proxyBase
        }
      }
      const tier = meta.tier || spec.tier
      const info = {
        type, params, mount: meta.mount || spec.mount, tier, tris: Math.round(tris),
        size: bodyBox.getSize(new THREE.Vector3()), bodyBox: bodyBox.clone(), bbox: bb.clone(), aux: hasAux ? (meta.auxNote || spec.auxNote || '附件') : '',
        budget: meta.budget || (meta.tier ? TIERS[meta.tier].budget : spec.budget),
      }
      root.userData.lib = info
      let inherited = false
      function applyMats() {
        const off = status === 'offline', alarm = status === 'alarm' && !lamps.length && !inherited
        body.traverse((o) => {
          if (!o.isMesh || o.userData.lamp) return
          let base = o.userData.baseMat ?? (o.userData.baseMat = o.material)
          if (o.userData.flowMedium) base = flowOn && !off && status !== 'stop' ? flowMat[o.userData.flowMedium] : o.userData.baseMat
          o.material = off ? dimOf(base) : alarm && tintables.includes(o) ? alarmOf(base) : base
        })
      }
      Object.assign(root, {
        ports, anchors, lamps, slots,
        /** 状态：run / unload / stop / offline / alarm。opt.inherited = 由父模型下发（无灯件不做告警染色） */
        setStatus(s, opt = {}) {
          if (!STATUSES.includes(s)) { warn(type, `未知状态 ${String(s).slice(0, 20)}`, 'status'); s = 'stop' }
          status = s; inherited = !!opt.inherited
          for (const l of lamps) l.material = statusMat[s]
          applyMats()
          hooks.status?.(s)
          for (const c of subs) c.setStatus?.(s, { inherited: true })
          applyProxy()
          return root
        },
        getStatus: () => status,
        /**
         * 远景简化模型（LOD）：本体外廓一个盒子（主体材质）+ 一块状态灯；跟随 setStatus（离线变暗、无灯件告警染色）。
         * 惰性创建、每个实例一份，dispose() 一起释放。平台用 THREE.LOD 按相机距离切换。
         */
        makeProxy() {
          if (proxy) return proxy
          root.updateMatrixWorld(true)
          const inv = root.matrixWorld.clone().invert(), rel = new THREE.Matrix4(), bx = new THREE.Box3(), sz = new THREE.Vector3()
          let best = null, bv = -1
          body.traverse((o) => {
            if (!o.isMesh || o.userData.lamp || o.userData.aux || o.userData.shadow || o.material?.transparent) return
            o.geometry.boundingBox || o.geometry.computeBoundingBox()
            bx.copy(o.geometry.boundingBox).applyMatrix4(rel.multiplyMatrices(inv, o.matrixWorld)).getSize(sz)
            const v = sz.x * sz.y * sz.z
            if (v > bv) { bv = v; best = o }
          })
          proxy = new THREE.Group(); proxy.name = type + ':proxy'
          const bb = info.bodyBox, c = bb.getCenter(new THREE.Vector3()), s3 = bb.getSize(new THREE.Vector3()).max(new THREE.Vector3(0.004, 0.004, 0.004))
          const e = acquire('box', () => new THREE.BoxGeometry(1, 1, 1)); e.refs++; proxyKeys.push('box')
          const main = new THREE.Mesh(e.g, best ? (best.userData.baseMat ?? best.material) : mat.body)
          main.userData.proxyBase = main.material
          main.position.copy(c); main.scale.copy(s3); main.castShadow = true; main.receiveShadow = true
          proxy.add(main)
          if (lamps.length) {
            const lb = new THREE.Box3()
            for (const l of lamps) { l.geometry.boundingBox || l.geometry.computeBoundingBox(); lb.union(bx.copy(l.geometry.boundingBox).applyMatrix4(rel.multiplyMatrices(inv, l.matrixWorld))) }
            const lc = lb.getCenter(new THREE.Vector3()), ls = lb.getSize(new THREE.Vector3())
            const m = Math.max(0.012, Math.min(s3.x, s3.y) * 0.12)
            const lm = new THREE.Mesh(e.g, statusMat[status]); e.refs++; proxyKeys.push('box')
            lm.position.copy(lc); lm.scale.set(Math.max(ls.x, m), Math.max(ls.y, m * 0.5), Math.max(ls.z, 0.004))
            // 贴到外廓表面外侧一点，远看不被主体盒子吃掉
            if (lc.z >= c.z) lm.position.z = Math.max(lc.z, bb.max.z + 0.002)
            lm.userData.lamp = true; lm.castShadow = false
            proxy.add(lm)
          }
          proxy.userData.lib = info
          applyProxy()
          return proxy
        },
        /** 管道流光（只有 createPipe 有效；静态管件 / 设备不带流光）；停机 / 离线时不流 */
        setFlow(on = true) { flowOn = !!on; applyMats(); return root },
        /** 门（配电箱 / 机柜 / 电控柜）：true 开；userData.lib.bbox 随之更新，size（本体外廓）不变 */
        setDoor(open = true) {
          if (!hooks.door) return root
          doorOpen = !!open; hooks.door(doorOpen)
          root.updateMatrixWorld(true)
          const nb = new THREE.Box3(); expandMeshes(nb, body, false)
          for (const c of subs) if (c.parent === root) nb.union(c.userData.lib.bbox.clone().applyMatrix4(c.matrix))
          if (!nb.isEmpty()) info.bbox.copy(nb)
          return root
        },
        getDoor: () => doorOpen,
        /** 阀门开度 0..1（球阀手柄 / 蝶阀指针 / 执行器） */
        setValve(f = 1) { valveOpen = Math.min(1, Math.max(0, +f || 0)); hooks.valve?.(valveOpen); return root },
        /** 表盘读数 0..1（机械压力表指针） */
        setReading(f = 0) { hooks.reading?.(Math.min(1, Math.max(0, +f || 0))); return root },
        getPort(name, target = new THREE.Vector3()) { const p = ports[name]; return p ? root.localToWorld(target.copy(p.pos)) : null },
        dispose() {
          for (const c of subs) c.dispose?.()
          if (proxy) { proxy.removeFromParent(); release(proxyKeys); proxyKeys.length = 0; proxy = null }
          root.removeFromParent()
          live.delete(root); instances.delete(root)
          release(used); used.clear()
          for (const g of mergedGeos) g.dispose()
        },
      })
      // 静态网格合并（3D 方案 §5 PR-10b，降绘制调用）：同一挂点（本体 / 一体机里可单独选中的部分）下、同材质、同告警染色 / 投影 / 附件标记的
      // 不动件并成一个网格，描边并成一条线。会动的件（门、转动件、指针、手柄、状态姿态——拨一下各个钩子看谁的矩阵变了）、
      // 灯件、流光、接触阴影、透明件、子模型都不动；换材质（离线变暗 / 告警染色）按并后的网格照旧走 applyMats
      const mergedGeos = []
      function mergeStatic(reading0) {
        const all = []; body.traverse((o) => all.push(o))
        root.updateMatrixWorld(true)
        const m0 = new Map(all.map((o) => [o, o.matrix.clone()])), moving = new Set()   // 自己的局部矩阵变了的才算会动（门里的件跟着门走，在门里照样合并）
        const probe = () => { root.updateMatrixWorld(true); for (const o of all) if (!o.matrix.equals(m0.get(o))) moving.add(o) }
        if (hooks.door) { hooks.door(!doorOpen); probe(); hooks.door(doorOpen) }
        if (hooks.valve) { hooks.valve(valveOpen > 0.5 ? 0 : 1); probe(); hooks.valve(valveOpen) }
        if (hooks.reading) { hooks.reading(reading0 > 0.5 ? 0 : 1); probe(); hooks.reading(reading0) }
        if (hooks.status) { hooks.status('run'); probe(); hooks.status('stop'); probe() }
        for (const sp of spinners) { sp.o.rotation[sp.axis] += 1; probe(); sp.o.rotation[sp.axis] -= 1 }
        root.updateMatrixWorld(true)
        const still = (o) => { if (moving.has(o)) return false; for (let p = o; p && p !== body; p = p.parent) if (!p.visible || p.userData.lib) return false; return true }
        const anchorOf = (o) => { let p = o.parent; while (p !== body && !p.userData.part && !moving.has(p)) p = p.parent; return p }
        const groups = new Map(), edges = new Map()
        for (const o of all) {
          if (!o.isMesh || o.userData.lamp || o.userData.flowMedium || o.userData.shadow || o.material?.transparent || !still(o) || o.matrixWorld.determinant() < 0) continue
          const a = anchorOf(o), k = [a.uuid, o.material.uuid, tintables.includes(o), o.castShadow, o.receiveShadow, !!o.userData.aux].join()
          if (!groups.has(k)) groups.set(k, { a, list: [] })
          groups.get(k).list.push(o)
        }
        const local = (o, a, keep) => {
          let g = o.geometry.index ? o.geometry.toNonIndexed() : o.geometry.clone()
          for (const n of Object.keys(g.attributes)) if (!keep.includes(n)) g.deleteAttribute(n)
          return g.applyMatrix4(a.matrixWorld.clone().invert().multiply(o.matrixWorld))
        }
        for (const { a, list } of groups.values()) {
          if (list.length < 2) continue
          const parts = list.map((o) => local(o, a, ['position', 'normal']))
          const g = mergeGeometries(parts, false)
          parts.forEach((x) => x.dispose())
          if (!g) continue
          const m = new THREE.Mesh(g, list[0].material), f = list[0]
          Object.assign(m, { castShadow: f.castShadow, receiveShadow: f.receiveShadow })
          m.userData = { baseMat: f.userData.baseMat ?? f.material, merged: list.length, aux: f.userData.aux }
          if (tintables.includes(f)) tintables.push(m)
          for (const o of list) {
            for (const l of o.children) if (l.userData.edge) { if (!edges.has(a)) edges.set(a, []); edges.get(a).push(local(l, a, ['position'])) }
            o.removeFromParent()
            const ti = tintables.indexOf(o); if (ti >= 0) tintables.splice(ti, 1)   // 拆下来的原件不再参与换材质
          }
          a.add(m); mergedGeos.push(g)
        }
        for (const [a, list] of edges) {
          const g = mergeGeometries(list, false)
          list.forEach((x) => x.dispose())
          if (!g) continue
          const l = new THREE.LineSegments(g, mat.edge)
          l.raycast = noRay; l.userData.edge = true
          a.add(l); mergedGeos.push(g)
        }
      }
      root.userData.tick = (dt) => {
        if (status !== 'run' && status !== 'unload') return
        const k = status === 'run' ? 1 : 0.35
        for (const s of spinners) s.o.rotation[s.axis] += s.speed * k * dt
      }
      if (spinners.length) live.add(root)
      instances.add(root)
      hooks.valve?.(valveOpen)
      const reading0 = Math.min(1, Math.max(0, +(params.reading ?? meta.reading ?? 0) || 0))
      hooks.reading?.(reading0) // Codex 9：初始读数
      if (mergeOn) mergeStatic(reading0)
      root.setStatus('stop')
      return root
    }
    // 构建失败回滚（Codex 2）：释放未计数的几何、已建的子模型
    B._rollback = () => {
      for (const c of subs) c.dispose?.()
      for (const k of used) { const e = geos.get(k); if (e && e.refs <= 0) { e.g.dispose(); e.edges?.dispose(); geos.delete(k) } }
    }
    return B
  }

  const instances = new Set()
  function create(type, params) {
    if (disposed) throw new Error('[twin-library] 库已 dispose，不能再创建模型')
    const spec = SPECS[type]
    if (!spec) throw new Error(`[twin-library] 未知设备类型 ${type}`)
    const p = normParams(type, spec.schema, params)
    const B = builder(type, p, spec)
    try { return BUILDERS[type](B, p, mat) } catch (e) { B._rollback(); throw e }
  }

  const lib = {
    mat, statusMat, flowMat, SPECS, create,
    get theme() { return themeName },
    get disposed() { return disposed },
    /** 切主题：只改共享材质颜色，已建模型立即跟随 */
    setTheme(name) {
      if (!THEMES[name] || disposed) return
      themeName = name; pal = THEMES[name]
      for (const m of Object.values(mat)) {
        if (m.userData.pk) m.color.set(pal[m.userData.pk])
        if (m.userData.ek) m.emissive.set(pal[m.userData.ek])
        if (m.userData.tint) m.color.copy(tintCol(m.userData.tint))
      }
      mat.edge.color.set(pal.edge); mat.edge.opacity = pal.edgeOpacity
      mat.shadow.opacity = pal.shadow
      for (const [src, d] of dimMap) tintDim(src, d)
      for (const [src, d] of alarmMap) tintAlarm(src, d)
      for (const s of STATUSES) tintStatus(s, statusMat[s])
    },
    /** 每帧调用：流光滚动、告警闪烁、风机转动。dt 秒 */
    /** false = 系统「减少动态效果」：流向短划线和风扇不动（静止的短划线仍表示有流量） */
    motion: true,
    tick(dt, t = performance.now() / 1000) {
      if (disposed) return
      if (!lib.motion) dt = 0
      for (const tx of flowTex) tx.offset.y -= dt * 0.55
      const a = 0.55 + 0.45 * Math.sin(t * 6)
      statusMat.alarm.emissiveIntensity = 0.3 + 0.8 * a
      for (const d of alarmMap.values()) d.emissiveIntensity = 0.1 + 0.35 * a
      for (const r of live) r.userData.tick(dt)
    },
    stats: () => ({ geometries: geos.size, materials: mats.size, textures: texs.size, animated: live.size, instances: instances.size }),
    /** 场景销毁：释放全部材质 / 纹理 / 几何，并把仍存活的实例从场景摘下；之后本库进入终止态（Codex 6） */
    dispose() {
      if (disposed) return
      for (const r of [...instances]) if (!instances.has(r.parent)) r.removeFromParent()
      instances.clear()
      for (const t of texs) t.dispose()
      for (const m of mats) m.dispose()
      for (const e of geos.values()) { e.g.dispose(); e.edges?.dispose() }
      texs.clear(); mats.clear(); geos.clear(); live.clear(); dimMap.clear(); alarmMap.clear()
      disposed = true
      if (_default === lib) _default = null
    },
  }
  for (const s of Object.values(SPECS)) lib[s.fn] = (p) => create(s.type, p)
  return lib
}

// ======================================================================================
// 设备定义。build(B, p, m)：B = 构建器，p = 已校验参数（mm），m = 共享材质池
// ======================================================================================

// ---------- 共用组合件 ----------
const PI = Math.PI
/** 格栅：深色底板 + 条（'h' 横条 / 'v' 竖条），面向 +Z，at 可带 rx/ry */
function grille(B, w, h, at, dir = 'h', pitch = 24) {
  const n = Math.max(3, Math.round((dir === 'h' ? h : w) / pitch))
  return B.group(at, (g) => {
    B.box(w, h, 2, B.mat.slot, { cast: false })
    B.merged(k2('gr', w, h, n, dir), () => Array.from({ length: n }, (_, i) => dir === 'h'
      ? gBox(0, -h / 2 + (i + 0.5) * h / n, 2.5, w - 8, h / n * 0.42, 3)
      : gBox(-w / 2 + (i + 0.5) * w / n, 0, 2.5, w / n * 0.42, h - 8, 3)), B.mat.body2, { cast: false })
  })
}
/** 圆表头：面向 +Z，返回指针转轴组（rz：0.75π = 零位 … -0.75π = 满量程） */
function gaugeHead(B, d, at) {
  let pivot
  B.group(at, () => {
    B.cyl(d / 2, d * 0.3, B.mat.steel, { axis: 'z', z: -d * 0.15 + 1.5, seg: 16, o: true })
    B.cyl(d * 0.45, 1.5, B.mat.face, { axis: 'z', z: 2.2, seg: 16, cast: false, o: false })
    B.merged(k2('tick', d), () => Array.from({ length: 11 }, (_, i) => {
      const a = PI * 0.75 - i * PI * 0.15, r = d * 0.36
      return xf(gQuad(0, 0, 0, d * 0.025, d * 0.08), -Math.sin(a) * r, Math.cos(a) * r, 3.1, 0, 0, a)
    }), B.mat.dark, { cast: false })
    pivot = B.group({ z: 3.4 }, () => { B.box(d * 0.03, d * 0.4, 1.2, B.mat.slot, { y: d * 0.14, cast: false }) })
    B.cyl(d * 0.04, 3, B.mat.dark, { axis: 'z', z: 3.8, seg: 8, cast: false })
  })
  return pivot
}
/** 状态灯三级（Fable ③）
 *  大件：柜顶 93~95% 高度一圈灯带（topStrip，y 由调用方按 0.94·H 给）
 *  中件：接线盒 / 执行器正面 10~15 mm 灯条（bar），不整盖染色
 *  小件：Ø3~5 mm LED 圆点（dot，半径钳在 1.5~2.5） */
function topStrip(B, w, d, y, at = {}) { return B.lamp(B.box(w + 4, 16, d + 4, B.mat.body, { y, cast: false, r: 0, o: false, ...at })) }
function bar(B, w, at, h = 12) { return B.lamp(B.box(w, h, 2.5, B.mat.body, { cast: false, r: 0, o: false, ...at })) }
function dot(B, r, at) { const rr = Math.min(2.5, Math.max(1.5, r)); return B.lamp(B.cyl(rr, 1.4, B.mat.body, { axis: 'z', seg: 10, cast: false, o: false, ...at })) }
/** 小球阀（分气块 / 排污口用）：阀体 + 手柄（手柄平行管道 = 开），axis = 管向 */
function miniValve(B, od, at, axis = 'y') {
  return B.group(at, () => {
    B.sph(od * 0.85, B.mat.func, { seg: 10 })
    B.cyl(od * 0.55, od * 2.4, B.mat.steel, { axis, seg: 6 })
    if (axis === 'y') { B.cyl(od * 0.15, od * 0.8, B.mat.steel, { axis: 'z', z: od * 0.9, seg: 6 }); B.box(od * 0.5, od * 2.4, 4, B.mat.dark, { z: od * 1.3, y: od * 0.9 }) }
    else { B.cyl(od * 0.15, od * 0.8, B.mat.steel, { y: od * 0.9, seg: 6 }); B.box(axis === 'x' ? od * 2.4 : od * 0.5, 4, axis === 'z' ? od * 2.4 : od * 0.5, B.mat.dark, { y: od * 1.3, [axis]: od * 0.9 }) }
  })
}
/** 六角螺纹接头（沿 axis） */
const hexEnd = (B, od, len, at, axis = 'x') => B.cyl(od * 0.62, len, B.mat.steel, { axis, seg: 6, ...at })

// ======================= 空压站 =======================
def('screwCompressor', { label: '螺杆空压机', cat: '空压站', mount: 'floor', tier: 'l', desc: '封闭钣金柜：门缝把手、控制屏 + 急停、侧面散热格栅、顶部方形排风口；柜顶 94% 高度一圈灯带' },
  { width: [1400, 600, 3500], depth: [1000, 500, 2500], height: [1500, 800, 2500], outletDn: [40, 15, 150], screen: [true, 'bool'] },
  (B, p, m) => {
    const { width: W, depth: D, height: H } = p, base = 80, Hb = H - base, fz = D / 2 + 1.5
    B.box(W + 30, base, D + 30, m.dark, { y: base / 2, r: 6 })
    B.box(W, Hb, D, m.body, { y: base + Hb / 2, r: 14, rs: 2, o: true })
    for (const x of [-W * 0.08, W * 0.17]) B.box(6, Hb * 0.82, 3, m.dark, { x, y: base + Hb * 0.5, z: fz, cast: false })
    for (const x of [-W * 0.08 - 26, W * 0.17 - 26]) B.box(16, 120, 18, m.dark, { x, y: base + Hb * 0.5, z: fz + 7, r: 4 })
    grille(B, W * 0.3, Hb * 0.38, { x: -W * 0.3, y: base + Hb * 0.33, z: fz })
    B.plateTag(W * 0.13, 60, { x: -W * 0.3, y: base + Hb * 0.68, z: fz })
    const px = W * 0.33, py = base + Hb * 0.62
    B.box(W * 0.25, Hb * 0.28, 30, m.dark, { x: px, y: py, z: D / 2 + 15, r: 6 })
    if (p.screen) B.box(W * 0.17, Hb * 0.11, 4, m.screen, { x: px, y: py + Hb * 0.05, z: D / 2 + 31, cast: false })
    for (const dx of [-0.08, -0.04]) B.cyl(15, 12, m.steel, { axis: 'z', x: px + W * dx, y: py - Hb * 0.075, z: D / 2 + 34, seg: 12 })
    B.cyl(26, 14, m.func, { axis: 'z', x: px + W * 0.06, y: py - Hb * 0.075, z: D / 2 + 34, seg: 16 }) // 急停：中性深色，不和告警红冲突
    B.sph(30, m.func, { x: px + W * 0.06, y: py - Hb * 0.075, z: D / 2 + 44, s: [1, 1, 0.45], seg: 12 })
    for (const s of [-1, 1]) grille(B, D * 0.66, Hb * 0.5, { x: s * (W / 2 + 1.5), y: base + Hb * 0.48, ry: s * PI / 2 })
    B.box(W * 0.44, 70, D * 0.62, m.body2, { x: -W * 0.17, y: H + 35, r: 10, o: true })
    grille(B, W * 0.4, D * 0.56, { x: -W * 0.17, y: H + 71, rx: -PI / 2 }, 'h', 30)
    B.nozzle('out', [W / 2, H * 0.74, -D * 0.25], '+x', p.outletDn, 170)
    topStrip(B, W, D, H * 0.94)
    return B.done()
  })

def('pistonCompressor', { label: '活塞式空压机', cat: '空压站', mount: 'floor', tier: 'l', desc: '卧式罐 + 外露带散热翅片的气缸（V 型）、大皮带罩、电机、轮子、压力开关；压力开关正面一颗 LED 状态灯' },
  { tankLength: [900, 400, 2200], tankDiameter: [360, 200, 800], cylinders: [2, 1, 3, 'int'], outletDn: [15, 8, 40] },
  (B, p, m) => {
    const L = p.tankLength, D = p.tankDiameter, r = D / 2, y0 = r + 120
    B.cyl(r, L - D * 0.5, m.body, { axis: 'x', y: y0, seg: 20, o: true })
    for (const s of [-1, 1]) B.sph(r, m.body, { x: s * (L / 2 - D * 0.25), y: y0, s: [0.5, 1, 1], seg: 12 })
    // 轮子（-x）+ 支脚（+x）
    for (const s of [-1, 1]) {
      B.cyl(85, 42, m.dark, { axis: 'z', x: -L * 0.3, y: 85, z: s * (r + 30), seg: 12 })
      B.cyl(34, 50, m.steel, { axis: 'z', x: -L * 0.3, y: 85, z: s * (r + 30), seg: 8 })
      B.box(40, y0 - r * 0.6, 40, m.body2, { x: L * 0.32, y: (y0 - r * 0.6) / 2 + 10, z: s * r * 0.55 })
      B.box(70, 20, 70, m.dark, { x: L * 0.32, y: 10, z: s * r * 0.55 })
    }
    B.cyl(12, (r + 30) * 2, m.steel, { axis: 'z', x: -L * 0.3, y: 85, seg: 6 })
    B.box(40, y0 - 85, 30, m.body2, { x: -L * 0.3, y: (y0 + 85) / 2 - r * 0.3, z: 0 })
    // 推把
    for (const s of [-1, 1]) B.cyl(11, 220, m.dark, { axis: 'x', x: -L / 2 - 40, y: y0 + r * 0.55, z: s * r * 0.45, seg: 6 })
    B.cyl(14, r * 0.9 + 22, m.dark, { axis: 'z', x: -L / 2 - 150, y: y0 + r * 0.55, seg: 8 })
    // 台板
    const top = y0 + r + 30
    for (const x of [-L * 0.22, L * 0.22]) B.box(60, 40, D * 0.6, m.body2, { x, y: top - 20 })
    B.box(L * 0.68, 14, D * 0.95, m.steel, { y: top + 7 })
    const pt = top + 14, px = -L * 0.12, cy = pt + 80
    // 曲轴箱 + 气缸（翅片）
    B.box(210, 160, 190, m.func, { x: px, y: pt + 80, r: 12, o: true })
    const angs = p.cylinders === 1 ? [0] : p.cylinders === 2 ? [0.62, -0.62] : [0.8, 0, -0.8]
    const cr = Math.min(70, D * 0.2)
    for (const a of angs) B.group({ x: px, y: pt + 150, rz: a }, () => {
      B.cyl(cr * 0.68, 150, m.func, { y: 75, seg: 12 })
      B.merged(k2('fins', cr), () => Array.from({ length: 5 }, (_, i) => gCyl(0, 38 + i * 20, 0, cr, 6, 'y', 10)), m.func)
      B.box(cr * 2.1, 46, cr * 2.1, m.body2, { y: 160, r: 6, o: true })
      B.cyl(cr * 0.5, 30, m.dark, { y: 196, seg: 10 }) // 进气滤清器
    })
    // 电机（轴向 z）
    const mx = L * 0.2, my = pt + 120, mr = Math.min(115, D * 0.34)
    B.cyl(mr, 300, m.func, { axis: 'z', x: mx, y: my, z: -20, seg: 16, o: true })
    B.merged(k2('mfin', mr, mx, my), () => Array.from({ length: 8 }, (_, i) => {
      const a = (i / 8) * PI * 2
      return gBox(mx + Math.cos(a) * mr, my + Math.sin(a) * mr, -20, 10, 10, 270, 0, 0, a)
    }), m.func)
    B.cyl(mr + 6, 60, m.dark, { axis: 'z', x: mx, y: my, z: -190, seg: 16 })
    B.box(90, 50, 110, m.body2, { x: mx, y: my + mr + 20, z: -20 })
    B.box(mr * 1.6, my - mr - pt + 10, 140, m.body2, { x: mx, y: (my - mr + pt) / 2, z: -20 })
    // 皮带罩（正面大扁圆护罩）
    const R1 = Math.min(170, D * 0.46), R2 = mr * 0.62, gz = D * 0.5 + 10, gy = cy + 40
    B.geo(k2('belt', px, mx, R1, R2), () => {
      const s = new THREE.Shape()
      s.absarc(mx, 0, R2, -PI / 2, PI / 2, false); s.lineTo(px, R1); s.absarc(px, 0, R1, PI / 2, PI * 1.5, false); s.closePath()
      return new THREE.ExtrudeGeometry(s, { depth: 50, bevelEnabled: true, bevelThickness: 5, bevelSize: 5, bevelSegments: 1, curveSegments: 7 })
    }, m.body, { y: gy, z: gz, o: true })
    B.merged(k2('beltslot', px, mx, R1), () => Array.from({ length: 5 }, (_, i) => gQuad(px + (i - 2) * R1 * 0.28, 0, 0, R1 * 0.1, R1 * 1.1)), m.slot, { y: gy, z: gz + 56, cast: false })
    // 压力开关（状态灯）+ 表 + 安全阀 + 出口阀
    const sx = -L * 0.38, sy = y0 + r + 40
    B.cyl(12, 60, m.steel, { x: sx, y: y0 + r + 10, seg: 8 })
    B.box(80, 70, 60, m.dark, { x: sx, y: sy + 35, r: 0, o: true })
    dot(B, 2.5, { x: sx + 26, y: sy + 56, z: 30.8 })
    gaugeHead(B, 63, { x: sx + 80, y: sy + 40, z: 30 })
    B.cyl(10, 50, m.steel, { x: sx + 80, y: sy + 5, z: 10, seg: 8 })
    B.cyl(14, 50, m.func, { x: sx - 60, y: sy + 10, seg: 10 })
    B.cyl(9, 22, m.dark, { x: sx - 60, y: sy + 45, seg: 8 })
    const od = pipeOD(p.outletDn)
    miniValve(B, od, { x: -L * 0.3, y: y0 + r + od, z: r * 0.6 }, 'z')
    B.port('out', [-L * 0.3, y0 + r + od, r * 0.6 + od * 1.3], [0, 0, 1], p.outletDn)
    B.cyl(8, 60, m.steel, { y: y0 - r - 20, seg: 8 })
    B.box(30, 6, 12, m.dark, { x: 12, y: y0 - r - 40 })
    return B.done()
  })

def('oilFreeCompressor', { label: '无油静音空压机（一体机）', cat: '空压站', mount: 'floor', tier: 'l', desc: '小型一体机：卧式储气罐在下，电机 + 无油活塞泵组（双缸头、进气消音器）骑在罐上方，罐和机是一体；压力开关盒正面两块表（罐压 / 出口）+ 调压旋钮 + 快插出口，提手、两轮 + 橡胶脚；压力开关一颗 LED 状态灯。罐体部分标 part=tank，可单独选中' },
  { tankLength: [400, 250, 1200], tankDiameter: [190, 120, 500], motors: [1, 1, 2, 'int'], outletDn: [8, 6, 20] },
  (B, p, m) => {
    const L = p.tankLength, D = p.tankDiameter, r = D / 2, y0 = r + 38
    // 储气罐（part=tank）：筒体 + 两端封头 + 排水阀 + 安全阀
    B.group({ part: 'tank' }, () => {
      B.cyl(r, L - D * 0.5, m.body, { axis: 'x', y: y0, seg: 22, o: true })
      for (const s of [-1, 1]) B.sph(r, m.body, { x: s * (L / 2 - D * 0.25), y: y0, s: [0.5, 1, 1], seg: 14 })
      B.cyl(7, 26, m.steel, { y: y0 - r - 10, x: L * 0.08, seg: 8 })
      B.box(22, 5, 9, m.dark, { x: L * 0.08 + 9, y: y0 - r - 22 })
      B.plateTag(L * 0.32, D * 0.32, { x: -L * 0.12, y: y0 - r * 0.05, z: r + 0.8 })
    })
    B.anchor('tank', [-L * 0.12, y0 + r * 0.2, r])
    // 两轮（-x）+ 橡胶脚（+x）+ 支架
    for (const s of [-1, 1]) {
      B.cyl(34, 20, m.dark, { axis: 'z', x: -L * 0.36, y: 34, z: s * (r * 0.72), seg: 14 })
      B.cyl(14, 22, m.steel, { axis: 'z', x: -L * 0.36, y: 34, z: s * (r * 0.72), seg: 8 })
      B.box(26, 16, 26, m.dark, { x: L * 0.36, y: 8, z: s * r * 0.6 })
      B.box(16, y0 - r * 0.7 - 16, 16, m.body2, { x: L * 0.36, y: 16 + (y0 - r * 0.7 - 16) / 2, z: s * r * 0.6 })
    }
    B.box(14, y0 - r * 0.6 - 34, 14, m.body2, { x: -L * 0.36, y: 34 + (y0 - r * 0.6 - 34) / 2 })
    // 罐上鞍座 + 底板
    const top = y0 + r
    for (const x of [-L * 0.2, L * 0.12]) B.box(36, 22, D * 0.62, m.body2, { x, y: top - 4 })
    B.box(L * 0.56, 8, D * 0.78, m.body2, { x: -L * 0.04, y: top + 11 })
    const pt = top + 15
    // 电机 + 泵（每台：电机横卧沿 z，两端各一个无油缸头 + 进气消音器）
    const mr = Math.min(62, D * 0.33), ml = Math.min(D * 0.9, 150)
    const mxs = p.motors === 1 ? [-L * 0.06] : [-L * 0.2, L * 0.1]
    for (const mx of mxs) {
      const my = pt + mr + 6
      B.cyl(mr, ml, m.func, { axis: 'z', x: mx, y: my, seg: 18, o: true })
      B.merged(k2('ofmfin', mr, ml), () => Array.from({ length: 6 }, (_, i) => gCyl(0, 0, -ml * 0.36 + i * ml * 0.144, mr + 3, 4, 'z', 18)), m.func, { x: mx, y: my })
      for (const s of [-1, 1]) {
        const cx = mx + s * (mr + 18)
        B.box(34, mr * 1.5, 46, m.steel, { x: cx, y: pt + mr * 0.75 + 4, r: 4, o: true }) // 缸体
        B.box(44, 16, 56, m.dark, { x: cx, y: pt + mr * 1.5 + 12, r: 3, o: true })      // 缸头
        B.cyl(11, 22, m.dark, { x: cx, y: pt + mr * 1.5 + 31, seg: 10 })                 // 进气消音器
      }
      B.box(mr * 1.2, 10, ml * 0.5, m.body2, { x: mx, y: pt + 3 })
    }
    // 提手（沿 x，横跨电机上方）
    const hy = pt + mr * 2 + 52
    for (const x of [-L * 0.34, L * 0.24]) B.cyl(7, hy - top, m.dark, { x, y: top + (hy - top) / 2, z: -D * 0.18, seg: 8 })
    B.cyl(9, L * 0.58 + 14, m.dark, { axis: 'x', x: -L * 0.05, y: hy, z: -D * 0.18, seg: 8 })
    // 压力开关盒（+x 端）：罐压表 + 出口表 + 调压旋钮 + 快插出口（状态 LED）
    const sx = L * 0.36, sy = pt + 40
    B.cyl(9, 40, m.steel, { x: sx, y: top + 10, seg: 8 })
    B.box(86, 74, 62, m.dark, { x: sx, y: sy, r: 4, o: true })
    dot(B, 2.5, { x: sx + 30, y: sy + 28, z: 31.2 })
    const g1 = gaugeHead(B, 40, { x: sx - 22, y: sy + 6, z: 34 })
    gaugeHead(B, 34, { x: sx + 22, y: sy + 2, z: 34 })
    B.hook('reading', (f) => { g1.rotation.z = PI * 0.75 - f * PI * 1.5 })
    B.cyl(12, 14, m.dark, { axis: 'x', x: sx + 50, y: sy + 8, seg: 10 })   // 调压旋钮（侧面）
    B.cyl(6, 30, m.steel, { x: sx - 34, y: sy + 50, seg: 8 })                // 安全阀
    B.cyl(8, 10, m.dark, { x: sx - 34, y: sy + 68, seg: 8 })
    const od = pipeOD(p.outletDn), oy = sy - 26
    B.cyl(od * 0.62, 26, m.steel, { axis: 'z', x: sx + 18, y: oy, z: 31 + 13, seg: 6 })
    B.cyl(od * 0.75, 16, m.func, { axis: 'z', x: sx + 18, y: oy, z: 31 + 34, seg: 10 }) // 快插母座
    B.port('out', [sx + 18, oy, 31 + 42], [0, 0, 1], p.outletDn)
    B.anchor('label', [0, hy + 40, 0])
    return B.done()
  })

def('airTank', { label: '立式储气罐', cat: '空压站', mount: 'floor', tier: 'l', desc: '椭圆封头（不是平顶）、三支腿、顶部安全阀、正面压力表、底部排污阀、进出口法兰、手孔、铭牌；静态容器不带运行灯带（告警时罐体染色闪烁）' },
  { diameter: [800, 300, 2500], height: [2000, 600, 6000], legHeight: [300, 100, 800], legs: [3, 3, 4, 'int'], inlets: [0, 0, 8, 'int'], inletDn: [50, 15, 200], outletDn: [50, 15, 200], reading: [0.6, 0, 1] },
  (B, p, m) => {
    const D = p.diameter, R = D / 2, H = p.height, hh = D / 4, y0 = p.legHeight
    B.lathe(k2('tank', R, H), () => {
      const pts = []
      for (let i = 0; i <= 5; i++) { const t = (i / 5) * PI / 2; pts.push([Math.max(0.01, R * Math.sin(t)), hh * (1 - Math.cos(t))]) }
      for (let i = 0; i <= 5; i++) { const t = (i / 5) * PI / 2; pts.push([Math.max(0.01, R * Math.cos(t)), H - hh + hh * Math.sin(t)]) }
      return pts
    }, m.body, { y: y0, seg: 28, o: true, t: true })
    for (const y of [y0 + hh, y0 + H - hh]) B.cyl(R + 2, 10, m.steel, { y, seg: 28, open: true, cast: false, o: false })
    for (let i = 0; i < p.legs; i++) {
      const a = PI / 2 + PI / p.legs + (i * PI * 2) / p.legs, x = Math.cos(a) * R * 0.72, z = Math.sin(a) * R * 0.72
      const lh = y0 + hh * 0.5
      B.box(Math.max(50, D * 0.07), lh, Math.max(50, D * 0.07), m.body2, { x, y: lh / 2, z, ry: -a, r: 0 })
      B.box(D * 0.17, 14, D * 0.17, m.body2, { x, y: 7, z, ry: -a })
    }
    const top = y0 + H
    B.cyl(18, 60, m.steel, { y: top + 20, seg: 10 })
    B.cyl(34, 80, m.func, { y: top + 80, seg: 14, o: true })
    B.cyl(22, 40, m.dark, { y: top + 140, seg: 12 })
    B.cyl(8, 60, m.steel, { y: top + 100, x: 50, axis: 'x', seg: 8 })
    const gd = Math.min(160, Math.max(100, D * 0.16)), gy = y0 + H * 0.6
    B.cyl(10, 80, m.steel, { axis: 'z', y: gy, z: R + 30, seg: 8 })
    const needle = gaugeHead(B, gd, { y: gy, z: R + 70 + gd * 0.15 })
    B.hook('reading', (f) => { needle.rotation.z = PI * 0.75 - f * PI * 1.5 })
    B.cyl(D * 0.09, 40, m.steel, { axis: 'z', y: y0 + H * 0.22, z: R - 4, seg: 16 })
    B.cyl(D * 0.07, 14, m.dark, { axis: 'z', y: y0 + H * 0.22, z: R + 20, seg: 16 })
    B.box(D * 0.24, D * 0.15, 6, m.body2, { y: y0 + H * 0.42, z: R + 4 })
    B.plateTag(D * 0.2, D * 0.12, { y: y0 + H * 0.42, z: R + 8 })
    // inlets = 0：一个进口 in；≥ 1：in1…inN 沿罐身左侧上下排开（自动图几台空压机各接一个进口）
    if (!p.inlets) B.nozzle('in', [-R + 10, y0 + H * 0.3, 0], '-x', p.inletDn, 150)
    const span = Math.min(0.6, 0.13 * (p.inlets - 1))   // 相邻进口约 0.13 H（2 m 罐 ≈ 260 mm，DN50 法兰 165 mm 不打架），最多铺到 0.6 H
    for (let i = 0; i < p.inlets; i++) B.nozzle(`in${i + 1}`, [-R + 10, y0 + H * (0.15 + (span * i) / Math.max(1, p.inlets - 1)), 0], '-x', p.inletDn, 150)
    B.nozzle('out', [R - 10, y0 + H * 0.78, 0], '+x', p.outletDn, 150)
    const vy = Math.max(45, y0 * 0.4)
    B.cyl(12, y0 - vy + 10, m.pipe, { y: (y0 + vy) / 2, seg: 8 })
    miniValve(B, 18, { y: vy }, 'y')
    B.port('drain', [0, vy - 25, 0], [0, -1, 0], 15)
    return B.done()
  })

def('refrigeratedDryer', { label: '冷冻式干燥机', cat: '空压站', mount: 'floor', tier: 'l', desc: '比螺杆机矮小的方盒：正面露点表面板 + 百叶、侧面冷凝器大格栅、进出口在顶后并排、底部排水；柜顶 94% 高度灯带' },
  { width: [520, 300, 2000], depth: [760, 400, 2000], height: [900, 500, 2000], dn: [40, 15, 200] },
  (B, p, m) => {
    const { width: W, depth: D, height: H, dn } = p, base = 60
    B.box(W + 24, base, D + 24, m.dark, { y: base / 2, r: 5 })
    B.box(W, H - base, D, m.body, { y: base + (H - base) / 2, r: 12, rs: 2, o: true })
    const fz = D / 2 + 1.5
    grille(B, W * 0.7, H * 0.32, { y: base + H * 0.24, z: fz }, 'h', 20)
    B.box(W * 0.56, H * 0.17, 26, m.dark, { y: H * 0.68, z: D / 2 + 13, r: 6 })
    B.box(W * 0.26, H * 0.08, 4, m.screen, { x: -W * 0.1, y: H * 0.69, z: D / 2 + 27, cast: false })
    for (const dx of [0.12, 0.2]) B.cyl(12, 10, m.steel, { axis: 'z', x: W * dx, y: H * 0.68, z: D / 2 + 29, seg: 10 })
    B.plateTag(W * 0.3, 40, { y: H * 0.5, z: fz })
    grille(B, D * 0.72, H * 0.6, { x: W / 2 + 1.5, y: base + H * 0.42, ry: PI / 2 }, 'v', 18)
    grille(B, D * 0.4, H * 0.3, { x: -W / 2 - 1.5, y: base + H * 0.3, ry: -PI / 2 }, 'h', 20)
    B.nozzle('in', [-W * 0.22, H, -D * 0.28], '+y', dn, 110)
    B.nozzle('out', [W * 0.22, H, -D * 0.28], '+y', dn, 110)
    B.cyl(8, 70, m.pipe, { axis: 'z', x: W * 0.3, y: base + 30, z: -D / 2 - 35, seg: 8 })
    B.port('drain', [W * 0.3, base + 30, -D / 2 - 70], [0, 0, -1], 10, 'water')
    topStrip(B, W, D, H * 0.94)
    return B.done()
  })

def('adsorptionDryer', { label: '吸附式干燥机', cat: '空压站', mount: 'floor', tier: 'l', desc: '双塔 + 上下阀组管路 + 消声器 + 控制箱（控制箱正面 12 mm 灯条）' },
  { towerDiameter: [220, 120, 800], height: [1500, 700, 3500], dn: [40, 15, 150] },
  (B, p, m) => {
    const Dt = p.towerDiameter, R = Dt / 2, H = p.height, sp = Dt * 0.78, od = pipeOD(p.dn)
    B.box(sp * 2 + Dt + 120, 60, Dt + 200, m.dark, { y: 30, r: 5 })
    const t0 = 260, th = H - t0 - 260
    for (const s of [-1, 1]) {
      B.cyl(R, th, m.body, { x: s * sp, y: t0 + th / 2, seg: 18, o: true })
      for (const e of [0, 1]) B.sph(R, m.body, { x: s * sp, y: e ? t0 + th : t0, s: [1, e ? 0.45 : -0.45, 1], seg: 12, half: true })
      B.cyl(R * 0.3, t0 - 60, m.body2, { x: s * sp, y: 60 + (t0 - 60) / 2, seg: 8 })
      gaugeHead(B, 60, { x: s * sp, y: t0 + th * 0.8, z: R + 22 })
      B.cyl(od * 0.4, 20, m.steel, { axis: 'z', x: s * sp, y: t0 + th * 0.8, z: R + 4, seg: 6 })
    }
    const yt = H - 110, yb = 170
    for (const y of [yt, yb]) {
      B.cyl(od / 2, sp * 2 + 120, m.pipe, { axis: 'x', y, seg: 12 })
      for (const s of [-1, 1]) B.cyl(od / 2, Math.abs(y - (y === yt ? t0 + th : t0)) + 30, m.pipe, { x: s * sp, y: (y + (y === yt ? t0 + th : t0)) / 2, seg: 10 })
    }
    for (const s of [-1, 1]) {
      B.box(od * 1.8, od * 1.4, od * 1.6, m.func, { x: s * sp * 0.5, y: yb, r: 0, o: true })
      B.cyl(od * 0.6, od * 1.3, m.dark, { x: s * sp * 0.5, y: yb + od * 1.4, seg: 10 })
      B.cyl(od * 0.55, 140, m.dark, { x: s * sp * 0.5, y: yb - 100, z: od * 1.2, seg: 10 })
      B.box(od * 1.4, od * 1.1, od * 1.2, m.func, { x: s * sp * 0.5, y: yt, r: 0 })
    }
    for (const s of [-1, 1]) { const x = s * (sp + 60); B.cyl(od * 0.62, 12, m.steel, { axis: 'x', x: x - s * 6, y: s < 0 ? yb : yt, seg: 6 }); B.bore(od, 12, { axis: 'x', x: x - s * 6, y: s < 0 ? yb : yt }) }
    const cw = Math.max(200, sp * 0.9)
    B.box(cw, 260, 120, m.body, { y: H * 0.5, z: R + 80, r: 6, o: true })
    B.box(cw * 0.5, 60, 4, m.screen, { y: H * 0.5 + 30, z: R + 141, cast: false })
    B.box(30, 260, 40, m.body2, { y: H * 0.5, z: R + 10 })
    bar(B, cw * 0.4, { y: H * 0.5 + 90, z: R + 141.5 })
    B.port('in', [-sp - 60, yb, 0], [-1, 0, 0], p.dn)
    B.port('out', [sp + 60, yt, 0], [1, 0, 0], p.dn)
    return B.done()
  })

def('lineFilter', { label: '管道过滤器', cat: '空压站', mount: 'inline', tier: 'm', desc: '头座 + 滤筒（筒径 ≈ 头部宽 90%）+ 卡箍环 + 底部排污凸台 + 自动排水；顶部压差指示（无灯，告警时染色）' },
  { dn: [25, 8, 100], bowlLength: [280, 100, 900] },
  (B, p, m) => {
    const od = pipeOD(p.dn), hw = Math.max(70, od * 2.6), hh = hw * 0.62, L = p.bowlLength, rb = hw * 0.45
    B.box(hw, hh, hw * 0.9, m.func, { r: 6, o: true })
    for (const s of [-1, 1]) { hexEnd(B, od, hw * 0.35, { x: s * hw * 0.62 }); B.bore(od, hw * 0.35, { axis: 'x', x: s * hw * 0.62 }); B.port(s < 0 ? 'in' : 'out', [s * hw * 0.8, 0, 0], [s, 0, 0], p.dn) }
    B.cyl(rb * 1.04, 26, m.dark, { y: -hh / 2 - 13, seg: 20 })
    B.cyl(rb, L, m.body, { y: -hh / 2 - 26 - L / 2, seg: 20, o: true, t: true })
    const yb = -hh / 2 - 26 - L
    B.sph(rb, m.body, { y: yb, s: [1, -0.35, 1], seg: 16, half: true, t: true })
    B.cyl(rb * 0.34, 22, m.func, { y: yb - rb * 0.35 - 6, seg: 12, o: true }) // 排污凸台
    B.cyl(rb * 0.16, 40, m.dark, { y: yb - rb * 0.35 - 37, seg: 8 })
    B.cyl(hw * 0.16, 14, m.steel, { y: hh / 2 + 7, seg: 12 })
    B.cyl(hw * 0.12, 14, m.face, { y: hh / 2 + 20, seg: 12, t: true })
    return B.done()
  })

def('regulatorFilter', { label: '调压过滤器', cat: '空压站', mount: 'inline', tier: 'm', desc: '方阀体 + 顶部调压旋钮（滚花）+ 正面压力表 + 下挂滤杯（护罩 + 观察窗）' },
  { dn: [15, 6, 50], reading: [0.55, 0, 1] },
  (B, p, m) => {
    const od = pipeOD(p.dn), s = Math.max(0.8, od / 21.3), bw = 62 * s
    B.box(bw, bw, bw, m.func, { r: 5, o: true })
    for (const k of [-1, 1]) { hexEnd(B, od, bw * 0.35, { x: k * bw * 0.66 }); B.bore(od, bw * 0.35, { axis: 'x', x: k * bw * 0.66 }); B.port(k < 0 ? 'in' : 'out', [k * bw * 0.84, 0, 0], [k, 0, 0], p.dn) }
    B.cyl(bw * 0.4, bw * 0.45, m.body, { y: bw / 2 + bw * 0.22, seg: 16, taper: 0.8, o: true })
    B.cyl(bw * 0.34, bw * 0.4, m.dark, { y: bw / 2 + bw * 0.62, seg: 12 })
    B.merged(k2('knurl', bw), () => Array.from({ length: 10 }, (_, i) => {
      const a = (i / 10) * PI * 2
      return gBox(Math.cos(a) * bw * 0.34, 0, Math.sin(a) * bw * 0.34, bw * 0.06, bw * 0.38, bw * 0.06, 0, -a, 0)
    }), m.dark, { y: bw / 2 + bw * 0.62 })
    const nd = gaugeHead(B, bw * 0.82, { z: bw / 2 + bw * 0.25 + 4, y: 0 })
    B.cyl(bw * 0.08, bw * 0.12, m.steel, { axis: 'z', z: bw / 2 + 4, seg: 8 })
    B.hook('reading', (f) => { nd.rotation.z = PI * 0.75 - f * PI * 1.5 })
    B.cyl(bw * 0.44, bw * 0.16, m.dark, { y: -bw / 2 - bw * 0.08, seg: 16 })
    B.cyl(bw * 0.36, bw * 1.5, m.body2, { y: -bw / 2 - bw * 0.16 - bw * 0.75, seg: 16, o: true })
    B.box(bw * 0.14, bw * 1.1, 2, m.glass, { y: -bw / 2 - bw * 0.16 - bw * 0.72, z: bw * 0.36, cast: false })
    B.box(bw * 0.1, bw * 1.0, 1, m.face, { y: -bw / 2 - bw * 0.16 - bw * 0.72, z: bw * 0.35, cast: false })
    B.cyl(bw * 0.1, bw * 0.3, m.dark, { y: -bw * 2.3, seg: 8 })
    return B.done()
  })

def('manifold', { label: '分气块', cat: '空压站', mount: 'inline', tier: 'm', desc: '方截面长块，端部进气，顶部一排出口各带小球阀，背面安装板' },
  { outlets: [4, 2, 12, 'int'], dn: [15, 8, 50], inletDn: [25, 8, 100], valves: [true, 'bool'], pitch: [0, 0, 300], section: [0, 0, 200] },
  (B, p, m) => {
    // pitch / section = 0 按通径自动；小分气块（1 进 4 出 2 分牙）按实物填
    const od = pipeOD(p.dn), s = p.section || 40 + pipeOD(p.inletDn) * 0.9, pitch = p.pitch || Math.max(50, od * 2.8), L = pitch * p.outlets + s * 1.2
    B.box(L, s, s, m.func, { r: 3, o: true })
    hexEnd(B, pipeOD(p.inletDn), 40, { x: -L / 2 - 18 }); B.bore(pipeOD(p.inletDn), 40, { axis: 'x', x: -L / 2 - 18 })
    B.port('in', [-L / 2 - 38, 0, 0], [-1, 0, 0], p.inletDn)
    B.cyl(s * 0.32, 18, m.steel, { axis: 'x', x: L / 2 + 9, seg: 6 })
    for (let i = 0; i < p.outlets; i++) {
      const x = -L / 2 + s * 0.6 + pitch * (i + 0.5)
      if (!p.valves) { // 无阀：顶面只有内螺纹口凸台（接变送器 / 压力表 / 球阀）
        B.cyl(od * 0.75, 6, m.func, { x, y: s / 2 + 3, seg: 10 }); B.bore(od, 6, { x, y: s / 2 + 3.5 })
        B.port('out' + (i + 1), [x, s / 2 + 6, 0], [0, 1, 0], p.dn)
        continue
      }
      B.cyl(od * 0.45, 30, m.pipe, { x, y: s / 2 + 15, seg: 8 })
      miniValve(B, od, { x, y: s / 2 + 30 + od * 1.2 })
      B.cyl(od * 0.6, 22, m.steel, { x, y: s / 2 + 30 + od * 2.6 + 11, seg: 6 })
      B.port('out' + (i + 1), [x, s / 2 + 30 + od * 2.6 + 22, 0], [0, 1, 0], p.dn)
    }
    for (const x of [-L * 0.32, L * 0.32]) B.box(50, s * 1.8, 6, m.body2, { x, z: -s / 2 - 3 })
    return B.done()
  })

def('pressureTransmitter', { label: '压力变送器', cat: '空压站', mount: 'tap', tier: 's', desc: '螺纹 + 六角 + 不锈钢圆柱体，顶部赫斯曼方插头（din）或圆表头带屏（display）' },
  { style: ['din', ['din', 'display']], bodyDiameter: [27, 18, 60] },
  (B, p, m) => {
    const r = p.bodyDiameter / 2
    B.cyl(7, 14, m.steel, { y: 7, seg: 8 })
    B.cyl(r * 0.95, 14, m.steel, { y: 21, seg: 6 })
    B.cyl(r, 80, m.steel, { y: 28 + 40, seg: 16, o: true })
    if (p.style === 'din') {
      B.box(30, 30, 30, m.dark, { y: 108 + 15, o: true })
      B.cyl(5, 8, m.steel, { axis: 'z', y: 123, z: 16, seg: 8 })
      B.cyl(8, 22, m.dark, { axis: 'x', x: -24, y: 118, seg: 8 })
    } else {
      B.cyl(8, 16, m.steel, { y: 116, seg: 8 })
      B.cyl(40, 34, m.body, { axis: 'z', y: 160, seg: 20, o: true })
      B.cyl(30, 2, m.screen, { axis: 'z', y: 160, z: 18, seg: 16, cast: false })
      B.cyl(7, 20, m.dark, { axis: 'x', x: 46, y: 160, seg: 8 })
    }
    B.port('process', [0, 0, 0], [0, -1, 0], 8)
    return B.done()
  })

def('pressureGauge', { label: '机械压力表', cat: '空压站', mount: 'tap', tier: 's', desc: '圆盘表 + 表弯（缓冲圈）+ 针阀；setReading(0..1) 转指针' },
  { diameter: [100, 40, 250], siphon: [true, 'bool'], needleValve: [true, 'bool'], reading: [0.6, 0, 1] },
  (B, p, m) => {
    const d = p.diameter
    let y = 0
    B.cyl(6, 14, m.steel, { y: 7, seg: 6 }); y = 14
    if (p.needleValve) {
      B.box(28, 30, 28, m.steel, { y: y + 15 })
      B.box(5, 5, 34, m.steel, { y: y + 15, z: 17 })
      B.box(34, 6, 6, m.dark, { y: y + 15, z: 34 })
      y += 30
    }
    if (p.siphon) {
      B.cyl(5, 20, m.steel, { y: y + 10, seg: 5 })
      B.tor(20, 5, m.steel, { x: 20, y: y + 40, seg: 10, tseg: 4 })
      B.cyl(5, 30, m.steel, { y: y + 75, seg: 5 }); y += 90
    }
    B.cyl(6, d * 0.12, m.steel, { y: y + d * 0.06, seg: 6, o: false })
    const needle = gaugeHead(B, d, { y: y + d * 0.12 + d / 2 })
    B.hook('reading', (f) => { needle.rotation.z = PI * 0.75 - f * PI * 1.5 })
    B.anchor('label', [0, y + d * 1.25, 0])
    B.port('process', [0, 0, 0], [0, -1, 0], 8)
    return B.done()
  })

/** 阀门执行器（球阀 / 蝶阀共用）：返回 { pointer }，pointer.rotation.y 表示开度 */
function actuator(B, kind, s, at) {
  const m = B.mat
  let pointer
  B.group(at, () => {
    if (kind === 'electric') {
      B.box(s * 2.4, s * 0.25, s * 1.6, m.body2, { y: s * 0.12 })
      B.box(s * 2.2, s * 1.4, s * 1.6, m.body, { y: s * 0.95, r: s * 0.12, o: true })
      B.cyl(s * 0.4, s * 0.18, m.dark, { axis: 'x', x: -s * 1.2, y: s * 0.7, seg: 10 })
      B.cyl(s * 0.36, s * 0.22, m.plate, { y: s * 1.76, seg: 12 }) // 位置指示罩（中性色）
      bar(B, s * 1.1, { y: s * 1.35, z: s * 0.8 + 1.3 }, Math.min(15, Math.max(10, s * 0.3)))
      pointer = B.group({ y: s * 1.9 }, () => B.box(s * 0.7, s * 0.06, s * 0.12, m.dark))
    } else if (kind === 'pneumatic') {
      B.box(s * 3.2, s * 1.2, s * 1.2, m.body2, { y: s * 0.75, r: s * 0.1, o: true })
      for (const k of [-1, 1]) B.box(s * 0.25, s * 1.3, s * 1.3, m.func, { x: k * s * 1.6, y: s * 0.75, r: s * 0.06 })
      B.box(s * 0.9, s * 0.7, s * 0.6, m.dark, { y: s * 0.75, z: s * 0.9, r: s * 0.06 })
      pointer = B.group({ y: s * 1.45 }, () => { B.cyl(s * 0.35, s * 0.15, m.face, { seg: 14 }); B.box(s * 0.6, s * 0.1, s * 0.12, m.dark, { y: s * 0.1 }) })
    } else if (kind === 'gear') {
      B.box(s * 1.4, s * 1.2, s * 1.4, m.body, { y: s * 0.6, r: s * 0.1, o: true })
      B.cyl(s * 0.12, s * 0.9, m.steel, { axis: 'z', y: s * 0.6, z: s * 1.1, seg: 8 })
      B.tor(s * 0.9, s * 0.07, m.dark, { y: s * 0.6, z: s * 1.5, seg: 24, tseg: 6 })
      B.merged(k2('spoke', s), () => [0, 1, 2].map((i) => gBox(0, 0, 0, s * 1.8, s * 0.08, s * 0.08, 0, 0, (i * PI) / 3)), m.dark, { y: s * 0.6, z: s * 1.5 })
      pointer = B.group({ y: s * 1.22 }, () => B.box(s * 0.8, s * 0.06, s * 0.12, m.dark))
    } else { // lever
      pointer = B.group({ y: 0 }, () => {
        B.box(s * 3.4, s * 0.12, s * 0.42, m.steel, { x: s * 1.5, r: s * 0.04 })
        B.box(s * 1.4, s * 0.28, s * 0.55, m.dark, { x: s * 2.6, r: s * 0.1 })
      })
    }
  })
  return pointer
}

def('ballValve', { label: '球阀', cat: '管路附件', mount: 'inline', tier: 'm', desc: '鼓起的球腔阀体 + 长扁手柄（平行管道 = 开、垂直 = 关）；可选电动（正面 12 mm 灯条）/ 气动执行器；DN ≥ 50 法兰带螺栓' },
  { dn: [25, 8, 300], actuator: ['lever', ['lever', 'electric', 'pneumatic']], ends: ['thread', ['thread', 'flange']] },
  (B, p, m) => {
    const od = pipeOD(p.dn), s = Math.max(14, od * 0.55)
    B.sph(od * 0.95, m.func, { s: [1.2, 1, 1], seg: 14 })
    B.cyl(od * 0.78, od * 1.9, m.func, { axis: 'x', seg: 14, o: true })
    const ft = flangeT(p.dn), half = p.ends === 'flange' ? od * 1.4 + 20 : od * 1.35
    for (const k of [-1, 1]) {
      if (p.ends === 'flange') { B.flange(p.dn, { axis: 'x', x: k * (half - ft / 2) }); B.cyl(od * 0.6, half - od - ft, m.func, { axis: 'x', x: k * (od + (half - od - ft) / 2), seg: 12 }) }
      else { hexEnd(B, od, od * 0.7, { x: k * (half - od * 0.35) }); B.bore(od, od * 0.7, { axis: 'x', x: k * (half - od * 0.35) }) }
      B.port(k < 0 ? 'a' : 'b', [k * half, 0, 0], [k, 0, 0], p.dn)
    }
    B.cyl(od * 0.18, od * 0.7, m.steel, { y: od * 0.9, seg: 8 })
    B.box(od * 0.9, od * 0.12, od * 0.9, m.func, { y: od * 0.95 })
    const ptr = actuator(B, p.actuator, s, { y: od * 1.25 })
    B.hook('valve', (f) => { ptr.rotation.y = (1 - f) * -PI / 2 })
    return B.done()
  })

def('silencer', { label: '消音器', cat: '管路附件', mount: 'tap', tier: 's', desc: '排气消音器（长头型）：外螺纹 + 六角 + 烧结多孔长头；装在放气阀出口' },
  { dn: [8, 6, 25], length: [50, 20, 150] },
  (B, p, m) => {
    const od = pipeOD(p.dn), r = od * 0.62
    B.cyl(od * 0.45, 10, m.steel, { y: 5, seg: 8 })
    B.cyl(r * 1.15, 8, m.steel, { y: 14, seg: 6 })
    B.cyl(r, p.length - 18, m.alu, { y: 18 + (p.length - 18) / 2, seg: 10, o: true })
    B.sph(r, m.alu, { y: p.length, half: true, seg: 8 })
    B.merged(k2('silpore', p.dn, p.length), () => Array.from({ length: 3 }, (_, i) => gCyl(0, 26 + i * (p.length - 30) / 3, 0, r + 0.4, 1.2, 'y', 10)), m.slot, { cast: false })
    B.port('process', [0, 0, 0], [0, -1, 0], p.dn)
    return B.done()
  })

// ======================= 电气 =======================
// 导轨器件：原点 = 导轨中心线、器件背面（z = 0），18 mm 模数，标准阶梯「凸」字侧轮廓（肩部深 52 / 面盖突出 18）
const DIN = { mod: 18, h: 90, sh: 52, cap: 18, capH: 45 }
function dinBody(B, w, { m = B.mat.plastic, capH = DIN.capH, cap = DIN.cap, screws = Math.max(1, Math.round(w / DIN.mod)) } = {}) {
  const { h, sh } = DIN
  B.box(w - 0.6, h, sh, m, { z: sh / 2, o: true })
  B.box(w - 1.4, capH, cap, m, { z: sh + cap / 2, o: true })
  const pw = w / screws
  B.merged(k2('dinscr', w, screws), () => {
    const L = []
    for (let i = 0; i < screws; i++) for (const s of [-1, 1]) {
      const x = -w / 2 + (i + 0.5) * pw
      L.push(gQuad(x, s * h * 0.37, sh + 0.3, Math.min(4, pw * 0.28), Math.min(4, pw * 0.28)))
      L.push(gQuad(x, s * (h / 2 + 0.3), sh * 0.72, pw * 0.55, 7, -s * PI / 2))
    }
    return L
  }, B.mat.slot, { cast: false })
  B.box(Math.min(10, w * 0.5), 5, 4, B.mat.dark, { y: -h / 2 - 2, z: 8 })
  return sh + cap
}
/** 拨动手柄：返回转轴组，rotation.x = -0.45 合闸 / +0.45 分闸 */
function dinHandle(B, hw, zf) {
  return B.group({ z: zf - 3 }, () => B.box(hw, 8, 15, B.mat.dark, { z: 9 }))
}

def('mcb', { label: '小型断路器', cat: '电气', mount: 'din', tier: 's', desc: '1P = 18 mm，阶梯凸字侧轮廓（高 90）+ 一个拨动手柄 + 脱扣指示窗（指示窗即状态灯；告警 = 脱扣，手柄落下）' },
  { poles: [1, 1, 4, 'int'] },
  (B, p, m) => {
    const w = DIN.mod * p.poles, zf = dinBody(B, w)
    const hd = dinHandle(B, Math.min(w - 5, 10 + (p.poles - 1) * DIN.mod), zf)
    B.lamp(B.box(Math.min(w - 6, 8 + (p.poles - 1) * 4), 4, 1, m.body, { y: 15, z: zf + 0.5 }))
    B.plateTag(w - 4, 8, { y: -15, z: zf + 0.3 })
    B.hook('status', (s) => { hd.rotation.x = s === 'run' || s === 'unload' ? -0.45 : 0.45 })
    return B.done()
  })

def('rcd', { label: '漏电保护器', cat: '电气', mount: 'din', tier: 's', desc: '2/4 模数，比 MCB 宽；手柄旁醒目的方形试验按钮（T）是唯一可靠区分点' },
  { poles: [2, 2, 4, 'int'] },
  (B, p, m) => {
    const mods = p.poles <= 2 ? 2 : 4, w = DIN.mod * mods, zf = dinBody(B, w, { screws: p.poles })
    const hd = dinHandle(B, mods === 2 ? 14 : 30, zf)
    hd.position.x = -w * 0.18
    B.box(9, 9, 5, m.body2, { x: w * 0.28, y: -11, z: zf + 2.5, o: true })
    B.box(5, 1.2, 0.8, m.plate, { x: w * 0.28, y: -9, z: zf + 5.2, cast: false })
    B.box(1.2, 4, 0.8, m.plate, { x: w * 0.28, y: -11.5, z: zf + 5.2, cast: false })
    B.lamp(B.box(7, 4, 1, m.body, { x: w * 0.28, y: 14, z: zf + 0.5 }))
    B.plateTag(w * 0.5, 8, { x: -w * 0.18, y: -15, z: zf + 0.3 })
    B.hook('status', (s) => { hd.rotation.x = s === 'run' || s === 'unload' ? -0.45 : 0.45 })
    return B.done()
  })

def('dinMeter', { label: '导轨电表', cat: '电气', mount: 'din', tier: 's', desc: '4 模数（单相 1~2 / 三相 4~7），高 90；面盖上大 LCD 窗 + 脉冲 LED（状态灯）+ 翻页键，上下铅封端子盖' },
  { modules: [4, 1, 8, 'int'] },
  (B, p, m) => {
    const w = DIN.mod * p.modules, zf = dinBody(B, w)
    B.box(w * 0.78, 17, 1.2, m.screen, { y: 7, z: zf + 0.6, cast: false })
    dot(B, 1.8, { x: -w * 0.25, y: -9, z: zf + 0.6 })
    B.cyl(3, 2, m.dark, { axis: 'z', x: w * 0.25, y: -9, z: zf + 1, seg: 8 })
    for (const s of [-1, 1]) B.box(w - 3, 14, 3, m.plate, { y: s * DIN.h * 0.37, z: DIN.sh + 1.5, cast: false })
    return B.done()
  })

def('dinPowerSupply', { label: '导轨开关电源', cat: '电气', mount: 'din', tier: 's', desc: '浅灰金属窄高盒（默认 40 宽 × 115 深 × 125 高）：上下两排外露螺钉端子（上输出 / 下输入）、正面散热槽、DC OK LED（状态灯）+ 电压微调电位器' },
  { width: [40, 20, 120], depth: [115, 60, 160], height: [125, 80, 200] },
  (B, p, m) => {
    const { width: w, depth: d, height: h } = p, th = 16, step = 14
    // 主壳（中段满深）+ 上下端子台阶（深度缩进 step）
    B.box(w - 0.6, h - 2 * th, d, m.alu, { z: d / 2, o: true })
    for (const s of [-1, 1]) {
      B.box(w - 0.6, th, d - step, m.alu, { y: s * (h / 2 - th / 2), z: (d - step) / 2, o: true })
      B.box(w - 4, th - 4, 6, m.dark, { y: s * (h / 2 - th / 2), z: d - step + 3 })
    }
    const nt = Math.max(2, Math.round(w / 8))
    B.merged(k2('psuterm', w, h, d, nt), () => [-1, 1].flatMap((s) => Array.from({ length: nt }, (_, i) =>
      gQuad(-w / 2 + 2 + (i + 0.5) * (w - 4) / nt, s * (h / 2 - th / 2), d - step + 6.2, Math.min(4.5, (w - 4) / nt * 0.6), Math.min(4.5, (w - 4) / nt * 0.6)))), m.steel, { cast: false })
    const nv = Math.max(3, Math.round(w / 7))
    B.merged(k2('psuvent', w, h, d, nv), () => Array.from({ length: nv }, (_, i) => gQuad(-w / 2 + (i + 0.5) * w / nv, h * 0.18, d + 0.3, w / nv * 0.45, h * 0.22)), m.slot, { cast: false })
    dot(B, 2, { x: w * 0.22, y: -h * 0.08, z: d + 0.6 })
    B.cyl(2.6, 2.5, m.steel, { axis: 'z', x: -w * 0.22, y: -h * 0.08, z: d + 1, seg: 8 })
    B.plateTag(w * 0.7, 12, { y: -h * 0.24, z: d + 0.3 })
    B.box(Math.min(10, w * 0.5), 5, 4, m.dark, { y: -h / 2 + th + 2, z: 8 }) // 导轨卡扣
    return B.done()
  })

def('dinModule', { label: '导轨采集 / 通讯模块', cat: '电气', mount: 'din', tier: 's', desc: '通用盒体（宽度按模数，高 90 与断路器对齐）：直角满高外壳（区别于断路器的凸字形）、上下两排可插拔端子、一列 LED（首颗 = 状态灯）' },
  { modules: [2, 1, 12, 'int'], leds: [4, 1, 8, 'int'], terminals: [4, 2, 12, 'int'], screen: [false, 'bool'] },
  (B, p, m) => {
    const w = DIN.mod * p.modules - 0.6, h = DIN.h, d = 62
    B.box(w, h, d, m.plastic, { z: d / 2, o: true })
    for (const s of [-1, 1]) {
      B.box(w - 3, 13, 12, m.dark, { y: s * (h / 2 - 10), z: d + 5 })
      B.merged(k2('plug', w, p.terminals), () => Array.from({ length: p.terminals }, (_, i) => gQuad(-w / 2 + 2 + (i + 0.5) * (w - 4) / p.terminals, 0, 0, Math.min(4, (w - 4) / p.terminals * 0.6), Math.min(4, (w - 4) / p.terminals * 0.6))), m.steel, { y: s * (h / 2 - 10), z: d + 11.4, cast: false })
    }
    const lx = -w / 2 + 6
    dot(B, 1.6, { x: lx, y: 20, z: d + 0.6 })
    if (p.leds > 1) B.merged(k2('leds', p.leds), () => Array.from({ length: p.leds - 1 }, (_, i) => gCyl(0, -(i + 1) * 6, 0, 1.6, 1.2, 'z', 6)), m.slot, { x: lx, y: 20, z: d + 0.6, cast: false })
    if (p.screen) B.box(Math.max(10, w - 18), 20, 1.2, m.screen, { x: 4, y: 8, z: d + 0.6, cast: false }) // 液晶（温湿度 / 显示型模块）
    B.plateTag(Math.max(8, w - 18), p.screen ? 12 : 28, { x: 4, y: p.screen ? -14 : 2, z: d + 0.3 })
    return B.done()
  })

def('terminalBlock', { label: '接线端子排', cat: '电气', mount: 'din', tier: 's', desc: '薄片叠列（片间缝）+ 上下压线螺钉 + 中间标记条 + 端板 + 两端固定件（与端子同轮廓，厚 9 mm）' },
  { count: [10, 1, 60, 'int'], pitch: [6.2, 4, 16], height: [48, 30, 80] },
  (B, p, m) => {
    const { count: n, pitch: t, height: h } = p, L = n * t, ft = 9
    const prof = (x, w) => [gBox(x, 0, 18, w, h, 36), gBox(x, 0, 39, w, h * 0.42, 8)]
    B.merged(k2('tbs', n, t, h), () => Array.from({ length: n }, (_, i) => prof(-L / 2 + (i + 0.5) * t, t - 0.5)).flat(), m.plastic, { o: true })
    B.merged(k2('tbscr', n, t, h), () => {
      const out = []
      for (let i = 0; i < n; i++) for (const s of [-1, 1]) out.push(gQuad(-L / 2 + (i + 0.5) * t, s * h * 0.33, 36.2, Math.min(4, t * 0.6), Math.min(4, t * 0.6)))
      return out
    }, m.slot, { cast: false })
    B.box(L, 5, 1, m.plate, { z: 43.4, cast: false })
    B.box(1.8, h, 36, m.body2, { x: L / 2 + 0.9, z: 18, o: false })
    B.merged(k2('tbend', L, h, ft), () => [-1, 1].flatMap((s) => prof(s * (L / 2 + 1.8 + ft / 2), ft)), m.dark, { o: true })
    return B.done()
  })

def('dinRail', { label: 'DIN 导轨', cat: '电气', mount: 'din', tier: 's', desc: 'TS35 × 7.5 帽形截面，腹板长圆孔；前沿（器件卡扣面）在 z = 0' },
  { length: [300, 40, 2000] },
  (B, p, m) => {
    const L = p.length
    B.merged(k2('rail', L), () => [
      gBox(0, 0, -7, L, 27, 1), gBox(0, 13.5, -3.75, L, 1, 7.5), gBox(0, -13.5, -3.75, L, 1, 7.5),
      gBox(0, 15.5, -0.5, L, 4, 1), gBox(0, -15.5, -0.5, L, 4, 1),
    ], m.steel, { o: true })
    const n = Math.max(1, Math.floor((L - 10) / 25))
    B.merged(k2('railslot', L, n), () => Array.from({ length: n }, (_, i) => gBox(-((n - 1) * 25) / 2 + i * 25, 0, -6.4, 14, 5.2, 0.4)), m.slot, { cast: false })
    B.slot('rail', { kind: 'din', pos: [0, 0, 0], size: [L], step: 9 })
    return B.done()
  })

def('currentTransformer', { label: '开口式电流互感器', cat: '电气', mount: 'inline', tier: 's', auxNote: '引线', desc: '方框开口 CT：中间穿线窗、开合缝 + 卡扣；引线为弯曲双绞短尾（附件，不计入尺寸）；穿线方向 Z' },
  { window: [24, 8, 120] },
  (B, p, m) => {
    const a = p.window, t = Math.max(10, a * 0.45), W = a + 2 * t, d = Math.max(22, a * 0.7)
    B.merged(k2('ct', a, t, d), () => [gBox(0, (a + t) / 2, 0, W, t, d), gBox(0, -(a + t) / 2, 0, W, t, d), gBox((a + t) / 2, 0, 0, t, a, d), gBox(-(a + t) / 2, 0, 0, t, a, d)], m.dark, { o: true })
    B.box(W + 0.5, 1.2, d + 0.5, m.slot, { y: a / 2 + t * 0.55, cast: false })
    B.box(t * 0.6, t * 0.4, d * 0.5, m.body2, { x: W / 2 + 1, y: a / 2 + t * 0.55 })
    B.plateTag(W * 0.6, t * 0.5, { y: -(a + t) / 2, z: d / 2 + 0.6 })
    // 双绞引线：沿一条下垂弯曲的短尾，两股绕中心线互缠
    const x0 = -W * 0.25, y0 = -W / 2
    B.cyl(3.2, 8, m.dark, { x: x0, y: y0 - 4, seg: 8, aux: true })
    for (const ph of [0, PI]) B.geo(k2('ctlead', W, ph), () => {
      const S = []
      for (let i = 0; i <= 12; i++) {
        const u = i / 12, bx = x0 + 34 * u * u, by = y0 - 8 - 48 * Math.sin(u * PI / 2), bz = 6 * u
        const tx = 2 * 34 * u, ty = -48 * Math.cos(u * PI / 2) * PI / 2, tl = Math.hypot(tx, ty) || 1
        const nx = -ty / tl, ny = tx / tl, phi = ph + u * PI * 5
        S.push(new THREE.Vector3(bx + nx * 1.3 * Math.cos(phi), by + ny * 1.3 * Math.cos(phi), bz + 1.3 * Math.sin(phi)))
      }
      return sweepTube(S, 1.1, 4)
    }, ph ? m.dark : m.body2, { aux: true, cast: false })
    return B.done()
  })

def('wireDuct', { label: '行线槽', cat: '电气', mount: 'wall', tier: 's', desc: '浅灰 RAL7035 开槽线槽 + 盖板（cover 可关）；沿 X，开口朝 +Z；原点 = 背面底边中点（与壁挂约定一致）' },
  { length: [400, 50, 2000], width: [40, 20, 120], height: [50, 20, 120], cover: [true, 'bool'] },
  (B, p, m) => {
    const { length: L, width: w, height: h } = p, yc = w / 2
    B.box(L, w, 2, m.duct, { y: yc, z: 1, o: false })
    for (const s of [-1, 1]) B.box(L, 2, h, m.duct, { y: yc + s * (w / 2 - 1), z: h / 2, o: true })
    const n = Math.floor(L / 9)
    B.merged(k2('duct', L, w, h, n), () => {
      const out = []
      for (let i = 0; i < n; i++) for (const s of [-1, 1]) out.push(gQuad(-L / 2 + (i + 0.5) * L / n, s * (w / 2 + 0.05), h * 0.55, 3.5, h * 0.8, s * -PI / 2, 0))
      return out
    }, m.slot, { y: yc, cast: false })
    if (p.cover) B.box(L, w + 2, 2, m.duct, { y: yc, z: h + 1, o: true })
    return B.done()
  })

def('distributionBox', { label: '明装配电箱', cat: '电气', mount: 'wall', tier: 'l', budget: 4500, desc: '钢板箱体 + 左铰链门（门上 12 mm 灯条、门锁、铭牌）；内部安装板、多排导轨、行线槽、断路器 / 漏保 / 电表 / 电源 / 采集模块（均为库内模型，各自可设状态）；door=closed 时不建内部件（中件预算）' },
  { width: [400, 250, 1200], height: [500, 300, 1600], depth: [160, 100, 300], rows: [2, 1, 6, 'int'], door: ['open', ['open', 'closed', 'none']], fill: ['auto', ['auto', 'none']] },
  (B, p, m) => {
    const { width: W, height: H, depth: D } = p, t = 3
    B.box(W, H, t, m.body, { y: H / 2, z: t / 2, o: false })
    for (const s of [-1, 1]) {
      B.box(t, H, D, m.body, { x: s * (W / 2 - t / 2), y: H / 2, z: D / 2, o: true })
      B.box(W, t, D, m.body, { y: s > 0 ? H - t / 2 : t / 2, z: D / 2, o: true })
    }
    const closed = p.door === 'closed'
    const maxRows = Math.max(1, Math.floor((H - 70) / 130))
    if (p.rows > maxRows) warn('distributionBox', `高度 ${H} 最多放 ${maxRows} 排导轨，rows 已压到 ${maxRows}`, 'rows:fit')
    const rows = Math.min(p.rows, maxRows), pitch = (H - 70) / rows, Wa = W - 90, zr = t + 2 + 7.5
    if (Wa < DIN.mod) warn('distributionBox', '宽度放不下导轨器件', 'width:fit')
    if (!closed) {
      B.box(W - 50, H - 50, 2, m.steel, { y: H / 2, z: t + 1, o: false })
      for (let r = 0; r < rows; r++) {
        const y = H - 35 - pitch * (r + 0.5)
        B.attach(B.make('dinRail', { length: W - 70 }), 0, y, zr)
        B.slot('rail' + (r + 1), { kind: 'din', pos: [0, y, zr], size: [Wa] })
        if (p.fill === 'none') continue // 内部器件由场景配置逐个挂到 railN（每个都能单独绑测点）
        let x = -Wa / 2
        const put = (type, prm, wd) => { if (x + wd > Wa / 2 + 0.1) return; B.attach(B.make(type, prm), x + wd / 2, y, zr); x += wd + 0.5 }
        if (r === 0) { put('rcd', { poles: 2 }, 36); while (x + 18 <= Wa / 2) put('mcb', { poles: 1 }, 18) }
        else if (r === 1) { put('dinMeter', { modules: 4 }, 72); put('dinPowerSupply', { width: 40 }, 40); put('dinModule', { modules: 2 }, 36); const n = Math.min(16, Math.floor((Wa / 2 - x - 20) / 6.2)); if (n > 1) put('terminalBlock', { count: n }, n * 6.2 + 20) }
        else { put('mcb', { poles: 3 }, 54); while (x + 18 <= Wa / 2) put('mcb', { poles: 1 }, 18) }
        if (r < rows - 1 && pitch > 150) B.attach(B.make('wireDuct', { length: W - 70, width: 30, height: 45, cover: true }), 0, y - pitch / 2 - 15, t + 2)
      }
    }
    for (const sd of [-1, 1]) B.slot(sd < 0 ? 'sideL' : 'sideR', { kind: 'board', pos: [sd * W / 2, 0, D / 2], normal: [sd, 0, 0], size: [D, H], range: [0, H] })
    if (p.door !== 'none') {
      const door = B.group({ x: -W / 2, z: D }, () => {
        B.box(W, H, 16, m.body, { x: W / 2, y: H / 2, z: 8, r: 4, o: true })
        bar(B, W * 0.3, { x: W / 2, y: H * 0.86, z: 17.3 })
        B.box(16, 70, 14, m.dark, { x: W - 28, y: H / 2, z: 20, r: 0 })
        B.plateTag(W * 0.3, 40, { x: W / 2, y: H * 0.7, z: 16.5 })
        B.merged(k2('dbvent', W), () => Array.from({ length: 6 }, (_, i) => gQuad(0, i * 9, 0, W * 0.3, 3)), m.slot, { x: W / 2, y: H * 0.1, z: 16.3, cast: false })
        for (const y of [H * 0.15, H * 0.85]) B.cyl(5, 40, m.dark, { x: 2, y, z: 8, seg: 6 })
      })
      B.hook('door', (open) => { door.rotation.y = open ? -1.95 : 0 })
    }
    return B.done({ doorOpen: p.door === 'open', ...(closed ? { tier: 'm' } : {}) })
  })

/** 国标 10A 五孔：上两孔 + 下三孔（八字 + 接地），在 XY 平面面向 +Z */
const sock5 = (cx, cy, s) => [
  gBox(cx - 6 * s, cy + 9 * s, 0, 2 * s, 6 * s, 2), gBox(cx + 6 * s, cy + 9 * s, 0, 2 * s, 6 * s, 2),
  gBox(cx, cy - 1 * s, 0, 2 * s, 7 * s, 2), gBox(cx - 6.5 * s, cy - 10 * s, 0, 2 * s, 7 * s, 2, 0, 0, -0.55), gBox(cx + 6.5 * s, cy - 10 * s, 0, 2 * s, 7 * s, 2, 0, 0, 0.55),
]

def('smartPlug', { label: '智能插座', cat: '电气', mount: 'wall', tier: 's', desc: '插在墙插上的计量插座：方块机身、正面五孔、侧面按键 + LED（状态灯）、背面三片插脚；原点 = 背面底边中点（与壁挂约定一致）' },
  { size: [58, 45, 90], depth: [44, 30, 70] },
  (B, p, m) => {
    const a = p.size, d = p.depth, yc = a / 2
    B.box(a, a, d, m.plastic, { y: yc, z: d / 2 + 2, r: 5, rs: 1, o: true })
    B.box(a - 8, a - 8, 2, m.plastic, { y: yc, z: 1 })
    B.box(a * 0.76, a * 0.76, 1, m.face, { y: yc, z: d + 2.1, cast: false })
    B.merged(k2('sock5', a), () => sock5(0, 0, a / 60), m.slot, { y: yc, z: d + 2.2, cast: false })
    B.cyl(6, 3, m.dark, { axis: 'x', x: a / 2 + 2, y: yc + a * 0.2, z: d * 0.6, seg: 10 })
    B.lamp(B.cyl(2, 1.2, m.body, { axis: 'x', x: a / 2 + 2.2, y: yc + a * 0.2 + 11, z: d * 0.6, seg: 8, cast: false, o: false }))
    B.merged('plugpins', () => [gBox(0, 8, -8, 1.5, 6, 16), gBox(-7, -4, -8, 1.5, 6, 16, 0, 0, 0.55), gBox(7, -4, -8, 1.5, 6, 16, 0, 0, -0.55)], m.steel, { y: yc, aux: true })
    return B.done()
  })

def('wallSocket', { label: '明装插座', cat: '电气', mount: 'wall', tier: 's', desc: '86 型明装底盒 + 面板：一位或多位国标五孔；原点 = 背面底边中点（与壁挂约定一致）' },
  { gang: [1, 1, 3, 'int'], depth: [33, 20, 60] },
  (B, p, m) => {
    const a = 86, n = p.gang, W = a * n, d = p.depth
    B.box(W, a, d - 8, m.plastic, { y: a / 2, z: (d - 8) / 2, r: 4, rs: 1, o: true })
    B.box(W - 2, a - 2, 8, m.face, { y: a / 2, z: d - 4, r: 3, rs: 1, o: true })
    B.merged(k2('wsock', n), () => Array.from({ length: n }, (_, i) => sock5((i - (n - 1) / 2) * a, 0, 1.15)).flat(), m.slot, { y: a / 2, z: d + 0.2, cast: false })
    B.slot('face', { kind: 'board', pos: [0, 0, d], normal: [0, 0, 1], size: [W, a], range: [0, a] }) // 面板：插头 / 智能插座插在这里
    return B.done()
  })

def('powerStrip', { label: '插线板', cat: '电气', mount: 'floor', tier: 'm', auxNote: '电源线', desc: '平放长条、顶面一排五孔、端部船型开关 + LED（状态灯）、尾部电源线（附件）' },
  { outlets: [4, 1, 10, 'int'], cable: [true, 'bool'] },
  (B, p, m) => {
    const n = p.outlets, L = n * 52 + 110, w = 56, h = 36
    B.box(L, h, w, m.plastic, { y: h / 2, r: 6, rs: 1, o: true })
    B.box(L - 50, 1, w - 12, m.face, { x: -10, y: h + 0.3, cast: false })
    B.merged(k2('strip', n), () => Array.from({ length: n }, (_, i) => sock5(-L / 2 + 40 + (i + 0.5) * 52, 0, 0.75)).flat(), m.slot, { x: -10 + 0, y: h + 0.9, rx: -PI / 2, cast: false })
    B.box(30, 6, 20, m.dark, { x: L / 2 - 30, y: h + 2 })
    B.box(12, 3, 16, m.dark, { x: L / 2 - 36, y: h + 5, rz: 0.15 })
    B.lamp(B.cyl(2, 1.2, m.body, { x: L / 2 - 18, y: h + 5.3, seg: 8, cast: false, o: false }))
    B.cyl(9, 30, m.dark, { axis: 'x', x: -L / 2 - 12, y: h / 2, seg: 10, taper: 0.7 })
    if (p.cable) B.cyl(4, 300, m.dark, { axis: 'x', x: -L / 2 - 175, y: 6, seg: 6, aux: true })
    return B.done()
  })

def('controlCabinet', { label: '落地电控柜', cat: '电气', mount: 'floor', tier: 'l', desc: '联控柜 / 变频柜：底座、单 / 双铰链门（setDoor 可开，内部安装板 + 器件块）+ 门把手、HMI 屏、三颗中性色指示灯、急停（中性色）、风扇过滤网格栅、顶部排风帽；柜顶 94% 高度灯带' },
  { width: [800, 400, 2400], depth: [600, 300, 1000], height: [2000, 800, 2400], doors: [2, 1, 2, 'int'], screen: [true, 'bool'], open: [false, 'bool'] },
  (B, p, m) => {
    const { width: W, depth: D, height: H } = p, base = 100, t = 20, Hc = H - base, dz = 22
    B.box(W, base, D, m.dark, { y: base / 2 })
    // 柜壳：背板 + 两侧 + 顶底（门另做）
    B.box(W, Hc, t, m.body, { y: base + Hc / 2, z: -D / 2 + t / 2, r: 0 })
    for (const s of [-1, 1]) B.box(t, Hc, D - dz, m.body, { x: s * (W / 2 - t / 2), y: base + Hc / 2, z: -dz / 2, r: 0, o: true })
    B.box(W, t, D - dz, m.body, { y: H - t / 2, z: -dz / 2, r: 0, o: true })
    B.box(W - 2 * t, t, D - dz, m.body, { y: base + t / 2, z: -dz / 2, r: 0 })
    // 内部：安装板 + 几块器件（只在开门时看得到）
    B.box(W - 120, Hc - 160, 4, m.steel, { y: base + Hc / 2, z: -D / 2 + t + 4, cast: false, o: false })
    B.merged(k2('ccin', W, Hc, D), () => [0.72, 0.5, 0.28].flatMap((f, i) => [gBox(-W * 0.18, base + Hc * f, -D / 2 + t + 60, W * 0.38, Hc * 0.12, 110), gBox(W * 0.22, base + Hc * f, -D / 2 + t + 50, W * 0.28, Hc * (0.1 + i * 0.02), 90)]), m.dark, { cast: false })
    const dw = W / p.doors, doors = []
    for (let i = 0; i < p.doors; i++) {
      const left = p.doors === 1 || i === 0, hx = left ? -W / 2 + dw * i : -W / 2 + dw * (i + 1)
      const sg = left ? 1 : -1 // 门体相对铰链朝 +x（左门）或 -x（右门）
      const g = B.group({ x: hx, y: base, z: D / 2 - dz }, () => {
        const cx = sg * dw / 2
        B.box(dw - 3, Hc, dz, m.body, { x: cx, y: Hc / 2, z: dz / 2, r: 3, o: true })
        B.box(18, 160, 22, m.dark, { x: cx + sg * (dw / 2 - 45), y: Hc * 0.5, z: dz + 11, r: 0 })
        grille(B, Math.min(dw * 0.5, 220), Math.min(dw * 0.5, 220), { x: cx, y: 220, z: dz + 1 })
        if (i === 0) {
          if (p.screen) { B.box(dw * 0.5, dw * 0.36, 16, m.dark, { x: cx, y: H * 0.72 - base, z: dz + 8, r: 0 }); B.box(dw * 0.42, dw * 0.28, 3, m.screen, { x: cx, y: H * 0.72 - base, z: dz + 17, cast: false }) }
          for (let k = 0; k < 3; k++) { B.cyl(11, 6, m.dark, { axis: 'z', x: cx + (k - 1) * 60, y: H * 0.56 - base, z: dz + 3, seg: 12, o: false }); B.cyl(14, 3, m.steel, { axis: 'z', x: cx + (k - 1) * 60, y: H * 0.56 - base, z: dz + 1.5, seg: 12, o: false, cast: false }) }
          B.cyl(30, 16, m.func, { axis: 'z', x: cx, y: H * 0.48 - base, z: dz + 8, seg: 14 })
          B.sph(32, m.func, { x: cx, y: H * 0.48 - base, z: dz + 18, s: [1, 1, 0.45], seg: 12 })
          B.plateTag(dw * 0.4, 60, { x: cx, y: H * 0.86 - base, z: dz + 0.6 })
        }
      })
      doors.push([g, sg])
    }
    B.box(W * 0.5, 80, D * 0.5, m.body2, { y: H + 40, r: 8, o: true })
    grille(B, W * 0.5 - 20, 50, { y: H + 40, z: D * 0.25 + 1.5 }, 'h', 14)
    topStrip(B, W, D, H * 0.94)
    B.hook('door', (open) => { for (const [g, sg] of doors) g.rotation.y = open ? -sg * 1.9 : 0 })
    return B.done({ doorOpen: p.open })
  })

// ======================= 网络 =======================
/** RJ45 口排：每口一个深色凹槽 + 卡舌，返回合并几何列表（面向 +Z，中心在原点） */
const rj45Row = (n, pitch, x0 = 0) => Array.from({ length: n }, (_, i) => {
  const x = x0 + (i - (n - 1) / 2) * pitch
  return [gQuad(x, 0, 0.1, 13.5, 11.5), gQuad(x, -6.6, 0.3, 6, 1.6)]
}).flat()
/** 杆状天线：SMA 底座 + 杆，at 处竖直向上（可带 rz 倾斜） */
function stick(B, len, r, at, m = B.mat.dark) {
  return B.group({ ...at, aux: true }, () => {
    B.cyl(4.5, 10, B.mat.steel, { y: 5, seg: 6 })
    B.cyl(r * 1.15, 18, m, { y: 19, seg: 10 })
    B.cyl(r, len, m, { y: 28 + len / 2, seg: 10, taper: 0.8 })
  })
}

def('edgeGateway', { label: '边缘网关', cat: '网络', mount: 'din', tier: 'm', auxNote: '天线', desc: '铝型材散热鳍片外壳，正面网口 + 串口凤凰端子（RS485/DI，区别于路由器的关键）+ LED；天线可选（附件）；din 导轨卡扣或 wall 背部挂耳' },
  { width: [140, 60, 400], height: [110, 60, 300], depth: [45, 25, 120], ethPorts: [2, 0, 8, 'int'], terminals: [6, 0, 16, 'int'], antennas: [1, 0, 4, 'int'], mount: ['din', ['din', 'wall']] },
  (B, p, m) => {
    const { width: W, height: H, depth: D } = p, wall = p.mount === 'wall', y0 = wall ? H / 2 + 20 : 0, zb = wall ? 3 : 0
    // 布局约束（Codex 5）：网口 / 端子按面板宽度压数，保证派生尺寸为正
    const eth = Math.min(p.ethPorts, Math.max(0, Math.floor((W - 24) / 16)))
    const pw = eth * 16, room = W - pw - 24
    const term = Math.min(p.terminals, Math.max(0, Math.floor((room - 4) / 5.08)))
    if (eth < p.ethPorts || term < p.terminals) warn('edgeGateway', `宽度 ${W} 放不下 ${p.ethPorts} 网口 + ${p.terminals} 端子，已压到 ${eth} + ${term}`, 'layout:fit')
    B.group({ z: zb }, () => {
      B.box(W, H, D, m.func, { y: y0, z: D / 2, r: 3, rs: 1, o: true })
      const nf = Math.max(4, Math.round(W / 10))
      B.merged(k2('gwfin', W, D, nf), () => Array.from({ length: nf }, (_, i) => gBox(-W / 2 + 6 + (i + 0.5) * (W - 12) / nf, 0, 0, 2.2, 6, D - 6)), m.func, { y: y0 + H / 2 + 3, z: D / 2 })
      B.box(W - 6, H - 6, 2, m.dark, { y: y0, z: D + 1, o: false })
      if (eth) B.merged(k2('gwrj', eth), () => rj45Row(eth, 16), m.slot, { x: -W / 2 + 10 + pw / 2, y: y0 - H * 0.18, z: D + 2.2, cast: false })
      if (term) {
        const tw = term * 5.08 + 4
        B.box(tw, 12, 10, m.body2, { x: W / 2 - 8 - tw / 2, y: y0 - H * 0.18, z: D + 6, o: false })
        B.merged(k2('gwtb', term), () => Array.from({ length: term }, (_, i) => gQuad(-tw / 2 + 2 + (i + 0.5) * (tw - 4) / term, 0, 0, 3, 3)), m.steel, { x: W / 2 - 8 - tw / 2, y: y0 - H * 0.18, z: D + 11.2, cast: false })
      }
      dot(B, 2.2, { x: W / 2 - 10, y: y0 + H * 0.32, z: D + 2.2 })
      B.merged('gwled', () => [0, 1, 2].map((i) => gCyl(-(i + 1) * 9, 0, 0, 2.2, 1.2, 'z', 8)), m.slot, { x: W / 2 - 10, y: y0 + H * 0.32, z: D + 2.2, cast: false })
      B.plateTag(W * 0.4, H * 0.18, { x: -W * 0.2, y: y0 + H * 0.24, z: D + 2.2 })
      for (let i = 0; i < p.antennas; i++) stick(B, 110, 5, { x: -W / 2 + 20 + i * 28, y: y0 + H / 2 + 6, z: D * 0.5, rz: 0.12 * (i % 2 ? -1 : 1) })
    })
    if (!wall) B.box(Math.min(W * 0.6, 50), 40, 6, m.dark, { y: y0, z: -3 })
    else {
      // 背部挂耳：背板上下各伸出一片带长圆孔的耳片，贴墙面 z = 0
      B.box(W * 0.62, H + 40, 3, m.steel, { y: y0, z: 1.5, o: true })
      B.merged('gwear', () => [-1, 1].map((s) => gBox(0, s * (H / 2 + 8), 0, 6, 12, 1)), m.slot, { y: y0, z: 3.1, cast: false })
    }
    return B.done({ mount: p.mount })
  })

def('loraGateway', { label: 'LoRaWAN 网关', cat: '网络', mount: 'pole', tier: 'm', auxNote: '天线 + 抱杆', desc: '室外压铸 / 塑料 IP67 盒 + 明显更粗更长的玻璃钢棒状天线，底部防水接头，抱杆安装（含一小段杆，附件）' },
  { width: [200, 120, 400], height: [240, 140, 500], depth: [75, 40, 160], antennaLength: [600, 150, 1500], pole: [true, 'bool'] },
  (B, p, m) => {
    const { width: W, height: H, depth: D } = p, z0 = 70
    B.box(W, H, D, m.plastic, { y: H / 2, z: z0 + D / 2, r: 10, rs: 1, o: true })
    B.box(W - 10, 3, D + 1, m.body2, { y: H * 0.72, z: z0 + D / 2, cast: false })
    dot(B, 2.5, { x: W / 2 - 22, y: H * 0.86, z: z0 + D + 0.6 })
    B.plateTag(W * 0.5, H * 0.22, { y: H * 0.42, z: z0 + D + 0.6 })
    for (let i = 0; i < 3; i++) { B.cyl(8, 18, m.dark, { x: (i - 1) * W * 0.25, y: -9, z: z0 + D / 2, seg: 8 }); B.cyl(10, 6, m.dark, { x: (i - 1) * W * 0.25, y: -2, z: z0 + D / 2, seg: 6 }) }
    B.group({ aux: true }, () => {
      B.cyl(9, 18, m.steel, { y: H + 9, z: z0 + D / 2, seg: 8 })
      B.cyl(16, 90, m.plastic, { y: H + 18 + 45, z: z0 + D / 2, seg: 12, o: true })
      B.cyl(11, p.antennaLength, m.plastic, { y: H + 108 + p.antennaLength / 2, z: z0 + D / 2, seg: 10, taper: 0.75, o: true })
    })
    B.box(W * 0.7, H * 0.8, 8, m.steel, { y: H / 2, z: z0 - 4 })
    if (p.pole) B.group({ aux: true }, () => {
      B.cyl(30, H + 300, m.steel, { y: H / 2, seg: 14, o: true })
      for (const y of [H * 0.25, H * 0.75]) B.tor(34, 4, m.steel, { y, rx: PI / 2, seg: 12, tseg: 4, arc: PI, rz: 0 })
    })
    B.anchor('label', [0, H + 160 + p.antennaLength, z0])
    return B.done({ shadow: false })
  })

def('wirelessSensor', { label: '无线传感器', cat: '网络', mount: 'wall', tier: 's', auxNote: '天线 / 探头', desc: '电池盒式小白盒：圆角、一颗 LED（状态灯）、短天线可选、外接探头可选（附件），上下安装耳' },
  { width: [80, 30, 200], height: [80, 30, 200], depth: [28, 12, 80], antenna: ['none', ['none', 'stub']], probe: [false, 'bool'] },
  (B, p, m) => {
    const { width: W, height: H, depth: D } = p
    B.box(W, H, D, m.plastic, { y: H / 2, z: D / 2, r: Math.min(6, W * 0.08), rs: 1, o: true })
    B.box(W - 8, 1.5, D + 0.6, m.body2, { y: H * 0.3, z: D / 2, cast: false })
    dot(B, 2, { x: W * 0.3, y: H * 0.78, z: D + 0.6 })
    B.plateTag(W * 0.44, H * 0.16, { x: -W * 0.08, y: H * 0.58, z: D + 0.3 })
    for (const s of [-1, 1]) B.box(W * 0.3, 10, 3, m.plastic, { y: s > 0 ? H + 4 : -4, z: 1.5 })
    if (p.antenna === 'stub') B.cyl(4, 40, m.dark, { x: W * 0.32, y: H + 20, z: D * 0.5, seg: 8, taper: 0.7, aux: true })
    if (p.probe) { B.cyl(3, 180, m.dark, { x: -W * 0.25, y: -90, z: D * 0.5, seg: 6, aux: true }); B.cyl(5, 50, m.steel, { x: -W * 0.25, y: -205, z: D * 0.5, seg: 8, aux: true }) }
    return B.done()
  })

def('networkSwitch', { label: '交换机', cat: '网络', mount: 'floor', tier: 'm', desc: '扁宽、一排 / 两排密集等距 RJ45 + 端口灯（端口灯合成一个状态灯网格），无天线；rack = 19 英寸 1U 带挂耳' },
  { ports: [8, 4, 48, 'int'], sfp: [0, 0, 4, 'int'], rack: [false, 'bool'], width: [0, 0, 600], depth: [0, 0, 400] },
  (B, p, m) => {
    let ports = p.ports
    const rowsOf = (n) => (n > 12 ? 2 : 1)
    // width / depth = 0 按口数自动；给了真实尺寸就用真实尺寸（口排居中，不够宽时口距压缩）
    const autoW = Math.ceil(ports / rowsOf(ports)) * 16 + p.sfp * 18 + 70
    const W = p.rack ? 440 : p.width ? Math.max(p.width, Math.ceil(ports / rowsOf(ports)) * 14 + 20) : Math.max(150, autoW), H = p.rack ? 44 : p.width ? 26 : 30, D = p.rack ? 240 : p.depth || 110
    const maxCols = p.width && !p.rack ? Math.floor((W - 20) / 14) : Math.floor((W - 70 - p.sfp * 18) / 16)
    if (Math.ceil(ports / rowsOf(ports)) > maxCols) { ports = maxCols * 2; warn('networkSwitch', `口数太多，1U 面板最多 ${ports} 口`, 'ports:fit') }
    const rows = rowsOf(ports), cols = Math.ceil(ports / rows)
    B.box(W, H, D, p.rack ? m.body2 : m.func, { y: H / 2, r: 2, rs: 1, o: true })
    B.box(W - 4, H - 4, 1, m.dark, { y: H / 2, z: D / 2 + 0.5, cast: false })
    const x0 = p.width && !p.rack ? 0 : -W / 2 + 45 + (cols * 16) / 2
    const ry = rows === 2 ? [7.5, -7.5] : [-2]
    B.merged(k2('swrj', ports, cols, rows), () => ry.map((y, r) => rj45Row(Math.min(cols, ports - r * cols), 16).map((g) => xf(g, 0, y, 0, 0, 0, r && rows === 2 ? PI : 0))).flat(), m.slot, { x: x0, y: H / 2, z: D / 2 + 1.2, cast: false })
    B.lamp(B.merged(k2('swled', ports, cols, rows), () => Array.from({ length: ports }, (_, i) => gQuad((i % cols - (cols - 1) / 2) * 16 + 4, rows === 2 ? (i < cols ? 15.5 : -15.5) : 8.5, 0, 3, 1.6)), m.body, { x: x0, y: H / 2, z: D / 2 + 1.3 }))
    if (p.sfp) B.merged(k2('sfp', p.sfp), () => Array.from({ length: p.sfp }, (_, i) => gQuad(i * 18, 0, 0, 14, 9)), m.slot, { x: x0 + (cols * 16) / 2 + 12, y: H / 2, z: D / 2 + 1.2, cast: false })
    B.plateTag(16, 6, { x: -W / 2 + 18, y: H / 2 - 6, z: D / 2 + 1.1 })
    if (p.rack) for (const s of [-1, 1]) { B.box(21, H, 2, m.body2, { x: s * (W / 2 + 10.5), y: H / 2, z: D / 2 - 1, o: false }); B.merged('ear', () => [gQuad(0, 11, 0, 5, 5), gQuad(0, -11, 0, 5, 5)], m.slot, { x: s * (W / 2 + 10.5), y: H / 2, z: D / 2 + 0.2, cast: false }) }
    else for (const s of [-1, 1]) for (const z of [-1, 1]) B.cyl(6, 2, m.dark, { x: s * (W / 2 - 15), y: -1, z: z * (D / 2 - 15), seg: 8 })
    return B.done()
  })

def('miniComputer', { label: '小主机 / 单板计算机', cat: '网络', mount: 'floor', tier: 's', desc: '桌面小机箱（单板计算机 / 工控小主机）：顶部风扇格栅、正面小 OLED 屏 + 状态 LED、侧面 USB ×4 + 网口；平放' },
  { width: [100, 60, 300], depth: [80, 50, 250], height: [45, 20, 120], screen: [true, 'bool'], fan: [true, 'bool'] },
  (B, p, m) => {
    const { width: W, depth: D, height: H } = p
    B.box(W, H, D, m.dark, { y: H / 2, r: 3, rs: 1, o: true })
    B.box(W - 6, 2, D - 6, m.glass, { y: H + 0.5, cast: false })
    if (p.fan) {
      B.cyl(Math.min(W, D) * 0.28, 1.5, m.slot, { y: H + 0.8, seg: 16, cast: false })
      B.merged(k2('mpcfan', W, D), () => Array.from({ length: 5 }, (_, i) => xf(gBox(0, 0, 0, Math.min(W, D) * 0.5, 0.8, 2.4), 0, 0, 0, 0, i * PI / 5, 0)), m.func, { y: H + 1.7, cast: false })
    }
    if (p.screen) B.box(W * 0.3, H * 0.32, 1, m.screen, { x: -W * 0.22, y: H * 0.55, z: D / 2 + 0.5, cast: false })
    dot(B, 1.8, { x: W * 0.36, y: H * 0.62, z: D / 2 + 0.5 })
    // 侧面（+x）：USB ×4（两列）+ 网口
    B.merged(k2('mpcio', W, D, H), () => [
      ...[0, 1].flatMap((c) => [0, 1].map((rr) => gQuad(0, H * 0.3 + rr * H * 0.32, -D * 0.28 + c * D * 0.2, 13.5, 6, 0, PI / 2))),
      gQuad(0, H * 0.45, D * 0.26, 16, 13.5, 0, PI / 2),
    ], m.slot, { x: W / 2 + 0.4, cast: false })
    for (const s of [-1, 1]) for (const z of [-1, 1]) B.cyl(5, 3, m.slot, { x: s * (W / 2 - 10), y: -1, z: z * (D / 2 - 10), seg: 8 })
    return B.done()
  })

def('router4g', { label: '4G 路由器', cat: '网络', mount: 'floor', tier: 'm', auxNote: '天线', desc: '小盒 + 两根刀片天线（附件）、少量网口（WAN 与 LAN 分开）、SIM 卡槽缝、信号格 + 电源 LED' },
  { width: [120, 70, 260], depth: [95, 50, 200], height: [28, 18, 60], antennas: [2, 0, 4, 'int'], lanPorts: [3, 0, 8, 'int'] },
  (B, p, m) => {
    const { width: W, depth: D, height: H } = p
    const lan = Math.min(p.lanPorts, Math.max(0, Math.floor((W - 50) / 16) - 1))
    if (lan < p.lanPorts) warn('router4g', `宽度放不下 ${p.lanPorts} 个 LAN 口，已压到 ${lan}`, 'lan:fit')
    B.box(W, H, D, m.func, { y: H / 2, r: 3, rs: 1, o: true })
    B.box(W - 4, H - 6, 1, m.dark, { y: H / 2, z: D / 2 + 0.4, cast: false })
    const n = lan + 1, pw = n * 16 + 6
    B.merged(k2('rtrj', n), () => [...rj45Row(1, 16, -((n - 1) * 16) / 2 - 3), ...rj45Row(lan, 16, 8)], m.slot, { x: -W / 2 + pw / 2 + 8, y: H / 2 - 1, z: D / 2 + 1, cast: false })
    B.box(16, 2, 1.2, m.slot, { x: W / 2 - 22, y: H / 2 - 4, z: D / 2 + 1, cast: false })
    dot(B, 1.8, { x: W / 2 - 12, y: H / 2 + 6, z: D / 2 + 1 })
    B.merged('bars', () => [0, 1, 2].map((i) => gQuad(-26 + i * 5, -2 + i * 1.5, 0, 3, 4 + i * 3)), m.slot, { x: W / 2 - 12, y: H / 2 + 4, z: D / 2 + 1, cast: false })
    for (let i = 0; i < p.antennas; i++) {
      const x = -W / 2 + 14 + (i * (W - 28)) / Math.max(1, p.antennas - 1)
      B.group({ x: p.antennas === 1 ? 0 : x, y: H, z: -D / 2 + 10, rz: (i % 2 ? -1 : 1) * 0.1, aux: true }, () => {
        B.cyl(5, 10, m.steel, { y: 5, seg: 8 })
        B.box(14, 130, 8, m.dark, { y: 75, r: 2, rs: 1 })
      })
    }
    return B.done()
  })

// ======================= 冷站 / 水泵房 =======================
def('chiller', { label: '冷水机组', cat: '冷站/水泵房', mount: 'floor', tier: 'l', desc: '两个平行卧式大筒（蒸发器 + 冷凝器）、端部水室 + 进出水法兰短管各两个；screw = 长圆柱螺杆压缩机 + 电机 + 卧式油分离器；centrifugal = 蜗壳 + 吸气弯管 + 横卧电机；侧面挂控制柜 600×250×900（柜顶灯带）' },
  { length: [3600, 1800, 9000], width: [1500, 800, 3500], height: [1900, 1000, 3500], compressor: ['screw', ['screw', 'centrifugal']], dn: [150, 50, 400] },
  (B, p, m) => {
    const { length: L, width: W, height: H, dn } = p
    for (const s of [-1, 1]) B.box(L, 160, 120, m.body2, { y: 80, z: s * W * 0.36, o: true })
    for (const x of [-L * 0.42, 0, L * 0.42]) B.box(100, 120, W * 0.72, m.body2, { x, y: 60, r: 0 })
    const Ls = L * 0.76, xs = -L * 0.09, rE = Math.min(W * 0.22, H * 0.19), rC = rE * 0.92
    const shells = [{ r: rE, z: W * 0.24, mat: m.body, n: 'evap' }, { r: rC, z: -W * 0.24, mat: m.func, n: 'cond' }]
    const yS = 160 + 70 + rE
    for (const sh of shells) {
      B.cyl(sh.r, Ls, sh.mat, { axis: 'x', x: xs, y: yS, z: sh.z, seg: 16, o: true })
      B.cyl(sh.r + 22, 30, m.steel, { axis: 'x', x: xs - Ls / 2 - 15, y: yS, z: sh.z, seg: 16, o: true }) // 管板法兰（水室侧）
      B.cyl(sh.r + 6, 170, sh.mat, { axis: 'x', x: xs - Ls / 2 - 115, y: yS, z: sh.z, seg: 16 }) // 水室
      B.cyl(sh.r + 6, 50, sh.mat, { rz: PI / 2, x: xs - Ls / 2 - 225, y: yS, z: sh.z, seg: 16, taper: 0.72 }) // 水室封头（压扁锥台）
      B.cyl(sh.r + 6, 50, sh.mat, { axis: 'x', x: xs + Ls / 2 + 55, y: yS, z: sh.z, seg: 16, taper: 0.72 })
      for (const x of [-Ls * 0.32, Ls * 0.32]) B.box(140, 90, sh.r * 1.5, m.body2, { x: xs + x, y: 160 + 45, z: sh.z, r: 0 })
      const zo = Math.sign(sh.z), xw = xs - Ls / 2 - 115
      B.nozzle(sh.n + 'In', [xw, yS - sh.r * 0.45, sh.z + zo * sh.r * 0.7], zo > 0 ? '+z' : '-z', dn, sh.r * 0.5 + 160, { medium: 'water' })
      B.nozzle(sh.n + 'Out', [xw, yS + sh.r * 0.45, sh.z + zo * sh.r * 0.7], zo > 0 ? '+z' : '-z', dn, sh.r * 0.5 + 160, { medium: 'water' })
    }
    const top = yS + rE, zc = W * 0.08, room = Math.max(200, H - top - 60)
    const rp = Math.min(W * 0.055, 100)
    if (p.compressor === 'screw') {
      // 螺杆：长圆柱压缩机（转子壳 + 吸气端盖）+ 同轴电机 + 卧式油分离器（冷凝器上方），排气 → 油分 → 冷凝器
      const rc = Math.min(W * 0.13, room * 0.38), yc = top + rc + 50
      const xc0 = -L * 0.36, lc = L * 0.3, lm = L * 0.17
      B.cyl(rc, lc, m.func, { axis: 'x', x: xc0 + lc / 2, y: yc, z: zc, seg: 16, o: true })
      B.cyl(rc * 1.12, 50, m.func, { axis: 'x', x: xc0 + 25, y: yc, z: zc, seg: 16, o: true })
      B.cyl(rc * 1.12, 40, m.func, { axis: 'x', x: xc0 + lc - 20, y: yc, z: zc, seg: 16 })
      B.cyl(rc * 0.98, lm, m.body, { axis: 'x', x: xc0 + lc + lm / 2, y: yc, z: zc, seg: 16, o: true })
      B.merged(k2('chm', rc, lm), () => Array.from({ length: 3 }, (_, i) => gCyl(-lm * 0.3 + i * lm * 0.3, 0, 0, rc * 1.02, 12, 'x', 14)), m.body, { x: xc0 + lc + lm / 2, y: yc, z: zc })
      B.cyl(rc * 0.9, 30, m.dark, { axis: 'x', x: xc0 + lc + lm + 15, y: yc, z: zc, seg: 16 })
      B.box(lc * 0.6, yc - top, rc * 1.2, m.body2, { x: xc0 + lc / 2, y: top + (yc - top) / 2 - rc * 0.4, z: zc, r: 0 })
      const ro = Math.min(rc * 0.8, rC * 0.5), lo = L * 0.28, xo = -L * 0.02, zo = -W * 0.24, yo = yS + rC + ro + 70
      B.cyl(ro, lo, m.body, { axis: 'x', x: xo, y: yo, z: zo, seg: 16, o: true })
      for (const e of [-1, 1]) B.sph(ro, m.body, { x: xo + e * lo / 2, y: yo, z: zo, s: [0.5, 1, 1], seg: 8 })
      for (const e of [-1, 1]) B.box(60, yo - ro - yS - rC + 40, ro, m.body2, { x: xo + e * lo * 0.3, y: (yo - ro + yS + rC) / 2, z: zo, r: 0 })
      // 吸气管（蒸发器 → 压缩机吸气端）
      const ys0 = yS + rE * 0.8
      B.cyl(rp, yc - ys0, m.pipe, { x: xc0 - rp * 1.2, y: (yc + ys0) / 2, z: zc + rc * 0.3, seg: 12 })
      B.sph(rp, m.pipe, { x: xc0 - rp * 1.2, y: yc, z: zc + rc * 0.3, seg: 8 })
      B.cyl(rp, rp * 1.2, m.pipe, { axis: 'x', x: xc0 - rp * 0.6, y: yc, z: zc + rc * 0.3, seg: 12, o: false })
      // 排气管（压缩机 → 油分）+ 油分 → 冷凝器
      B.cyl(rp * 0.8, Math.abs(zc - zo), m.pipe, { axis: 'z', x: xc0 + lc - 60, y: yo + ro * 0.2, z: (zc + zo) / 2, seg: 12 })
      B.cyl(rp * 0.8, yo - yS - rC, m.pipe, { x: xo + lo * 0.42, y: (yo + yS + rC) / 2 - ro * 0.5, z: zo, seg: 12 })
    } else {
      // 离心：大蜗壳（竖盘 + 外圈涡）+ 吸气弯管（从蒸发器上来 90° 进轴向口）+ 横卧电机；排气从蜗壳顶部切向去冷凝器
      const rv = Math.min(W * 0.24, room * 0.46), yc = top + rv + 40, xv = -L * 0.12, wv = rv * 0.75
      B.cyl(rv * 0.92, wv, m.func, { axis: 'x', x: xv, y: yc, z: zc, seg: 18, o: true })
      B.tor(rv * 0.78, rv * 0.24, m.func, { x: xv + wv * 0.1, y: yc - rv * 0.06, z: zc + rv * 0.04, ry: PI / 2, seg: 14, tseg: 6 })
      B.cyl(rv * 0.5, 40, m.steel, { axis: 'x', x: xv - wv / 2 - 20, y: yc, z: zc, seg: 16 })
      // 吸气弯管：轴向口 → 90° 弯 → 竖直向下进蒸发器
      const re = rp * 1.25, Re = re * 1.8, xi = xv - wv / 2 - 40 - 80
      B.cyl(re, 80, m.pipe, { axis: 'x', x: xi + 40, y: yc, z: zc, seg: 14, o: false })
      B.tor(Re, re, m.pipe, { x: xi, y: yc - Re, z: zc, arc: PI / 2, rz: PI / 2, seg: 6, tseg: 10 })
      const yb = yS + rE * 0.6
      B.cyl(re, yc - Re - yb, m.pipe, { x: xi - Re, y: (yc - Re + yb) / 2, z: zc, seg: 14, o: false })
      B.cyl(re * 1.3, 30, m.steel, { x: xi - Re, y: yb + 60, z: zc, seg: 14 })
      // 横卧电机 + 增速箱
      const lm = L * 0.24, rm = rv * 0.62
      B.cyl(rv * 0.55, L * 0.07, m.steel, { axis: 'x', x: xv + wv / 2 + L * 0.035, y: yc, z: zc, seg: 16 })
      B.cyl(rm, lm, m.body, { axis: 'x', x: xv + wv / 2 + L * 0.07 + lm / 2, y: yc, z: zc, seg: 16, o: true })
      B.merged(k2('chcm', rm, lm), () => Array.from({ length: 3 }, (_, i) => gCyl(-lm * 0.3 + i * lm * 0.3, 0, 0, rm * 1.04, 12, 'x', 14)), m.body, { x: xv + wv / 2 + L * 0.07 + lm / 2, y: yc, z: zc })
      B.cyl(rm * 0.9, 30, m.dark, { axis: 'x', x: xv + wv / 2 + L * 0.07 + lm + 15, y: yc, z: zc, seg: 16 })
      B.box(lm * 0.8, yc - top, rm * 1.3, m.body2, { x: xv + wv / 2 + L * 0.07 + lm / 2, y: top + (yc - top) / 2 - rm * 0.4, z: zc, r: 0 })
      // 排气：蜗壳顶部切向 → 冷凝器
      const zo = -W * 0.24, yd = yc + rv * 0.8
      B.cyl(rp, Math.abs(zc - zo) + rp, m.pipe, { axis: 'z', x: xv, y: yd, z: (zc + zo) / 2, seg: 12 })
      B.cyl(rp, yd - yS - rC, m.pipe, { x: xv, y: (yd + yS + rC) / 2, z: zo, seg: 12 })
    }
    // 控制柜：侧面（+x 端）挂装 600 宽 × 250 深 × 900 高，朝 +x
    const cw = Math.min(600, W * 0.5), cd = 250, ch = Math.min(900, H * 0.5), cx = L / 2 - cd / 2, cy0 = Math.max(260, H * 0.86 - ch)
    for (const s of [-1, 1]) B.box(60, cy0, 60, m.body2, { x: cx - 40, y: cy0 / 2 + 80, z: s * cw * 0.35, r: 0 })
    B.group({ x: cx, y: cy0, ry: PI / 2 }, () => {
      B.box(cw, ch, cd, m.body, { y: ch / 2, r: 0, o: true })
      B.box(cw * 0.6, ch * 0.2, 4, m.screen, { y: ch * 0.7, z: cd / 2 + 2, cast: false })
      B.box(4, ch - 40, 2, m.dark, { x: -cw * 0.25, y: ch / 2, z: cd / 2 + 1, cast: false })
      B.box(16, 100, 14, m.dark, { x: cw * 0.38, y: ch * 0.45, z: cd / 2 + 7, r: 0 })
      B.plateTag(cw * 0.4, 50, { y: ch * 0.45, z: cd / 2 + 0.6 })
      topStrip(B, cw, cd, ch * 0.94)
    })
    return B.done()
  })

def('coolingTower', { label: '冷却塔', cat: '冷站/水泵房', mount: 'floor', tier: 'l', desc: '方形横流塔：相对两面斜百叶进风、顶部风筒（直径 ≈ 塔宽 65%）+ 5 叶风机 + 护网、热水盆、集水盘、爬梯、细管护栏；round = 圆形逆流塔：集水盘 1.1 倍塔径、进风段（约 16% 高）支腿 + 格栅、塔体、短风筒（约 11% 高）露出电机、爬梯；运行时风机转；塔顶段一圈灯带' },
  { width: [3000, 1000, 8000], depth: [2400, 1000, 8000], height: [3200, 1500, 6000], type: ['crossflow', ['crossflow', 'round']], dn: [150, 50, 400] },
  (B, p, m) => {
    const { width: W, depth: D, height: H, dn } = p
    const fanBlades = (fanR, y, n) => {
      const fan = B.group({ y }, () => {
        B.cyl(fanR * 0.1, 100, m.dark, { seg: 12 })
        B.merged(k2('blades', fanR, n), () => Array.from({ length: n }, (_, i) => { const a = (i / n) * PI * 2; return xf(gBox(fanR * 0.5, 0, 0, fanR * 0.82, 8, fanR * 0.2, 0.28, 0, 0), 0, 0, 0, 0, a, 0) }), m.dark)
      })
      B.spin(fan, 'y', 4)
    }
    const ladder = (h, at) => B.merged(k2('ladder', h), () => [gBox(-200, h / 2, 0, 24, h, 24), gBox(200, h / 2, 0, 24, h, 24),
      ...Array.from({ length: Math.floor(h / 300) }, (_, i) => gCyl(0, 250 + i * 300, 0, 9, 400, 'x', 6))], m.steel, at)
    if (p.type === 'crossflow') {
      const fanR = Math.min(W * 0.325, D * 0.45), stackH = Math.min(800, H * 0.2), deck = H - stackH
      B.box(W + 100, 350, D + 100, m.body2, { y: 175, r: 10, o: true })
      for (const s of [-1, 1]) B.box(40, deck - 350, D, m.body, { x: s * (W / 2 - 20), y: 350 + (deck - 350) / 2, o: true, r: 0 })
      const lh = deck - 350 - 300, n = Math.max(6, Math.round(lh / 130))
      for (const s of [-1, 1]) { // 进风百叶只在相对两面（±Z）
        B.box(W - 80, lh, 10, m.slot, { y: 350 + lh / 2, z: s * (D / 2 - 120), cast: false })
        B.merged(k2('louv', W, lh, n), () => Array.from({ length: n }, (_, i) => gBox(0, -lh / 2 + (i + 0.5) * lh / n, 0, W - 80, 12, 110, -0.6)), m.body2, { y: 350 + lh / 2, z: s * (D / 2 - 55), ry: s > 0 ? 0 : PI })
        B.box(W - 40, 300, 420, m.body, { y: deck - 150, z: s * (D / 2 - 210), r: 6, o: true })
      }
      B.box(W, 60, D, m.body, { y: deck + 30, o: true, r: 0 })
      ladder(H, { x: W / 2 + 60, ry: PI / 2 })
      B.merged(k2('ctrail', W, D), () => [
        ...[500, 950].flatMap((y) => [...[-1, 1].map((s) => gCyl(0, y, s * D / 2, 8, W, 'x', 6)), ...[-1, 1].map((s) => gCyl(s * W / 2, y, 0, 8, D, 'z', 6))]),
        ...[[-1, -1], [-1, 1], [1, -1], [1, 1], [0, -1], [0, 1]].map(([a, b]) => gCyl(a * W / 2, 475, b * D / 2, 9, 950, 'y', 6))], m.steel, { y: deck + 60 })
      B.nozzle('in', [W / 2 - 20, deck - 150, D / 2 - 210], '+x', dn, 300, { medium: 'water' })
      B.nozzle('out', [-W / 2 - 50, 150, 0], '-x', dn, 260, { medium: 'water' })
      topStrip(B, W, D, deck * 0.94)
      B.cyl(fanR, stackH, m.body, { y: deck + stackH / 2, seg: 28, open: true, taper: 1.08, o: true })
      B.cyl(fanR * 1.08 + 18, 30, m.body, { y: H - 15, seg: 28, open: true, o: false })
      fanBlades(fanR * 0.97, deck + stackH * 0.45, 5)
      B.merged(k2('guard', fanR), () => [...Array.from({ length: 7 }, (_, i) => gBox(0, 0, (i - 3) * fanR * 0.3, fanR * 2.1, 6, 6)), gBox(0, 0, 0, 6, 6, fanR * 2.1)], m.steel, { y: H + 4, cast: false })
    } else {
      const R = Math.min(W, D) / 2, hb = 300, hl = H * 0.16, stackH = H * 0.11, deck = H - stackH, y1 = hb + hl
      B.cyl(R * 1.1, hb, m.body2, { y: hb / 2, seg: 28, o: true }) // 集水盘 1.1 倍塔径
      // 进风段：支腿 + 格栅
      B.cyl(R * 0.94, hl, m.slot, { y: hb + hl / 2, seg: 20, cast: false, open: true })
      const nl = 8
      B.merged(k2('rlegs', R, hl, nl), () => Array.from({ length: nl }, (_, i) => { const a = (i / nl) * PI * 2; return gBox(Math.cos(a) * R * 0.97, 0, Math.sin(a) * R * 0.97, 70, hl, 70, 0, -a, 0) }), m.body2, { y: hb + hl / 2 })
      const ng = 40
      B.merged(k2('rgrille', R, hl, ng), () => Array.from({ length: ng }, (_, i) => { const a = (i / ng) * PI * 2; return gBox(Math.cos(a) * R * 0.955, 0, Math.sin(a) * R * 0.955, 14, hl - 30, 40, 0, -a, 0) }), m.body2, { y: hb + hl / 2, cast: false })
      B.lathe(k2('rtower', R, deck, y1), () => [[R, 0], [R * 0.99, 60], [R * 0.92, (deck - y1) * 0.55], [R * 0.86, deck - y1 - 40], [R * 0.84, deck - y1]], m.body, { y: y1, seg: 28, o: true })
      B.cyl(R * 0.84, 30, m.body, { y: deck + 15, seg: 28, o: false })
      const fanR = R * 0.7
      B.cyl(fanR, stackH, m.body, { y: deck + stackH / 2, seg: 28, open: true, taper: 1.05, o: true })
      B.cyl(fanR * 0.98, 4, m.slot, { y: deck + 30, seg: 24, cast: false })
      fanBlades(fanR * 0.95, deck + stackH * 0.4, 6)
      // 露出的电机：横梁 + 立式电机
      B.merged(k2('rbeam', fanR), () => [gBox(0, 0, 0, fanR * 2.05, 50, 80), gBox(0, 0, 0, 80, 50, fanR * 2.05)], m.body2, { y: H - 25 })
      B.cyl(fanR * 0.13, 320, m.func, { y: H + 120, seg: 14, o: true })
      B.cyl(fanR * 0.14, 50, m.dark, { y: H + 300, seg: 14 })
      ladder(deck, { x: 0, z: R * 0.92 + 80 })
      B.nozzle('in', [0, deck * 0.66, -R * 0.88], '-z', dn, 300, { medium: 'water' })
      B.nozzle('out', [R * 1.1, 150, 0], '+x', dn, 220, { medium: 'water' })
      B.lamp(B.cyl(R * 0.87 + 6, 16, m.body, { y: deck * 0.94, seg: 28, open: true, cast: false, o: false }))
    }
    return B.done()
  })

def('centrifugalPump', { label: '离心水泵', cat: '冷站/水泵房', mount: 'floor', tier: 'l', desc: '端吸泵：蜗壳（直径 ≥ 电机 1.25 倍，出口径向朝上、进口轴向）、轴承架、半圆联轴器护罩、带散热筋 + 风扇罩的电机、槽钢底架，可选混凝土基础；inline = 立式管道泵；电机接线盒正面 12 mm 灯条' },
  { dn: [80, 25, 300], type: ['endSuction', ['endSuction', 'inline']], pad: [true, 'bool'] },
  (B, p, m) => {
    const s = Math.min(3, Math.max(0.45, p.dn / 80))
    const fins = (r, len, n, axis) => B.merged(k2('fin', r, len, n, axis), () => Array.from({ length: n }, (_, i) => {
      const a = (i / n) * PI * 2
      return axis === 'x' ? gBox(0, Math.cos(a) * r, Math.sin(a) * r, len, r * 0.09, r * 0.09, a, 0, 0) : gBox(Math.cos(a) * r, 0, Math.sin(a) * r, r * 0.09, len, r * 0.09, 0, -a, 0)
    }), m.func)
    const jbox = (at, w, h, d) => { B.box(w, h, d, m.func, { ...at, r: 0, o: true }); bar(B, w * 0.6, { x: at.x || 0, y: (at.y || 0) + h * 0.25, z: (at.z || 0) + d / 2 + 1.3 }) }
    if (p.type === 'endSuction') {
      const bl = 1150 * s, bw = 380 * s, pad = p.pad ? 150 : 0, ch = 100 * s, yb = pad + ch, mr = 135 * s, rv = mr * 1.28, ya = yb + rv + 40 * s
      if (p.pad) B.box(bl + 240, pad, bw + 240, m.func, { y: pad / 2, o: true, r: 0 })
      // 槽钢底架：两根纵向 C 形槽钢（开口朝外）+ 端部横梁
      const tw = 8 * s, fl = 45 * s
      B.merged(k2('chan', bl, bw, ch, tw, fl), () => [-1, 1].flatMap((k) => [
        gBox(0, ch / 2, k * (bw / 2 - tw / 2), bl, ch, tw), gBox(0, ch - tw / 2, k * (bw / 2 - fl / 2), bl, tw, fl), gBox(0, tw / 2, k * (bw / 2 - fl / 2), bl, tw, fl)])
        .concat([-1, 1].map((k) => gBox(k * (bl / 2 - tw / 2), ch / 2, 0, tw, ch, bw - 2 * tw))), m.body2, { y: pad, o: true })
      B.box(bl * 0.96, tw, bw - fl * 2, m.body2, { y: yb - tw / 2, r: 0, o: false })
      const vx = -bl * 0.33
      B.cyl(rv, 120 * s, m.body, { axis: 'x', x: vx, y: ya, seg: 20, o: true })
      B.cyl(rv * 0.66, 130 * s, m.body, { axis: 'x', x: vx, y: ya + rv * 0.3, z: rv * 0.3, seg: 16 })
      B.box(110 * s, ya - rv - yb + 10, 220 * s, m.body, { x: vx, y: (ya - rv + yb) / 2 + 5, r: 0 })
      B.nozzle('discharge', [vx, ya + rv * 0.6, rv * 0.42], '+y', Math.round(p.dn * 0.8), rv * 0.75, { medium: 'water' })
      B.nozzle('suction', [vx - 60 * s, ya, 0], '-x', p.dn, 170 * s, { medium: 'water' })
      B.cyl(80 * s, 260 * s, m.body, { axis: 'x', x: vx + 195 * s, y: ya, seg: 14, taper: 0.7, o: true })
      B.box(80 * s, ya - yb - 40 * s, 160 * s, m.body, { x: vx + 260 * s, y: (ya + yb) / 2 - 20 * s, r: 0 })
      // 联轴器护罩：半圆罩 + 底边
      const gl = 220 * s, gr = 95 * s, gx = vx + 440 * s
      B.geo(k2('cguard', gl, gr), () => xf(new THREE.CylinderGeometry(gr, gr, gl, 14, 1, false, PI, PI), 0, 0, 0, 0, 0, -PI / 2), m.body2, { x: gx, y: ya - gr * 0.15, o: true })
      B.box(gl, 10 * s, gr * 2, m.body2, { x: gx, y: ya - gr * 0.15, r: 0 })
      const mx = bl * 0.2, ml = 430 * s
      B.cyl(mr, ml, m.func, { axis: 'x', x: mx, y: ya, seg: 18, o: true })
      fins(mr, ml * 0.9, 12, 'x').position.set(mx, ya, 0)
      B.cyl(mr * 1.06, 120 * s, m.dark, { axis: 'x', x: mx + ml / 2 + 60 * s, y: ya, seg: 18, o: true })
      B.box(ml * 0.8, ya - mr - yb + 30 * s, mr * 1.5, m.func, { x: mx, y: (ya - mr + yb) / 2 + 15 * s, r: 0 })
      jbox({ x: mx - ml * 0.1, y: ya + mr + 40 * s, z: 0 }, 130 * s, 90 * s, 130 * s)
    } else {
      const rb = 130 * s, ya = 260 * s
      B.box(360 * s, 30 * s, 260 * s, m.body2, { y: 15 * s, r: 4 })
      B.cyl(rb, 260 * s, m.body, { y: ya, seg: 20, o: true })
      for (const k of [-1, 1]) B.nozzle(k < 0 ? 'suction' : 'discharge', [k * rb * 0.8, ya - 40 * s, 0], k < 0 ? '-x' : '+x', p.dn, 170 * s, { medium: 'water' })
      B.cyl(rb * 0.85, 220 * s, m.body, { y: ya + 240 * s, seg: 16, taper: 0.7, o: true })
      const mr = 135 * s, ml = 420 * s, my = ya + 350 * s + ml / 2
      B.cyl(mr, ml, m.func, { y: my, seg: 18, o: true })
      fins(mr, ml * 0.9, 12, 'y').position.set(0, my, 0)
      B.cyl(mr * 1.06, 110 * s, m.dark, { y: my + ml / 2 + 55 * s, seg: 18, o: true })
      jbox({ x: 0, y: my - ml * 0.1, z: mr + 40 * s }, 110 * s, 130 * s, 90 * s)
    }
    return B.done({ tier: p.type === 'inline' ? 'm' : 'l' })
  })

def('plateHeatExchanger', { label: '板式换热器', cat: '冷站/水泵房', mount: 'floor', tier: 'l', desc: '固定压紧板 + 一叠薄板片（片缝）+ 活动压紧板、上导杆 / 下导杆到支柱、长拉杆螺栓 + 螺母、四个法兰接口在固定板四角' },
  { plates: [40, 5, 200, 'int'], plateWidth: [480, 150, 1500], plateHeight: [1100, 300, 3000], dn: [80, 25, 400] },
  (B, p, m) => {
    const { plates, plateWidth: Wp, plateHeight: Hp, dn } = p, lp = plates * 3.6, slack = lp * 0.5 + 300
    const Lt = 70 + lp + 55 + slack + 80, x0 = -Lt / 2, yc = 160 + Hp / 2 + 60
    B.box(70, Hp + 160, Wp + 90, m.body, { x: x0 + 35, y: yc - 20, r: 6, o: true })
    B.box(110, 40, Wp + 160, m.body2, { x: x0 + 35, y: 20, r: 0 })
    const xp = x0 + 70
    B.box(lp, Hp * 0.97, Wp * 0.96, m.slot, { x: xp + lp / 2, y: yc, r: 0, o: false })
    const ns = Math.min(plates, 36), th = lp / ns
    B.merged(k2('plates', ns, th, Hp, Wp), () => Array.from({ length: ns }, (_, i) => gBox(xp + (i + 0.5) * th, 0, 0, th * 0.8, Hp, Wp)), m.steel, { y: yc })
    const xm = xp + lp
    B.box(55, Hp + 110, Wp + 70, m.body, { x: xm + 27.5, y: yc - 5, r: 5, o: true })
    const xc = x0 + Lt - 40
    B.box(80, yc + Hp / 2 + 130, 130, m.body2, { x: xc, y: (yc + Hp / 2 + 130) / 2, o: true, r: 0 })
    B.box(140, 30, 200, m.body2, { x: xc, y: 15 })
    B.box(Lt - 70, 60, 44, m.steel, { x: (x0 + 70 + xc + 40) / 2, y: yc + Hp / 2 + 100, o: true, r: 0 })
    B.box(Lt - 70, 40, 34, m.steel, { x: (x0 + 70 + xc + 40) / 2, y: yc - Hp / 2 - 70, r: 0 })
    const rodY = [yc + Hp * 0.42, yc + Hp * 0.12, yc - Hp * 0.18, yc - Hp * 0.45], rl = lp + 70 + 55 + 120, rx = x0 + rl / 2 - 40
    B.merged(k2('rods', rl, Wp, Hp, x0, xm), () => rodY.flatMap((y) => [-1, 1].flatMap((z) => [
      gCyl(rx, y - yc, z * (Wp / 2 + 50), 14, rl, 'x', 6),
      gCyl(x0 - 18, y - yc, z * (Wp / 2 + 50), 26, 30, 'x', 6), gCyl(xm + 55 + 18, y - yc, z * (Wp / 2 + 50), 26, 30, 'x', 6)])), m.steel, { y: yc })
    const nm = { 0: 'hotIn', 1: 'coldOut', 2: 'hotOut', 3: 'coldIn' }
    ;[[1, -1], [1, 1], [-1, -1], [-1, 1]].forEach(([vy, vz], i) => B.nozzle(nm[i], [x0, yc + vy * Hp * 0.38, vz * Wp * 0.3], '-x', dn, 170, { medium: 'water' }))
    B.plateTag(40, Hp * 0.12, { x: x0 + 35, y: yc, z: Wp / 2 + 46 })
    return B.done()
  })

def('butterflyValve', { label: '蝶阀', cat: '管路附件', mount: 'inline', tier: 'm', desc: '极薄对夹阀体夹在两片 PN16 管法兰间（贯穿螺栓）、长脖子、顶部蜗轮箱 + 手轮（gear）/ 手柄（lever）/ 电动头（electric，正面 12 mm 灯条）' },
  { dn: [150, 40, 1200], actuator: ['gear', ['gear', 'lever', 'electric']], flanges: [true, 'bool'] },
  (B, p, m) => {
    const od = pipeOD(p.dn), f = flangeSpec(p.dn), fo = f.od, t = Math.max(40, p.dn * 0.3), ft = f.t
    B.cyl(f.pcd / 2 - f.bolt * 0.9, t, m.func, { axis: 'x', seg: 20, o: true })
    for (const k of [-1, 1]) B.box(t * 0.8, fo * 0.12, fo * 0.18, m.func, { y: k * fo * 0.38, r: 0 })
    let half = t / 2
    if (p.flanges) {
      for (const k of [-1, 1]) {
        B.group({ x: k * (t / 2 + ft / 2), axis: 'x' }, () => { B.cyl(fo / 2, ft, m.steel, { seg: 20, o: true }) })
        B.cyl(od / 2, od * 0.6, m.pipe, { axis: 'x', x: k * (t / 2 + ft + od * 0.3), seg: 16 })
        B.bore(od, od * 0.6, { axis: 'x', x: k * (t / 2 + ft + od * 0.3) })
      }
      const bl = t + ft * 2 + f.bolt * 1.6
      B.merged(k2('bfbolts', p.dn, bl), () => Array.from({ length: f.n }, (_, i) => { const a = (i / f.n) * PI * 2 + PI / f.n; return gCyl(0, Math.cos(a) * f.pcd / 2, Math.sin(a) * f.pcd / 2, f.bolt * 0.5, bl, 'x', 6) }), m.steel)
      half = t / 2 + ft + od * 0.6
    } else B.bore(od, t, { axis: 'x' })
    B.port('a', [-half, 0, 0], [-1, 0, 0], p.dn, 'water'); B.port('b', [half, 0, 0], [1, 0, 0], p.dn, 'water')
    const nk = fo * 0.36 + p.dn * 0.55 + 50
    B.cyl(Math.max(14, od * 0.1), nk - fo * 0.36, m.func, { y: (nk + fo * 0.36) / 2, seg: 10 })
    B.box(Math.max(60, od * 0.5), 14, Math.max(60, od * 0.5), m.func, { y: nk })
    const s = Math.max(30, Math.min(160, od * 0.42))
    const ptr = actuator(B, p.actuator, s, { y: nk + 7 })
    B.hook('valve', (f) => { ptr.rotation.y = (1 - f) * -PI / 2 })
    return B.done()
  })

def('waterHeader', { label: '分 / 集水器', cat: '冷站/水泵房', mount: 'floor', tier: 'm', desc: '卧式圆筒（椭圆封头）+ 两只鞍座支腿，顶部一排带法兰的接管（名字按 nozzles 顺序，向上）、一端温度计 + 压力表、底部排污阀；冷站分水器 / 集水器、冷却水母管通用' },
  { length: [3000, 800, 8000], diameter: [500, 200, 1200], legHeight: [700, 200, 2000], nozzles: [['in1', 'in2', 'out1', 'out2'], 'array'], dn: [200, 25, 400] },
  (B, p, m) => {
    const L = p.length, R = p.diameter / 2, y = p.legHeight + R, names = p.nozzles.filter((x) => typeof x === 'string').slice(0, 12)
    B.cyl(R, L - R * 0.8, m.body, { axis: 'x', y, seg: 20, o: true })
    for (const k of [-1, 1]) B.cyl(R, R * 0.5, m.body, { axis: 'x', x: k * (L / 2 - R * 0.4 + R * 0.2), y, seg: 20, taper: 0.55, rz: k < 0 ? PI : 0 })
    for (const x of [-L * 0.32, L * 0.32]) {
      B.box(R * 1.2, p.legHeight + R * 0.4, 120, m.body2, { x, y: (p.legHeight + R * 0.4) / 2, r: 0 })
      B.box(R * 1.6, 16, 260, m.body2, { x, y: 8 })
    }
    const n = Math.max(1, names.length), pitch = (L - R * 2) / n
    names.forEach((nm, i) => B.nozzle(nm, [-L / 2 + R + pitch * (i + 0.5), y + R * 0.8, 0], '+y', p.dn, R * 0.2 + 260, { medium: 'water' }))
    B.cyl(10, 60, m.steel, { axis: 'z', x: L / 2 - R * 1.2, y, z: R + 20, seg: 8 })
    gaugeHead(B, 100, { x: L / 2 - R * 1.2, y, z: R + 70 })
    B.cyl(14, 120, m.steel, { x: 0, y: y - R - 50, seg: 8 })
    B.plateTag(Math.min(400, L * 0.15), 120, { y, z: R + 3 })
    return B.done()
  })

def('airHandler', { label: '空调末端（组合式空调箱）', cat: '冷站/水泵房', mount: 'floor', tier: 'l', desc: '组合式空调箱示意：分段箱体（混风 / 过滤 / 表冷 / 风机 / 送风）+ 竖向分段缝、检修门把手、表冷段侧面进出水接管（in 下、out 上）、顶部送风口 + 风管短节；用来代表「末端 / 用冷区域」' },
  { length: [3200, 1500, 8000], width: [1600, 800, 3500], height: [1800, 900, 3500], dn: [100, 25, 300] },
  (B, p, m) => {
    const { length: L, width: W, height: H } = p
    B.box(L, 120, W, m.body2, { y: 60, r: 0 })
    B.box(L, H - 120, W, m.body, { y: 120 + (H - 120) / 2, o: true })
    const segs = [0.18, 0.14, 0.2, 0.28, 0.2]
    let x = -L / 2
    for (const f of segs) {
      x += f * L
      if (x < L / 2 - 1) B.box(14, H - 120, W + 6, m.body2, { x, y: 120 + (H - 120) / 2, cast: false })
    }
    for (const fx of [0.09, 0.66]) B.box(30, 160, 30, m.steel, { x: -L / 2 + fx * L, y: H * 0.55, z: W / 2 + 18 })
    B.box(L * 0.2, H * 0.36, 6, m.slot, { x: -L / 2 + 0.62 * L, y: H * 0.6, z: W / 2 + 4, cast: false })
    B.box(L * 0.18, 260, W * 0.55, m.func, { x: L * 0.3, y: H + 130 })
    B.box(L * 0.2, 40, W * 0.6, m.steel, { x: L * 0.3, y: H + 270 })
    const cx = -L / 2 + 0.42 * L
    B.nozzle('in', [cx - 120, H * 0.32, -W / 2], '-z', p.dn, 320, { medium: 'water' })
    B.nozzle('out', [cx + 120, H * 0.72, -W / 2], '-z', p.dn, 320, { medium: 'water' })
    B.plateTag(360, 160, { x: -L / 2 + 0.3 * L, y: H * 0.78, z: W / 2 + 4 })
    topStrip(B, L * 0.12, W * 0.3, H + 6, { x: -L * 0.3 })
    return B.done()
  })

def('magFlowmeter', { label: '电磁流量计', cat: '冷站/水泵房', mount: 'inline', tier: 'm', desc: '两端 PN16 法兰 + 中间鼓腰短管、顶部颈部托圆形表头（显示窗 + LED 状态灯 + 底部电缆接头）；没有插入件' },
  { dn: [100, 10, 1000] },
  (B, p, m) => {
    const od = pipeOD(p.dn), fo = flangeOD(p.dn), Lf = Math.max(150, p.dn * 2 + 50), ft = flangeT(p.dn), rb = fo * 0.42
    for (const k of [-1, 1]) B.flange(p.dn, { axis: 'x', x: k * (Lf / 2 - ft / 2), t: ft })
    B.lathe(k2('mag', od, rb, Lf, ft), () => [[od / 2, -Lf / 2 + ft], [rb * 0.92, -Lf * 0.32], [rb, -Lf * 0.18], [rb, Lf * 0.18], [rb * 0.92, Lf * 0.32], [od / 2, Lf / 2 - ft]], m.body, { axis: 'x', seg: 20, o: true, t: true })
    for (const k of [-1, 1]) B.port(k < 0 ? 'a' : 'b', [k * Lf / 2, 0, 0], [k, 0, 0], p.dn, 'water')
    const hs = Math.min(1.6, Math.max(0.8, p.dn / 100)), hr = 75 * hs, ny = rb + 70 * hs
    B.cyl(28 * hs, ny - rb + 20, m.body, { y: rb + (ny - rb) / 2 - 10, seg: 12 })
    B.box(80 * hs, 30 * hs, 80 * hs, m.body, { y: ny, r: 0 })
    const hy = ny + 15 * hs + hr
    B.cyl(hr, 70 * hs, m.body, { axis: 'z', y: hy, seg: 22, o: true, t: true })
    B.cyl(hr * 0.76, 3, m.steel, { axis: 'z', y: hy, z: 35 * hs + 1, seg: 22, cast: false, o: false })
    B.cyl(hr * 0.66, 2, m.screen, { axis: 'z', y: hy, z: 35 * hs + 2, seg: 22, cast: false, o: false })
    dot(B, 2.5, { x: hr * 0.62, y: hy + hr * 0.6, z: 35 * hs + 1 })
    for (const k of [-1, 1]) B.cyl(9 * hs, 22 * hs, m.dark, { x: k * hr * 0.4, y: hy - hr * 0.92, seg: 8 })
    return B.done()
  })

def('tempSensor', { label: '插入式温度传感器', cat: '冷站/水泵房', mount: 'tap', tier: 's', desc: '管道焊接座 + 六角螺纹 + 细杆（向下插入管内）+ 颈部 + 圆形铝接线盒（蘑菇头）+ 侧面电缆接头；transmitter 款带显示' },
  { insertion: [100, 30, 500], head: ['round', ['round', 'transmitter']] },
  (B, p, m) => {
    B.cyl(4, p.insertion, m.steel, { y: -p.insertion / 2, seg: 8 })
    B.cyl(14, 25, m.steel, { y: 12.5, seg: 12 })
    B.cyl(13, 15, m.steel, { y: 32.5, seg: 6 })
    B.cyl(6, 60, m.steel, { y: 70, seg: 8 })
    const hy = 100
    if (p.head === 'round') {
      B.cyl(36, 40, m.func, { y: hy + 20, seg: 18, o: true })
      B.sph(36, m.func, { y: hy + 40, s: [1, 0.35, 1], seg: 12, half: true })
      B.cyl(7, 24, m.dark, { axis: 'x', x: 44, y: hy + 18, seg: 8 })
    } else {
      B.cyl(40, 50, m.func, { axis: 'z', y: hy + 42, seg: 18, o: true })
      B.cyl(30, 2, m.screen, { axis: 'z', y: hy + 42, z: 26, seg: 18, cast: false })
      B.cyl(7, 24, m.dark, { axis: 'x', x: 50, y: hy + 42, seg: 8 })
      B.box(20, 10, 30, m.func, { y: hy + 2 })
    }
    B.port('process', [0, 0, 0], [0, -1, 0], 15, 'water')
    return B.done()
  })

def('yStrainer', { label: 'Y 型过滤器', cat: '管路附件', mount: 'inline', tier: 'm', desc: '直通阀体 + 45° 向下斜出的滤网腔（长 ≈ 1.2 倍管径）+ 法兰端盖 + 排污丝堵；DN ≥ 50 法兰带螺栓，以下为螺纹' },
  { dn: [50, 15, 400] },
  (B, p, m) => {
    const od = pipeOD(p.dn), flanged = p.dn >= 50, ft = flangeT(p.dn), L = flanged ? od * 2.4 + 2 * ft + 40 : od * 2.6
    B.cyl(od * 0.62, L - (flanged ? 2 * ft : od), m.func, { axis: 'x', seg: 16, o: true })
    B.sph(od * 0.7, m.func, { seg: 12 })
    const ll = od * 1.2 + od * 0.5, c = Math.SQRT1_2 // 斜支管从主轴中心伸出，露出主管外的部分 ≈ 1.2 倍管径
    B.cyl(od * 0.5, ll, m.func, { x: c * ll * 0.5, y: -c * ll * 0.5, rz: PI / 4, seg: 14, o: true })
    const capT = Math.max(10, od * 0.18), ce = ll + capT / 2
    B.cyl(od * 0.68, capT, m.steel, { x: c * ce, y: -c * ce, rz: PI / 4, seg: 14, o: true }) // 端盖
    if (p.dn >= 50) B.merged(k2('ycapb', od, capT), () => Array.from({ length: 4 }, (_, i) => { const a = (i / 4) * PI * 2 + PI / 4; return gCyl(Math.cos(a) * od * 0.56, 0, Math.sin(a) * od * 0.56, Math.max(3, od * 0.05), capT + 8, 'y', 6) }), m.steel, { x: c * ce, y: -c * ce, rz: PI / 4 })
    const pe = ll + capT + od * 0.1
    B.cyl(od * 0.13, od * 0.2, m.dark, { x: c * pe, y: -c * pe, rz: PI / 4, seg: 6 }) // 排污丝堵
    for (const k of [-1, 1]) {
      if (flanged) B.flange(p.dn, { axis: 'x', x: k * (L / 2 - ft / 2) })
      else { hexEnd(B, od, od * 0.5, { x: k * (L / 2 - od * 0.25) }); B.bore(od, od * 0.5, { axis: 'x', x: k * (L / 2 - od * 0.25) }) }
      B.port(k < 0 ? 'in' : 'out', [k * L / 2, 0, 0], [k, 0, 0], p.dn, 'water')
    }
    return B.done({ tier: flanged ? 'm' : 's' })
  })

// ======================= 通用 =======================
/** 折线 → 带圆角的采样点（弯头按 bend 半径，二次贝塞尔近似圆弧） */
function roundPath(pts, R) {
  const P = pts.map((a) => new THREE.Vector3(a[0], a[1], a[2])).filter((v, i, a) => i === 0 || v.distanceTo(a[i - 1]) > 0.5)
  if (P.length < 2) return P
  const out = [P[0].clone()]
  for (let i = 1; i < P.length - 1; i++) {
    const a = P[i - 1], b = P[i], c = P[i + 1]
    const d1 = b.clone().sub(a), d2 = c.clone().sub(b), l1 = d1.length(), l2 = d2.length()
    d1.normalize(); d2.normalize()
    const ang = Math.acos(Math.min(1, Math.max(-1, d1.dot(d2))))
    if (ang < 1e-3) { out.push(b.clone()); continue }
    const t = Math.min(R * Math.tan(ang / 2), l1 * 0.48, l2 * 0.48)
    const p0 = b.clone().addScaledVector(d1, -t), p2 = b.clone().addScaledVector(d2, t)
    const n = Math.max(3, Math.ceil(ang / (PI / 12)))
    const bz = new THREE.QuadraticBezierCurve3(p0, b, p2)
    for (let k = 0; k <= n; k++) out.push(bz.getPoint(k / n))
  }
  out.push(P[P.length - 1].clone())
  return out
}
/** 沿采样点扫掠圆管（平行移动标架），UV.y = 累计长度 / 1050 mm（流光周期） */
function sweepTube(S, r, radial = 14) {
  const n = S.length, pos = [], nor = [], uv = [], idx = []
  const T = S.map((p, i) => S[Math.min(n - 1, i + 1)].clone().sub(S[Math.max(0, i - 1)]).normalize())
  let N = new THREE.Vector3(0, 1, 0)
  if (Math.abs(T[0].dot(N)) > 0.9) N.set(1, 0, 0)
  N.sub(T[0].clone().multiplyScalar(T[0].dot(N))).normalize()
  let s = 0
  const v = new THREE.Vector3()
  for (let i = 0; i < n; i++) {
    if (i > 0) { s += S[i].distanceTo(S[i - 1]); N.sub(T[i].clone().multiplyScalar(T[i].dot(N))).normalize() }
    const Bn = T[i].clone().cross(N)
    for (let j = 0; j <= radial; j++) {
      const a = (j / radial) * PI * 2
      v.copy(N).multiplyScalar(Math.cos(a)).addScaledVector(Bn, Math.sin(a))
      nor.push(v.x, v.y, v.z); pos.push(S[i].x + v.x * r, S[i].y + v.y * r, S[i].z + v.z * r); uv.push(j / radial, s / 1050)
    }
  }
  for (let i = 0; i < n - 1; i++) for (let j = 0; j < radial; j++) {
    const a = i * (radial + 1) + j, b = a + radial + 1
    idx.push(a, a + 1, b, b, a + 1, b + 1)
  }
  const g = new THREE.BufferGeometry()
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3))
  g.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3))
  g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2))
  g.setIndex(idx)
  return g
}
const quatTo = (d) => new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), d.clone().normalize())

def('pipe', { label: '管道（按路径）', cat: '管路附件', mount: 'path', tier: 'm', desc: '直管 + 自动弯头（按 bendRadius × 外径），端部 PN16 法兰可选（DN ≥ 50 带螺栓），水平段下可自动加落地支架；setFlow(true) 显示流光（方向 = 路径方向）' },
  { path: [[[-600, 0, 0], [0, 0, 0], [0, 0, 500], [600, 0, 500]], 'array'], dn: [50, 8, 600], bendRadius: [1.5, 1, 5], medium: ['air', ['air', 'water', 'chw_s', 'chw_r', 'cw_s', 'cw_r']], flanges: ['ends', ['ends', 'none', 'start', 'end']], supports: [false, 'bool'] },
  (B, p, m) => {
    const od = pipeOD(p.dn)
    // 路径清洗（Codex 1）：逐点校验 → 深拷贝 → 去掉与上一保留点重合的点 → 至少两点；结果写回 params.path
    const path = []
    for (const a of p.path) {
      if (!Array.isArray(a) || a.length < 3) continue
      const v = a.slice(0, 3).map(Number)
      if (!v.every(Number.isFinite)) continue
      const last = path[path.length - 1]
      if (last && Math.hypot(v[0] - last[0], v[1] - last[1], v[2] - last[2]) <= 0.5) continue
      path.push(v)
    }
    if (path.length < 2) { warn('pipe', 'path 至少两个不重合的 [x,y,z] 点，用默认 1 m 直管', 'path:short'); path.splice(0, path.length, [0, 0, 0], [1000, 0, 0]) }
    p.path = path
    const S = roundPath(path, p.bendRadius * od)
    // 冷冻水管带保温（铝皮外护，外径 + 2 × 50 mm）；冷却水管刷漆不保温
    const ins = p.medium === 'chw_s' || p.medium === 'chw_r'
    B.flow(B.geo(k2('pipe', JSON.stringify(path), od, p.bendRadius, ins), () => sweepTube(S, od / 2 + (ins ? 50 : 0)), m['pipe_' + p.medium] || (ins ? m.alu : m.pipe), { o: false }), p.medium)
    const d0 = S[1].clone().sub(S[0]).normalize(), d1 = S[S.length - 1].clone().sub(S[S.length - 2]).normalize()
    const ends = [[S[0], d0.clone().negate(), 'a'], [S[S.length - 1], d1, 'b']]
    const ft = flangeT(p.dn)
    for (const [pt, d, name] of ends) {
      B.port(name, [pt.x, pt.y, pt.z], [d.x, d.y, d.z], p.dn, p.medium)
      const c = pt.clone().addScaledVector(d, -ft / 2)
      if (p.flanges === 'ends' || (p.flanges === 'start' && name === 'a') || (p.flanges === 'end' && name === 'b')) B.flange(p.dn, { x: c.x, y: c.y, z: c.z, q: quatTo(d) })
      else B.bore(od, 2, { x: pt.x, y: pt.y, z: pt.z, q: quatTo(d) })
    }
    if (p.supports) for (let i = 0; i < path.length - 1; i++) {
      const a = new THREE.Vector3(...path[i]), b = new THREE.Vector3(...path[i + 1])
      if (Math.abs(a.y - b.y) > 1 || a.y - od < 150) continue
      const len = a.distanceTo(b), k = len < 600 ? 0 : Math.max(1, Math.floor(len / 1500))
      for (let j = 1; j <= k; j++) {
        const c = a.clone().lerp(b, j / (k + 1)), hy = c.y - od / 2
        B.cyl(Math.max(16, od * 0.25), hy, m.body2, { x: c.x, y: hy / 2, z: c.z, seg: 8 })
        B.box(Math.max(120, od * 2), 10, Math.max(120, od * 2), m.body2, { x: c.x, y: 5, z: c.z })
        B.box(od * 1.6, 12, Math.max(40, od * 0.6), m.body2, { x: c.x, y: hy - 6, z: c.z, ry: Math.atan2(b.x - a.x, b.z - a.z) + PI / 2 })
      }
    }
    return B.done({ shadow: false })
  })

def('hose', { label: '软管（气管）', cat: '管路附件', mount: 'path', tier: 's', desc: '柔性气管 / 软管：过路径点的平滑曲线（Catmull-Rom），两端快插护套；setFlow(true) 显示流光（方向 = 路径方向）' },
  { path: [[[0, 0, 0], [300, -150, 0], [600, 0, 0]], 'array'], od: [10, 4, 60], medium: ['air', ['air', 'water']] },
  (B, p, m) => {
    const pts = []
    for (const a of p.path) {
      if (!Array.isArray(a) || a.length < 3) continue
      const v = new THREE.Vector3(...a.slice(0, 3).map(Number))
      if (![v.x, v.y, v.z].every(Number.isFinite)) continue
      if (pts.length && v.distanceTo(pts[pts.length - 1]) <= 0.5) continue
      pts.push(v)
    }
    if (pts.length < 2) { warn('hose', 'path 至少两个不重合的点，用默认', 'path:short'); pts.splice(0, pts.length, new THREE.Vector3(), new THREE.Vector3(600, 0, 0)) }
    p.path = pts.map((v) => [v.x, v.y, v.z])
    const curve = new THREE.CatmullRomCurve3(pts, false, 'centripetal')
    const n = Math.min(160, Math.max(12, Math.round(curve.getLength() / 25)))
    const S = curve.getSpacedPoints(n)
    B.flow(B.geo(k2('hose', JSON.stringify(p.path), p.od), () => sweepTube(S, p.od / 2, 8), m.pipe, { o: false }), p.medium)
    const ends = [[S[0], S[0].clone().sub(S[1]).normalize(), 'a'], [S[n], S[n].clone().sub(S[n - 1]).normalize(), 'b']]
    for (const [pt, d, name] of ends) {
      B.port(name, [pt.x, pt.y, pt.z], [d.x, d.y, d.z], 0, p.medium)
      const c = pt.clone().addScaledVector(d, -12)
      B.cyl(p.od * 0.85, 24, m.dark, { x: c.x, y: c.y, z: c.z, q: quatTo(d), seg: 10 })
    }
    return B.done({ shadow: false })
  })

def('pipeElbow', { label: '弯头', cat: '管路附件', mount: 'inline', tier: 's', desc: '任意角度弯头（15°~180°，按真实圆弧构造）：沿 +X 进入、在 XY 平面内向 +Y 转；ends = weld（对焊坡口端，默认）/ flange（PN16 法兰）；端面内凹深色通径；静态件不带流光' },
  { dn: [50, 8, 600], angle: [90, 15, 180], bendRadius: [1.5, 1, 5], medium: ['air', ['air', 'water']], ends: ['weld', ['weld', 'flange']] },
  (B, p, m) => {
    const od = pipeOD(p.dn), R = p.bendRadius * od, a = (p.angle * PI) / 180, e = p.ends === 'flange' ? flangeT(p.dn) + 10 : 10
    // 原点 = 进口直段与圆弧切点；圆弧中心 (0, R)；出口方向 (cos a, sin a)
    const S = [new THREE.Vector3(-e, 0, 0)]
    const n = Math.max(3, Math.ceil(a / (PI / 8)))
    for (let k = 0; k <= n; k++) { const t = (k / n) * a; S.push(new THREE.Vector3(R * Math.sin(t), R * (1 - Math.cos(t)), 0)) }
    const dir = new THREE.Vector3(Math.cos(a), Math.sin(a), 0), pe = S[S.length - 1].clone()
    S.push(pe.clone().addScaledVector(dir, e))
    B.geo(k2('elbow', od, p.angle, p.bendRadius, e), () => sweepTube(S, od / 2, 10), m.pipe, { o: false })
    for (const [pt, d, nme] of [[S[0], new THREE.Vector3(-1, 0, 0), 'a'], [S[S.length - 1], dir, 'b']]) {
      if (p.ends === 'flange') { const t = flangeT(p.dn), c = pt.clone().addScaledVector(d, -t / 2); B.flange(p.dn, { x: c.x, y: c.y, z: c.z, q: quatTo(d) }) }
      else { const c = pt.clone().addScaledVector(d, -2); B.cyl(od / 2 + 0.8, 4, m.steel, { x: c.x, y: c.y, z: c.z, q: quatTo(d), seg: 12, o: false }); B.bore(od, 4, { x: c.x, y: c.y, z: c.z, q: quatTo(d) }) }
      B.port(nme, [pt.x, pt.y, pt.z], [d.x, d.y, d.z], p.dn, p.medium)
    }
    return B.done({ shadow: false, tier: p.ends === 'flange' ? 'm' : 's' })
  })

def('pipeTee', { label: '三通', cat: '管路附件', mount: 'inline', tier: 's', desc: '主管沿 X、支管朝 +Y（可异径），对焊端口环 + 端面内凹深色通径；静态件不带流光' },
  { dn: [50, 8, 600], branchDn: [50, 8, 600], medium: ['air', ['air', 'water']] },
  (B, p, m) => {
    const od = pipeOD(p.dn), bdn = Math.min(p.branchDn, p.dn), ob = pipeOD(bdn), L = od * 2.6
    B.cyl(od / 2, L, m.pipe, { axis: 'x', seg: 14, o: true })
    B.cyl(ob / 2, od * 1.3, m.pipe, { y: od * 0.65, seg: 14, o: true })
    for (const k of [-1, 1]) { B.cyl(od / 2 + 0.8, 4, m.steel, { axis: 'x', x: k * (L / 2 - 2), seg: 12, o: false }); B.bore(od, 4, { axis: 'x', x: k * (L / 2 - 2) }) }
    B.cyl(ob / 2 + 0.8, 4, m.steel, { y: od * 1.3 - 2, seg: 12, o: false }); B.bore(ob, 4, { y: od * 1.3 - 2 })
    B.port('a', [-L / 2, 0, 0], [-1, 0, 0], p.dn, p.medium); B.port('b', [L / 2, 0, 0], [1, 0, 0], p.dn, p.medium)
    B.port('branch', [0, od * 1.3, 0], [0, 1, 0], bdn, p.medium)
    return B.done({ shadow: false })
  })

def('cableTray', { label: '电缆桥架', cat: '通用', mount: 'floor', tier: 'm', desc: '槽式（底板冲孔 + 侧板翻边）或梯式（两侧 C 型边梁 + 横档，至少一根），可带盖板；沿 X，原点 = 底面中心' },
  { length: [2000, 200, 6000], width: [300, 50, 1000], height: [100, 30, 300], kind: ['trough', ['trough', 'ladder']], cover: [false, 'bool'] },
  (B, p, m) => {
    const { length: L, width: w, height: h } = p
    for (const s of [-1, 1]) {
      B.box(L, h, 3, m.steel, { y: h / 2, z: s * (w / 2 - 1.5), o: true })
      B.box(L, 3, 14, m.steel, { y: h - 1.5, z: s * (w / 2 - 8.5) })
      if (p.kind === 'ladder') B.box(L, 3, 14, m.steel, { y: 1.5, z: s * (w / 2 - 8.5) })
    }
    if (p.kind === 'trough') {
      B.box(L, 3, w - 6, m.steel, { y: 1.5 })
      const nx = Math.max(1, Math.floor(L / 70)), nz = Math.max(1, Math.floor(w / 110))
      B.merged(k2('trayhole', L, w, nx, nz), () => Array.from({ length: nx * nz }, (_, i) => gQuad(-L / 2 + ((i % nx) + 0.5) * L / nx, 0, -w / 2 + 10 + ((i / nx | 0) + 0.5) * (w - 20) / nz, 30, 7, -PI / 2)), m.slot, { y: 3.1, cast: false })
    } else {
      const n = Math.max(1, Math.floor(L / 300)) // Codex 2：短梯式桥架至少一根横档
      B.merged(k2('rungs', L, w, n), () => Array.from({ length: n }, (_, i) => gBox(-L / 2 + (i + 0.5) * L / n, 6, 0, 30, 12, w - 6)), m.steel)
    }
    if (p.cover) B.box(L, 3, w + 10, m.steel, { y: h + 3, o: true })
    return B.done()
  })

def('rackCabinet', { label: '机柜', cat: '通用', mount: 'floor', tier: 'l', desc: '19 英寸网络 / 服务器机柜（默认 600 宽 × 1000 深 × 2000 高）：网孔门（mesh，竖条格栅）/ 玻璃门（glass，可见内部 1U 设备）/ 实门；门把手锁、顶部风扇孔、调平脚；门可开；门顶 94% 高度灯条' },
  { width: [600, 450, 1000], depth: [1000, 450, 1200], height: [2000, 500, 2400], door: ['glass', ['glass', 'mesh', 'solid']], devices: [3, 0, 12, 'int'], open: [false, 'bool'] },
  (B, p, m) => {
    const { width: W, depth: D, height: H } = p, t = 20, base = 60
    B.box(W, H - base, t, m.body2, { y: base + (H - base) / 2, z: -D / 2 + t / 2, o: true, r: 0 })
    for (const s of [-1, 1]) B.box(t, H - base, D, m.body2, { x: s * (W / 2 - t / 2), y: base + (H - base) / 2, o: true, r: 0 })
    B.box(W, 40, D, m.body2, { y: H - 20, o: true, r: 0 })
    B.box(W, 40, D, m.body2, { y: base + 20, r: 0 })
    B.merged(k2('rackvent', W, D), () => Array.from({ length: 2 }, (_, i) => gCyl((i - 0.5) * W * 0.4, 0, 0, W * 0.14, 1, 'y', 16)), m.slot, { y: H + 0.6, cast: false })
    for (const x of [-1, 1]) for (const z of [-1, 1]) B.cyl(22, base, m.dark, { x: x * (W / 2 - 50), y: base / 2, z: z * (D / 2 - 50), seg: 8 })
    const zr = D / 2 - 90
    for (const s of [-1, 1]) B.box(16, H - base - 80, 3, m.steel, { x: s * 232, y: base + (H - base) / 2, z: zr })
    const maxDev = Math.max(0, Math.floor((H - base - 160) / 90))
    if (p.devices > maxDev) warn('rackCabinet', `高度 ${H} 最多放 ${maxDev} 台 1U 设备`, 'devices:fit')
    for (let i = 0; i < Math.min(p.devices, maxDev); i++) {
      const y = H - 120 - i * 90
      if (i % 2 === 0) B.attach(B.make('networkSwitch', { ports: 24, rack: true, sfp: 2 }), 0, y, zr - 120)
      else { B.box(440, 44, 60, m.dark, { y: y + 22, z: zr - 30 }); B.merged('patch', () => rj45Row(24, 17), m.slot, { y: y + 22, z: zr + 1, cast: false }) }
    }
    const dw = W - 4, dh = H - base - 10
    const door = B.group({ x: W / 2, z: D / 2 }, () => {
      if (p.door === 'glass') {
        B.merged(k2('dframe', dw, dh), () => [gBox(0, dh / 2 - 30, 0, dw, 60, 20), gBox(0, -dh / 2 + 30, 0, dw, 60, 20), gBox(-dw / 2 + 30, 0, 0, 60, dh, 20), gBox(dw / 2 - 30, 0, 0, 60, dh, 20)], m.body2, { x: -dw / 2, y: base + dh / 2 + 5, z: 10, o: true })
        B.box(dw - 100, dh - 100, 4, m.glass, { x: -dw / 2, y: base + dh / 2 + 5, z: 10, cast: false })
      } else if (p.door === 'mesh') {
        // 网孔门：外框 + 竖条格栅（条状，面数远低于孔阵）
        B.merged(k2('dframe', dw, dh), () => [gBox(0, dh / 2 - 60, 0, dw, 120, 20), gBox(0, -dh / 2 + 60, 0, dw, 120, 20), gBox(-dw / 2 + 40, 0, 0, 80, dh, 20), gBox(dw / 2 - 40, 0, 0, 80, dh, 20)], m.body2, { x: -dw / 2, y: base + dh / 2 + 5, z: 10, o: true })
        const nb = Math.floor((dw - 160) / 14)
        B.box(dw - 160, dh - 240, 2, m.slot, { x: -dw / 2, y: base + dh / 2 + 5, z: 4, cast: false, o: false })
        B.merged(k2('meshbar', dw, dh, nb), () => Array.from({ length: nb }, (_, i) => gBox(-(dw - 160) / 2 + (i + 0.5) * (dw - 160) / nb, 0, 0, (dw - 160) / nb * 0.55, dh - 240, 6)), m.body2, { x: -dw / 2, y: base + dh / 2 + 5, z: 10 })
      } else {
        B.box(dw, dh, 20, m.body2, { x: -dw / 2, y: base + dh / 2 + 5, z: 10, o: true })
        B.merged(k2('dvent', dw), () => Array.from({ length: 8 }, (_, i) => gQuad(0, i * 14, 0, dw * 0.5, 5)), m.slot, { x: -dw / 2, y: base + 120, z: 20.4, cast: false })
      }
      B.box(26, 220, 24, m.dark, { x: -dw + 50, y: base + dh * 0.5, z: 30, r: 0 })
      B.lamp(B.box(dw * 0.5, 12, 3, m.body, { x: -dw / 2, y: H * 0.94, z: 21.5 }))
    })
    B.hook('door', (open) => { door.rotation.y = open ? 1.9 : 0 })
    return B.done({ doorOpen: p.open })
  })

def('pegboardShelf', { label: '洞洞板货架', cat: '通用', mount: 'floor', tier: 'l', desc: '四根带孔角钢立柱 + 多层层板（前后翻边）+ 背面洞洞板（孔阵合并为一个网格，孔距自动放大以控面数）；尺寸 / 层数可调' },
  { width: [1200, 400, 3000], depth: [500, 250, 1000], height: [1800, 600, 2600], shelves: [4, 1, 8, 'int'], pegboard: [true, 'bool'], pegPitch: [50, 25, 200], levels: [[], 'array'], boards: [1, 1, 4, 'int'] },
  (B, p, m) => {
    const { width: W, depth: D, height: H, shelves: n } = p, a = 40, t = 3
    B.merged(k2('posts', W, D, H), () => [[-1, -1], [-1, 1], [1, -1], [1, 1]].flatMap(([sx, sz]) => [
      gBox(sx * (W / 2 - a / 2), H / 2, sz * (D / 2 - t / 2), a, H, t), gBox(sx * (W / 2 - t / 2), H / 2, sz * (D / 2 - a / 2), t, H, a)]), m.body2, { o: true })
    const nh = Math.floor((H - 60) / 50)
    B.merged(k2('postholes', W, D, H), () => [-1, 1].flatMap((sx) => Array.from({ length: nh }, (_, i) => gQuad(sx * (W / 2 - a / 2), 40 + i * 50, D / 2 + 0.3, 8, 20))), m.slot, { cast: false })
    // levels：各层板中心高度（mm，可调层高的货架按现场填）；不给则均分
    const lv = (p.levels || []).map(Number).filter((v) => Number.isFinite(v) && v >= 30 && v <= H - 9).sort((a, b) => a - b)
    const ys = lv.length ? lv : n === 1 ? [H * 0.45] : Array.from({ length: n }, (_, i) => 120 + (i * (H - 160)) / (n - 1))
    ys.forEach((y, i) => B.slot('level' + i, { kind: 'surface', pos: [0, y + 9, 0], size: [W - 2 * t, D - 2 * t], step: 10 }))
    for (const y of ys) {
      B.box(W - 2 * t, 18, D - 2 * t, m.body2, { y, o: true, r: 0 })   // 货架属次级结构（body2），不抢设备
      for (const s of [-1, 1]) B.box(W - 2 * t, 36, 3, m.body2, { y: y - 9, z: s * (D / 2 - 4), o: false })
    }
    if (p.pegboard) {
      const y0 = ys[0] + 10, ph = H - y0 - 10, pw = W - 2 * a
      // boards：背板块数（上下拼，块间 6 mm 缝 + 一根横撑）
      const nb = p.boards, bh = (ph - (nb - 1) * 6) / nb
      for (let i = 0; i < nb; i++) B.box(pw, bh, 4, m.func, { y: y0 + bh / 2 + i * (bh + 6), z: -D / 2 + 8, o: true, r: 0 })
      for (let i = 1; i < nb; i++) B.box(pw + 2 * a - 2 * t, 24, 4, m.body2, { y: y0 + i * (bh + 6) - 3, z: -D / 2 + 4, o: false })
      B.slot('board', { kind: 'board', pos: [0, 0, -D / 2 + 10], normal: [0, 0, 1], size: [pw, ph], range: [y0, y0 + ph], step: p.pegPitch / 2 })
      let pitch = p.pegPitch
      while ((pw / pitch) * (ph / pitch) > 500) pitch *= 1.15
      const nx = Math.floor(pw / pitch), ny = Math.floor(ph / pitch)
      B.merged(k2('peg', nx, ny, pitch, p.pegPitch), () => Array.from({ length: nx * ny }, (_, i) => gQuad(((i % nx) - (nx - 1) / 2) * pitch, ((i / nx | 0) - (ny - 1) / 2) * pitch, 0, Math.min(10, p.pegPitch * 0.26), Math.min(10, p.pegPitch * 0.26))), m.slot, { y: y0 + ph / 2, z: -D / 2 + 10.2, cast: false })
    }
    for (const x of [-1, 1]) for (const z of [-1, 1]) B.cyl(14, 14, m.dark, { x: x * (W / 2 - 20), y: 0, z: z * (D / 2 - 20), seg: 8 })
    return B.done()
  })

// ======================= 便捷导出 =======================
/** 默认库实例（深色主题，惰性创建）；需要多主题 / 多场景隔离时自己 createLibrary() */
export function getDefaultLibrary() { return (_default ||= createLibrary()) }
const bind = (t) => (params) => getDefaultLibrary().create(t, params)
export const createScrewCompressor = bind('screwCompressor')
export const createPistonCompressor = bind('pistonCompressor')
export const createAirTank = bind('airTank')
export const createRefrigeratedDryer = bind('refrigeratedDryer')
export const createAdsorptionDryer = bind('adsorptionDryer')
export const createLineFilter = bind('lineFilter')
export const createRegulatorFilter = bind('regulatorFilter')
export const createManifold = bind('manifold')
export const createPressureTransmitter = bind('pressureTransmitter')
export const createPressureGauge = bind('pressureGauge')
export const createBallValve = bind('ballValve')
export const createDistributionBox = bind('distributionBox')
export const createMcb = bind('mcb')
export const createRcd = bind('rcd')
export const createDinMeter = bind('dinMeter')
export const createDinPowerSupply = bind('dinPowerSupply')
export const createDinModule = bind('dinModule')
export const createTerminalBlock = bind('terminalBlock')
export const createDinRail = bind('dinRail')
export const createCurrentTransformer = bind('currentTransformer')
export const createWireDuct = bind('wireDuct')
export const createSmartPlug = bind('smartPlug')
export const createPowerStrip = bind('powerStrip')
export const createControlCabinet = bind('controlCabinet')
export const createEdgeGateway = bind('edgeGateway')
export const createLoraGateway = bind('loraGateway')
export const createWirelessSensor = bind('wirelessSensor')
export const createNetworkSwitch = bind('networkSwitch')
export const createRouter4g = bind('router4g')
export const createChiller = bind('chiller')
export const createCoolingTower = bind('coolingTower')
export const createCentrifugalPump = bind('centrifugalPump')
export const createPlateHeatExchanger = bind('plateHeatExchanger')
export const createButterflyValve = bind('butterflyValve')
export const createMagFlowmeter = bind('magFlowmeter')
export const createWaterHeader = bind('waterHeader')
export const createAirHandler = bind('airHandler')
export const createTempSensor = bind('tempSensor')
export const createYStrainer = bind('yStrainer')
export const createPipe = bind('pipe')
export const createPipeElbow = bind('pipeElbow')
export const createPipeTee = bind('pipeTee')
export const createCableTray = bind('cableTray')
export const createRackCabinet = bind('rackCabinet')
export const createPegboardShelf = bind('pegboardShelf')
export const createOilFreeCompressor = bind('oilFreeCompressor')
export const createWallSocket = bind('wallSocket')
export const createSilencer = bind('silencer')
export const createMiniComputer = bind('miniComputer')
export const createHose = bind('hose')
