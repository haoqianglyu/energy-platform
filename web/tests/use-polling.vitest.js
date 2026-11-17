import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { createPoller, backoffDelay } from '../src/lib/usePolling.js'

let hidden = false
const setHidden = (v) => { hidden = v; document.dispatchEvent(new Event('visibilitychange')) }

beforeEach(() => {
  vi.useFakeTimers()
  hidden = false
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
})
afterEach(() => { vi.useRealTimers() })

describe('usePolling', () => {
  it('按间隔轮询，start 时立即一次', async () => {
    const fn = vi.fn()
    const p = createPoller(fn, { interval: 5000 })
    p.start()
    await vi.advanceTimersByTimeAsync(0)
    expect(fn).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(15000)
    expect(fn).toHaveBeenCalledTimes(4)
    p.stop()
    await vi.advanceTimersByTimeAsync(20000)
    expect(fn).toHaveBeenCalledTimes(4)
  })

  it('页面隐藏全停，回前台立即刷新一次', async () => {
    const fn = vi.fn()
    const p = createPoller(fn, { interval: 2000 })
    p.start()
    await vi.advanceTimersByTimeAsync(0)
    setHidden(true)
    await vi.advanceTimersByTimeAsync(60000)
    expect(fn).toHaveBeenCalledTimes(1)
    setHidden(false)
    await vi.advanceTimersByTimeAsync(0)
    expect(fn).toHaveBeenCalledTimes(2)   // 立即，不等 2 s
    await vi.advanceTimersByTimeAsync(2000)
    expect(fn).toHaveBeenCalledTimes(3)
    p.stop()
  })

  it('出错退避 2→4→8…30 s，成功后复位', async () => {
    let fail = true
    const fn = vi.fn(() => { if (fail) throw new Error('x') })
    const p = createPoller(fn, { interval: 1000, onError() {} })
    p.start()
    await vi.advanceTimersByTimeAsync(0)
    const gaps = []
    for (let i = 0; i < 6; i++) {
      const n = fn.mock.calls.length
      let t = 0
      while (fn.mock.calls.length === n) { await vi.advanceTimersByTimeAsync(500); t += 500 }
      gaps.push(t)
    }
    expect(gaps).toEqual([2000, 4000, 8000, 16000, 30000, 30000])
    fail = false
    await vi.advanceTimersByTimeAsync(30000)   // 这一次成功
    expect(p.failures()).toBe(0)
    const n = fn.mock.calls.length
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn.mock.calls.length).toBe(n + 1)   // 回到正常间隔
    p.stop()
  })

  it('退避不短于正常间隔', () => {
    expect(backoffDelay(0, 10000)).toBe(10000)
    expect(backoffDelay(1, 10000)).toBe(10000)
    expect(backoffDelay(3, 10000)).toBe(10000)
    expect(backoffDelay(4, 10000)).toBe(16000)
    expect(backoffDelay(9, 10000)).toBe(30000)
  })

  it('不叠发：上一次未返回不发下一次，refresh 等它回来再补一次', async () => {
    let resolve
    let active = 0, maxActive = 0
    const fn = vi.fn(() => { active++; maxActive = Math.max(maxActive, active); return new Promise((r) => { resolve = () => { active--; r() } }) })
    const p = createPoller(fn, { interval: 1000 })
    p.start()
    await vi.advanceTimersByTimeAsync(10000)   // 请求一直没回来
    expect(fn).toHaveBeenCalledTimes(1)
    p.refresh(); p.refresh()
    expect(fn).toHaveBeenCalledTimes(1)
    resolve()
    await vi.advanceTimersByTimeAsync(0)
    expect(fn).toHaveBeenCalledTimes(2)       // 补一次（多次 refresh 合并）
    expect(maxActive).toBe(1)
    resolve()
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(3)
    p.stop()
  })
})

describe('usePolling 生命周期', () => {
  beforeEach(() => { vi.useFakeTimers(); hidden = false })
  afterEach(() => { vi.useRealTimers() })
  it('请求进行中 stop：返回后不再排下一次', async () => {
    let resolve
    const fn = vi.fn(() => new Promise((r) => { resolve = r }))
    const p = createPoller(fn, { interval: 1000 })
    p.start()
    await vi.advanceTimersByTimeAsync(0)
    p.stop()
    resolve()
    await vi.advanceTimersByTimeAsync(10000)
    expect(fn).toHaveBeenCalledTimes(1)
  })
  it('请求进行中隐藏再回前台：只补一次，不叠发', async () => {
    let resolve, active = 0, maxActive = 0
    const fn = vi.fn(() => { active++; maxActive = Math.max(maxActive, active); return new Promise((r) => { resolve = () => { active--; r() } }) })
    const p = createPoller(fn, { interval: 1000 })
    p.start()
    await vi.advanceTimersByTimeAsync(0)
    setHidden(true); setHidden(false)
    resolve()
    await vi.advanceTimersByTimeAsync(0)
    expect(fn).toHaveBeenCalledTimes(2)
    expect(maxActive).toBe(1)
    p.stop()
  })
})
