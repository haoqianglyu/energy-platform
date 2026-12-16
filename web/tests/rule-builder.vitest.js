// 自动化 A 期 R6b：规则搭建页——读进来不丢字段、三段都能改、停手才存、一句人话和问题用服务端回的、冲突、离开前存完、改名、只读、新建入口。真组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api }))
import { ApiError } from '../src/admin/api.js'
import RuleBuilder from '../src/admin/views/RuleBuilder.vue'
import AutomationTab from '../src/admin/components/automation/AutomationTab.vue'
import { blank, dayKey, joinSecs, normalize, parseNum, parseTime, pathLabel, retype, setDays, splitSecs } from '../src/admin/rule-draft.js'
import { mockAdmin } from '../src/api/mock.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const at = (p) => document.body.querySelector(`[data-path="${p}"]`)
const click = async (el) => { el.click(); await settle() }
const type = async (el, v, ev = 'input') => { el.value = v; el.dispatchEvent(new Event(ev)); await settle() }
const pick = async (el, text) => { const o = [...el.options].find((x) => x.textContent === text); expect(o, text).toBeTruthy(); await type(el, o.value, 'change') }
const wait = async (ms) => { await vi.advanceTimersByTimeAsync(ms); await settle() }
const P = (key, name, unit) => ({ key, name, unit, range: null, interval_s: 1 })
const LIB = [{ id: 1, code: 'a', name: '一号压力', states: ['offline'], points: [P('p_outlet', '出口压力', 'MPa'), P('temp', '温度', '℃')] },
  { id: 2, code: 'b', name: '二号压力', states: ['offline'], points: [P('p_outlet', '出口压力', 'MPa')] },
  { id: 3, code: 'c', name: '1# 空压机', states: ['running', 'stopped', 'offline'], points: [] }]
// 搭建页没露出来的字段都带上：平均值、指定读数、通知占位、以后才有的字段
const FULL = { schema: 'newco.rule/1', trigger: { type: 'threshold', targets: [1], key: 'p_outlet', op: '<', value: 0.6, clear: 0.62, agg: 'avg', window_s: 300 },
  conditions: { op: 'and', items: [{ type: 'period', days: 'workday', calendar: false, during: ['08:00', '20:00'] },
    { op: 'or', items: [{ type: 'compare', device: 1, key: 'temp', op: '>', value: 40, agg: 'avg', window_s: 120 }, { type: 'state', device: 3, is: 'running' }] }, { type: 'fresh', devices: ['$target'], within_s: 60 }] },
  hold: { for_s: 180, clear_after_s: 120 }, actions: [{ type: 'notify' }, { type: 'alarm', severity: 'critical', title: '压力低' }] }
let rule, issues, rev, router, w
const draft = (content, kw = {}) => ({ rev, content, sentence: content && [['草稿的话', 'b'], ['，严重', 'critical']], issues, by: '张工', at: '2026-12-16T02:00:00Z', base_seq: 1, ...kw })
const R = (kw = {}) => ({ id: 7, name: '压力偏低', status: 'enabled', severity: 'critical', sentence: 's', seq: 2, has_draft: true, fired_7d: 0, last_fired_at: null, disabled_reason: null, disabled_by: null, disabled_at: null,
  content: FULL, parts: [['现行的话', '']], draft: draft(FULL), open_alarms: 0, can_edit: true, ...kw })
async function open(path = '/projects/9/automation/rules/7') {
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/automation/rules/:rid', name: 'rule', component: RuleBuilder }, { path: '/:p(.*)*', component: { render: () => h('p', { 'data-testid': 'elsewhere' }) } }] })
  router.push(path); await router.isReady()
  w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); await settle()
}
const sent = () => api.saveRuleDraft.mock.calls.at(-1)[3]
let anim
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  for (const k of Object.keys(api)) delete api[k]
  Object.values(toast).forEach((f) => f.mockReset()); anim = Element.prototype.animate; Element.prototype.animate = undefined
  issues = []; rev = 4; rule = R()
  Object.assign(api, { rule: vi.fn(async () => rule), project: vi.fn(async () => ({ name: '项目 9' })), ruleLibrary: vi.fn(async () => ({ devices: LIB })),
    saveRuleDraft: vi.fn(async (sid, rid, r, c) => { rev = r + 1; return draft(c, { sentence: [[`第 ${rev} 次`, '']] }) }), renameRule: vi.fn(async (s, r, name) => ({ ...rule, name })), createRule: vi.fn(async () => ({ id: 88 })) })
})
afterEach(() => { w?.unmount(); w = null; document.body.innerHTML = ''; Element.prototype.animate = anim; vi.useRealTimers(); vi.restoreAllMocks() })

