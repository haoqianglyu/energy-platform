// 自动化 A 期 R6：提醒类规则的模拟（/api/admin/projects/{id}/automation/*）。形状照 newco/api_admin_rules.py、api_admin_rule_versions.py，后端才是最终裁决；状态存在内存里。
// 开关：localStorage['newco.mockAutomation'] = '1'（me.js 同一个键）。种子：21（惠山一号）和 31（演示空压站，只读角色用）有 5 条；其余站没有。
// localStorage['newco.mock.rulesCase'] = 'stopped'：判定线程停了（设计图 7）；'conflict'：存草稿总说别人刚改过；'down'：存草稿总是 500；'raced'：退回时总说规则刚被停用。
const flag = (k) => { try { return localStorage.getItem(k) || '' } catch { return '' } }
const err = (status, detail, code) => ({ status, json: { detail, code } })
const ok = (json, status = 200) => ({ status, json })
const ago = (h) => new Date(Date.now() - h * 3600e3).toISOString()
const db = new Map()
let nextId = 100

const DEVS = [
  { id: 1, code: 'ai8-01', name: '出口总管压力变送器', states: ['offline'], points: [{ key: 'p_outlet', name: '出口压力', unit: 'MPa', range: [0, 1.6], interval_s: 1 }] },
  { id: 2, code: 'ai8-02', name: '储气罐压力变送器', states: ['offline'], points: [{ key: 'p_tank', name: '储气罐压力', unit: 'MPa', range: [0, 1.6], interval_s: 1 }] },
  { id: 3, code: 'comp-01', name: '1# 空压机', states: ['running', 'stopped', 'fault', 'offline'], points: [{ key: 'run', name: '运行信号', unit: '', range: null, interval_s: 10 }, { key: 'fault', name: '故障信号', unit: '', range: null, interval_s: 10 }] },
  { id: 4, code: 'meter-c1', name: '1# 空压机电表', states: ['offline'], points: [{ key: 'p_total', name: '总有功功率', unit: 'kW', range: null, interval_s: 5 }] },
]
const C = (trigger, kw = {}) => ({ schema: 'newco.rule/1', trigger, hold: { for_s: 0, clear_after_s: 120 }, actions: [{ type: 'alarm', severity: 'warning' }], ...kw })
const LOW = C({ type: 'threshold', targets: [1], key: 'p_outlet', op: '<', value: 0.6, clear: 0.62 }, { hold: { for_s: 180, clear_after_s: 120 }, actions: [{ type: 'alarm', severity: 'critical', title: '出口压力偏低' }],
  conditions: { op: 'and', items: [{ type: 'period', days: 'workday', during: ['08:00', '20:00'] }] } })
const LOW2 = { ...LOW, hold: { for_s: 300, clear_after_s: 120 }, conditions: { op: 'and', items: [...LOW.conditions.items, { op: 'or', items: [{ type: 'state', device: 3, is: 'running' }, { type: 'compare', device: 2, key: 'p_tank', op: '<', value: 0.65 }] }] } }

