// 孪生图编辑器 E2b：自动走线在编辑器里被拖反了方向时的绕行（state.js routePts；E2 自审建议 2，定方向后改）。
// A 在 B 右边（竖向：A 在 B 下面）以前按「两台中间拐」走，拐点落进别的设备、末段和主干线重合、起点在 A 身体里往回穿。
// 现在：从 A 出口那一侧出外框，走两台之外的横道（上下有空当走空当正中，否则绕到上面或下面取近的），从 B 进口那一侧进去。
// 自动排布永远是 A 在左（上）、B 在右（下），所以看板不变：tests/twin-nodes 的快照 + scripts/twin-pixel-compare.mjs 21 对逐像素相同。
import { test, expect } from 'vitest'
import { routePts } from '@/twin/state.js'

const inside = (b, [x, y]) => x > b.x - b.w / 2 + 0.5 && x < b.x + b.w / 2 - 0.5 && y > b.y - b.h / 2 + 0.5 && y < b.y + b.h / 2 - 0.5
// 线段穿过盒子内部：取线段上的密点看有没有落进去（skip：允许穿的那几段，即最后进进口的一段）
const crosses = (b, pts, skip = []) => pts.slice(1).some((q, i) => !skip.includes(i) && Array.from({ length: 41 }, (_, k) => [pts[i][0] + (q[0] - pts[i][0]) * k / 40, pts[i][1] + (q[1] - pts[i][1]) * k / 40]).some((pt) => inside(b, pt)))
const ortho = (pts) => pts.slice(1).every((q, i) => q[0] === pts[i][0] || q[1] === pts[i][1])

test('自审里那一例：4# 拖到冷干机右下方，管道不再从冷干机身后穿、不和主干线重合，起点在 4# 外框上', () => {
  const A = { x: 850, y: 445, w: 150, h: 170 }, B = { x: 251, y: 360, w: 130, h: 300 }, dryer = { x: 537, y: 360, w: 130, h: 190 }
  const pts = routePts(A, B, 'h', 'compressor', 'tank')
  expect(ortho(pts)).toBe(true)
  expect(pts[0]).toEqual([A.x + A.w / 2, A.y])   // A 右侧外框
  expect(pts[1][0]).toBeGreaterThan(A.x + A.w / 2)   // 先往右出去，不往回穿 A
  expect(crosses(dryer, pts)).toBe(false); expect(crosses(A, pts)).toBe(false)
  expect(crosses(B, pts, [pts.length - 2])).toBe(false)   // 只有最后一段从 B 左侧进进口
  expect(pts.at(-2)[0]).toBeLessThan(B.x - B.w / 2); expect(pts.at(-1)[1]).toBe(B.y)
  // 横道在两台下面（离两台中心近的一边），不和 y = 360 的主干线重合
  expect(pts[2][1]).toBeGreaterThan(Math.max(A.y + A.h / 2, B.y + B.h / 2)); expect(pts.slice(1, -2).some((q) => q[1] === 360)).toBe(false)
})

test('A 在 B 右上方、上下有空当：走空当正中；贴得很近：绕到两台上面或下面（取近的）', () => {
  const B = { x: 200, y: 400, w: 100, h: 100 }
  let pts = routePts({ x: 600, y: 100, w: 100, h: 100 }, B, 'h', 'compressor', 'tank')
  expect(pts[2][1]).toBe(250)   // A 下沿 150、B 上沿 350 的正中
  pts = routePts({ x: 600, y: 330, w: 100, h: 100 }, B, 'h', 'compressor', 'tank')
  expect(pts[2][1]).toBe(260)   // 没空当：两台上沿 280 再往上 20（比绕到下面近）
  expect(ortho(pts)).toBe(true)
})

test('正常方向（A 在左）不变：同高直连、不同高 Z 形', () => {
  const A = { x: 100, y: 200, w: 120, h: 100 }
  expect(routePts(A, { x: 400, y: 200, w: 120, h: 100 }, 'h', 'compressor', 'tank')).toHaveLength(2)
  expect(routePts(A, { x: 400, y: 300, w: 120, h: 100 }, 'h', 'compressor', 'tank')).toHaveLength(4)
})

