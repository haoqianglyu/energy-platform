// Blender 做的模型（GLB，web/public/pano/，源脚本 web/scripts/pano/）。厂区先用程序版拼出来，GLB 到了再换上：
// 加载失败（离线缓存没有、老浏览器）就一直用程序版，不影响页面。
// 现在只有拖拉机：主角近景用高模，成品场成排的用低模（按材质合并 + InstancedMesh）。
import * as THREE from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'

const BASE = (import.meta.env?.BASE_URL || '/') + 'pano/'
// GLB 原点在后轴下的地面，程序版的后轴在 x = -0.95：整体挪过去，停车位和机位不用改
export const TRACTOR_SHIFT = -0.95
// 停着的车不开灯：灯罩只留一点亮
const PARKED = { lamp: 0.12, tail_light: 0.1, amber: 0.15 }

/**
 * GLB 场景 → 按材质合并的几何体：[{ name, geo, mat }]。节点变换烘进几何体，再沿 x 平移 shift。
 * 只留 position / normal / uv（不同零件属性不一样时也能合并）。
 */
export function bakeByMaterial(root, shift = 0) {
  root.updateMatrixWorld(true)
  const by = new Map(), m = new THREE.Matrix4().makeTranslation(shift, 0, 0)
  root.traverse((o) => {
    if (!o.isMesh) return
    for (const [i, mat] of [o.material].flat().entries()) {
      let g = o.geometry
      if (Array.isArray(o.material)) { const gr = g.groups[i]; g = g.clone(); g.setIndex(g.index.array.slice(gr.start, gr.start + gr.count)) } else g = g.clone()
      for (const k of Object.keys(g.attributes)) if (!['position', 'normal', 'uv'].includes(k)) g.deleteAttribute(k)
      if (!g.attributes.uv) g.setAttribute('uv', new THREE.BufferAttribute(new Float32Array(g.attributes.position.count * 2), 2))
      g.applyMatrix4(new THREE.Matrix4().multiplyMatrices(m, o.matrixWorld))
      const key = mat.name || mat.uuid
      if (!by.has(key)) by.set(key, { name: key, mat, parts: [] })
      by.get(key).parts.push(g)
    }
  })
  return [...by.values()].map(({ name, mat, parts }) => {
    const flat = parts.some((p) => !p.index), geo = mergeGeometries(flat ? parts.map((p) => (p.index ? p.toNonIndexed() : p)) : parts, false)
    parts.forEach((p) => p.dispose())
    if (PARKED[name] != null && mat.emissive) mat.emissiveIntensity = PARKED[name]
    return { name, geo, mat }
  })
}

const isShadow = (o) => o.renderOrder === -1   // machines.js 的接地阴影：换模型时留着

/** 把单台（machine() 建的 Group）的车身换成合并好的 GLB 几何体 */
export function swapSingle(group, baked) {
  for (const c of [...group.children]) if (!isShadow(c)) group.remove(c)
  for (const b of baked) { const m = new THREE.Mesh(b.geo, b.mat); m.castShadow = b.name !== 'glass'; m.receiveShadow = true; m.name = 'glb-' + b.name; group.add(m) }
}

/** 把成排的（machineRows() 建的 Group）换成 GLB：实例矩阵沿用原来的 */
export function swapRows(group, baked) {
  const old = group.children.find((c) => c.isInstancedMesh && !isShadow(c))
  if (!old) return
  const n = old.count, m4 = new THREE.Matrix4(), mats = []
  for (let i = 0; i < n; i++) { old.getMatrixAt(i, m4); mats.push(m4.clone()) }
  for (const c of [...group.children]) if (!isShadow(c)) group.remove(c)
  for (const b of baked) {
    const im = new THREE.InstancedMesh(b.geo, b.mat, n)
    mats.forEach((x, i) => im.setMatrixAt(i, x))
    im.castShadow = b.name !== 'glass'; im.receiveShadow = true; im.name = 'glb-' + b.name
    im.computeBoundingSphere(); group.add(im)
  }
}

/** 加载拖拉机并换上：hero = 主角那台，rows = 成品场那排；hi = false 时主角也用低模。返回 dispose */
export async function upgradeTractors({ hero, rows, hi = true }, load = (url) => new GLTFLoader().loadAsync(url).then((g) => g.scene)) {
  const [hiScene, loScene] = await Promise.all([hi ? load(BASE + 'tractor.glb') : null, load(BASE + 'tractor-lo.glb')])
  const lo = bakeByMaterial(loScene, TRACTOR_SHIFT), top = hiScene ? bakeByMaterial(hiScene, TRACTOR_SHIFT) : lo
  if (hero) swapSingle(hero, top)
  if (rows) swapRows(rows, lo)
  return () => { for (const b of new Set([...lo, ...top])) { b.geo.dispose(); for (const k of ['map', 'normalMap', 'emissiveMap']) b.mat[k]?.dispose(); b.mat.dispose() } }
}