// 一句人话和问题清单的简版：够看界面，完整口径在 newco/rule_core.py、rule_schema.py
const dev = (i) => DEVS.find((d) => d.id === i), num = (v) => typeof v === 'number'
const dur = (s) => (s && s % 3600 === 0 ? `${s / 3600} 小时` : s && s % 60 === 0 ? `${s / 60} 分钟` : `${s} 秒`)
const point = (id, key) => dev(id)?.points.find((p) => p.key === key)
function check(c) {
  const out = [], e = (path, msg, code = 'missing') => out.push({ level: 'error', code, msg, path }), t = c?.trigger || {}
  const val = (o, p, id) => { if (o.value == null) e(`${p}.value`, '还没填'); else if (!num(o.value)) e(`${p}.value`, '要填数字', 'bad_value')
    else { const g = point(id, o.key)?.range; if (g && (o.value < g[0] || o.value > g[1])) e(`${p}.value`, `超出这个读数的量程（${g[0]} 到 ${g[1]}）`, 'out_of_range') } }
  if (!t.type) e('trigger.type', '选一种开始方式')
  if (t.type && t.type !== 'schedule' && !t.targets?.length) e('trigger.targets', '要选设备')
  if (t.type === 'threshold') { if (!t.key) e('trigger.key', '要选读数'); val(t, 'trigger', t.targets?.[0])
    if (num(t.clear) && num(t.value) && (t.op[0] === '<' ? t.clear <= t.value : t.clear >= t.value)) e('trigger.clear', `要比 ${t.value} ${t.op[0] === '<' ? '高' : '低'}，不然分不清是不是恢复了`, 'bad_clear') }
  const leaf = (x, p) => { if (x.type === 'compare') { if (!x.device) e(`${p}.device`, '还没填'); if (!x.key) e(`${p}.key`, '还没填'); val(x, p, x.device) } else if (x.type === 'state' && !x.device) e(`${p}.device`, '还没填') }
  ;(c?.conditions?.items || []).forEach((x, i) => (x.items ? x.items.forEach((y, j) => leaf(y, `conditions.items.${i}.items.${j}`)) : leaf(x, `conditions.items.${i}`)))
  if (!c?.actions?.find((a) => a.type === 'alarm')?.severity) e('actions.0.severity', '还没填')
  return out
}
function parts(c, action = true) {
  if (!c || check(c).some((i) => i.code === 'missing' || i.code === 'bad_value')) return null
  const t = c.trigger, OP = { '<': '低于', '<=': '不高于', '>': '高于', '>=': '不低于' }, ST = { running: '正在运行', stopped: '停着', fault: '有故障', offline: '离线' }
  const ts = t.targets || [], nm = (i) => dev(i)?.name || `设备 ${i}（已移出）`
  const who = (ids) => (ids.length > 3 ? `${nm(ids[0])}等 ${ids.length} 台设备` : ids.map(nm).join('、')) + (ids.length > 1 ? '其中任意一台' : '')
  const ref = (d) => (d !== '$target' ? nm(d) : ts.length === 1 ? nm(ts[0]) : '这台设备'), real = (d) => (d === '$target' ? ts : [d])   // $target = 触发的那台设备
  const lv = (o, ids) => { const p = point(ids[0], o.key); return `${p?.name || o.key}${o.agg === 'avg' ? ` ${dur(o.window_s)}平均值` : ''}${OP[o.op]} ${o.value}${p?.unit ? ` ${p.unit}` : ''}` }
  const per = (o) => `${(o.calendar === false ? { workday: '周一到周五', offday: '周六、周日' } : { workday: '工作日', offday: '休息日' })[o.days] || (Array.isArray(o.days) ? `每${o.days.map((d) => `周${'一二三四五六日'[d - 1]}`).join('、')}` : '每天')} ${o.at || (o.during ? `${o.during[0]} 到${o.during[1] < o.during[0] ? '次日' : ''} ${o.during[1]}` : '')}`.trim()
  const one = (x) => (x.items ? `（${x.items.map(one).join(x.op === 'or' ? '，或者' : '，并且')}）` : x.type === 'compare' ? lv(x, real(x.device)) : x.type === 'state' ? ref(x.device) + ST[x.is] : x.type === 'period' ? per(x) : `${[...new Set(x.devices.map(ref))].join('、')} ${dur(x.within_s || 180)}内有数据`)
  const main = t.type === 'threshold' ? lv(t, t.targets) : t.type === 'state_change' ? who(t.targets) + ST[t.to] : t.type === 'data_gap' ? `${who(t.targets)}${t.keys?.length ? `的${t.keys.map((k) => point(t.targets[0], k)?.name || k).join('、')}${t.keys.length > 1 ? '其中任意一个' : ''}` : ''}超过 ${dur(t.gap_s)}没有数据` : per(t)
  const out = [[main, 'b']], xs = c.conditions?.items || [], f = c.hold?.for_s, sev = c.actions.find((a) => a.type === 'alarm').severity
  if (xs.length) out.push(['，并且', ''], [c.conditions.op === 'or' && xs.length > 1 ? `（${xs.map(one).join('，或者')}）` : xs.map(one).join('，并且'), 'b'])
  if (f) out.push(['，连续 ', ''], [dur(f), 'b'])
  return action ? [...out, ['，就产生一条', ''], [`${{ critical: '严重', warning: '警告', info: '提示' }[sev]}级告警`, sev], ['。', '']] : out
}

