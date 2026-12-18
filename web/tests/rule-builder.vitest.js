// 自动化 A 期 R6b、R6c：规则搭建页——读进来不丢字段、三段都能改、停手才存、一句人话和问题用服务端回的、冲突、离开前存完、改名、只读、新建入口、草稿改了什么、发布、丢弃和删除。真组件，只 mock 接口。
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
import SENT from '../../tests/fixtures/rule_builder_sent.json'   // 搭建页填出来的规则；后端测试拿同一份过格式校验（tests/test_rule_schema.py）
import CHANGES from '../../tests/fixtures/rule_changes_cases.json'   // 两版之间改了什么：后端（tests/test_admin_rule_versions_db.py）和这里的模拟接口对同一份
import { diff } from '../src/api/mockRules.js'
import { isChoice, pickLabel, choiceLabels } from './choice-helper.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const at = (p) => document.body.querySelector(`[data-path="${p}"]`)
const click = async (el) => { el.click(); await settle() }
const type = async (el, v, ev = 'input') => { el.value = v; el.dispatchEvent(new Event(ev)); await settle() }
const pick = async (el, text) => { if (isChoice(el)) { expect(pickLabel(el, text), text).toBe(true); await settle(); return } const o = [...el.options].find((x) => x.textContent === text); expect(o, text).toBeTruthy(); await type(el, o.value, 'change') }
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
const AT = `${new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 10)}T02:00:00Z`   // 北京时间今天 10:00：页面隔天会写「昨天」，写死日期过一天就不过了
const draft = (content, kw = {}) => ({ rev, content, sentence: content && [['草稿的话', 'b'], ['，严重', 'critical']], issues, by: '张工', at: AT, base_seq: 1, changes: content && [['连续多久', '3 分钟', '5 分钟'], ['新增条件', '', '1# 空压机正在运行'], ['去掉条件', '离线', '']], ...kw })
const R = (kw = {}) => ({ id: 7, name: '压力偏低', status: 'enabled', severity: 'critical', sentence: 's', seq: 2, has_draft: true, fired_7d: 0, last_fired_at: null, disabled_reason: null, disabled_by: null, disabled_at: null,
  content: FULL, parts: [['现行的话', '']], draft: draft(FULL), open_alarms: 0, can_edit: true, ...kw })
