// 自动化 A 期 R7：规则页的「版本」「触发记录」和退回旧版。真组件，只 mock 接口；退回走真的接口封装，断言整个请求体。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => { const m = await orig(); Object.assign(api, { real: m.api }); return { ...m, api } })
import { ApiError } from '../src/admin/api.js'
import { runEnd, runText } from '../src/admin/automation.js'
import { mockAdmin } from '../src/api/mock.js'
import RuleBuilder from '../src/admin/views/RuleBuilder.vue'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`), $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const click = async (el) => { el.click(); await settle() }
const wait = async (ms) => { await vi.advanceTimersByTimeAsync(ms); await settle() }
const type = async (p, v) => { const el = document.body.querySelector(`[data-path="${p}"]`); el.value = v; el.dispatchEvent(new Event('input')); await settle() }
const hold = (name) => { let a, b; api[name].mockImplementationOnce(() => new Promise((x, y) => { a = x; b = y })); return { ok: async (v) => { a(v); await settle() }, no: async (e) => { b(e); await settle() } } }
const C = (value) => ({ schema: 'newco.rule/1', trigger: { type: 'threshold', targets: [1], key: 'p', op: '<', value }, hold: { for_s: 60, clear_after_s: 120 }, actions: [{ type: 'alarm', severity: 'critical' }] })
const raced = () => new ApiError(409, '规则刚被停用了，请刷新，看过现在的情况再退回', 'state_changed')
let rule, versions, body, runs, w, router, anim
const draft = (content, kw = {}) => ({ rev: 4, content, sentence: content && [['草稿的话', '']], issues: [], by: null, at: null, base_seq: 3, changes: content && [], ...kw })
const R = (kw = {}) => ({ id: 7, name: '压力偏低', status: 'enabled', severity: 'critical', seq: 3, has_draft: false, disabled_reason: null, content: C(0.6), parts: [['现行的话', '']], draft: draft(null), open_alarms: 0, can_edit: true, ...kw })
const V = (seq, kw = {}) => ({ seq, current: seq === rule.seq, summary: `第 ${seq} 次的改动`, sentence: 's', note: '', rollback_of_seq: null, created_by: '张工', created_at: '2020-12-12T00:05:00Z', ...kw })
async function open(path = '/projects/9/automation/rules/7?view=versions') {
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/automation/rules/:rid', name: 'rule', component: RuleBuilder }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); await settle()
}
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const { real } = api
  for (const k of Object.keys(api)) delete api[k]
  Object.values(toast).forEach((f) => f.mockReset()); anim = Element.prototype.animate; Element.prototype.animate = undefined
  rule = R(); versions = [V(3), V(2, { rollback_of_seq: 1, note: '退回到第 1 版' }), V(1, { note: '先试试' })]
  body = (seq) => ({ ...V(seq), content: C(0.5), parts: [['第 ', ''], [`${seq} 版的话`, 'b']], extras: [['怎样算恢复', '回到 0.62 以上']], current_seq: rule.seq, changes: seq === rule.seq ? [] : [['开始', '低于 0.6', '低于 0.5']], issues: [] })
  runs = []
  Object.assign(api, { real, rule: vi.fn(async () => rule), project: vi.fn(async () => ({ name: '项目' })), ruleLibrary: vi.fn(async () => ({ devices: [] })),
    ruleVersions: vi.fn(async () => ({ items: versions, page: 1, page_size: 20, total: versions.length })), ruleVersion: vi.fn(async (s, r, seq) => body(seq)),
    ruleRuns: vi.fn(async (s, r, q) => { const hit = runs.filter((x) => !q.kind || x.kind === q.kind); return { items: hit, page_size: 20, next_cursor: null, total: hit.length, total_capped: false } }),
    rollbackRule: vi.fn(async (s, r, seq) => { rule = R({ ...rule, seq: 4 }); return { seq: 4, summary: '', issues: [], rule } }), saveRuleDraft: vi.fn(async (s, r, rev, c) => { const d = draft(c, { rev: rev + 1 }); rule = { ...rule, has_draft: true, draft: d }; return d }) })
})
afterEach(() => { w?.unmount(); w = null; document.body.innerHTML = ''; Element.prototype.animate = anim; vi.useRealTimers(); vi.restoreAllMocks() })

describe('三页', () => {
  test('地址栏说看哪一页；来回切不重新读规则，没存的草稿照样存上', async () => {
    await open('/projects/9/automation/rules/7'); expect([!!$('rule-bar'), $('rule-versions'), $('rule-runs')]).toEqual([true, null, null])
    await type('trigger.value', '0.55'); await click($('view-versions'))
    expect(router.currentRoute.value.query.view).toBe('versions'); expect([$('rule-bar'), !!$('version-3')]).toEqual([null, true])
    expect($('rule-sentence').closest('section').style.display).toBe('none')
    await wait(800); expect(api.saveRuleDraft.mock.calls[0][3].trigger.value).toBe(0.55)
    await click($('view-runs')); expect([!!$('rule-runs'), $('rule-versions')]).toEqual([true, null])
    await click($('view-edit')); expect(document.body.querySelector('[data-path="trigger.value"]').value).toBe('0.55'); expect(api.rule).toHaveBeenCalledTimes(1)
  })
  test('从没发布过的没有这三页，写了 ?view= 也不认', async () => {
    rule = R({ status: 'draft', seq: null, content: null, parts: null, draft: draft(C(0.5)) }); await open()
    expect([$('rule-views'), $('rule-versions'), !!$('rule-bar')]).toEqual([null, null, true])
  })
  test('草稿没存上：在版本、触发记录页也看得到，能重试', async () => {
    await open('/projects/9/automation/rules/7'); api.saveRuleDraft.mockRejectedValueOnce(new ApiError(403, 'HTTP 403')); await type('trigger.value', '0.55'); await click($('view-runs'))
    expect($('rule-unsaved')).toBeNull(); await wait(800); expect($('rule-unsaved').textContent).toContain('草稿没存上'); await click($('view-versions')); expect($('rule-unsaved')).toBeTruthy()
    await click($('rule-unsaved').querySelector('button')); expect($('rule-unsaved')).toBeNull(); expect(api.saveRuleDraft).toHaveBeenCalledTimes(2)
  })
  test('草稿被别人改过：在触发记录页也说，点开能选用谁的', async () => {
    await open('/projects/9/automation/rules/7'); await type('trigger.value', '0.55'); await click($('view-runs'))
    const e = new ApiError(409, 'x', 'draft_conflict', undefined, undefined, { draft_rev: 9, by: '陈工', at: null })
    api.saveRuleDraft.mockRejectedValueOnce(e); await wait(800); expect($('rule-unsaved').textContent).toContain('别人刚改过这份草稿')
    await click($('rule-unsaved').querySelector('button')); expect(document.body.querySelector('[role=dialog]').textContent).toContain('陈工')
  })
  test('「下面是草稿」只在设置页说', async () => {
    rule = R({ draft: draft(C(0.5), { changes: [['a', 'b', 'c']] }) }); await open(); expect($('rule-about').textContent).toBe('现在生效的是第 3 版。')
    await click($('view-edit')); expect($('rule-about').textContent).toContain('下面是草稿，改了 1 处')
  })
})

describe('版本', () => {
  test('每一版写什么；点开看内容和差在哪，再点收起；现行的不比', async () => {
    await open()
    expect($('version-3').textContent).toContain('现行'); expect($('version-back-3')).toBeNull()
    expect($('version-2').textContent).toContain('退回到第 1 版的内容。第 2 次的改动'); expect($('version-2').textContent).not.toContain('备注')
    expect($('version-1').textContent).toContain('备注：先试试')
    await click($('version-look-1')); const t = $('version-body-1').textContent
    for (const x of ['第 1 版的话', '怎样算恢复', '回到 0.62 以上', '从现在的第 3 版换成它，会改 1 处', '低于 0.6 → 低于 0.5']) expect(t).toContain(x)
    await click($('version-look-3')); expect($('version-body-3').textContent).not.toContain('换成它')
    await click($('version-look-1')); expect($('version-body-1')).toBeNull(); expect($('version-body-3')).toBeTruthy()
  })
  test('列表、内容读不到：照实说，能重试', async () => {
    api.ruleVersions.mockRejectedValueOnce(new ApiError(500, 'HTTP 500')); await open()
    expect($('versions-error').textContent).toContain('加载失败'); await click($('versions-error').querySelector('button')); expect($('version-1')).toBeTruthy()
    api.ruleVersion.mockRejectedValueOnce(new ApiError(500, 'HTTP 500')); await click($('version-look-1')); expect($('version-body-1').textContent).toContain('没有读到')
    await click($('version-body-1').querySelector('button')); expect($('version-body-1').textContent).toContain('第 1 版的话')
  })
  test('只读的人：能看，不能退', async () => {
    rule = R({ can_edit: false, draft: null }); await open(); expect([!!$('version-look-1'), $('version-back-1')]).toEqual([true, null]); expect($('view-edit').textContent).toBe('内容')
  })
})

describe('退回', () => {
  const ask = async (seq = 1) => { await open(); await click($(`version-back-${seq}`)) }
  test('说清会怎样、改什么；点了才退，带上看到的状态和版本；退完换成新的', async () => {
    await ask()
    expect($('rollback-about').textContent).toBe('会用第 1 版的内容发布成第 4 版，马上换掉现在的第 3 版。正在计的时间会从头算，已经开着的告警按换过的规则接着判断。')
    expect($('rollback-sentence').textContent).toBe('第 1 版的话'); expect($$('change')[0].textContent).toContain('低于 0.6 → 低于 0.5'); expect($('rollback-draft')).toBeNull()
    expect(api.rollbackRule).not.toHaveBeenCalled()
    versions = [V(4, { current: true }), ...versions.map((v) => ({ ...v, current: false }))]
    await click($('rollback-ok')); expect(api.rollbackRule.mock.calls).toEqual([[9, 7, 1, { status: 'enabled', seq: 3 }]])
    expect(toast.success).toHaveBeenCalledWith('已退回到第 1 版的内容，现在是第 4 版'); expect($('rollback-dialog')?.dataset.state).not.toBe('open')
    expect($('rule-about').textContent).toContain('第 4 版'); expect($('version-4').textContent).toContain('现行')
  })
  test('真的接口封装：请求体只有这三样', async () => {
    const f = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', { status: 201, headers: { 'content-type': 'application/json' } }))
    await api.real.rollbackRule(9, 7, 1, { status: 'disabled', seq: 3, name: 'x' })
    expect(f.mock.calls[0][0]).toMatch(/\/admin\/projects\/9\/automation\/rules\/7\/rollback$/); expect(JSON.parse(f.mock.calls[0][1].body)).toEqual({ seq: 1, seen_status: 'disabled', seen_seq: 3 })
  })
  test('停用着的：说清退回后还是停用；有草稿：说草稿还在', async () => {
    rule = R({ status: 'disabled', draft: draft(C(0.4)), has_draft: true }); await ask()
    expect($('rollback-about').textContent).toContain('退回后还是停用'); expect($('rollback-draft').textContent).toContain('不受影响')
  })
  test('那一版现在用不了：说原因，不让点；只有提醒的可以退', async () => {
    const b = body; body = (s) => ({ ...b(s), issues: [{ level: 'error', msg: '设备已经移出项目', path: 'x' }, { level: 'error', msg: '设备已经移出项目', path: 'y' }] }); await ask()
    expect($('rollback-blocked').textContent.match(/设备已经移出项目/g)).toHaveLength(1); expect($('rollback-ok').disabled).toBe(true)
    w.unmount(); document.body.innerHTML = ''; body = (s) => ({ ...b(s), issues: [{ level: 'warn', msg: '2028 年的节假日还没导入', path: 'x' }] }); await ask()
    expect($('rollback-warn').textContent).toContain('2028'); expect($('rollback-ok').disabled).toBe(false)
  })
  test('内容和现在一样：不用退', async () => { const b = body; body = (s) => ({ ...b(s), changes: [] }); await ask(); expect($('rollback-same')).toBeTruthy(); expect($('rollback-ok').disabled).toBe(true) })
  test('别人刚停用了：没退，弹窗和后面的页面都换成现在的；再点带的是新看到的', async () => {
    await ask(); api.rollbackRule.mockImplementationOnce(async () => { rule = R({ status: 'disabled', seq: 4 }); throw raced() }); await click($('rollback-ok'))
    expect($('rollback-err').textContent).toContain('没有退回'); expect($('rollback-about').textContent).toContain('换掉现在的第 4 版'); expect($('rollback-about').textContent).toContain('还是停用')
    expect($('rule-about').textContent).toContain('停用中'); expect(toast.success).not.toHaveBeenCalled()
    await click($('rollback-ok')); expect(api.rollbackRule.mock.calls[1][3]).toEqual({ status: 'disabled', seq: 4 })
  })
  test('没退成、紧接着又没读到：两句都说，不把「没有退回」盖掉', async () => {
    await ask(); api.rollbackRule.mockRejectedValueOnce(raced()); api.ruleVersion.mockRejectedValueOnce(new ApiError(500, 'HTTP 500')); await click($('rollback-ok'))
    expect($('rollback-err').textContent).toContain('没有退回：刚才有人改了这条规则。现在的情况也没有读到'); expect($('rollback-err').textContent).not.toContain('已经换成')
    await click($('rollback-retry')); expect([$('rollback-err'), !!$('rollback-sentence')]).toEqual([null, true])
  })
  test('别的报错：留在弹窗里说，能再点；读不到：能重试；提交中关不掉也不会提交两次', async () => {
    api.ruleVersion.mockRejectedValueOnce(new TypeError('x')); await ask(); expect($('rollback-err').textContent).toContain('没有读到'); expect($('rollback-ok')).toBeNull()
    await click($('rollback-retry')); expect([$('rollback-err'), !!$('rollback-sentence')]).toEqual([null, true])
    api.rollbackRule.mockRejectedValueOnce(new ApiError(500, 'HTTP 500')); await click($('rollback-ok')); expect($('rollback-err').textContent).toContain('没有退回')
    const p = hold('rollbackRule'); await click($('rollback-ok')); await click($('rollback-ok')); expect(api.rollbackRule).toHaveBeenCalledTimes(2)
    document.body.querySelector('[role=dialog]').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); await settle(); expect($('rollback-dialog').dataset.state).toBe('open')
    await p.ok({ seq: 4, rule: R({ seq: 4 }) }); expect(toast.success).toHaveBeenCalled()
  })
  test('没存的改动先存完再弹；存不上就不弹', async () => {
    await open('/projects/9/automation/rules/7'); await type('trigger.value', '0.55'); await click($('view-versions')); await click($('version-back-1'))
    expect(api.saveRuleDraft).toHaveBeenCalledTimes(1); expect($('rollback-draft')).toBeTruthy()
    w.unmount(); document.body.innerHTML = ''; api.saveRuleDraft.mockRejectedValue(new ApiError(500, 'HTTP 500'))
    await open('/projects/9/automation/rules/7'); await type('trigger.value', '0.51'); await click($('view-versions')); await click($('version-back-1'))
    expect($('rollback-dialog')).toBeNull(); expect(toast.error).toHaveBeenCalledWith('草稿还没存上，先别退回')
  })
  test.each([['退成了', (p) => p.ok({ seq: 4, rule: R({ seq: 4 }) }), 'success', '「压力偏低」已退回到第 1 版的内容，现在是第 4 版'], ['没退成', (p) => p.no(raced()), 'error', '没有退回到第 1 版']])('结果回来时已经打开别的规则：%s，只提示，不动这一页', async (_n, done, kind, say) => {
    await ask(); const p = hold('rollbackRule'); await click($('rollback-ok'))
    rule = R({ id: 8, name: '另一条', seq: 1 }); versions = [V(1)]; router.push('/projects/9/automation/rules/8?view=versions'); await settle(); const n = api.rule.mock.calls.length
    await done(p); expect(toast[kind].mock.calls.at(-1)[0]).toContain(say); expect($('rule-name').textContent).toBe('另一条'); expect($('rule-about').textContent).toContain('第 1 版'); expect(api.rule).toHaveBeenCalledTimes(n)
  })
})

describe('触发记录', () => {
  const F = (text, value, ok, kw = {}) => ({ text, value, ok, any: null, alt: null, blocks: ok === false, ...kw }), X = (id, kind, kw = {}) => ({ id, at: '2020-12-12T02:00:00Z', kind, seq: 3, subject: 'a', device: '一号压力', alarm_id: 1, detail: {}, facts: [F('压力低于 0.6 MPa', '0.58 MPa', true)], ended_at: null, open: false, ...kw })
  test('「或者」的几条先说满足一条就行；分组的说第几组', async () => {
    const kw = (any, alt = null) => ({ any, alt, blocks: false })
    runs = [X(2, 'fired', { facts: [F('压力', null, true), F('甲', null, true), F('乙', null, false, kw(2)), F('丙', null, true, kw(2)), F('丁', null, true, kw(3)), F('戊', null, false, kw(3))] }),
      X(1, 'fired', { facts: [F('压力', null, true), F('甲', null, false, kw(1, 1)), F('乙', null, true, kw(1, 1)), F('丙', null, true, kw(1, 2))] })]
    await open('/projects/9/automation/rules/7?view=runs'); const say = async (id) => { await click($(`run-look-${id}`)); return [...$(`run-facts-${id}`).children].map((x) => x.textContent) }
    expect(await say(2)).toEqual(['压力：满足', '甲：满足', '下面几条，满足一条就行：乙：不满足', '丙：满足', '下面几条，满足一条就行：丁：满足', '戊：不满足'])
    expect(await say(1)).toEqual(['压力：满足', '下面几组，满足一组就行：第 1 组 · 甲：不满足', '第 1 组 · 乙：满足', '第 2 组 · 丙：满足'])
  })
  test('每一种怎么说', () => {
    const day = F('工作日 08:00 到 20:00', null, false)
    for (const [want, x] of [['压力低于 0.6 MPa，当时 0.58 MPa。', X(1, 'fired')], ['压力低于 0.6 MPa，当时 0.58 MPa。在维护窗口里，告警不提醒。', X(1, 'suppressed')], ['每天 20:00。', X(1, 'fired', { facts: [F('每天 20:00', null, true)] })],
      ['电表超过 10 分钟没有数据，当时已经 12 分钟没有数据。', X(1, 'fired', { facts: [F('电表超过 10 分钟没有数据', '已经 12 分钟没有数据', true)] })],
      ['「压力低于 0.62 MPa」不再成立，当时 0.63 MPa。', X(1, 'cleared', { facts: [F('压力低于 0.62 MPa', '0.63 MPa', false), day] })], ['别的条件不满足了：「工作日 08:00 到 20:00」。', X(1, 'cleared', { facts: [F('压力低于 0.62 MPa', '0.5 MPa', true), day] })],
      ['别的条件不满足了：「工作日 08:00 到 20:00」。', X(1, 'cleared', { facts: [F('压力低于 0.62 MPa', '0.5 MPa', true), day, F('空压机正在运行', null, false, { any: 2, blocks: false })] })],
      ['「电表超过 10 分钟没有数据」不再成立。', X(1, 'cleared', { facts: [F('电表超过 10 分钟没有数据', null, false)] })],
      ['这台设备移出了项目，或者规则不再管它，告警跟着结束。', X(1, 'cleared', { facts: [], detail: { reason: 'target_removed' } })],
      ['没有可信的新数据，「压力低于 0.6 MPa」「空压机正在运行」判断不了。当时没有触发，也没有恢复。', X(1, 'skipped_unknown', { facts: [F('压力低于 0.6 MPa', null, null), day, F('空压机正在运行', null, null)] })],
      ['规则停用了，原因：大修。开着的告警一起结束。', X(1, 'disabled', { facts: [], detail: { reason: '大修' } })], ['规则停用了，原因：大修。', X(1, 'disabled', { facts: [], alarm_id: null, detail: { reason: '大修' } })]]) expect(runText(x)).toBe(want)
    const end = (t) => runEnd(X(1, 'fired', { ended_at: t }))?.text
    expect([end('2020-12-12T02:00:30Z'), end('2020-12-12T02:24:00Z'), end('2020-12-12T05:00:00Z'), end('2020-12-13T03:30:00Z'), end('2020-12-14T02:00:00Z'), end(null)])
      .toEqual(['10:00 结束，共 不到 1 分钟', '10:24 结束，共 24 分钟', '13:00 结束，共 3 小时', '2020-12-13 11:30 结束，共 1 天 1 小时', '2020-12-14 10:00 结束，共 2 天', undefined])
    expect(runEnd(X(1, 'fired', { open: true }))).toEqual({ text: '还没恢复', warn: true })
  })
  test('列表、点开看每个条件、分种类、没有记录、报错', async () => {
    runs = [X(3, 'fired', { open: true, facts: [F('压力低于 0.6 MPa', '0.58 MPa', true), F('空压机正在运行', null, null), F('每天', null, false)] }), X(2, 'cleared', { device: null }), X(1, 'disabled', { subject: '', device: null, facts: [] })]
    await open('/projects/9/automation/rules/7?view=runs')
    expect($('run-3').textContent).toContain('一号压力 · 按第 3 版判断'); expect($('run-end-3').textContent).toBe('还没恢复'); expect($('run-2').textContent).toContain('a（已移出）'); expect($('run-look-2')).toBeNull()
    await click($('run-look-3')); expect([...$('run-facts-3').children].map((x) => x.textContent)).toEqual(['压力低于 0.6 MPa：满足，0.58 MPa', '空压机正在运行：没有可信的新数据', '每天：不满足'])
    expect($('run-1').textContent).toContain('第 3 版'); expect($('run-1').textContent).not.toContain('判断')
    await click($('runs-cleared')); expect(api.ruleRuns.mock.calls.at(-1)[2]).toMatchObject({ kind: 'cleared' }); expect([!!$('run-2'), $('run-3')]).toEqual([true, null])
    await click($('runs-skipped_unknown')); expect($('runs-none').textContent).toBe('没有这种记录')
    runs = []; await click($('runs-all')); expect($('runs-none').textContent).toBe('还没有记录')
    api.ruleRuns.mockRejectedValueOnce(new ApiError(500, 'HTTP 500')); await wait(60000); expect($('runs-error').textContent).toContain('刷新失败')
  })
})

test('模拟接口：退回多出一版、内容换过去、草稿不动；看到的过时就拒绝', () => {
  vi.stubGlobal('localStorage', { getItem: (k) => (k === 'newco.mockAutomation' ? '1' : null) })
  const me = { scopes: [{ kind: 'platform' }], caps: { automation: { access: 'rw' } } }, call = (m, p, b) => mockAdmin(m, `/admin/projects/21/automation/rules/100${p}`, b, me)
  try {
    expect(call('GET', '/versions').json.items.map((v) => [v.seq, v.current])).toEqual([[2, true], [1, false]])
    expect(call('GET', '/versions/1').json).toMatchObject({ current_seq: 2, issues: [] }); expect(call('GET', '/versions/1').json.changes.length).toBeGreaterThan(0)
    for (const seen of [{ seen_status: 'enabled', seen_seq: 1 }, { seen_status: 'disabled', seen_seq: 2 }]) expect(call('POST', '/rollback', { seq: 1, ...seen }).json.code).toBe('state_changed')
    expect(call('POST', '/rollback', { seq: 1 }).status).toBe(422); expect(call('GET', '/versions').json.items[0].sentence).toContain('出口压力低于')
    const p = mockAdmin('GET', '/admin/projects/21/automation/library', null, me).json.devices[0].points[0], { range } = p, look = () => JSON.stringify([call('GET', '/versions').json, call('GET', '').json]), was = look()
    try {
      p.range = [0, 0.5]   // 发布以后量程改小了：第 1 版的 0.55 现在用不了
      const no = call('POST', '/rollback', { seq: 1, seen_status: 'enabled', seen_seq: 2 })
      expect([no.status, no.json.code, no.json.detail[0]]).toEqual([422, 'rule_invalid', expect.objectContaining({ level: 'error', code: 'out_of_range', path: 'trigger.value' })])
    } finally { p.range = range }
    expect(look()).toBe(was)
    const r = call('POST', '/rollback', { seq: 1, seen_status: 'enabled', seen_seq: 2 }); expect([r.status, r.json.seq, r.json.rule.content.trigger.value, !!r.json.rule.draft.content]).toEqual([201, 3, 0.55, true])
    expect(call('GET', '/versions').json.items[0]).toMatchObject({ seq: 3, current: true, rollback_of_seq: 1 })
    expect(call('GET', '/runs?kind=fired').json.items.every((x) => x.kind === 'fired')).toBe(true)
  } finally { vi.unstubAllGlobals() }
})