/** 去掉写不写都一样的部分（同 rule_core._same），只用来比两版 */
function tidy(x) {
  if (Array.isArray(x)) return x.map(tidy)
  if (!x || typeof x !== 'object') return x
  const o = Object.fromEntries(Object.entries(x).filter(([k, v]) => v != null && v !== '' && !(Array.isArray(v) && !v.length) && !(k === 'agg' && v === 'last') && !(k === 'within_s' && v === 180)).map(([k, v]) => [k, tidy(v)]).sort(([p], [q]) => (p < q ? -1 : 1)))
  for (const k of ['targets', 'devices', 'keys', 'days']) if (Array.isArray(o[k])) o[k] = o[k].sort()
  if (o.days === 'all' || o.days?.length === 7 && Array.isArray(o.days)) delete o.days
  if (!['workday', 'offday'].includes(o.days) || o.calendar === true) delete o.calendar
  if (x.items) {
    o.items = (o.items || []).flatMap((v) => (v.items && (v.items.length === 1 || v.op === x.op) ? v.items : [v])).sort((p, q) => (JSON.stringify(p) < JSON.stringify(q) ? -1 : 1))
    if (o.items.length === 1 && o.items[0].items) return o.items[0]
    if (o.items.length < 2) delete o.op
  }
  return o
}
/** 两版差在哪，项目和说法同 rule_core.changes（tests/fixtures/rule_changes_cases.json 两边都拿来对） */
export function diff(a, b) {
  if (!a || !b || !parts(a) || !parts(b)) return null
  a = tidy(a); b = tidy(b)
  const out = [], J = JSON.stringify, put = (k, p, q) => p !== q && out.push([k, p, q]), val = (v) => (v == null ? '没填' : String(v)), al = (c) => c.actions.find((i) => i.type === 'alarm')
  const start = (c) => parts({ ...c, conditions: undefined }, false)[0][0], bare = ({ clear: _c, ...t }) => J(t), rest = (c) => J(c.actions.filter((i) => i.type !== 'alarm'))
  const say = (x) => { const s = parts({ ...a, conditions: { op: 'and', items: [x] } }, false)[2][0]; return s[0] === '（' && s.at(-1) === '）' ? s.slice(1, -1) : s }
  put('开始', start(a), start(b)); if (!out.length && bare(a.trigger) !== bare(b.trigger)) out.push(['开始', '', '改了设备或时间'])
  put('恢复值', val(a.trigger.clear), val(b.trigger.clear))
  const added = [...(b.conditions?.items || [])]
  for (const x of a.conditions?.items || []) { const i = added.findIndex((y) => J(y) === J(x)); if (i < 0) out.push(['去掉条件', say(x), '']); else added.splice(i, 1) }
  added.forEach((x) => out.push(['新增条件', '', say(x)]))
  const op = (c) => (c.conditions?.op === 'or' ? '满足一条就行' : '全部满足'), SEVN = { critical: '严重', warning: '警告', info: '提示' }
  put('几个条件', op(a), op(b)); put('连续多久', dur(a.hold?.for_s || 0), dur(b.hold?.for_s || 0)); put('恢复要持续', dur(a.hold?.clear_after_s ?? 120), dur(b.hold?.clear_after_s ?? 120))
  put('级别', SEVN[al(a).severity], SEVN[al(b).severity]); put('告警标题', al(a).title || '自动', al(b).title || '自动'); if (rest(a) !== rest(b)) out.push(['通知', '', '有改动'])
  return out
}

