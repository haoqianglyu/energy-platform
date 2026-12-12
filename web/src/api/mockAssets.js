// 本地模拟：设备库接口（/api/admin/assets*，契约见 newco/api_admin_assets.py）。型号从 mockModels 取，服务商从 mock.js 的 adminDb 取。
// 平台管理员看全部；服务商管理员只看本服务商名下（看不到在库的和别家的）；录入 / 导入 / 分配 / 收回 / 报废只给平台。
import { modelsApi } from './mockModels.js'
import { ASSET_STATUS } from '../admin/assets.js'
import { mockList, MockListError } from '../lib/listing.js'

const PLAT = { caps: { models: { access: 'rw', scope: 'platform' } } }
const err = (status, detail) => ({ status, json: { detail } })
const ok = (json, status = 200) => ({ status, json })
const EV_LIST = { mode: 'cursor', defaultSort: '-at', sorts: { '-at': [['at', true], ['id', true]], at: [['at', false], ['id', false]] } }
const H = 3600e3, iso = (ms) => new Date(Date.now() - ms).toISOString()
const db = { list: null, events: [], seq: 0, ev: 0, batch: 0 }
const PRE = { power_meter: 'EM', ai_module: 'AI', pressure_sensor: 'PS', th_sensor: 'TH', flow_meter: 'FM', lora_node: 'LN', lora_gateway: 'LG', edge_gateway: 'GW', compressor: 'AC', chiller: 'CH', pump: 'PU' }
const code = (cat) => `KD-${PRE[cat] || 'XX'}-${(++db.seq * 7919 + 100000).toString(36).toUpperCase().slice(-6)}`
const PROJ = [{ id: 21, code: 'st-huishan-01', name: '惠山一号空压站' }, { id: 11, code: 'st-lab-01', name: '实验台空压站' }]
function models() { return modelsApi('GET', '/admin/models', new URLSearchParams({ page_size: '100' }), null, PLAT).json.items }
function ev(a, action, from, to, actor, detail = {}, at) {
  db.events.push({ id: ++db.ev, asset_id: a.id, at: at || new Date().toISOString(), actor, action, from_status: from, to_status: to, agent_id: a.agent?.id ?? null, station_id: a.project?.id ?? null, detail })
}
function init(agents) {
  if (db.list) return
  db.list = []
  const ag = (id) => { const x = agents.find((y) => y.id === id); return x ? { id: x.id, name: x.name } : null }
  const ms = models().filter((m) => m.status === 'active')
  const plan = ['installed', 'installed', 'allocated', 'in_stock', 'in_stock', 'installed', 'repair', 'allocated', 'in_stock', 'scrapped', 'installed', 'in_stock']
  let k = 0
  // 每 7 台有 1 台长 SN（≥ 30 字符）：当初给 e2e registry-layout 复现长 SN 撑宽用（设备库列表页已删，硬件详情仍会显示）
  for (const m of ms) for (let j = 0; j < 3; j++) {
    const st = plan[k++ % plan.length], agent = st === 'in_stock' ? null : ag(k % 3 ? 2 : 6), inst = st === 'installed'
    const a = { id: db.seq + 1, asset_code: code(m.category_code), sn: `${m.model_no.replace(/[^A-Z0-9]/gi, '').slice(0, 4).toUpperCase()}${String(23110500 + k * 37)}${k % 7 === 1 ? '-2026Q3-BATCH0007-UNIT' + String(k).padStart(4, '0') : ''}`, sn_source: 'vendor', ownership: 'platform',
      status: st, online: inst ? k % 5 !== 1 : null, last_data_at: inst ? iso(k % 5 === 1 ? 26 * H : 40e3 + k * 1000) : null,
      model: { id: m.id, model_no: m.model_no, name: m.name }, category: { code: m.category_code, name: m.category_name }, brand: { id: m.brand_id, name: m.brand_name },
      agent, project: inst ? PROJ[agent?.id === 2 ? 0 : 1] : null, device_id: inst ? 100 + k : null, gateway_id: null, hw: {}, mfg_date: '2026-08-1' + (k % 9), warranty_until: '2028-08-1' + (k % 9),
      batch_id: null, note: '', created_at: iso((40 - k) * 24 * H), updated_at: iso(k * H) }
    db.list.push(a)
    ev(a, 'create', null, 'in_stock', '平台管理员', {}, a.created_at)
    if (agent) ev(a, 'allocate', 'in_stock', 'allocated', '平台管理员', { agent_id: agent.id }, iso((38 - k) * 24 * H))
    if (inst || st === 'repair' || st === 'scrapped') ev(a, 'install', 'allocated', 'installed', '服务商管理员', { station_id: (inst ? a.project : PROJ[0]).id }, iso((30 - k) * 24 * H))
    if (st === 'repair' || st === 'scrapped') ev(a, 'remove', 'installed', 'allocated', '服务商管理员', { station_id: PROJ[0].id }, iso(4 * 24 * H))
    if (st === 'repair') ev(a, 'repair', 'allocated', 'repair', '服务商管理员', { note: '485 口不通，返厂' }, iso(3 * 24 * H))
    if (st === 'scrapped') ev(a, 'scrap', 'allocated', 'scrapped', '平台管理员', { reason: '雷击烧毁' }, iso(2 * 24 * H))
  }
}
const plat = (me) => me?.caps?.registry?.scope === 'platform'
const myAgent = (me) => me?.scopes?.find((s) => s.agent)?.agent?.id
const visible = (me, a) => plat(me) || (a.agent && a.agent.id === myAgent(me))
const brandHit = (b, s) => { const k = (x) => String(x || '').toLowerCase().replace(/[\s\-_.]/g, ''); return [b.name, b.code, ...(b.aliases || [])].some((x) => k(x) === k(s)) }
const dateOk = (s) => s == null || s === '' || (/^\d{4}-\d{2}-\d{2}$/.test(s) && !isNaN(new Date(s)))
function mk(m, f, actor, batch) {
  const a = { id: db.seq + 1, asset_code: code(m.category_code), sn: f.sn || '', sn_source: f.sn ? 'vendor' : 'platform', ownership: 'platform', status: 'in_stock', online: null, last_data_at: null,
    model: { id: m.id, model_no: m.model_no, name: m.name }, category: { code: m.category_code, name: m.category_name }, brand: { id: m.brand_id, name: m.brand_name },
    agent: null, project: null, device_id: null, gateway_id: null, hw: f.hw || {}, mfg_date: f.mfg_date || null, warranty_until: f.warranty_until || null, batch_id: batch, note: f.note || '',
    created_at: new Date().toISOString(), updated_at: new Date().toISOString() }
  if (!a.sn) a.sn = a.asset_code
  db.list.unshift(a); ev(a, batch ? 'import' : 'create', null, 'in_stock', actor, batch ? { batch_id: batch } : {}); return a
}
const out = (a) => ({ ...a, status_name: ASSET_STATUS[a.status] })

