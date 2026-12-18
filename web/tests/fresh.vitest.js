// 数据新鲜度：文案和阈值边界、服务器时钟差、共用的钟（隐藏 / 没人用就停）、角标组件和看板接入点
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { agoText, freshState, patrolTier, noteServerDate, serverNow, resetServerClock } from '../src/lib/fresh.js'
import { ago } from '../src/admin/ledger.js'
import Fresh from '../src/components/kd/Fresh.vue'

const T = Date.parse('2026-12-18T02:00:00Z')
let hidden = false, app = null
const setHidden = (v) => { hidden = v; document.dispatchEvent(new Event('visibilitychange')) }
const hdr = (ms, extra = {}) => new Headers({ date: new Date(ms).toUTCString(), ...extra })
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
  vi.setSystemTime(T); resetServerClock(); hidden = false
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
})
afterEach(() => { app?.unmount(); app = null; vi.useRealTimers(); vi.restoreAllMocks() })

describe('文案和阈值', () => {
  it('换单位的边界', () => {
    expect([0, 59, 60, 3599, 3600, 86399, 86400].map(agoText)).toEqual(['0 秒前', '59 秒前', '1 分钟前', '59 分钟前', '1 小时前', '23 小时前', '1 天前'])
    expect(agoText(-5)).toBe('0 秒前')
  })
  it('到阈值还正常，超过才变', () => {
    expect([15, 16, 60, 61].map((s) => freshState(s, 'live'))).toEqual(['ok', 'late', 'late', 'dead'])
    expect([180, 181, 600, 601].map((s) => freshState(s, 'diag'))).toEqual(['ok', 'late', 'late', 'dead'])
    expect([30, 31, 120, 121].map((s) => freshState(s, 'poll'))).toEqual(['ok', 'late', 'late', 'dead'])
    expect([5400, 5401, 10800, 10801].map((s) => freshState(s, 'patrol'))).toEqual(['ok', 'late', 'late', 'dead'])
    expect([300, 301, 1e6].map((s) => freshState(s, 'loaded'))).toEqual(['ok', 'late', 'late'])   // 不自动刷新的块不变红
  })
  it('巡检间隔长的站按倍数放宽', () => {
    expect(patrolTier(4)).toEqual([21600, 43200])
    expect(patrolTier(undefined)).toEqual([5400, 10800])
  })
})

describe('服务器时钟', () => {
  it('手机慢了 2 分钟：年龄仍按服务器时间算', () => {
    noteServerDate(hdr(T + 120e3), T, T)
    expect(Math.abs(serverNow() - (T + 120e3))).toBeLessThan(1000)
    expect(ago(T + 117e3)).toMatch(/^[34] 秒前$/)
  })
  it('页面开着时本机时钟被校正：下一次响应就跟上，不用等 10 分钟', () => {
    noteServerDate(hdr(T + 300e3), T - 20, T)                       // 本机慢 5 分钟
    vi.setSystemTime(T + 330e3)                                     // 30 秒后系统校时
    noteServerDate(hdr(T + 330e3), T + 330e3 - 40, T + 330e3)
    expect(serverNow()).toBe(T + 330e3)
  })
  it('没有 Date 头、走了缓存、来回太久：不改；差不到 2 秒当没差', () => {
    noteServerDate(new Headers(), T, T); expect(serverNow()).toBe(T)          // 从没有过 Date 头 → 没差
    noteServerDate(hdr(T - 600e3, { age: '600' }), T, T); expect(serverNow()).toBe(T)
    noteServerDate(hdr(T + 60e3), T - 2001, T); expect(serverNow()).toBe(T)
    noteServerDate(hdr(T + 1000), T, T); expect(serverNow()).toBe(T)
  })
  it('慢响应不改掉快响应算出来的差；过了 10 分钟才认', () => {
    noteServerDate(hdr(T + 120e3), T - 50, T)
    const good = serverNow()
    noteServerDate(hdr(T + 122e3), T - 1900, T); expect(serverNow()).toBe(good)
    vi.setSystemTime(T + 600e3)
    noteServerDate(hdr(T + 721e3), T + 599e3, T + 600e3); expect(serverNow() - (T + 600e3)).toBe(122e3)
  })
  it.each([['看板', async () => (await import('../src/api/client.js')).getStations()], ['管理平台', async () => (await import('../src/admin/api.js')).api.stations()]])('%s接口的响应会校时', async (_n, call) => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"stations":[]}', { headers: { 'content-type': 'application/json', date: new Date(T + 300e3).toUTCString() } })))
    await call()
    expect(serverNow() - T).toBeGreaterThan(299e3)
    vi.unstubAllGlobals()
  })
})

describe('角标', () => {
  const badge = () => app.get('[data-testid="fresh"]')
  it('数据一直不来：灰 → 黄 → 红，红的写明没更新', async () => {
    app = mount(Fresh, { props: { at: new Date(T - 3000).toISOString() } })
    await nextTick()
    expect([badge().text(), badge().attributes('data-state')]).toEqual(['3 秒前', 'ok'])
    vi.advanceTimersByTime(17e3); await nextTick()
    expect([badge().text(), badge().attributes('data-state')]).toEqual(['20 秒前', 'late'])
    expect(badge().attributes('title')).toContain('可能卡住了')
    vi.advanceTimersByTime(50e3); await nextTick()
    expect([badge().text(), badge().attributes('data-state')]).toEqual(['1 分钟前 · 没更新', 'dead'])
  })
  it('没有时间：平时给空文案；missing 时当没更新', () => {
    app = mount(Fresh)
    expect([badge().text(), badge().attributes('data-state')]).toEqual(['—', 'ok'])
    app.unmount()
    app = mount(Fresh, { props: { missing: true, empty: '超过 1 小时没更新' } })
    expect([badge().text(), badge().attributes('data-state')]).toEqual(['超过 1 小时没更新', 'dead'])
  })
  it('给了 state 就不自己算', () => {
    app = mount(Fresh, { props: { at: T - 3600e3, state: 'ok' } })
    expect(badge().attributes('data-state')).toBe('ok')
    app.unmount(); app = mount(Fresh, { props: { at: T - 1000, state: 'late' } })
    expect([badge().attributes('data-state'), badge().attributes('title')]).toEqual(['late', '更新于 2026-12-18 09:59:59'])   // 不说「可能卡住」
  })
  it('能点的是按钮，正在取时不能点', async () => {
    app = mount(Fresh, { props: { at: T, tier: 'loaded', refreshable: true } })
    await badge().trigger('click')
    expect(app.emitted('refresh')).toHaveLength(1)
    await app.setProps({ busy: true })
    expect(badge().attributes('aria-disabled')).toBe('true')
    expect(badge().element.disabled).toBe(false)   // 真禁用会丢焦点（jsdom 不模拟，只能查属性）
    await badge().trigger('click')
    expect(app.emitted('refresh')).toHaveLength(1)
  })
  it('页面隐藏停钟，回来立刻补上；卸载后不再走', async () => {
    const clear = vi.spyOn(globalThis, 'clearInterval')
    app = mount(Fresh, { props: { at: T } })
    await nextTick()
    setHidden(true)
    expect(clear).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(30e3); await nextTick()
    expect(badge().text()).toBe('0 秒前')
    setHidden(false); await nextTick()
    expect(badge().text()).toBe('30 秒前')
    app.unmount(); app = null
    expect(vi.getTimerCount()).toBe(0)
  })
})
