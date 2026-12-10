import { test } from 'node:test'
import assert from 'node:assert/strict'
import { splitNumbers, unverifiedFor, patrolState, savingText, diagFindings, dayLabel, startsByHour, groupTimeline, evText, reviewDurText, humanDuration, savingSortKey } from '../src/ai.js'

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
test('savingText / savingSortKey：后端判为可忽略的只写「可忽略（年省不足 10 元）」，不出区间数字，排在节省机会最后（产品决策 A1）', () => {
  // 有电价只按金额：年节电 400–500 kWh 但年省不足 10 元也算可忽略，排序不能按 kWh 排到前面
  const neg = { kwh_per_year: [400, 500], cny_per_year: [3, 5], method: 'm', negligible: true, negligible_text: '可忽略（年省不足 10 元）' }
  const s = savingText(neg)
  assert.deepEqual([s.v, s.u, s.cny, s.method, s.est], ['可忽略（年省不足 10 元）', '', '', '', false])
  const big = { kwh_per_year: [5.9, 7.9] }, none = null
  const order = [neg, none, big].sort((a, b) => savingSortKey(b) - savingSortKey(a))
  assert.deepEqual(order, [big, neg, none])
})
test('humanDuration / evText / reviewDurText：与后端 fmt_qty 同口径；一次性事件写「一次性事件」', () => {
  const cases = { 0: '0 秒', 45: '45 秒', 95: '1 分钟 35 秒', 600: '10 分钟', 12000: '3 小时 20 分钟', 86400: '约 1 天', 551820: '约 6 天 9 小时' }
  for (const [k, v] of Object.entries(cases)) assert.equal(humanDuration(+k), v)
  assert.equal(humanDuration(null), '—'); assert.equal(humanDuration(-5), '—'); assert.equal(humanDuration(Infinity), '—')
  assert.equal(evText({ value: 86400, unit: 's', text: '约 1 天' }), '约 1 天')                                     // 新记录：后端给的 text
  assert.equal(evText({ value: 86400, unit: 's', path: 'items[网关离线|gw|2026-12-03T05:48:03].duration_s' }), '约 1 天')   // 旧记录的告警时长
  assert.equal(evText({ value: 30, unit: 'h', path: 'starts_per_h' }), '30 h')                                         // 速率不当时长
  assert.equal(evText({ value: [3, 4], unit: '%' }), '3–4 %')
  assert.equal(reviewDurText({ rule_id: 'gateway_new_ip', total_duration_s: 86400, duration_text: '一次性事件' }), '一次性事件')
  assert.equal(reviewDurText({ rule_id: 'gateway_offline', total_duration_s: 86400 }), '约 1 天')
  assert.equal(reviewDurText({ total_duration_s: 86400, duration_text: '约 1 天' }), '约 1 天')
})
test('groupTimeline：跨日行和一次性事件（tests/fixtures/timeline_carried_over.json，后端测试钉住同一份）', async () => {
  const { readFile } = await import('node:fs/promises')
  const fx = JSON.parse(await readFile(new URL('../../tests/fixtures/timeline_carried_over.json', import.meta.url), 'utf8'))
  const got = groupTimeline(fx.rows).map((g) => [g.time, g.end, g.ongoing, g.title])
  assert.deepEqual(got, [
    ['00:00', '12-12 08:00', false, '警告告警：插座断电，自 12-01 08:00 起，至 24:00 未恢复'],   // 跨多日：恢复时刻按报告日算
    ['00:00', '次日 03:00', false, '警告告警：LoRa 离线，自 12-07 10:00 起，至 24:00 未恢复'],
    ['00:00', '01:30', false, '警告告警：测点无数据，自 12-08 23:00 起，01:30 恢复'],              // 当天恢复：不是「次日 01:30」
    ['00:00', '00:00', true, '警告告警：网关 gw-1 离线，自 12-03 05:48 起'],                         // 时间列「进行中」，标题不再写「仍在持续」
    ['06:00', '06:00', false, '警告告警：网关来源 IP 变化（一次性事件）'],                            // 一次性事件不算进行中
  ])
  for (const g of groupTimeline(fx.rows)) {
    assert.ok(!(g.ongoing && /仍在持续|进行中/.test(g.title)), g.title)
    if (/一次性事件/.test(g.title)) assert.equal(g.ongoing, false)
  }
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
const DOWN = (st, en, gw = 'gw-a-01') => al(st, en, [`网关/${gw}`], gw, `严重告警：网关 ${gw} 离线，持续 15 分钟`)
test('groupTimeline：同一对象、或网关离线和它下面的设备，时间重叠才合并；不相关的夹在中间不打断', () => {
  // 钉：网关离线 + 它下面的设备（开始时网关还断着）合成一件；夹在中间的别处告警单独一行；同一对象再次告警也合并。
  // 把「往前找相关的那一件」改回只看上一行 → 17:58 那条合不进去，红
  const g = groupTimeline([
    DOWN('17:51:00', '18:06:00'),
    al('17:56:00', '17:57:00', ['ai-b1'], 'gw-b-01', '警告告警：ai-b1 传感器断线，持续 1 分钟'),
    al('17:58:00', '18:07:00', ['meter-a1'], 'gw-a-01', '警告告警：meter-a1 测点无数据，持续 9 分钟'),
    al('18:01:00', '18:02:00', ['ai-b1'], null, '警告告警：ai-b1 传感器断线，持续 1 分钟'),
  ])
  assert.deepEqual(shape(g), [['17:51', '18:07', false, 2], ['17:56', '18:02', false, 2]])
  assert.equal(g[0].title, '网关 离线 · 测点无数据'); assert.equal(g[0].level, 'c'); assert.equal(g[1].level, 'w')
  // 警告在前、严重后并进来：这一行升成严重（同一对象先警告后严重）。去掉升级那一句 → 红
  const up = groupTimeline([al('10:00:00', '10:30:00', ['c1'], null, '警告告警：c1 加卸载频繁，持续 30 分钟'), al('10:10:00', '10:12:00', ['c1'], null, '严重告警：c1 设备故障停机，持续 2 分钟')])
  assert.equal(up.length, 1); assert.equal(up[0].level, 'c')
  assert.equal(groupTimeline([al('10:00:00', '10:30:00', ['c1'], null, '警告告警：c1 加卸载频繁，持续 30 分钟')])[0].level, 'w')
})
test('groupTimeline：同一网关下的平级设备不合并；一条没恢复的告警不会把同网关下之后的告警都吸过来', () => {
  // 钉（自审建议 1 的那组数据）：四条都在 gw-1 下、互不相关，第一条一直没恢复 → 4 行，各写各的（改之前的旧办法也是 4 行）。
  // 把合并条件改回「同一网关下就算相关」→ 并成 1 行，红
  const four = [
    al('08:05:00', null, ['pt-9'], 'gw-1', '警告告警：pt-9 测点无数据（进行中）'),
    al('10:30:00', '10:31:00', ['meter-c1'], 'gw-1', '警告告警：meter-c1 测点无数据，持续 60 秒'),
    al('14:00:00', '14:02:00', ['ai8-01'], 'gw-1', '警告告警：ai8-01 传感器断线，持续 2 分钟'),
    al('19:40:00', '19:41:00', ['pump-1'], 'gw-1', '严重告警：pump-1 设备故障停机，持续 60 秒'),
  ]
  const g = groupTimeline(four)
  assert.deepEqual(shape(g), [['08:05', '08:05', true, 1], ['10:30', '10:31', false, 1], ['14:00', '14:02', false, 1], ['19:40', '19:41', false, 1]])
  assert.deepEqual(g.map((x) => x.level), ['w', 'w', 'w', 'c'])
  assert.equal(groupTimeline(four.map(({ time, event, kind }) => ({ time, event, kind }))).length, 4)   // 旧办法（等于改之前）
  // 同一分钟开始的两台平级设备，没有网关离线垫着，也是两行
  assert.equal(groupTimeline([al('10:00:00', '10:05:00', ['meter-a1'], 'gw-a-01'), al('10:00:20', '10:05:00', ['meter-a2'], 'gw-a-01')]).length, 2)
  // 有网关离线垫着：只认「开始时网关还断着」。网关 10:00–10:02 离线；10:01 开始的设备告警并进来（它到 11:00 才恢复）；
  // 10:30 另一台设备的告警 → 网关早恢复了，虽然这一件里还有没恢复的设备告警，也不并。把上下级的时间改成按整件的恢复时间量 → 红
  const d = groupTimeline([DOWN('10:00:00', '10:02:00'), al('10:01:00', '11:00:00', ['meter-a1'], 'gw-a-01'), al('10:30:00', '10:31:00', ['meter-a2'], 'gw-a-01')])
  assert.deepEqual(shape(d), [['10:00', '11:00', false, 2], ['10:30', '10:31', false, 1]])
  // 网关恢复后才开始的（哪怕只晚 1 秒）不算重叠，不并
  assert.equal(groupTimeline([DOWN('10:00:00', '10:02:00'), al('10:02:01', '10:03:00', ['meter-a1'], 'gw-a-01')]).length, 2)
  // 网关一直断着：之后它下面的设备告警都算在这一件里（网关还没恢复 = 时间重叠）；别的网关下面的不算
  const still = groupTimeline([DOWN('08:00:00', null), al('15:00:00', '15:01:00', ['meter-a1'], 'gw-a-01'), al('15:02:00', '15:03:00', ['ai-b1'], 'gw-b-01')])
  assert.deepEqual(shape(still), [['08:00', '08:00', true, 2], ['15:02', '15:03', false, 1]])
  // 网关的其他告警（配置下发失败：对象键「网关/编号/规则名」）不是上级：它一直没恢复，也不吸它下面设备的告警；同类的照常算同一个对象
  const cfg = (st, en) => al(st, en, ['网关/gw-a-01/配置下发失败'], 'gw-a-01', '警告告警：网关 gw-a-01 配置下发失败')
  assert.deepEqual(shape(groupTimeline([cfg('08:00:00', null), al('09:00:00', '09:01:00', ['meter-a1'], 'gw-a-01'), cfg('09:30:00', '09:31:00')])),
    [['08:00', '08:00', true, 2], ['09:00', '09:01', false, 1]])
  // 没接网关的设备（gateway 为空）不和任何网关离线算上下级
  assert.equal(groupTimeline([DOWN('10:00:00', '10:30:00'), al('10:05:00', '10:06:00', ['c1'], null)]).length, 2)
})
test('groupTimeline：用真实的恢复时间量间隔，不用上一条的开始时刻', () => {
  // 钉（原因 4）：网关离线 17:00–18:30。18:25 它下面的设备告警 → 那时网关还没恢复，合并（旧办法按开始时刻算隔了 85 分钟，不合并）；
  // 18:45 同一台设备再来一条，离它上次恢复（18:26）19 分钟，合并；19:10 离上一次恢复（18:46）24 分钟，另起一行。
  const gw = (st, en) => al(st, en, ['meter-a1'], 'gw-a-01')
  const g = groupTimeline([DOWN('17:00:00', '18:30:00'), gw('18:25:00', '18:26:00'), gw('18:45:00', '18:46:00'), gw('19:10:00', '19:11:00')])
  assert.deepEqual(shape(g), [['17:00', '18:46', false, 3], ['19:10', '19:11', false, 1]])
  // 同一对象：第一条 10:00–10:40，第二条 10:55 开始。离恢复 15 分钟 → 合并；按开始时刻算是 55 分钟。把 _t1 改成用开始时刻 → 红
  assert.deepEqual(shape(groupTimeline([gw('10:00:00', '10:40:00'), gw('10:55:00', '10:56:00')])), [['10:00', '10:56', false, 2]])
  // 反过来：第一条 10:00–10:01，第二条 10:25 开始，离恢复 24 分钟 → 两行
  assert.deepEqual(shape(groupTimeline([gw('10:00:00', '10:01:00'), gw('10:25:00', '10:26:00')])), [['10:00', '10:01', false, 1], ['10:25', '10:26', false, 1]])
  // 间隔可调
  assert.equal(groupTimeline([gw('10:00:00', '10:01:00'), gw('10:25:00', '10:26:00')], 30).length, 1)
  // 同一对象的间隔按这个对象自己上次恢复的时间量，不按整件的：网关离线 10:00–10:50，meter-a1 10:01–10:02 并在这一件里；
  // meter-a1 11:05 再报——网关已恢复（不重叠），离它自己上次恢复 63 分钟 → 另起一行。按整件的恢复时间（10:50）量就只隔 15 分钟，会错并 → 红
  assert.deepEqual(shape(groupTimeline([DOWN('10:00:00', '10:50:00'), gw('10:01:00', '10:02:00'), gw('11:05:00', '11:06:00')])),
    [['10:00', '10:50', false, 2], ['11:05', '11:06', false, 1]])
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
  // 没有时刻的行跟着前一行，排序时不挪位置（不跑到最前面）
  assert.deepEqual(groupTimeline([{ kind: 'stat', time: '10:00', event: 'a' }, { kind: 'stat', event: 'b' }, { kind: 'stat', time: '09:00', event: 'c' }]).map((x) => x.title), ['c', 'a', 'b'])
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
  // 钉：6 条告警在时间线上是 4 行——网关离线（11:12:57–11:13:28）和离线期间开始的两台设备测点无数据合成一行（11:12–11:27，
  // 用的是 pump-1 真实的恢复时间）；ai8-01 的测点无数据 11:15:21 才开始，那时网关已经恢复，单独一行；「出口压力低」（站级告警）
  // 单独一行；「加卸载频繁」（没接网关的空压机，仍在持续）单独一行。每行包含哪几条逐条比对。
  // 对照：当时存下来的时间线（旧记录，只有 time / event / kind）按旧办法是 2 行，出口压力低被并进了网关那一件。
  const { readFile } = await import('node:fs/promises')
  const fx = JSON.parse(await readFile(new URL('../../tests/fixtures/patrol_replay_20261204.json', import.meta.url), 'utf8'))
  const pick = (rows, keys) => rows.map((x) => Object.fromEntries(keys.map((k) => [k, x[k]])))
  const rows = groupTimeline(fx.expected.timeline)
  assert.equal(rows.length, 4)
  assert.deepEqual(pick(rows, ['time', 'end', 'ongoing', 'title', 'events']), fx.expected.rows)   // 含标题：「网关 离线 · 测点无数据 ×2」
  assert.equal(rows.flatMap((x) => x.events).length, 6)                      // 后端 6 行，一行不丢
  assert.equal(rows[0].alarms, 3)
  assert.ok(!rows[0].events.some((e) => e.includes('出口压力低')))
  const before = groupTimeline(fx.recorded.timeline)
  assert.equal(before.length, 2)
  assert.deepEqual(pick(before, ['time', 'end', 'events']), fx.expected.rows_before)
  assert.ok(before[0].events.some((e) => e.includes('出口压力低')))
})
test('groupTimeline：同一分钟里网关离线排在它下面设备告警的后面（后端按接口的开始时间倒序给），仍合成一件', () => {
  // 钉（Opus 第 1 轮必须修 1，评审附的复现原样）：合并前先按开始时刻排好。去掉排序 → 2 行，红
  const D = '2026-12-04T'
  const rows = groupTimeline([
    { kind: 'alarm', time: '11:13', event: '警告告警：测点无数据 × 2（pump-1 测点无数据、meter-c1 测点无数据）',
      start_at: `${D}11:13:08+08:00`, end_at: `${D}11:27:48+08:00`, active: false, objects: ['meter-c1', 'pump-1'], gateway: 'gw-replay-b1' },
    { kind: 'alarm', time: '11:13', event: '严重告警：网关 gw-replay-b1 离线，持续 28 秒',
      start_at: `${D}11:13:00+08:00`, end_at: `${D}11:13:28+08:00`, active: false, objects: ['网关/gw-replay-b1'], gateway: 'gw-replay-b1' },
  ])
  assert.equal(rows.length, 1)
  assert.deepEqual(rows[0].events.map((e) => e.slice(0, 9)), ['严重告警：网关 g', '警告告警：测点无数'])
})
test('groupTimeline：输入顺序打乱，结果不变；12 月 4 日的网关离线挪到 11:13:00 也一样合成一件', async () => {
  const { readFile } = await import('node:fs/promises')
  const load = async (f) => JSON.parse(await readFile(new URL(`../../tests/fixtures/${f}`, import.meta.url), 'utf8'))
  let seed = 11
  const shuffle = (a) => { const b = [...a]; for (let i = b.length - 1; i > 0; i--) { seed = (seed * 1103515245 + 12345) % 2147483648; const j = seed % (i + 1); [b[i], b[j]] = [b[j], b[i]] } return b }
  for (const f of ['patrol_replay_20261204.json', 'patrol_replay_synthetic.json']) {
    const tl = (await load(f)).expected.timeline
    // 开始时刻完全相同的两条（12 月 4 日 pump-1 和 meter-c1 都是 11:13:08）只能按输入顺序排，一行里的先后会不同；比较时把条目排一下
    const norm = (rows) => rows.map((x) => ({ ...x, events: [...x.events].sort() }))
    const want = norm(groupTimeline(tl))
    for (let k = 0; k < 20; k++) assert.deepEqual(norm(groupTimeline(shuffle(tl))), want, f)
    assert.deepEqual(norm(groupTimeline([...tl].reverse())), want, f)
  }
  // 网关离线改成 11:13:00 开始（28 秒，恢复时刻不变），和设备告警落在同一分钟；按接口的倒序给 → 仍是 4 行，第一行是网关离线 + 两台设备
  const fx = await load('patrol_replay_20261204.json')
  const tl = fx.expected.timeline.map((e) => (e.objects?.[0] === '网关/gw-replay-b1'
    ? { ...e, time: '11:13', start_at: '2026-12-04T11:13:00+08:00', event: '严重告警：网关 gw-replay-b1 离线，持续 28 秒' } : e))
  const desc = [...tl].sort((a, b) => (b.start_at || '').localeCompare(a.start_at || ''))
  const rows = groupTimeline(desc)
  assert.deepEqual(rows.map((x) => [x.time, x.end, x.events.length]), [['11:13', '11:27', 3], ['11:15', '11:15', 1], ['11:16', '11:16', 1], ['11:48', '11:48', 1]])
})
test('groupTimeline：同一件里的几台设备，各按自己的恢复时刻量「恢复后多久又报」', async () => {
  // 钉（Opus 第 1 轮建议 2）：12 月 4 日 meter-c1 11:15:52 恢复、pump-1 11:27:48 恢复，都并在网关那一件里（后端各占一行）。
  // meter-c1 11:40 再报：离它自己恢复 24 分钟 → 另起一行；pump-1 11:40 再报：离它恢复 12 分钟 → 并进来。
  // 把同一对象的间隔改成按整件的恢复时间量 → meter-c1 那条也并进来，红
  const { readFile } = await import('node:fs/promises')
  const fx = JSON.parse(await readFile(new URL('../../tests/fixtures/patrol_replay_20261204.json', import.meta.url), 'utf8'))
  const again = (code, ev) => ({ kind: 'alarm', time: '11:40', event: ev, start_at: '2026-12-04T11:40:00+08:00', end_at: '2026-12-04T11:41:00+08:00',
    active: false, objects: [code], gateway: 'gw-replay-b1' })
  const m = groupTimeline([...fx.expected.timeline, again('meter-c1', '警告告警：meter-c1 测点无数据，持续 60 秒')])
  assert.deepEqual(m.map((x) => [x.time, x.events.length]), [['11:12', 3], ['11:15', 1], ['11:16', 1], ['11:40', 1], ['11:48', 1]])
  const p = groupTimeline([...fx.expected.timeline, again('pump-1', '警告告警：pump-1 测点无数据，持续 60 秒')])
  assert.deepEqual(p.map((x) => [x.time, x.end, x.events.length]), [['11:12', '11:41', 4], ['11:15', '11:15', 1], ['11:16', '11:16', 1], ['11:48', '11:48', 1]])
})
test('groupTimeline：单条、仍在持续的新记录，标题里不再重复「（进行中）」（时间列已经写了）；旧记录照旧', () => {
  const one = al('21:00:00', null, ['lora-b2'], 'gw-b-01', '警告告警：LoRa 离线：lora-b2（进行中）')
  const g = groupTimeline([one])
  assert.equal(g[0].ongoing, true); assert.equal(g[0].title, '警告告警：LoRa 离线：lora-b2'); assert.deepEqual(g[0].events, [one.event])
  assert.equal(groupTimeline([{ kind: 'alarm', time: '21:00', event: one.event }])[0].title, one.event)
})
test('groupTimeline：网关恢复时刻夹在同一分钟两台设备之间（tests/fixtures/timeline_gateway_recovery.json，后端测试读同一份）', async () => {
  // 钉（Codex 第 1 轮必须修 1）：网关 11:13:00–11:13:20 离线；a 11:13:10 开始（离线期间）→ 并进网关那一件；b 11:13:30、c 11:13:40
  // 开始时网关已恢复，是平级设备 → 各自一行。后端每台一行、各带自己的开始时刻。把上下级改成按整件 / 整行的时刻量 → 红
  const { readFile } = await import('node:fs/promises')
  const fx = JSON.parse(await readFile(new URL('../../tests/fixtures/timeline_gateway_recovery.json', import.meta.url), 'utf8'))
  const rows = groupTimeline(fx.timeline)
  assert.deepEqual(rows.map((x) => ({ time: x.time, end: x.end, events: x.events })), fx.rows)
  assert.deepEqual(groupTimeline([...fx.timeline].reverse()).map((x) => x.events), fx.rows.map((x) => x.events))
})
test('groupTimeline：合并行的标题把后端「× N（…）」的写法数成条数，不留下残缺的括号；旧记录照旧', () => {
  // 钉（Opus 第 2 轮提到的标题）：同一台设备两个测点同一分钟（后端写成一条「× 2（…）」）+ 网关离线 → 「网关 离线 · 传感器断线 ×2」，
  // 这一件 3 条告警。原来是「网关 离线 · 传感器断线 × （ 传感器断线、 传感器断线）」
  const D2 = '2026-12-04T'
  const rows = groupTimeline([
    { kind: 'alarm', time: '11:12', event: '严重告警：网关 gw-x 离线，持续 31 秒', start_at: `${D2}11:12:57+08:00`, end_at: `${D2}11:13:28+08:00`, active: false, objects: ['网关/gw-x'], gateway: 'gw-x' },
    { kind: 'alarm', time: '11:13', event: '警告告警：传感器断线 × 2（ai-b1:p1 传感器断线、ai-b1:p2 传感器断线）', start_at: `${D2}11:13:08+08:00`, end_at: `${D2}11:14:00+08:00`, active: false, objects: ['ai-b1'], gateway: 'gw-x' },
  ])
  assert.equal(rows.length, 1)
  assert.equal(rows[0].title, '网关 离线 · 传感器断线 ×2')
  assert.equal(rows[0].alarms, 3)
  // 旧记录（没有 start_at）的标题不动，也没有 alarms
  const old = groupTimeline([{ kind: 'alarm', time: '11:12', event: '严重告警：网关 gw-x 离线，持续 31 秒' }, { kind: 'alarm', time: '11:13', event: '警告告警：测点无数据 × 2（pump-1 测点无数据、meter-c1 测点无数据）' }])
  assert.equal(old[0].title, '网关 离线 · 测点无数据 × （ 测点无数据、 测点无数据）'); assert.equal(old[0].alarms, undefined)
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