// ---------- 版本、触发记录（R7）----------
const extras = (c) => { const t = c.trigger, p = t.key && point(t.targets[0], t.key), has = t.clear != null, avg = t.agg === 'avg' ? ` ${dur(t.window_s)}平均值` : ''
  return [['怎样算恢复', `${t.type === 'threshold' ? `${p?.name || t.key}${avg}${has ? '回到' : { '<': '不再低于', '<=': '高于', '>': '不再高于', '>=': '低于' }[t.op]} ${has ? t.clear : t.value}${p?.unit ? ` ${p.unit}` : ''}${has ? (t.op[0] === '<' ? ' 以上' : ' 以下') : ''}${c.conditions?.items?.length ? '，或者别的条件不满足了' : ''}` : '上面说的情况没有了'}${c.hold?.clear_after_s === 0 ? '' : `，持续 ${dur(c.hold?.clear_after_s ?? 120)}`}`],
    ['告警标题', c.actions.find((a) => a.type === 'alarm').title || '用规则名']] }
const said = (a, b) => (a ? diff(a, b).map(([k, p, q]) => `${k}：${p && q ? `${p} → ${q}` : p || q}`).join('；') || '内容没有变化' : '第一版')
/** 发一版：摘要和上一版比 */
function addVersion(r, content, kw = {}) { r.versions.unshift({ seq: r.versions.length + 1, content, summary: said(r.versions[0]?.content, content), note: '', rollback_of_seq: null, created_by: '张工', created_at: ago(0), ...kw }) }
const F = (text, value, ok, kw = {}) => ({ text, value, ok, any: null, alt: null, blocks: ok === false, ...kw })
function runs(r) {
  if (r.name === '出口压力偏低') { const day = F('工作日 08:00 到 20:00', null, true), T = { subject: 'ai8-01', device: '出口总管压力变送器' }
    return [{ ...T, kind: 'fired', at: ago(3), seq: 2, alarm_id: 1203, facts: [F('出口压力低于 0.6 MPa', '0.58 MPa', true), day], open: true },
      { ...T, kind: 'skipped_unknown', at: ago(20), seq: 2, facts: [F('出口压力低于 0.6 MPa', null, null), day] },
      { ...T, kind: 'cleared', at: ago(50.6), seq: 1, alarm_id: 1188, facts: [F('出口压力低于 0.62 MPa', '0.634 MPa', false), day] },
      { ...T, kind: 'fired', at: ago(51), seq: 1, alarm_id: 1188, facts: [F('出口压力低于 0.6 MPa', '0.561 MPa', true), day], ended_at: ago(50.6) },
      { ...T, kind: 'suppressed', at: ago(98), seq: 1, alarm_id: 1150, facts: [F('出口压力低于 0.6 MPa', '0.32 MPa', true), day], ended_at: ago(95) }] }
  return Array.from({ length: r.fired_7d }, (_, i) => ({ kind: 'fired', at: ago(22 + 24 * i), seq: r.seq, subject: '', device: null, alarm_id: 1100 - i, facts: [F('工作日 20:00 到次日 07:00', null, true), F('1# 空压机正在运行', null, true)], open: !i && r.open_alarms > 0, ended_at: !i && r.open_alarms > 0 ? null : ago(18 + 24 * i) }))
}