describe('纯函数', () => {
  test('读进来再写出去，一个字段不丢；形状不对的补成空，不崩', () => {
    expect(normalize(FULL)).toEqual(FULL); expect(normalize(FULL)).not.toBe(FULL)
    const odd = { trigger: { type: 'count', foo: 1 }, conditions: { op: 'and', items: [{ type: 'x', y: [1] }] }, hold: { z: 1 }, actions: [{ type: 'alarm', severity: 'info', q: 2 }], more: { a: 1 } }
    expect(normalize(odd)).toEqual({ schema: 'newco.rule/1', ...odd })
    for (const bad of [null, undefined, [], 'x', {}, { trigger: 3, conditions: 4, hold: [], actions: 5 }, { trigger: { targets: 'x' }, conditions: { items: [1, null, { items: 3 }] }, actions: [null] }]) {
      const c = normalize(bad); expect(c.actions.filter((a) => a.type === 'alarm')).toHaveLength(1); expect(c.trigger).toBeTypeOf('object'); expect(c.hold).toBeTypeOf('object')
    }
  })
  test('数字、时长、时间', () => {
    expect(['', ' ', '0.60', '-3', '.5', '1.', 'abc', '1e3', '１'].map(parseNum)).toEqual([null, null, 0.6, -3, 0.5, 1, 'abc', '1e3', '１'])
    expect([180, 7200, 90, 0, null, 'x'].map(splitSecs)).toEqual([[3, 60], [2, 3600], [90, 1], [0, 60], [null, 60], ['x', 60]])
    expect([joinSecs(1.5, 60), joinSecs(0.01, 60), joinSecs('x', 60), joinSecs(null, 60)]).toEqual([90, 1, 'x', null])
    expect(['8:00', '8：05', '800', '20:30', '八点', ''].map(parseTime)).toEqual(['08:00', '08:05', '08:00', '20:30', '八点', ''])
  })
  test('哪些天：看不看节假日分开', () => {
    const o = {}
    for (const [k, v] of [['mon-fri', { days: 'workday', calendar: false }], ['workday', { days: 'workday' }], ['sat-sun', { days: 'offday', calendar: false }], ['list', { days: [1, 2, 3, 4, 5] }], ['all', { days: 'all' }]]) { setDays(o, k); expect(o).toEqual(v); expect(dayKey(o)).toBe(k) }
    expect(dayKey({})).toBe('all'); expect(dayKey({ days: 'all', calendar: false })).toBe('all')
  })
  test('换开始方式：设备留着，条件和动作不动', () => {
    const c = normalize(FULL); retype(c, 'data_gap')
    expect(c.trigger).toEqual({ type: 'data_gap', targets: [1], gap_s: 600 }); expect(c.hold).toEqual({ for_s: 0, clear_after_s: 120 }); expect([c.conditions, c.actions]).toEqual([FULL.conditions, FULL.actions])
    retype(c, 'schedule'); expect(c.trigger).not.toHaveProperty('targets')
  })
  test('问题在哪一栏', () => {
    expect(['trigger.value', 'conditions.items.0.device', 'conditions.items.1.items.2.key', 'conditions', 'actions.1.severity', 'hold.for_s', 'zz'].map(pathLabel)).toEqual(['到什么程度', '第 1 条条件', '第 2 条条件（组）里的第 3 条', '条件', '告警级别', '连续多久', ''])
  })
})

