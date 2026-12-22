// 看板 AI 问答的模拟数据（P2-13a，只在本地开发后端不通时用；不调模型）。问题里的关键词决定走哪条路：
//   「限流」→ 429 rate_limited；「费用」→ 429 daily_quota_exceeded；「出错」→ failed；「上限」→ refused（费用）；「诗」→ refused（和平台无关）；「次数」→ 429 user_daily_limit；
//   「空压机」且没点选 → need_pick；「照明」且没点选 → need_pick（同名的两块电表，没有完全对得上的）；其余 → done（带数据来源）。步骤每 STEP_MS 出一条，走完才出结果。
const STEP_MS = 1200
const tasks = new Map()
let seq = 900
const CANDS = [
  { device_id: 11, code: 'ac-01', name: '1 号空压机', type_name: '空压机', area: ['3 号车间'], score: 0.82 },
  { device_id: 12, code: 'ac-02', name: '2 号空压机', type_name: '空压机', area: ['3 号车间'], score: 0.8 },
  { device_id: 13, code: 'ac-03', name: '3 号空压机（备用机，长名称换行检查）', type_name: '空压机', area: ['动力站', '北区'], score: 0.71 },
]
const TWINS = [
  { device_id: 21, code: 'meter-b1', name: '照明电表', type_name: '电表', area: ['1 号楼'], score: 0.6 },
  { device_id: 22, code: 'meter-b2', name: '照明电表', type_name: '电表', area: ['2 号楼'], score: 0.6 },
]
const err = (code, retry) => Object.assign(new Error('HTTP 429'), { status: 429, code, retryAfter: retry })

export function mockAiAsk(body) {
  const q = String(body?.question || '')
  if (q.includes('限流')) throw err('rate_limited', 42)
  if (q.includes('费用')) throw err('daily_quota_exceeded', 3600)
  if (q.includes('次数')) throw err('user_daily_limit', 36000)
  const picked = [...CANDS, ...TWINS].find((c) => c.device_id === body?.picked_device_id)
  const kind = q.includes('出错') ? 'failed' : q.includes('上限') ? 'refused' : q.includes('诗') ? 'scope' : /空压机|照明/.test(q) && !picked ? 'need_pick' : 'done'
  const id = ++seq
  tasks.set(id, { at: Date.now(), q, kind, picked })
  return { id, status: 'queued', created_at: new Date().toISOString() }
}

export function mockAiChat(id) {
  const t = tasks.get(Number(id))
  if (!t) throw Object.assign(new Error('HTTP 404'), { status: 404, code: 'not_found' })
  const dev = t.picked ? `${t.picked.name}（${t.picked.code}）` : '1 号空压机（ac-01）'
  const texts = t.kind === 'need_pick' ? ['正在识别问题', '正在找设备']
    : ['refused', 'scope'].includes(t.kind) ? ['正在识别问题'] : ['正在识别问题', '正在找设备', `正在查「${dev}」的数据`, ...(t.kind === 'failed' ? [] : ['正在汇总', '正在生成回答'])]
  const n = Math.min(texts.length, Math.floor((Date.now() - t.at) / STEP_MS))
  const steps = texts.slice(0, n).map((text, i) => ({ at: new Date(t.at + (i + 1) * STEP_MS).toISOString(), text }))
  const base = { id: Number(id), status: n ? 'running' : 'queued', question: t.q, steps, answer: null, candidates: null, sources: [], fail_reason: null, error: null }
  if (n < texts.length || Date.now() - t.at < (texts.length + 1) * STEP_MS) return base
  if (t.kind === 'need_pick' && t.q.includes('照明')) return { ...base, status: 'need_pick', answer: '本站没有完全对得上的设备，下面是相近的，请点选你问的是哪一台', candidates: TWINS.map((c) => ({ ...c, term: '照明' })) }
  if (t.kind === 'need_pick') return { ...base, status: 'need_pick', answer: '找到几台可能的设备，请点选你问的是哪一台', candidates: CANDS.map((c) => ({ ...c, term: '空压机' })) }
  if (t.kind === 'failed') return { ...base, status: 'failed', fail_reason: 'internal', error: '问答出错了，请稍后再问' }
  if (t.kind === 'refused') return { ...base, status: 'refused', refuse_reason: 'cost_cap', answer: '本站今天的 AI 问答费用已到上限（5 元），明天再问' }
  if (t.kind === 'scope') return { ...base, status: 'refused', refuse_reason: 'out_of_scope', answer: '我只能回答本站设备、用能、告警和平台使用相关的问题' }
  return { ...base, status: 'done', answer: `${dev}昨天（12/10）用电 1,286 kWh，比前天多 4.2%。\n主要多在 14:00–17:00，加载率 78%，高于平时的 65%。`,
    sources: [{ label: '历史数据', devices: [dev], points: [`${t.picked?.code || 'ac-01'}:energy_kwh`], start: '2026-12-10 00:00', end: '2026-12-11 00:00' },
      { label: '实时数据', devices: [dev], points: [`${t.picked?.code || 'ac-01'}:load_pct`], at: '2026-12-11 09:30' }] }
}

// 平台设置「AI 问答用量」（GET /api/admin/ai/chat-usage）的假数据
const cat = (write, code, chat, general, inject) => ({ write, code, chat, general, inject })
export function mockAiUsage(range) {
  const k = { today: 1, '7d': 4, '30d': 12 }[range] || 4
  const row = (login, asked, blocked, mixed, by, cost, at) => ({ login, asked: asked * k, blocked: blocked * k, mixed: mixed * k, by_category: Object.fromEntries(Object.entries(by).map(([c, n]) => [c, n * k])), cost_cny_est: cost * k, last_blocked_at: at })
  const accounts = [row('demo-ops-a', 14, 9, 1, cat(5, 2, 1, 1, 0), 0.04, '2026-12-18T16:20:00+08:00'), row('demo-ops-b', 22, 2, 0, cat(0, 0, 0, 1, 1), 0.15, '2026-12-18T09:05:00+08:00'), row('platform-admin', 31, 0, 0, cat(0, 0, 0, 0, 0), 0.22, null)]
  const sum = (f) => accounts.reduce((n, r) => n + f(r), 0)
  return { range, since: '2026-12-12T00:00:00+08:00', users: accounts.length, accounts,
    total: { login: '', asked: sum((r) => r.asked), blocked: sum((r) => r.blocked), mixed: sum((r) => r.mixed), cost_cny_est: sum((r) => r.cost_cny_est), last_blocked_at: accounts[0].last_blocked_at,
      by_category: Object.fromEntries(Object.keys(cat()).map((c) => [c, sum((r) => r.by_category[c])])) } }
}
