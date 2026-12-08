// 二期第 8 段：项目设备配置的模拟（/api/admin/gateways/{id}/device-config|buses|configs、/api/admin/projects/{id}/config-devices、
// /api/admin/config-devices/{id}、…/remove、…/restore）。规则照 newco/api_admin_devcfg.py，后端才是最终裁决；状态存在内存里。
import { assetRows } from './mockAssets.js'
import { modelRows, profileRows } from './mockModels.js'
import { DEVICE_RESERVED, BUS_RESERVED, TRANSPORT_BUS, POINT_OV_KEYS, connErrors } from '../admin/devcfg.js'

const err = (status, detail, code) => ({ status, json: code ? { detail, code } : { detail } })
const ok = (json, status = 200) => ({ status, json })
const clone = (o) => JSON.parse(JSON.stringify(o))
const db = { gws: new Map(), devs: [], seeded: new Set(), did: 5000, cid: 900 }
const YAML_STATIONS = new Set([11])   // 实验台空压站：YAML 管理，只读
const hash = (o) => { const s = JSON.stringify(o); let h = 0x811c9dc5, g = 0x1234567; for (let i = 0; i < s.length; i++) { h = Math.imul(h ^ s.charCodeAt(i), 16777619); g = Math.imul(g ^ s.charCodeAt(i), 16777633) } return ((h >>> 0).toString(16).padStart(8, '0') + (g >>> 0).toString(16).padStart(8, '0')).slice(0, 12) }
const sees = (me) => ['platform', 'agent'].includes(me?.caps?.devices?.scope) && me.caps.devices.access !== 'none'
const writes = (me) => sees(me) && me.caps.devices.access === 'rw'
const pub = (mid) => profileRows().filter((p) => p.model_id === mid && p.status === 'published').sort((a, b) => b.id - a.id)
const transport = (c) => c?.transport || 'modbus'

// 包形状照 newco/siteconf.py build_pack：templates[key] = 点表套覆盖（params 并进点表顶层、停采的点去掉、interval_s → expected_interval_s），
// profiles[key] = 溯源；key 用 profile-{id}，同 key 钉了不同版本带 #v版本，有 params / points 覆盖再带 @位号
function applyOv(content, ov) {
  const out = { ...clone(content), ...clone(ov.params || {}) }, pts = ov.points || {}
  out.points = (content.points || []).filter((x) => !pts[x.key]?.disabled).map((x) => {
    const o = pts[x.key] || {}, y = { ...x }
    if ('scale' in o) y.scale = o.scale
    if ('interval_s' in o) y.expected_interval_s = o.interval_s
    if ('range' in o) y.range = o.range
    return y
  })
  return out
}
function pack(g) {
  const devs = db.devs.filter((d) => d.gateway_id === g.id && d.status === 'active' && d.bus).sort((a, b) => a.code.localeCompare(b.code)), templates = {}, profiles = {}, errors = []
  const devices = devs.map((d) => {
    const p = profileRows().find((x) => x.id === d.profile_id), drv = g.buses.find((b) => b.code === d.bus)?.driver
    if (!p) { errors.push(`设备 ${d.code} 没有钉点表版本`); return null }
    if (!(TRANSPORT_BUS[transport(p.content)] || []).includes(drv)) errors.push(`设备 ${d.code}：点表协议 ${transport(p.content)} 不能挂到 ${drv} 总线`)
    let key = `profile-${p.id}`
    if (profiles[key] && profiles[key].profile_id !== p.id) key += `#v${p.version}`
    const ov = d.overrides || {}
    if (Object.keys(ov.points || {}).length || Object.keys(ov.params || {}).length) key += `@${d.code}`
    templates[key] = applyOv(p.content, ov)
    profiles[key] = { profile_id: p.id, model_id: p.model_id, version: p.version }
    return { ...d.params, ...d.conn, id: d.code, bus: d.bus, template: key, ...(ov.byte_order != null ? { byte_order: ov.byte_order } : {}) }
  }).filter(Boolean)
  const seen = {}
  for (const x of devices) { const k = `${x.bus}:${String(x.unit_id ?? x.dev_eui ?? x.host).toLowerCase()}`; if (seen[k]) errors.push(`总线 ${x.bus} 地址 ${k.split(':')[1]} 重复：${seen[k]}、${x.id}`); seen[k] = x.id }
  const content = { schema: 1, gateway: { id: g.id, tenant: g.tenant || 'newco', site: g.site || `S${g.project_id}` }, data_source: 'field', simulator: {},
    buses: g.buses.map((b) => ({ ...b.params, id: b.code, driver: b.driver })), templates, profiles, devices }
  return { content, errors, ver: hash(content) }
}

