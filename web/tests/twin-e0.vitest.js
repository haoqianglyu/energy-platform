// 编辑器 E0（组态孪生图-编辑器设计 §2）：渲染器准备。
// ① 没有折线的管道按两端接口自动走线（和自动排布图同一个 routePts）；
// ② 固化：layout2D(…, 'h') 写成 views.2d.nodes 以后，没有冷站类型的图（autoLook）画出来和自动排布图一样——
//    信息卡留在图内、水泵是卡片、有「处理段压降」、视窗按整幅；冷站照旧（整段 SVG 快照在 twin-nodes.vitest.js 里钉着）；
// ③ TwinSchematic2D 给编辑器的接口：viewBox、overlay 插槽、node-pointerdown。
import { test, expect, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { h } from 'vue'
import { mount, flushPromises } from '@vue/test-utils'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import { SCHEMATIC_ONLY, autoLook, waterLegend, freeze2D, frame2D, layout2D, legendMedia, nodeBox, pipePath, pipes2D, route, routePts } from '@/twin/state.js'

const read = (p) => JSON.parse(readFileSync(resolve(process.cwd(), p), 'utf8'))   // vitest 在 web/ 下跑
const v1 = (doc) => ({ ...doc, devices: doc.devices.map((d) => ({ ...d, has_points: !!Object.keys(d.points || {}).length })) })
const V = (key, label, unit, value) => ({ key, label, unit, value, quality: 'GOOD', kind: 'measured' })
const freeze = (lay) => ({ ...lay, view2d: { nodes: freeze2D(lay) } })

// 带齐 §2.2 四样差别的空压站：总进线电表（panel）、多读数传感器（卡片）、单读数传感器、水泵、处理段压降；另有一台只在 3D 的货架
const air = {
  station_name: 'E0 空压站',
  devices: [
    { id: 'c1', type: 'compressor', tag: 'C-01', name: '1# 空压机', has_points: true },
    { id: 'c2', type: 'compressor', tag: 'C-02', name: '2# 空压机', has_points: true },
    { id: 'v1', type: 'tank', tag: 'V-01', name: '湿罐', has_points: true, band: { low_mpa: 0.52, high_mpa: 0.78, load_mpa: 0.57, unload_mpa: 0.75 } },
    { id: 'f1', type: 'filter', tag: 'F-01', name: '前置过滤器' },
    { id: 'd1', type: 'dryer', tag: 'D-01', name: '冷干机' },
    { id: 'v2', type: 'tank', tag: 'V-02', name: '干罐', has_points: true },
    { id: 'ws', type: 'workshop', name: '用气车间' },
    { id: 'em', type: 'panel', template: 'panel.distribution', tag: 'EM-00', name: '总进线电表', has_points: true, values_meta: { p: { label: '功率', unit: 'kW' } } },
    { id: 'th', type: 'sensor', template: 'generic.card', tag: 'TH-01', name: '室内温湿度', has_points: true, values_meta: { t: { label: '温度', unit: '℃' }, rh: { label: '湿度', unit: '%' } } },
    { id: 'te', type: 'sensor', tag: 'TE-01', name: '室温', has_points: true, values_meta: { t: { label: '温度', unit: '℃' } } },
    { id: 'p1', type: 'pump', tag: 'CWP-01', name: '1# 冷却水泵', has_points: true, values_meta: { f: { label: '频率', unit: 'Hz' } } },
    { id: 'sh', type: 'shelf', name: '货架', view: '3d' },
  ],
  links: [['c1', 'v1'], ['c2', 'v1'], ['v1', 'f1'], ['f1', 'd1'], ['d1', 'v2'], ['v2', 'ws']],
  topology: { pipes: [['c1', 'v1'], ['c2', 'v1'], ['v1', 'f1'], ['f1', 'd1'], ['d1', 'v2'], ['v2', 'ws']].map(([a, b], i) => ({ id: `p${i + 1}`, a: [a, 'out'], b: [b, 'in'], medium: 'air' })) },
}
const liveAir = {
  summary: { treatment_drop: { from: 'v1', to: 'v2', value: 0.061, warn: true, threshold: 0.05 } },
  devices: {
    c1: { state: 'LOAD', label: '运行加载', delivering: true, running: true, values: [V('p_kw', '功率', 'kW', 31.2)] },
    c2: { state: 'STOP', label: '停机', values: [V('p_kw', '功率', 'kW', 0)], alarm: { severity: 'warning', title: '排气温度高' } },
    v1: { state: 'NORMAL', label: '压力正常', values: [V('p', '压力', 'MPa(G)', 0.65)] },
    v2: { state: 'MEASURED', label: '实测', values: [V('p', '压力', 'MPa(G)', 0.59)] },
    em: { state: 'MEASURED', label: '实测', values: [V('p', '功率', 'kW', 88)] },
    th: { state: 'MEASURED', label: '实测', values: [V('t', '温度', '℃', 24.5), V('rh', '湿度', '%', 61)] },
    te: { state: 'MEASURED', label: '实测', values: [V('t', '温度', '℃', 23)] },
    p1: { state: 'RUN', label: '运行', running: true, values: [V('f', '频率', 'Hz', 42.5)] },
  },
}
// 名称长到折行、站点文件覆盖了 links（拓扑里多一根泵的水管，不在工艺连线里）：固化后同样只画 links
const wrapAir = {
  ...air,
  devices: air.devices.map((d) => (d.id === 'f1' ? { ...d, name: '前置过滤器（一级除油除水精度一微米）' } : d)),
  topology: { pipes: [...air.topology.pipes, { id: 'pw', a: ['p1', 'out'], b: ['c1', 'cw'], medium: 'water' }] },
}
const SITES = { 'st-demo-01': v1(read('../config/twin/st-demo-01.json')), 'e0-air': air, 'e0-wrap': wrapAir }

let w
afterEach(() => { w?.unmount(); w = null })

test('SCHEMATIC_ONLY 和后端 twin_auto.SCHEMATIC_ONLY 是同一张清单', () => {
  const py = readFileSync(resolve(process.cwd(), '../newco/twin_auto.py'), 'utf8').match(/^SCHEMATIC_ONLY = \{([^}]*)\}/m)
  expect(py).not.toBeNull()
  expect([...SCHEMATIC_ONLY].sort()).toEqual([...py[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]).sort())
  expect(autoLook(air)).toBe(true)
  expect(autoLook(read('tests/fixtures/twin-chiller-01.json').layout)).toBe(false)
  expect(autoLook({ ...air, devices: [...air.devices, { id: 'z', type: 'zone', view: '3d' }] })).toBe(true)   // 只在 3D 的不算
})

