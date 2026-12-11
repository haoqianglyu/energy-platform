// P2-08b 型号详情「默认告警」按后端白名单（newco/cfgcheck.py ALARM）的字段名显示：
// 恢复列 = 「滞回 {hysteresis}」，级别 = level 按告警中心的中文级别（critical / warning / info），触发列的「持续」读 duration_s、没有就不显示。
// 旧字段 clear / clear_after_s / min_duration_s / severity 不再读（网关白名单不认，带了会被拒）。
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, model: (...a) => api.model(...a), twinTemplates: async () => [] } }
})
import { me } from '../src/admin/me.js'
import ModelDetail from '../src/admin/views/ModelDetail.vue'

const MODEL = { id: 3, category_code: 'power_meter', category_name: '电表', brand_id: 1, brand_name: '正泰', model_no: 'M-1', name: '电表', rated: {},
  status: 'active', verify: 'manual', twin_template: null, note: '', latest_version: 1, profile_count: 1, variant_count: 1 }
const POINTS = [{ key: 'pf_total', addr: 0, type: 'uint16', unit: '' }, { key: 'freq', addr: 1, type: 'uint16', unit: 'Hz' }, { key: 'p_total', addr: 2, type: 'uint16', unit: 'kW' }]
function detail(alarms) {
  const prof = { id: 11, model_id: 3, variant_id: 7, version: 1, transport: 'modbus', status: 'published', note: '', content_hash: 'x', created_at: '2026-12-01T00:00:00Z', published_at: '2026-12-01T00:00:00Z',
    content: { polls: [{ fc: 3, start: 0, count: 3 }], points: POINTS, alarms } }
  return { model: { ...MODEL }, variants: [{ id: 7, model_id: 3, code: 'default', name: '默认', note: '', status: 'active', profiles: [prof] }], profiles: [prof] }
}
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
let w
async function show(alarms) {
  api.model = vi.fn(async () => detail(alarms))
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/models/3'); await router.isReady()
  w = mount(ModelDetail, { attachTo: document.body, global: { plugins: [router] } })
  await settle()
  return [...document.querySelectorAll('[data-testid=alarms] tbody tr')]
}
const txt = (row, id) => row.querySelector(`[data-testid=${id}]`)?.textContent.replace(/\s+/g, ' ').trim() ?? null
let anim
beforeEach(() => { anim = Element.prototype.animate; Element.prototype.animate = undefined; me.value = fixtureMe('platform_admin') })
afterEach(() => { Element.prototype.animate = anim; w?.unmount(); w = null; me.value = null; document.body.innerHTML = '' })

test('字段齐全：滞回、持续、中文级别（同告警中心的配色）', async () => {
  const [a, b, c] = await show([
    { code: 'pf_low', key: 'pf_total', op: '<', threshold: 0.85, hysteresis: 0.03, duration_s: 900, level: 'info', bounds: [0.7, 0.95] },
    { code: 'freq_abnormal', key: 'freq', op: '>', threshold: 50.5, hysteresis: 0.3, duration_s: 60, level: 'warning' },
    { code: 'overload', key: 'p_total', op: '>', threshold: 450, hysteresis: 0, duration_s: 0, level: 'critical' }])
  expect(txt(a, 'al-clear')).toBe('滞回 0.03')
  expect(txt(a, 'al-duration')).toBe('持续 15 分钟')
  expect(txt(a, 'al-level')).toBe('提示')
  expect(a.querySelector('[data-testid=al-level] .ac-badge').dataset.ac).toBe('info')
  expect(txt(b, 'al-duration')).toBe('持续 1 分钟')
  expect(txt(b, 'al-level')).toBe('警告')
  expect(b.querySelector('[data-testid=al-level] .ac-badge').dataset.ac).toBe('warning')
  // 0 也是有值：滞回 0、持续 0 秒照样显示
  expect(txt(c, 'al-clear')).toBe('滞回 0')
  expect(txt(c, 'al-duration')).toBe('持续 0 秒')
  expect(txt(c, 'al-level')).toBe('严重')
  expect(c.querySelector('[data-testid=al-level] .ac-badge').dataset.ac).toBe('destructive')
})

test('没有 hysteresis / duration_s / level（或 level 是空串）：恢复、级别显示「—」，不出「持续」行', async () => {
  const [a, b] = await show([{ code: 'i_high', key: 'p_total', op: '>', threshold: 80 }, { code: 'i_low', key: 'p_total', op: '<', threshold: 1, level: '' }])
  expect(txt(a, 'al-clear')).toBe('—')
  expect(txt(a, 'al-duration')).toBeNull()
  expect(a.textContent).not.toContain('持续')
  expect(txt(a, 'al-level')).toBe('—')
  expect(a.querySelector('[data-testid=al-level] .ac-badge')).toBeNull()
  expect(txt(b, 'al-level')).toBe('—')
})

test('旧字段名（clear / clear_after_s / min_duration_s / severity）不再读；不认识的 level 原样显示、灰色', async () => {
  const [a] = await show([{ code: 'x', key: 'freq', op: '>', threshold: 51, clear: 50.2, clear_after_s: 120, min_duration_s: 60, severity: 'critical', level: 'major' }])
  expect(txt(a, 'al-clear')).toBe('—')
  expect(a.textContent).not.toContain('回到')
  expect(a.textContent).not.toContain('持续')
  expect(txt(a, 'al-level')).toBe('major')
  expect(a.querySelector('[data-testid=al-level] .ac-badge').dataset.ac).toBe('none')
})