function seed(sid) {
  if (db.has(sid)) return db.get(sid)
  const r = (name, status, severity, sentence, kw = {}) => ({ id: nextId++, rev: 1, at: ago(2), content: null, draft: null, name, status, severity, sentence, seq: status === 'draft' ? null : 1, has_draft: status === 'draft',
    fired_7d: 0, last_fired_at: null, disabled_reason: null, disabled_by: null, disabled_at: null, open_alarms: 0, ...kw })
  const rows = [21, 31].includes(sid) ? [
    r('出口压力偏低', 'enabled', 'critical', '工作日 08:00 到 20:00，出口压力低于 0.6 MPa，连续 3 分钟', { seq: 2, has_draft: true, fired_7d: 2, last_fired_at: ago(3), content: LOW, draft: LOW2 }),
    r('夜间空压机没停', 'enabled', 'warning', '工作日 20:00 到次日 07:00，1# 空压机正在运行，连续 30 分钟', { fired_7d: 3, last_fired_at: ago(22), open_alarms: 1,
      content: C({ type: 'schedule', days: 'workday', during: ['20:00', '07:00'] }, { hold: { for_s: 1800, clear_after_s: 120 }, conditions: { op: 'and', items: [{ type: 'state', device: 3, is: 'running' }] } }) }),
    r('电表数据中断', 'enabled', 'warning', '1# 空压机电表超过 10 分钟没有数据', { content: C({ type: 'data_gap', targets: [4], gap_s: 600 }) }),
    r('储气罐压力偏高', 'draft', 'warning', '储气罐压力高于 0.8 MPa，连续 1 分钟', { draft: C({ type: 'threshold', targets: [2], key: 'p_tank', op: '>', value: 0.8, clear: 0.75 }, { hold: { for_s: 60, clear_after_s: 120 } }) }),
    r('周末开机提醒', 'disabled', 'info', '周六、周日，1# 空压机正在运行', { content: C({ type: 'schedule', days: [6, 7], during: ['00:00', '23:59'] }, { conditions: { op: 'and', items: [{ type: 'state', device: 3, is: 'running' }] }, actions: [{ type: 'alarm', severity: 'info' }] }),
      fired_7d: 1, last_fired_at: ago(80), disabled_reason: '周末要加班', disabled_by: '陈工', disabled_at: ago(72) }),
  ] : []
  rows.forEach((r) => { r.versions = []; r.runs = runs(r).map((x, i) => ({ id: 900 - i, detail: {}, alarm_id: null, ended_at: null, open: false, ...x })); if (!r.seq) return
    if (r.seq === 2) addVersion(r, { ...LOW, trigger: { ...LOW.trigger, value: 0.55, clear: 0.58 }, hold: { for_s: 60, clear_after_s: 120 } }, { created_by: '陈工', created_at: ago(200), note: '先试一周' })
    addVersion(r, r.content, { created_at: ago(54), note: r.seq === 2 ? '客户说 0.55 太晚了' : '' }) })
  db.set(sid, rows); return rows
}

