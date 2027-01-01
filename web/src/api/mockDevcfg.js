// 二期第 8 段：项目设备配置的模拟（/api/admin/gateways/{id}/device-config|buses|configs、/api/admin/projects/{id}/config-devices、
// /api/admin/config-devices/{id}、…/remove、…/restore）。规则照 newco/api_admin_devcfg.py，后端才是最终裁决；状态存在内存里。
import { assetRows } from './mockAssets.js'
import { energyTotalsOf, multiTotal409, areaIdsOf } from './mockEnergy.js'
import { modelRows, profileRows, modelInfo, categoryRows, specRow, modelSpecs, formKindOf } from './mockModels.js'
import { DEVICE_RESERVED, BUS_RESERVED, TRANSPORT_BUS, POINT_OV_KEYS, connErrors, isSplit } from '../admin/devcfg.js'
import { checkAlias } from '../admin/alias.js'

const err = (status, detail, code) => ({ status, json: code ? { detail, code } : { detail } })
const ok = (json, status = 200) => ({ status, json })
const clone = (o) => JSON.parse(JSON.stringify(o))
const db = { gws: new Map(), devs: [], seeded: new Set(), did: 5000, cid: 900, aliases: new Map(), aid: 300 }
const YAML_STATIONS = new Set([11])   // 实验台空压站：YAML 管理，只读
const hash = (o) => { const s = JSON.stringify(o); let h = 0x811c9dc5, g = 0x1234567; for (let i = 0; i < s.length; i++) { h = Math.imul(h ^ s.charCodeAt(i), 16777619); g = Math.imul(g ^ s.charCodeAt(i), 16777633) } return ((h >>> 0).toString(16).padStart(8, '0') + (g >>> 0).toString(16).padStart(8, '0')).slice(0, 12) }
const sees = (me) => ['platform', 'agent'].includes(me?.caps?.devices?.scope) && me.caps.devices.access !== 'none'
const writes = (me) => sees(me) && me.caps.devices.access === 'rw'
const pub = (mid) => profileRows().filter((p) => p.model_id === mid && p.status === 'published').sort((a, b) => b.id - a.id)
const transport = (c) => c?.transport || 'modbus'
// 总线上的地址键（同 newco/siteconf.py ADDR_KEY）
const ADDR_KEY = { modbus_rtu: 'unit_id', modbus_tcp: 'unit_id', lorawan_ug65: 'dev_eui', miot_plug: 'host' }
// device.kind 是类别的旧分类（legacy_kind：meter / compressor / …），同后端配入时写的值；用电分类按 kind = meter 认电表
const kindOf = (code) => categoryRows().find((c) => c.code === code)?.legacy_kind || 'other'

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
    // 第 1 个网关：0、1 平台硬件，2 客户自有，3 已移出（原硬件还能装回），5 已移出且原硬件在维修（移回按型号自动新建台账），
    // 6 已移出且找不到移出前的硬件记录（台账上线前的老数据：移回被拒、要换一台）；第 2 个网关：4
    ;(gi === 0 ? [0, 1, 2, 3, 5, 6] : [4]).forEach((k) => {
      const m = ms[k % ms.length]; if (!m) return
      const out = k === 3 || k === 5 || k === 6, aid = 800 + sid * 10 + k
      const hw = { asset_id: aid, asset_code: `AS-${String(aid).padStart(6, '0')}`, sn: `SN${sid}${k}2025${String(4100 + k * 7)}`, ownership: k === 2 ? 'customer' : 'platform' }
      db.devs.push({ id: ++db.did, station_id: sid, code: `${m.category_code.split('_')[0]}-${String(k + 1).padStart(2, '0')}`, name: `${k + 1} 号${m.name}`, kind: kindOf(m.category_code),
        status: out ? 'retired' : 'active', managed_by: yaml ? 'yaml' : 'db', asset_id: out ? null : hw.asset_id, asset_code: out ? null : hw.asset_code, sn: out ? null : hw.sn, hw: k === 6 ? null : { ...hw, ...(k === 5 ? { gone: '维修中' } : {}) },
        model_id: m.id, gateway_id: g.id, bus: out ? null : k === 2 ? 'tcp-1' : 'rs485-a',
        conn: k === 3 ? {} : { unit_id: k + 1 }, params: {}, overrides: k === 1 ? { params: { ct_ratio: 40 } } : {}, profile_id: pub(m.id)[0].id, ...(k === 1 ? { stale: true } : {}), created_at: `2026-11-1${k}T09:00:00+08:00` })
    })
    const { content, ver } = pack(g)
    g.configs.push({ id: ++db.cid, seq: 1, cfg_version: ver, created_at: '2026-11-14T10:00:00+08:00', note: '首版（导入）', rollback_of: null, created_by: yaml ? 'import-site' : '平台管理员', content })
  })
}

