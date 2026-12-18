// 用电分类接口的模拟：P1-13a 只读（字典、项目电表、区域）+ P1-13b 写（电表逐块 / 批量、区域、项目自建细分、大类和平台预置细分）。
// 返回形状照 newco/api_admin_energy.py、api_admin_energy_write.py（docs/api/openapi.json 的 Energy* 模型）；规则以后端为准，这里只模拟常见的校验。
import { mockFlag } from './mockModels.js'
export const longNames = () => globalThis.localStorage?.getItem('newco.mockLongAreas') === '1'   // 手机检查用：长中文、连续英文的项目名和区域名
const err = (status, detail, code) => ({ status, json: code ? { detail, code } : { detail } })
const ok = (json, status = 200) => ({ status, json })
const sees = (me) => ['platform', 'agent'].includes(me?.caps?.devices?.scope) && me.caps.devices.access !== 'none'
const writes = (me) => sees(me) && me.caps.devices.access === 'rw'
const clone = (x) => JSON.parse(JSON.stringify(x))
const sub = (id, category_code, name) => ({ id, category_code, station_id: null, name, std_code: null })
const CATS = [
  { code: 'hvac', name: '暖通空调', std_code: null, sort: 10, status: 'active' },
  { code: 'lighting', name: '照明', std_code: null, sort: 20, status: 'active' },
  { code: 'production', name: '生产加工', std_code: null, sort: 30, status: 'active' },
  { code: 'power', name: '动力', std_code: null, sort: 40, status: 'active' },
  { code: 'office', name: '办公', std_code: null, sort: 50, status: 'active' },
  { code: 'other', name: '其他', std_code: null, sort: 60, status: 'active' },
]
const SUBS = [sub(1, 'hvac', '主机'), sub(2, 'hvac', '水泵'), sub(3, 'hvac', '冷却塔'), sub(4, 'hvac', '末端'),
  sub(5, 'power', '空压'), sub(6, 'power', '电梯'), sub(7, 'power', '给排水'), sub(8, 'power', '通风')]
let nextId = 1000
const T = '2026-12-09T10:00:00+08:00'
const projects = new Map()   // station_id -> { meters, areas }
const blank = { configured: false, is_total: false, category_code: null, subitem_id: null, area_id: null, measures_device_id: null, max_kw: null, updated_at: null }
// 设备：ctx.devices(sid) = 设备配置模拟里这个项目的设备（mock.js 接上，kind = meter 的并进电表）；没接时只有下面两台造出来的被计量设备
const OTHERS = (sid) => [{ id: sid * 100 + 50, code: 'ch-1', name: '1 号冷机', kind: 'other', status: 'active' }, { id: sid * 100 + 51, code: 'ac-1', name: '1 号空压机', kind: 'compressor', status: 'active' }]
// 温控器表单演示（P2-04b，newco.mockCategoryForms 开时）：1 号楼 3 层，房间 301–305（没有 306，演示「楼层下没有这间」）
const floor3 = (sid, a1) => { if (!mockFlag('newco.mockCategoryForms')) return []
  const f = sid * 10 + 3; return [{ id: f, parent_id: a1, name: '3 层', kind: 'floor' }, ...[1, 2, 3, 4, 5].map((i) => ({ id: sid * 1000 + 300 + i, parent_id: f, name: `30${i}`, kind: 'room' }))] }