function seed(sid, gwsOf) {
  if (db.seeded.has(sid)) return
  db.seeded.add(sid)
  const yaml = YAML_STATIONS.has(sid), gws = gwsOf(sid)
  const ms = modelRows().filter((m) => m.status === 'active' && pub(m.id)[0] && transport(pub(m.id)[0].content) === 'modbus')
  gws.forEach((gw, gi) => {
    const g = { id: gw.id, project_id: sid, config_source: yaml ? 'yaml' : 'db', desired_config_id: null, configs: [],
      buses: [{ code: 'rs485-a', driver: 'modbus_rtu', params: { link: 'serial', port: '/dev/rs485-a', baudrate: 9600 } },
        { code: 'tcp-1', driver: 'modbus_tcp', params: { link: 'tcp', host: '192.168.10.20', port: 502 } },
        { code: 'lora-1', driver: 'lorawan_ug65', params: { link: 'mqtt', host: '192.168.10.5', port: 1883 } },
        { code: 'miot-1', driver: 'miot_plug', params: { link: 'miio' } }] }
    db.gws.set(g.id, g)
    ;(gi === 0 ? [0, 1, 2, 3] : [4]).forEach((k) => {
      const m = ms[k % ms.length]; if (!m) return
      db.devs.push({ id: ++db.did, station_id: sid, code: `${m.category_code.split('_')[0]}-${String(k + 1).padStart(2, '0')}`, name: `${k + 1} 号${m.name}`, kind: m.category_code,
        status: k === 3 ? 'retired' : 'active', managed_by: yaml ? 'yaml' : 'db', asset_id: 800 + sid * 10 + k, asset_code: `AS-${String(800 + sid * 10 + k).padStart(6, '0')}`,
        sn: `SN${sid}${k}2025${String(4100 + k * 7)}`, model_id: m.id, gateway_id: g.id, bus: k === 3 ? null : k === 2 ? 'tcp-1' : 'rs485-a',
        conn: k === 3 ? {} : { unit_id: k + 1 }, params: {}, overrides: k === 1 ? { params: { ct_ratio: 40 } } : {}, profile_id: pub(m.id)[0].id, created_at: `2026-11-1${k}T09:00:00+08:00` })
    })
    const { content, ver } = pack(g)
    g.configs.push({ id: ++db.cid, seq: 1, cfg_version: ver, created_at: '2026-11-14T10:00:00+08:00', note: '首版（导入）', rollback_of: null, created_by: yaml ? 'import-site' : '平台管理员', content })
  })
}

function page(rows, q) {
  const size = Math.min(100, +q.get('page_size') || 20), pg = Math.max(1, +q.get('page') || 1)
  return { items: rows.slice((pg - 1) * size, pg * size), page: pg, page_size: size, total: rows.length }
}
const devOut = ({ station_id, created_at, ...d }) => clone(d)

function checkCfg(g, busCode, conn, ov, params, profileId) {
  const bad = Object.keys(params || {}).filter((k) => DEVICE_RESERVED.includes(k))
  if (bad.length) return err(422, `设备 params 不能含保留字段 ${bad.join(', ')}`, 'config_invalid')
  const bus = busCode ? g?.buses.find((b) => b.code === busCode) : null
  if (busCode && !bus) return err(422, `网关 ${g?.id} 上没有总线 ${busCode}`, 'config_invalid')
  const p = profileRows().find((x) => x.id === profileId)
  if (bus && p && !(TRANSPORT_BUS[transport(p.content)] || []).includes(bus.driver)) return err(422, `点表协议 ${transport(p.content)} 不能挂到 ${bus.driver} 总线`, 'config_invalid')
  const keys = new Set((p?.content.points || []).map((x) => x.key)), extra = []
  for (const k of Object.keys(ov || {})) if (!['params', 'points', 'byte_order'].includes(k)) extra.push(k)
  for (const [k, v] of Object.entries(ov?.points || {})) { if (!keys.has(k)) extra.push(`points.${k}（点表里没有）`); for (const f of Object.keys(v)) if (!POINT_OV_KEYS.includes(f)) extra.push(`points.${k}.${f}`) }
  if (extra.length) return err(422, `覆盖里有白名单外的项：${extra.join('、')}`, 'override_not_allowed')
  if (bus) { const e = Object.values(connErrors(bus.driver, conn || {})); if (e.length) return err(422, e.join('；'), 'config_invalid') }
  return null
}