/** 用电分类的模拟用：一个项目的设备（按需播种），{ id, code, name, kind, status } */
export function devcfgDevices(sid, gwsOf) { seed(sid, gwsOf); return db.devs.filter((d) => d.station_id === sid).map(({ id, code, name, kind, status }) => ({ id, code, name, kind, status })) }

// P2-11a 设备别名（api_admin_alias.py）：AI_CHAT 关（me.features.ai_chat 不是 true）整组 404；每台设备第一次读时播两条（一条学来的）
function aliasApi(method, sid, did, aliasId, body, me, visible, gwsOf) {
  if (me?.features?.ai_chat !== true) return err(404, 'AI 问询未开启', 'not_found')
  if (!sees(me)) return err(403, 'forbidden')
  if (method !== 'GET' && !writes(me)) return err(403, 'forbidden')
  if (visible().includes(sid)) seed(sid, gwsOf)
  const d = visible().includes(sid) && db.devs.find((x) => x.id === did && x.station_id === sid); if (!d) return err(404, '本项目没有这台设备', 'not_found')
  if (!db.aliases.has(did)) db.aliases.set(did, [{ id: ++db.aid, alias: d.name.replace(/\s+/g, ''), source: 'manual', created_at: '2026-12-01T10:00:00+08:00' },
    { id: ++db.aid, alias: `${d.code.split('-').at(-1)}号机`, source: 'learned', created_at: '2026-12-05T15:30:00+08:00' }])
  const list = db.aliases.get(did)
  if (method === 'GET') return ok({ device_id: did, items: clone(list) })
  if (method === 'POST') {
    const { value, error } = checkAlias(body?.alias, list)
    if (error) return /已有别名/.test(error) ? err(409, error, 'already_exists') : /手工别名/.test(error) ? err(409, error, 'limit_reached') : err(422, [{ loc: ['body', 'alias'], msg: error }], 'validation_failed')
    const a = { id: ++db.aid, alias: value, source: 'manual', created_at: new Date().toISOString() }; list.push(a); return ok(clone(a), 201)
  }
  if (method !== 'DELETE' || !aliasId) return err(405, 'method not allowed')
  const i = list.findIndex((x) => x.id === aliasId); if (i < 0) return err(404, '这台设备没有这个别名', 'not_found')
  return ok(list.splice(i, 1)[0])
}

function page(rows, q) {
  const size = Math.min(100, +q.get('page_size') || 20), pg = Math.max(1, +q.get('page') || 1)
  return { items: rows.slice((pg - 1) * size, pg * size), page: pg, page_size: size, total: rows.length }
}
// hw = 这台设备的台账（在用时绑着；移出后设备行上的 asset_id / sn 清空，这里留着原台账，移回时用）。接口不返回它，
// 只把已移出行的「原硬件」按 prev_asset 给出去（P1-09，照 newco/api_admin_devcfg.py 的 _dev_row；服务商看别家硬件的 elsewhere 不模拟）
const PREV = { allocated: ['idle', '闲置'], in_stock: ['idle', '闲置'], repair: ['repair', '维修中'], scrapped: ['scrapped', '已报废'], installed: ['installed', '已装到别的设备上'] }
// 原硬件的现状：设备库（mockAssets）里真有的那台读它现在的状态（移出后可能又被配走、报修……），不读移出时留的快照（Codex 评审建议）；
// 种子设备和一步登记的台账不在设备库里，才按快照推
const prevStatus = (hw, lib = []) => lib.find((x) => x.id === hw.asset_id)?.status
  || (hw.gone === '维修中' ? 'repair' : hw.ownership === 'customer' ? 'scrapped' : hw.status || 'allocated')
