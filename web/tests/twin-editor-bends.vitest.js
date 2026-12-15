// 孪生图编辑器 F3：管道拐点的几何（编辑器设计 §4.2「走线」、§4.8「拐点：加、删、拖；结果只有横竖线段；两头设备挪动后的保留 / 退回自动规则」）
import { describe, test, expect } from 'vitest'
import { isOrtho, tidy, moveBend, addBend, removeBend, followEnds, followPipes } from '../src/admin/twin-editor/bends.js'

const Z = [[0, 0], [50, 0], [50, 100], [200, 100]]   // 两头横着进出的 Z
const FIVE = [[0, 0], [40, 0], [40, 60], [120, 60], [120, 200], [200, 200]]

describe('拖拐点', () => {
  test('中间的拐点：前后两段跟着平移，别的点不动', () => {
    expect(moveBend(FIVE, 2, [60, 80])).toEqual([[0, 0], [60, 0], [60, 80], [120, 80], [120, 200], [200, 200]])
  })
  test('挨着管道头的拐点：竖着挪要在靠近接口那一段补台阶，接口不动', () => {
    expect(moveBend(Z, 1, [70, 0])).toEqual([[0, 0], [70, 0], [70, 100], [200, 100]])
    expect(moveBend(Z, 1, [50, 30])).toEqual([[0, 0], [25, 0], [25, 30], [50, 30], [50, 100], [200, 100]])
  })
  test('拖不过接口：接口外面留一截直管，不倒插回设备里', () => {
    expect(moveBend(Z, 1, [-50, 0])).toEqual([[0, 0], [8, 0], [8, 100], [200, 100]])
    expect(moveBend(Z, 2, [400, 100])).toEqual([[0, 0], [192, 0], [192, 100], [200, 100]])
    expect(moveBend(FIVE, 2, [-30, 80])[1]).toEqual([8, 0])   // 隔一个的拐点也会带着第一段走
  })
  test('两头的点不能拖；入参不变', () => {
    const p = JSON.parse(JSON.stringify(Z)); moveBend(p, 1, [9, 9]); expect(p).toEqual(Z)
    expect(moveBend(Z, 0, [9, 9])).toEqual(Z); expect(moveBend(Z, 3, [9, 9])).toEqual(Z)
  })
})

describe('加、删拐点', () => {
  test('直管上双击：拱出一个台阶，两头不动；反方向画的、竖着的一样；太短的加不下', () => {
    expect(addBend([[0, 0], [200, 0]], [100, 3])).toEqual([[0, 0], [70, 0], [70, -40], [130, -40], [130, 0], [200, 0]])
    expect(addBend([[200, 0], [0, 0]], [100, 3])).toEqual([[200, 0], [130, 0], [130, -40], [70, -40], [70, 0], [0, 0]])
    expect(addBend(Z, [52, 50])).toEqual([[0, 0], [50, 0], [50, 25], [10, 25], [10, 75], [50, 75], [50, 100], [200, 100]])
    expect(addBend([[0, 0], [20, 0]], [10, 0])).toBeNull()
  })
  test('删台阶上的一个角：拉直；删了就会换方向进出接口的（Z、单弯）→ null，回到自动', () => {
    const b = addBend([[0, 0], [200, 0]], [100, 0])
    for (const i of [1, 2, 3, 4]) expect(removeBend(b, i)).toEqual([[0, 0], [200, 0]])   // 删哪个角，整个台阶都没了
    expect(removeBend(Z, 1)).toBeNull(); expect(removeBend([[0, 0], [50, 0], [50, 90]], 1)).toBeNull(); expect(removeBend(Z, 0)).toBeNull()
    for (const i of [1, 2, 3, 4]) { const p = removeBend(FIVE, i); expect(p).toHaveLength(4); expect(p[1][1]).toBe(0); expect(p[2][1]).toBe(200) }   // 还是横着出、横着进
  })
})