/** 项目的区域 id（配入时校验 form.area_id，同后端查 station_area） */
export const areaIdsOf = (sid, ctx) => new Set(project(sid, ctx).areas.map((a) => a.id))
function project(sid, ctx = {}) {
  if (!projects.has(sid)) {
    const a1 = sid * 10 + 1, a2 = sid * 10 + 2, target = (ctx.devices?.(sid) || []).find((d) => d.kind !== 'meter')?.id ?? sid * 100 + 50
    const m = (k, code, name, cfg) => ({ device_id: sid * 100 + k, code, name, status: 'active', ...blank, ...(cfg && { configured: true, updated_at: T, ...cfg }) })
    projects.set(sid, {
      areas: [{ id: a1, parent_id: null, name: longNames() ? '一号生产楼（含动力中心、空压站房、循环水泵房及二期扩建预留机房）东侧裙房' : '1 号楼', kind: 'building' }, { id: a2, parent_id: a1, name: longNames() ? 'Compressor-Room-B1-Extension-North-Wing-Temporary-Area' : '1 层', kind: 'floor' }, ...floor3(sid, a1)],
      meters: [m(1, 'meter-ch1', 'CH-1 电表', { category_code: 'hvac', subitem_id: 1, area_id: a2, measures_device_id: target, max_kw: 220 }),
        m(2, 'meter-main', '总进线电表', { is_total: true }), m(3, 'meter-new', '新装电表', null)],
    })
  }
  const p = projects.get(sid), devs = ctx.devices?.(sid) || []
  for (const d of devs) {   // 设备配置里新配入的电表进用电分类（未配置）；移出 / 移回跟着设备走
    const m = p.meters.find((x) => x.device_id === d.id)
    if (m) m.status = d.status; else if (d.kind === 'meter') p.meters.push({ device_id: d.id, code: d.code, name: d.name, status: d.status, ...blank })
  }
  p.devices = [...OTHERS(sid), ...devs]
  return p
}
const catOut = (c) => ({ ...c, subitems: SUBS.filter((s) => s.station_id === null && s.category_code === c.code).map(({ id, name, std_code }) => ({ id, name, std_code })) })
function meterOut(m) {
  const c = CATS.find((x) => x.code === m.category_code), s = SUBS.find((x) => x.id === m.subitem_id)
  return { ...m, category_name: c?.name ?? null, category_status: c?.status ?? null, subitem_name: s?.name ?? null }
}

const otherTotals = (p, did) => p.meters.filter((x) => x.is_total && x.status === 'active' && x.device_id !== did).map((x) => x.code).sort()
export const multiTotal409 = (codes) => ({ status: 409, json: { detail: `本项目已有总表 ${codes.join('、')}，多路进线请确认后再设`, code: 'multi_total_confirm', total_meters: codes } })
/** 移回设备前（mockDevcfg 调）：这台是不是总表、本项目别的在用总表；项目在用电分类里还没建过时 null。status = 设备配置里的现状（用电分类这边的可能还没同步） */
export function energyTotalsOf(sid, did, statusOf = () => null) {
  const p = projects.get(sid)
  if (!p) return null
  const live = (x) => (statusOf(x.device_id) ?? x.status) === 'active'
  return { self: !!p.meters.find((x) => x.device_id === did)?.is_total,
    others: p.meters.filter((x) => x.is_total && x.device_id !== did && live(x)).map((x) => x.code).sort() }
}

/** 改一块表（在副本上改，调用方决定是否落下）；不通过返回错误响应。confirm = 请求带了 confirm_multi_total */
function applyMeter(sid, p, did, b, confirm = false) {
  if (b.parent_meter_id != null) return err(400, '不支持设置上级电表（parent_meter_id）', 'bad_request')
  const m = p.meters.find((x) => x.device_id === did)
  if (!m) return err(404, `本项目没有设备 #${did}`, 'not_found')
  const n = { ...m }
  for (const k of ['is_total', 'category_code', 'subitem_id', 'area_id', 'measures_device_id', 'max_kw']) if (k in b) n[k] = b[k]
  if ('category_code' in b && !('subitem_id' in b) && n.category_code !== m.category_code) n.subitem_id = null
  if (n.is_total) { n.category_code = null; n.subitem_id = null }
  const bad = (d) => err(422, d, 'energy_invalid')
  if (n.category_code && n.category_code !== m.category_code && CATS.find((c) => c.code === n.category_code)?.status !== 'active') return bad(`大类 ${n.category_code} 不存在或已停用`)
  if (n.subitem_id != null) {
    const s = SUBS.find((x) => x.id === n.subitem_id)
    if (!n.category_code) return bad('填细分要先填大类')
    if (!s || (s.station_id !== null && s.station_id !== sid)) return bad(`细分 #${n.subitem_id} 不存在或不属于本项目`)
    if (s.category_code !== n.category_code) return bad(`细分「${s.name}」属于大类 ${s.category_code}，和所填大类 ${n.category_code} 不一致`)
  }
  if (n.area_id != null && !p.areas.some((a) => a.id === n.area_id)) return bad(`区域 #${n.area_id} 不存在或不属于本项目`)
  const mid = n.measures_device_id
  if (mid != null && mid !== m.measures_device_id) {   // 计量对象：本项目的设备、不是电表、没有别的在用电表
    // 设备要存在、属于本项目（P1-13b 遗留：以前只按 id 段猜项目，不存在的设备也能过）；错误码同后端
    const dev = p.devices.find((x) => x.id === mid) || p.meters.find((x) => x.device_id === mid)
    if (mid === did || !dev) return bad(`计量对象 #${mid} 不存在、不属于本项目或是这块表自己`)
    const asMeter = p.meters.find((x) => x.device_id === mid) || (dev.kind === 'meter' && dev)
    if (asMeter) return bad(`计量对象 ${asMeter.code} 是电表；计量对象要选被计量的设备`)
    const o = p.meters.find((x) => x.measures_device_id === mid && x.status === 'active' && x.device_id !== did)
    if (o && m.status === 'active') return err(409, `设备 #${mid} 已有在用的电表 ${o.code}（同一台设备两块在用电表会重复计电量）`, 'meter_conflict')
  }
  if (n.is_total && !m.is_total && m.status === 'active' && !confirm) {   // 多路进线要确认（同后端 multi_total_guard）
    const codes = otherTotals(p, did)
    if (codes.length) return multiTotal409(codes)
  }
  // 同后端：配置行在「给了总表 / 大类 / 细分 / max_kw」时才建（configured = true）；只改区域、计量对象不算配置
  const em = ['is_total', 'category_code', 'subitem_id', 'max_kw'].some((k) => k in b)
  Object.assign(m, n, em ? { configured: true, updated_at: new Date().toISOString() } : {})
  return null
}