async function open(path = '/projects/9/automation/rules/7') {
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/automation/rules/:rid', name: 'rule', component: RuleBuilder }, { path: '/:p(.*)*', component: { render: () => h('p', { 'data-testid': 'elsewhere' }) } }] })
  router.push(path); await router.isReady()
  w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); await settle()
}
const sent = () => api.saveRuleDraft.mock.calls.at(-1)[3]
const hold = (name) => { let a, b; api[name].mockImplementationOnce(() => new Promise((x, y) => { a = x; b = y })); return { ok: async (v) => { a(v); await settle() }, no: async (e) => { b(e); await settle() } } }   // 先挂着，要它回来时再回
let anim
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  for (const k of Object.keys(api)) delete api[k]
  Object.values(toast).forEach((f) => f.mockReset()); anim = Element.prototype.animate; Element.prototype.animate = undefined
  issues = []; rev = 4; rule = R()
  Object.assign(api, { rule: vi.fn(async () => rule), project: vi.fn(async () => ({ name: '项目 9' })), ruleLibrary: vi.fn(async () => ({ devices: LIB })),
    saveRuleDraft: vi.fn(async (sid, rid, r, c) => { rev = r + 1; const d = draft(c, { sentence: [[`第 ${rev} 次`, '']] }); rule = { ...rule, has_draft: true, draft: d }; return d }), renameRule: vi.fn(async (s, r, name) => ({ ...rule, name })), createRule: vi.fn(async () => ({ id: 88 })) })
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
    await open(); await click($('type-schedule')); await type(at('trigger.during'), '800'); await wait(800)
    expect(sent().trigger).toEqual({ type: 'schedule', days: 'all', during: ['08:00', '08:00'] })
    await pick(document.querySelector('[aria-label="几点还是一段时间"]'), '到几点'); await wait(800); expect(sent().trigger).toEqual({ type: 'schedule', days: 'all', at: '08:00' })
    await click($('type-state_change')); expect(at('trigger.targets').closest('.flex-1, div').textContent).not.toBeNull(); await wait(800); expect(sent().trigger).toEqual({ type: 'state_change', targets: [], to: 'fault' })
    await click($('type-data_gap')); await type(at('trigger.gap_s'), '2'); await wait(800); expect(sent().trigger).toEqual({ type: 'data_gap', targets: [], gap_s: 120 })
    await click($('type-data_gap')); await wait(800); expect(api.saveRuleDraft).toHaveBeenCalledTimes(4)
  })
  test('多选设备：读数只列共有的；设备已移出、读数没有了，下拉里说明白', async () => {
    const t = { ...FULL.trigger, targets: [1, 99], key: 'gone' }
    rule = R({ draft: draft({ ...FULL, trigger: t, conditions: undefined }) }); await open()
    expect(choiceLabels(at('trigger.key'))).toEqual(['出口压力', '温度', 'gone（选的设备没有）']); expect($('rule-targets').textContent).toContain('设备 #99（不在本项目）')
    await click(at('trigger.targets')); await click([...document.querySelectorAll('[role=checkbox]')].find((b) => b.textContent.includes('二号'))); await wait(800)
    expect(sent().trigger).toEqual({ ...t, targets: [1, 99, 2] }); expect(choiceLabels(at('trigger.key'))).toEqual(['出口压力', 'gone（选的设备没有）'])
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
    await open(); const names = () => choiceLabels(at('conditions.items.1.items.0.device'))
    expect(names()).toEqual(['一号压力', '二号压力']); await click(at('trigger.targets')); await click([...document.querySelectorAll('[role=checkbox]')].find((b) => b.textContent.includes('二号'))); expect(names()[0]).toBe('触发的那台设备')
  })
  test('时间：不失焦，停手也存；打到一半的字不动，失焦才整理', async () => {
    rule = R({ draft: draft({ ...FULL, trigger: { type: 'schedule', days: 'all', at: '20:00' } }) }); await open(); const el = at('trigger.at'); el.focus()
    await type(el, '730'); await wait(800); expect(sent().trigger.at).toBe('07:30'); expect([at('trigger.at') === el, document.activeElement === el, el.value]).toEqual([true, true, '730'])
    await type(el, '73'); await wait(800); expect(sent().trigger.at).toBe('73'); await type(el, '9:05'); await type(el, '9:05', 'change'); expect(el.value).toBe('09:05')
    const d = at('conditions.items.0.during'); d.focus(); await type(d, '630'); await wait(800); expect(sent().conditions.items[0].during).toEqual(['06:30', '20:00']); expect(document.activeElement).toBe(d)
  })
  test('从头填：四种开始方式、四种条件，存的内容和后端认的格式一致', async () => {
    const tick = async (path, name) => { await click(at(path)); await click([...document.querySelectorAll('[role=checkbox]')].find((b) => b.textContent.includes(name))); await click(at(path)) }
    rule = R({ seq: null, status: 'draft', content: null, parts: null, draft: draft(blank()) }); await open()
    await tick('trigger.targets', '一号'); await pick(at('trigger.key'), '出口压力'); await pick(at('trigger.op'), '高于'); await type(at('trigger.value'), '0.8'); await type(at('trigger.clear'), '0.75')
    for (let i = 0; i < 4; i++) await click($('cond-add'))
    const kind = (i, name) => pick(at(`conditions.items.${i}.type`), name), C = (i, k) => at(`conditions.items.${i}.${k}`)
    await pick(C(0, 'device'), '一号压力'); await pick(C(0, 'key'), '温度'); await pick(C(0, 'op'), '不低于'); await type(C(0, 'value'), '40')
    await kind(1, '时间段'); await pick(C(1, 'days'), '自己选星期'); await click($$('cond')[1].querySelector('[aria-label="周六"]')); await type(C(1, 'during'), '9:00'); await type($$('cond')[1].querySelector('[aria-label="结束时间"]'), '1830')
    await kind(2, '设备状态'); await pick(C(2, 'device'), '1# 空压机'); await pick(C(2, 'is'), '停机')
    await kind(3, '数据新鲜'); await tick('conditions.items.3.devices', '二号'); await type(C(3, 'within_s'), '5'); await wait(800)
    expect(sent()).toEqual(SENT.threshold)
    await click($('type-state_change')); await pick(at('trigger.to'), '离线'); await wait(800); expect(sent()).toEqual(SENT.state_change)
    await click($('type-data_gap')); await type(at('trigger.gap_s'), '15'); await wait(800); expect(sent()).toEqual(SENT.data_gap)
    await click($$('cond')[3].querySelector('[aria-label="删掉这一条"]')); await click($('type-schedule')); await pick(at('trigger.days'), '工作日（按节假日调休）'); await wait(800); expect(sent()).toEqual(SENT.schedule)
    await pick(document.querySelector('[aria-label="几点还是一段时间"]'), '到几点'); await type(at('trigger.at'), '8:30'); await wait(800); expect(sent()).toEqual(SENT.schedule_at)
  })
  test('换条件种类：只留新种类的字段，旧的不带过去', async () => {
    await open(); const kinds = { 时间段: { type: 'period', days: 'workday', during: ['08:00', '20:00'] }, 设备状态: { type: 'state', is: 'running' }, 数据新鲜: { type: 'fresh', devices: ['$target'] }, 读数: { type: 'compare', op: '<' } }   // 读数是现在的种类，放最后：下拉选同一项不算改
    for (const [name, want] of Object.entries(kinds)) { await pick(at('conditions.items.1.items.0.type'), name); await wait(800); expect(sent().conditions.items[1].items[0]).toEqual(want) }
  })
  test.each([['hold.for_s', 3], ['hold.clear_after_s', 2], ['conditions.items.2.within_s', 3]])('时长 %s：删空了框就空着，接着打算新的；失焦还空着才填回缺省', async (p, dflt) => {
    const five = { ...FULL, hold: { for_s: 300, clear_after_s: 300 }, conditions: { op: 'and', items: [...FULL.conditions.items.slice(0, 2), { type: 'fresh', devices: ['$target'], within_s: 300 }] } }, get = () => p.split('.').reduce((o, k) => o[k], sent())
    rule = R({ draft: draft(five) }); await open(); const el = at(p); await type(el, ''); await wait(800); expect([el.value, get()]).toEqual(['', null]); await type(el, el.value + '1'); await wait(800); expect([el.value, get()]).toEqual(['1', 60])
    await type(el, ''); await type(el, '', 'change'); await wait(800); const s0 = p === 'hold.for_s' ? 0 : dflt; expect([el.value, get()]).toEqual([String(s0), s0 * 60])
  })
  test('时长没写的照缺省显示，不因此算改过', async () => { rule = R({ draft: draft({ ...FULL, hold: {} }) }); await open(); expect([at('hold.for_s').value, at('hold.clear_after_s').value]).toEqual(['0', '2']); await wait(60000); expect(api.saveRuleDraft).not.toHaveBeenCalled() })
  test('平均值、指定读数：能改回一般的', async () => {
    await open(); await click(at('trigger.window_s')); await click(at('conditions.items.1.items.0.window_s')); await wait(800)
    expect([$('trigger-avg'), $('leaf-avg')]).toEqual([null, null]); expect(sent().trigger).toEqual({ type: 'threshold', targets: [1], key: 'p_outlet', op: '<', value: 0.6, clear: 0.62 }); expect(sent().conditions.items[1].items[0]).toEqual({ type: 'compare', device: 1, key: 'temp', op: '>', value: 40 })
    w.unmount(); rule = R({ draft: draft({ ...FULL, trigger: { type: 'data_gap', targets: [1], gap_s: 600, keys: ['temp'] } }) }); await open(); await click(at('trigger.keys')); await wait(800); expect(sent().trigger).toEqual({ type: 'data_gap', targets: [1], gap_s: 600 })
  })
  // 后端 rule_schema.py 会给的路径，各种规则一条条点「去改」：都要落到那一格，没有那一格的落到它所在的那一块
  const C0 = 'conditions.items.0', C1 = 'conditions.items.1', SAME = (...a) => a.map((p) => [p, p])
  const leafs = { compare: { type: 'compare', device: 1, key: 'temp', op: '>', value: 1, agg: 'avg', window_s: 60 }, period: { type: 'period', days: 'all', during: ['08:00', '09:00'] }, state: { type: 'state', device: 3, is: 'running' }, fresh: { type: 'fresh', devices: [1], within_s: 60 } }
  test.each([
    ['threshold', FULL.trigger, leafs.compare, [...SAME('trigger.type', 'trigger.targets', 'trigger.key', 'trigger.op', 'trigger.value', 'trigger.clear', 'trigger.window_s'), ['trigger.agg', 'trigger'], ['trigger.foo', 'trigger'], ...['type', 'device', 'key', 'op', 'value', 'window_s'].map((k) => [`${C0}.${k}`, `${C0}.${k}`]), [`${C0}.foo`, C0]]],
    ['schedule 一段时间', { type: 'schedule', days: 'all', during: ['08:00', '09:00'] }, leafs.period, [...SAME('trigger.days', 'trigger.during', `${C0}.days`, `${C0}.during`), ['trigger.calendar', 'trigger'], [`${C0}.calendar`, C0]]],
    ['schedule 几点', { type: 'schedule', days: 'all', at: '08:00' }, leafs.state, [...SAME('trigger.at', `${C0}.device`, `${C0}.is`), ['trigger.during', 'trigger']]],
    ['state_change', { type: 'state_change', targets: [3], to: 'fault' }, leafs.fresh, SAME('trigger.to', `${C0}.devices`, `${C0}.within_s`, `${C0}.type`)],
    ['data_gap', { type: 'data_gap', targets: [1], gap_s: 600, keys: ['temp'] }, leafs.state, [...SAME('trigger.gap_s', 'trigger.keys', 'hold.for_s', 'hold.clear_after_s', 'hold', 'conditions', C1, `${C1}.items.0.type`, 'actions', 'actions.1.severity', 'actions.1.title'),
      ['conditions.op', 'conditions'], [`${C1}.op`, C1], [`${C1}.items`, C1], ['actions.0.channel_ids', 'actions'], ['actions.1.type', 'actions'], ['hold.foo', 'hold']]],
  ])('「去改」落得到地方：%s', async (_, trigger, x, paths) => {
    Element.prototype.scrollIntoView = vi.fn(); issues = paths.map(([path]) => ({ level: 'error', code: 'bad_value', msg: `错在 ${path}`, path }))
    rule = R({ draft: draft({ ...FULL, trigger, conditions: { op: 'and', items: [x, { op: 'or', items: [leafs.state] }] } }) }); await open(); const bs = $$('check-error').map((e) => e.querySelector('button'))
    for (const [i, [path, want]] of paths.entries()) { document.activeElement.blur(); await click(bs[i]); expect([path, document.activeElement.dataset.path]).toEqual([path, want]) }
  })
  test('页面上改不了的问题（格式版本）：只说，不给「去改」', async () => { issues = [{ level: 'error', code: 'bad_schema', msg: '认不出的规则格式', path: 'schema' }]; rule.draft = draft(FULL); await open(); expect($('check-error').querySelector('button')).toBeNull() })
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
  const clash = () => Object.assign(new ApiError(409, 'x', 'draft_conflict', undefined, undefined, { draft_rev: 9, by: '陈工', at: AT }))
  test('冲突：停下自动保存，让人选；用我的 = 带对方的 rev 覆盖', async () => {
    await open(); api.saveRuleDraft.mockRejectedValueOnce(clash()); await type(at('trigger.value'), '0.5'); await wait(800)
    expect($('rule-conflict').textContent).toContain('陈工'); await type(at('trigger.value'), '0.45'); await wait(5000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1)
    await click($('conflict-mine')); expect([api.saveRuleDraft.mock.calls[1][2], sent().trigger.value]).toEqual([9, 0.45]); expect($('rule-conflict')?.dataset.state ?? 'closed').toBe('closed')
  })
  test('冲突：用对方的 = 重新读，我的丢掉', async () => {
    await open(); api.saveRuleDraft.mockRejectedValueOnce(clash()); await type(at('trigger.value'), '0.5'); await wait(800); rev = 9; rule = R({ draft: draft({ ...FULL, trigger: { ...FULL.trigger, value: 0.7 } }) })
    await click($('conflict-theirs')); expect(at('trigger.value').value).toBe('0.7'); await wait(5000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1)
  })
  test('冲突：用我的时对方又改了 → 再问一次，带新的 rev；这中间不自动存', async () => {
    const again = clash(); again.info = { draft_rev: 12, by: '李工', at: null }
    await open(); api.saveRuleDraft.mockRejectedValueOnce(clash()).mockRejectedValueOnce(again); await type(at('trigger.value'), '0.5'); await wait(800); await click($('conflict-mine'))
    expect($('rule-conflict').dataset.state).toBe('open'); expect($('rule-conflict').textContent).toContain('李工'); await wait(5000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(2)
    await click($('conflict-mine')); expect([api.saveRuleDraft.mock.calls[2][2], sent().trigger.value]).toEqual([12, 0.5]); expect($('rule-state').textContent).toContain('草稿已保存')
  })
  test('还在存就换规则、离开：等这次存完才走；新规则用自己的 rev，不受上一条影响', async () => {
    const slow = () => { let go; api.saveRuleDraft.mockImplementationOnce((s, r, v, c) => new Promise((res) => { go = () => res({ ...draft(c), rev: v + 1 }) })); return () => go() }
    await open(); let go = slow(); await type(at('trigger.value'), '0.5'); await wait(800); rule = R({ id: 8, name: '第二条', draft: { ...draft(FULL), rev: 30 } })
    router.push('/projects/9/automation/rules/8'); await settle(); expect([$('rule-name').textContent, api.rule.mock.calls.length]).toEqual(['压力偏低', 1]); go(); await settle(); expect($('rule-name').textContent).toBe('第二条'); expect($('rule-sentence').textContent).toBe('草稿的话，严重')
    await wait(60000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1); await type(at('trigger.value'), '0.4'); await wait(800); expect(api.saveRuleDraft.mock.calls[1].slice(0, 3)).toEqual([9, 8, 30])
    go = slow(); await type(at('trigger.value'), '0.3'); await wait(800); router.push('/x'); await settle(); expect($('elsewhere')).toBeNull(); go(); await settle(); expect($('elsewhere')).not.toBeNull()
  })
  const eight = () => R({ id: 8, name: '第二条', draft: { ...draft(FULL), rev: 30 } }), v = (value) => ({ ...FULL, trigger: { ...FULL.trigger, value } })
  test('还在存就改回原样：存完后接着再存，不停在中间那一版', async () => {
    await open(); const s = hold('saveRuleDraft'); await type(at('trigger.value'), '0.5'); await wait(800); await type(at('trigger.value'), '0.6'); await s.ok({ ...draft(v(0.5)), rev: 5 }); await wait(800)
    expect([api.saveRuleDraft.mock.calls.length, sent().trigger.value, $('rule-state').textContent.trim()]).toEqual([2, 0.6, '草稿已保存 10:00']); await wait(60000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(2)
  })
  test('还在存就改回原样、再离开：补存完直接走，不问', async () => {
    const ask = vi.fn(() => true); window.confirm = ask; await open(); const s = hold('saveRuleDraft'); await type(at('trigger.value'), '0.5'); await wait(800); await type(at('trigger.value'), '0.6'); router.push('/x'); await settle()
    await s.ok({ ...draft(v(0.5)), rev: 5 }); expect([$('elsewhere') !== null, ask.mock.calls.length, api.saveRuleDraft.mock.calls.length, sent().trigger.value]).toEqual([true, 0, 2, 0.6])
  })
  test('「用我的覆盖」还没回就换了规则：成功、又冲突、断网晚到，都不碰新规则', async () => {
    window.confirm = () => true
    for (const end of [(s) => s.ok({ ...draft(FULL), rev: 10 }), (s) => s.no(clash()), (s) => s.no(new TypeError('x'))]) {
      api.saveRuleDraft.mockClear(); rule = R(); await open(); api.saveRuleDraft.mockRejectedValueOnce(clash()); await type(at('trigger.value'), '0.5'); await wait(800); const s = hold('saveRuleDraft'); await click($('conflict-mine'))
      rule = eight(); await router.push('/projects/9/automation/rules/8'); await settle(); await end(s); expect([$('rule-sentence').textContent, $('rule-state').textContent.trim(), $('rule-conflict')?.dataset.state ?? 'closed']).toEqual(['草稿的话，严重', '草稿已保存 10:00', 'closed'])
      await wait(60000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(2); api.saveRuleDraft.mockRejectedValueOnce(clash()); await type(at('trigger.value'), '0.4'); await wait(800); expect(api.saveRuleDraft.mock.calls.at(-1).slice(0, 3)).toEqual([9, 8, 30]); expect($('conflict-mine').disabled).toBe(false)
      w.unmount(); w = null; document.body.innerHTML = ''
    }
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
    await open(); api.renameRule.mockRejectedValueOnce(new ApiError(409, 'x', 'already_exists')); await click($('rule-rename')); await type($('rename-input'), ' 新\t名字 '); await click($('rename-ok'))
    expect($('rename-err').textContent).toContain('同名'); await click($('rename-ok')); expect(api.renameRule).toHaveBeenLastCalledWith(9, 7, '新 名字'); expect($('rule-name').textContent).toBe('新 名字'); expect(api.saveRuleDraft).not.toHaveBeenCalled()
  })
})

describe('改名、新建的其他情况', () => {
  test('空名、超长不发；没权限、断网说在弹窗里，名字还在', async () => {
    await open(); await click($('rule-rename')); await type($('rename-input'), '  '); expect($('rename-ok').disabled).toBe(true); await type($('rename-input'), '长'.repeat(61)); expect($('rename-err').textContent).toContain('60'); await click($('rename-ok')); expect(api.renameRule).not.toHaveBeenCalled()
    await type($('rename-input'), '新名'); for (const [e, say] of [[new ApiError(403, 'x'), '没有权限'], [new TypeError('x'), '网络']]) { api.renameRule.mockRejectedValueOnce(e); await click($('rename-ok')); expect($('rename-err').textContent).toContain(say); expect($('rename-input').value).toBe('新名') }
    expect($('rule-name').textContent).toBe('压力偏低')
  })
  test('改名还没回就换了规则：晚到的结果不改新规则的名字和弹窗', async () => {
    for (const ok of [true, false]) {
      let end; await open(); api.renameRule.mockImplementationOnce(() => new Promise((a, b) => { end = () => (ok ? a({ ...rule, name: '晚到' }) : b(new ApiError(403, 'x'))) })); await click($('rule-rename')); await type($('rename-input'), '晚到'); await click($('rename-ok'))
      rule = R({ id: 8, name: '第二条' }); await router.push('/projects/9/automation/rules/8'); await settle(); expect($('rename-dialog')?.dataset.state ?? 'closed').toBe('closed'); await click($('rule-rename')); end(); await settle(); expect([$('rule-name').textContent, $('rename-input').value, $('rename-err')]).toEqual(['第二条', '第二条', null]); w.unmount(); document.body.innerHTML = ''; rule = R()
    }
  })
})

describe('发布、丢弃、删除', () => {
  const after = () => R({ seq: 3, has_draft: false, draft: draft(null, { rev: 9, sentence: null, at: null, changes: null }), parts: [['第三版的话', '']] })
  const gone = (id) => expect($(id)?.dataset.state ?? 'closed').toBe('closed')
  const fresh = () => R({ seq: null, status: 'draft', content: null, parts: null, draft: draft(FULL, { changes: null }) })
  beforeEach(() => {
    api.publishRule = vi.fn(async () => ({ seq: 3, summary: '', issues: [], rule: after() }))
    api.discardRuleDraft = vi.fn(async () => R({ has_draft: false, draft: draft(null, { rev: 9, changes: null }) })); api.deleteRule = vi.fn(async () => ({ ok: true }))
  })

  test('草稿改了什么：逐条列；存完跟着服务端变；没有变化时不能发布', async () => {
    await open(); expect($$('change').map((e) => e.textContent.trim())).toEqual(['连续多久3 分钟 → 5 分钟', '新增条件1# 空压机正在运行', '去掉条件离线']); expect($('rule-about').textContent).toContain('改了 3 处')
    api.saveRuleDraft.mockImplementationOnce(async (a, b, v, c) => { rev = v + 1; return draft(c, { changes: [] }) }); await type(at('trigger.value'), '0.61'); expect($('rule-publish').disabled).toBe(false); await wait(800)
    expect($('rule-changes').textContent).toContain('没有变化'); expect($('rule-publish').disabled).toBe(true)
  })
  test('没有草稿：没有「改了什么」、没有丢弃、不能发布；从没发布过：只有删除', async () => {
    rule = R({ draft: draft(null, { changes: null }) }); await open(); expect([$('rule-changes'), $('rule-discard'), $('rule-delete'), $('rule-publish').disabled]).toEqual([null, null, null, true])
    w.unmount(); rule = fresh(); await open(); expect([$('rule-changes'), $('rule-discard'), $('rule-publish').disabled]).toEqual([null, null, false]); expect($('rule-delete')).not.toBeNull()
  })
  test('发布：先把没存的存掉，发的是存完的那一版；发完页面换成新版本', async () => {
    await open(); await type(at('trigger.value'), '0.5'); await click($('rule-publish')); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1)
    expect($('publish-dialog').textContent).toContain('发布为第 3 版'); expect($('publish-about').textContent).toContain('替换第 2 版'); expect($('publish-sentence').textContent).toBe('第 5 次')
    await type($('publish-note'), ' 太\t敏感 '); await click($('publish-ok')); expect(api.publishRule.mock.calls).toEqual([[9, 7, 5, expect.objectContaining({ status: 'enabled', seq: 2 }), '太 敏感']])
    gone('publish-dialog'); expect([$('rule-sentence').textContent, $('rule-has-draft'), $('rule-publish').disabled]).toEqual(['第三版的话', null, true]); expect(toast.success.mock.calls[0][0]).toContain('第 3 版')
    await type(at('trigger.value'), '0.4'); await wait(800); expect(api.saveRuleDraft.mock.calls.at(-1)[2]).toBe(9)
  })
  test('停用着的：说清会一起启用；第一次发布不说替换', async () => {
    rule = R({ status: 'disabled' }); await open(); await click($('rule-publish')); expect($('publish-about').textContent).toContain('一起启用')
    w.unmount(); rule = fresh(); await open(); await click($('rule-publish')); expect($('publish-about').textContent).toBe('发布后马上开始判断。')
  })
  test('有错、存不上、存完才发现有错：都不弹发布', async () => {
    rule = R({ draft: draft(FULL, { issues: [{ level: 'error', code: 'x', msg: 'm', path: 'trigger.value' }] }) }); await open(); expect($('rule-publish').disabled).toBe(true)
    w.unmount(); rule = R(); await open(); api.saveRuleDraft.mockRejectedValueOnce(new ApiError(403, 'x')); await type(at('trigger.value'), '0.5'); await click($('rule-publish')); expect($('publish-dialog')).toBeNull(); expect(toast.error).toHaveBeenCalled()
    Element.prototype.scrollIntoView = vi.fn(); issues = [{ level: 'error', code: 'bad_value', msg: '要填数字', path: 'trigger.value' }]; await type(at('trigger.value'), 'x'); await click($('rule-publish'))
    expect($('publish-dialog')).toBeNull(); expect(document.activeElement).toBe(at('trigger.value'))
  })
  test('发布失败：上限、断网 → 留在弹窗里说；设备刚没了 → 标出来；别人刚改过 → 冲突', async () => {
    const fail = (e) => api.publishRule.mockRejectedValueOnce(e)
    await open(); fail(new ApiError(409, '最多同时启用 200 条规则', 'rule_limit')); await click($('rule-publish')); await click($('publish-ok')); expect($('publish-err').textContent).toContain('200 条')
    fail(new TypeError('x')); await click($('publish-ok')); expect($('publish-err').textContent).toContain('网络')
    fail(new ApiError(422, 'x', 'rule_invalid', [{ level: 'error', code: 'device_gone', msg: '有 1 台设备已移出', path: 'trigger.targets' }])); await click($('publish-ok')); gone('publish-dialog'); expect($('check-error').textContent).toContain('已移出')
    await type(at('trigger.value'), '0.5'); await wait(800); fail(new ApiError(409, 'x', 'draft_conflict', undefined, undefined, { draft_rev: 9, by: '陈工', at: null })); await click($('rule-publish')); await click($('publish-ok'))
    expect($('rule-conflict').dataset.state).toBe('open'); expect($('rule-publish').disabled).toBe(true); await click($('conflict-mine')); expect(api.saveRuleDraft.mock.calls.at(-1)[2]).toBe(9)
  })
  test('丢弃：取消不动；确定后回到现行版本，没存的不再存', async () => {
    await open(); await click($('rule-discard')); await click([...$('rule-drop').querySelectorAll('button')].find((b) => b.textContent === '取消')); expect(api.discardRuleDraft).not.toHaveBeenCalled()
    await type(at('trigger.value'), '0.5'); await click($('rule-discard')); await click($('drop-ok')); expect(api.discardRuleDraft).toHaveBeenCalledWith(9, 7, 4)
    expect([at('trigger.value').value, $('rule-has-draft')]).toEqual(['0.6', null]); await wait(60000); expect(api.saveRuleDraft).not.toHaveBeenCalled()
  })
  // ---------- 结果晚到、别人刚改过 ----------
  const clash = () => new ApiError(409, 'x', 'draft_conflict', undefined, undefined, { draft_rev: 9, by: '陈工', at: null })
  const hold = (name) => { let a, b; api[name].mockImplementationOnce(() => new Promise((x, y) => { a = x; b = y })); return { ok: async (v) => { a(v); await settle() }, no: async (e) => { b(e); await settle() } } }
  const next = async () => { rule = R({ id: 8, name: '第二条', parts: [['八的话', '']], draft: { ...draft(FULL), rev: 30 } }); await router.push('/projects/9/automation/rules/8'); await settle(); expect($('rule-name').textContent).toBe('第二条') }
  const eight = () => expect([$('rule-name').textContent, $('rule-sentence').textContent, $$('check-error').length, $('rule-state').textContent.includes('别人'), $('rule-conflict')?.dataset.state ?? 'closed']).toEqual(['第二条', '草稿的话，严重', 0, false, 'closed'])
  test('发布还没回就换了规则：成功、有错、冲突晚到，都只提示那一条，不动新规则', async () => {
    for (const [how, say] of [[(h) => h.ok({ seq: 3, rule: after() }), '「压力偏低」已发布第 3 版'], [(h) => h.no(new ApiError(422, 'x', 'rule_invalid', [{ level: 'error', code: 'x', msg: '设备没了', path: 'trigger.targets' }])), '「压力偏低」没有发布：设备或读数变了'], [(h) => h.no(clash()), '「压力偏低」没有发布：别人刚改过草稿'], [(h) => h.no(new TypeError('x')), '「压力偏低」没有发布：请求没有发出去']]) {
      toast.success.mockReset(); toast.error.mockReset(); rule = R(); rev = 4; api.publishRule.mockClear(); await open(); const h = hold('publishRule'); await click($('rule-publish')); await click($('publish-ok')); expect(api.publishRule).toHaveBeenCalledTimes(1)
      await next(); gone('publish-dialog'); await click($('rule-publish')); const other = hold('publishRule'); await click($('publish-ok')); expect(api.publishRule.mock.calls[1].slice(0, 3)).toEqual([9, 8, 30])
      await how(h); eight(); expect([...toast.success.mock.calls, ...toast.error.mock.calls].flat()[0]).toContain(say); expect([$('publish-dialog').dataset.state, $('publish-ok').disabled, $('publish-err')]).toEqual(['open', true, null])   // 新规则自己的那次还在等
      await other.ok({ seq: 5, rule: R({ id: 8, name: '第二条', seq: 5, has_draft: false, draft: draft(null, { changes: null }) }) }); gone('publish-dialog'); expect($('rule-about').textContent).toContain('第 5 版')
      await wait(60000); expect(api.saveRuleDraft).not.toHaveBeenCalled(); w.unmount(); w = null; document.body.innerHTML = ''
    }
  })
  test('点了发布、还在存就换了规则：不在新规则上弹发布', async () => {
    await open(); const h = hold('saveRuleDraft'); await type(at('trigger.value'), '0.5'); await click($('rule-publish')); rule = R({ id: 8, name: '第二条' }); router.push('/projects/9/automation/rules/8'); await settle()
    await h.ok({ ...draft(FULL), rev: 5 }); expect($('rule-name').textContent).toBe('第二条'); gone('publish-dialog')
  })
  test('发布：别的 422 → 留在弹窗里说，改动还在', async () => {
    await open(); await click($('rule-publish')); for (const [e, say] of [[new ApiError(422, 'note: String should', 'validation_failed'), '不合要求']]) { api.publishRule.mockRejectedValueOnce(e); await click($('publish-ok')); expect($('publish-err').textContent).toContain(say); expect($('publish-ok').disabled).toBe(false) }
    expect(at('trigger.value').value).toBe('0.6')
  })
  test('确认框开着时别人停用了：没发布，关掉、说清、页面换成停用中；再点发布照新情况说，发的也是新情况', async () => {
    const off = () => api.publishRule.mockRejectedValueOnce(new ApiError(409, '规则刚被停用了，请刷新，看过现在的情况再发布', 'state_changed'))
    await open(); await click($('rule-publish')); expect($('publish-about').textContent).toContain('替换第 2 版'); rule = R({ status: 'disabled', disabled_reason: '大修' }); off(); await click($('publish-ok'))
    gone('publish-dialog'); expect(toast.error.mock.calls[0][0]).toBe('没有发布：规则刚被停用了，请刷新，看过现在的情况再发布。'); expect($('rule-about').textContent).toContain('停用中'); expect(at('trigger.value').value).toBe('0.6'); expect($('rule-conflict')?.dataset.state ?? 'closed').toBe('closed')
    await click($('rule-publish')); expect($('publish-about').textContent).toContain('一起启用'); await click($('publish-ok')); expect(api.publishRule.mock.calls.map((c) => [c[2], c[3].status, c[3].seq])).toEqual([[4, 'enabled', 2], [4, 'disabled', 2]])
    w.unmount(); rule = R(); await open(); await click($('rule-publish')); api.rule.mockRejectedValueOnce(new TypeError('x')); off(); await click($('publish-ok')); gone('publish-dialog'); expect($('rule-about').textContent).not.toContain('停用中'); expect($('rule-publish').disabled).toBe(false)
  })
  test('真的发出去的请求：看到的状态、版本就是弹窗里显示的那一份；被拒、重新读过之后带新的', async () => {
    const { api: real } = await vi.importActual('../src/admin/api.js'), calls = [], answers = []; api.publishRule = (...a) => real.publishRule(...a)
    vi.stubGlobal('fetch', vi.fn(async (url, init) => { calls.push([init.method, String(url), JSON.parse(init.body)]); const [status, body] = answers.shift() ?? [201, { seq: 1, summary: '', issues: [], rule: after() }]; return { ok: status < 400, status, headers: { get: () => 'application/json' }, json: async () => body } }))
    const last = () => calls.at(-1)[2]
    rule = fresh(); await open(); await click($('rule-publish')); await click($('publish-ok')); expect(calls[0][0]).toBe('POST'); expect(calls[0][1]).toContain('/admin/projects/9/automation/rules/7/publish'); expect(last()).toEqual({ draft_rev: 4, seen_status: 'draft', seen_seq: null, note: '' })
    w.unmount(); rule = R(); await open(); await click($('rule-publish')); expect($('publish-about').textContent).toContain('替换第 2 版'); await type($('publish-note'), '试试')
    rule = R({ status: 'disabled', seq: 3 }); answers.push([409, { detail: '规则刚被停用了', code: 'state_changed' }]); await click($('publish-ok')); expect(last()).toEqual({ draft_rev: 4, seen_status: 'enabled', seen_seq: 2, note: '试试' }); gone('publish-dialog')
    await click($('rule-publish')); expect($('publish-dialog').textContent).toContain('发布为第 4 版'); expect($('publish-about').textContent).toContain('一起启用'); await click($('publish-ok')); expect(last()).toEqual({ draft_rev: 4, seen_status: 'disabled', seen_seq: 3, note: '' })
    vi.unstubAllGlobals()
  })
  test('被拒后重新读得慢：别人又存了新草稿 → 不动；确认框已经又开了 → 框里的字不变，发的就是框里说的', async () => {
    const off = () => api.publishRule.mockRejectedValueOnce(new ApiError(409, '规则刚被停用了', 'state_changed'))
    await open(); await click($('rule-publish')); off(); let h = hold('rule'); await click($('publish-ok')); await h.ok(R({ status: 'disabled', draft: { ...draft(FULL), rev: 12 } })); expect($('rule-about').textContent).not.toContain('停用中')
    await click($('rule-publish')); off(); h = hold('rule'); await click($('publish-ok')); await click($('rule-publish')); await h.ok(R({ status: 'disabled' })); expect($('publish-about').textContent).toContain('替换第 2 版'); await click($('publish-ok')); expect(api.publishRule.mock.calls.at(-1)[3].status).toBe('enabled')
  })
  test('同上，重新读的时候又改了一处、又换了规则：都不动', async () => {
    const off = () => api.publishRule.mockRejectedValueOnce(new ApiError(409, '规则刚被停用了', 'state_changed')), no = R({ status: 'disabled' })
    await open(); await click($('rule-publish')); off(); let h = hold('rule'); await click($('publish-ok')); await type(at('trigger.value'), '0.5'); await h.ok(no); expect($('rule-about').textContent).not.toContain('停用中'); expect(at('trigger.value').value).toBe('0.5'); await wait(800); expect(sent().trigger.value).toBe(0.5)
    await click($('rule-publish')); off(); h = hold('rule'); await click($('publish-ok')); await next(); await h.ok(R({ status: 'disabled', draft: { ...draft(FULL), rev: 30 } })); eight(); expect($('rule-about').textContent).not.toContain('停用中')
  })
  test('丢弃、删除时别人刚改过：转成冲突让人选，内容还在，不自动存', async () => {
    for (const [f, b] of [['discardRuleDraft', 'rule-discard'], ['deleteRule', 'rule-delete']]) {
      rule = f === 'deleteRule' ? fresh() : R(); rev = 4; api.saveRuleDraft.mockClear(); await open(); await type(at('trigger.value'), '0.5'); api[f].mockRejectedValueOnce(clash()); await click($(b)); await click($('drop-ok'))
      gone('rule-drop'); expect($('rule-conflict').textContent).toContain('陈工'); expect(at('trigger.value').value).toBe('0.5'); await wait(60000); expect(api.saveRuleDraft).not.toHaveBeenCalled()
      await click($('conflict-mine')); expect(api.saveRuleDraft.mock.calls[0][2]).toBe(9); w.unmount(); w = null; document.body.innerHTML = ''
    }
  })
  test('还在存就丢弃：等它存完、拿新的 rev 去丢；丢的过程中切走标签页、换规则，都不再写回去', async () => {
    await open(); const s = hold('saveRuleDraft'); await type(at('trigger.value'), '0.5'); await wait(800); await type(at('trigger.value'), '0.4'); await click($('rule-discard')); await click($('drop-ok')); expect(api.discardRuleDraft).not.toHaveBeenCalled()
    const d = hold('discardRuleDraft'); await s.ok({ ...draft(FULL), rev: 5 }); expect(api.discardRuleDraft).toHaveBeenCalledWith(9, 7, 5)
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true); document.dispatchEvent(new Event('visibilitychange')); await settle(); await wait(60000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1)
    const asked = vi.fn(() => true); window.confirm = asked; await next(); expect(asked).not.toHaveBeenCalled(); await d.ok(R({ has_draft: false, draft: draft(null, { changes: null }) })); eight(); await wait(60000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1)
  })
  test('丢弃没成：没存的改动接着自动存；换了规则才失败的，提示是哪一条', async () => {
    await open(); await type(at('trigger.value'), '0.5'); api.discardRuleDraft.mockRejectedValueOnce(new TypeError('x')); await click($('rule-discard')); await click($('drop-ok')); expect($('drop-err').textContent).toContain('网络'); expect($('drop-ok').disabled).toBe(false); await wait(800); expect(sent().trigger.value).toBe(0.5)
    const d = hold('discardRuleDraft'); await click($('drop-ok')); await next(); await d.no(new ApiError(403, 'x')); expect(toast.error.mock.calls.at(-1)[0]).toContain('「压力偏低」的草稿没有丢弃'); eight()
  })
  test('打开后别人停用了、发布了别的版本：点发布时重新读一遍，照现在的说', async () => {
    await open(); rule = R({ status: 'disabled', disabled_reason: '大修' }); await click($('rule-publish')); expect($('publish-about').textContent).toContain('一起启用'); expect($('rule-about').textContent).toContain('停用中')
    w.unmount(); rule = R(); await open(); api.saveRuleDraft.mockRejectedValueOnce(clash()); await type(at('trigger.value'), '0.5'); await wait(800); rule = { ...rule, seq: 3 }; await click($('conflict-mine')); await click($('rule-publish'))
    expect($('publish-dialog').textContent).toContain('发布为第 4 版'); expect($('publish-about').textContent).toContain('替换第 3 版')
  })
  test('点发布时重新读：草稿被别人改过 → 冲突；设备刚没了 → 标出来；读不到 → 说原因；没权限了 → 说；都不弹', async () => {
    Element.prototype.scrollIntoView = vi.fn(); const no = () => { gone('publish-dialog'); expect(api.publishRule).not.toHaveBeenCalled() }
    await open(); api.rule.mockRejectedValueOnce(new TypeError('x')); await click($('rule-publish')); no(); expect(toast.error.mock.calls[0][0]).toContain('网络'); expect($('rule-publish').disabled).toBe(false)
    api.rule.mockResolvedValueOnce(R({ can_edit: false, draft: null })); await click($('rule-publish')); no(); expect(toast.error.mock.calls[1][0]).toContain('没有权限')
    api.rule.mockResolvedValueOnce(R({ draft: draft(FULL, { issues: [{ level: 'error', code: 'device_gone', msg: '已移出', path: 'trigger.targets' }] }) })); await click($('rule-publish')); no(); expect($('check-error').textContent).toContain('已移出'); expect(document.activeElement).toBe(at('trigger.targets'))
    w.unmount(); await open(); api.rule.mockResolvedValueOnce(R({ draft: draft(FULL, { rev: 12, by: '李工' }) })); await click($('rule-publish')); no(); expect($('rule-conflict').textContent).toContain('李工'); await click($('conflict-mine')); expect(api.saveRuleDraft.mock.calls[0][2]).toBe(12)
  })
  test('重新读的时候又改了、又换了规则：不弹；改动照样自动存', async () => {
    await open(); let h = hold('rule'); await click($('rule-publish')); expect($('rule-publish').disabled).toBe(true); await type(at('trigger.value'), '0.5'); await h.ok(R()); gone('publish-dialog'); expect(toast.warning).toHaveBeenCalled(); await wait(800); expect(sent().trigger.value).toBe(0.5)
    h = hold('rule'); await click($('rule-publish')); await next(); await h.ok(R()); gone('publish-dialog'); eight(); expect($('rule-publish').disabled).toBe(false)
  })
  test('重新读得慢，其间又改了、还自动存完了：是自己改的，不说别人刚改过', async () => {
    await open(); const h = hold('rule'); await click($('rule-publish')); await type(at('trigger.value'), '0.5'); await wait(800); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1); await h.ok(R()); gone('publish-dialog'); gone('rule-conflict'); expect(toast.warning).toHaveBeenCalled(); await click($('rule-publish')); expect($('publish-dialog').dataset.state).toBe('open')
  })
  test('没权限存、点了发布：说一声，不再自己接着试', async () => {
    await open(); api.saveRuleDraft.mockRejectedValue(Object.assign(new Error('x'), { status: 403 })); await type(at('trigger.value'), '0.5'); await wait(800); await click($('rule-publish')); gone('publish-dialog'); const n = api.saveRuleDraft.mock.calls.length; await wait(60000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(n)
  })
  test('点了发布、还在存又改了一下：这次不弹，改动接着自动存；选「不离开」也一样', async () => {
    await open(); const s = hold('saveRuleDraft'); await type(at('trigger.value'), '0.5'); await click($('rule-publish')); await type(at('trigger.value'), '0.4'); await s.ok({ ...draft(FULL), rev: 5 }); gone('publish-dialog'); expect(toast.error).toHaveBeenCalled()
    await wait(800); expect(sent().trigger.value).toBe(0.4); expect($('rule-state').textContent).toContain('草稿已保存')
    window.confirm = () => false; api.saveRuleDraft.mockRejectedValueOnce(new TypeError('x')); await type(at('trigger.value'), '0.3'); await router.push('/x'); await settle(); expect($('elsewhere')).toBeNull(); await wait(2000); expect(sent().trigger.value).toBe(0.3); expect($('rule-state').textContent).toContain('草稿已保存')
  })
  test('还在存（后面还排着一次）就确认丢弃、再换规则：照样丢掉那一条并说一声；新规则的内容、rev、状态都不受影响', async () => {
    const start = async () => { rule = R(); rev = 4; api.saveRuleDraft.mockClear(); api.discardRuleDraft.mockClear(); await open(); const s = hold('saveRuleDraft'); await type(at('trigger.value'), '0.5'); await wait(800); await type(at('trigger.value'), '0.4'); await wait(800); await click($('rule-discard')); await click($('drop-ok')); await next(); return s }
    const end = async () => { eight(); await wait(60000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1); await type(at('trigger.value'), '0.3'); await wait(800); expect(api.saveRuleDraft.mock.calls[1].slice(0, 3)).toEqual([9, 8, 30]); w.unmount(); w = null; document.body.innerHTML = '' }
    let s = await start(); await s.ok({ ...draft(FULL), rev: 5 }); expect(api.discardRuleDraft.mock.calls).toEqual([[9, 7, 5]]); expect(toast.success.mock.calls.at(-1)[0]).toBe('「压力偏低」的草稿已丢弃'); await end()
    s = await start(); api.discardRuleDraft.mockRejectedValueOnce(clash()); await s.no(clash()); expect(toast.error.mock.calls.at(-1)[0]).toContain('「压力偏低」的草稿没有丢弃：别人刚改过'); await end()
  })
  test('上一条还在等（丢弃、发布都在等那次保存）时换规则，新规则已经改了一处：晚到的不打断它的自动保存，也不多存', async () => {
    for (const both of [false, true]) {
      rule = R(); rev = 4; api.saveRuleDraft.mockClear(); await open(); const s = hold('saveRuleDraft'); await type(at('trigger.value'), '0.5'); await wait(800); if (both) await click($('rule-publish')); await click($('rule-discard')); await click($('drop-ok')); await next()
      await type(at('trigger.value'), '0.3'); await wait(400); await s.ok({ ...draft(FULL), rev: 5 }); expect(api.saveRuleDraft).toHaveBeenCalledTimes(1)
      await wait(400); expect(api.saveRuleDraft.mock.calls[1]?.slice(0, 3)).toEqual([9, 8, 30]); expect(sent().trigger.value).toBe(0.3); await wait(60000); expect(api.saveRuleDraft).toHaveBeenCalledTimes(2); gone('publish-dialog'); w.unmount(); w = null; document.body.innerHTML = ''
    }
  })
  test('删除草稿：别人刚发布了 → 说原因；删完回列表，不问「有改动没存」', async () => {
    rule = fresh(); await open(); api.deleteRule.mockRejectedValueOnce(new ApiError(409, '发布过的规则不能删除，不要了就停用', 'conflict')); await click($('rule-delete')); expect($('rule-drop').textContent).toContain('不能恢复')
    await click($('drop-ok')); expect($('drop-err').textContent).toContain('不能删除')
    const ask = vi.fn(); window.confirm = ask; await type(at('trigger.value'), '0.5'); await click($('drop-ok')); expect(api.deleteRule).toHaveBeenLastCalledWith(9, 7, 4)
    expect(router.currentRoute.value.fullPath).toBe('/projects/9?tab=automation'); expect([ask.mock.calls.length, api.saveRuleDraft.mock.calls.length]).toEqual([0, 0])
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
  test('新建还没回就去了别处：建好也不把人拽过来', async () => { await tab([]); const c = hold('createRule'); await click($('start-threshold')); w.unmount(); w = null; await router.push('/elsewhere'); await c.ok({ id: 88 }); expect(router.currentRoute.value.path).toBe('/elsewhere') })
  test('建不成：说原因，留在列表', async () => {
    await tab([R()]); api.createRule.mockRejectedValue(new ApiError(403, 'x')); await click($('rule-new')); expect(api.createRule).toHaveBeenCalledTimes(1); expect(toast.error.mock.calls[0][0]).toContain('没有权限'); expect(router.currentRoute.value.path).toBe('/')
    api.createRule.mockRejectedValue(new TypeError('x')); await click($('rule-new')); expect(api.createRule).toHaveBeenCalledTimes(2); expect(toast.error.mock.calls[1][0]).toContain('网络'); expect($('rule-new').disabled).toBe(false)
  })
  test('有草稿叫「继续改」，点了进那一条；只读角色没有这些按钮', async () => {
    await tab([R(), R({ id: 8, has_draft: false })]); expect($$('rule-edit').map((b) => b.textContent.trim())).toEqual(['继续改', '修改']); await click($$('rule-edit')[1]); expect(router.currentRoute.value.path).toBe('/projects/9/automation/rules/8')
    w.unmount(); await tab([R()], false); expect([$('rule-edit'), $('rule-card-edit'), $('rule-new')]).toEqual([null, null, null]); w.unmount(); await tab([], false); expect([$('rule-new'), $('start-threshold')]).toEqual([null, null])
  })
  test.each(CHANGES.map((x) => [x.what, x]))('假数据接口列的改动和真接口一样：%s', (_, x) => { expect(diff(x.old, x.new)).toEqual(x.want) })
  test('假数据接口：只改级别也算改了，搭建页能发布', async () => {
    vi.stubGlobal('localStorage', { getItem: (k) => (k === 'newco.mockAutomation' ? '1' : null) }); const me = { scopes: [{ kind: 'platform' }], caps: { automation: { access: 'rw' } } }, B = '/admin/projects/21/automation', call = (m, p, b) => mockAdmin(m, B + p, b, me).json
    const { id } = call('GET', '/rules').items.find((r) => r.name === '电表数据中断'), one = call('GET', `/rules/${id}`), c = { ...one.content, actions: [{ type: 'alarm', severity: 'critical' }] }
    expect(call('PUT', `/rules/${id}/draft`, { draft_rev: one.draft.rev, content: c }).changes).toEqual([['级别', '警告', '严重']]); rule = call('GET', `/rules/${id}`); vi.unstubAllGlobals(); await open(); expect($('rule-changes').textContent).toContain('警告 → 严重'); expect($('rule-publish').disabled).toBe(false)
  })
  test('假数据接口：存草稿、冲突、建、改名走得通', () => {
    vi.stubGlobal('localStorage', { getItem: (k) => (k === 'newco.mockAutomation' ? '1' : null) }); const me = { scopes: [{ kind: 'platform' }], caps: { automation: { access: 'rw' } } }, B = '/admin/projects/21/automation', call = (m, p, b) => mockAdmin(m, B + p, b, me)
    const list = call('GET', '/rules').json; expect(list.items[0]).not.toHaveProperty('draft'); const id = list.items[0].id, one = call('GET', `/rules/${id}`).json; expect(one.draft.issues).toEqual([]); expect(one.draft.sentence.at(-2)).toEqual(['严重级告警', 'critical'])
    expect(one.draft.changes.map(([k]) => k)).toEqual(['新增条件', '连续多久'])
    expect(call('PUT', `/rules/${id}/draft`, { draft_rev: 1, content: one.draft.content }).json.rev).toBe(2); expect(call('PUT', `/rules/${id}/draft`, { draft_rev: 1, content: {} }).json.code).toBe('draft_conflict')
    const pub = (seen_status, seen_seq) => call('POST', `/rules/${id}/publish`, { draft_rev: 2, seen_status, seen_seq, note: '' }), said = (...l) => l.map((x) => [x.status, x.json.code]); expect(said(pub('disabled', 2), pub('enabled', 1), pub('enabled', 2 ** 31 - 1))).toEqual(Array(3).fill([409, 'state_changed']))
    expect(said(pub(), pub('enabled'), pub(undefined, 2), pub('zz', 2), pub('enabled', 0), pub('enabled', 1.5), pub('enabled', 2 ** 31))).toEqual(Array(7).fill([422, 'validation_failed']))
    expect(pub('enabled', 2).json).toMatchObject({ seq: 3, rule: { has_draft: false, draft: { rev: 3, changes: null } } }); expect(call('DELETE', `/rules/${id}?draft_rev=3`).status).toBe(409)
    expect(call('PUT', `/rules/${id}/draft`, { draft_rev: 3, content: {} }).json.changes).toBeNull(); expect(call('DELETE', `/rules/${id}/draft?draft_rev=4`).json.draft.content).toBeNull()
    expect(call('POST', '/rules', { name: '新规则', content: blank() }).status).toBe(201); expect(call('POST', '/rules', { name: '新规则' }).json.code).toBe('already_exists'); expect(call('PATCH', `/rules/${id}`, { name: '新规则' }).status).toBe(409); expect(call('GET', '/library').json.devices.length).toBeGreaterThan(1); vi.unstubAllGlobals()
  })
})
