// P2-13a 看板 AI 问答抽屉（假接口，不调模型）：开关关 / 非平台管理员时什么都不渲染；只显示当前一步；need_pick 点选后带 pick_from 重问；
// 来源一行、默认收着；failed / refused / 429 固定说明，不显示原始错误；轮询 1 秒一次、最多 240 秒、关抽屉停。
import { test, expect, beforeEach, afterEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

const srv = vi.hoisted(() => ({ go: [], posts: [], gets: [], reply: null, postErr: null, seq: 100 }))
vi.mock('vue-router', async (orig) => ({ ...(await orig()), useRouter: () => ({ push: (to) => srv.go.push(to) }) }))
vi.mock('../src/api/client.js', async (orig) => ({
  ...(await orig()),
  postAiChat: async (site, body) => {
    srv.posts.push({ site, body })
    const created = new Date().toISOString()   // 后端收到请求、建行的时刻（假时钟）
    if (srv.hold) { const h = srv.hold; srv.hold = null; await h }
    if (srv.postErr) throw srv.postErr
    return { id: ++srv.seq, status: 'queued', created_at: srv.noCreated ? undefined : created }
  },
  uploadAiFile: async () => srv.upload.shift()(),
  getAiChat: async (site, id) => {
    srv.gets.push({ site, id })
    return srv.reply(id, srv.gets.filter((g) => g.id === id).length)
  },
}))
const { stations, stationId } = await import('../src/store.js')
const { default: AiChat } = await import('../src/components/ai/AiChat.vue')
const { WAIT_TEXT, REFUSED_TEXT, FAIL_TEXT, SCOPE_TEXT, USER_DAILY_TEXT, PICK_NEAR_TEXT, pickRows } = await import('../src/components/ai/chat.js')

const STEPS = ['正在识别问题', '正在找设备', '正在查「1 号空压机（ac-01）」的数据', '正在汇总', '正在生成回答']
const ST = (extra) => ({ default_station_id: 1, stations: [{ id: 1, code: 'st-a' }, { id: 2, code: 'st-b' }], ...extra })
const base = (id, n, extra = {}) => ({ id, status: 'running', steps: STEPS.slice(0, n).map((text) => ({ at: '2026-12-11T10:00:01+08:00', text })),
  answer: null, candidates: null, sources: [], fail_reason: null, error: null, ...extra })

let w, animate
const settle = async () => { for (let i = 0; i < 4; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
const tick = async (ms) => { await vi.advanceTimersByTimeAsync(ms); await settle() }
async function setup(extra = { ai_chat: true }) {
  stations.value = ST(extra); stationId.value = 1
  w = mount(AiChat, { attachTo: document.body }); await settle()
}
async function openAndAsk(q = '3 号车间空压机昨天用了多少电') {
  $('[data-testid=ai-chat-open]').click(); await settle()
  const ta = $('[data-testid=ai-chat-input]')
  ta.value = q; ta.dispatchEvent(new Event('input')); await settle()
  $('[data-testid=ai-chat-send]').click(); await settle()
}
beforeEach(() => {
  animate = Element.prototype.animate; Element.prototype.animate = undefined   // 同 sheet-motion：motion 走 JS 动画
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
  Object.assign(srv, { go: [], posts: [], gets: [], postErr: null, hold: null, noCreated: false, seq: 100, reply: (id, n) => base(id, n) })
})
afterEach(() => {
  w?.unmount(); w = null; document.body.innerHTML = ''
  vi.useRealTimers(); Element.prototype.animate = animate
  stations.value = null; stationId.value = null
})

test('后端给了模型的思考文字：过程里多一段「思考过程」，默认收着，点开是纯文本；没给就没有这一段', async () => {
  let thinking = '先看 1# 的功率\n<b>再比</b>昨天'
  srv.reply = (id) => base(id, 5, { status: 'done', finished_at: '2026-12-11T10:00:09+08:00', answer: '功率 39.4 kW。', thinking })
  await setup(); await openAndAsk(); await tick(1000)
  expect(document.body.textContent).not.toContain('思考过程')            // 过程收着时不露
  $('[data-testid=ai-chat-process-toggle]').click(); await settle()
  expect($('[data-testid=ai-chat-thinking]').textContent.trim()).toBe('思考过程')
  $('[data-testid=ai-chat-thinking-toggle]').click(); await settle()
  expect($('[data-testid=ai-chat-thinking] p').textContent).toBe(thinking)
  expect($('[data-testid=ai-chat-thinking] b')).toBeNull()
  expect($('[data-testid=ai-chat-answer]').textContent).not.toContain('再比')
  for (thinking of [undefined, null, '  ', { a: 1 }]) {
    w.unmount(); document.body.innerHTML = ''; srv.gets = []
    await setup(); await openAndAsk(); await tick(1000)
    $('[data-testid=ai-chat-process-toggle]').click(); await settle()
    expect($$('[data-testid=ai-chat-steps] li')).toHaveLength(5)
    expect($('[data-testid=ai-chat-thinking]')).toBeNull()
  }
})

test('来源：全站测点的名称自己带「全站」时不重复写', () => {
  expect(C.sourceItems({ items: [{ device: null, name: '全站总功率' }, { device: null, name: '储气罐压力' }, { device: '1#（c1）', name: '功率' }] }).map((x) => x.name))
    .toEqual(['全站总功率', '全站 储气罐压力', '1#（c1） 功率'])
})

test.each([[{}], [{ ai_chat: false }], [{ ai_chat: 'true' }], [{ ai_chat: 1 }]])('开关关 / 非平台管理员（%o）：什么都不渲染，也不发请求', async (extra) => {
  await setup(extra)
  expect(w.html()).toBe("<!--v-if-->")   // 钉住：开关关时看板上只多一个空注释节点，什么都不显示
  expect(document.body.textContent).not.toContain('AI')
  expect(srv.posts.length + srv.gets.length).toBe(0)
})

test('只认 ai_chat === true：出按钮；问一句 → 过程只有一行、原地换字 → done，过程和来源各收成一行，不显示模型原始内容', async () => {
  srv.reply = (id, n) => (n < 6 ? base(id, n) : base(id, 5, { status: 'done', finished_at: '2026-12-11T10:00:01+08:00', answer: '1 号空压机（ac-01）昨天用电 1,286 kWh。',
    sources: [{ label: '历史数据', devices: ['1 号空压机（ac-01）'], points: ['ac-01:energy_kwh'], start: '2026-12-10 00:00', end: '2026-12-11 00:00' }],
    tools: [{ name: 'get_history', args: { thinking: '模型原始思考XYZ' } }] }))
  await setup()
  expect($('[data-testid=ai-chat-open]').textContent).toContain('问 AI')
  await openAndAsk()
  expect(srv.posts).toHaveLength(1)
  expect(srv.posts[0].site).toBe('st-a')
  expect(srv.posts[0].body).toMatchObject({ question: '3 号车间空压机昨天用了多少电' })
  expect(srv.posts[0].body.session_id).toMatch(/^[A-Za-z0-9_-]{1,64}$/)
  for (let n = 1; n <= 5; n++) {
    expect($$('[data-testid=ai-chat-live]')).toHaveLength(1)
    expect($('[data-testid=ai-chat-live] [role=status]').textContent).toBe(STEPS[n - 1])
    await tick(1000)
  }
  expect($('[data-testid=ai-chat-turn]').dataset.status).toBe('done')
  expect($('[data-testid=ai-chat-answer]').textContent).toBe('1 号空压机（ac-01）昨天用电 1,286 kWh。')
  expect($('[data-testid=ai-chat-live]')).toBeNull()
  expect($('[data-testid=ai-chat-process]').textContent).toContain('查了 1 台设备、1 个测点 · ')
  expect($('[data-testid=ai-chat-steps]')).toBeNull()                 // 默认收着
  expect($('[data-testid=ai-chat-sources]').textContent).toBe('来源 1 项')
  $('[data-testid=ai-chat-process-toggle]').click(); $('[data-testid=ai-chat-sources-toggle]').click(); await settle()
  expect($$('[data-testid=ai-chat-steps] li').map((li) => li.textContent)).toEqual(['识别问题', '找设备', '查「1 号空压机（ac-01）」的数据', '汇总', '生成回答'])
  expect($('[data-testid=ai-source]').textContent).toContain('历史数据 · 12-10 全天')
  expect($('[data-testid=ai-source]').textContent).toContain('1 号空压机（ac-01） · 1 个测点')   // 后端没给 items：不显示测点编号
  expect(document.body.textContent).not.toContain('ac-01:energy_kwh')
  expect(document.body.textContent).not.toContain('模型原始思考')
  const n = srv.gets.length
  await tick(5000)
  expect(srv.gets.length).toBe(n)   // 结束后不再轮询
})

test('need_pick：候选显示名称（位号）、区域、类型；点选后带 pick_from 和 picked_device_id 用原问题重问', async () => {
  const cands = [{ device_id: 11, code: 'ac-01', name: '1 号空压机', type_name: '空压机', area: ['3 号车间'], score: 0.8, term: '空压机' },
    { device_id: 12, code: 'ac-02', name: '2 号空压机', type_name: '空压机', area: ['动力站', '北区'], score: 0.79, term: '空压机' }]
  srv.reply = (id, n) => (id === 101 ? base(id, 2, { status: 'need_pick', answer: '后端句子', candidates: cands }) : base(id, Math.min(n, 3)))
  await setup()
  await openAndAsk('空压机昨天怎么样')
  await tick(1000)
  const items = $$('[data-testid=ai-chat-candidates] button')
  expect(items.map((b) => b.textContent)).toEqual(['1 号空压机（ac-01）3 号车间 · 空压机', '2 号空压机（ac-02）动力站 / 北区 · 空压机'])
  expect($('[data-testid=ai-chat-answer]').textContent).toBe('找到几台可能的设备，请点选你问的是哪一台')
  $('[data-testid=ai-pick-12]').click(); await settle()
  expect(srv.posts[1].body).toMatchObject({ question: '空压机昨天怎么样', pick_from: 101, picked_device_id: 12, session_id: srv.posts[0].body.session_id })
  expect($$('[data-testid=ai-chat-candidates] button').every((b) => b.disabled)).toBe(true)
  expect($$('[data-testid=ai-chat-turn]')[1].querySelector('[data-testid=ai-chat-question]').textContent).toBe('2 号空压机（ac-02）')
})

test('need_pick：同名的候选把区域提到第一行；没有完全对得上的给另一句说明（只认固定句）', async () => {
  const c = (id, code, name, area, type_name = '电表') => ({ device_id: id, code, name, type_name, area })
  srv.reply = (id) => base(id, 2, { status: 'need_pick', answer: PICK_NEAR_TEXT, candidates: [c(1, 'm1', '照明电表', ['1号楼']), c(2, 'm2', '照明电表', ['2号楼']), c(3, 'm3', '总电表', [])] })
  await setup(); await openAndAsk(); await tick(1000)
  expect($('[data-testid=ai-chat-answer]').textContent).toBe(PICK_NEAR_TEXT)
  expect($$('[data-testid=ai-chat-candidates] button').map((b) => b.textContent)).toEqual(['照明电表 · 1号楼（m1）1号楼 · 电表', '照明电表 · 2号楼（m2）2号楼 · 电表', '总电表（m3）未分区域 · 电表'])
  expect(pickRows([c(1, 'c1', '1# 空压机（GA37）', ['南'], '空压机'), c(2, 'c2', '1号空压机（GA37）', ['北'], '空压机')]).map((x) => x.title)).toEqual(['1# 空压机（GA37） · 南（c1）', '1号空压机（GA37） · 北（c2）'])
  expect(pickRows([c(1, 'x1', '1号', ['南'], '空压机'), c(2, 'x2', '1号', ['南'], '水泵')]).map((x) => x.title)).toEqual(['1号 · 空压机（x1）', '1号 · 水泵（x2）'])
  const sub = '未分区域 · 电表 · 名称相同，看位号区分'
  expect(pickRows([c(1, 'x1', '电表', []), c(2, 'x2', '电表', [])])).toEqual([{ title: '电表（x1）', sub }, { title: '电表（x2）', sub }])
})

test('need_pick 没有候选：固定句「没有找到」', async () => {
  srv.reply = (id) => base(id, 2, { status: 'need_pick', answer: 'x', candidates: [] })
  await setup(); await openAndAsk(); await tick(1000)
  expect($('[data-testid=ai-chat-answer]').textContent).toContain('本站没有找到你说的设备')
  expect($('[data-testid=ai-chat-candidates]')).toBeNull()
})

test.each([
  [{ status: 'failed', fail_reason: 'internal', error: 'psycopg.OperationalError: connection to st-other failed' }, FAIL_TEXT.internal],
  [{ status: 'failed', fail_reason: 'timeout', error: 'x' }, FAIL_TEXT.timeout],
  [{ status: 'failed', fail_reason: 'something_new', error: 'Traceback (most recent call last)' }, FAIL_TEXT.internal],
  [{ status: 'refused', answer: '费用到了 st-other' }, REFUSED_TEXT],
  [{ status: 'refused', refuse_reason: 'cost_cap', answer: 'x' }, REFUSED_TEXT],
  [{ status: 'refused', refuse_reason: 'out_of_scope', answer: 'st-other' }, SCOPE_TEXT],
])('结束说明用固定句，不显示原始错误（%o）', async (extra, want) => {
  srv.reply = (id) => base(id, 3, extra)
  await setup(); await openAndAsk(); await tick(1000)
  expect($('[data-testid=ai-chat-note]').textContent).toBe(want)
  expect(document.body.textContent).not.toMatch(/psycopg|Traceback|st-other/)
  expect($('[data-testid=ai-chat-answer]')).toBeNull()
})

test.each([
  [{ status: 429, code: 'rate_limited', retryAfter: 42 }, '问得太快了，请 42 秒后再问'],
  [{ status: 429, code: 'rate_limited' }, '问得太快了，请稍后再问'],
  [{ status: 429, code: 'daily_quota_exceeded', retryAfter: 30000 }, REFUSED_TEXT],
  [{ status: 429, code: 'user_daily_limit', retryAfter: 30000 }, USER_DAILY_TEXT],
  [{ status: 403, code: 'forbidden' }, 'AI 问答目前不可用（未开启或没有权限）'],
  [{ status: 500 }, '提交失败，请稍后再问'],
])('建任务出错（%o）：友好提示，不轮询，可以再问', async (err, want) => {
  srv.postErr = Object.assign(new Error('HTTP raw detail'), err)
  await setup(); await openAndAsk()
  expect($('[data-testid=ai-chat-note]').textContent).toBe(want)
  expect(document.body.textContent).not.toContain('raw detail')
  await tick(3000)
  expect(srv.gets).toHaveLength(0)
  expect($('[data-testid=ai-chat-input]').disabled).toBe(false)
})

test('关抽屉停轮询，重新打开接着轮询；建任务起 240 秒到了停下并提示', async () => {
  await setup(); await openAndAsk()
  await tick(3000)
  const n = srv.gets.length
  expect(n).toBeGreaterThanOrEqual(3)
  $('[data-slot=sheet-close]').click(); await settle()
  await tick(10_000)
  expect(srv.gets.length).toBe(n)
  $('[data-testid=ai-chat-open]').click(); await settle()
  await tick(2000)
  expect(srv.gets.length).toBeGreaterThan(n)
  await tick(240_000)
  const m = srv.gets.length
  expect(m).toBe(4 + 227)   // 1 秒一次：第 0–3 秒，关着的第 4–12 秒不取，重新打开后第 13–239 秒
  expect($('[data-testid=ai-chat-note]').textContent).toBe(WAIT_TEXT)
  await tick(10_000)
  expect(srv.gets.length).toBe(m)
  expect($('[data-testid=ai-chat-input]').disabled).toBe(false)
})

test('换站：清空对话、停轮询，新问题发到新站', async () => {
  await setup(); await openAndAsk(); await tick(1000)
  stationId.value = 2; await settle()
  const n = srv.gets.length
  await tick(5000)
  expect(srv.gets.length).toBe(n)
  expect($$('[data-testid=ai-chat-turn]')).toHaveLength(0)
  const ta = $('[data-testid=ai-chat-input]')
  ta.value = '今天怎么样'; ta.dispatchEvent(new Event('input')); await settle()
  $('[data-testid=ai-chat-send]').click(); await settle()
  expect(srv.posts.at(-1).site).toBe('st-b')
})

const C = await import('../src/components/ai/chat.js')
const NOW = Date.parse('2026-12-11T10:00:00+08:00')
test('来源的时间：整天、同一天、跨天、某一刻；带时区的按北京时间；不是今年带年份', () => {
  const T = (s) => C.sourceTime(s, NOW)
  expect(T({ start: '2026-12-10 00:00', end: '2026-12-11 00:00' })).toBe('12-10 全天')
  expect(T({ start: '2026-12-10 14:00', end: '2026-12-10 17:00' })).toBe('12-10 14:00–17:00')
  expect(T({ start: '2026-12-09 00:00', end: '2026-12-11 00:00' })).toBe('12-09 00:00 – 12-11 00:00')
  expect(T({ at: '2026-12-11T01:30:00+00:00' })).toBe('12-11 09:30')
  expect(T({ at: '2025-12-31 09:30' })).toBe('2025-12-31 09:30')
  expect(T({ label: '站点总览' })).toBe('')
})

test('来源的链接：曲线带准确起止和测点（最多 6 个、2 种单位）；电量去用能分析；告警按能盖住的天数；去不了的页不给', () => {
  const L = (s, can) => C.sourceLink(s, can, NOW)
  const day = { start: '2026-12-10 00:00', end: '2026-12-11 00:00' }
  expect(L({ label: '历史数据', points: ['a:p'], ...day }).to).toEqual({ path: '/history', query: { points: 'a:p', start: '1796832000000', end: '1796918400000' } })
  expect(L({ label: '实时数据', points: ['a:p'], at: '2026-12-11 09:30' }).to.query).toEqual({ points: 'a:p', range: '1h' })
  const old = Date.parse('2026-12-11T07:00:00+08:00')   // 一小时前的实时数据：前后各半小时，不是现在的「近 1 小时」
  expect(L({ label: '实时数据', points: ['a:p'], at: '2026-12-11 07:00' }).to.query).toEqual({ points: 'a:p', start: String(old - 1800e3), end: String(old + 1800e3) })
  const items = ['kW', 'MPa', '℃', 'kW'].map((unit, i) => ({ point: `p${i}`, unit }))
  expect(L({ label: '历史数据', points: ['p0', 'p1', 'p2', 'p3'], items, ...day }).to.query.points).toBe('p0,p1,p3')
  expect(L({ label: '历史数据', points: [1, 2, 3, 4, 5, 6, 7].map((i) => `x${i}`), ...day }).to.query.points.split(',')).toHaveLength(6)
  const e = { label: '按日汇总', points: ['m:energy_imp_kwh'], ...day }
  expect(L(e).to).toEqual({ path: '/energy', query: { start: '2026-12-10', end: '2026-12-10' } })
  expect(L(e, (n) => n !== 'energy').to.path).toBe('/history')
  expect(L({ label: '告警记录', ...day }).to.query).toEqual({ status: 'all', since: '7' })
  const since = (start) => L({ label: '告警记录', start, end: '2026-12-11 10:00' })?.to.query.since   // 按日历天数：今天 / 6 天前 / 7 天前（虽然不满 7×24 小时）
  expect(['2026-12-11 00:00', '2026-12-10 23:00', '2026-12-05 00:00', '2026-12-04 12:00', '2026-11-11 23:00'].map(since)).toEqual(['1', '7', '7', '30', undefined])
  expect(L({ label: '告警记录', start: '2026-10-01 00:00', end: '2026-10-02 00:00' })).toBeNull()
  expect(L({ label: '历史数据', points: ['a'], ...day }, () => false)).toBeNull()
  expect(L({ label: '泄漏估算' })).toBeNull()
})

const { matchSource } = await import('../src/components/ai/sourceMatch.js')
test('正文的数和来源对：值和单位都一样才算（按正文的小数位）；对不上的不标', () => {
  const src = [{ label: '告警记录' }, { items: [{ name: '功率', unit: 'kW', values: [{ agg: 'avg', value: 33.52 }, { agg: 'max', value: 1286 }] }] }]
  expect(matchSource(src, '33.5', 'kW')).toBe('1-0')
  expect(matchSource(src, '1,286', 'kW')).toBe('1-0')
  expect(matchSource(src, '33.5', 'kWh')).toBeNull()
  expect(matchSource(src, '33.6', 'kW')).toBeNull()
  expect(matchSource([{ items: [{ name: '压力', unit: 'MPa', values: [{ value: 0.612 }] }] }], '0.6', 'MPa')).toBeNull()
  expect(matchSource([{ items: [{ name: '台', unit: 'kW', values: [{ value: 0.6 }] }] }], '0.6', 'kW')).toBe('0-0')
  expect(matchSource(src, '33.5', '')).toBeNull()
  expect(matchSource([{ items: [{ name: '电量', unit: 'kWh', values: [{ value: 805 }] }, { name: '温度', unit: '°C', values: [{ value: 7.5 }] }] }], '805', '度')).toBe('0-0')
  expect(matchSource([{ items: [{ name: '温度', unit: '°C', values: [{ value: 7.5 }] }] }], '7.5', '℃')).toBe('0-0')
})

test('数字指哪行：值在来源里只对得上一行才标；说的是别的设备、别的日期、别的测点，或是算出来的差、额定值，不标', () => {
  const row = (n, v, unit = 'kWh') => ({ point: `m${n}:e`, device: `${n}# 电表（m${n}）`, of: `${n}# 空压机（c${n}）`, name: '电量', unit, values: [{ value: v }] })
  const kw = (n, v) => row(n, v, 'kW'), live = { at: '2026-12-11 09:50' }
  const day = (d, items) => ({ start: `2026-12-${d} 00:00`, end: `2026-12-${d + 1} 00:00`, items })
  const site = (name, v, unit) => ({ point: 'site:x', device: null, name, unit, values: [{ value: v }] })
  /** 整句里每个带单位的数各指到哪行 */
  const each = (sources, s) => { const g = inline(s); return g.flatMap((x, i) => (x.u ? [matchSource(sources, x.n, x.u, g.slice(0, i).map((y) => y.s).join(''), NOW, g.slice(i + 1).map((y) => y.s).join(''))] : [])) }
  const src = [day(10, [row(1, 805), row(2, 513)]), day(9, [row(1, 790), row(2, 520)])], same = [day(10, [row(1, 805), row(2, 805)]), day(9, [row(1, 805)])]
  const two = [{ ...live, items: [kw(1, 39.4), kw(2, 12)] }], zero = [{ ...live, items: [kw(1, 0), kw(2, 0)] }]
  for (const [s, text, want] of [
    [src, '1# 空压机（c1）昨天 805 kWh、前天 790 kWh，2# 空压机昨天 513 kWh', ['0-0', '1-0', '0-1']],
    [src, '**依据**\n1号空压机昨天 805 kWh', ['0-0']], [src, '1# 空压机 12-09 790 kWh，12月10日 805 kWh', ['1-0', '0-0']],
    [src, '1# 空压机：805 kWh（昨天），790 kWh（12-09）', ['0-0', '1-0']], [src, '昨天最多用了 513 kWh', ['0-1']],
    [src, '昨天 1# 空压机用了 513 kWh', [null]], [src, '前天 2# 空压机用了 513 kWh', [null]], [src, '1# 空压机大前天 805 kWh', [null]], [src, '一周前 1# 空压机 805 kWh', [null]],
    [src, '2# 空压机比前天多 513 kWh，两台相差 513 kWh，额定功率 513 kWh，铭牌写着 513 kWh', [null, null, null, null]], [src, '1# 空压机用了 805 kWh 和前天持平', [null]],
    // 几行数值一样：不猜
    [same, '1# 空压机（c1）昨天 805 kWh，2# 空压机昨天 805 kWh', [null, null]], [same, '1# 空压机昨天和前天分别用了 805 kWh 和 805 kWh', [null, null]],
    [zero, '1# 空压机（c1）0 kW，2# 0 kW', [null, null]], [zero, '0 kW（1# 空压机），0 kW（2# 空压机）', [null, null]],
    [[day(10, [site('储气罐压力', 0.75, 'MPa')]), day(9, [site('储气罐压力', 0.75, 'MPa')])], '储气罐压力昨天最高 0.75 MPa、前天最高 0.75 MPa', [null, null]],
    [zero, '1# 空压机现在功率 0 kW（2# 空压机也是 0 kW）', [null, null]], [same, '1# 空压机昨天用电 805 kWh（前天也是 805 kWh）', [null, null]],
    [[{ ...live, items: [kw(1, 50), kw(2, 50)] }], '1# 空压机（c1）在运行，功率 50 kW、2# 空压机（c2）功率 50 kW', [null, null]],
    [[{ ...live, items: [kw(1, 50), kw(2, 45), kw(3, 50)] }], '1# 空压机，2# 空压机，3# 空压机功率依次为 50 kW、45 kW、50 kW', [null, null, null]],
    [src, '1# 空压机昨天 805 kWh（前天 790 kWh）', ['0-0', '1-0']], [two, '2# 空压机功率 39.4 kW（1# 空压机也是 39.4 kW）', [null, '0-0']],
    [[src[0], src[0]], '2# 空压机昨天 513 kWh', ['0-1']],   // 同一测点同一段时间查了两次：指哪条都对
    // 模型把数安到别的设备、别的测点上
    [two, '1# 空压机（c1）功率 39.4 kW，2# 空压机（c2）功率 39.4 kW', ['0-0', null]], [two, '1# 空压机（c1）功率 39.4 kW，总功率 39.4 kW', ['0-0', null]],
    [two, '1# 空压机（c1）功率 39.4 kW，9# 空压机（c9）功率 39.4 kW，冷干机功率 39.4 kW', ['0-0', null, null]],
    [two, '冷干机功率 39.4 kW', [null]], [two, '1# 冷却泵 39.4 kW', [null]], [two, '11# 空压机 39.4 kW', [null]], [two, '39.4 kW 是 2# 空压机的', [null]], [two, '39.4 kW 是 1# 空压机的', ['0-0']],
    [two, '1# 空压机（c1）正在加载，现在功率约为 39.4 kW。', ['0-0']], [two, '1# 空压机报警阈值 39.4 kW，设定功率 39.4 kW', [null, null]],
    [[{ ...live, items: [{ ...row(1, 0.7, 'MPa'), name: '出口压力' }, site('储气罐压力', 0.65, 'MPa')] }], '1# 空压机（c1）停机后储气罐压力 0.7 MPa，1# 空压机出口压力 0.7 MPa', [null, '0-0']],
    // 设备名里带的功率不是读数
    [[{ ...live, items: [{ ...kw(1, 75), device: '1# 空压机（75 kW 定频，c1）', of: undefined }] }], '1# 空压机（75 kW 定频，c1）现在功率 75 kW', [null, '0-0']],
    [[day(10, [row(1, 805), site('电量', 1392, 'kWh')])], '全站昨天 1,392 kWh，昨天三台共用 1,392 kWh，1# 空压机昨天 1,392 kWh', ['0-1', '0-1', null]],
  ]) expect([text, each(s, text)]).toEqual([text, want])
  expect(matchSource(src, '805', 'kWh', '1# 空压机（c1） 昨天 ', NOW)).toBe('0-0')   // 表格：行名 + 列名
  expect(matchSource(src, '805', 'kWh', '1# 空压机（c1） 前天 ', NOW)).toBeNull()
})

test('过程总结', () => {
  const P = (o) => C.processText({ steps: [{ text: '正在识别问题' }, { text: '正在查「1# 空压机（c1）」的数据' }], answer: '', candidates: [], sources: [], note: null, ...o })
  expect(P({ status: 'failed', note: 'x' })).toBe('出错了，停在「查数据」这一步')
  expect(P({ status: 'timeout', note: 'x', steps: [] })).toBe('出错了')
  expect(P({ status: 'need_pick', candidates: [1, 2, 3] })).toBe('找到 3 台可能的设备')
  expect(P({ status: 'done', answer: '这次没有查到可用的数据，不给数字结论' })).toBe('没有取到数据')
  expect(P({ status: 'done', answer: '在报表页导出' })).toBe('2 步')
  expect(P({ status: 'done', sources: [{ label: '站点总览' }, { label: '告警记录' }] })).toBe('查了站点总览、告警记录')
  expect(P({ status: 'done', sources: [{ devices: ['a'], points: ['p', 'q'] }, { kind: 'attachment' }] })).toBe('看了 1 个附件、查了 1 台设备、2 个测点')
  expect(P({ status: 'refused', note: 'x' })).toBe('')
  expect(C.secs(65_000)).toBe('1 分 05 秒')
})

const { parseBlocks, inline } = await import('../src/components/ai/markdown.js')
test('排版：段落、小标题、两种列表、表格；其余当文字', () => {
  const b = parseBlocks('第一行\n第二行\n\n**依据**\n- 甲\n- 乙\n\n1. 一\n2. 二\n\n| 设备 | 昨天 | 说明 |\n| --- | ---: | --- |\n| 1# | 805 kWh | 正常 |\n| 2# | −1.3% |\n\n## 结尾\n5.5 kW 不是列表')
  expect(b.map((x) => x.t)).toEqual(['p', 'h', 'ul', 'ol', 'table', 'h', 'p'])
  expect(b[0].lines).toEqual(['第一行', '第二行'])
  expect(b[4]).toMatchObject({ head: ['设备', '昨天', '说明'], rows: [['1#', '805 kWh', '正常'], ['2#', '−1.3%', '']], num: [false, true, false] })
  expect(parseBlocks('a | b')).toEqual([{ t: 'p', lines: ['a | b'] }])
  const t = '用电 **1,286 kWh**，见 [说明](http://x.test) 和 <b>x</b>，14:00–17:00'
  expect(inline(t).map((x) => x.s).join('')).toBe('用电 1,286 kWh，见 说明 和 <b>x</b>，14:00–17:00')
  expect(inline('出口 7.5 ℃、7.5°C，50 Hz，71 A').filter((x) => x.n).map((x) => x.u)).toEqual(['℃', '°C', 'Hz', 'A'])
  expect(inline(t).find((x) => x.n)).toEqual({ b: true, s: '1,286 kWh', n: '1,286', u: 'kWh' })
})

test('正文里的 HTML 不会变成标签；对得上的数点了展开来源', async () => {
  srv.reply = (id) => base(id, 2, { status: 'done', answer: '功率 39.4 kW，高 6%，电流 71 A。<img src=x onerror=alert(1)>',
    sources: [{ label: '实时数据', devices: ['1#'], points: ['m:p'], at: new Date(Date.now() - 60e3).toISOString(), items: [{ point: 'm:p', device: '1# 电表', name: '有功功率', unit: 'kW', values: [{ agg: 'last', value: 39.4 }] }] }] })
  await setup(); await openAndAsk(); await tick(1000)
  expect($('[data-testid=ai-chat-answer] img')).toBeNull()
  expect($$('[data-testid=ai-num]').map((x) => x.textContent)).toEqual(['39.4 kW'])
  $('[data-testid=ai-num]').click(); await settle()
  expect($('[data-src="0-0"]').textContent).toBe('1# 电表 有功功率39.4 kW')
  $('[data-testid=ai-source-link]').click(); await settle()
  expect(srv.go).toEqual([{ path: '/history', query: { points: 'm:p', range: '1h' } }])
  $('[data-testid=ai-chat-open]').click(); await settle()
  expect($$('[data-testid=ai-chat-turn]')).toHaveLength(1)   // 回来对话还在
})

test('出错有「重新问」，同一个问题再发一次；被拦下的没有', async () => {
  srv.reply = (id) => base(id, 3, { status: 'failed', fail_reason: 'internal' })
  await setup(); await openAndAsk('功率多少'); await tick(1000)
  srv.reply = (id) => base(id, 1, { status: 'refused', refuse_reason: 'out_of_scope' })
  $('[data-testid=ai-chat-again]').click(); await settle()
  expect(srv.posts.map((p) => p.body.question)).toEqual(['功率多少', '功率多少'])
  await tick(1000)
  expect($$('[data-testid=ai-chat-turn]')[1].dataset.status).toBe('refused')
  expect($$('[data-testid=ai-chat-again]')).toHaveLength(1)
})

test('附件开关只认 ai_chat_files === true：关着没有入口，粘贴和拖放都不处理', async () => {
  const { features } = await import('../src/store.js')
  for (const v of [undefined, false, 1, 'true']) { stations.value = ST({ ai_chat: true, ai_chat_files: v }); expect(features.value.aiChatFiles).toBe(false) }
  await setup()
  $('[data-testid=ai-chat-open]').click(); await settle()
  expect($('[data-testid=ai-file-add]')).toBeNull()
  expect($('[data-testid=ai-file-input]')).toBeNull()
  const e = new Event('paste', { bubbles: true, cancelable: true }); e.clipboardData = { files: [new File(['x'], 'a.png', { type: 'image/png' })] }
  $('[data-testid=ai-chat-input]').dispatchEvent(e)
  const d = new Event('dragover', { bubbles: true, cancelable: true }); d.dataTransfer = { types: ['Files'] }
  $('[data-testid=ai-chat]').dispatchEvent(d); await settle()
  expect(d.defaultPrevented).toBe(false)
  expect($('[data-testid=ai-tray]')).toBeNull()
  expect($('[data-testid=ai-drop]')).toBeNull()
})

test('附件：传好才能发，带上编号；传不上去的挡住发送；超个数、类型、大小', async () => {
  URL.createObjectURL = () => 'blob:x'; URL.revokeObjectURL = () => {}
  await setup({ ai_chat: true, ai_chat_files: true })
  $('[data-testid=ai-chat-open]').click(); await settle()
  const paste = (...files) => { const e = new Event('paste', { bubbles: true }); e.clipboardData = { files }; $('[data-testid=ai-chat-input]').dispatchEvent(e) }
  const F = (name, type = '', size = 10) => Object.defineProperty(new File(['x'], name, { type }), 'size', { value: size })
  srv.upload = [() => ({ id: 'f-1' }), () => { throw Object.assign(new Error('x'), { status: 500 }) }]
  paste(F('铭牌.png', 'image/png')); await settle()
  expect($('[data-testid=ai-chat-send]').disabled).toBe(false)      // 只有附件也能发
  paste(F('点表.xlsx')); await settle()
  expect($('[data-testid=ai-chat-send]').disabled).toBe(true)
  expect(document.body.textContent).toContain('有附件没传上去')
  $('[aria-label="移除 点表.xlsx"]').click(); await settle()
  $('[data-testid=ai-chat-send]').click(); await settle()
  expect(srv.posts[0].body).toMatchObject({ question: '看看这个附件', attachments: ['f-1'] })
  expect($('[data-testid=ai-tray]')).toBeNull()
  expect($('[data-testid=ai-files] img')).not.toBeNull()
  paste(...[1, 2, 3, 4, 5, 6].map((i) => F(`${i}.exe`))); await settle()
  expect($('[data-testid=ai-tray]').textContent).toContain('最多 4 个，有 2 个没有添加')
  expect(C.fileProblem(F('a.exe'))).toBe('不支持这种文件')
  expect(C.fileProblem(F('a.svg', 'image/svg+xml'))).toBe('不支持这种文件')
  expect(C.fileProblem(F('a.xlsx', '', 9 * 1048576))).toBe('超过 8 MB')
  expect(C.fileProblem(F('a.jpg', 'image/jpeg', 9 * 1048576))).toBe('')
})

test('一直开着：1 秒一次，到建任务起 240 秒整不再发 GET', async () => {
  await setup(); await openAndAsk()
  await tick(239_999)
  expect(srv.gets.length).toBe(240)   // 第 0、1 … 239 秒
  expect($('[data-testid=ai-chat-turn]').dataset.status).toBe('running')
  await tick(1)                       // 240 秒整：到截止时间，不再取
  expect(srv.gets.length).toBe(240)
  expect($('[data-testid=ai-chat-note]').textContent).toBe(WAIT_TEXT)
  await tick(10_000)
  expect(srv.gets.length).toBe(240)
})

test('建任务请求慢了 5 秒：截止时间仍按 created_at（建任务时刻）算', async () => {
  srv.hold = new Promise((r) => setTimeout(r, 5000))
  await setup(); await openAndAsk()
  expect(srv.gets).toHaveLength(0)
  await tick(5000)
  expect(srv.gets).toHaveLength(1)
  await tick(235_000)                 // 建任务起 240 秒
  expect(srv.gets).toHaveLength(235)  // 第 5 … 239 秒
  expect($('[data-testid=ai-chat-note]').textContent).toBe(WAIT_TEXT)
})

test('拿不到 created_at：用发请求前的本机时间；created_at 和本机差太多（时钟不准）同样', async () => {
  const { deadlineOf } = await import('../src/components/ai/chat.js')
  expect(deadlineOf(undefined, 1000)).toBe(241_000)
  expect(deadlineOf('bad', 1000)).toBe(241_000)
  const t = Date.parse('2026-12-11T02:00:00Z')
  expect(deadlineOf('2026-12-11T10:00:03+08:00', t)).toBe(t + 3000 + 240_000)
  expect(deadlineOf('2026-12-11T10:05:00+08:00', t)).toBe(t + 240_000)
  for (const [skew, used] of [[29_999, true], [30_000, false], [30_001, false], [-29_999, true], [-30_000, false], [-30_001, false]]) {
    expect(deadlineOf(new Date(t + skew).toISOString(), t), `偏差 ${skew}`).toBe((used ? t + skew : t) + 240_000)
  }
  srv.noCreated = true
  await setup(); await openAndAsk()
  await tick(240_000)
  expect(srv.gets).toHaveLength(240)
})

test('关着抽屉过了截止时间：重新打开只取一次，仍没结束就提示超时，之后不再取', async () => {
  await setup(); await openAndAsk(); await tick(2000)
  $('[data-slot=sheet-close]').click(); await settle()
  const n = srv.gets.length
  await tick(300_000)
  $('[data-testid=ai-chat-open]').click(); await settle()
  expect(srv.gets.length).toBe(n + 1)
  expect($('[data-testid=ai-chat-note]').textContent).toBe(WAIT_TEXT)
  await tick(10_000)
  expect(srv.gets.length).toBe(n + 1)
})

test('关着抽屉过了截止时间：重新打开取的那一次已经 done，就显示答案', async () => {
  let ready = false
  srv.reply = (id, n) => (ready ? base(id, 5, { status: 'done', answer: '答案到了' }) : base(id, Math.min(n, 2)))
  await setup(); await openAndAsk(); await tick(2000)
  $('[data-slot=sheet-close]').click(); await settle()
  ready = true
  await tick(300_000)
  $('[data-testid=ai-chat-open]').click(); await settle()
  expect($('[data-testid=ai-chat-answer]').textContent).toBe('答案到了')
  expect($('[data-testid=ai-chat-note]')).toBeNull()
})

test.each([[404, true], [403, true], [500, false], [429, false], [undefined, false]])('轮询出错 %s：4xx 停下显示固定句，5xx / 429 / 网络错接着轮询', async (status, stops) => {
  srv.reply = (id, n) => { if (n === 2) throw Object.assign(new Error('raw boom'), { status }); return base(id, 1) }
  await setup(); await openAndAsk(); await tick(3000)
  expect($('[data-testid=ai-chat-turn]').dataset.status).toBe(stops ? 'lost' : 'running')
  expect(srv.gets.length).toBe(stops ? 2 : 4)
  expect(document.body.textContent).not.toContain('raw boom')
})

test('点选重问被限流：候选恢复可点；卸载后建任务才回来也不轮询', async () => {
  const cands = [{ device_id: 11, code: 'ac-01', name: '1 号空压机', type_name: '空压机', area: [] }]
  srv.reply = (id) => base(id, 2, { status: 'need_pick', candidates: cands })
  await setup(); await openAndAsk(); await tick(1000)
  srv.postErr = Object.assign(new Error('x'), { status: 429, code: 'rate_limited', retryAfter: 5 })
  $('[data-testid=ai-pick-11]').click(); await settle()
  expect($('[data-testid=ai-pick-11]').disabled).toBe(false)
  srv.postErr = null
  let release
  const pending = new Promise((r) => { release = r })
  const before = srv.gets.length, post = srv.posts.length
  srv.hold = pending   // 建任务挂起，等卸载之后才回来
  $('[data-testid=ai-pick-11]').click(); await settle()
  w.unmount(); w = null
  release(); await tick(5000)
  expect(srv.posts.length).toBe(post + 1)
  expect(srv.gets.length).toBe(before)
})

test('约定外的结束状态：按出错给固定句', async () => {
  srv.reply = (id) => base(id, 2, { status: 'weird', answer: '原文' })
  await setup(); await openAndAsk(); await tick(1000)
  expect($('[data-testid=ai-chat-note]').textContent).toBe(FAIL_TEXT.internal)
  expect(document.body.textContent).not.toContain('原文')
})

test('建任务请求超时：提示可能已提交', async () => {
  srv.postErr = Object.assign(new Error('请求超时'), { timeout: true })
  await setup(); await openAndAsk()
  expect($('[data-testid=ai-chat-note]').textContent).toBe('可能已提交，请稍候查看或重试')
})

test.each([
  [{ code: 'rate_limited', retry_after_s: 42 }, { 'Retry-After': '42' }, 42],
  [{ code: 'rate_limited' }, { 'Retry-After': '17' }, 17],
  [{ code: 'rate_limited' }, {}, null],
])('真的 client：429 从 retry_after_s / Retry-After 读出等待秒数（%o %o）', async (body, headers, want) => {
  const real = await vi.importActual('../src/api/client.js')
  const fetch = vi.fn(async () => new Response(JSON.stringify({ detail: '每分钟最多 6 问', ...body }), { status: 429, headers: { 'content-type': 'application/json', ...headers } }))
  vi.stubGlobal('fetch', fetch)
  try {
    const e = await real.postAiChat('st-a', { question: 'x' }).catch((x) => x)
    expect(fetch.mock.calls[0][0]).toBe('/api/sites/st-a/ai/chat')
    expect(fetch.mock.calls[0][1].method).toBe('POST')
    expect([e.status, e.code, e.retryAfter]).toEqual([429, 'rate_limited', want])
  } finally { vi.unstubAllGlobals() }
})

test('悬浮按钮出现时页面底部留空，关掉后去掉', async () => {
  await setup()
  expect(document.body.classList.contains('has-ai-fab')).toBe(true)
  stations.value = ST({}); await settle()
  expect(document.body.classList.contains('has-ai-fab')).toBe(false)
})

test('过期后重开取的那一次还没回来，又关又开：不发第二次，回来的结果照样显示', async () => {
  let late = false, release
  srv.reply = (id, n) => (late ? new Promise((r) => { release = () => r(base(id, 5, { status: 'done', answer: '迟到的答案' })) }) : base(id, Math.min(n, 2)))
  await setup(); await openAndAsk(); await tick(2000)
  $('[data-slot=sheet-close]').click(); await settle()
  await tick(300_000)
  late = true
  const n = srv.gets.length
  $('[data-testid=ai-chat-open]').click(); await settle()
  expect(srv.gets.length).toBe(n + 1)
  $('[data-slot=sheet-close]').click(); await settle()
  $('[data-testid=ai-chat-open]').click(); await settle()
  await tick(5000)
  expect(srv.gets.length).toBe(n + 1)
  release(); await settle()
  expect($('[data-testid=ai-chat-answer]').textContent).toBe('迟到的答案')
  await tick(5000)
  expect(srv.gets.length).toBe(n + 1)
})

test('候选名称自带括号时并进同一个括号，不套两层（12/12 线上）', async () => {
  const { deviceLabel } = await import('../src/components/ai/chat.js')
  expect(deviceLabel({ name: '1# 空压机（75 kW 定频）', code: 'c1' })).toBe('1# 空压机（75 kW 定频，c1）')
  expect(deviceLabel({ name: '2# 空压机(GA37)', code: 'c2' })).toBe('2# 空压机（GA37，c2）')
  expect(deviceLabel({ name: '1 号空压机', code: 'ac-01' })).toBe('1 号空压机（ac-01）')
  expect(deviceLabel({ name: '主机', code: '' })).toBe('主机')
})