/** visible()：可见的项目 id（同 devcfgApi 的可见范围：平台全部、服务商本服务商名下） */
export function energyApi(method, p, me, ctx, body = {}) {
  const { visible } = ctx
  const hit = /^\/admin\/(energy-categories(\/[a-z0-9_]+(\/subitems)?)?|energy-subitems\/\d+|projects\/\d+\/(energy-meters|areas|energy-subitems)(\/\d+)?)$/.test(p)
  if (!hit) return null
  if (!sees(me)) return err(403, '用电分类只给平台和服务商管理员', 'forbidden')
  const plat = me.caps.devices.scope === 'platform'
  if (method !== 'GET' && !writes(me)) return err(403, 'no write access to devices', 'forbidden')
  if (/^\/admin\/(energy-categories\/|energy-subitems\/)/.test(p)) {   // 字典：只给平台管理员改
    if (method === 'GET') return err(405, 'Method Not Allowed')
    if (me.role !== 'platform_admin') return err(403, '用电大类字典和平台预置细分只有平台管理员能改', 'forbidden')
    let m = p.match(/^\/admin\/energy-categories\/([a-z0-9_]+)(\/subitems)?$/)
    if (m) {
      const c = CATS.find((x) => x.code === m[1])
      if (!c) return err(404, '大类不存在', 'not_found')
      if (m[2] && method === 'POST') {
        if (c.status !== 'active') return err(422, `大类 ${c.code} 已停用，不能再加细分`, 'energy_invalid')
        if (SUBS.some((s) => s.category_code === c.code && s.name === body.name)) return err(409, `大类 ${c.code} 下已有细分「${body.name}」`, 'already_exists')
        const s = { id: nextId++, category_code: c.code, station_id: null, name: body.name, std_code: body.std_code || null }
        SUBS.push(s)
        return ok(clone(s), 201)
      }
      if (!m[2] && method === 'PATCH') { Object.assign(c, body); return ok(clone(catOut(c))) }
      return err(405, 'Method Not Allowed')
    }
    m = p.match(/^\/admin\/energy-subitems\/(\d+)$/)
    const s = SUBS.find((x) => x.id === +m[1] && x.station_id === null)
    if (!s) return err(404, '细分不存在', 'not_found')
    if (method !== 'PATCH') return err(405, 'Method Not Allowed')
    Object.assign(s, body)
    return ok(clone(s))
  }
  if (p === '/admin/energy-categories') {
    if (method !== 'GET') return err(405, 'Method Not Allowed')
    return ok({ items: CATS.filter((c) => plat || c.status === 'active').map((c) => clone(catOut(c))) })
  }
  const m = p.match(/^\/admin\/projects\/(\d+)\/(energy-meters|areas|energy-subitems)(?:\/(\d+))?$/)
  const sid = +m[1], id = m[3] ? +m[3] : null
  if (!visible().includes(sid)) return err(404, '项目不存在', 'not_found')
  const pr = project(sid, ctx)
  const list = () => ok({ station_id: sid, items: pr.meters.map(meterOut).map(clone) })
  if (m[2] === 'energy-meters') {
    if (method === 'GET' && id === null) return list()
    if (method !== 'PATCH') return err(405, 'Method Not Allowed')
    const items = id === null ? body.items || [] : [{ ...body, device_id: id }]
    const saved = clone(pr.meters)
    for (const it of items) {
      const e = applyMeter(sid, pr, it.device_id, it, body.confirm_multi_total === true)
      if (e) {
        pr.meters = saved   // 整批不生效
        if (id === null) e.json.detail = `电表 ${saved.find((x) => x.device_id === it.device_id)?.code ?? '#' + it.device_id}：${e.json.detail}；整批没有生效`
        return e
      }
    }
    return id === null ? list() : ok(clone(meterOut(pr.meters.find((x) => x.device_id === id))))
  }
  if (m[2] === 'areas') {
    if (method === 'GET' && id === null) return ok({ station_id: sid, items: clone(pr.areas) })
    if (method === 'POST' && id === null) {
      if (body.parent_id != null && !pr.areas.some((a) => a.id === body.parent_id)) return err(422, '上级区域不存在或不属于本项目', 'energy_invalid')
      const a = { id: nextId++, parent_id: body.parent_id ?? null, name: (body.name || '').trim(), kind: body.kind || 'other' }
      pr.areas.push(a)
      return ok(clone(a), 201)
    }
    const a = pr.areas.find((x) => x.id === id)
    if (!a) return err(404, '区域不存在', 'not_found')
    if (method === 'PATCH') {
      for (let cur = body.parent_id; cur != null; cur = pr.areas.find((x) => x.id === cur)?.parent_id) {
        if (cur === id) return err(422, '上级区域不能是它自己或它的下级（会成环）', 'energy_invalid')
      }
      Object.assign(a, body)
      return ok(clone(a))
    }
    if (method === 'DELETE') {
      if (pr.areas.some((x) => x.parent_id === id)) return err(409, `区域「${a.name}」下还有下级区域，先移走或删掉`, 'in_use')
      if (pr.meters.some((x) => x.area_id === id)) return err(409, `区域「${a.name}」还挂着设备，先改到别的区域`, 'in_use')
      pr.areas = pr.areas.filter((x) => x.id !== id)
      return ok(clone(a))
    }
    return err(405, 'Method Not Allowed')
  }
  // 项目自建细分
  if (method === 'GET' && id === null) return ok({ station_id: sid, items: clone(SUBS.filter((s) => s.station_id === sid)) })
  if (method === 'POST' && id === null) {
    if (CATS.find((c) => c.code === body.category_code)?.status !== 'active') return err(422, `大类 ${body.category_code} 不存在或已停用`, 'energy_invalid')
    if (SUBS.some((s) => s.category_code === body.category_code && s.name === body.name && (s.station_id === null || s.station_id === sid))) {
      return err(409, `大类 ${body.category_code} 下已有细分「${body.name}」`, 'already_exists')
    }
    const s = { id: nextId++, category_code: body.category_code, station_id: sid, name: body.name, std_code: body.std_code || null }
    SUBS.push(s)
    return ok(clone(s), 201)
  }
  const s = SUBS.find((x) => x.id === id && x.station_id === sid)
  if (!s) return err(404, '细分不存在', 'not_found')
  if (method === 'PATCH') { Object.assign(s, body); return ok(clone(s)) }
  if (method === 'DELETE') {
    const used = pr.meters.filter((x) => x.subitem_id === id).map((x) => x.code)
    if (used.length) return err(409, `细分「${s.name}」被电表 ${used.join('、')} 用着，先改掉这些表`, 'in_use')
    SUBS.splice(SUBS.indexOf(s), 1)
    return ok(clone(s))
  }
  return err(405, 'Method Not Allowed')
}
