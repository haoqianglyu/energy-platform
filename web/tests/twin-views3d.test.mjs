// 3D 底部视角条的按钮清单（src/twin/views3d.js）
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { viewsOf, shownOf, DIRS, MAX_ZONES } from '../src/twin/views3d.js'

const d = (id, type, host) => ({ id, type, host })
const AIR = [d('c1', 'compressor'), d('c2', 'compressor'), d('t1', 'tank'), d('dr', 'dryer'), d('f1', 'filter'), d('p1', 'pump'), d('p2', 'pump')]
const COLD = [d('ch1', 'chiller'), d('ch2', 'chiller'), ...[1, 2, 3, 4].map((i) => d(`p${i}`, 'pump')), d('ct1', 'tower'), d('ct2', 'tower'), d('s1', 'pump', 'ch1')]
const ids = (l) => l.map((v) => v.id), zones = (o) => viewsOf(o).filter((v) => v.zone)
const V2D = { nodes: { c1: [10, 10], c2: [50, 10], t1: [200, 10], dr: [300, 10], gone: [20, 20] },
  areas: [{ rect: [0, 0, 100, 50], label: '  机房 ' }, { rect: [150, 0, 200, 50], label: '后处理间', dir: 'top' }] }

test('前三个固定：总览、俯视、正面', () => {
  assert.deepEqual(viewsOf().map((v) => v.label), ['总览', '俯视', '正面'])
})
test('有带标题的分镜：只用分镜（区域框、设备组都不再出）；没标题的、设备都不在的不出', () => {
  const shots = [{ id: 'home', title: '全景' }, { id: 'a', title: '机组', targets: ['c1', 'nope'], dir: [1, 2, 3] }, { id: 'b', targets: ['c1'] }, { id: 'c', title: '空', targets: ['nope'] }]
  assert.deepEqual(zones({ devices: AIR, shots, view2d: V2D }).map(({ id, label, targets, dir }) => ({ id, label, targets, dir })), [{ id: 'a', label: '机组', targets: ['c1'], dir: [1, 2, 3] }])
})
test('没分镜、有带名字的区域框：每个框一个，目标是框里的设备，方向按框上写的', () => {
  assert.deepEqual(zones({ devices: AIR, view2d: V2D }).map(({ id, label, targets, dir }) => ({ id, label, targets, dir })),
    [{ id: 'area-0', label: '机房', targets: ['c1', 'c2'], dir: DIRS.iso }, { id: 'area-1', label: '后处理间', targets: ['t1', 'dr'], dir: DIRS.top }])
})
test('view: false、没名字、里面没设备的框不出；方向写坏了按斜看', () => {
  const areas = [{ ...V2D.areas[0], view: false }, { rect: [0, 0, 100, 50] }, { rect: [900, 900, 50, 50], label: '空' }, { ...V2D.areas[1], dir: 'toString' }]
  const z = zones({ devices: AIR, view2d: { ...V2D, areas } })
  assert.deepEqual([ids(z), z[0].dir], [['area-3'], DIRS.iso])
  assert.deepEqual(ids(zones({ devices: AIR, view2d: { ...V2D, areas: areas.slice(0, 1) } })), ['comps', 'treat'])   // 一个都不剩：回到设备组
})
test('都没有：空压站出空压机组、后处理；冷站出冷水机组、水泵、冷却塔；同类只有一台的不出，挂在别的设备上的不算', () => {
  assert.deepEqual(zones({ devices: AIR }).map((v) => v.label), ['空压机组', '后处理'])   // 空压站的冷却水泵不单独成组
  assert.deepEqual(zones({ devices: COLD }).map((v) => [v.label, v.targets.length]), [['冷水机组', 2], ['水泵', 4], ['冷却塔', 2]])
  assert.deepEqual(zones({ devices: [d('c1', 'compressor'), d('dr', 'dryer')] }), [])
})
test('分区最多 6 个；窄画框不出俯视、正面', () => {
  const areas = Array.from({ length: 9 }, (_, i) => ({ rect: [0, 0, 100, 50], label: `区${i}` }))
  const l = viewsOf({ devices: AIR, view2d: { ...V2D, areas } })
  assert.equal(l.filter((v) => v.zone).length, MAX_ZONES)
  assert.deepEqual(ids(shownOf(l, true)), ['home', ...ids(l).slice(3)])
  assert.deepEqual(shownOf(l, false), l)
})
