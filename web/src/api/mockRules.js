// 自动化 A 期 R6：提醒类规则的模拟（/api/admin/projects/{id}/automation/*）。形状照 newco/api_admin_rules.py、api_admin_rule_versions.py，后端才是最终裁决；状态存在内存里。
// 开关：localStorage['newco.mockAutomation'] = '1'（me.js 同一个键）。种子：21（惠山一号）和 31（演示空压站，只读角色用）有 5 条；其余站没有。
// localStorage['newco.mock.rulesCase'] = 'stopped'：判定线程停了（设计图 7）。
const flag = (k) => { try { return localStorage.getItem(k) || '' } catch { return '' } }
const err = (status, detail, code) => ({ status, json: { detail, code } })
const ok = (json, status = 200) => ({ status, json })
const ago = (h) => new Date(Date.now() - h * 3600e3).toISOString()
const db = new Map()
let nextId = 100

function seed(sid) {
  if (db.has(sid)) return db.get(sid)
  const r = (name, status, severity, sentence, kw = {}) => ({ id: nextId++, name, status, severity, sentence, seq: status === 'draft' ? null : 1, has_draft: status === 'draft',
    fired_7d: 0, last_fired_at: null, disabled_reason: null, disabled_by: null, disabled_at: null, open_alarms: 0, ...kw })
  const rows = [21, 31].includes(sid) ? [
    r('出口压力偏低', 'enabled', 'critical', '工作日 08:00 到 20:00，出口压力低于 0.6 MPa，连续 3 分钟', { seq: 2, has_draft: true, fired_7d: 2, last_fired_at: ago(3) }),
    r('夜间空压机没停', 'enabled', 'warning', '工作日 20:00 到次日 07:00，1# 空压机正在运行，连续 30 分钟', { fired_7d: 3, last_fired_at: ago(22), open_alarms: 1 }),
    r('电表数据中断', 'enabled', 'warning', '1# 空压机电表超过 10 分钟没有数据'),
    r('储气罐压力偏高', 'draft', 'warning', '储气罐压力高于 0.8 MPa，连续 1 分钟'),
    r('周末开机提醒', 'disabled', 'info', '周六、周日，1# 空压机正在运行', { fired_7d: 1, last_fired_at: ago(80), disabled_reason: '周末要加班', disabled_by: '陈工', disabled_at: ago(72) }),
  ] : []
  db.set(sid, rows); return rows
}

export function rulesApi(method, p, q, body, me, visible) {
  const m = p.match(/^\/admin\/projects\/(\d+)\/automation\/rules(?:\/(\d+)(?:\/(disable|enable))?)?$/)
  if (!m) return null
  if (!flag('newco.mockAutomation')) return err(404, '功能未开启', 'feature_disabled')
  const sid = +m[1], edit = me?.caps?.automation?.access === 'rw'
  if (!visible(sid)) return err(404, '项目不存在', 'not_found')
  const rows = seed(sid), seen = rows.filter((r) => edit || r.status !== 'draft').map((r) => ({ ...r, has_draft: edit && r.has_draft }))
  if (!m[2]) {
    if (method !== 'GET') return err(405, 'Method Not Allowed')
    const st = q.get('status'), hit = seen.filter((r) => !st || r.status === st), size = +(q.get('page_size') || 20), page = +(q.get('page') || 1), stopped = flag('newco.mock.rulesCase') === 'stopped'
    return ok({ items: hit.slice((page - 1) * size, page * size).map(({ open_alarms: _, ...r }) => r), page, page_size: size, total: hit.length, can_edit: edit,
      counts: Object.fromEntries(['draft', 'enabled', 'disabled'].map((k) => [k, seen.filter((r) => r.status === k).length])), judging: !stopped, judged_at: stopped ? ago(1) : ago(0) })
  }
  const r = rows.find((x) => x.id === +m[2])
  if (!r || (!edit && r.status === 'draft')) return err(404, '规则不存在', 'not_found')
  const out = () => ({ ...r, content: null, parts: null, draft: null, can_edit: edit })
  if (!m[3]) return method === 'GET' ? ok(out()) : err(405, 'Method Not Allowed')
  if (!edit) return err(403, 'forbidden', 'forbidden')
  if (m[3] === 'disable') {
    if (r.status !== 'enabled') return err(409, '这条规则没有在启用', 'state_changed')
    if (!body?.reason?.trim()) return err(422, 'reason: 必填')
    const ended = r.open_alarms
    Object.assign(r, { status: 'disabled', open_alarms: 0, disabled_reason: body.reason.trim(), disabled_by: me.display_name || me.username, disabled_at: ago(0) })
    return ok({ ended, rule: out() })
  }
  if (r.status !== 'disabled') return err(409, '这条规则不是停用状态', 'state_changed')
  Object.assign(r, { status: 'enabled', disabled_reason: null, disabled_by: null, disabled_at: null })
  return ok(out())
}
