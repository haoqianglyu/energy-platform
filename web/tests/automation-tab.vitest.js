// 自动化 A 期 R6a：项目详情「自动化」页签——显隐（开关、角色）、列表和分状态、停用 / 启用、没在判断的提示、报错。真组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0, counts: {} })) }) }))
import { me } from '../src/admin/me.js'
import { ApiError } from '../src/admin/api.js'
import ProjectDetail from '../src/admin/views/ProjectDetail.vue'
import AutomationTab from '../src/admin/components/automation/AutomationTab.vue'
import Logs from '../src/admin/views/Logs.vue'
import { canSeeAutomation, when, rowNote, ruleErr } from '../src/admin/automation.js'
import { mockAdmin } from '../src/api/mock.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const click = async (el) => { el.click(); await settle() }
const type = async (s, v) => { const e = $(s); e.value = v; e.dispatchEvent(new Event('input')); await settle() }
const as = (role, { flag = true, access } = {}) => {
  const m = fixtureMe(role)
  m.caps.automation = { access: access || (['platform_admin', 'agent_admin'].includes(role) ? 'rw' : 'ro'), scope: 'x' }
  if (!flag) delete m.caps.automation
  me.value = { ...m, features: flag ? { automation: true } : {} }
}
const R = (id, status, o = {}) => ({ id, name: `规则${id}`, status, severity: 'critical', sentence: `第 ${id} 句`, seq: 1, has_draft: false, fired_7d: 0, last_fired_at: null,
  disabled_reason: null, disabled_by: null, disabled_at: null, ...o })
let rows, extra
const page = (q = {}) => { const hit = rows.filter((r) => !q.status || r.status === q.status)
  return { items: hit, page: 1, page_size: 20, total: hit.length, can_edit: true, judging: true, judged_at: '2026-12-16T02:00:00Z',
    counts: Object.fromEntries(['draft', 'enabled', 'disabled'].map((k) => [k, rows.filter((r) => r.status === k).length])), ...extra } }
const mounted = []
const tab = async () => { const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  const w = mount(AutomationTab, { props: { project: { id: 9 } }, global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle(); return w }
async function route(path, comp, pattern) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: pattern, component: comp }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  mounted.push(mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })); await settle()
}
const P9 = { id: 9, code: 'st-9', name: '项目 9', tenant: { id: 1, name: '客户' }, agent: { id: 2, name: '服务商' }, status: 'online', stage: null, created_at: '2026-11-01T00:00:00+08:00' }
let anim
beforeEach(() => {
  for (const k of Object.keys(api)) delete api[k]
  Object.values(toast).forEach((f) => f.mockReset()); anim = Element.prototype.animate; Element.prototype.animate = undefined
  rows = [R(1, 'enabled', { has_draft: true, fired_7d: 2, last_fired_at: '2026-12-12T00:05:00Z' }), R(2, 'enabled'), R(3, 'draft', { severity: null, sentence: null, has_draft: true }),
    R(4, 'disabled', { disabled_by: '陈工', disabled_reason: '周末要加班', disabled_at: '2020-12-12T00:05:00Z', has_draft: true })]
  extra = {}
  Object.assign(api, { stations: async () => [], projectOptions: async () => [], project: async () => P9, rules: vi.fn(async (sid, q) => page(q)), rule: vi.fn(async () => ({ open_alarms: 2 })), disableRule: vi.fn(async () => ({ ended: 2 })), enableRule: vi.fn(async () => ({})) })
  as('agent_admin')
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; Element.prototype.animate = anim })

