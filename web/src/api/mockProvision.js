// 开通包清单的模拟数据（开关 localStorage['newco.mockProvision'] = '1'，关时 404，同后端）。不生成真开通包。
const err = (status, detail, code) => ({ status, json: { detail, code } }), ok = (json) => ({ status: 200, json })
const ago = (h) => new Date(Date.now() - h * 3600e3).toISOString()
const NAMES = { waiting: '已生成未上线', none: '未生成', in_use: '使用中', revoked: '已作废', disabled: '网关已停用', static: '静态账号' }
const gw = (id, name, pid, pname, state, x = {}) => ({ id, display_code: id.startsWith('kd-') ? id.toUpperCase() : id, name, project: { id: pid, code: `st-demo-${pid}`, name: pname }, tenant_name: '示例客户', config_source: 'db', state,
  issued_at: null, issued_by: null, revoked_at: null, revoked_by: null, first_seen_at: null, last_data_at: null, ...x })
const by = (h) => ({ issued_at: ago(h), issued_by: 'platform-admin' })
export const provDb = { rows: [
  gw('kd-gw-8m2q4t', '2 号站房网关', 21, '惠山一号空压站', 'waiting', by(3)),
  gw('kd-gw-3v9x7c', '循环水泵房网关（二期改造，临时借用一号配电间）', 22, '惠山二号空压站', 'waiting', by(50)),
  gw('kd-gw-5h1n8p', '1 号站房网关', 21, '惠山一号空压站', 'in_use', { ...by(400), first_seen_at: ago(398), last_data_at: ago(0.001) }),
  gw('kd-gw-7k3m9q', '制冷机房网关', 22, '惠山二号空压站', 'in_use', { ...by(900), first_seen_at: ago(2000), last_data_at: ago(30) }),
  gw('kd-gw-2r6d0w', '备用网关', 21, '惠山一号空压站', 'none'),
  gw('kd-gw-9t4b1e', '旧站房网关', 22, '惠山二号空压站', 'revoked', { ...by(1200), revoked_at: ago(20), revoked_by: 'platform-admin', first_seen_at: ago(1190), last_data_at: ago(20) }),
  gw('kd-gw-6f0s2a', '东区网关', 22, '惠山二号空压站', 'disabled', { ...by(800), first_seen_at: ago(790), last_data_at: ago(200) }),
  gw('gw-lab-01', '实验台网关', 11, '实验台空压站', 'static', { config_source: 'yaml', first_seen_at: ago(3000), last_data_at: ago(0.002) }),
] }

export function provisionApi(method, p, q, body, me) {
  const rv = method === 'POST' && p.match(/^\/admin\/gateways\/([^/]+)\/credentials\/revoke$/), one = method === 'GET' && p.match(/^\/admin\/gateways\/([^/]+)$/)
  const r = (rv || one) && provDb.rows.find((x) => x.id === (rv || one)[1])
  if (one) return r && me?.features?.gateway_provision ? ok({ ...r, lifecycle: 'active', lifecycle_name: '已开通', mqtt_db_auth: true,
    credentials: r.issued_at ? [{ id: 9, issued_at: r.issued_at, issued_by: r.issued_by, revoked_at: r.revoked_at }, { id: 4, issued_at: ago(2400), issued_by: 'platform-admin', revoked_at: r.issued_at }] : [] }) : null
  if (!rv && p !== '/admin/gateway-provisions') return null
  if (me?.features?.gateway_provision !== true) return err(404, '开通包管理未开启', 'not_found')
  if (rv) {
    if (body?.confirm_id !== rv[1]) return err(400, 'confirm_id: 要输入网关编号确认', 'confirm_required')
    if (!r?.issued_at || r.revoked_at) return err(409, '这台网关没有有效账号，可能已经作废，请刷新', 'state_changed')
    Object.assign(r, { state: r.state === 'disabled' ? 'disabled' : 'revoked', revoked_at: new Date().toISOString(), revoked_by: 'platform-admin' })
    return ok({ id: r.id, lifecycle: 'pending', broker_sync: { ok: true } })
  }
  const s = (q.get('q') || '').trim().toLowerCase(), sid = q.get('station_id'), st = (q.get('state') || '').split(',').filter(Boolean), n = +(q.get('page_size') || 20), pg = +(q.get('page') || 1)
  const base = provDb.rows.filter((x) => (!sid || String(x.project.id) === sid) && (!s || `${x.id} ${x.name} ${x.project.name}`.toLowerCase().includes(s)))
  const t = (x) => (x.issued_at ? Date.parse(x.issued_at) : 0), dir = q.get('sort') === 'issued_at' ? 1 : -1
  const rows = base.filter((x) => !st.length || st.includes(x.state)).sort((a, b) => (q.get('sort') ? 0 : (b.state === 'waiting') - (a.state === 'waiting')) || dir * (t(a) - t(b)))
  return ok({ items: rows.slice((pg - 1) * n, pg * n).map((x) => ({ ...x, state_name: NAMES[x.state] })), page: pg, page_size: n, total: rows.length,
    counts: Object.fromEntries(Object.keys(NAMES).map((k) => [k, base.filter((x) => x.state === k).length])), mqtt_db_auth: globalThis.localStorage?.getItem('newco.mockNoDbAuth') !== '1', broker_ok: globalThis.localStorage?.getItem('newco.mockBrokerBad') !== '1' })
}