describe('打开', () => {
  test('有草稿：表单、一句人话都是草稿的；只看不改不存', async () => {
    await open()
    expect($('rule-sentence').textContent).toBe('草稿的话，严重'); expect($('rule-about').textContent).toContain('第 2 版'); expect($('rule-has-draft')).not.toBeNull()
    expect([at('trigger.value').value, at('trigger.clear').value, at('hold.for_s').value]).toEqual(['0.6', '0.62', '3'])
    expect($('trigger-avg').textContent).toContain('5 分钟的平均值'); expect($('leaf-avg').textContent).toContain('2 分钟的平均值')
    expect($$('cond')).toHaveLength(4); expect($('notify-tbd').textContent).toContain('待定'); expect($('rule-state').textContent).toContain('草稿已保存 10:00')
    await wait(60000); expect(api.saveRuleDraft).not.toHaveBeenCalled()
  })
  test('没有草稿：从现行版本改起，话是现行的', async () => {
    rule = R({ draft: draft(null, { sentence: null, at: null }) }); await open()
    expect([$('rule-sentence').textContent, $('rule-has-draft'), $('rule-state').textContent.trim(), at('trigger.value').value]).toEqual(['现行的话', null, '没有改动', '0.6'])
    await type(at('trigger.value'), '0.5'); await wait(800)
    expect(sent()).toEqual({ ...FULL, trigger: { ...FULL.trigger, value: 0.5 } }); expect($('rule-has-draft')).not.toBeNull()
  })
  test('空草稿、停用的：说得对', async () => {
    rule = R({ seq: null, status: 'draft', content: null, parts: null, draft: draft({ schema: 'newco.rule/1' }, { sentence: null }) }); issues = [{ level: 'error', code: 'missing', msg: '选一种开始方式', path: 'trigger.type' }]
    rule.draft.issues = issues; await open()
    expect($('rule-about').textContent).toContain('还没发布过'); expect($('rule-sentence-none')).not.toBeNull(); expect($('check-error').textContent).toContain('出现什么情况：选一种开始方式'); expect($$('field-msg')).toHaveLength(0)
    w.unmount(); rule = R({ status: 'disabled' }); await open(); expect($('rule-about').textContent).toContain('停用中')
  })
  test('只读：只看一句人话，不取下拉，没有能改的', async () => {
    rule = R({ can_edit: false, draft: null }); await open()
    expect($('rule-sentence').textContent).toBe('现行的话'); expect([$('rule-rename'), $('type-threshold'), $('rule-state')]).toEqual([null, null, null]); expect(api.ruleLibrary).not.toHaveBeenCalled()
  })
  test('打不开：说原因，能重试', async () => {
    api.rule.mockRejectedValueOnce(new ApiError(404, '规则不存在', 'not_found')); await open()
    expect($('rule-error').textContent).toContain('不存在'); await click($('rule-error').querySelector('button')); expect($('rule-name').textContent).toBe('压力偏低')
  })
})