// 规格（开关 MODEL_SPEC）：额定值照 newco/device_spec.py。现场的键（变比这些）不随型号变。第一次读时按型号的默认规格补上；
// 每个项目的 2 号设备（k = 1）播成「参数有更新」，演示同步
let specsOn = false
const SITE = ['role', 'wiring', 'ct_ratio', 'access']
const pickKeys = (o, f) => Object.fromEntries(Object.entries(o || {}).filter(([k]) => f(k)))
function specOf(d) {
  const all = modelSpecs(d.model_id), s = specRow(d.spec_id) || (d.stale && all[1]) || all[0]; if (!s) return null
  if (d.spec_id == null) { const r = { ...clone(s.rated), ...(d.stale && s === all[1] ? { i_max_a: 5 } : {}) }; Object.assign(d, { spec_id: s.id, rated: r, spec_rated: clone(r) }) }
  return s
}
function specUpdate(d, s) {
  if (d.status !== 'active' || d.managed_by === 'yaml' || JSON.stringify(d.spec_rated) === JSON.stringify(s.rated)) return null
  const keep = pickKeys(d.rated, (k) => SITE.includes(k) || !(k in (d.spec_rated || {}))), next = { ...keep, ...pickKeys(s.rated, (k) => !(SITE.includes(k) && k in keep)) }
  const changes = [...new Set([...Object.keys(d.rated), ...Object.keys(next)])].sort().filter((k) => d.rated[k] !== next[k]).map((key) => ({ key, old: d.rated[key] ?? null, new: next[key] ?? null }))
  return changes.length ? { rated: clone(s.rated), changes, next } : null
}
function setSpec(d, s) { if (s.id !== d.spec_id) Object.assign(d, { spec_id: s.id, rated: { ...clone(s.rated), ...pickKeys(d.rated, (k) => SITE.includes(k)) }, spec_rated: clone(s.rated) }) }
const devOut = (row, lib = []) => {
  const s = specsOn ? specOf(row) : null, { station_id, created_at, hw, spec_rated, stale, spec_id, rated, ...d } = row
  const out = clone(d)
  if (s) { const u = specUpdate(row, s); Object.assign(out, { spec_id: row.spec_id, spec_name: s.model_no, rated: clone(row.rated), spec_update: u && { rated: u.rated, changes: u.changes } }) }
  if (d.status === 'retired' && hw) { const st = prevStatus(hw, lib); out.prev_asset = { id: hw.asset_id, asset_code: hw.asset_code, status: st, state: PREV[st]?.[0] || st, state_name: PREV[st]?.[1] || st } } else out.prev_asset = null
  return out
}

/** GET /admin/assets/{id}（和 …/events）：种子设备和按型号一步建的台账不在 mockAssets 里，这里给档案（移出确认框要看 ownership；
 *  P1-10 硬件详情页要类别 / 品牌 / 型号），履历给一条「项目里登记」 */
export function devcfgAsset(id, me, agents = [], events = false, { nameOf = (sid) => `项目 ${sid}`, stations = [], gwsOf = () => [] } = {}) {
  if (!sees(me) || assetRows(agents).some((a) => a.id === id)) return null     // 设备库里真有的那些归 mockAssets 答
  for (const sid of stations) seed(sid, gwsOf)                                    // 直接打开硬件详情时设备配置的种子可能还没生成
  const d = db.devs.find((x) => x.hw?.asset_id === id); if (!d) return null
  const m = modelInfo(d.model_id) || {}, st = d.asset_id === id ? 'installed' : prevStatus(d.hw)
  const ev = [{ id: id * 10, at: d.created_at, actor: '平台管理员', action: 'register', from_status: null, to_status: 'installed', agent_id: null, station_id: d.station_id, detail: { via: 'model', ownership: d.hw.ownership } }]
  if (events) return ok({ items: ev, next_cursor: null })
  return ok({ id, asset_code: d.hw.asset_code, sn: d.hw.sn, sn_source: d.hw.sn === d.hw.asset_code ? 'platform' : 'vendor', ownership: d.hw.ownership, status: st, online: null, last_data_at: null,
    model: { id: m.id, model_no: m.model_no, name: m.name }, category: { code: m.category_code, name: m.category_name }, brand: { id: m.brand_id, name: m.brand_name },
    agent: null, project: st === 'installed' ? { id: d.station_id, name: nameOf(d.station_id) } : null, hw: {}, mfg_date: null, warranty_until: null, batch_id: null, note: '',
    created_at: d.created_at, events: ev })
}

/** 一个 UC100 接几块表：同一个 DevEUI、通道不重叠能并存（同 newco/cfgcheck.py uc100_share） */
const share = (a, b) => a?.channel_start != null && b?.channel_start != null && Math.abs(a.channel_start - b.channel_start) >= 10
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
  if (bus) { const e = Object.values(connErrors(bus.driver, conn || {}, isSplit(p?.content))); if (e.length) return err(422, e.join('；'), 'config_invalid') }
  return null
}

