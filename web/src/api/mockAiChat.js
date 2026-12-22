// 看板 AI 问答的模拟数据（P2-13a，只在本地开发后端不通时用；不调模型）。问题里的关键词决定走哪条路：
//   「限流」→ 429 rate_limited；「费用」→ 429 daily_quota_exceeded；「出错」→ failed；「上限」→ refused（费用）；「诗」→ refused（和平台无关）；「次数」→ 429 user_daily_limit；
//   「空压机」且没点选 → need_pick；「照明」且没点选 → need_pick（同名的两块电表，没有完全对得上的）；其余 → done（带数据来源）。步骤每 STEP_MS 出一条，走完才出结果。
import { bjMinute } from '../format.js'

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
// 固定的完整回答（问题里带这些字就给这条）：数字都取自来源里的 items（模型自己算的差值、百分比除外）
const bj = (back) => bjMinute(Date.now() - back)   // 日期跟着今天走，「昨天」才对得上
const day0 = (n) => `${bj(n * 86400e3).split(' ')[0]} 00:00`
const DAY0 = day0(2), DAY = [day0(1), day0(0)], NOW = bj(120e3)
const DEV = (n) => `${n}# 空压机（GA37，c${n}）`, METER = (n) => `${n}# 空压机电表（meter-c${n}）`
const V = (agg, value) => ({ agg, value })
const kwh = (n, v) => ({ point: `meter-c${n}:energy_imp_kwh`, device: METER(n), name: '电量', unit: 'kWh', values: [V('sum', v)] })
const site = (v) => ({ point: 'site:p_total', device: null, name: '用电', unit: 'kWh', values: [V('sum', v)] })
const src = (label, devices, items, time) => ({ label, devices, points: items.map((x) => x.point), items, ...time })
const TO = { start: DAY[0], end: DAY[1] }, TO0 = { start: DAY0, end: DAY[0] }
const LIVE = src('实时数据', [DEV(1)], [{ point: 'meter-c1:p_total', device: METER(1), name: '有功功率', unit: 'kW', values: [V('last', 39.4)] }], { at: NOW })
const REPLIES = [
  ['过期', { answer: '照片里是 1# 空压机的铭牌，额定功率 37 kW。', sources: [] }],
  ['铭牌', { answer: `照片里的铭牌写的是额定功率 37 kW、额定排气压力 0.75 MPa。\n\n${DEV(1)}现在功率 39.4 kW，比铭牌高约 6%。电表量的是整机输入功率，含风扇和变频损耗，略高于铭牌属于常见情况。\n\n功率取自 1# 空压机电表（meter-c1）。`, sources: [LIVE] }],
  ['两个月', { answer: '两个月相差不大：7510.5 kWh − 7200.5 kWh = 310 kWh（按原文算的）。\n\n电费也跟着多了一点，备注里写了 11 月有检修停机。\n\n这次没有查到平台数据，上面的数都不是平台测到的。', sources: [] }],
  ['现在功率', { answer: `${DEV(1)}现在功率 39.4 kW，正在加载。\n功率取自 1# 空压机电表（meter-c1）。`, sources: [LIVE] }],
  ['各用了多少', { answer: `昨天三台空压机共用电 1,391 kWh，1# 用得最多。\n\n| 设备 | 昨天 | 前天 | 相差 |\n| --- | --- | --- | --- |\n| ${DEV(1)} | 805 kWh | 790 kWh | +1.9% |\n| ${DEV(2)} | 513 kWh | 520 kWh | −1.3% |\n| ${DEV(3)} | 73.2 kWh | 77.3 kWh | −5.3% |\n\n电量取自各台空压机自己的电表。`,
    sources: [src('按日汇总', [DEV(1), DEV(2), DEV(3)], [kwh(1, 805), kwh(2, 513), kwh(3, 73.2)], TO), src('按日汇总', [DEV(1), DEV(2), DEV(3)], [kwh(1, 790), kwh(2, 520), kwh(3, 77.3)], TO0)] }],
  ['为什么', { thinking: '（模拟的思考文字）先确认「昨天」是哪一天。\n\n全站昨天 1,392 kWh，前天 1,388 kWh，只多 4 kWh。再按设备看：1# 多 15，2# 少 7，其余是别的用电。',
    answer: `昨天用电比前天多 4 kWh（+0.3%），主要是${DEV(1)}多用了 15 kWh。\n\n**依据**\n- 全站昨天 1,392 kWh，前天 1,388 kWh（都是 00:00–24:00）。\n- ${DEV(1)}昨天 805 kWh，前天 790 kWh，多 1.9%；平均功率 33.5 kW，最高 41.2 kW。\n- ${DEV(2)}昨天 513 kWh，前天 520 kWh，少 1.3%。\n- 储气罐压力最低 0.612 MPa，最高 0.748 MPa，没有低于 0.6 MPa。\n\n**可能的原因**\n1. 14:00–17:00 用气量上升，1# 空压机连续加载约 2.6 小时，前天同一时段只有 1.9 小时。\n2. 2# 空压机的卸载时间变长，少用的电没有抵掉 1# 多用的部分。\n\n**建议，需人工确认**\n- 到现场核对 14:00–17:00 是否有新增用气设备。\n- 下班后看一次储气罐压力下降速度，排除泄漏。\n\n功率、电量取自 1# 空压机电表（meter-c1）、2# 空压机电表（meter-c2）。`,
    sources: [{ label: '站点总览', at: NOW },
      src('历史数据', [DEV(1)], [{ point: 'meter-c1:p_total', device: METER(1), name: '有功功率', unit: 'kW', values: [V('avg', 33.5), V('max', 41.2)] }, { point: 'site:p_tank', device: null, name: '储气罐压力', unit: 'MPa', values: [V('min', 0.612), V('max', 0.748)] }], TO),
      src('按日汇总', [DEV(1), DEV(2)], [kwh(1, 805), kwh(2, 513), site(1392)], TO), src('按日汇总', [DEV(1), DEV(2)], [kwh(1, 790), kwh(2, 520), site(1388)], TO0),
      { label: '告警记录', ...TO, count: 2 }] }],
  ['露点', { answer: '这次没有查到可用的数据，不给数字结论；请换个说法或稍后再问', sources: [] }],
]
// 附件（开关 ai_chat_files）：文件名带「失败」传不上去，带「慢」停在 43%；问题里有「过期」→ 取结果时附件已过期
const uploads = new Map()
const QUOTE_IMG = { image: true, cited: true, more: 0, rows: [{ part: '', no: 2, text: '额定功率：37 kW，额定排气压力：0.75 MPa' }, { part: '', no: 5, text: '报警 E07 排气高温' }] }
const C = (head, text, on = false) => ({ head, text, on })
const QUOTE_FILE = { image: false, cited: true, more: 5, rows: ['10', '11', '12', '1', '2', '3'].map((m, i) => ({ part: '工作表 用电明细', no: i + 2, cells: [C('月份', `${m} 月`), C('设备', '1# 空压机（GA37，备用）'), C('用电量(kWh)', `${7200 + i * 310}.5`, true), C('电费(元)', `${5760 + i * 248}.4`, i < 2), C('电价(元/kWh)', '0.8'), C('备注', i % 2 ? '含 3 天检修停机' : '正常')] })) }
export async function mockAiUpload(file, progress = () => {}) {
  const name = file.name || '图片.png'
  for (const p of [18, 43, 71, 100]) {
    await new Promise((r) => setTimeout(r, 150))
    progress(p)
    if (p === 43 && name.includes('失败')) throw Object.assign(new Error('HTTP 500'), { status: 500 })
    if (p === 43 && name.includes('慢')) await new Promise((r) => setTimeout(r, 600_000))
  }
  const id = `f-${++seq}`, f = { id, name, size: file.size, mime: file.type, kind: /^image\//.test(file.type) ? 'image' : 'file', url: '', thumb_url: '', expires_at: new Date(Date.now() + 7 * 86400e3).toISOString() }
  uploads.set(id, f)
  return f
}
const err = (code, retry) => Object.assign(new Error('HTTP 429'), { status: 429, code, retryAfter: retry })

export function mockAiAsk(body) {
  const q = String(body?.question || '')
  if (q.includes('限流')) throw err('rate_limited', 42)
  if (q.includes('费用')) throw err('daily_quota_exceeded', 3600)
  if (q.includes('次数')) throw err('user_daily_limit', 36000)
  const picked = [...CANDS, ...TWINS].find((c) => c.device_id === body?.picked_device_id)
  const fixed = REPLIES.find(([k]) => q.includes(k))?.[1]
  const kind = fixed ? 'done' : q.includes('出错') ? 'failed' : q.includes('上限') ? 'refused' : q.includes('诗') ? 'scope' : /空压机|照明/.test(q) && !picked ? 'need_pick' : 'done'
  const id = ++seq
  tasks.set(id, { at: Date.now(), q, kind, picked, fixed, files: (body?.attachments || []).map((x) => uploads.get(x)).filter(Boolean) })
  return { id, status: 'queued', created_at: new Date().toISOString() }
}

export function mockAiChat(id) {
  const t = tasks.get(Number(id))
  if (!t) throw Object.assign(new Error('HTTP 404'), { status: 404, code: 'not_found' })
  const dev = t.picked ? `${t.picked.name}（${t.picked.code}）` : t.fixed ? DEV(1) : '1 号空压机（ac-01）'
  const texts = t.kind === 'need_pick' ? ['正在识别问题', '正在找设备']
    : ['refused', 'scope'].includes(t.kind) ? ['正在识别问题'] : ['正在识别问题', ...(t.files.length ? ['正在看附件'] : []), '正在找设备', `正在查「${dev}」的数据`, ...(t.kind === 'failed' ? [] : ['正在汇总', '正在生成回答'])]
  const n = Math.min(texts.length, Math.floor((Date.now() - t.at) / STEP_MS))
  const steps = texts.slice(0, n).map((text, i) => ({ at: new Date(t.at + (i + 1) * STEP_MS).toISOString(), text }))
  const base = { id: Number(id), status: n ? 'running' : 'queued', question: t.q, steps, answer: null, candidates: null, sources: [], fail_reason: null, error: null, created_at: new Date(t.at).toISOString(), finished_at: null,
    ...(t.files.length ? { attachments: t.files.map((f) => ({ ...f, state: t.q.includes('过期') ? 'expired' : 'ok' })) } : {}) }
  if (n < texts.length || Date.now() - t.at < (texts.length + 1) * STEP_MS) return base
  base.finished_at = new Date(t.at + (texts.length + 1) * STEP_MS).toISOString()
  const att = t.files.map((f) => ({ label: '附件', kind: 'attachment', attachment_id: f.id, name: f.name, quote: f.kind === 'image' ? QUOTE_IMG : QUOTE_FILE }))
  if (t.kind === 'need_pick' && t.q.includes('照明')) return { ...base, status: 'need_pick', answer: '本站没有完全对得上的设备，下面是相近的，请点选你问的是哪一台', candidates: TWINS.map((c) => ({ ...c, term: '照明' })) }
  if (t.kind === 'need_pick') return { ...base, status: 'need_pick', answer: '找到几台可能的设备，请点选你问的是哪一台', candidates: CANDS.map((c) => ({ ...c, term: '空压机' })) }
  if (t.kind === 'failed') return { ...base, status: 'failed', fail_reason: 'internal', error: '问答出错了，请稍后再问' }
  if (t.kind === 'refused') return { ...base, status: 'refused', refuse_reason: 'cost_cap', answer: '本站今天的 AI 问答费用已到上限（5 元），明天再问' }
  if (t.kind === 'scope') return { ...base, status: 'refused', refuse_reason: 'out_of_scope', answer: '我只能回答本站设备、用能、告警和平台使用相关的问题' }
  if (t.fixed) return { ...base, status: 'done', ...t.fixed, sources: [...t.fixed.sources, ...att] }
  return { ...base, status: 'done', answer: `${dev}昨天用电 1,286 kWh，比前天多 4.2%。\n主要多在 14:00–17:00，加载率 78%，高于平时的 65%。`,
    sources: [src('历史数据', [dev], [{ point: `${t.picked?.code || 'ac-01'}:energy_kwh`, device: dev, name: '电量', unit: 'kWh', values: [V('sum', 1286)] }], TO),
      src('实时数据', [dev], [{ point: `${t.picked?.code || 'ac-01'}:load_pct`, device: dev, name: '加载率', unit: '%', values: [V('last', 78)] }], { at: NOW }), ...att] }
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