export function assetsApi(method, p, q, body, me, agents) {
  if (!p.startsWith('/admin/assets')) return null
  const acc = me?.caps?.registry?.access
  if (!acc || acc === 'none') return err(403, 'forbidden')
  init(agents)
  const actor = me?.display_name || '平台管理员'
  const onlyPlat = () => (!plat(me) ? err(403, '录入 / 导入 / 分配 / 收回 / 报废只给平台管理员') : null)
  let m
  if (p === '/admin/assets' && method === 'GET') {
    const g = (k) => q?.get?.(k) || null, st = g('status'), kw = (g('q') || '').toLowerCase()
    let l = db.list.filter((a) => visible(me, a))
    if (st === 'online' || st === 'offline') l = l.filter((a) => a.status === 'installed' && a.online === (st === 'online'))
    else if (st) l = l.filter((a) => a.status === st)
    for (const [k, f] of [['category', (a) => a.category.code], ['brand_id', (a) => String(a.brand.id)], ['model_id', (a) => String(a.model.id)], ['agent_id', (a) => String(a.agent?.id)], ['batch_id', (a) => String(a.batch_id)]]) if (g(k)) l = l.filter((a) => f(a) === g(k))
    if (kw) l = l.filter((a) => a.sn.toLowerCase().includes(kw) || a.asset_code.toLowerCase().includes(kw))
    // 页码分页，形状同接口（列表分页规范 §3.2）；facets=status 不应用 status 自己的筛选
    const size = Math.min(+(g('page_size') || g('limit') || 20), 100), page = +(g('page') || 0) || Math.floor(+(g('offset') || 0) / size) + 1
    const res = { items: l.slice((page - 1) * size, page * size).map(out), page, page_size: size, total: l.length }
    if ((g('facets') || '').split(',').includes('status')) {
      const fs = {}
      for (const a of db.list.filter((a) => visible(me, a))) fs[a.status] = (fs[a.status] || 0) + 1
      res.facets = { status: fs }
    }
    return ok(res)
  }
  if ((m = p.match(/^\/admin\/assets\/(\d+)$/)) && method === 'GET') {
    const a = db.list.find((x) => x.id === +m[1]); if (!a || !visible(me, a)) return err(404, '设备不存在或不在你的范围内')
    const mine = myAgent(me)
    const es = db.events.filter((e) => e.asset_id === a.id && (plat(me) || e.agent_id === mine)).sort((x, y) => (x.at < y.at ? 1 : -1))
    return ok({ ...out(a), events: es.slice(0, 20).map(({ asset_id, ...e }) => e) })   // 详情只带最近 20 条，全量走 /events
  }
  if ((m = p.match(/^\/admin\/assets\/(\d+)\/events$/)) && method === 'GET') {   // 设备履历，游标分页（列表分页规范 §6 第 6 项）
    const a = db.list.find((x) => x.id === +m[1]); if (!a || !visible(me, a)) return err(404, '设备不存在或不在你的范围内')
    const mine = myAgent(me)
    const es = db.events.filter((e) => e.asset_id === a.id && (plat(me) || e.agent_id === mine)).map(({ asset_id, ...e }) => e)
    try { const r = mockList(es, Object.fromEntries(q), EV_LIST); delete r.total; delete r.total_capped; return ok(r) }
    catch (e) { if (e instanceof MockListError) return err(400, { code: e.code, message: e.message }); throw e }
  }
  if (p === '/admin/assets' && method === 'POST') {
    const x = onlyPlat(); if (x) return x
    const md = models().find((y) => y.id === body.model_id); if (!md) return err(404, '型号不存在')
    if (md.status !== 'active') return err(409, '型号未启用')
    if (body.sn && db.list.some((a) => a.model.id === md.id && a.sn === body.sn)) return err(409, '同一型号下这个 SN 已登记过')
    if (!dateOk(body.mfg_date) || !dateOk(body.warranty_until)) return err(422, '日期要写成 YYYY-MM-DD')
    return ok(out(mk(md, body, actor, null)), 201)
  }
  if (p === '/admin/assets/import' && method === 'POST') {
    const x = onlyPlat(); if (x) return x
    if (body.rows.length > 2000) return err(422, 'rows: 最多 2000 行')
    const ms = models(), brands = modelsApi('GET', '/admin/models/brands', null, null, PLAT).json.items
    const cats = modelsApi('GET', '/admin/models/categories', null, null, PLAT).json.items
    const errs = [], seen = new Map(), hit = []
    body.rows.forEach((r, i) => {
      const n = i + 1, e = (field, message) => errs.push({ row: n, field, message })
      if (!cats.some((c) => c.code === r.category)) return e('category', `没有类别「${r.category}」`)
      const b = brands.find((y) => brandHit(y, r.brand)); if (!b) return e('brand', `没有品牌「${r.brand}」（编码、名称、别名都没对上）`)
      const md = ms.find((y) => y.category_code === r.category && y.brand_id === b.id && y.model_no.toLowerCase() === String(r.model).toLowerCase())
      if (!md) return e('model', `${b.name}没有${r.category}型号「${r.model}」`)
      if (md.status !== 'active') return e('model', `型号 ${md.model_no} 未启用`)
      if (!r.sn) return e('sn', 'SN 不能为空')
      const k = `${md.id}|${r.sn}`
      if (seen.has(k)) return e('sn', `和第 ${seen.get(k)} 行 SN 重复`)
      seen.set(k, n)
      if (db.list.some((a) => a.model.id === md.id && a.sn === r.sn)) return e('sn', 'SN 在库里已存在')
      if (!dateOk(r.mfg_date)) return e('mfg_date', '出厂日期要写成 YYYY-MM-DD')
      if (!dateOk(r.warranty_until)) return e('warranty_until', '质保到期要写成 YYYY-MM-DD')
      hit.push([md, r])
    })
    const rep = { dry_run: body.dry_run, total: body.rows.length, valid: body.rows.length - new Set(errs.map((e) => e.row)).size, errors: errs, batch_id: null, created: 0 }
    if (body.dry_run) return ok(rep)
    if (errs.length) return err(422, `有 ${errs.length} 处错误，整批没有写入`)
    const bid = ++db.batch + 40
    for (const [md, r] of hit) mk(md, { ...r, hw: { ...(r.mac ? { mac: r.mac } : {}), ...(r.dev_eui ? { dev_eui: r.dev_eui } : {}) } }, actor, bid)
    return ok({ ...rep, batch_id: bid, created: hit.length })
  }
  if ((m = p.match(/^\/admin\/assets\/(allocate|recall)$/)) && method === 'POST') {
    const x = onlyPlat(); if (x) return x
    if (body.confirm !== true) return err(400, 'confirm: 必须为 true')
    const as = body.asset_ids.map((id) => db.list.find((a) => a.id === id)); if (as.some((a) => !a)) return err(404, '设备不存在')
    if (m[1] === 'allocate') {
      const g = agents.find((y) => y.id === body.agent_id); if (!g) return err(404, '服务商不存在')
      if (g.status !== 'active') return err(409, '服务商已停用')
      if (as.some((a) => a.status !== 'in_stock')) return err(409, '有设备不在库')
      for (const a of as) { a.status = 'allocated'; a.agent = { id: g.id, name: g.name }; ev(a, 'allocate', 'in_stock', 'allocated', actor, { agent_id: g.id }) }
    } else {
      if (as.some((a) => a.status !== 'allocated')) return err(409, '有设备不是已分配（已安装的要先移出项目）')
      for (const a of as) { ev(a, 'recall', 'allocated', 'in_stock', actor, { agent_id: a.agent?.id }); a.status = 'in_stock'; a.agent = null }
    }
    return ok({ changed: as.length, asset_ids: body.asset_ids })
  }
  if ((m = p.match(/^\/admin\/assets\/(\d+)\/(repair|return|scrap)$/)) && method === 'POST') {
    const a = db.list.find((x) => x.id === +m[1]); if (!a || !visible(me, a)) return err(404, '设备不存在或不在你的范围内')
    const from = a.status
    if (m[2] === 'repair') { if (['installed', 'repair', 'scrapped'].includes(from)) return err(409, '已安装（先移出或走更换）、已在维修或已报废'); a.status = 'repair'; ev(a, 'repair', from, 'repair', actor, { note: body.note || '', back_to: from }) }
    if (m[2] === 'return') { if (from !== 'repair') return err(409, '不在维修中'); a.status = a.agent ? 'allocated' : 'in_stock'; ev(a, 'return', from, a.status, actor, { note: body.note || '' }) }
    if (m[2] === 'scrap') {
      const x = onlyPlat(); if (x) return x
      if (['installed', 'scrapped'].includes(from)) return err(409, '已安装（先移出项目）或已报废')
      if (![a.sn, a.asset_code].includes((body.confirm_sn || '').trim())) return err(422, '确认 SN 不对')
      a.status = 'scrapped'; ev(a, 'scrap', from, 'scrapped', actor, { reason: body.reason })
    }
    a.updated_at = new Date().toISOString(); return ok(out(a))
  }
  return null
}

// 第 8 段：项目设备配置模拟要读写同一份设备库
export function assetRows(agents = []) { init(agents); return db.list }
