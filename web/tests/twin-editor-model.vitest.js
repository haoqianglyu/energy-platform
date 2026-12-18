// 孪生图编辑器 E1：改动层运算（编辑器设计 §3.6、§3.7 单元测试）和前后端一致的样例。
// 样例 tests/fixtures/twin_editor_cases.json 的 expect 由后端 twin_store.apply 算出（tests/test_twin_editor_cases.py 钉住），
// 这里断言前端 applyOverlay 算出同一份。
import { describe, test, expect, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { flow } from './twin-editor-roundtrip.mjs'
import {
  OVERLAY_SCHEMA, emptyOverlay, moveNode, resetNode, relayout, hideNode, restoreNode, renameNode, setTitle, needsFreeze,
  applyOverlay, openOverlay, sameOverlay, overlayBytes, unplacedIds, pinnedOf,
} from '../src/admin/twin-editor/model.js'

const FX = JSON.parse(readFileSync(resolve(__dirname, '../../tests/fixtures/twin_editor_cases.json'), 'utf8'))
const AIR = FX.stations['st-demo-01'], CHILLER = FX.stations['st-chiller-01']
const OV = () => emptyOverlay()
// 固化函数（E0 的 freeze2D 由调用方传进来）：这里用一份固定的自动位置
const AUTO_XY = { c1: [100, 80], c2: [100, 200], c3: [100, 320], v1: [340, 200], hdr: [560, 200], ws: [780, 200] }
const airCtx = (layout = AIR) => ({ auto: AIR, layout, freeze: vi.fn(() => AUTO_XY) })
const chCtx = () => ({ auto: CHILLER, layout: CHILLER, freeze: vi.fn(() => { throw new Error('底图带坐标的站不固化') }) })
const deepFreeze = (o) => { if (o && typeof o === 'object') { Object.freeze(o); Object.values(o).forEach(deepFreeze) } return o }

/** 同 tests/test_twin_editor_cases.py 的 slim */
function slim(lay, routes = false, hand = false) {
  const out = { devices: lay.devices.map((d) => Object.fromEntries(['id', 'name', 'tag', 'type', 'template', 'view', 'band', 'type_label'].filter((k) => k in d).map((k) => [k, d[k]])
    .concat(Object.keys(d.points || {}).length ? [['points', Object.fromEntries(Object.entries(d.points).map(([k, v]) => [k, v.point || v]))]] : [], d.values_meta ? [['values_meta', d.values_meta]] : []))),
    links: lay.links, topology: { pipes: lay.topology.pipes.map(({ id, a, b }) => ({ id, a, b })) } }
  if (typeof lay.title === 'string') out.title = lay.title
  if (lay.view2d?.nodes && Object.keys(lay.view2d.nodes).length) out.view2d = { nodes: lay.view2d.nodes, size: lay.view2d.size }
  if (lay.view2d?.areas?.length) (out.view2d ||= {}).areas = lay.view2d.areas
  if (routes) { out.routes = lay.view2d?.pipes || {}; out.medium = Object.fromEntries(lay.topology.pipes.map((p) => [p.id, p.medium])) }
  if (hand) {
    lay.devices.forEach((d, i) => { for (const k of ['part_of', 'select', 'status_of', 'model3d']) if (k in d && (k !== 'model3d' || d[k] === null)) out.devices[i][k] = d[k] })
    Object.assign(out.topology, { power: lay.topology.power, comm: lay.topology.comm }); out.signals = lay.signals; out.scene = lay.scene
    if (lay.view2d?.bars) (out.view2d ||= {}).bars = lay.view2d.bars
  }
  return out
}

describe('前后端一致：applyOverlay 和 twin_store.apply 同一批样例', () => {
  test.each(FX.cases.map((c) => [c.name, c]))('%s', (_, c) => {
    const auto = deepFreeze(structuredClone(FX.stations[c.station])), hand = c.station.startsWith('hand:')
    const ov = deepFreeze({ ...structuredClone(c.overlay), ...(hand && { base: JSON.parse(readFileSync(resolve(__dirname, `../../config/twin/${c.overlay.base}.json`), 'utf8')) }) })
    expect(slim(applyOverlay(auto, ov, FX.templates, FX.ports[c.station]), !!(c.overlay.views?.['2d']?.pipes || c.routes), hand)).toEqual(c.expect)
  })
})

describe('挪动', () => {
  test('底图带坐标（冷站）：只存和底图不同的节点；拖回原位 = 删掉这一项，改动层回到原样', () => {
    const ctx = chCtx()
    const a = moveNode(OV(), 'ct-1', [431, 297], ctx)
    expect(a).toEqual({ schema: OVERLAY_SCHEMA, views: { '2d': { nodes: { 'ct-1': [431, 297] } } } })
    expect(moveNode(a, 'ct-1', CHILLER.view2d.nodes['ct-1'], ctx)).toEqual(OV())
    expect(ctx.freeze).not.toHaveBeenCalled()
  })
  test('底图不带坐标（空压站）：第一次拖动先固化，全部节点有坐标，除被拖的外等于自动位置；第二次不再固化', () => {
    const ctx = airCtx()
    expect(needsFreeze(OV(), ctx)).toBe(true)
    const a = moveNode(OV(), 'c2', [130.4, 229.6], ctx)
    expect(ctx.freeze).toHaveBeenCalledWith(AIR)
    expect(pinnedOf(a)).toEqual({ ...AUTO_XY, c2: [130, 230] })
    expect(needsFreeze(a, ctx)).toBe(false)
    const b = moveNode(a, 'c1', [0, 0], ctx)
    expect(ctx.freeze).toHaveBeenCalledTimes(1)
    expect(pinnedOf(b)).toEqual({ ...AUTO_XY, c2: [130, 230], c1: [0, 0] })
  })
  test('固化 + 挪动是一次调用、一份新状态（撤销栈里一步），原来那份（完全自动排布）不被改', () => {
    const before = deepFreeze(OV())
    const after = moveNode(before, 'v1', [400, 200], airCtx())
    expect(Object.keys(pinnedOf(after))).toHaveLength(6)
    expect(before).toEqual(OV())
  })
  test('把未摆放的新设备摆上图：只加这一台', () => {
    const { ws, ...rest } = AUTO_XY
    const ov = { schema: OVERLAY_SCHEMA, views: { '2d': { nodes: rest } } }
    const lay = applyOverlay(AIR, ov)
    expect(unplacedIds(lay, ov, airCtx())).toEqual(['ws'])
    const a = moveNode(ov, 'ws', [900, 200], airCtx(lay))
    expect(pinnedOf(a)).toEqual({ ...rest, ws: [900, 200] })
    expect(unplacedIds(applyOverlay(AIR, a), a, airCtx())).toEqual([])
  })
  test('原来带朝向的保留第三项', () => {
    const ov = { schema: OVERLAY_SCHEMA, views: { '2d': { nodes: { 'chwp-1': [160, 490, 90] } } } }
    expect(pinnedOf(moveNode(ov, 'chwp-1', [200, 500], chCtx()))['chwp-1']).toEqual([200, 500, 90])
    // 拖回底图位置但朝向不同：不能删（删了朝向就丢了）
    expect(pinnedOf(moveNode(ov, 'chwp-1', [160, 490], chCtx()))['chwp-1']).toEqual([160, 490, 90])
  })
  test('回到自动位置：冷站删掉这一项；固化过的空压站写回自动位置；没固化的不变', () => {
    const ch = moveNode(OV(), 'ct-1', [10, 10], chCtx())
    expect(resetNode(ch, 'ct-1', chCtx())).toEqual(OV())
    const ctx = airCtx(), air = moveNode(OV(), 'c1', [999, 999], ctx)
    expect(pinnedOf(resetNode(air, 'c1', ctx)).c1).toEqual(AUTO_XY.c1)
    expect(resetNode(OV(), 'c1', ctx)).toEqual(OV())
    // 冷站带朝向的节点：连朝向一起回到底图，这一项删掉（自审建议 1：以前留下 [160, 490, 90]）
    const rot = { schema: OVERLAY_SCHEMA, views: { '2d': { nodes: { 'chwp-1': [200, 500, 90] } } } }
    expect(resetNode(rot, 'chwp-1', chCtx())).toEqual(OV())
  })
  test('重新自动排布：删掉整个 views.2d.nodes，其余（notes）不动', () => {
    const ov = { schema: OVERLAY_SCHEMA, views: { '2d': { nodes: { c1: [1, 2] }, notes: [{ at: [0, 0], text: 'x' }] } } }
    expect(relayout(ov)).toEqual({ schema: OVERLAY_SCHEMA, views: { '2d': { notes: [{ at: [0, 0], text: 'x' }] } } })
    expect(relayout({ schema: OVERLAY_SCHEMA, views: { '2d': { nodes: { c1: [1, 2] } } } })).toEqual(OV())
  })
  test('空压站第一次拖动：固化时把整张图的自动位置记在 views.2d.auto（服务端改动摘要只数真挪了的，E3d）；重新排布一起删', () => {
    const ctx = airCtx(), air = moveNode(OV(), 'c1', [999, 999], ctx)
    expect(air.views['2d'].auto.c1).toEqual(AUTO_XY.c1); expect(air.views['2d'].nodes.c1).toEqual([999, 999])
    expect(relayout(air)).toEqual(OV())
  })
})

describe('隐藏 / 恢复', () => {
  const full = () => ({ schema: OVERLAY_SCHEMA, assets: { patch: { c1: { name: '1#' }, c2: { tag: 'X' } } },
    bindings: { c1: { p_kw: 'meter-1:p' } }, views: { '2d': { nodes: { c1: [1, 2], c2: [3, 4] } } } })
  test('隐藏：加进 assets.hide，坐标、改名、绑定那几项一起拿掉', () => {
    const { overlay, stash } = hideNode(full(), 'c1')
    expect(overlay).toEqual({ schema: OVERLAY_SCHEMA, assets: { patch: { c2: { tag: 'X' } }, hide: ['c1'] }, views: { '2d': { nodes: { c2: [3, 4] } } } })
    expect(stash).toEqual({ node: [1, 2], patch: { name: '1#' }, binding: { p_kw: 'meter-1:p' } })
  })
  test('本次打开期间恢复：放回原样（位置、名字、绑定）；刷新后恢复（没有 stash）只去掉 hide，不留空数组', () => {
    const { overlay, stash } = hideNode(full(), 'c1')
    expect(sameOverlay(restoreNode(overlay, 'c1', stash), full())).toBe(true)
    expect(restoreNode(hideNode(OV(), 'c3').overlay, 'c3')).toEqual(OV())
  })
  test('重复隐藏不重复加；hide 原来类型不对就换成数组', () => {
    const a = hideNode(hideNode(OV(), 'c1').overlay, 'c1').overlay
    expect(a.assets.hide).toEqual(['c1'])
    expect(hideNode({ schema: OVERLAY_SCHEMA, assets: { hide: 'c1' } }, 'c2').overlay.assets.hide).toEqual(['c2'])
  })
  test('即时预览：隐藏的设备和连着它的管道一起消失', () => {
    const lay = applyOverlay(AIR, hideNode(OV(), 'v1').overlay)
    expect(lay.devices.map((d) => d.id)).not.toContain('v1')
    expect(lay.links.flat()).not.toContain('v1')
    expect(lay.topology.pipes.some((p) => p.a[0] === 'v1' || p.b[0] === 'v1')).toBe(false)
  })
})

describe('改名 / 改位号 / 改标题', () => {
  const ctx = { auto: AIR }
  test('改名进 assets.patch；改回台账名 = 删掉，不留空对象', () => {
    const a = renameNode(OV(), 'c1', { name: '1#' }, ctx)
    expect(a).toEqual({ schema: OVERLAY_SCHEMA, assets: { patch: { c1: { name: '1#' } } } })
    expect(renameNode(a, 'c1', { name: '1# 空压机' }, ctx)).toEqual(OV())
    expect(renameNode(a, 'c1', { name: '  ' }, ctx)).toEqual(OV())   // 名称清空 = 回到台账名
  })
  test('清空位号：台账有位号存 tag: null（图上不显示），台账没有就删掉；只改名不动位号', () => {
    expect(renameNode(OV(), 'v1', { tag: '' }, ctx).assets.patch.v1).toEqual({ tag: null })
    expect(renameNode(OV(), 'c1', { tag: '' }, ctx)).toEqual(OV())
    expect(renameNode(OV(), 'v1', { tag: 'V-1A' }, ctx).assets.patch.v1).toEqual({ tag: 'V-1A' })
    const a = renameNode(renameNode(OV(), 'v1', { tag: '' }, ctx), 'v1', { name: '大罐' }, ctx)
    expect(a.assets.patch.v1).toEqual({ tag: null, name: '大罐' })
    expect(applyOverlay(AIR, a).devices.find((d) => d.id === 'v1')).toMatchObject({ name: '大罐' })
    expect(applyOverlay(AIR, a).devices.find((d) => d.id === 'v1')).not.toHaveProperty('tag')
  })
  test('patch 里编辑器不管的字段（模板、压力带）改名时保留', () => {
    const ov = { schema: OVERLAY_SCHEMA, assets: { patch: { c1: { band: 'b1' } } } }
    expect(renameNode(renameNode(ov, 'c1', { name: '1#' }, ctx), 'c1', { name: '1# 空压机' }, ctx)).toEqual(ov)
  })
  test('标题：改了写 title，清空或和底图一样删掉', () => {
    expect(setTitle(OV(), ' 一号站 ', ctx)).toEqual({ schema: OVERLAY_SCHEMA, title: '一号站' })
    expect(setTitle({ schema: OVERLAY_SCHEMA, title: 'x' }, '', ctx)).toEqual(OV())
    expect(setTitle(OV(), '冷站', { auto: { ...CHILLER, title: '冷站' } })).toEqual(OV())
  })
})

describe('其他', () => {
  test('不认识的键原样带回：做一次移动，除 views.2d.nodes 外逐字不变；入参不被改', () => {
    const ov = deepFreeze({ schema: OVERLAY_SCHEMA, topology: { pipes_mode: 'manual', pipes: [{ id: 'p1', from: 'c1:out', to: 'v1:in1' }] },
      bindings: { c2: { p_kw: null } }, assets: { add: [{ id: 'm-1', template: 'tank.air' }] },
      views: { '3d': { place: { c1: { at: [1, 2, 3] } } }, '2d': { notes: [{ at: [5, 5], text: '注' }], areas: [{ rect: [0, 0, 1, 1], label: 'A' }], nodes: { c1: [1, 1] } } }, extra: { keep: true } })
    const a = moveNode(ov, 'c2', [50, 60], airCtx())
    const strip = (o) => { const c = structuredClone(o); delete c.views['2d'].nodes; return c }
    expect(strip(a)).toEqual(strip(ov))
    expect(a.views['2d'].nodes).toEqual({ c1: [1, 1], c2: [50, 60] })
  })
  test('打开：draft_rev 一律用草稿接口的；full 不能编辑；没草稿从已发布的改动层或空改动层开始', () => {
    // 状态接口先给 3，随后别人建了草稿又丢弃，草稿接口给空草稿、5：第一次保存要带 5
    expect(openOverlay({ draft_rev: 5, mode: null, content: null }, null)).toEqual({ editable: true, from: 'empty', overlay: OV(), draft_rev: 5 })
    const pub = { mode: 'overlay', content: { schema: OVERLAY_SCHEMA, title: 'p' } }
    expect(openOverlay({ draft_rev: 2, content: null }, pub)).toMatchObject({ from: 'published', overlay: pub.content, draft_rev: 2 })
    expect(openOverlay({ draft_rev: 2, mode: 'overlay', content: { schema: OVERLAY_SCHEMA, title: 'd' } }, pub)).toMatchObject({ from: 'draft', overlay: { title: 'd' } })
    expect(openOverlay({ draft_rev: 2, mode: 'full', content: { assets: [] } }, pub)).toMatchObject({ editable: false, reason: 'full' })
    expect(openOverlay({ draft_rev: 2, content: null }, { mode: 'full', content: { assets: [] } })).toMatchObject({ editable: false })
  })
  test('内容比较不看键的顺序；字节数按 UTF-8 算', () => {
    expect(sameOverlay({ a: 1, b: { c: [1, { d: 2, e: 3 }] } }, { b: { c: [1, { e: 3, d: 2 }] }, a: 1 })).toBe(true)
    expect(sameOverlay({ a: [1, 2] }, { a: [2, 1] })).toBe(false)
    expect(overlayBytes({ t: '图' })).toBe(JSON.stringify({ t: '' }).length + 3)
  })
})

test('贯通：隐藏 → 改管道 → 存盘 → 重新打开 → 恢复，写出的改动层就是前后端都算过的那两份样例', () => {
  const by = (s) => FX.cases.find((c) => c.name.startsWith(s)).overlay, r = flow()
  expect(r.saved).toEqual(by('F3 隐藏车间期间')); expect(r.restored).toEqual(by('F3 重新打开后恢复车间'))
})
