// 贴牌（P1-17 接口 / P1-18 前端）的模拟数据：GET /api/brand、/api/admin/agents/{id}/brand 读写、图片上传 / 删除。只在本地开发用。
// 演示代理商的牌子挂在代理商 2（示例代理商（无锡））上，已开通；代理商 3 存过设置但没开通、也没填联系方式（看空联系方式的样子）。
// 看板：localStorage['newco.mock.brand'] = '1' 模拟经销商客户的账号——实验台（2）、1 号空压站（1）显示演示牌子，2、3 号空压站是直营（平台缺省），
// 切项目能看到牌子跟着换。管理平台：代理商管理员（newco.adminMockRole = agent_admin）看到自己的牌子，平台管理员始终是平台缺省。
// 权限口径同 newco/api_brand.py：代理商只能读写自己的；开通 / 技术支持字样只给平台改（带了但值没变不拦）；直营 409；图片按 brandImage.js 查，不过 → 422 brand_invalid。
import logoLight from './mock-brand/logo-light.png?url'
import logoDark from './mock-brand/logo-dark.png?url'
import icon from './mock-brand/icon.png?url'
import { checkPng, KINDS } from '../admin/brandImage.js'

const ok = (json, status = 200) => ({ status, json })
const err = (status, detail, code) => ({ status, json: { detail, code } })
const img = (url, bytes, width, height) => ({ sha256: url.slice(-64).padStart(64, '0'), bytes, width, height, url })
const row = (o) => ({ enabled: false, brand_name: '', tagline: null, support: { name: null, phone: null, email: null, hours: null }, show_powered_by: true,
  images: { logo_light: null, logo_dark: null, icon: null }, updated_at: '2026-12-10T10:00:00+08:00', updated_by: 'agent_demo', ...o })
const db = {
  2: row({ enabled: true, brand_name: '锡能云', tagline: '空压站节能服务', support: { name: '客服中心', phone: '0510-8000 0512', email: null, hours: '工作日 9:00–18:00' },
    images: { logo_light: img(logoLight, 1742, 360, 96), logo_dark: img(logoDark, 1740, 360, 96), icon: img(icon, 875, 96, 96) } }),
  3: row({ brand_name: '鲁中压缩空气' }),
}
// 平台缺省：客服是平台设置里的（同 api_brand.py _default）；sup = 平台设置的客服，由 mock.js 传进来
const DEFAULT = (sup) => ({ source: 'default', name: '刻度云', tagline: '工商业能源设备运维节能平台', logo_light_url: null, logo_dark_url: null, icon_url: null,
  support: { name: null, phone: null, email: null, hours: null, ...sup }, show_powered_by: false })
// 开通了、代理商没停用（agents 里 status = active）才用经销商的牌子（同 api_brand.py LIVE）
const current = (aid, sup, agents) => {
  const r = db[aid], ag = agents?.find((a) => a.id === aid)
  if (!r || !r.enabled || (ag && (ag.status !== 'active' || ag.is_direct))) return DEFAULT(sup)
  return { source: 'agent', name: r.brand_name, tagline: r.tagline, support: { ...r.support }, show_powered_by: r.show_powered_by,
    ...Object.fromEntries(KINDS.map((k) => [`${k}_url`, r.images[k]?.url || null])) }
}

/** 看板 GET /api/brand?station_id=（client.js getBrand 后端不通时） */
export function mockBrand(stationId, sup = {}) {
  let on = false
  try { on = localStorage.getItem('newco.mock.brand') === '1' } catch { /* 无 localStorage */ }
  return on && (stationId == null || [1, 2].includes(Number(stationId))) ? current(2, sup) : DEFAULT(sup)
}

/** 管理平台：命中返回 { status, json }，不归这里管返回 null。ctx.agents = 代理商表，ctx.stationAgent(sid) = 项目所属代理商，
 *  ctx.defaultAgent() = 不带 station_id 时按账号缺省项目所属的代理商（同 api_brand.py _which_agent），ctx.support() = 平台设置的客服 */
