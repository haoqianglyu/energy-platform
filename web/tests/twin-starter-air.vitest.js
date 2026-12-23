// 按空压站模板生成（starter-air.js，规划 G2a）。金样 tests/fixtures/twin_starter_air.json：后端 tests/test_twin_starter_air.py 逐个 apply + compile_site。
// 改了连法：UPDATE_TWIN_STARTER_AIR=1 跑本文件重写
import { describe, test, expect } from 'vitest'
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { buildAir, airState, airDefaults } from '@/admin/twin-editor/starter-air.js'
import { applyOverlay } from '@/admin/twin-editor/model.js'
import { typesOf } from '@/admin/twin-editor/library.js'
import { mergeJoints } from '@/twin/state.js'
import { layoutFit } from '@/twin/fit.js'

const path = (p) => resolve(__dirname, p), BASES = JSON.parse(readFileSync(path('../../tests/fixtures/twin_starter_air_bases.json'), 'utf8')), F = path('../../tests/fixtures/twin_starter_air.json')
const DP = [{ key: 'p_kw' }, { key: 'dew_c' }, { key: 'run' }, { key: 'fault' }]
const types = typesOf([{ name: 'dryer.refrigerated', type: 'dryer', points: DP }, { name: 'dryer.adsorption', type: 'dryer', points: DP }, { name: 'generic.card', type: 'sensor', points: [], extra_points: true }])
const freeze = (o) => { if (o && typeof o === 'object') { Object.freeze(o); Object.values(o).forEach(freeze) } return o }
const gen = (station, params) => {
  const b = freeze(structuredClone(BASES[station])); let n = 0
  const points = b.points.map((ref) => { const [device, key] = ref.split(':'); return { ref, device, key, measures: b.measures[device] || null } })
  return buildAir({ layout: b.layout, auto: b.layout }, params, { types, points, newId: () => `m-ga${String(++n).padStart(6, '0')}` })
}
const R = 'refrigerated', X = 'adsorption', O = (...n) => n.map((name) => ({ name, meter: null }))
const CASES = [
  ['1 台，什么都不要', '1 台', { wet: false, dryers: [], bypass: false, pre: 0, post: 0, dry: false, outlets: O('车间') }],
  ['1 台，缺省', '1 台', { dryers: [{ kind: R }], bypass: false, dry: false }],
  ['4 台，并联两台带旁通，两路', '4 台', { dryers: [{ kind: R }, { kind: X }], mode: 'parallel', bypass: true, dry: true, outlets: O('A 车间', 'B 车间') }],
  ['4 台，串联冷干在前', '4 台', { dryers: [{ kind: X }, { kind: R }], mode: 'series', bypass: false, dry: true, outlets: O('A 车间') }],
  ['4 台，串联带旁通', '4 台', { dryers: [{ kind: R }, { kind: X }], mode: 'series', bypass: true, dry: false, pre: 2, post: 3, outlets: O('A 车间') }],
  ['4 台，没有湿罐', '4 台', { wet: false, dryers: [{ kind: R }], bypass: false, dry: true, outlets: O('A 车间') }],
  ['4 台，三台同型并联，四路', '4 台', { dryers: [{ kind: R }, { kind: R }, { kind: R }], mode: 'parallel', bypass: false, dry: true, outlets: O('A', 'B', 'C', 'D') }],
  ['4 台，四台并联带旁通', '4 台', { dryers: [{ kind: R }, { kind: R }, { kind: X }, { kind: X }], mode: 'parallel', bypass: true, dry: false, outlets: O('A 车间') }],
  ['7 台，先汇再进罐', '7 台', { dryers: [{ kind: R }, { kind: R }], mode: 'parallel', bypass: true, dry: true, outlets: O('A 车间', 'B 车间') }],
  ['7 台，没有罐也没有干燥机', '7 台', { wet: false, dryers: [], bypass: true, pre: 1, post: 0, dry: false, outlets: O('A 车间') }],
  ['9 台，只摆不连', '9 台', { dryers: [{ kind: R }], bypass: false, dry: true }],
  ['4 台，5 路出口只摆不连', '4 台', { dryers: [], bypass: false, dry: false, outlets: O('A', 'B', 'C', 'D', 'E') }],
  ['台账里有后处理和流量计', '4 台带后处理', { dryers: [{ id: 'ad-1', kind: R }, { id: 'ad-2', kind: X }], mode: 'parallel', bypass: true, dry: true, outlets: [{ name: 'A 车间', meter: 'fm-a' }, { name: 'B 车间', meter: 'fm-b' }] }],
]
describe('金样', () => {
  test('每种答案的结果和金样一致', () => {
    const now = CASES.map(([name, station, params]) => { const r = gen(station, params); return { name, station, skipped: !!r.skipped, overlay: r.overlay } })
    if (process.env.UPDATE_TWIN_STARTER_AIR) writeFileSync(F, `[\n${now.map((x) => JSON.stringify(x)).join(',\n')}\n]\n`)
    expect(JSON.parse(readFileSync(F, 'utf8'))).toEqual(now)
  })
})
const lay = (station, r) => applyOverlay(BASES[station].layout, r.overlay, types), flow = (l) => { const m = mergeJoints(l), nm = Object.fromEntries(m.devices.map((d) => [d.id, d.name])); return m.links.map(([a, b]) => `${nm[a]}>${nm[b]}`) }
test('4 台、两台并联带旁通、两路出口：连成一条完整的气路（图 03 那座站）', () => {
  const [, s, p] = CASES[2], r = gen(s, p), f = flow(lay(s, r))
  expect(f).toEqual(expect.arrayContaining(['1# 空压机>湿罐', '4# 空压机>湿罐', '湿罐>前置过滤', '前置过滤>冷干机', '前置过滤>吸干机', '冷干机>后置过滤', '吸干机>后置过滤', '后置过滤>干罐', '干罐>供气总管', '供气总管>A 车间', '供气总管>B 车间']))
  expect(f).toHaveLength(13)
  expect(mergeJoints(lay(s, r)).topology.pipes.filter((x) => x.bypass)).toHaveLength(1)
  expect(r.added).toBe(6); expect(r.skipped).toBe('')   // 冷干机、吸干机、两个过滤、干罐、B 车间；湿罐、总管、A 车间用自动底图补的
  for (const W of [912, 822]) { const g = layoutFit(lay(s, r), W); expect(g.w).toBe(W); expect(g.lines).toBe(1) }   // 电脑 1440、1350 屏都一行放得下
})
test('台账里的干燥机换成干燥机图元、功率按计量关系绑上；流量计并进出口，不再单独出卡；压力自动绑的照旧', () => {
  const [, s, p] = CASES.at(-1), r = gen(s, p), l = lay(s, r), d = (id) => l.devices.find((x) => x.id === id)
  expect(d('ad-1')).toMatchObject({ type: 'dryer', template: 'dryer.refrigerated' }); expect(d('ad-1').points.p_kw).toMatchObject({ point: 'meter-ad-1:p_total' }); expect(d('ad-2').template).toBe('dryer.adsorption')
  expect(d('fm-a')).toBeUndefined()
  const a = l.devices.find((x) => x.name === 'A 车间'); expect(a.points.flow.point).toBe('fm-a:flow_m3h')
  expect(l.devices.find((x) => x.name === '湿罐').points.p).toBe('ai8-01:p_tank'); expect(l.devices.find((x) => x.name === '供气总管').points.p).toBe('ai8-01:p_outlet')
  expect(r.bound).toBe(3)
})
test('每个接口只接一根管；没有重复 id；记下答案；不写坐标', () => {
  for (const [name, s, p] of CASES) {
    const o = gen(s, p).overlay, es = o.topology.pipes.flatMap((x) => [x.from, x.to])
    expect(new Set(es).size, name).toBe(es.length); expect(new Set(o.topology.pipes.map((x) => x.id)).size, name).toBe(o.topology.pipes.length)
    expect(o.starter).toMatchObject({ template: 'air', params: { bypass: p.bypass } }); expect(o.views, name).toBeUndefined()
  }
})
test('放不下的说清楚：干燥机超过 4 台、出口超过 4 路；台账里有总管时不再多出一根自动底图补的', () => {
  const [, s, p] = CASES[2], r = gen(s, { ...p, dryers: Array.from({ length: 5 }, () => ({ kind: 'refrigerated' })) }); expect(r.notes.join()).toContain('干燥机 5 台，只连了前 4 台')
  expect(gen(s, { ...p, outlets: Array.from({ length: 5 }, (_, i) => ({ name: `出口 ${i}`, meter: null })) }).skipped).toContain('只摆了前 4 路')
  const b = BASES[s].layout, hd = b.devices.find((d) => d.type === 'header'), two = { ...b, devices: [...b.devices, { ...hd, id: 'hd-led', device: 'hd-led', name: '1# 总管' }] }
  let n = 0; const o = buildAir({ layout: two }, p, { types, points: [], newId: () => `n${++n}` }).overlay
  expect(o.assets.hide).toContain(hd.id); expect(o.topology.pipes.some((x) => x.to === 'hd-led:a')).toBe(true)
})
test('采集模块这类空卡收起来，说一声；有读数的卡、没有测点的设备照旧在图上', () => {
  const [, s, p] = CASES[2], b = BASES[s].layout, card = (id, pts = {}) => ({ id, device: id, type: 'sensor', template: 'generic.card', name: id, points: pts })
  let n = 0; const r = buildAir({ layout: { ...b, devices: [...b.devices, card('ai-x'), card('th', { t: { point: 'th:t' } }), card('box')] } }, p, { types, points: [{ ref: 'ai-x:x1', key: 'x1', device: 'ai-x' }, { ref: 'th:t', key: 't', device: 'th' }], newId: () => `n${++n}` })
  expect(r.overlay.assets.hide).toContain('ai-x'); expect(r.overlay.assets.hide).not.toContain('th'); expect(r.overlay.assets.hide).not.toContain('box'); expect(r.notes.join()).toContain('ai-x没有放上图')
})
test('按钮：空压站才出；手画过管道不能直接生成；生成过的可以再来；冷站不出', () => {
  const b = BASES['4 台'].layout, o = gen('4 台', CASES[2][2]).overlay
  expect(airState(b, {})).toMatchObject({ show: true, ok: true, again: false }); expect(airState(b, { topology: { pipes_mode: 'manual', pipes: [] } })).toMatchObject({ ok: false })
  expect(airState(b, o)).toMatchObject({ ok: true, again: true }); expect(airState({ devices: [...b.devices, { id: 'ch', type: 'chiller' }] }, {})).toMatchObject({ show: false }); expect(airState({ devices: [] }, {}).show).toBe(false)
  expect(airDefaults(b)).toMatchObject({ wet: true, pre: 1, post: 1, bypass: null, dry: null })
})