describe('页签显隐', () => {
  test.each(['platform_admin', 'agent_admin', 'tenant_admin', 'site_manager', 'operator', 'viewer'])('%s：开关开才有', async (role) => {
    as(role); await route('/projects/9', ProjectDetail, '/projects/:id')
    expect($('tab-automation').textContent).toBe('自动化')
    as(role, { flag: false }); await settle()
    expect($('tab-automation')).toBeNull()
    expect(api.rules).not.toHaveBeenCalled()
  })
  test('开关关时地址带 ?tab=automation：回落基本信息，不取规则', async () => {
    as('agent_admin', { flag: false }); await route('/projects/9?tab=automation', ProjectDetail, '/projects/:id')
    expect($('tab-info').getAttribute('data-state')).toBe('active'); expect(api.rules).not.toHaveBeenCalled()
    expect([canSeeAutomation(null), canSeeAutomation({ features: { automation: true }, caps: { automation: { access: 'none' } } })]).toEqual([false, false])
  })
  test('开着：点进去就取这个项目的规则', async () => {
    await route('/projects/9?tab=automation', ProjectDetail, '/projects/:id')
    expect(api.rules.mock.calls[0][0]).toBe(9); expect($('rules-table')).toBeTruthy()
  })
  test('操作日志的类别：开关开时内部多「自动化」，客户侧没有；关时没有', async () => {
    const names = async (role, flag) => { as(role, { flag }); await route('/logs', Logs, '/logs'); const el = $('logs-category'); el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); await settle()
      const out = [...document.body.querySelectorAll('[role=option]')].map((o) => o.textContent.trim()); while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; return out }
    const on = await names('agent_admin', true)
    expect(on).toContain('自动化'); expect(on).toContain('告警')
    expect(await names('agent_admin', false)).not.toContain('自动化')
    expect(await names('viewer', true)).not.toContain('自动化')
  })
})