export function brandApi(method, p, q, body, me, ctx) {
  const ss = me?.scopes || [], plat = ss.some((s) => s.kind === 'platform'), mine = ss.map((s) => s.agent?.id).filter(Boolean)
  if (p === '/brand' && method === 'GET') {
    const sup = ctx.support()
    if (plat) return ok(DEFAULT(sup))
    const sid = q.get('station_id')
    // 同后端：看不到和不存在是同一个 403（Codex 第 1 轮建议）
    if (sid && !(ctx.sees ? ctx.sees(Number(sid)) : true)) return err(403, 'station_id 不在你的可见范围', 'out_of_scope')
    return ok(current(sid ? ctx.stationAgent(Number(sid)) : ctx.defaultAgent(), sup, ctx.agents))
  }
  const m = p.match(/^\/admin\/agents\/(\d+)\/brand(?:\/images\/(\w+))?$/)
  if (!m) return null
  const id = Number(m[1]), kind = m[2], cap = me?.caps?.brand
  const write = method !== 'GET'
  if (!cap || cap.access === 'none' || (write && cap.access !== 'rw')) return err(403, '没有品牌设置的权限', 'forbidden')
  if (!plat && !mine.includes(id)) return err(403, '只能看 / 改自己代理商的品牌设置', 'out_of_scope')
  const ag = ctx.agents.find((a) => a.id === id)
  if (!ag) return err(404, `代理商 ${id} 不存在`, 'not_found')
  if (write && ag.is_direct) return err(409, '直营项目始终用平台品牌，不能设置贴牌', 'conflict')
  const r = db[id] || row({ updated_at: null, updated_by: null })
  const out = (x) => ok({ agent_id: id, agent_name: ag.name, is_direct: !!ag.is_direct, configured: !!db[id], ...JSON.parse(JSON.stringify(x)), can_set_enabled: plat, can_set_powered_by: plat })
  const touch = () => { db[id] = r; r.updated_at = new Date().toISOString(); r.updated_by = me?.username || 'dev' }
  if (kind) {
    if (!KINDS.includes(kind)) return err(422, 'kind 不对', 'brand_invalid')
    if (method === 'DELETE') { if (r.images[kind]) { r.images[kind] = null; touch() } return out(r) }
    let bytes
    try { bytes = Uint8Array.from(atob(body?.png_base64 || ''), (c) => c.charCodeAt(0)) } catch { return err(422, 'png_base64 不是合法的 base64（不要带 data: 前缀）', 'brand_invalid') }
    const bad = checkPng(kind, bytes)
    if (bad) return err(422, bad, 'brand_invalid')
    const dv = new DataView(bytes.buffer)
    r.images[kind] = img(`data:image/png;base64,${body.png_base64}`, bytes.length, dv.getUint32(16), dv.getUint32(20)); touch()
    return out(r)
  }
  if (method === 'GET') return out(r)
  if (method !== 'PATCH') return null
  const b = body || {}
  for (const k of ['enabled', 'show_powered_by']) if (k in b && b[k] !== r[k] && !plat) return err(403, '开通 / 关闭贴牌和「技术支持：刻度云」只有平台管理员能改', 'forbidden')
  if (b.support_phone && !/^[0-9+\- ]+$/.test(b.support_phone.trim())) return err(422, '客服电话：只能填数字、+、- 和空格', 'brand_invalid')
  const name = 'brand_name' in b ? (b.brand_name || '').trim() : r.brand_name
  if ((('enabled' in b) ? b.enabled : r.enabled) && !name) return err(422, '开通贴牌要先填品牌名称（已开通时不能清空名称）', 'brand_invalid')
  if ('brand_name' in b) r.brand_name = name
  if ('tagline' in b) r.tagline = (b.tagline || '').trim() || null
  for (const k of ['name', 'phone', 'email', 'hours']) if (`support_${k}` in b) r.support[k] = (b[`support_${k}`] || '').trim() || null
  for (const k of ['enabled', 'show_powered_by']) if (k in b) r[k] = b[k]
  touch()
  return out(r)
}
