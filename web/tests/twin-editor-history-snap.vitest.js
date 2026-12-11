// 孪生图编辑器 E1：撤销栈（100 步）和拖动吸附 / 对齐线（编辑器设计 §3.3、§3.7）。
import { beforeEach, afterEach, describe, test, expect } from 'vitest'
import { initHistory, commit, undo, redo, canUndo, canRedo, undoLabel, redoLabel, LIMIT } from '../src/admin/twin-editor/history.js'
import { snapGrid, snapMove } from '../src/admin/twin-editor/snap.js'
// 快捷键按 Mac 的写法断言（⌘Z）；happy-dom 的 platform 随跑测试的机器变，钉成 Mac
beforeEach(() => Object.defineProperty(navigator, 'platform', { configurable: true, get: () => 'MacIntel' }))
afterEach(() => { delete navigator.platform })

describe('撤销栈', () => {
  test('做、撤销、重做；标签跟着走', () => {
    let h = initHistory({ n: 0 })
    expect(canUndo(h)).toBe(false)
    h = commit(h, { n: 1 }, '移动 1# 空压机')
    h = commit(h, { n: 2 }, '隐藏 储气罐')
    expect(undoLabel(h)).toBe('隐藏 储气罐')
    h = undo(h)
    expect(h.present).toEqual({ n: 1 })
    expect([undoLabel(h), redoLabel(h), canRedo(h)]).toEqual(['移动 1# 空压机', '隐藏 储气罐', true])
    h = redo(h)
    expect(h.present).toEqual({ n: 2 })
    expect(redo(h)).toBe(h)
    expect(undo(undo(undo(h))).present).toEqual({ n: 0 })
  })
  test('新操作清掉重做栈；同一个对象再 commit 不算一步', () => {
    let h = commit(commit(initHistory(0), 1, 'a'), 2, 'b')
    h = commit(undo(h), 3, 'c')
    expect(canRedo(h)).toBe(false)
    expect(commit(h, h.present, 'x')).toBe(h)
  })
  test(`超过 ${LIMIT} 步丢最早的`, () => {
    let h = initHistory(0)
    for (let i = 1; i <= LIMIT + 5; i++) h = commit(h, i, `第 ${i} 步`)
    expect(h.past).toHaveLength(LIMIT)
    while (canUndo(h)) h = undo(h)
    expect(h.present).toBe(5)
  })
  test('20 步撤销再 20 步重做，结果一致', () => {
    let h = initHistory({ k: [] })
    for (let i = 0; i < 20; i++) h = commit(h, { k: [...h.present.k, i] }, String(i))
    const end = h.present
    for (let i = 0; i < 20; i++) h = undo(h)
    expect(h.present).toEqual({ k: [] })
    for (let i = 0; i < 20; i++) h = redo(h)
    expect(h.present).toBe(end)
  })
})

describe('吸附和对齐线', () => {
  const box = (id, x, y, w = 80, h = 60) => ({ id, x, y, w, h })
  test('网格：落在最近的 10 px 格点；⌥ 按住不吸', () => {
    expect(snapGrid(14)).toBe(10)
    expect(snapGrid(15)).toBe(20)
    expect(snapMove(box('m', 123, 457), [])).toMatchObject({ x: 120, y: 460, guides: [], gaps: [] })
    expect(snapMove(box('m', 123, 457), [box('a', 120, 300)], { free: true })).toEqual({ x: 123, y: 457, guides: [], gaps: [] })
  })
  test('中线对齐：竖线从两台的上沿画到下沿', () => {
    const r = snapMove(box('m', 504, 400), [box('a', 500, 100)])
    expect(r.x).toBe(500)
    expect(r.guides).toContainEqual({ axis: 'x', at: 500, from: 70, to: 430, ids: ['a'], kind: 'center' })
  })
  test('左沿对齐（宽度不同）和下沿对齐', () => {
    const r = snapMove(box('m', 103, 200, 120, 60), [box('a', 80, 50, 80, 60)])
    expect(r.x - 60).toBe(40)   // 左沿 = a 的左沿 40
    expect(r.guides.find((g) => g.axis === 'x').kind).toBe('start')
    const s = snapMove(box('m', 300, 213, 80, 40), [box('a', 100, 200, 80, 60)])
    expect(s.y + 20).toBe(230)
    expect(s.guides.find((g) => g.axis === 'y')).toMatchObject({ at: 230, kind: 'end', from: 60, to: 340 })
  })
  test('超出吸附距离不对齐，按网格', () => {
    expect(snapMove(box('m', 513, 400), [box('a', 500, 100)])).toMatchObject({ x: 510, guides: [] })
    expect(snapMove(box('m', 513, 400), [box('a', 500, 100)], { tol: 20 }).x).toBe(500)
  })
  test('左右两个邻居之间：间距相等时吸到正中并给出间距', () => {
    const r = snapMove(box('m', 302, 500), [box('a', 100, 505), box('b', 500, 495)])
    expect(r.x).toBe(300)
    expect(r.gaps).toEqual([{ axis: 'x', size: 120, segs: [[140, 260], [340, 460]], cross: r.y }])
  })
  test('等间距的反例：离正中超过吸附距离不吸；别的行的设备不算邻居（Opus 第 1 轮建议 1）', () => {
    const ab = [box('a', 100, 505), box('b', 500, 495)]
    expect(snapMove(box('m', 330, 500), ab)).toMatchObject({ x: 330, gaps: [] })
    expect(snapMove(box('m', 302, 500), [box('a', 100, 505), box('c', 500, 900)])).toMatchObject({ x: 300, gaps: [] })
  })
  test('优先级：能对齐时先对齐（不给间距）；等间距不在格点上时按等间距，不再吸到网格', () => {
    const r = snapMove(box('m', 302, 500), [box('a', 100, 505), box('b', 500, 495), box('d', 305, 900)])
    expect(r.x).toBe(305)
    expect(r.gaps).toEqual([])
    const g = snapMove(box('m', 303, 500), [box('a', 100, 505), box('b', 495, 495)])
    expect(g.x).toBe(297.5)
    expect(g.gaps[0].size).toBe(117.5)
    expect(snapGrid(-3)).toBe(0)
    expect(Object.is(snapGrid(-3), -0)).toBe(false)
  })
})