describe('两头的设备挪了', () => {
  test('只调靠近设备的那一段；两头一起挪整根平移；没挪原样', () => {
    expect(followEnds(FIVE, [0, 20], [0, 0])).toEqual([[0, 20], [40, 20], [40, 60], [120, 60], [120, 200], [200, 200]])
    expect(followEnds(FIVE, [0, 0], [30, -20])).toEqual([[0, 0], [40, 0], [40, 60], [120, 60], [120, 180], [230, 180]])
    expect(followEnds(FIVE, [5, 5], [5, 5])).toEqual(FIVE.map(([x, y]) => [x + 5, y + 5]))
    expect(followEnds(FIVE, [0, 0], [0, 0])).toBe(FIVE)
  })
  test('直管错开了：正中补一个台阶，两头仍从原来的地方、朝原来的方向进出（冷站的竖管）', () => {
    expect(followEnds([[520, 272], [520, 318]], [0, 0], [60, 50])).toEqual([[520, 272], [520, 320], [580, 320], [580, 368]])
    expect(followEnds([[520, 483], [520, 422]], [0, 0], [60, 10])).toEqual([[520, 483], [520, 458], [580, 458], [580, 432]])
    expect(followEnds([[0, 0], [100, 0]], [0, 10], [0, 0])).toEqual([[0, 10], [50, 10], [50, 0], [100, 0]])
  })
  test('保不住 → 退回自动：直管错开又放不下台阶、靠近设备的那一段会倒着插回设备里', () => {
    expect(followEnds([[0, 0], [100, 0]], [90, 10], [0, 0])).toBeNull(); expect(followEnds([[0, 0], [100, 0]], [120, 10], [0, 0])).toBeNull()
    expect(followEnds([[0, 0], [100, 0]], [120, 0], [0, 0])).toBeNull(); expect(followEnds([[0, 0], [0, 10]], [5, 0], [0, 0])).toBeNull()
    expect(followEnds([[0, 0], [100, 0]], [10, 0], [0, 0])).toEqual([[10, 0], [100, 0]])
    expect(followEnds(FIVE, [60, 0], [0, 0])).toBeNull()   // 起点挪到第一个拐点右边
    const U = [[0, 0], [40, 0], [40, 100], [0, 100]]   // 出口接出口的 U 形管：中间段缩没了
    expect(followEnds(U, [0, 100], [0, 0])).toBeNull(); expect(followEnds(U, [0, 100], [-30, 0])).toBeNull()
    expect(followEnds([[0, 0], [50, 20]], [0, 1], [0, 0])).toBeNull()   // 斜线（手写的）：一动就退回自动
  })
  test('整张图：动了的调，保不住的去掉并报出来，没动的、认不出两头的原样', () => {
    const r = followPipes({ a: FIVE, b: [[0, 0], [10, 0]], c: Z, x: Z }, { a: ['p', 'q'], b: ['p', 'r'], c: ['q', 'r'] }, { p: [0, 0], q: [1, 1], r: [2, 2] }, { p: [0, 10], q: [1, 1], r: [2, 2] })
    expect(r.lost).toEqual(['b']); expect(Object.keys(r.pipes)).toEqual(['a', 'c', 'x'])
    expect(r.pipes.c).toBe(Z); expect(r.pipes.x).toBe(Z); expect(r.pipes.a[1]).toEqual([40, 10])
  })
})

test('随机拖、加、删、挪：结果始终横平竖直，两头不动（挪设备时跟着设备）', () => {
  let s = 7; const rnd = (n) => { s = (s * 1103515245 + 12345) % 2147483648; return s % n }
  for (let k = 0; k < 400; k++) {
    let p = [[0, 0], [50 + rnd(50), 0]]; p = [...p, [p[1][0], 100 + rnd(100)], [300, 0]]; p[3][1] = p[2][1]
    for (let j = 0; j < 8; j++) {
      const op = rnd(4), i = 1 + rnd(Math.max(1, p.length - 2)), [a, b] = [p[0], p[p.length - 1]]
      const d = [rnd(60) - 30, rnd(60) - 30]
      const q = op === 0 ? moveBend(p, i, [rnd(400), rnd(300)]) : op === 1 ? addBend(p, [rnd(300), rnd(200)]) : op === 2 ? removeBend(p, i) : followEnds(p, d, [0, 0])
      if (!q) continue
      expect(isOrtho(q), JSON.stringify([op, p, q])).toBe(true); expect(tidy(q)).toEqual(q)
      const dir = (r) => [[r[0], r[1]], [r.at(-2), r.at(-1)]].map(([v, w]) => [Math.sign(w[0] - v[0]), Math.sign(w[1] - v[1])])
      expect(dir(q), JSON.stringify([op, p, q])).toEqual(dir(p))   // 进出设备的方向不变
      expect(q[0]).toEqual(op === 3 ? [a[0] + d[0], a[1] + d[1]] : a); expect(q[q.length - 1]).toEqual(b)
      p = q
    }
  }
})