describe('改和存', () => {
  test('停手 0.8 秒才存，连着改只存一次；没露出来的字段原样带回去；话换成服务端回的', async () => {
    await open(); await type(at('trigger.value'), '0.5'); await wait(500); await type(at('trigger.value'), '0.55'); await wait(799)
    expect(api.saveRuleDraft).not.toHaveBeenCalled(); expect($('rule-sentence').className).toContain('opacity-60')
    await wait(1)
    expect(api.saveRuleDraft.mock.calls).toEqual([[9, 7, 4, { ...FULL, trigger: { ...FULL.trigger, value: 0.55 } }]]); expect($('rule-sentence').textContent).toBe('第 5 次')
    await type(at('trigger.value'), '0.5'); await wait(800); expect(api.saveRuleDraft.mock.calls[1][2]).toBe(5)
  })
  test('改回原样就不存；清空存 null；不是数字原样存，字不被改写', async () => {
    await open(); await type(at('trigger.value'), '0.5'); await type(at('trigger.value'), '0.60'); await wait(800); expect(api.saveRuleDraft).not.toHaveBeenCalled(); expect(at('trigger.value').value).toBe('0.60')
    await type(at('trigger.value'), ''); await wait(800); expect(sent().trigger.value).toBeNull()
    await type(at('trigger.value'), 'abc'); await wait(800); expect(sent().trigger.value).toBe('abc')
  })
  test('四种开始方式', async () => {
    await open(); await click($('type-schedule')); await type(at('trigger.during'), '800', 'change'); await wait(800)
    expect(sent().trigger).toEqual({ type: 'schedule', days: 'all', during: ['08:00', '08:00'] })
    await pick(document.querySelector('[aria-label="几点还是一段时间"]'), '到几点'); await wait(800); expect(sent().trigger).toEqual({ type: 'schedule', days: 'all', at: '08:00' })
    await click($('type-state_change')); expect(at('trigger.targets').closest('.flex-1, div').textContent).not.toBeNull(); await wait(800); expect(sent().trigger).toEqual({ type: 'state_change', targets: [], to: 'fault' })
    await click($('type-data_gap')); await type(at('trigger.gap_s'), '2'); await wait(800); expect(sent().trigger).toEqual({ type: 'data_gap', targets: [], gap_s: 120 })
    await click($('type-data_gap')); await wait(800); expect(api.saveRuleDraft).toHaveBeenCalledTimes(4)
  })
  test('多选设备：读数只列共有的；设备已移出、读数没有了，下拉里说明白', async () => {
    const t = { ...FULL.trigger, targets: [1, 99], key: 'gone' }
    rule = R({ draft: draft({ ...FULL, trigger: t, conditions: undefined }) }); await open()
    expect([...at('trigger.key').options].map((o) => o.textContent)).toEqual(['出口压力', '温度', 'gone（选的设备没有）']); expect($('rule-targets').textContent).toContain('设备 #99（不在本项目）')
    await click(at('trigger.targets')); await click([...document.querySelectorAll('[role=checkbox]')].find((b) => b.textContent.includes('二号'))); await wait(800)
    expect(sent().trigger).toEqual({ ...t, targets: [1, 99, 2] }); expect([...at('trigger.key').options].map((o) => o.textContent)).toEqual(['出口压力', 'gone（选的设备没有）'])
  })
  test('条件：加、换种类、删；组删空就没了；条件删光整项去掉', async () => {
    rule = R({ draft: draft({ ...FULL, conditions: undefined }) }); await open(); expect($('conds-none')).not.toBeNull()
    await click($('cond-add')); await click($('cond-add-group')); await click($('group-add')); await wait(800)
    const cmp = { type: 'compare', op: '<' }
    expect(sent().conditions).toEqual({ op: 'and', items: [cmp, { op: 'or', items: [cmp, cmp] }] })
    const c = $$('cond'); await pick(c[0].querySelector('[aria-label="条件种类"]'), '设备状态'); await pick(at('conditions.items.0.device'), '1# 空压机'); await pick(at('conditions.items.0.is'), '停机')
    await click($('conds-op').querySelectorAll('button')[1]); await wait(800); expect(sent().conditions).toMatchObject({ op: 'or', items: [{ type: 'state', device: 3, is: 'stopped' }, {}] })
    await click($$('cond')[2].querySelector('[aria-label="删掉这一条"]')); await click($$('cond')[1].querySelector('[aria-label="删掉这一条"]')); expect($('cond-group')).toBeNull()
    await click($$('cond')[0].querySelector('[aria-label="删掉这一条"]')); await wait(800); expect(sent()).not.toHaveProperty('conditions')
  })
  test('删中间一条，别的条里打到一半的字不串', async () => {
    const cmp = (v) => ({ type: 'compare', device: 1, key: 'temp', op: '>', value: v })
    rule = R({ draft: draft({ ...FULL, conditions: { op: 'and', items: [cmp(1), cmp(2), cmp(3)] } }) }); await open()
    await type(at('conditions.items.2.value'), '3.0'); await click($$('cond')[1].querySelector('[aria-label="删掉这一条"]')); expect([0, 1].map((i) => at(`conditions.items.${i}.value`).value)).toEqual(['1', '3.0'])
  })
  test('「触发的那台设备」：只有一台时不给这一项，多台才有', async () => {
    await open(); const names = () => [...at('conditions.items.1.items.0.device').options].map((o) => o.textContent)
    expect(names()).toEqual(['一号压力', '二号压力']); await click(at('trigger.targets')); await click([...document.querySelectorAll('[role=checkbox]')].find((b) => b.textContent.includes('二号'))); expect(names()[0]).toBe('触发的那台设备')
  })
  test('级别、标题、多久', async () => {
    await open(); await click($('sev-info')); expect($('sev-info-tip').textContent).toContain('不会即时通知'); await type(at('actions.1.title'), ''); await type(at('hold.clear_after_s'), '90')
    await pick(document.querySelector('[aria-label="恢复要持续的单位"]'), '秒'); await wait(800)
    expect(sent().actions).toEqual([{ type: 'notify' }, { type: 'alarm', severity: 'info' }]); expect(sent().hold).toEqual({ for_s: 180, clear_after_s: 90 })
  })
  test('问题：错的那一栏标红并说明，「还没填」只在检查清单里；点「去改」到那一栏', async () => {
    await open(); issues = [{ level: 'error', code: 'bad_clear', msg: '恢复值方向反了', path: 'trigger.clear' }, { level: 'error', code: 'missing', msg: '还没填', path: 'conditions.items.1.items.0.value' }, { level: 'warn', code: 'slow_point', msg: '读得慢', path: 'hold.for_s' }]
    await type(at('trigger.clear'), '0.5'); await wait(800)
    expect(at('trigger.clear').getAttribute('aria-invalid')).toBe('true'); expect($$('field-msg').map((e) => e.textContent)).toEqual(['读得慢', '恢复值方向反了'])
    expect($$('check-error').map((e) => e.textContent.trim())).toEqual(['恢复值：恢复值方向反了 去改', '第 2 条条件（组）里的第 1 条：还没填 去填']); expect($$('check-warn')).toHaveLength(1); expect($('check-ok')).toBeNull()
    Element.prototype.scrollIntoView = vi.fn(); await click($$('check-error')[1].querySelector('button')); expect(document.activeElement).toBe(at('conditions.items.1.items.0.value'))
  })
})