test('固化：坐标等于横向自动排布的中心点，只在 3D 的设备不进；纯函数', () => {
  const before = JSON.stringify(air)
  const nodes = freeze2D(air), g = layout2D({ ...air, devices: air.devices.filter((d) => d.view !== '3d') }, 'h')
  expect(Object.keys(nodes).sort()).toEqual([...g.nodes.keys()].sort())
  for (const [id, n] of g.nodes) expect(nodes[id]).toEqual([n.x, n.y])
  expect(nodes.sh).toBeUndefined()
  expect(JSON.stringify(air)).toBe(before)
  expect(frame2D(freeze(air))).toEqual({ x: 0, y: 0, w: g.w, h: g.h })   // 整幅 = 自动排布图的 w × h
})

// 比的是画出来的东西：每台设备的图元、每根管道（外壳 / 内芯 / 流动）、压降括线、视窗
const parts = (wr) => {
  const svg = wr.find('svg.tw2d, svg.tsc')
  const clean = (el) => el.outerHTML.replace(/<!--[\s\S]*?-->/g, '').replace(/ marker-end="[^"]*"/, '').replace(/<title>[^<]*<\/title>/g, '')
  return {
    viewBox: svg.attributes('viewBox'),
    nodes: svg.findAll('.tw-node').map((n) => clean(n.element)),
    pipes: svg.findAll('path.tsc-case, path.tsc-pipe, path.tsc-flow').map((p) => clean(p.element)),
    drop: svg.findAll('.tw-drop').map((n) => clean(n.element)),
    info: wr.findAll('.tsc-info .tsc-ic').length,
  }
}
test.each(Object.keys(SITES).flatMap((k) => [[k, false], [k, true]]))('固化前后 %s（选中=%s）：图元、管道、压降、视窗逐项相同', async (name, pick) => {
  const lay = SITES[name], live = name.startsWith('e0-') ? liveAir : null, selected = pick ? lay.devices[1].id : null
  w = mount(TwinProcess2D, { props: { layout: lay, live, selected, orient: 'h' } })
  await flushPromises()
  const a = parts(w)
  expect(w.find('svg.tw2d').exists()).toBe(true)
  w.unmount()
  w = mount(TwinProcess2D, { props: { layout: freeze(lay), live, selected, orient: 'h' } })
  await flushPromises()
  expect(w.find('svg.tsc').exists()).toBe(true)   // 有坐标，走坐标式渲染器
  const b = parts(w)
  expect(b).toEqual(a)
  expect(a.nodes.length).toBe(lay.devices.filter((d) => d.view !== '3d').length)
  expect(a.pipes.length).toBeGreaterThan(lay.links.length * 2 - 1)
  if (name.startsWith('e0-')) expect(a.drop.length).toBe(1)
  if (name === 'e0-wrap') expect(freeze2D(lay) && layout2D(lay, 'h').nodes.get('f1').wrap).toBe(true)
})

