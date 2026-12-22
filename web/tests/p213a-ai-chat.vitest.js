// P2-13a 看板 AI 问答抽屉（假接口，不调模型）：开关关 / 非平台管理员时什么都不渲染；步骤逐行追加；need_pick 点选后带 pick_from 重问；
// 数据来源单独一块；failed / refused / 429 固定说明，不显示原始错误；轮询 1 秒一次、最多 240 秒、关抽屉停。
import { test, expect, beforeEach, afterEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

const srv = vi.hoisted(() => ({ posts: [], gets: [], reply: null, postErr: null, seq: 100 }))
vi.mock('../src/api/client.js', async (orig) => ({
  ...(await orig()),
  postAiChat: async (site, body) => {
    srv.posts.push({ site, body })
    const created = new Date().toISOString()   // 后端收到请求、建行的时刻（假时钟）
    if (srv.hold) { const h = srv.hold; srv.hold = null; await h }
    if (srv.postErr) throw srv.postErr
    return { id: ++srv.seq, status: 'queued', created_at: srv.noCreated ? undefined : created }
  },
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
  Object.assign(srv, { posts: [], gets: [], postErr: null, hold: null, noCreated: false, seq: 100, reply: (id, n) => base(id, n) })
})
afterEach(() => {
  w?.unmount(); w = null; document.body.innerHTML = ''
  vi.useRealTimers(); Element.prototype.animate = animate
  stations.value = null; stationId.value = null
})

test.each([[{}], [{ ai_chat: false }], [{ ai_chat: 'true' }], [{ ai_chat: 1 }]])('开关关 / 非平台管理员（%o）：什么都不渲染，也不发请求', async (extra) => {
  await setup(extra)
  expect(w.html()).toBe("<!--v-if-->")   // 钉住：开关关时看板上只多一个空注释节点，什么都不显示
  expect(document.body.textContent).not.toContain('AI')
  expect(srv.posts.length + srv.gets.length).toBe(0)
})

test('只认 ai_chat === true：出按钮；问一句 → 步骤逐行追加 → done，数据来源单独一块，不显示模型原始内容', async () => {
  srv.reply = (id, n) => (n < 6 ? base(id, n) : base(id, 5, { status: 'done', answer: '1 号空压机（ac-01）昨天用电 1,286 kWh。',
    sources: [{ label: '历史数据', devices: ['1 号空压机（ac-01）'], points: ['ac-01:energy_kwh'], start: '2026-12-10 00:00', end: '2026-12-11 00:00' }],
    tools: [{ name: 'get_history', args: { thinking: '模型原始思考XYZ' } }], thinking: '模型原始思考XYZ' }))
  await setup()
  expect($('[data-testid=ai-chat-open]').textContent).toContain('问 AI')
  await openAndAsk()
  expect(srv.posts).toHaveLength(1)
  expect(srv.posts[0].site).toBe('st-a')
  expect(srv.posts[0].body).toMatchObject({ question: '3 号车间空压机昨天用了多少电' })
  expect(srv.posts[0].body.session_id).toMatch(/^[A-Za-z0-9_-]{1,64}$/)
  for (let n = 1; n <= 5; n++) {
    expect($$('[data-testid=ai-chat-steps] li').map((li) => li.textContent.replace(/^[·✓]/, ''))).toEqual(STEPS.slice(0, n))
    await tick(1000)
  }
  expect($('[data-testid=ai-chat-turn]').dataset.status).toBe('done')
  expect($('[data-testid=ai-chat-answer]').textContent).toBe('1 号空压机（ac-01）昨天用电 1,286 kWh。')
  const src = $('[data-testid=ai-chat-sources]').textContent
  expect(src).toContain('数据来源')
  expect(src).toContain('历史数据：1 号空压机（ac-01），2026-12-10 00:00 – 2026-12-11 00:00')
  expect(src).toContain('ac-01:energy_kwh')
  expect($('[data-testid=ai-chat-answer]').textContent).not.toContain('数据来源')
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
  expect($$('[data-testid=ai-chat-turn]')[1].textContent).toContain('选了：2 号空压机（ac-02）')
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

test('数据来源的时间：站本地「YYYY-MM-DD HH:MM」原样；带时区的按北京时间', async () => {
  const { sourceTime } = await import('../src/components/ai/chat.js')
  expect(sourceTime({ start: '2026-12-10 00:00', end: '2026-12-11 00:00' })).toBe('2026-12-10 00:00 – 2026-12-11 00:00')
  expect(sourceTime({ at: '2026-12-11T01:30:00+00:00' })).toBe('2026-12-11 09:30')
  expect(sourceTime({ label: '站点总览' })).toBe('')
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
