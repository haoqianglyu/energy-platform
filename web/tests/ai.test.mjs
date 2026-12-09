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
// ---------- 时间线合并（规划条目 21）：新记录的告警行带 start_at / end_at / active / objects / gateway ----------
const D = '2026-11-13T'
/** 一条新式告警行。st / en 只写 HH:MM:SS；en = null → 仍在持续；en 带日期就原样用 */
const al = (st, en, objects, gateway, event = '警告告警：测点无数据，持续 1 分钟') => ({
  kind: 'alarm', time: st.slice(0, 5), event, start_at: `${D}${st}+08:00`,
  end_at: en == null ? null : en.includes('T') ? en : `${D}${en}+08:00`, active: en == null, objects, gateway,
})
const shape = (g) => g.map((x) => [x.time, x.end, x.ongoing, x.events.length])

test('groupTimeline：相隔 5 分钟、对象无关的两条告警是两行', () => {
  // 钉（验收）：两条告警在不同网关下的不同设备上，开始时间只差 5 分钟 → 不合并。去掉「对象相关」这个条件 → 并成一行，红
  const g = groupTimeline([al('17:51:00', '17:52:00', ['meter-a1'], 'gw-a-01'), al('17:56:00', '17:57:00', ['ai-b1'], 'gw-b-01')])
  assert.deepEqual(shape(g), [['17:51', '17:52', false, 1], ['17:56', '17:57', false, 1]])
})
test('groupTimeline：同一对象、或同一网关下，时间接得上才合并；不相关的夹在中间不打断', () => {
  // 钉：网关离线 + 它下面的设备（gateway 相同）合成一件；夹在中间的别处告警单独一行；同一对象再次告警也合并。
  // 把「往前找相关的那一件」改回只看上一行 → 17:58 那条合不进去，红
  const g = groupTimeline([
    al('17:51:00', '18:06:00', ['gw-a-01'], 'gw-a-01', '严重告警：网关 gw-a-01 离线，持续 15 分钟'),
    al('17:56:00', '17:57:00', ['ai-b1'], 'gw-b-01', '警告告警：ai-b1 传感器断线，持续 1 分钟'),
    al('17:58:00', '18:07:00', ['meter-a1'], 'gw-a-01', '警告告警：meter-a1 测点无数据，持续 9 分钟'),
    al('18:01:00', '18:02:00', ['ai-b1'], null, '警告告警：ai-b1 传感器断线，持续 1 分钟'),
  ])
  assert.deepEqual(shape(g), [['17:51', '18:07', false, 2], ['17:56', '18:02', false, 2]])
  assert.equal(g[0].title, '网关 离线 · 测点无数据'); assert.equal(g[0].level, 'c'); assert.equal(g[1].level, 'w')
})
test('groupTimeline：用真实的恢复时间量间隔，不用上一条的开始时刻', () => {
  // 钉（原因 4）：网关离线 17:00–18:30。18:25 它下面的设备告警 → 那时网关还没恢复，合并（旧办法按开始时刻算隔了 85 分钟，不合并）；
  // 18:45 再来一条，离恢复 15 分钟，合并；19:10 离上一次恢复（18:46）24 分钟，另起一行（旧办法按开始时刻 18:45 算是 25 分钟，
  // 这里特意让「按开始算」和「按恢复算」都超过 20，下面再单独钉一条只差在恢复时间上的）。
  const gw = (st, en) => al(st, en, ['meter-a1'], 'gw-a-01')
  const g = groupTimeline([al('17:00:00', '18:30:00', ['gw-a-01'], 'gw-a-01'), gw('18:25:00', '18:26:00'), gw('18:45:00', '18:46:00'), gw('19:10:00', '19:11:00')])
  assert.deepEqual(shape(g), [['17:00', '18:46', false, 3], ['19:10', '19:11', false, 1]])
  // 同一对象：第一条 10:00–10:40，第二条 10:55 开始。离恢复 15 分钟 → 合并；按开始时刻算是 55 分钟。把 _t1 改成用开始时刻 → 红
  assert.deepEqual(shape(groupTimeline([gw('10:00:00', '10:40:00'), gw('10:55:00', '10:56:00')])), [['10:00', '10:56', false, 2]])
  // 反过来：第一条 10:00–10:01，第二条 10:25 开始，离恢复 24 分钟 → 两行
  assert.deepEqual(shape(groupTimeline([gw('10:00:00', '10:01:00'), gw('10:25:00', '10:26:00')])), [['10:00', '10:01', false, 1], ['10:25', '10:26', false, 1]])
  // 间隔可调
  assert.equal(groupTimeline([gw('10:00:00', '10:01:00'), gw('10:25:00', '10:26:00')], 30).length, 1)
})
test('groupTimeline：仍在持续、跨零点、恢复时间缺失', () => {
  const gw = (st, en) => al(st, en, ['meter-a1'], 'gw-a-01')
  // 仍在持续的一直算没恢复：几个小时后同一对象的告警仍并进来，这一行标 ongoing、不写恢复时刻
  assert.deepEqual(shape(groupTimeline([gw('09:00:00', null), gw('15:00:00', '15:01:00')])), [['09:00', '09:00', true, 2]])
  // 合并后的标题不重复写「（进行中）」，同一类数成 ×N
  const act = { ...gw('09:00:00', null), event: '警告告警：meter-a1 测点无数据（进行中）' }
  assert.equal(groupTimeline([act, { ...gw('09:10:00', '09:11:00'), event: '警告告警：meter-a1 测点无数据，持续 60 秒' }])[0].title, '测点无数据 ×2')
  // 恢复在第二天 / 更晚：写「次日 HH:MM」「MM-DD HH:MM」
  assert.equal(groupTimeline([gw('23:50:00', '2026-11-14T01:10:00+08:00')])[0].end, '次日 01:10')
  assert.equal(groupTimeline([gw('23:50:00', '2026-11-16T08:05:00+08:00')])[0].end, '11-16 08:05')
  // 没恢复时间又不是进行中（数据不全）：只当它持续到开始那一刻，不报错
  const odd = { ...gw('10:00:00', '10:01:00'), end_at: undefined }
  assert.deepEqual(shape(groupTimeline([odd, gw('10:15:00', '10:16:00'), gw('10:50:00', '10:51:00')])), [['10:00', '10:16', false, 2], ['10:50', '10:51', false, 1]])
})
test('groupTimeline：对象不明的不合并；全站告警按类型分', () => {
  // 钉：对象键为空、网关未知的告警，同一分钟也各占一行（拿不准就分开）
  assert.equal(groupTimeline([al('10:00:00', '10:05:00', [], null), al('10:00:30', '10:05:00', [], null), al('10:01:00', '10:02:00', undefined, undefined)]).length, 3)
  // 全站告警的对象键带规则名：同一类 20 分钟内再报 → 合并；另一类 → 分开
  const g = groupTimeline([al('10:00:00', '10:01:00', ['全站/出口压力低'], null), al('10:03:00', '10:04:00', ['全站/压力带偏宽'], null), al('10:10:00', '10:11:00', ['全站/出口压力低'], null)])
  assert.deepEqual(shape(g), [['10:00', '10:11', false, 2], ['10:03', '10:04', false, 1]])
})
test('groupTimeline：旧记录（没有 start_at）显示和改之前一样', () => {
  // 钉：旧日报的告警行只有 time / event / kind，没有恢复时间和对象 → 沿用旧办法（和上一行的开始时刻相隔 ≤ 20 分钟就合并），
  // 结果的 time / end / events / level / title 和改之前逐项相同，不报错。把旧办法那一支删掉 → 红
  const old = [
    { kind: 'alarm', time: '17:51', event: '严重告警：网关 gw-lab-01 离线，持续 15 分钟' },
    { kind: 'alarm', time: '17:53', event: '警告告警：ai8-lab 测点无数据，持续 41 秒' },
    { kind: 'stat', time: '18:00', event: '18–19 点启停最多，5 次' },
    { kind: 'alarm', time: '18:07', event: '警告告警：plug-c1 测点无数据，持续 41 秒' },
    { kind: 'alarm', time: '18:20', event: '警告告警：plug-c1 测点无数据（进行中）' },
  ]
  assert.deepEqual(groupTimeline(old), [
    { time: '17:51', end: '17:53', ongoing: false, kind: 'alarm', level: 'c', title: '网关 离线 · 测点无数据',
      events: ['严重告警：网关 gw-lab-01 离线，持续 15 分钟', '警告告警：ai8-lab 测点无数据，持续 41 秒'] },
    { time: '18:00', end: '18:00', ongoing: false, kind: 'stat', level: '', title: '18–19 点启停最多，5 次', events: ['18–19 点启停最多，5 次'] },
    { time: '18:07', end: '18:20', ongoing: false, kind: 'alarm', level: 'w', title: '测点无数据 · 测点无数据（进行中）',   // 标题里带着「（进行中）」是改之前就有的写法，旧记录照旧
      events: ['警告告警：plug-c1 测点无数据，持续 41 秒', '警告告警：plug-c1 测点无数据（进行中）'] },
  ])
  // 字段不全、类型不对也不报错：start_at 解析不了的按旧记录处理
  assert.equal(groupTimeline([{ kind: 'alarm', time: '10:00', event: 'x', start_at: 'abc', objects: 'meter-a1' }, null && {}, { kind: 'alarm', event: 'y' }].filter(Boolean)).length, 2)
  assert.deepEqual(groupTimeline(null), [])
})
test('groupTimeline：造的回放数据（tests/fixtures/patrol_replay_synthetic.json，后端测试读同一份）', async () => {
  const { readFile } = await import('node:fs/promises')
  const fx = JSON.parse(await readFile(new URL('../../tests/fixtures/patrol_replay_synthetic.json', import.meta.url), 'utf8'))
  const rows = groupTimeline(fx.expected.timeline)
  assert.deepEqual(rows.map((x) => ({ time: x.time, end: x.end, ongoing: x.ongoing, n: x.events.length })),
    fx.expected.rows.map(({ time, end, ongoing, n }) => ({ time, end, ongoing, n })))
  assert.equal(rows[0].title, fx.expected.rows[0].title)
  // 对照：同一段数据去掉新字段（= 旧记录），按旧办法 17:56 那条对象无关的告警会并进网关离线那一件
  const legacy = groupTimeline(fx.expected.timeline.map(({ time, event, kind }) => ({ time, event, kind })))
  assert.deepEqual(legacy.map((x) => ({ time: x.time, n: x.events.length })), fx.expected.rows_before)
})
test('groupTimeline：12 月 4 日彩排的数据（tests/fixtures/patrol_replay_20261204.json，线上只读导出、已改名，后端测试读同一份）', async () => {
  // 钉：6 条告警在时间线上是 3 行——网关离线和它下面三台设备的测点无数据合成一行（11:12–11:27，用的是 pump-1 真实的恢复时间），
  // 「出口压力低」（站级告警，11:16）单独一行，「加卸载频繁」（没接网关的空压机，仍在持续）单独一行；每行包含哪几条逐条比对。
  // 对照：当时存下来的时间线（旧记录，只有 time / event / kind）按旧办法是 2 行，出口压力低被并进了网关那一件。
  const { readFile } = await import('node:fs/promises')
  const fx = JSON.parse(await readFile(new URL('../../tests/fixtures/patrol_replay_20261204.json', import.meta.url), 'utf8'))
  const pick = (rows, keys) => rows.map((x) => Object.fromEntries(keys.map((k) => [k, x[k]])))
  const rows = groupTimeline(fx.expected.timeline)
  assert.equal(rows.length, 3)
  assert.deepEqual(pick(rows, ['time', 'end', 'ongoing', 'events']), fx.expected.rows)
  assert.equal(rows.flatMap((x) => x.events).length, 5)                      // 后端 5 行（同规则同网关同一段的两条已合成「× 2」），一行不丢
  assert.ok(!rows[0].events.some((e) => e.includes('出口压力低')))
  const before = groupTimeline(fx.recorded.timeline)
  assert.equal(before.length, 2)
  assert.deepEqual(pick(before, ['time', 'end', 'events']), fx.expected.rows_before)
  assert.ok(before[0].events.some((e) => e.includes('出口压力低')))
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