test('固化后的空压站（单元断言）：信息卡在图内且位置等于坐标、泵是卡片、有处理段压降、视窗按整幅', async () => {
  const lay = freeze(air)
  w = mount(TwinSchematic2D, { props: { layout: lay, live: liveAir } })
  await flushPromises()
  expect(w.find('.tsc-info').exists()).toBe(false)
  for (const id of ['em', 'th', 'te']) expect(w.find(`svg .tw-node[data-id=${id}]`).attributes('transform')).toBe(`translate(${lay.view2d.nodes[id].join(',')})`)
  expect(w.find('.tw-node[data-id=p1] .tw-card').exists()).toBe(true)
  expect(w.find('.tw-node[data-id=p1] .tw-sym').exists()).toBe(false)
  expect(w.find('.tw-drop').text()).toContain('处理段压降 0.061 MPa')
  const f = frame2D(lay)
  expect(w.find('svg.tsc').attributes('viewBox')).toBe(`0 0 ${f.w} ${f.h}`)
  expect(w.find('svg.tsc').attributes('style')).toBe(`min-width: ${f.w * 11 / 12}px;`)   // 单独用（不经 TwinProcess2D）时照旧自己横滑
})

test('现有冷站：信息卡仍在图上方一排、泵仍是圆形、视窗仍按内容（不按整幅）', async () => {
  const { layout, live } = read('tests/fixtures/twin-chiller-01.json')
  w = mount(TwinSchematic2D, { props: { layout, live } })
  await flushPromises()
  expect(w.findAll('.tsc-info .tsc-ic').length).toBeGreaterThan(0)
  for (const d of layout.devices.filter((x) => ['sensor', 'panel'].includes(x.type) && x.template !== 'flowmeter.emf' && layout.view2d.nodes[x.id])) expect(w.find(`svg .tw-node[data-id=${d.id}]`).exists(), d.id).toBe(false)
  expect(w.find('.tw-node.tw-t-pump .tw-sym').exists()).toBe(true)
  expect(w.find('.tw-drop').exists()).toBe(false)
  const x0 = Math.max(0, Math.min(...layout.view2d.areas.map((a) => a.rect[0])) - 140)   // jsdom 量不到 getBBox：按区域框估的视窗
  expect(w.find('svg.tsc').attributes('viewBox')).toBe(`${x0} 0 ${layout.view2d.size[0] - x0} ${layout.view2d.size[1]}`)
  expect(w.find('svg.tsc').attributes('style')).toContain('min-width')
})

// 冷站形的坐标式图（有冷机）：没有折线的管道按两端接口自动走线；有折线的照折线；一端是母管 / 没坐标的不画
const wet = {
  devices: [{ id: 'ch1', type: 'chiller', name: '1# 冷机' }, { id: 'c1', type: 'compressor', name: '空压机' }, { id: 'v1', type: 'tank', name: '罐' }, { id: 'mb', type: 'header', name: '母管' }, { id: 'x', type: 'tank', name: '没坐标' }],
  links: [],
  topology: { pipes: [
    { id: 'p1', a: ['c1', 'out'], b: ['v1', 'in'], medium: 'air' },
    { id: 'p2', a: ['v1', 'out'], b: ['ch1', 'in'], medium: 'chw_s' },
    { id: 'p3', a: ['ch1', 'out'], b: ['mb', 'in'], medium: 'chw_r' },
    { id: 'p4', a: ['v1', 'out2'], b: ['x', 'in'], medium: 'air' },
  ] },
  view2d: { size: [1000, 500], nodes: { ch1: [700, 300], c1: [100, 100], v1: [400, 200] }, pipes: { p2: [[428, 200], [600, 200], [600, 300]] }, bars: { mb: [[800, 100], [800, 400]] } },
}
test('没有折线的管道自动走线（同 state.js 的 route）；有折线的照旧；画不了的不画', async () => {
  expect(autoLook(wet)).toBe(false)
  w = mount(TwinSchematic2D, { props: { layout: wet, live: null } })
  await flushPromises()
  const ds = w.findAll('path.tsc-pipe').map((p) => p.attributes('d'))
  const A = { x: 100, y: 100, w: nodeBox('compressor')[0], h: nodeBox('compressor')[1] }, B = { x: 400, y: 200, w: nodeBox('tank')[0], h: nodeBox('tank')[1] }
  expect(ds).toHaveLength(2)
  expect(ds[0]).toBe(route(A, B, 'h', 'compressor', 'tank'))
  expect(ds[1]).toBe(pipePath([[428, 200], [600, 200], [600, 300]], segsOf(routePts(A, B, 'h', 'compressor', 'tank'))))
  expect(routePts(A, B, 'h', 'compressor', 'tank')).toHaveLength(4)   // Z 形：两台不同高
  expect(pipes2D(wet).map((p) => p.id)).toEqual(['p1', 'p2'])
  expect(legendMedia(wet)).toEqual(['air', 'chw_s'])
})
const segsOf = (pts) => pts.slice(1).map((q, i) => [pts[i], q])