describe('列表', () => {
  test('每种状态写什么', async () => {
    await tab()
    const text = (id) => $(`rule-row-${id}`).textContent.replace(/\s+/g, ' ')
    expect(text(1)).toMatch(/第 1 句.*严重.*启用中.*有未发布的改动.*2 次.*最近/)
    expect(text(2)).toContain('0 次'); expect(text(2)).not.toContain('未发布')
    expect(text(3)).toMatch(/还没填完.*—.*草稿.*还没发布过.*—/)
    expect(text(4)).toMatch(/已停用.*陈工 2020-12-12 停用：周末要加班.*有未发布的改动/)
    expect($$('rule-disable').length).toBe(2); expect($$('rule-enable').length).toBe(1)
    expect($('rule-card-1').textContent).toContain('近 7 天 2 次')
  })
  test('分状态：带条数，点了按状态取', async () => {
    await tab()
    expect(['all', 'enabled', 'draft', 'disabled'].map((k) => $(`rules-filter-${k}`).textContent.trim())).toEqual(['全部 4', '启用中 2', '草稿 1', '已停用 1'])
    await click($('rules-filter-draft'))
    expect(api.rules.mock.calls.at(-1)[1]).toMatchObject({ status: 'draft', page: 1 })
    expect($('rules-filter-draft').getAttribute('aria-pressed')).toBe('true'); expect($('rule-row-1')).toBeNull(); expect($('rule-row-3')).toBeTruthy()
    rows = rows.filter((r) => r.status !== 'draft'); await click($('rules-filter-all')); await click($('rules-filter-draft'))
    expect($('rules-none').textContent).toContain('没有这种状态的规则')   // 有别的规则，不是「还没有规则」
    expect($('rules-empty')).toBeNull()
  })
  test('只读：没有按钮、没有「草稿」这一格', async () => {
    rows = rows.filter((r) => r.status !== 'draft'); extra = { can_edit: false }; await tab()
    expect(document.body.querySelectorAll('[data-write]').length).toBe(0); expect($('rules-filter-draft')).toBeNull(); expect($('rule-row-1')).toBeTruthy()
  })
  test('一条都没有：说明文字', async () => { rows = []; extra = { judging: false, judged_at: null }; await tab(); expect($('rules-empty').textContent).toContain('还没有规则'); expect($('rules-stopped')).toBeNull() })
  test('没在判断：说从什么时候起；从没判过另一句；没有启用的规则时不提', async () => {
    extra = { judging: false, judged_at: '2020-12-16T06:05:00Z' }; await tab()
    expect($('rules-stopped').textContent).toContain('从2020-12-16 14:05 起，规则没有在判断')
    mounted.pop().unmount(); extra = { judging: false, judged_at: null }; await tab(); expect($('rules-stopped').textContent).toContain('规则还没有开始判断')
    mounted.pop().unmount(); rows = [R(4, 'disabled')]; await tab(); expect($('rules-stopped')).toBeNull()
    mounted.pop().unmount(); rows = [R(1, 'enabled')]; extra = {}; await tab(); expect($('rules-stopped')).toBeNull()
  })
  test('第一次取不到：报错可重试；后来取不到：留着旧的并说明', async () => {
    api.rules.mockRejectedValueOnce(new ApiError(500, 'HTTP 500')); await tab()
    expect($('rules-error').textContent).toContain('加载失败'); await click($('rules-error').querySelector('button')); expect($('rule-row-1')).toBeTruthy()
    api.rules.mockRejectedValueOnce(new TypeError('Failed to fetch')); await click($('rules-filter-enabled'))
    expect($('rules-stale').textContent).toContain('刷新失败'); expect($('rule-row-1')).toBeTruthy()
  })
  test.each(['platform_admin', 'agent_admin', 'tenant_admin', 'site_manager', 'operator', 'viewer'])('%s：有没有按钮只认接口的 can_edit，不看角色', async (role) => {
    for (const can_edit of [true, false]) {
      as(role); extra = { can_edit }; await tab()
      expect([$$('rule-disable').length, $$('rule-enable').length, !!$('rules-filter-draft')]).toEqual(can_edit ? [2, 1, true] : [0, 0, false]); expect($('rule-row-1')).toBeTruthy()
      mounted.pop().unmount(); document.body.innerHTML = ''
    }
  })
  test('超过一页能翻；换状态回第一页', async () => {
    rows = Array.from({ length: 45 }, (_, i) => R(i + 1, i < 25 ? 'enabled' : 'disabled'))
    api.rules.mockImplementation(async (sid, q) => { const p = page(q); return { ...p, page: q.page, items: p.items.slice((q.page - 1) * 20, q.page * 20) } })
    await tab(); expect([!!$('rule-row-20'), $('rule-row-21')]).toEqual([true, null])
    await click([...document.body.querySelectorAll('button')].find((b) => /下一页/.test(b.textContent + b.getAttribute('aria-label') + b.title)))
    expect(api.rules.mock.calls.at(-1)[1]).toMatchObject({ page: 2 }); expect([$('rule-row-20'), !!$('rule-row-21')]).toEqual([null, true])
    await click($('rules-filter-enabled')); expect(api.rules.mock.calls.at(-1)[1]).toMatchObject({ status: 'enabled', page: 1 }); expect($('rule-row-1')).toBeTruthy()
  })
  test('每分钟刷新一次；切走页签就不刷了，在路上的请求也取消', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    try {
      await tab(); expect(api.rules).toHaveBeenCalledTimes(1); extra = { judging: false }
      vi.advanceTimersByTime(59999); await settle(); expect(api.rules).toHaveBeenCalledTimes(1); vi.advanceTimersByTime(1); await settle()
      expect(api.rules).toHaveBeenCalledTimes(2); expect($('rules-stopped').textContent).toContain('已经开着的规则告警也不会自己恢复')
      let done; api.rules.mockImplementationOnce(() => new Promise((r) => { done = r })); vi.advanceTimersByTime(60000); const { signal } = api.rules.mock.calls.at(-1)[2]
      expect(signal.aborted).toBe(false); mounted.pop().unmount(); expect(signal.aborted).toBe(true); done(page()); await settle(); vi.advanceTimersByTime(180000); expect(api.rules).toHaveBeenCalledTimes(3)
    } finally { vi.useRealTimers() }
  })
  test('先发的后到：只认最后一次，条数和「没在判断」也不被旧的盖掉', async () => {
    await tab(); let late; api.rules.mockImplementationOnce(() => new Promise((r) => { late = r }))
    await click($('rules-filter-disabled')); await click($('rules-filter-enabled')); late({ ...page({ status: 'disabled' }), judging: false, counts: { draft: 0, enabled: 9, disabled: 9 } }); await settle()
    expect([!!$('rule-row-1'), $('rule-row-4'), $('rules-stopped'), $('rules-filter-all').textContent.trim()]).toEqual([true, null, null, '全部 4'])
  })
  test('空的时候刷新失败：也要说，不能只写「还没有规则」', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    try { rows = []; await tab(); expect($('rules-stale')).toBeNull(); api.rules.mockRejectedValueOnce(new TypeError('x')); vi.advanceTimersByTime(60000); await settle(); expect($('rules-empty')).toBeTruthy(); expect($('rules-stale').textContent).toContain('网络') } finally { vi.useRealTimers() }
  })
  test('换项目：取新项目的，旧项目晚到的不显示', async () => {
    let late; api.project = async (id) => ({ ...P9, id: Number(id), name: `项目 ${id}` })
    api.rules.mockImplementation((sid) => (sid === 9 ? new Promise((r) => { late = r }) : Promise.resolve({ ...page(), items: [R(77, 'enabled')] })))
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id', component: ProjectDetail }] }); router.push('/projects/9?tab=automation'); await router.isReady()
    mounted.push(mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })); await settle()
    await router.push('/projects/10?tab=automation'); await settle(); expect(api.rules.mock.calls.at(-1)[0]).toBe(10); expect($('rule-row-77')).toBeTruthy()
    late(page()); await settle(); expect([$('rule-row-1'), !!$('rule-row-77')]).toEqual([null, true])
  })
})

