// G1：管接头（分流 / 汇流）、旁通、吸附式干燥机。看板上接头不画，只看到管子交汇；旁通是细虚线，不算气流
import { describe, test, expect, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import { mergeJoints, freeze2D, primaryValue } from '@/twin/state.js'
import { layoutFit } from '@/twin/fit.js'
import { routes2D } from '@/twin/ports.js'
import { setPipeBypass, applyOverlay } from '@/admin/twin-editor/model.js'

const D = (id, type, template, name, pts) => ({ id, type, template, name, has_points: !!pts, points: pts ? { p: { point: 'x' } } : {} })
const PIPES = [['c1', 'out', 'f1', 'in'], ['f1', 'out', 's1', 'a'], ['s1', 'b', 's2', 'a'], ['s1', 'branch', 'm2', 'branch', true], ['s2', 'b', 'd1', 'in'], ['s2', 'branch', 'd2', 'in'], ['d1', 'out', 'm1', 'a'], ['d2', 'out', 'm1', 'branch'], ['m1', 'b', 'm2', 'a'], ['m2', 'b', 'h', 'a'], ['h', 'b', 'w', 'a']]
const lay = { devices: [D('c1', 'compressor', 'compressor.screw', '1# 空压机', 1), D('f1', 'filter', 'filter.line', '前置过滤'), D('s1', 'joint', 'pipe.split', '接头'), D('s2', 'joint', 'pipe.split', '接头'), D('d1', 'dryer', 'dryer.refrigerated', '冷干机'), D('d2', 'dryer', 'dryer.adsorption', '吸干机'),
  D('m1', 'joint', 'pipe.merge', '接头'), D('m2', 'joint', 'pipe.merge', '接头'), D('h', 'header', 'header.air', '总管', 1), D('w', 'workshop', 'zone.workshop', 'A 车间')],
topology: { pipes_mode: 'manual', pipes: PIPES.map(([a, ap, b, bp, bypass], i) => ({ id: `p${i}`, from: `${a}:${ap}`, to: `${b}:${bp}`, a: [a, ap], b: [b, bp], medium: 'air', ...(bypass && { bypass: true }) })) },
links: PIPES.filter((p) => !p[4]).map((p) => [p[0], p[2]]) }
const live = { devices: { c1: { state: 'LOAD', delivering: true, running: true, values: [] } } }
let w
afterEach(() => { w?.unmount(); w = null })

test('mergeJoints：接头去掉、两头直连；旁通接到真设备上；没有接头原样返回；不改入参', () => {
  const before = JSON.stringify(lay), m = mergeJoints(lay)
  expect(m.devices.map((d) => d.id)).toEqual(['c1', 'f1', 'd1', 'd2', 'h', 'w'])
  expect(m.links).toEqual([['c1', 'f1'], ['f1', 'd1'], ['f1', 'd2'], ['d1', 'h'], ['d2', 'h'], ['h', 'w']])
  expect(m.topology.pipes.filter((p) => p.bypass)).toMatchObject([{ a: ['f1'], b: ['h'] }])
  expect(JSON.stringify(lay)).toBe(before)
  const plain = { devices: [D('a', 'tank')], links: [] }; expect(mergeJoints(plain)).toBe(plain)
  const loop = { devices: [D('a', 'joint'), D('b', 'joint')], links: [['a', 'b'], ['b', 'a']] }; expect(mergeJoints(loop).links).toEqual([])   // 只有接头绕成环：不死循环
})
test('自动排布图：两台干燥机并排，旁通从下面绕过去，写「旁通 · 常闭」，不画气流；接头不上图', async () => {
  const g = layoutFit(lay, 1200), n = g.nodes
  expect(n.get('d1').x).toBe(n.get('d2').x); expect(n.has('s1')).toBe(false)
  const by = g.links.find((l) => l.bypass), low = Math.max(...by.pts.map((p) => p[1])); expect(low).toBeGreaterThan(n.get('d2').y + n.get('d2').dn)
  w = mount(TwinProcess2D, { props: { layout: lay, live, orient: 'h' } }); await flushPromises()
  expect(w.text()).toContain('旁通 · 常闭'); expect(w.text()).not.toContain('接头')
  expect(w.findAll('path.tsc-pipe.tsc-bp').length).toBe(1); expect(w.findAll('path.tsc-flow').length).toBe(6)
})
describe('坐标式图', () => {
  const at = { ...lay, view2d: { nodes: freeze2D(lay) } }
  test('看板上接头不出节点；编辑器（给了 viewBox）里是能点的小圆点', async () => {
    w = mount(TwinSchematic2D, { props: { layout: at, live } }); await flushPromises()
    expect(w.findAll('.tw-t-joint').length).toBe(0); expect(w.text()).toContain('旁通 · 常闭')
    w.unmount(); w = mount(TwinSchematic2D, { props: { layout: at, live, viewBox: [0, 0, 1000, 600] } }); await flushPromises()
    expect(w.findAll('.tw-t-joint .tw-joint').length).toBe(4)
  })
  test('旁通走线绕到设备下面；接头几个口在同一点，管子接得上', () => {
    const R = Object.fromEntries(routes2D(at).map(({ p, pts }) => [p.id, pts])), n = at.view2d.nodes
    const low = Math.max(...R.p3.map((p) => p[1])); expect(low).toBeGreaterThan(n.d2[1] + 40)
    expect(R.p1.at(-1)).toEqual(n.s1); expect(R.p2[0]).toEqual(n.s1)
  })
})
test('编辑器：标成旁通 / 取消；旁通不进工艺连线（同后端）', () => {
  const T = { 'pipe.split': { type: 'joint' }, 'pipe.merge': { type: 'joint' } }
  const base = { devices: lay.devices.map((d) => ({ ...d })), links: [], topology: { pipes: [] } }
  const ov = { schema: 'newco.twin.overlay/1', topology: { pipes_mode: 'manual', pipes: lay.topology.pipes.map(({ id, from, to, medium }) => ({ id, from, to, medium })) } }
  const l0 = applyOverlay(base, ov, T); expect(l0.links.some(([a, b]) => a === 's1' && b === 'm2')).toBe(true)
  const on = setPipeBypass(ov, l0, 'p3', true), l1 = applyOverlay(base, on, T)
  expect(l1.topology.pipes.find((p) => p.id === 'p3').bypass).toBe(true); expect(l1.links.some(([a, b]) => a === 's1' && b === 'm2')).toBe(false)
  expect(setPipeBypass(on, l1, 'p3', false)).toEqual(ov)
})
test('干燥机的主读数：冷干机看功率，吸干机看露点；只有另一个就用另一个', () => {
  const d = { values: [{ key: 'p_kw', value: 4.1 }, { key: 'dew_c', value: -40 }] }
  expect(primaryValue({ type: 'dryer', template: 'dryer.refrigerated' }, d).key).toBe('p_kw'); expect(primaryValue({ type: 'dryer', template: 'dryer.adsorption' }, d).key).toBe('dew_c')
  expect(primaryValue({ type: 'dryer', template: 'dryer.adsorption' }, { values: [d.values[0]] }).key).toBe('p_kw'); expect(primaryValue({ type: 'dryer' }, { values: [] })).toBe(null)
})
