// 系统状态卡：正常收成一行、有问题自动展开、没装 / 停了 / 读不到各有说法；服务商看不到
import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: { systemStatus: vi.fn() } }))
import { api } from '../src/admin/api.js'
import SystemStatus from '../src/admin/components/SystemStatus.vue'
import { opsText } from '../src/admin/ops.js'

const OK = [{ id: 'disk', level: 'ok', used_pct: 41, inode_pct: 6 }, { id: 'memory', level: 'ok', available_pct: 38 }, { id: 'db', level: 'ok', up: 1, connections: 11, max_connections: 30, size_mb: 5320 },
  { id: 'ingest', level: 'ok', gateways: 6, silent: 1, last_min: 0 }, { id: 'backup', level: 'ok', hours: 7, failed: 0 }, { id: 'containers', level: 'ok', running: 14, restarts_15m: 0, down: [], restarted: [] }]
let w = null
const show = async (d) => { api.systemStatus.mockReset(); d instanceof Error ? api.systemStatus.mockRejectedValue(d) : api.systemStatus.mockResolvedValue(d); w = mount(SystemStatus, { attachTo: document.body }); await flushPromises() }
const t = (id) => w.find(`[data-testid="${id}"]`)
afterEach(() => { w?.unmount(); w = null })

describe('系统状态', () => {
  it('都正常：一行，点开看六项，再点收起', async () => {
    await show({ state: 'ok', age_s: 130, checks: OK })
    expect(t('ops-head').text()).toBe('都正常'); expect(t('ops-toggle').text()).toContain('2 分钟前查的'); expect(t('ops-items').exists()).toBe(false)
    await t('ops-toggle').trigger('click'); expect(t('ops-items').findAll('dt').length).toBe(6)
    expect(t('ops-db').text()).toContain('5.2 GB'); expect(t('ops-ingest').text()).toContain('6 台在用网关，1 台 10 分钟没数据')
    await t('ops-toggle').trigger('click'); expect(t('ops-items').exists()).toBe(false)
  })
  it('有问题自动展开，说清是哪一项', async () => {
    await show({ state: 'crit', age_s: 10, checks: OK.map((c) => (c.id === 'containers' ? { ...c, level: 'crit', down: ['ingest'], restarted: ['ingest'] } : c.id === 'disk' ? { ...c, level: 'warn', used_pct: 83 } : c)) })
    expect(t('ops-head').text()).toBe('服务有问题，磁盘要看一下'); expect(t('ops-containers').text()).toContain('数据入库 没在跑好'); expect(t('ops-disk').text()).toContain('要看一下')
  })
  it('自检停了、没装、读不到', async () => {
    await show({ state: 'stale', age_s: 7200, checks: OK }); expect(t('ops-head').text()).toBe('自检停了，最后一次是 2 小时前'); expect(t('ops-items').exists()).toBe(true); w.unmount()
    await show({ state: 'absent', checks: [] }); expect(t('ops-head').text()).toBe('还没有自检结果'); expect(t('ops-toggle').element.tagName).toBe('DIV'); w.unmount()
    await show(new Error('x')); expect(t('ops-err').text()).toContain('系统状态没读到')
  })
  it('各项的说法', () => {
    expect(opsText({ id: 'db', level: 'crit', up: 0 }).value).toBe('连不上')
    expect(opsText({ id: 'ingest', level: 'crit', gateways: 6, silent: 6, last_min: 25 })).toEqual({ value: '全部断了', note: '最近一条是 25 分钟前' })
    expect(opsText({ id: 'ingest', level: 'crit', gateways: 5, silent: 3, real: 3, real_silent: 3, real_stuck: 2, last_min: 0 })).toEqual({ value: '真网关全断了', note: '模拟站还有数据' })
    expect(opsText({ id: 'memory', level: 'warn', available_pct: 40, swap_pct: 85 })).toEqual({ value: '可用 40%', note: '交换分区已用 85%' })
    expect(opsText({ id: 'ingest', level: 'ok', gateways: 0, silent: 0, last_min: -1 }).value).toBe('没有在用网关')
    expect(opsText({ id: 'backup', level: 'warn', failed: 0 }).value).toBe('没有成功记录')
    expect(opsText({ id: 'backup', level: 'crit', hours: 51, failed: 1 })).toEqual({ value: '2 天前', note: '最近一次失败了' })
    expect(opsText({ id: 'disk', level: 'unknown' })).toEqual({ value: '—', note: '这次没查出来' })
  })
})