/** stations：可见的项目 id 集合（同 projectsApi 的可见范围）；gwsOf(sid)：项目的网关（同 /admin/gateways） */
export function devcfgApi(method, p, q, body, me, { visible, gwsOf, agentOf, agents = [] }) {
  let m
  const isCfg = /^\/admin\/(gateways\/[^/]+\/(device-config|buses|configs)|projects\/\d+\/config-devices|config-devices\/)/.test(p)
  if (!isCfg) return null
  if (!sees(me)) return err(403, 'forbidden')
  if (method !== 'GET' && !writes(me)) return err(403, 'forbidden')
  const gw = (id) => { for (const sid of visible()) seed(sid, gwsOf); const g = db.gws.get(id); return g && visible().includes(g.project_id) ? g : null }
  const yaml409 = (g) => err(409, `网关 ${g.id} 由 YAML 管理（config_source = yaml），只读；改 YAML 后跑 import-site`, 'yaml_managed')

  if ((m = p.match(/^\/admin\/gateways\/([^/]+)\/device-config$/))) {
    const g = gw(m[1]); if (!g) return err(404, '网关不存在', 'not_found')
    const { errors, ver } = pack(g), lt = g.configs.at(-1)
    return ok({ id: g.id, config_source: g.config_source, project_id: g.project_id, desired_config_id: g.desired_config_id,
      buses: g.buses.map((b) => ({ ...clone(b), devices: db.devs.filter((d) => d.gateway_id === g.id && d.bus === b.code && d.status === 'active').length })),
      draft: { ok: !errors.length, errors, cfg_version: ver }, latest: lt ? { id: lt.id, seq: lt.seq, cfg_version: lt.cfg_version, created_at: lt.created_at } : null })
  }
  if ((m = p.match(/^\/admin\/gateways\/([^/]+)\/buses(?:\/([^/]+))?$/))) {
    const g = gw(m[1]); if (!g) return err(404, '网关不存在', 'not_found')
    if (g.config_source === 'yaml') return yaml409(g)
    const bad = Object.keys(body?.params || {}).filter((k) => BUS_RESERVED.includes(k))
    if (bad.length) return err(422, `总线 params 不能含保留字段 ${bad.join(', ')}`, 'config_invalid')
    if (method === 'POST') { if (g.buses.some((b) => b.code === body.code)) return err(409, '编码已存在', 'already_exists'); g.buses.push({ code: body.code, driver: body.driver, params: body.params || {} }); return ok({ ok: true }, 201) }
    const b = g.buses.find((x) => x.code === m[2]); if (!b) return err(404, '总线不存在', 'not_found')
    if (method === 'PATCH') { b.params = body.params; return ok({ ok: true }) }
    if (db.devs.some((d) => d.gateway_id === g.id && d.bus === b.code)) return err(409, '这条总线上还有设备，先改到别的总线或移出', 'state_changed')
    g.buses = g.buses.filter((x) => x !== b); return ok({ ok: true })
  }
  if ((m = p.match(/^\/admin\/gateways\/([^/]+)\/configs(?:\/(\d+))?$/))) {
    const g = gw(m[1]); if (!g) return err(404, '网关不存在', 'not_found')
    const out = ({ content, ...c }) => ({ ...c, created: true })
    if (m[2]) { const c = g.configs.find((x) => x.seq === +m[2]); return c ? ok(clone({ ...out(c), content: c.content })) : err(404, '版本不存在', 'not_found') }
    if (method === 'GET') { const rows = [...g.configs].sort((a, b) => (q.get('sort') === 'seq' ? a.seq - b.seq : b.seq - a.seq)).map(out); return ok(page(rows, q)) }
    if (g.config_source === 'yaml') return yaml409(g)
    const { content, errors, ver } = pack(g)
    if (errors.length) return err(422, errors, 'config_invalid')
    const lt = g.configs.at(-1)
    if (lt && lt.cfg_version === ver) return ok({ ...out(lt), created: false }, 201)
    const c = { id: ++db.cid, seq: (lt?.seq || 0) + 1, cfg_version: ver, created_at: new Date().toISOString(), note: body?.note || '', rollback_of: null, created_by: me?.user?.display_name || me?.user?.login || '平台管理员', content }
    g.configs.push(c); return ok(out(c), 201)
  }
  if ((m = p.match(/^\/admin\/projects\/(\d+)\/config-devices$/))) {
    const sid = +m[1]; if (!visible().includes(sid)) return err(404, '项目不存在', 'not_found')
    seed(sid, gwsOf)
    if (method === 'GET') {
      const kw = (q.get('q') || '').trim().toLowerCase(), st = q.get('status'), gid = q.get('gateway_id')
      const rows = db.devs.filter((d) => d.station_id === sid && (!st || d.status === st) && (!gid || d.gateway_id === gid) && (!kw || `${d.code} ${d.name}`.toLowerCase().includes(kw)))
        .sort((a, b) => (a.status === b.status ? a.code.localeCompare(b.code) : a.status === 'active' ? -1 : 1))
      return ok(page(rows.map(devOut), q))
    }
    const g = body.gateway_id ? gw(body.gateway_id) : null
    if (body.gateway_id && (!g || g.project_id !== sid)) return err(422, '网关不在本项目', 'config_invalid')
    if (g?.config_source === 'yaml') return yaml409(g)
    if (db.devs.some((d) => d.station_id === sid && d.code === body.code)) return err(409, `位号 ${body.code} 已存在`, 'already_exists')
    let a = null, mid
    if (body.asset_id != null) {
      a = assetRows(agents).find((x) => x.id === body.asset_id)
      if (!a) return err(404, '设备库里没有这台设备', 'not_found')
      if (a.status !== 'allocated') return err(409, `这台设备当前状态是 ${a.status}，只有「已分配」的能配入`, 'asset_unavailable')
      if (a.agent?.id !== agentOf(sid)) return err(409, '这台设备没有分配给本项目的代理商', 'asset_unavailable')
      mid = a.model.id
    } else mid = body.customer?.model_id
    const prof = pub(mid)[0]
    if (g && !prof) return err(422, '这个型号没有已发布的点表，不能接到网关上采集', 'config_invalid')
    const bad = checkCfg(g, body.bus, body.conn, body.overrides, body.params, prof?.id); if (bad) return bad
    const md = modelRows().find((x) => x.id === mid)
    const d = { id: ++db.did, station_id: sid, code: body.code, name: body.name, kind: md?.category_code, status: 'active', managed_by: 'db', asset_id: a?.id ?? 9000 + db.did,
      asset_code: a?.asset_code ?? `AS-C${db.did}`, sn: a?.sn ?? body.customer?.sn ?? null, model_id: mid, gateway_id: body.gateway_id || null, bus: body.bus || null,
      conn: body.conn || {}, params: body.params || {}, overrides: body.overrides || {}, profile_id: prof?.id ?? null, created_at: new Date().toISOString() }
    if (a) { a.status = 'installed'; a.project = { id: sid }; a.device_id = d.id }
    db.devs.push(d); return ok(devOut(d), 201)
  }
  if ((m = p.match(/^\/admin\/config-devices\/(\d+)(\/remove|\/restore)?$/))) {
    const d = db.devs.find((x) => x.id === +m[1] && visible().includes(x.station_id)); if (!d) return err(404, '项目设备不存在', 'not_found')
    if (d.managed_by === 'yaml') return err(409, `设备 ${d.code} 由 YAML 管理，只读`, 'yaml_managed')
    if (m[2] === '/restore') {
      // 移回项目（照 newco/api_admin_devcfg.py 的 config_device_restore；台账那一段假数据里不模拟：移出时没解绑，移回也不动）
      if (d.status !== 'retired') return err(409, '设备已在项目里，不用移回', 'state_changed')
      const g = d.gateway_id ? gw(d.gateway_id) : null, conn = body?.conn ?? d.conn
      if (g?.config_source === 'yaml') return yaml409(g)
      if (g && !body?.bus) return err(422, '接网关的设备移回要选总线（移出时已清空）', 'config_invalid')
      if (!g && body?.bus) return err(422, '设备没接网关，不能选总线', 'config_invalid')
      const bad = checkCfg(g, body?.bus, conn, d.overrides, d.params, d.profile_id); if (bad) return bad
      const addr = (x) => String(x.unit_id ?? x.dev_eui ?? x.host).toLowerCase()
      const taken = g && db.devs.find((x) => x !== d && x.gateway_id === g.id && x.status === 'active' && x.bus === body.bus && addr(x.conn) === addr(conn))
      if (taken) return err(422, `同一总线上地址 ${addr(conn)} 已被设备 ${taken.code} 占用`, 'config_invalid')
      Object.assign(d, { status: 'active', bus: body?.bus || null, conn })
      if (!g) return ok({ ...devOut(d), config_pending: null, draft: null, latest: null })
      const { errors, ver } = pack(g), lt = g.configs.at(-1)
      return ok({ ...devOut(d), config_pending: !lt || lt.cfg_version !== ver, draft: { ok: !errors.length, errors, cfg_version: ver },
        latest: lt ? { id: lt.id, seq: lt.seq, cfg_version: lt.cfg_version, created_at: lt.created_at } : null })
    }
    if (d.status === 'retired') return err(409, '设备已移出项目', 'state_changed')
    if (m[2]) { if (body?.confirm !== d.code) return err(400, '输入位号确认', 'confirm_required'); d.status = 'retired'; d.bus = null; return ok(devOut(d)) }
    const g = d.gateway_id ? gw(d.gateway_id) : null
    const nx = { ...d, ...Object.fromEntries(Object.entries(body).filter(([, v]) => v != null)) }
    const bad = checkCfg(g, nx.bus, nx.conn, nx.overrides, nx.params, nx.profile_id); if (bad) return bad
    Object.assign(d, nx); return ok(devOut(d))
  }
  return err(404, 'Not Found')
}