describe('存不上、别人也在改、离开', () => {
  test('断网自动重试；403 不重试，能手动重试', async () => {
    await open(); api.saveRuleDraft.mockRejectedValueOnce(new TypeError('x')); await type(at('trigger.value'), '0.5'); await wait(800)
    expect($('rule-state').textContent).toContain('没存上'); await wait(2000); expect($('rule-state').textContent).toContain('草稿已保存')
    api.saveRuleDraft.mockRejectedValueOnce(new ApiError(403, 'x')); await type(at('trigger.value'), '0.4'); await wait(800); await wait(60000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(3)
    await click($('rule-state').querySelector('button')); expect(api.saveRuleDraft).toHaveBeenCalledTimes(4); expect($('rule-state').textContent).toContain('草稿已保存')
  })
  test('存的过程中又改了：接着再存一次最新的', async () => {
    let go; await open(); api.saveRuleDraft.mockImplementationOnce((s, r, v, c) => new Promise((res) => { go = () => { rev = v + 1; res(draft(c)) } }))
    await type(at('trigger.value'), '0.5'); await wait(800); await type(at('trigger.value'), '0.4'); await wait(800); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1)
    go(); await settle(); await wait(800); expect(api.saveRuleDraft).toHaveBeenCalledTimes(2); expect([api.saveRuleDraft.mock.calls[1][2], sent().trigger.value]).toEqual([5, 0.4])
  })
  const clash = () => Object.assign(new ApiError(409, 'x', 'draft_conflict', undefined, undefined, { draft_rev: 9, by: '陈工', at: '2026-12-16T02:00:00Z' }))
  test('冲突：停下自动保存，让人选；用我的 = 带对方的 rev 覆盖', async () => {
    await open(); api.saveRuleDraft.mockRejectedValueOnce(clash()); await type(at('trigger.value'), '0.5'); await wait(800)
    expect($('rule-conflict').textContent).toContain('陈工'); await type(at('trigger.value'), '0.45'); await wait(5000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1)
    await click($('conflict-mine')); expect([api.saveRuleDraft.mock.calls[1][2], sent().trigger.value]).toEqual([9, 0.45]); expect($('rule-conflict')?.dataset.state ?? 'closed').toBe('closed')
  })
  test('冲突：用对方的 = 重新读，我的丢掉', async () => {
    await open(); api.saveRuleDraft.mockRejectedValueOnce(clash()); await type(at('trigger.value'), '0.5'); await wait(800); rev = 9; rule = R({ draft: draft({ ...FULL, trigger: { ...FULL.trigger, value: 0.7 } }) })
    await click($('conflict-theirs')); expect(at('trigger.value').value).toBe('0.7'); await wait(5000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1)
  })
  test('离开前先存完；存不上问一句，不走就留下', async () => {
    await open(); await type(at('trigger.value'), '0.5'); await router.push('/x'); await settle(); expect(sent().trigger.value).toBe(0.5); expect($('elsewhere')).not.toBeNull()
    w.unmount(); await open(); api.saveRuleDraft.mockRejectedValue(new TypeError('x')); const ask = vi.fn(() => false); vi.stubGlobal('confirm', ask); window.confirm = ask
    await type(at('trigger.value'), '0.4'); await router.push('/x'); await settle(); expect(ask).toHaveBeenCalledTimes(1); expect(at('trigger.value').value).toBe('0.4')
    ask.mockReturnValue(true); await router.push('/x'); await settle(); expect($('elsewhere')).not.toBeNull()
  })
  test('地址换成另一条：重新读，晚到的上一条不认', async () => {
    let late; api.rule.mockImplementationOnce(() => new Promise((r) => { late = r })); await open(); rule = R({ id: 8, name: '第二条' }); await router.push('/projects/9/automation/rules/8'); await settle()
    late(R({ name: '第一条' })); await settle(); expect($('rule-name').textContent).toBe('第二条'); await type(at('trigger.value'), '0.5'); await wait(800); expect(api.saveRuleDraft.mock.calls[0].slice(0, 2)).toEqual([9, 8])
  })
  test('改名：重名说清楚；改完标题跟着变，不动草稿', async () => {
    await open(); api.renameRule.mockRejectedValueOnce(new ApiError(409, 'x', 'already_exists')); await click($('rule-rename')); await type($('rename-input'), ' 新名字 '); await click($('rename-ok'))
    expect($('rename-err').textContent).toContain('同名'); await click($('rename-ok')); expect(api.renameRule).toHaveBeenLastCalledWith(9, 7, '新名字'); expect($('rule-name').textContent).toBe('新名字'); expect(api.saveRuleDraft).not.toHaveBeenCalled()
  })
})

