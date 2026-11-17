// 网关抽屉拒收记录（二期第 9 段）：真 useServerList（游标）+ 真 ListPager，只 mock 接口。
import { describe, test, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const api = vi.hoisted(() => ({ gatewayRejects: null }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, gatewayRejects: (...a) => api.gatewayRejects(...a) } }
})
import GatewayRejects from '../src/admin/components/drawer/GatewayRejects.vue'

const ROWS = Array.from({ length: 25 }, (_, i) => ({ id: 100 - i, device_code: `dev-${i}`, point_key: i % 2 ? `k${i}` : '',
  reason: i % 2 ? 'point_unknown' : 'device_unregistered', reason_name: i % 2 ? '点表里没有这个测点' : '设备未在设备库登记',
  count: 1000 + i, first_at: '2026-11-16T01:00:00Z', last_at: '2026-11-16T02:00:00Z' }))

describe('GatewayRejects', () => {
  test('游标分页：第一页 20 条，带 sort / page_size，加载更多传 next_cursor', async () => {
    const calls = []
    api.gatewayRejects = async (gid, p) => {
      calls.push([gid, { ...p }])
      const from = p.cursor ? Number(p.cursor) : 0
      return { items: ROWS.slice(from, from + 20), page_size: 20, next_cursor: from + 20 < ROWS.length ? String(from + 20) : null, enforce: true }
    }
    const w = mount(GatewayRejects, { props: { gatewayId: 'gw-lab-01', now: Date.parse('2026-11-16T03:00:00Z') } })
    await flushPromises()
    expect(calls[0][0]).toBe('gw-lab-01')
    expect(calls[0][1].sort).toBe('-last_at')
    expect(calls[0][1].cursor).toBeFalsy()
    expect(w.findAll('[data-testid="gw-reject-row"]').length).toBe(20)
    expect(w.find('[data-testid="gw-rejects-off"]').exists()).toBe(false)
    expect(w.text()).toContain('dev-1 · k1')          // 测点类给 key
    expect(w.text()).not.toContain('dev-0 ·')         // 设备类按设备合并
    const more = w.findAll('button').find((b) => b.attributes('aria-label') === '下一页')
    expect(more).toBeTruthy()
    await more.trigger('click'); await flushPromises()
    expect(calls.at(-1)[1].cursor).toBe('20')
  })

  test('开关关提示、空态', async () => {
    api.gatewayRejects = async () => ({ items: [], page_size: 20, next_cursor: null, enforce: false })
    const w = mount(GatewayRejects, { props: { gatewayId: 'gw-x' } })
    await flushPromises()
    expect(w.find('[data-testid="gw-rejects-off"]').exists()).toBe(true)
    expect(w.find('[data-testid="gw-rejects-empty"]').exists()).toBe(true)
  })
})
