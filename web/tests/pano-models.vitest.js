// 能源全景 2/5：农机模型和周边城区建得出来、尺寸对、实例数对、能释放。
// ① 四种车每块几何体非空、包围盒是有限数；拖拉机尺寸和注释一致（含配重和悬挂长约 4.5、宽约 2.0、高约 2.75）
// ② 成排停放：每个 InstancedMesh 的实例数 = 停放清单长度；③ disposeMachines 后重新取是新建的
// ④ 城区：有厂房和路灯，没有一栋落进厂区范围；dispose 释放远处地面自己画的贴图
import { test, expect, vi } from 'vitest'
import { installCanvas } from './pano-canvas.js'

installCanvas()
const THREE = await import('three')
const { geosOf, machine, machineRows, disposeMachines } = await import('../src/pano/machines.js')
const { buildCity } = await import('../src/pano/city.js')
const KINDS = ['tractor', 'combine', 'transplanter', 'truck']
const box = (geos) => { const b = new THREE.Box3(); for (const g of Object.values(geos)) { g.computeBoundingBox(); b.union(g.boundingBox) } return b }

test('四种车：每块几何体非空、包围盒有限；拖拉机尺寸对', () => {
  for (const k of KINDS) {
    const geos = geosOf(k)
    expect(Object.keys(geos).length, k).toBeGreaterThan(2)
    for (const [mk, g] of Object.entries(geos)) {
      expect(g.attributes.position.count, `${k}.${mk}`).toBeGreaterThan(0)
      g.computeBoundingBox()
      expect([g.boundingBox.min, g.boundingBox.max].every((v) => [v.x, v.y, v.z].every(Number.isFinite)), `${k}.${mk}`).toBe(true)
    }
  }
  const s = box(geosOf('tractor')).getSize(new THREE.Vector3())
  expect(s.x).toBeGreaterThan(4.1); expect(s.x).toBeLessThan(4.9)
  expect(s.z).toBeGreaterThan(1.8); expect(s.z).toBeLessThan(2.3)
  expect(s.y).toBeGreaterThan(2.5); expect(s.y).toBeLessThan(3.0)
  expect(box(geosOf('tractor')).min.y).toBeGreaterThan(-0.05)   // 轮子落地，不陷进地面
})

test('单台：每种材质一块网格 + 接地阴影', () => {
  const g = machine('combine')
  expect(g.children.length).toBe(Object.keys(geosOf('combine')).length + 1)
})

test('成排停放：每个实例网格的实例数 = 清单长度，位置就是清单里的', () => {
  const list = [{ x: 0, z: 0 }, { x: 5, z: 1, rot: 1 }, { x: 10, z: 2 }]
  const g = machineRows('tractor', list)
  const ims = g.children.filter((c) => c.isInstancedMesh)
  expect(ims.length).toBe(Object.keys(geosOf('tractor')).length + 1)
  const m = new THREE.Matrix4(), p = new THREE.Vector3()
  for (const im of ims) { expect(im.count).toBe(3); im.getMatrixAt(1, m); expect(p.setFromMatrixPosition(m).toArray()).toEqual([5, 0, 1]) }
})

test('disposeMachines 之后重新取是新建的几何体', () => {
  const a = geosOf('truck'); const spy = vi.spyOn(Object.values(a)[0], 'dispose')
  disposeMachines()
  expect(spy).toHaveBeenCalled()
  expect(geosOf('truck')).not.toBe(a)
})

test('城区：有厂房和路灯，没有一栋落进厂区；dispose 释放远处地面的贴图', () => {
  const c = buildCity()
  const ims = []; c.group.traverse((o) => o.isInstancedMesh && ims.push(o))
  const walls = ims[0]
  expect(walls.count).toBeGreaterThan(50)
  const m = new THREE.Matrix4(), p = new THREE.Vector3(), s = new THREE.Vector3(), q = new THREE.Quaternion()
  for (let i = 0; i < walls.count; i++) {
    walls.getMatrixAt(i, m); m.decompose(p, q, s)
    const inSite = Math.abs(p.x) - s.x / 2 < 260 && p.z + s.z / 2 > -110 && p.z - s.z / 2 < 140
    expect(inSite, `第 ${i} 栋在 ${p.x.toFixed(0)},${p.z.toFixed(0)}`).toBe(false)
  }
  let lamps = null; c.group.traverse((o) => { if (o.isPoints) lamps = o })
  expect(lamps.geometry.attributes.position.count).toBeGreaterThan(20)
  const far = c.group.getObjectByName('far-ground'), spy = vi.spyOn(far.material.map, 'dispose')
  c.dispose()
  expect(spy).toHaveBeenCalled()
})