describe('从列表进来', () => {
  const page = (items, can_edit = true) => ({ items, page: 1, page_size: 20, total: items.length, can_edit, judging: true, judged_at: null, counts: { draft: 0, enabled: items.length, disabled: 0 } })
  async function tab(items, edit) {
    api.rules = vi.fn(async () => page(items, edit)); router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    w = mount(AutomationTab, { props: { project: { id: 9 } }, global: { plugins: [router] }, attachTo: document.body }); await settle()
  }
  test('空状态点一种情况：建好草稿进搭建页；重名往后编号', async () => {
    await tab([]); api.createRule.mockRejectedValueOnce(new ApiError(409, 'x', 'already_exists')); await click($('start-data_gap'))
    expect(api.createRule.mock.calls).toEqual([[9, '新规则', blank('data_gap')], [9, '新规则 2', blank('data_gap')]]); expect(router.currentRoute.value.path).toBe('/projects/9/automation/rules/88')
  })
  test('建不成：说原因，留在列表', async () => {
    await tab([R()]); api.createRule.mockRejectedValue(new ApiError(403, 'x')); await click($('rule-new')); expect(api.createRule).toHaveBeenCalledTimes(1); expect(toast.error.mock.calls[0][0]).toContain('没有权限'); expect(router.currentRoute.value.path).toBe('/')
  })
  test('有草稿叫「继续改」，点了进那一条；只读角色没有这些按钮', async () => {
    await tab([R(), R({ id: 8, has_draft: false })]); expect($$('rule-edit').map((b) => b.textContent.trim())).toEqual(['继续改', '修改']); await click($$('rule-edit')[1]); expect(router.currentRoute.value.path).toBe('/projects/9/automation/rules/8')
    w.unmount(); await tab([R()], false); expect([$('rule-edit'), $('rule-card-edit'), $('rule-new')]).toEqual([null, null, null]); w.unmount(); await tab([], false); expect([$('rule-new'), $('start-threshold')]).toEqual([null, null])
  })
  test('假数据接口：存草稿、冲突、建、改名走得通', () => {
    vi.stubGlobal('localStorage', { getItem: (k) => (k === 'newco.mockAutomation' ? '1' : null) }); const me = { scopes: [{ kind: 'platform' }], caps: { automation: { access: 'rw' } } }, B = '/admin/projects/21/automation', call = (m, p, b) => mockAdmin(m, B + p, b, me)
    const list = call('GET', '/rules').json; expect(list.items[0]).not.toHaveProperty('draft'); const id = list.items[0].id, one = call('GET', `/rules/${id}`).json; expect(one.draft.issues).toEqual([]); expect(one.draft.sentence.at(-2)).toEqual(['严重级告警', 'critical'])
    expect(call('PUT', `/rules/${id}/draft`, { draft_rev: 1, content: {} }).json.rev).toBe(2); expect(call('PUT', `/rules/${id}/draft`, { draft_rev: 1, content: {} }).json.code).toBe('draft_conflict')
    expect(call('POST', '/rules', { name: '新规则', content: blank() }).status).toBe(201); expect(call('POST', '/rules', { name: '新规则' }).json.code).toBe('already_exists'); expect(call('PATCH', `/rules/${id}`, { name: '新规则' }).status).toBe(409); expect(call('GET', '/library').json.devices.length).toBeGreaterThan(1); vi.unstubAllGlobals()
  })
})