describe('停用', () => {
  const openIt = async () => { await tab(); await click($$('rule-disable')[0]) }
  test('说清会结束几条；原因必填；停完刷新', async () => {
    await openIt()
    expect(api.rule).toHaveBeenCalledWith(9, 1); expect($('rule-disable-dialog').textContent).toContain('停用「规则1」？'); expect($('rule-disable-alarms').textContent).toContain('有 2 条正在触发的告警会一起结束')
    expect($('rule-disable-save').disabled).toBe(true)
    await type('rule-disable-reason', '   '); expect($('rule-disable-save').disabled).toBe(true)
    await type('rule-disable-reason', '修'.repeat(201)); expect($('rule-disable-save').disabled).toBe(true)
    const n = api.rules.mock.calls.length
    await type('rule-disable-reason', ' 大修 '); await click($('rule-disable-save'))
    expect(api.disableRule).toHaveBeenCalledWith(9, 1, '大修'); expect(toast.success.mock.calls[0][0]).toContain('2 条告警一起结束'); expect(api.rules.mock.calls.length).toBe(n + 1)
  })
  test('没有开着的告警：不提；没取到：照样能停，话说笼统', async () => {
    api.rule.mockResolvedValueOnce({ open_alarms: 0 }); await openIt(); expect($('rule-disable-alarms')).toBeNull()
    mounted.pop().unmount(); document.body.innerHTML = ''; api.rule.mockRejectedValueOnce(new Error('x')); await openIt(); expect($('rule-disable-alarms').textContent).toContain('如果有正在触发的告警，会一起结束')
  })
  test('别人先停了：关掉弹窗、刷新；别的错留在弹窗里', async () => {
    await openIt(); await type('rule-disable-reason', 'x'); api.disableRule.mockRejectedValueOnce(new ApiError(503, 'HTTP 503')); await click($('rule-disable-save'))
    expect($('rule-disable-error').textContent).toContain('停用没有成功'); expect($('rule-disable-reason').value).toBe('x')
    api.disableRule.mockRejectedValueOnce(new ApiError(409, '这条规则没有在启用', 'state_changed')); await click($('rule-disable-save'))
    expect(toast.warning).toHaveBeenCalled(); const d = $('rule-disable-dialog'); expect(!d || d.getAttribute('data-state') === 'closed').toBe(true)
  })
})

