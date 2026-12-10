// 日报页（Report.vue）的文案口径（#109）：告警回顾「累计持续」写人话、一次性事件写「一次性事件」；依据写后端给的 text；
// 节省可忽略只写「可忽略（年省不足 10 元）」；跨日行时间列按报告日、标题不重复「仍在持续」，一次性事件不显示「进行中」。
// 只 mock 接口；时间线用 tests/fixtures/timeline_carried_over.json（后端测试钉住同一份）。数据是编的。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const FX = JSON.parse(readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../../tests/fixtures/timeline_carried_over.json'), 'utf8'))
const REPORT = {
  date: '2026-12-09', status: 'ok', range: '12-09 00:00–24:00', summary: '结论。', kpis: [], timeline: FX.rows,
  alarm_review: [
    { rule: '网关来源 IP 变化', rule_id: 'gateway_new_ip', title: '网关来源 IP 变化', count: 1, severity: '警告', total_duration_s: 0,
      duration_text: '一次性事件', first: '2026-12-09T06:00:00+08:00' },
    { rule: '网关离线', rule_id: 'gateway_offline', title: '网关离线', count: 1, severity: '严重', total_duration_s: 86400,
      duration_text: '约 1 天', first: '2026-12-03T05:48:03+08:00' },
  ],
  findings: [{ key: 'stop_pressure_high', level: '待改进', title: '停机压力可下调', cause: 'c', suggestion: 's', checks: { verified: true },
    evidence: [{ fact: 'F14', label: '告警持续 · 网关离线', value: 86400, unit: 's', text: '约 1 天', path: 'items[x].duration_s' }],
    saving: { kwh_per_year: [0.1, 0.1], cny_per_year: [0.0, 0.1], method: 'm', negligible: true, negligible_text: '可忽略（年省不足 10 元）' } }],
  basis: [],
}
vi.mock('../src/api/client.js', async (orig) => {
  const m = await orig()
  return { ...m, getAiLatest: async () => ({ enabled: true }), getAiDaily: async () => ({ date: '2026-12-09', report: REPORT, index: [] }),
    getAiReports: async () => ({ items: [], next_cursor: null }), getHistory: async () => ({}), getRuns: async () => ({}),
    getStations: async () => ({ stations: [{ id: 7, name: '一号站' }], default_station_id: 7 }) }
})
import { stationId, stations } from '../src/store.js'
import Report from '../src/views/Report.vue'

const mounted = []
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
let anim
// happy-dom 的 Animation.cancel 会抛未处理的 AbortError（同 alarm-actions.vitest.js）：让 motion 走 JS 动画
beforeEach(() => { anim = Element.prototype.animate; Element.prototype.animate = undefined })
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = ''; Element.prototype.animate = anim })

describe('日报页文案（Report）', () => {
  test('告警回顾、依据、节省、当天经过', async () => {
    window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
    stations.value = { stations: [{ id: 7, name: '一号站' }], default_station_id: 7 }
    stationId.value = 7
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/report', component: Report }] })
    router.push('/report?date=2026-12-09'); await router.isReady()
    const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
    mounted.push(w)
    await settle()
    const text = w.text()
    // 告警回顾
    const rows = w.findAll('tr').map((r) => r.text())
    expect(rows.find((r) => r.includes('网关来源 IP 变化'))).toContain('一次性事件')
    expect(rows.find((r) => r.startsWith('网关离线'))).toContain('约 1 天')
    expect(text).not.toContain('1440 min')
    expect(text).not.toContain('86400')
    // 依据、节省
    expect(text).toContain('约 1 天')
    expect(text).toContain('可忽略（年省不足 10 元）')
    expect(text).not.toContain('0.1–0.1')
    // 当天经过：时间列
    const ev = w.findAll('.tl-ev').map((e) => e.text().replace(/\s+/g, ' '))
    const row = (s) => ev.find((e) => e.includes(s))
    expect(row('测点无数据')).toMatch(/^00:00 –01:30/)
    expect(row('LoRa 离线')).toMatch(/^00:00 –次日 03:00/)
    expect(row('网关 gw-1 离线')).toMatch(/^00:00 –进行中/)
    expect(row('网关 gw-1 离线')).not.toContain('仍在持续')
    expect(row('网关来源 IP 变化')).toContain('一次性事件')
    expect(row('网关来源 IP 变化')).not.toContain('进行中')
  })
})
