// 孪生图编辑器 F1：示意图元的 id、改动层（加 / 删 / 再来一个 / 改名）、多台一起挪、图幅加大、左栏筛选、对齐和等距的几何（编辑器设计 §4.3、§4.5、§4.6、§4.8）。
import { describe, test, expect, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { OVERLAY_SCHEMA, emptyOverlay, addElement, deleteElement, duplicateElement, renameElement, moveNodes, growSize, addedOf, applyOverlay, pinnedOf, moveNode } from '../src/admin/twin-editor/model.js'
import { newElementId, nextName, schematicTiles, typesOf, libraryView, SCHEMATIC } from '../src/admin/twin-editor/library.js'
import { align, distribute, gaps, shift, preview, bounds } from '../src/admin/twin-editor/align.js'

const FX = JSON.parse(readFileSync(resolve(__dirname, '../../tests/fixtures/twin_editor_cases.json'), 'utf8'))
const AIR = FX.stations['st-demo-01'], CHILLER = FX.stations['st-chiller-01']
const AUTO_XY = { c1: [100, 80], c2: [100, 200], c3: [100, 320], v1: [340, 200], hdr: [560, 200], ws: [780, 200] }
const airCtx = () => ({ auto: AIR, layout: AIR, freeze: vi.fn(() => AUTO_XY) })
const chCtx = () => ({ auto: CHILLER, layout: CHILLER, freeze: vi.fn(() => { throw new Error('底图带坐标的站不固化') }) })
const deepFreeze = (o) => { if (o && typeof o === 'object') { Object.freeze(o); Object.values(o).forEach(deepFreeze) } return o }
const OV = () => ({ schema: OVERLAY_SCHEMA })
const TANK = { id: 'm-tank0001', template: 'tank.vertical', name: '储气罐' }

describe('示意图元的 id（m- + 8 位，不撞设备编码和已有 id）', () => {
  test('格式：m- 加 8 位小写字母数字', () => {
    for (let i = 0; i < 50; i++) expect(newElementId(new Set())).toMatch(/^m-[a-z0-9]{8}$/)
  })
  test('撞了就重抽：随机数先给出一个已占的，再给新的', () => {
    const seq = [...Array(8).fill(0), ...Array(8).fill(0.5)]   // 第一次全 a = m-aaaaaaaa（已占），第二次全 s
    let i = 0
    const rand = () => seq[i++ % seq.length]
    expect(newElementId(new Set(['m-aaaaaaaa']), rand)).toBe('m-ssssssss')
    i = 0; expect(newElementId(['c1', 'v1'], rand)).toBe('m-aaaaaaaa')   // 数组也行
  })
  test('一直撞就报错，不死循环', () => {
    expect(() => newElementId(new Set(['m-aaaaaaaa']), () => 0)).toThrow()
  })
  test('默认名：被占了加序号', () => {
    expect(nextName('储气罐', ['湿罐'])).toBe('储气罐')
    expect(nextName('储气罐', ['储气罐', '储气罐 2'])).toBe('储气罐 3')
  })
})

describe('左栏：格子和筛选', () => {
  test('模板清单读到了只出那边有的（且不是 part）；读不到按内置的', () => {
    expect(schematicTiles(null).map((t) => t.label)).toEqual(['储气罐', '过滤器', '冷干机', '吸干机', '分流接头', '汇流接头', '总管', '分气块', '车间', '球阀', '分集水器', '末端'])
    const tiles = schematicTiles([{ name: 'tank.vertical', type: 'tank' }, { name: 'zone.workshop', type: 'workshop' }, { name: 'valve.vent', type: 'part' }, { name: 'chiller.screw', type: 'chiller' }])
    expect(tiles.map((t) => t.template)).toEqual(['tank.vertical', 'zone.workshop'])
    expect(typesOf([{ name: 'x.y', type: 'sensor', label: 'X' }])).toMatchObject({ 'x.y': { type: 'sensor' }, 'tank.vertical': { type: 'tank' } })
  })
  const stations = [{ id: 'c1', name: '1# 空压机', tag: 'C-01', type: 'compressor' }, { id: 'c4', name: '4# 空压机', tag: 'C-04', type: 'compressor' },
    { id: 'v1', name: '湿罐', tag: 'V-01', type: 'tank' }, { id: 'f1', name: '前置过滤器', tag: 'F-01', type: 'filter' }, { id: 'em', name: '总进线电表', type: 'meter' }, { id: 'x', name: '怪东西', type: 'robot' }]
  const base = { stations, unplaced: ['c4'], hidden: ['em'], tiles: schematicTiles(null) }
  test('不搜：未摆放、按类别分组（顺序固定，没列到的进「其他」）、已上图打勾、已隐藏放栏底', () => {
    const v = libraryView(base)
    expect(v.unplaced.map((r) => r.id)).toEqual(['c4'])
    expect(v.groups.map((g) => [g.label, g.rows.map((r) => r.id)])).toEqual([['空压机', ['c1']], ['储气罐', ['v1']], ['后处理', ['f1']], ['其他', ['x']]])
    expect(v.groups.every((g) => g.rows.every((r) => r.on))).toBe(true)
    expect(v.hidden.map((r) => r.id)).toEqual(['em']); expect(v.placedN).toBe(4); expect(v.empty).toBe(false)
  })
  test('搜索同时筛全部：名称、位号（不分大小写）、类别名、图元名', () => {
    expect(libraryView({ ...base, q: 'c-0' }).groups.flatMap((g) => g.rows.map((r) => r.id))).toEqual(['c1'])
    expect(libraryView({ ...base, q: 'c-0' }).unplaced.map((r) => r.id)).toEqual(['c4'])
    expect(libraryView({ ...base, q: 'c-0' }).tiles).toEqual([])
    expect(libraryView({ ...base, q: '后处理' }).groups.map((g) => g.label)).toEqual(['后处理'])
    const tank = libraryView({ ...base, q: '罐' })
    expect(tank.groups.flatMap((g) => g.rows.map((r) => r.id))).toEqual(['v1']); expect(tank.tiles.map((t) => t.label)).toEqual(['储气罐'])
    expect(libraryView({ ...base, q: '已隐藏的不算' }).hidden).toHaveLength(1)   // 栏底不随搜索变
  })
  test('搜不到：empty = true（空白搜索不算）', () => {
    expect(libraryView({ ...base, q: '冷却塔' }).empty).toBe(true)
    expect(libraryView({ ...base, q: '   ' }).empty).toBe(false)
  })
})

describe('加示意图元（assets.add + views.2d.nodes）', () => {
  test('空压站第一次加：先固化整张图再加，一次调用一份新状态，原来的不改', () => {
    const ctx = airCtx(), before = deepFreeze(OV())
    const o = addElement(before, TANK, [460.4, 199.6], ctx)
    expect(o.assets.add).toEqual([TANK])
    expect(pinnedOf(o)).toEqual({ ...AUTO_XY, [TANK.id]: [460, 200] })
    expect(ctx.freeze).toHaveBeenCalledTimes(1); expect(before).toEqual(OV())
  })
  test('冷站（底图带坐标）不固化；已有 add 往后加；位号给了才写', () => {
    const ctx = chCtx()
    const a = addElement(OV(), TANK, [300, 120], ctx), b = addElement(a, { id: 'm-shop0001', template: 'zone.workshop', name: '车间', tag: 'WS-1' }, [900, 900], ctx)
    expect(pinnedOf(a)).toEqual({ [TANK.id]: [300, 120] })
    expect(addedOf(b).map((x) => x.id)).toEqual([TANK.id, 'm-shop0001']); expect(addedOf(b)[1].tag).toBe('WS-1'); expect('tag' in addedOf(b)[0]).toBe(false)
  })
  test('即时画（applyOverlay）：按模板定类型，名称位号照给；没传类型表时用内置的', () => {
    const o = addElement(OV(), { ...TANK, tag: 'V-09' }, [300, 120], chCtx())
    const d = applyOverlay(CHILLER, o).devices.find((x) => x.id === TANK.id)
    expect(d).toMatchObject({ id: TANK.id, type: 'tank', name: '储气罐', tag: 'V-09', template: 'tank.vertical' })
    expect(applyOverlay(CHILLER, o, { 'tank.vertical': { type: 'filter' } }).devices.find((x) => x.id === TANK.id).type).toBe('filter')
  })
})

describe('删示意图元（真删除：连它的管道、绑定、走线一起）', () => {
  const FULL = () => ({ schema: OVERLAY_SCHEMA, title: '留着',
    assets: { add: [TANK, { id: 'm-shop0001', template: 'zone.workshop', name: '车间' }], patch: { [TANK.id]: { name: 'x' }, c1: { name: '1#' } }, hide: ['c3'] },
    bindings: { [TANK.id]: { p: 'ai:p' }, c1: { p_kw: 'm:p' } },
    topology: { pipes_mode: 'manual', pipes: [{ id: 'q1', from: 'c1:out', to: `${TANK.id}:in1` }, { id: 'q2', from: `${TANK.id}:out`, to: 'm-shop0001:a' }, { id: 'q3', from: 'c1:out', to: 'v1:in1' }] },
    views: { '2d': { nodes: { [TANK.id]: [1, 2], 'm-shop0001': [3, 4], c1: [5, 6] }, pipes: { q1: [[0, 0], [1, 0]], q3: [[0, 0], [0, 1]] }, labels: { [TANK.id]: 'below' }, bars: { [TANK.id]: [[0, 0], [9, 0]] } },
      '3d': { place: { [TANK.id]: { x: 1 }, c1: { x: 2 } }, pipes: { q2: { via: [] } } } } })
  test('assets.add / nodes / patch / bindings / labels / bars / 3D 摆放里的它都拿掉；连着它的两根管道和走线删掉；别的原样', () => {
    const o = deleteElement(deepFreeze(FULL()), TANK.id)
    expect(o).toEqual({ schema: OVERLAY_SCHEMA, title: '留着',
      assets: { add: [{ id: 'm-shop0001', template: 'zone.workshop', name: '车间' }], patch: { c1: { name: '1#' } }, hide: ['c3'] },
      bindings: { c1: { p_kw: 'm:p' } },
      topology: { pipes_mode: 'manual', pipes: [{ id: 'q3', from: 'c1:out', to: 'v1:in1' }] },
      views: { '2d': { nodes: { 'm-shop0001': [3, 4], c1: [5, 6] }, pipes: { q3: [[0, 0], [0, 1]] } }, '3d': { place: { c1: { x: 2 } } } } })
  })
  test('3D 里放在它上面的（place.X.on === 它）一起拿掉：服务端会忽略并报 overlay_orphan；放在别的上面的不动', () => {
    const ov = FULL(); ov.views['3d'].place = { c1: { x: 2 }, v1: { on: TANK.id, x: 1 }, v2: { on: 'c1', x: 3 } }
    expect(deleteElement(deepFreeze(ov), TANK.id).views['3d'].place).toEqual({ c1: { x: 2 }, v2: { on: 'c1', x: 3 } })
  })
  test('views.2d.auto 里它那一项也拿掉（别的留着）', () => {
    const ov = FULL(); ov.views['2d'].auto = { [TANK.id]: [1, 2], c1: [5, 6] }
    expect(deleteElement(deepFreeze(ov), TANK.id).views['2d'].auto).toEqual({ c1: [5, 6] })
  })
  test('删掉最后一个：assets.add 整段拿掉，不留空数组', () => {
    const o = deleteElement(addElement(OV(), TANK, [300, 120], chCtx()), TANK.id)
    expect(o).toEqual(OV())
  })
  test('本站设备删不了（只能隐藏）：原样返回', () => {
    expect(deleteElement(FULL(), 'c1')).toEqual(FULL())
  })
})

describe('再来一个、改名', () => {
  test('⌘D：同模板、新 id、新名字、放在给的位置；位号不带', () => {
    const a = addElement(OV(), { ...TANK, tag: 'V-09' }, [300, 120], chCtx())
    const b = duplicateElement(a, TANK.id, 'm-tank0002', '储气罐 2', [340, 160], chCtx())
    expect(addedOf(b)[1]).toEqual({ id: 'm-tank0002', template: 'tank.vertical', name: '储气罐 2' })
    expect(pinnedOf(b)['m-tank0002']).toEqual([340, 160])
    expect(duplicateElement(a, 'c1', 'm-x', 'x', [0, 0], chCtx())).toEqual(a)   // 本站设备不能复制
  })
  test('改名改的是 assets.add 那一项（不是 patch）；名称清空不改；位号清空 = 去掉', () => {
    const a = addElement(OV(), { ...TANK, tag: 'V-09' }, [300, 120], chCtx())
    const b = renameElement(a, TANK.id, { name: ' 干罐 ', tag: '' })
    expect(addedOf(b)[0]).toEqual({ id: TANK.id, template: 'tank.vertical', name: '干罐' })
    expect(b.assets.patch).toBeUndefined()
    expect(addedOf(renameElement(b, TANK.id, { name: '  ' }))[0].name).toBe('干罐')
  })
})

describe('多台一起挪、图幅加大', () => {
  test('moveNodes：空压站只固化一次，几台都写上，一份新状态', () => {
    const ctx = airCtx()
    const o = moveNodes(OV(), { c1: [110, 90], c2: [110, 210] }, ctx)
    expect(ctx.freeze).toHaveBeenCalledTimes(1)
    expect(pinnedOf(o)).toEqual({ ...AUTO_XY, c1: [110, 90], c2: [110, 210] })
  })
  test('moveNodes：冷站挪回底图位置的那台删掉这一项（同 moveNode）', () => {
    const ctx = chCtx(), b = CHILLER.view2d.nodes
    const o = moveNodes(moveNode(OV(), 'ch-1', [0, 0], ctx), { 'ch-1': b['ch-1'], 'ch-2': [700, 300] }, ctx)
    expect(pinnedOf(o)).toEqual({ 'ch-2': [700, 300] })
  })
  test('growSize：放的那台离图幅右边 / 下边不到 160 就加大，再多留 200；没到边不写', () => {
    const ctx = chCtx()   // 底图 1400 × 790
    const near = addElement(OV(), TANK, [1300, 200], ctx)
    expect(growSize(near, [TANK.id], ctx).views['2d'].size).toEqual([1660, 790])
    const low = addElement(OV(), TANK, [200, 700], ctx)
    expect(growSize(low, [TANK.id], ctx).views['2d'].size).toEqual([1400, 1060])
    const mid = addElement(OV(), TANK, [500, 300], ctx)
    expect(growSize(mid, [TANK.id], ctx)).toBe(mid)
    const big = growSize(near, [TANK.id], ctx)
    expect(growSize(moveNode(big, TANK.id, [1450, 200], ctx), [TANK.id], ctx).views['2d'].size).toEqual([1660, 790])   // 改动层里的 1660 还够
    expect(growSize(moveNode(big, TANK.id, [1550, 200], ctx), [TANK.id], ctx).views['2d'].size).toEqual([1920, 790])   // 从改动层的 size 接着加   // 改动层里已有 size 就从它接着加
  })
})

describe('对齐和等距（以最靠边的那个为准；一次给出全部新位置）', () => {
  const B = [{ id: 'a', x: 100, y: 100, w: 80, h: 60 }, { id: 'b', x: 140, y: 230, w: 120, h: 40 }, { id: 'c', x: 90.4, y: 400, w: 60, h: 100 }]
  test('左 / 右 / 水平居中：只动 x；结果取整；已经在位的不出现', () => {
    expect(bounds(B).l).toBe(60)
    expect(align(B, 'left')).toEqual({ b: [120, 230] })   // c 的左边 60.4，取整后已经在 60 上
    expect(align(B, 'right')).toEqual({ a: [160, 100], c: [170, 400] })
    expect(align(B, 'hcenter')).toEqual({ a: [130, 100], b: [130, 230], c: [130, 400] })
  })
  test('顶 / 底 / 垂直居中：只动 y', () => {
    expect(align(B, 'top')).toEqual({ b: [140, 90], c: [90, 120] })
    expect(align(B, 'bottom')).toEqual({ a: [100, 420], b: [140, 430] })
    expect(align(B, 'vcenter')).toEqual({ a: [100, 260], b: [140, 260], c: [90, 260] })
  })
  test('少于 2 个、认不出的键：不动', () => {
    expect(align(B.slice(0, 1), 'left')).toEqual({}); expect(align(B, 'diag')).toEqual({})
  })
  test('等距：两头不动，中间挪到空隙相等；纵向同理；少于 3 个不动', () => {
    const R = [{ id: 'a', x: 50, y: 0, w: 100, h: 10 }, { id: 'b', x: 200, y: 0, w: 60, h: 10 }, { id: 'c', x: 500, y: 0, w: 100, h: 10 }]
    expect(gaps(R, 'x')).toEqual([70, 220])
    const d = distribute(R, 'x')
    expect(d).toEqual({ b: [275, 0] })
    expect(gaps(R.map((b) => (d[b.id] ? { ...b, x: d[b.id][0] } : b)), 'x')).toEqual([145, 145])
    const V = R.map((b) => ({ ...b, x: 0, y: b.x, w: 10, h: b.w }))
    expect(distribute(V, 'y')).toEqual({ b: [0, 275] })
    expect(distribute(R.slice(0, 2), 'x')).toEqual({})
  })
  test('整体挪：每台都挪同样多，相对位置不变', () => {
    expect(shift(B, 10, -5)).toEqual({ a: [110, 95], b: [150, 225], c: [100, 395] })
  })
  test('悬停预告：写挪得最多的那台和方向；都在位写「已经…了」', () => {
    expect(preview(B, 'left', { b: '2# 空压机', c: '3#' })).toBe('点「左对齐」后 2# 空压机 会左移 20')
    expect(preview(B, 'right', { a: '1#', c: '3#' })).toBe('点「右对齐」后 3# 会右移 80，另有 1 台跟着挪')
    expect(preview([B[0], { ...B[0], id: 'z', y: 300 }], 'left')).toBe('已经左对齐了，点了不会变')
    expect(preview([B[0], { ...B[0], id: 'z', y: 400 }, { ...B[0], id: 'y', y: 500 }], 'y')).toBe('点「纵向等距」后 z 会上移 100')
    expect(preview([B[0], { ...B[0], id: 'z', y: 300 }, { ...B[0], id: 'y', y: 500 }], 'y')).toBe('已经等距了，点了不会变')
  })
})