const ERRS = [[new ApiError(403, 'x'), '没有权限'], [new ApiError(404, 'x', 'feature_disabled'), '没有开启'], [new ApiError(422, 'x', 'rule_invalid', [{ level: 'error', msg: '设备已移出' }]), '设备已移出'], [new TypeError('x'), '网络']]
describe('停用、启用的其他报错', () => {
  test.each(ERRS)('停用：%s → 留在弹窗里说，填的原因还在，能再按', async (e, say) => {
    await tab(); await click($$('rule-disable')[0]); await type('rule-disable-reason', '大修'); api.disableRule.mockRejectedValueOnce(e); await click($('rule-disable-save'))
    expect($('rule-disable-error').textContent).toContain(say); expect([$('rule-disable-reason').value, $('rule-disable-save').disabled]).toEqual(['大修', false]); expect(toast.warning).not.toHaveBeenCalled()
  })
  test('停用：规则已经没了 → 关掉、照实说、刷新', async () => {
    await tab(); await click($$('rule-disable')[0]); await type('rule-disable-reason', 'x'); const n = api.rules.mock.calls.length; api.disableRule.mockRejectedValueOnce(new ApiError(404, 'x', 'not_found')); await click($('rule-disable-save'))
    expect(toast.warning.mock.calls[0][0]).toContain('不存在'); expect(api.rules.mock.calls.length).toBe(n + 1)
  })
  test('停用提交中不让关：取消、Esc 都不行；回来报错还在原来的弹窗里', async () => {
    let no; await tab(); await click($$('rule-disable')[0]); await type('rule-disable-reason', '大修'); api.disableRule.mockImplementationOnce(() => new Promise((a, b) => { no = b })); await click($('rule-disable-save'))
    const cancel = () => [...$('rule-disable-dialog').querySelectorAll('button')].find((b) => b.textContent === '取消'); expect(cancel().disabled).toBe(true)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); await settle(); expect($('rule-disable-dialog').dataset.state).toBe('open')
    no(new ApiError(503, 'HTTP 503')); await settle(); expect($('rule-disable-error').textContent).toContain('停用没有成功'); expect(cancel().disabled).toBe(false); await click(cancel()); expect($('rule-disable-dialog')?.dataset.state ?? 'closed').toBe('closed')
  })
  test('停用原因里粘进制表符：换成空格再发；接口说格式不对时不念英文', async () => {
    await tab(); await click($$('rule-disable')[0]); await type('rule-disable-reason', '大修\t两周'); api.disableRule.mockRejectedValueOnce(new ApiError(422, 'reason: String should match pattern', 'validation_failed')); await click($('rule-disable-save'))
    expect(api.disableRule).toHaveBeenCalledWith(9, 1, '大修 两周'); expect($('rule-disable-error').textContent).toBe('填的内容不合要求，改一下再试。')
  })
  test('换开另一条之后，前一条的告警条数才回来：不显示在这一条里', async () => {
    let late; api.rule.mockImplementationOnce(() => new Promise((r) => { late = r })); await tab(); await click($$('rule-disable')[0]); await click([...$('rule-disable-dialog').querySelectorAll('button')].find((b) => b.textContent === '取消'))
    await click($$('rule-disable')[1]); late({ open_alarms: 7 }); await settle(); expect($('rule-disable-alarms').textContent).toContain('有 2 条')
  })
  test('手机卡片上的启用', async () => { await tab(); await click($('rule-card-enable')); expect(api.enableRule).toHaveBeenCalledWith(9, 4) })
  test('停用：还没取到有几条告警时，先说笼统的，也能提交；取到 0 条就收起', async () => {
    let got; api.rule.mockImplementationOnce(() => new Promise((r) => { got = r })); await tab(); await click($$('rule-disable')[0]); expect($('rule-disable-alarms').textContent).toContain('如果有')
    got({ open_alarms: 0 }); await settle(); expect($('rule-disable-alarms')).toBeNull(); mounted.pop().unmount(); document.body.innerHTML = ''
    api.rule.mockImplementationOnce(() => new Promise(() => {})); await tab(); await click($$('rule-disable')[0]); await type('rule-disable-reason', 'x'); await click($('rule-disable-save')); expect(api.disableRule).toHaveBeenCalledWith(9, 1, 'x')
  })
  test.each([...ERRS, [new ApiError(404, 'x', 'not_found'), '不存在']])('启用：%s → 提示并刷新', async (e, say) => {
    await tab(); const n = api.rules.mock.calls.length; api.enableRule.mockRejectedValueOnce(e); await click($('rule-enable'))
    expect(toast.error.mock.calls[0][0]).toContain(say); expect(api.rules.mock.calls.length).toBe(n + 1); expect($('rule-enable').disabled).toBe(false)
  })
})

