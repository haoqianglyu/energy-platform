// 12-04 彩排：演示站「恒拓精密 1 号空压站」的冷却水泵（type: pump，不在气路上）
// 2D 没有卡片（pump 不是卡片类型，被当成无模板设备跳过）、3D 退回成传感器的小杆。
import { test, expect, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { isCard, TYPE_NAME, layout2D } from '@/twin/state.js'
import { createKit, buildPlant } from '@/twin/models3d.js'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'

const pump = {
  id: 'pump1', type: 'pump', device: 'pump-1', name: '1# 冷却水泵（变频）', tag: 'CWP-01', pos: [0, 2.6], size: [1.0, 0.6, 0.8],
  values_meta: { freq_hz: { label: '频率', unit: 'Hz' }, p_kw: { label: '功率', unit: 'kW' }, p_out: { label: '出口压力', unit: 'MPa' } },
}
const layout = {
  devices: [{ id: 'c1', type: 'compressor', tag: 'C-01', name: '空压机' }, { id: 'v1', type: 'tank', tag: 'V-01', name: '储气罐' }, pump],
  links: [['c1', 'v1']],
}
const V = (key, label, unit, value, dp) => ({ key, label, unit, value, quality: 'GOOD', dp })
const live = (state, label) => ({ devices: { pump1: { state, label, values: [V('freq_hz', '频率', 'Hz', 42.5, 1), V('p_kw', '功率', 'kW', 11.2, 2), V('p_out', '出口压力', 'MPa', 0.32, 3)] } } })

let w
afterEach(() => { w?.unmount(); w = null })

test('水泵按卡片画，类型名是「水泵」', () => {
  expect(isCard(pump)).toBe(true)
  expect(TYPE_NAME.pump).toBe('水泵')
})

test.each([['RUN', '运行', false], ['STOP', '停机', false], ['OFFLINE', '离线', true]])('2D 有 CWP-01 卡：频率 / 功率 / 出口压力 / 运行状态（%s）', async (state, label, bad) => {
  w = mount(TwinProcess2D, { props: { layout, live: live(state, label), orient: 'h' } })
  await flushPromises()
  const node = w.findAll('.tw-node').find((n) => n.find('.tw-tag').text() === 'CWP-01')
  expect(node, '没有 CWP-01 卡片').toBeTruthy()
  expect(node.find('.tw-card').exists()).toBe(true)
  const rows = node.findAll('.tw-lbl:not(.tw-card-name) title').map((t) => t.text())
  expect(rows).toEqual(['频率', '功率', '出口压力', '运行状态'])
  const vals = node.findAll('.tw-val-s')
  expect(vals.map((v) => v.text())).toEqual(['42.5', '11.200', '0.320', label])
  expect(vals[3].classes('tw-bad')).toBe(bad)
})

test.each(['h', 'v'])('卡高装得下 4 行（读数 3 + 运行状态，orient=%s）：末行基线 + 17 不出卡框', (o) => {
  const n = layout2D(layout, o).nodes.get('pump1')
  expect(n.h).toBeGreaterThanOrEqual(64 + 3 * 16 + 17)
})

test('3D 套件有水泵模型，不退回传感器小杆', () => {
  // happy-dom 没有 2D canvas：给贴图画布一个什么都不做的 context
  const fake = new Proxy({}, { get: (o, k) => (k in o ? o[k] : () => ({ addColorStop() {} })), set: (o, k, v) => ((o[k] = v), true) })
  const orig = HTMLCanvasElement.prototype.getContext
  HTMLCanvasElement.prototype.getContext = () => fake
  try { check3d() } finally { HTMLCanvasElement.prototype.getContext = orig }
})
function check3d() {
  const kit = createKit()
  expect(typeof kit.pump).toBe('function')
  const m = kit.pump(pump.size)
  expect(m.group.children.length).toBeGreaterThan(5)
  expect(m.strip && m.ring).toBeTruthy()
  const sensor = kit.sensor()
  const plant = buildPlant(layout, kit)
  // 场景里 pump1 实际用的是水泵模型（Codex 第 2 轮：只测单独建的模型拦不住 buildPlant 退回传感器）
  const got = plant.devices.get('pump1').model
  expect(got.group.parent).toBe(plant.root)
  expect(got.group.children.length).toBe(m.group.children.length)
  expect(got.anchorY).toBeCloseTo(pump.size[2] + 0.25)
  expect(got.group.children.length).not.toBe(sensor.group.children.length)
  // 和传感器不是同一个造型（以前 kit[d.type] || kit.sensor 退回成小杆）
  expect(m.group.children.length).not.toBe(sensor.group.children.length)
}
