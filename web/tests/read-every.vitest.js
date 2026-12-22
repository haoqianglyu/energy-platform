// 测点多久读一次由点表的轮询块定；断数判断周期填得比它小时提示（后端同一口径：newco/siteconf.py point_intervals）
import { describe, it, expect } from 'vitest'
import { readEvery, tooFast } from '../src/admin/devcfg.js'

const c = { polls: [{ start: 0, count: 4, interval_s: 5 }, { start: '0x64', count: 1, interval_s: 60 }, { start: 200, count: 2 }] }
const p = (addr, type) => ({ addr, type })
describe('读取周期', () => {
  it('按所在轮询块；没写 = 1 秒；不在块里、推送型按上报周期', () => {
    expect([p(0), p('0x02', 'float32'), p(100, 'uint16'), p(200), p(3, 'float32'), p(300)].map((x) => readEvery(c, x))).toEqual([5, 5, 60, 1, null, null])
    expect(readEvery({ transport: 'lorawan', interval_s: 5 }, {})).toBe(null)
    expect(readEvery({ transport: 'lorawan', report_interval_s: 120 }, {})).toBe(120)
    expect(readEvery({ transport: 'miot', interval_s: 10 }, {})).toBe(10)
    expect(readEvery(null, p(0))).toBe(null)
    expect(readEvery({ polls: [{ start: 0, count: 10, interval_s: 60 }, { start: 0, count: 2, interval_s: 5 }] }, p(0))).toBe(5)
  })
  it('填得比读取快才提示', () => {
    expect([1, '4', 5, 300, '', null].map((v) => tooFast(c, p(0), v))).toEqual([true, true, false, false, false, false])
    expect(tooFast({ transport: 'lorawan' }, {}, 1)).toBe(false)
  })
})