export function rulesApi(method, p, q, body, me, visible) {
  const lib = p.match(/^\/admin\/projects\/(\d+)\/automation\/library$/)
  const m = lib || p.match(/^\/admin\/projects\/(\d+)\/automation\/rules(?:\/(\d+)(?:\/(disable|enable|draft|publish|rollback|runs|versions(?:\/(\d+))?))?)?$/)
  if (!m) return null
  if (!flag('newco.mockAutomation')) return err(404, '功能未开启', 'feature_disabled')
  const sid = +m[1], edit = me?.caps?.automation?.access === 'rw'
  if (!visible(sid)) return err(404, '项目不存在', 'not_found')
  if (lib) return edit ? ok({ devices: DEVS }) : err(403, 'forbidden', 'forbidden')
  const rows = seed(sid), draftOut = (r) => ({ rev: r.rev, content: r.draft, sentence: parts(r.draft), issues: r.draft ? check(r.draft) : [], by: r.draft ? '张工' : null, at: r.draft ? r.at : null, base_seq: r.seq, changes: diff(r.content, r.draft) })
  const out = ({ versions: _v, runs: _n, ...r }) => ({ ...r, has_draft: edit && r.has_draft, parts: parts(r.content), draft: edit ? draftOut(r) : null, can_edit: edit })
  const refresh = (r) => { const c = r.content || r.draft; r.sentence = parts(c, false)?.map(([x]) => x).join('') || null; r.severity = r.sentence && c.actions.find((a) => a.type === 'alarm').severity }
  const taken = (name, r) => rows.some((x) => x !== r && x.name === name)
  const seen = rows.filter((r) => edit || r.status !== 'draft').map((r) => ({ ...r, has_draft: edit && r.has_draft }))
  if (!m[2]) {
    if (method === 'POST') {
      if (!edit) return err(403, 'forbidden', 'forbidden')
      if (taken(body.name)) return err(409, '本项目已经有同名的规则', 'already_exists')
      const r = { id: nextId++, rev: 1, at: ago(0), content: null, draft: body.content || { schema: 'newco.rule/1' }, name: body.name, status: 'draft', seq: null, versions: [], runs: [], has_draft: true, fired_7d: 0, last_fired_at: null, disabled_reason: null, disabled_by: null, disabled_at: null, open_alarms: 0 }
      refresh(r); rows.unshift(r); return ok(out(r), 201)
    }
    if (method !== 'GET') return err(405, 'Method Not Allowed')
    const st = q.get('status'), hit = seen.filter((r) => !st || r.status === st), size = +(q.get('page_size') || 20), page = +(q.get('page') || 1), stopped = flag('newco.mock.rulesCase') === 'stopped'
    return ok({ items: hit.slice((page - 1) * size, page * size).map(({ versions: _v, runs: _n, open_alarms: _o, content: _c, draft: _d, rev: _r, at: _a, ...r }) => r), page, page_size: size, total: hit.length, can_edit: edit,
      counts: Object.fromEntries(['draft', 'enabled', 'disabled'].map((k) => [k, seen.filter((r) => r.status === k).length])), judging: !stopped, judged_at: stopped ? ago(1) : ago(0) })
  }
  const r = rows.find((x) => x.id === +m[2])
  if (!r || (!edit && r.status === 'draft')) return err(404, '规则不存在', 'not_found')
  if (!m[3] && method === 'GET') return ok(out(r))
  if (m[3]?.startsWith('versions') || m[3] === 'runs') {
    if (method !== 'GET') return err(405, 'Method Not Allowed')
    const size = +(q.get('page_size') || 20), vout = ({ content: _c, ...v }) => ({ ...v, sentence: parts(_c)?.map(([x]) => x).join('') || '', current: v.seq === r.seq })
    if (m[3] === 'runs') { const hit = r.runs.filter((x) => !q.get('kind') || x.kind === q.get('kind')), from = +(q.get('cursor') || 0)
      return ok({ items: hit.slice(from, from + size), page_size: size, next_cursor: hit.length > from + size ? String(from + size) : null, total: hit.length, total_capped: false }) }
    if (!m[4]) { const page = +(q.get('page') || 1); return ok({ items: r.versions.slice((page - 1) * size, page * size).map(vout), page, page_size: size, total: r.versions.length }) }
    const v = r.versions.find((x) => x.seq === +m[4])
    return v ? ok({ ...vout(v), content: v.content, parts: parts(v.content), extras: extras(v.content), current_seq: r.seq, changes: diff(r.content, v.content), issues: check(v.content) }) : err(404, '版本不存在', 'not_found')
  }
  if (!edit) return err(403, 'forbidden', 'forbidden')
  const stale = (v) => (+v === r.rev && flag('newco.mock.rulesCase') !== 'conflict' ? null : err(409, { message: '草稿已被别人改过', draft_rev: r.rev, by: '陈工', at: r.at }, 'draft_conflict'))
  const int = (v) => Number.isInteger(v) && v > 0 && v < 2 ** 31
  const moved = (what) => (body.seen_status !== r.status ? err(409, `${r.status === 'disabled' ? '规则刚被停用了' : '规则的状态刚变了'}，请刷新，看过现在的情况再${what}`, 'state_changed')
    : body.seen_seq !== (r.seq || null) ? err(409, `现行版本刚变成第 ${r.seq} 版，请刷新，看过现在的情况再${what}`, 'state_changed') : null)
  if (!m[3] && method === 'DELETE') {
    if (r.seq) return err(409, '发布过的规则不能删，不用了就停用', 'conflict')
    return stale(q.get('draft_rev')) || (rows.splice(rows.indexOf(r), 1), ok({ ok: true }))
  }
  if (!m[3]) {
    if (method !== 'PATCH') return err(405, 'Method Not Allowed')
    if (taken(body.name, r)) return err(409, '本项目已经有同名的规则', 'already_exists')
    r.name = body.name; return ok(out(r))
  }
  if (m[3] === 'publish') {
    if (!['draft', 'enabled', 'disabled'].includes(body.seen_status) || !(body.seen_seq === null || int(body.seen_seq))) return err(422, 'seen_status, seen_seq', 'validation_failed')
    if (stale(body.draft_rev)) return stale(body.draft_rev)
    if (!r.draft) return err(409, '没有改动可以发布', 'state_changed')
    if (moved('发布')) return moved('发布')
    if (check(r.draft).length) return err(422, check(r.draft), 'rule_invalid')
    Object.assign(r, { content: r.draft, draft: null, has_draft: false, rev: r.rev + 1, seq: (r.seq || 0) + 1, status: 'enabled', disabled_reason: null, disabled_by: null, disabled_at: null }); refresh(r)
    addVersion(r, r.content, { note: body.note || '' })
    return ok({ seq: r.seq, summary: r.versions[0].summary, issues: [], rule: out(r) }, 201)
  }
  if (m[3] === 'rollback') {
    if (!['enabled', 'disabled'].includes(body.seen_status) || !int(body.seen_seq) || !int(body.seq)) return err(422, 'seq, seen_status, seen_seq', 'validation_failed')
    if (flag('newco.mock.rulesCase') === 'raced' && r.status === 'enabled') Object.assign(r, { status: 'disabled', disabled_reason: '大修', disabled_by: '陈工', disabled_at: ago(0) })
    if (moved('退回')) return moved('退回')
    const v = r.versions.find((x) => x.seq === body.seq)
    if (!v) return err(404, '版本不存在', 'not_found')
    if (v.seq === r.seq) return err(409, `第 ${v.seq} 版就是现行版本`, 'state_changed')
    if (check(v.content).some((i) => i.level === 'error')) return err(422, check(v.content), 'rule_invalid')
    r.content = v.content; r.seq++; addVersion(r, v.content, { note: `退回到第 ${v.seq} 版`, rollback_of_seq: v.seq }); refresh(r)
    return ok({ seq: r.seq, summary: r.versions[0].summary, issues: [], rule: out(r) }, 201)
  }
  if (m[3] === 'draft' && method === 'DELETE') {
    if (!r.seq) return err(409, '规则从没发布过', 'conflict')
    if (stale(q.get('draft_rev'))) return stale(q.get('draft_rev'))
    Object.assign(r, { draft: null, has_draft: false, rev: r.rev + 1 }); return ok(out(r))
  }
  if (m[3] === 'draft') {
    if (method !== 'PUT') return err(405, 'Method Not Allowed')
    if (flag('newco.mock.rulesCase') === 'down') return err(500, 'HTTP 500')
    if (stale(body.draft_rev)) return stale(body.draft_rev)
    Object.assign(r, { draft: body.content, rev: r.rev + 1, at: ago(0), has_draft: true }); refresh(r); return ok(draftOut(r))
  }
  if (m[3] === 'disable') {
    if (r.status !== 'enabled') return err(409, '这条规则没有在启用', 'state_changed')
    if (!body?.reason?.trim()) return err(422, 'reason: 必填')
    const ended = r.open_alarms
    Object.assign(r, { status: 'disabled', open_alarms: 0, disabled_reason: body.reason.trim(), disabled_by: me.display_name || me.username, disabled_at: ago(0) })
    return ok({ ended, rule: out(r) })
  }
  if (r.status !== 'disabled') return err(409, '这条规则不是停用状态', 'state_changed')
  Object.assign(r, { status: 'enabled', disabled_reason: null, disabled_by: null, disabled_at: null })
  return ok(out(r))
}
