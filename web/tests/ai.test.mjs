import { test } from 'node:test'
import assert from 'node:assert/strict'
import { splitNumbers, unverifiedFor, patrolState, savingText, diagFindings, dayLabel, startsByHour, groupTimeline } from '../src/ai.js'

const nums = (segs) => segs.filter((x) => x.t === 'num').map((x) => x.n + (x.u ? ' ' + x.u : '') + (x.bad ? ' !' : ''))

test('splitNumbers：数字 + 单位，时间 / 编码不切', () => {
  const s = splitNumbers('保压段 00:34–02:25 掉压，泄漏 0.316 L/min，占空压机耗电 17.2%，meter-c1 在线，今日启停 56 次')
  assert.deepEqual(nums(s), ['0.316 L/min', '17.2 %', '56 次'])
  assert.equal(s.map((x) => (x.t === 'text' ? x.s : x.n + (x.u ? ' ' + x.u : ''))).join('').replace(/\s/g, ''),
    '保压段00:34–02:25掉压，泄漏0.316L/min，占空压机耗电17.2%，meter-c1在线，今日启停56次'.replace(/\s/g, ''))
})
test('splitNumbers：区间、未核实标记', () => {
  const s = splitNumbers('预计省电 3–4%，年省 25 元', ['25元'])
  assert.deepEqual(nums(s), ['3–4 %', '25 元 !'])
  assert.deepEqual(nums(splitNumbers('')), [])
  assert.deepEqual(nums(splitNumbers('F12 和 10–11 点')), [])
})
test('unverifiedFor', () => {
  const ins = { checks: { unverified_numbers: { summary: ['18.2%'], leak: { cause: ['3 段'] } } } }
  assert.deepEqual(unverifiedFor(ins, 'summary'), ['18.2%'])
  assert.deepEqual(unverifiedFor(ins, 'leak', 'cause'), ['3 段'])
  assert.deepEqual(unverifiedFor(ins, 'leak', 'suggestion'), [])
  assert.deepEqual(unverifiedFor({}, 'x', 'cause'), [])
})
test('patrolState', () => {
  const ok = { id: 7, status: 'ok', created_at: '2026-11-14T22:05:01+08:00', gateway: { online: true } }
  assert.equal(patrolState(null).kind, 'disabled')
  assert.equal(patrolState({ enabled: false }).kind, 'disabled')
  assert.equal(patrolState({ enabled: true, latest: null }).kind, 'none')
  const s = patrolState({ enabled: true, latest: ok, next_patrol_at: '2026-11-14T23:05:00+08:00' })
  assert.equal(s.kind, 'ok'); assert.equal(s.shown.id, 7); assert.equal(s.asOf, null); assert.equal(s.next, '23:05')
  assert.equal(patrolState({ enabled: true, latest: ok, running: { started_at: '2026-11-14T23:05:00+08:00' } }).kind, 'running')
  const fail = { id: 8, status: 'failed', error: 'model timeout', created_at: '2026-11-14T23:05:30+08:00', gateway: { online: true } }
  const f = patrolState({ enabled: true, latest: fail, last_ok: ok })
  assert.equal(f.kind, 'failed'); assert.equal(f.shown.id, 7); assert.equal(f.asOf, '22:05'); assert.match(f.reason, /23:05 巡检未完成（模型超时）/)
  const off = patrolState({ enabled: true, latest: { ...fail, status: 'stale_data', gateway: { online: false, age_s: 1380 } }, last_ok: ok })
  assert.equal(off.kind, 'offline'); assert.match(off.reason, /23 min/)
  assert.equal(patrolState({ enabled: true, latest: { ...fail, status: 'stale_data' }, last_ok: ok }).kind, 'stale')
})
test('savingText', () => {
  assert.equal(savingText(null), null)
  const a = savingText({ kwh_per_year: 34.0, cny_per_year: 25.5, method: 'm', is_estimate: true })
  assert.equal(a.v, '34.0'); assert.equal(a.u, 'kWh/年'); assert.equal(a.cny, '≈ 25.5 元/年')
  assert.equal(savingText({ kwh_per_year: [5.9, 7.9], cny_per_year: [4.4, 5.9] }).v, '5.9–7.9')
})
test('diagFindings：实验台三条，key 与 AI 一致', () => {
  const ov = { tank: { p_mpa: 0.64, load_mpa: 0.5, unload_mpa: 0.8, min_demand_mpa: 0.45 },
    diag: { start_stop: { starts: 6, starts_per_h: 6, avg_fill_s: 80, leak: { q_lpm: 0.29, dpdt_mpa_per_min: -0.00239, p_avg_mpa: 0.561, share_of_fad_pct: 1.1 } } } }
  const f = diagFindings(ov)
  assert.deepEqual(f.map((x) => x.key), ['leak', 'stop_pressure_high', 'starts_frequency'])
  assert.equal(f[0].level, '待改进'); assert.equal(f[1].level, '提示'); assert.equal(f[2].level, '正常')
  assert.equal(f[0].evidence[0][1], 2.39)
  assert.equal(diagFindings({ diag: {} }).length, 0)
  assert.equal(diagFindings({ diag: { start_stop: { starts: 20, starts_per_h: 20 } } }).find((x) => x.key === 'starts_frequency').level, '待改进')
})
test('dayLabel / startsByHour', () => {
  assert.deepEqual(dayLabel({ date: '2026-11-14', status: 'ok', attention: 5 }, '2026-11-14'), { date: '2026-11-14', label: '11-14 周六', sub: '草稿' })
  assert.equal(dayLabel({ date: '2026-11-13', status: 'ok', attention: 3 }, '2026-11-14').sub, '3 条发现')
  assert.equal(dayLabel({ date: '2026-11-12', status: 'ok', attention: 0 }, '2026-11-14').sub, '无异常')
  const h = startsByHour({ '11-14 00:00': 1, '11-14 10:00': 5 }, '2026-11-14', 21)
  assert.equal(h.length, 24); assert.equal(h[0], 1); assert.equal(h[1], 0); assert.equal(h[10], 5); assert.equal(h[22], null)
})
test('groupTimeline 合并 20 min 内的告警，去掉巡检元事件', () => {
  const g = groupTimeline([
    { kind: 'stat', time: '00:34', event: '保压段掉压' },
    { kind: 'alarm', time: '17:51', event: '严重告警：网关 gw-lab-01 离线，持续 15 分钟' },
    { kind: 'alarm', time: '17:53', event: '警告告警：ai8-lab 测点无数据，持续 41 秒' },
    { kind: 'alarm', time: '18:07', event: '警告告警：plug-c1 测点无数据，持续 41 秒' },
    { kind: 'alarm', time: '18:34', event: '严重告警：出口压力低于下限，持续 40 秒' },
    { kind: 'patrol', time: '21:08', event: 'AI 巡检首次发现：x' },
  ])
  assert.equal(g.length, 3)
  assert.equal(g[1].events.length, 3); assert.equal(g[1].end, '18:07'); assert.equal(g[1].level, 'c')
  assert.equal(g[1].title, '网关 离线 · 测点无数据 ×2')
  assert.equal(g[2].title, '严重告警：出口压力低于下限，持续 40 秒')
})
test('codex 复审：区间一端未核实、中文数字、启停数据不足、跳过', () => {
  assert.deepEqual(nums(splitNumbers('省电 3–4%', ['4%'])), ['3–4 % !'])
  const s = splitNumbers('年省四千元左右', ['四千元'])
  assert.deepEqual(nums(s), ['四千元 !'])
  assert.equal(diagFindings({ diag: { start_stop: { starts: 0, starts_per_h: null } } }).find((x) => x.key === 'starts_frequency').title, '启停频次：数据不足')
  assert.match(patrolState({ enabled: true, latest: { id: 1, status: 'skipped', error: 'daily budget', created_at: '2026-11-14T22:05:00+08:00' } }).reason, /跳过/)
})
test('cleanEvidence', async () => {
  const { cleanEvidence } = await import('../src/ai.js')
  const r = cleanEvidence([{ label: '泄漏', value: 0.316, unit: 'L/min' }, { label: '泄漏（平缓段）', value: 0.316, unit: 'L/min' }, { label: 'ended_unacked', value: 13, unit: '' }, { label: '年节电', value: 34, unit: 'kWh/年' }])
  assert.deepEqual(r.map((x) => x.label), ['泄漏', '年节电'])
})
