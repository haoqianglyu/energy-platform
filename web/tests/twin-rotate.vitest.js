// 孪生图编辑器 F6：旋转（编辑器设计 §4.6）。接口位置和朝向跟着图元转，转过的接口自动走线从朝向直着出来
import { describe, test, expect } from 'vitest'
import { rotOf, portOffset, portDir, anchorsOf, turnRoute, routes2D } from '../src/twin/ports.js'

const PUMP = { id: 'p', type: 'pump', template: 'pump.vsd' }, BOX = { w: 60, h: 60 }
describe('接口跟着转', () => {
  test('水泵四个方向：出口右 → 下 → 左 → 上（同图元里的管嘴），进口在对面', () => {
    expect([0, 90, 180, 270].map((r) => portOffset(PUMP, 'discharge', BOX, r))).toEqual([[30, 0], [0, 30], [-30, 0], [0, -30]])
    expect([0, 90, 180, 270].map((r) => portOffset(PUMP, 'suction', BOX, r))).toEqual([[-30, 0], [0, -30], [30, 0], [0, 30]])
    expect([0, 90, 180, 270].map((r) => portDir(PUMP, 'suction', r))).toEqual([[-1, 0], [0, -1], [1, 0], [0, 1]])
  })
  test('朝向的写法：-90 = 270，450 = 90，不是 90 的倍数、不是数的当 0', () => {
    expect([[0, 0], [0, 0, -90], [0, 0, 450], [0, 0, 45], [0, 0, 'x'], null].map(rotOf)).toEqual([0, 270, 90, 0, 0, 0])
  })
  test('接入点：坐标按朝向，名字不变', () => {
    expect(anchorsOf(PUMP, [100, 200, 90], BOX).map((a) => [a.x, a.y, a.label])).toEqual([[100, 170, '吸入口'], [100, 230, '排出口']])
  })
})

const ortho = (p) => p.every((q, i) => !i || q[0] === p[i - 1][0] || q[1] === p[i - 1][1])
describe('走线', () => {
  test('正对着：一根直线；错开：两个弯；同向：绕一下，都不倒插', () => {
    expect(turnRoute([0, 0], [0, 1], [0, 100], [0, -1])).toEqual([[0, 0], [0, 100]])
    expect(turnRoute([0, 0], [0, 1], [60, 100], [0, -1])).toEqual([[0, 0], [0, 50], [60, 50], [60, 100]])
    expect(turnRoute([0, 0], [0, 1], [100, 60], [-1, 0])).toEqual([[0, 0], [0, 60], [100, 60]])
  })
  test('随机摆：横平竖直，从接口朝外出、朝里进，端点不动', () => {
    let s = 5; const rnd = (n) => { s = (s * 1103515245 + 12345) % 2147483648; return s % n }, D = [[1, 0], [0, 1], [-1, 0], [0, -1]]
    for (let k = 0; k < 600; k++) {
      const A = { x: 0, y: 0, w: 60, h: 60 }, B = { x: rnd(800) - 400, y: rnd(800) - 400, w: 60, h: 60 }
      if (Math.abs(B.x) < 130 && Math.abs(B.y) < 130) continue
      const a = D[rnd(4)], b = D[rnd(4)], P = [a[0] * 30, a[1] * 30], Q = [B.x + b[0] * 30, B.y + b[1] * 30], r = turnRoute(P, a, Q, b, [A, B])
      expect(r, JSON.stringify([a, b, B])).not.toBeNull(); expect(ortho(r)).toBe(true); expect([r[0], r.at(-1)]).toEqual([P, Q])
      expect([Math.sign(r[1][0] - P[0]), Math.sign(r[1][1] - P[1])], JSON.stringify(r)).toEqual(a.map((v) => v + 0))
      expect([Math.sign(r.at(-2)[0] - Q[0]), Math.sign(r.at(-2)[1] - Q[1])], JSON.stringify(r)).toEqual(b.map((v) => v + 0))
    }
  })
  test('手画管道的图：转过的泵从管嘴出线；没归人管的图不变', () => {
    const L = (mode) => ({ devices: [PUMP, { id: 'q', type: 'chiller', template: 'chiller.screw' }], links: [['p', 'q']], topology: { ...(mode && { pipes_mode: mode }), pipes: [{ id: 'a', a: ['p', 'discharge'], b: ['q', 'condIn'] }] }, view2d: { nodes: { p: [100, 100, 90], q: [400, 400] } } })
    const r = routes2D(L('manual'))[0].pts; expect(r[0]).toEqual([100, 130]); expect(r[1][0]).toBe(100); expect(r.at(-1)).toEqual([302, 376])
    const flat = L(); flat.view2d.nodes.p = [100, 100]; expect(routes2D(L())).toEqual(routes2D(flat))
  })
})
