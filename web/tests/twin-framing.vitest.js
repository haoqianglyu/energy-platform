// 全景换方向的门槛（twin/framing.js）：换了方向镜头要近 10% 以上才换；恰好 10% 不换；算不出距离（NaN / 无穷）不换
import { test, expect } from 'vitest'
import { shouldSwitch, SWITCH_GAIN } from '../src/twin/framing.js'

test('门槛 0.9：小于才换，等于不换', () => {
  expect(SWITCH_GAIN).toBe(0.9)
  expect(shouldSwitch(10, 8.99)).toBe(true)
  expect(shouldSwitch(10, 9)).toBe(false)          // 恰好近 10%：不换
  expect(shouldSwitch(10, 9.01)).toBe(false)
  expect(shouldSwitch(10, 10)).toBe(false); expect(shouldSwitch(10, 12)).toBe(false)
})
test('算不出距离不换', () => {
  for (const [a, b] of [[NaN, 5], [10, NaN], [Infinity, 5], [10, -Infinity]]) expect(shouldSwitch(a, b), `${a} ${b}`).toBe(false)
})