/** stations：可见的项目 id 集合（同 projectsApi 的可见范围）；gwsOf(sid)：项目的网关（同 /admin/gateways） */
export function devcfgApi(method, p, q, body, me, { visible, gwsOf, agentOf, agents = [] }) {
  specsOn = me?.features?.model_spec === true
  let m
  if ((m = p.match(/^\/admin\/projects\/(\d+)\/devices\/(\d+)\/aliases(?:\/(\d+))?$/))) return aliasApi(method, +m[1], +m[2], m[3] && +m[3], body, me, visible, gwsOf)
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
      return ok(page(rows.map((x) => devOut(x, assetRows(agents))), q))
    }
    const g = body.gateway_id ? gw(body.gateway_id) : null
    if (body.gateway_id && (!g || g.project_id !== sid)) return err(422, '网关不在本项目', 'config_invalid')
    if (g?.config_source === 'yaml') return yaml409(g)
    if (db.devs.some((d) => d.station_id === sid && d.code === body.code)) return err(409, `位号 ${body.code} 已存在`, 'already_exists')
    // 三种给法（P1-09）：model 直接选型号（主路径，一步建台账）/ asset_id 设备库里已分配的 / customer 客户原有设备（同 model + customer）
    if ([body.model, body.asset_id, body.customer].filter((x) => x != null).length !== 1) return err(422, 'model、asset_id、customer 必须三选一', 'validation_failed')
    let a = null, mid
    const nw = body.model || body.customer, own = body.model ? body.model.ownership || 'platform' : 'customer'
    if (body.asset_id != null) {
      a = assetRows(agents).find((x) => x.id === body.asset_id)
      if (!a) return err(404, '设备库里没有这台设备', 'not_found')
      if (a.status !== 'allocated') return err(409, `这台设备当前状态是 ${a.status}，只有「已分配」的能配入`, 'asset_unavailable')
      if (a.agent?.id !== agentOf(sid)) return err(409, '这台设备没有分配给本项目的服务商', 'asset_unavailable')
      mid = a.model.id
    } else {
      mid = nw.model_id
      if (!modelRows().some((x) => x.id === mid && x.status === 'active')) return err(422, '型号不存在或未启用', 'config_invalid')
      // 规格（P2-01b）：开关关时传了 422；开时要属于该型号且启用
      if (body.model?.spec_id != null) {
        if (me?.features?.model_spec !== true) return err(422, '规格功能未开启（MODEL_SPEC），不能指定 spec_id', 'validation_failed')
        const sp = specRow(body.model.spec_id); if (!sp || sp.model_id !== mid || sp.status !== 'active') return err(422, '规格不属于该型号或已停用', 'config_invalid')
      }
    }
    const prof = body.profile_id ? pub(mid).find((x) => x.id === body.profile_id) : pub(mid).find((x) => !isSplit(x.content))   // 分表点表只能显式选（同后端 _profile）
    if (body.profile_id && !prof) return err(422, '点表版本不属于该型号或未发布', 'config_invalid')
    if (g && !prof) return err(422, '这个型号没有已发布的点表，不能接到网关上采集', 'config_invalid')
    const bad = checkCfg(g, body.bus, body.conn, body.overrides, body.params, prof?.id); if (bad) return bad
    const md = modelRows().find((x) => x.id === mid)
    // 表单族多填的 form（P2-03b）：开关关时带了 422；开时按 newco/category_forms.py 的 assign_values 校验（含区域、计量对象属不属于本项目，传感器接网关与否）。只校验不存（假数据不回显）
    if (body.form !== undefined && me?.features?.category_forms !== true) return err(422, 'form: Extra inputs are not permitted', 'validation_failed')
    // 同一总线上的地址冲突（同后端 _addr_conflict：地址键按总线驱动取 siteconf.ADDR_KEY，只看同网关同总线的在用设备，不分大小写；
    // 在表单族校验之前；温控器一次加一层逐间顺延地址时能演示到）
    const ak = ADDR_KEY[g?.buses.find((x) => x.code === body.bus)?.driver], av = ak && String(body.conn?.[ak]).toLowerCase()
    const taken = ak && db.devs.find((x) => x.gateway_id === g.id && x.status === 'active' && x.bus === body.bus && x.conn?.[ak] != null && String(x.conn[ak]).toLowerCase() === av && !share(x.conn, body.conn))
    if (taken) return err(422, `同一总线上 ${ak}=${body.conn[ak]} 已被设备 ${taken.code} 占用`, 'config_invalid')
    if (me?.features?.category_forms === true) {
      const live = db.devs.filter((x) => x.station_id === sid), sees = { gateway: body.gateway_id ?? null, areas: areaIdsOf(sid, { devices: () => live }), devs: new Set(live.filter((x) => x.status === 'active').map((x) => x.id)) }
      const fb = checkForm(formKindOf(md?.category_code), body.form || {}, md?.rated, sees); if (fb) return fb
    }
    const code = `AS-${own === 'customer' ? 'C' : 'P'}${db.did + 1}`
    const hw = { asset_id: a?.id ?? 9000 + db.did + 1, asset_code: a?.asset_code ?? code, sn: a?.sn ?? (nw?.sn || code), ownership: a ? a.ownership || 'platform' : own }
    const { ownership, ...bound } = hw
    const d = { id: ++db.did, station_id: sid, code: body.code, name: body.name, kind: kindOf(md?.category_code), status: 'active', managed_by: 'db', ...bound, hw: a ? null : hw,
      model_id: mid, gateway_id: body.gateway_id || null, bus: body.bus || null,
      conn: body.conn || {}, params: body.params || {}, overrides: body.overrides || {}, profile_id: prof?.id ?? null, created_at: new Date().toISOString() }
    if (a) { a.status = 'installed'; a.project = { id: sid }; a.device_id = d.id }
    if (specsOn) { specOf(d); const s = specRow(body.model?.spec_id); if (s) setSpec(d, s) }
    db.devs.push(d); return ok(devOut(d, assetRows(agents)), 201)
  }
  if ((m = p.match(/^\/admin\/config-devices\/(\d+)(\/remove|\/restore|\/replace|\/sync-spec)?$/))) {
    const d = db.devs.find((x) => x.id === +m[1] && visible().includes(x.station_id)); if (!d) return err(404, '项目设备不存在', 'not_found')
    if (d.managed_by === 'yaml') return err(409, `设备 ${d.code} 由 YAML 管理，只读`, 'yaml_managed')
    if (m[2] === '/restore') {
      // 移回项目（照 newco/api_admin_devcfg.py 的 config_device_restore 和 _restore_asset）
      if (d.status !== 'retired') return err(409, '设备已在项目里，不用移回', 'state_changed')
      const g = d.gateway_id ? gw(d.gateway_id) : null, conn = body?.conn ?? d.conn
      if (g?.config_source === 'yaml') return yaml409(g)
      if (g && !body?.bus) return err(422, '接网关的设备移回要选总线（移出时已清空）', 'config_invalid')
      if (!g && body?.bus) return err(422, '设备没接网关，不能选总线', 'config_invalid')
      const bad = checkCfg(g, body?.bus, conn, d.overrides, d.params, d.profile_id); if (bad) return bad
      const addr = (x) => String(x.unit_id ?? x.dev_eui ?? x.host).toLowerCase()
      const taken = g && db.devs.find((x) => x !== d && x.gateway_id === g.id && x.status === 'active' && x.bus === body.bus && addr(x.conn) === addr(conn) && !share(x.conn, conn))
      if (taken) return err(422, `同一总线上地址 ${addr(conn)} 已被设备 ${taken.code} 占用`, 'config_invalid')
      // 移回总表、本项目已有在用总表：要带 confirm_multi_total（同后端 _meter_conflict → multi_total_guard）
      const tot = d.kind === 'meter' ? energyTotalsOf(d.station_id, d.id, (id) => db.devs.find((x) => x.id === id)?.status) : null
      if (tot?.self && tot.others.length && body?.confirm_multi_total !== true) return multiTotal409(tot.others)
      // 台账：客户自有 → 新建一条；原硬件还能用 → 装回（带 asset_id 一律 409）；报修、报废、项目换了服务商 → 不带 asset_id 按型号新建一条（P1-09）；
      // 收回入库、装到了别的设备上 → 不自动新建，409；不可用时都能带 asset_id 换一台已分配给本项目服务商的同型号（带的是原台账 id → 409）；
      // 要新建而型号已停用（retired；草稿照常）→ 409。服务商看不见原硬件（设备库里那台不在其名下）且非客户自有 → 一律新建、不看状态，
      // 带原台账 id → 404（决策 8，同后端 hidden）
      const hw = d.hw, lib = assetRows(agents), orig = hw && lib.find((x) => x.id === hw.asset_id)
      // 原硬件现在还能不能装回：种子里标了去向的不能；设备库里真有的那台要仍是「已分配」给本项目服务商（移出后被配到别处就不行了）
      const ST = { in_stock: '在库', installed: '已安装', repair: '维修中', scrapped: '已报废', allocated: '已分配给别的服务商' }
      const lost = hw?.gone || (orig && (orig.status !== 'allocated' || orig.agent?.id !== agentOf(d.station_id)) ? ST[orig.status] || orig.status : '')
      // 带的硬件要在操作人自己的范围里（服务商只看得到自己名下的），范围外和不存在一样是 404
      const plat = me?.caps?.devices?.scope === 'platform', mine = new Set((me?.scopes || []).map((s) => s.agent?.id).filter(Boolean))
      const hidden = !plat && !!orig && !mine.has(orig.agent?.id)
      const ost = hw?.gone === '维修中' ? 'repair' : orig?.status
      const auto = ost === 'repair' || ost === 'scrapped' || (ost === 'allocated' && !!lost) || (hidden && hw?.ownership !== 'customer')
      const retired = modelRows().find((x) => x.id === d.model_id)?.status === 'retired'
      const pick = body?.asset_id != null && body.asset_id !== hw?.asset_id ? lib.find((x) => x.id === body.asset_id && (plat || mine.has(x.agent?.id))) : null
      let bind
      if (hw?.ownership === 'customer') {
        if (body?.asset_id != null) return err(409, '客户自有设备移回时自动新建台账记录，不能带 asset_id', 'asset_unavailable')
        if (retired) return err(409, '设备的型号已停用，不能按型号新建台账记录（要接着用这台设备，请平台重新启用这个型号）', 'asset_unavailable')
        const nid = 9000 + ++db.did; bind = { asset_id: nid, asset_code: `AS-C${nid}`, sn: `AS-C${nid}`, ownership: 'customer' }
      } else if (body?.asset_id != null && ((body.asset_id !== hw?.asset_id && !pick) || (body.asset_id === hw?.asset_id && hidden))) {
        return err(404, '设备库里没有这台设备', 'not_found')
      } else if (hw && !lost) {
        if (body?.asset_id != null) return err(409, `原硬件 ${hw.asset_code} 仍可用，移回不换硬件（不带 asset_id 即装回原硬件；要换走「原位更换」）`, 'asset_unavailable')
        bind = hw
      } else if (body?.asset_id == null) {
        if (!hw) return err(409, '找不到这台设备移出前的硬件记录；带 asset_id 指定一台已分配给本项目服务商的同型号硬件', 'asset_unavailable')
        if (!auto) return err(409, `原硬件 ${hw.asset_code} 现在是「${lost}」（实物可能还在用，不自动新建台账），不能装回；可带 asset_id 换一台已分配给本项目服务商的同型号硬件`, 'asset_unavailable')
        if (retired) return err(409, '设备的型号已停用，不能按型号新建台账记录；可带 asset_id 换一台已分配给本项目服务商的同型号硬件，或请平台重新启用这个型号', 'asset_unavailable')
        const nid = 9000 + ++db.did; bind = { asset_id: nid, asset_code: `AS-P${nid}`, sn: `AS-P${nid}`, ownership: 'platform' }
      } else if (body.asset_id === hw?.asset_id) {
        return err(409, `原硬件 ${hw.asset_code} 现在是「${lost}」，不能装回；可带 asset_id 换一台已分配给本项目服务商的同型号硬件`, 'asset_unavailable')
      } else {
        const a = pick
        if (!a) return err(409, '换上的设备必须是「已分配」给本项目服务商的', 'asset_unavailable')
        if (a.status !== 'allocated' || a.agent?.id !== agentOf(d.station_id)) return err(409, '换上的设备必须是「已分配」给本项目服务商的', 'asset_unavailable')
        if (a.model.id !== d.model_id) return err(409, '换上的设备型号和原来不同：移回只能换同型号（不同型号要重钉点表，走「原位更换」）', 'asset_unavailable')
        a.status = 'installed'; a.project = { id: d.station_id }; a.device_id = d.id
        bind = { asset_id: a.id, asset_code: a.asset_code, sn: a.sn, ownership: 'platform' }
      }
      const real = lib.find((x) => x.id === bind.asset_id && x.status === 'allocated')
      if (real) { real.status = 'installed'; real.project = { id: d.station_id }; real.device_id = d.id }
      Object.assign(d, { status: 'active', bus: body?.bus || null, conn, asset_id: bind.asset_id, asset_code: bind.asset_code, sn: bind.sn, hw: lib.some((x) => x.id === bind.asset_id) ? null : bind })
      if (specsOn && body?.asset_id != null && specRow(body.spec_id)) { specOf(d); setSpec(d, specRow(body.spec_id)) }
      if (!g) return ok({ ...devOut(d, assetRows(agents)), config_pending: null, draft: null, latest: null })
      const { errors, ver } = pack(g), lt = g.configs.at(-1)
      return ok({ ...devOut(d, assetRows(agents)), config_pending: !lt || lt.cfg_version !== ver, draft: { ok: !errors.length, errors, cfg_version: ver },
        latest: lt ? { id: lt.id, seq: lt.seq, cfg_version: lt.cfg_version, created_at: lt.created_at } : null })
    }
    if (d.status === 'retired') return err(409, '设备已移出项目', 'state_changed')
    if (m[2] === '/sync-spec') {
      if (!specsOn) return err(404, '规格功能未开启（MODEL_SPEC）', 'feature_disabled')
      const s = specOf(d), u = s && specUpdate(d, s)
      if (!u) return err(409, '这台设备的参数已经和型号一致，不用同步', 'state_changed')
      if (JSON.stringify(u.rated) !== JSON.stringify(body?.rated)) return err(409, '型号参数刚刚又改过，请刷新后重新核对', 'state_changed')
      Object.assign(d, { rated: u.next, spec_rated: clone(s.rated) }); return ok(devOut(d, assetRows(agents)))
    }
    if (m[2] === '/replace') {
      if (!specsOn) return err(422, '规格功能未开启（MODEL_SPEC），不能指定 spec_id', 'validation_failed')
      const lib = assetRows(agents), a = body?.asset_id != null ? lib.find((x) => x.id === body.asset_id && x.status === 'allocated') : null
      if (body?.asset_id != null && !a) return err(409, '新设备必须是「已分配」给本项目服务商的', 'asset_unavailable')
      if (body?.old_to === 'scrapped' && !body.reason) return err(400, '报废要填原因', 'confirm_required')
      const mid = a ? a.model.id : body?.model?.model_id, s = specRow(a ? body.spec_id : body?.model?.spec_id) || modelSpecs(mid)[0]
      if (!s || s.model_id !== mid) return err(422, '规格不属于该型号或已停用', 'config_invalid')
      specOf(d); const old = lib.find((x) => x.id === d.asset_id); if (old) Object.assign(old, { status: body.old_to || 'repair', project: null, device_id: null })
      const nid = 9000 + ++db.did, code = `AS-P${nid}`
      if (mid !== d.model_id) d.profile_id = pub(mid)[0]?.id ?? null
      if (a) Object.assign(a, { status: 'installed', project: { id: d.station_id }, device_id: d.id })
      Object.assign(d, { model_id: mid, asset_id: a?.id ?? nid, asset_code: a?.asset_code ?? code, sn: a?.sn ?? code, hw: a ? null : { asset_id: nid, asset_code: code, sn: code, ownership: body.model.ownership || 'platform' } })
      setSpec(d, s); return ok(devOut(d, lib))
    }
    if (m[2]) {
      // 移出：平台硬件回到「已分配」，客户自有的报废（要填原因）；设备行上的总线和台账都清掉
      if (body?.confirm !== d.code) return err(400, 'confirm 要填这台设备的位号', 'confirm_required')
      const a = assetRows(agents).find((x) => x.id === d.asset_id), own = d.hw?.ownership || a?.ownership || 'platform'
      if (own === 'customer' && !String(body?.reason || '').trim()) return err(400, '客户设备移出即报废，要填原因', 'confirm_required')
      if (a) { a.status = own === 'customer' ? 'scrapped' : 'allocated'; a.project = null; a.device_id = null }
      if (d.asset_id != null) d.hw = { asset_id: d.asset_id, asset_code: d.asset_code, sn: d.sn, ownership: own }
      Object.assign(d, { status: 'retired', bus: null, asset_id: null, asset_code: null, sn: null }); return ok(devOut(d, assetRows(agents)))
    }
    const g = d.gateway_id ? gw(d.gateway_id) : null
    const nx = { ...d, ...Object.fromEntries(Object.entries(body).filter(([, v]) => v != null)) }
    const bad = checkCfg(g, nx.bus, nx.conn, nx.overrides, nx.params, nx.profile_id); if (bad) return bad
    Object.assign(d, nx); return ok(devOut(d, assetRows(agents)))
  }
  return err(404, 'Not Found')
}