test('autoLook 的整幅也包住手画的母管 / 折线（编辑器以后能画）', () => {
  const lay = freeze(air), f = frame2D(lay)
  expect(frame2D({ ...lay, view2d: { ...lay.view2d, bars: { x: [[f.w + 100, 40], [f.w + 100, f.h + 200]] } } })).toMatchObject({ w: f.w + 120, h: f.h + 220 })
})

test('旧格式（只有 links、没有拓扑）固化后也有管道，图例仍是压缩空气、仍按空压站（不是水系统）', () => {
  const lay = freeze(SITES['st-demo-01'])
  expect(waterLegend(lay)).toBe(false)
  expect(waterLegend(SITES['st-demo-01'])).toBe(false)
  expect(waterLegend(read('tests/fixtures/twin-chiller-01.json').layout)).toBe(true)
  expect(waterLegend(undefined)).toBe(false)
  expect(pipes2D(lay).map((p) => p.id)).toEqual(lay.links.map(([a, b]) => `${a}>${b}`))
  expect(legendMedia(lay)).toEqual(['air'])
})

test('给编辑器的接口：viewBox 参数（不自己量、不横滑）、overlay 插槽同一套坐标、节点按下指针抛出设备 id', async () => {
  const { layout } = read('tests/fixtures/twin-chiller-01.json')
  const got = []
  w = mount(TwinSchematic2D, {
    props: { layout, live: null, viewBox: [10, 20, 300, 200], 'onNodePointerdown': (id, e) => got.push([id, e.type]) },
    slots: { overlay: ({ viewBox }) => h('rect', { class: 'ov', x: viewBox[0], y: viewBox[1], width: viewBox[2], height: viewBox[3] }) },
  })
  await flushPromises()
  const svg = w.find('svg.tsc')
  expect(svg.attributes('viewBox')).toBe('10 20 300 200')
  expect(svg.attributes('style') || '').not.toContain('min-width')
  expect(svg.find('rect.ov').attributes()).toMatchObject({ x: '10', y: '20', width: '300', height: '200' })
  const pump = layout.devices.find((d) => d.type === 'pump').id
  await w.find(`.tw-node[data-id=${pump}]`).trigger('pointerdown')
  const bar = Object.keys(layout.view2d.bars)[0]
  await w.find('.tsc-node').trigger('pointerdown')
  expect(got).toEqual([[pump, 'pointerdown'], [bar, 'pointerdown']])
  // 默认（不给 viewBox）：和以前一样自己量、按内容的 11/12 设最小宽度
  w.unmount()
  w = mount(TwinSchematic2D, { props: { layout, live: null } })
  await flushPromises()
  expect(w.find('svg.tsc').attributes('style')).toContain('min-width')
  // 冷站（默认、外面不管横滑）：内层 .tsc-wrap 仍是它自己的横滑框，不能带 tsc-ext（#148 第 2 轮 Opus 建议）
  expect(w.find('.tsc-wrap').classes()).not.toContain('tsc-ext')
})

test('看板（TwinProcess2D）里固化后的空压站：横滑、限高的尺寸规则和自动排布图一样', async () => {
  const RO = globalThis.ResizeObserver
  try {
    for (const width of [900, 1400]) {
      globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width } }]) } disconnect() {} }
      const style = async (lay) => {
        w = mount(TwinProcess2D, { props: { layout: lay, live: null, orient: 'h', minScale: 1, maxH: 540 } })
        await flushPromises()
        const r = [w.find('svg.tw2d, svg.tsc').attributes('style') || '', w.find('.tw2d-wrap').classes().includes('tw2d-scroll')]
        // 只有外层 .tw2d-wrap 横滑：坐标式图里那层 .tsc-wrap 不能再是滚动框（否则可见区少 8 px、SVG 栅格化也不同，#148 第 1 轮）
        if (w.find('.tsc-wrap').exists()) expect(w.find('.tsc-wrap').classes()).toContain('tsc-ext')
        w.unmount(); w = null
        return r
      }
      const lay = SITES['st-demo-01']
      const a = await style(lay), b = await style(freeze(lay))
      expect(b, String(width)).toEqual(a)
      expect(a[1], String(width)).toBe(width === 900)
    }
  } finally { globalThis.ResizeObserver = RO }
})