describe('启用', () => {
  test('成功、到上限、设备变了、别人先启用了', async () => {
    await tab(); const go = () => click($('rule-enable'))
    await go(); expect(api.enableRule).toHaveBeenCalledWith(9, 4); expect(toast.success.mock.calls[0][0]).toContain('重新计时')
    api.enableRule.mockRejectedValueOnce(new ApiError(409, '本项目启用的规则已经到上限 200 条', 'rule_limit')); await go(); expect(toast.error.mock.calls.at(-1)[0]).toBe('本项目启用的规则已经到上限 200 条。')
    api.enableRule.mockRejectedValueOnce(new ApiError(422, 'x', 'rule_invalid', [{ level: 'error', msg: '这台设备不在本项目或已移出' }, { level: 'warn', msg: '别的' }])); await go()
    expect(toast.error.mock.calls.at(-1)[0]).toBe('设备或读数变了，这条规则现在用不了：这台设备不在本项目或已移出。')
    api.enableRule.mockRejectedValueOnce(new ApiError(409, 'x', 'state_changed')); await go(); expect(toast.warning).toHaveBeenCalled()
  })
})

describe('纯函数', () => {
  test('when：按北京时间说今天、昨天', () => {
    const now = Date.parse('2026-12-16T17:00:00Z')   // 北京 12-17 01:00
    expect(['2026-12-16T16:30:00Z', '2026-12-16T15:59:00Z', '2026-12-12T00:05:00Z', '2025-12-31T16:05:00Z', '2025-12-31T15:05:00Z', null].map((t) => when(t, now)))
      .toEqual(['今天 00:30', '昨天 23:59', '12-12 08:05', '01-01 00:05', '2025-12-31 23:05', ''])
  })
  test('停用人、原因缺了也说得通；报错不露内部话', () => {
    expect(rowNote(R(1, 'disabled')).text).toBe('停用')
    expect([ruleErr(new TypeError('x')), ruleErr(new ApiError(403, 'x')), ruleErr(new ApiError(404, 'x', 'not_found')), ruleErr(new ApiError(409, 'HTTP 409', 'c', undefined, undefined, { message: '草稿已被别人改过' }))])
      .toEqual(['请求没有发出去（网络不通或服务没响应），请重试。', '没有权限改这个项目的规则。', '这条规则不存在，或已不在你的可见范围。', '草稿已被别人改过。'])
  })
  test('假数据：开关关 404；只读看不到草稿；停用、启用', () => {
    const ls = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => ls.get(k) ?? null, setItem: (k, v) => ls.set(k, v) })
    try {
      const adm = { ...fixtureMe('platform_admin') }; adm.caps.automation = { access: 'rw' }
      const ro = { ...fixtureMe('tenant_admin') }; ro.caps.automation = { access: 'ro' }
      const P = '/admin/projects/21/automation/rules'
      expect(mockAdmin('GET', P, undefined, adm).status).toBe(404)
      ls.set('newco.mockAutomation', '1')
      const l = mockAdmin('GET', P, undefined, adm).json; expect([l.total, l.counts, l.judging]).toEqual([5, { draft: 1, enabled: 3, disabled: 1 }, true])
      expect(mockAdmin('GET', '/admin/projects/31/automation/rules', undefined, ro).json).toMatchObject({ total: 4, can_edit: false })
      expect(mockAdmin('GET', P, undefined, ro).status).toBe(404)
      const id = l.items[1].id
      expect(mockAdmin('POST', `${P}/${id}/disable`, { reason: 'x' }, adm).json.ended).toBe(1); expect(mockAdmin('POST', `${P}/${id}/disable`, { reason: 'x' }, adm).status).toBe(409)
      expect(mockAdmin('POST', `${P}/${id}/enable`, undefined, adm).json.status).toBe('enabled')
    } finally { vi.unstubAllGlobals() }
  })
})