test('竖向同理：A 跑到 B 下面时从 A 下方出去、绕开两台、从 B 上方进', () => {
  const A = { x: 300, y: 700, w: 160, h: 100 }, B = { x: 200, y: 200, w: 160, h: 100 }
  const pts = routePts(A, B, 'v', 'compressor', 'tank')
  expect(ortho(pts)).toBe(true); expect(pts[0]).toEqual([A.x, A.y + A.h / 2]); expect(pts[1][1]).toBeGreaterThan(A.y + A.h / 2)
  expect(crosses(A, pts)).toBe(false); expect(crosses(B, pts, [pts.length - 2])).toBe(false); expect(pts.at(-2)[1]).toBeLessThan(B.y - B.h / 2)
})

test('A 在 B 右下方、上下有空当：横道走空当正中（不绕到外面）', () => {
  const pts = routePts({ x: 600, y: 500, w: 100, h: 100 }, { x: 200, y: 100, w: 100, h: 100 }, 'h', 'compressor', 'tank')
  expect(pts[2][1]).toBe(300)   // B 下沿 150、A 上沿 450 的正中
})

test('横道避开别的设备（编辑器里未摆放框里的设备）：离未摆放框至少 40，不从框里穿', () => {
  const A = { x: 850, y: 445, w: 150, h: 170 }, B = { x: 251, y: 360, w: 130, h: 300 }, parked = { x: 300, y: 650, w: 150, h: 170 }
  const free = routePts(A, B, 'h', 'compressor', 'tank'), pts = routePts(A, B, 'h', 'compressor', 'tank', [A, B, parked])
  expect(free[2][1]).toBe(550)   // 不给障碍时走两台下面 y = 550，正好穿过未摆放框
  // 未摆放框（Canvas.vue tray）：左右比占位多 16、下多 10；上沿是卡片本体上沿 − 30，在占位里面，这里按占位上沿算（更严）
  const lane = pts[2][1], frame = [parked.y - parked.h / 2, parked.y + parked.h / 2 + 10]
  expect(Math.min(Math.abs(lane - frame[0]), Math.abs(lane - frame[1]))).toBeGreaterThanOrEqual(40); expect(lane < frame[0] || lane > frame[1]).toBe(true)
  expect(crosses(parked, pts)).toBe(false); expect(ortho(pts)).toBe(true)
  // 障碍不在横道的横向范围里就不管
  expect(routePts(A, B, 'h', 'compressor', 'tank', [{ x: 2000, y: 550, w: 100, h: 100 }])).toEqual(free)
})

test('竖向：小图标（手机一行压成的处理设备）不走绕行，照旧从右侧出', () => {
  const pts = routePts({ x: 100, y: 500, w: 80, h: 60, mini: true }, { x: 200, y: 100, w: 80, h: 60 }, 'v', 'filter', 'tank')
  expect(pts[0]).toEqual([116, 500]); expect(pts[1]).toEqual([126, 500])
})

test('上下的空当正中有别的设备：横道不走空当，推到外面', () => {
  const A = { x: 600, y: 500, w: 100, h: 100 }, B = { x: 200, y: 100, w: 100, h: 100 }, mid = { x: 400, y: 300, w: 120, h: 80 }
  expect(routePts(A, B, 'h', 'compressor', 'tank')[2][1]).toBe(300)   // 没障碍：空当正中
  const pts = routePts(A, B, 'h', 'compressor', 'tank', [mid])
  expect(pts[2][1]).not.toBe(300); expect(crosses(mid, pts)).toBe(false)
})

test('竖向绕行也避开别的设备（障碍换轴后一起传进去）', () => {
  const A = { x: 300, y: 700, w: 160, h: 100 }, B = { x: 200, y: 200, w: 160, h: 100 }
  const free = routePts(A, B, 'v', 'compressor', 'tank'), lane = free[2][0], block = { x: lane, y: 450, w: 100, h: 100 }
  const pts = routePts(A, B, 'v', 'compressor', 'tank', [block])
  expect(pts[2][0]).not.toBe(lane); expect(crosses(block, pts)).toBe(false)
})