// 配入的 form 校验，同 api_admin_devcfg.py 的 FormFields（多余字段、取值范围）和 category_forms.py 的 assign_values；
// ctx = { gateway: 请求体的 gateway_id, areas: 本项目区域 id, devs: 本项目在用设备 id }（不给就不查这几项）
const FORM_KEYS = ['wiring', 'ct_ratio', 'area_id', 'access', 'measures_device_id']
const FORM_FIELDS = { meter: ['wiring', 'ct_ratio', 'area_id'], device: ['area_id'], thermostat: ['area_id'], sensor: ['access', 'measures_device_id', 'area_id'], gateway: [] }
const ACCESS = ['rs485', 'ai_channel', 'lora_direct', 'lora_node']
const WIRING_BY_PHASE = { '1P': ['1P2W'], '3P': ['3P3W', '3P4W'] }
export function checkForm(kind, form, rated, ctx = null) {
  const v = (s) => err(422, s, 'validation_failed'), bad = (s) => err(422, s, 'config_invalid')
  const odd = Object.keys(form).filter((k) => !FORM_KEYS.includes(k)); if (odd.length) return v(`form.${odd[0]}: Extra inputs are not permitted`)
  if (form.wiring != null && !['1P2W', '3P3W', '3P4W'].includes(form.wiring)) return v('form.wiring: 只能是 1P2W / 3P3W / 3P4W')
  if (form.access != null && !ACCESS.includes(form.access)) return v(`form.access: 只能是 ${ACCESS.join(' / ')}`)
  for (const k of ['area_id', 'measures_device_id']) if (form[k] != null && !Number.isInteger(form[k])) return v(`form.${k}: 要是整数`)
  if (form.ct_ratio != null && !(typeof form.ct_ratio === 'number' && form.ct_ratio > 0 && form.ct_ratio <= 100000)) return v('form.ct_ratio: 要大于 0、不超过 100000')
  const extra = Object.keys(form).filter((k) => form[k] != null && !(FORM_FIELDS[kind] || []).includes(k)).sort()
  if (extra.length) return bad(`表单族 ${kind} 的设备不收 ${extra.join(', ')}`)
  if (kind === 'meter') {
    const phase = rated?.phase, extCt = rated?.ext_ct
    if (form.wiring == null) return bad('电表要填接线方式 wiring')
    if (WIRING_BY_PHASE[phase] && !WIRING_BY_PHASE[phase].includes(form.wiring)) return bad(`型号是 ${phase} 表，接线方式只能是 ${WIRING_BY_PHASE[phase].join(' / ')}`)
    if (extCt === true && form.ct_ratio == null) return bad('外接互感器的电表要填互感器变比 ct_ratio')
    if (extCt === false && form.ct_ratio != null) return bad('型号不外接互感器，不收 ct_ratio')
  } else if (kind === 'thermostat' && form.area_id == null) return bad('温控器要选房间 area_id')
  else if (kind === 'sensor') {
    const acc = form.access
    if (acc == null) return bad('传感器要选接入方式 access')
    if (ctx && ['rs485', 'lora_direct'].includes(acc) && ctx.gateway == null) return bad(`${acc === 'rs485' ? '直连 485' : 'LoRa 直连'}的传感器要选网关和总线`)
    if (ctx && ['ai_channel', 'lora_node'].includes(acc) && ctx.gateway != null) return bad(`${acc === 'ai_channel' ? '接在采集模块通道上' : '挂在 LoRa 节点下'}的传感器不直接接网关；通道在${acc === 'ai_channel' ? '采集模块' : 'LoRa 节点'}的测点上指过来（测点计量对象）`)
    if (form.measures_device_id == null && form.area_id == null) return bad('传感器要选测的是哪台设备（measures_device_id）或哪个区域（area_id）')
  }
  if (ctx && form.area_id != null && !ctx.areas.has(form.area_id)) return bad(`区域 #${form.area_id} 不存在或不属于本项目`)
  if (ctx && form.measures_device_id != null && !ctx.devs.has(form.measures_device_id)) return bad(`计量对象 #${form.measures_device_id} 不存在、不属于本项目、已移出或是自己`)
  return null
}
