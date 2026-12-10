// P1-14 用电分类（规划 3.5 条目 8）：页签 / 对话框 / 字典页共用的纯函数和数据。接口见 newco/api_admin_energy.py、api_admin_energy_write.py。
// 显隐只认 /api/admin/me：features.energy_config 关时整组不出；读写同项目设备配置（平台 + 本代理商管理员，客户侧没有）；
// 大类字典和平台预置细分只给平台管理员改（代理商只读、只看到启用的大类）。
import { reactive } from 'vue'
import { api } from './api.js'

export const canSeeEnergy = (me) => me?.features?.energy_config === true && ['platform', 'agent'].includes(me?.caps?.devices?.scope)
  && (me?.caps?.devices?.access || 'none') !== 'none'
export const canEditEnergy = (me) => canSeeEnergy(me) && me.caps.devices.access === 'rw'
export const canEditEnergyDict = (me) => canEditEnergy(me) && me.caps.devices.scope === 'platform' && me.role === 'platform_admin'

export const KEEP = '__keep'   // 批量设置里的「不改」
export const AREA_KIND ={ building: '楼栋', floor: '楼层', workshop: '车间', room: '房间', other: '其他' }
export const FIELDS = ['is_total', 'category_code', 'subitem_id', 'area_id', 'measures_device_id', 'max_kw']
export const blankForm = () => ({ is_total: false, category_code: null, subitem_id: null, area_id: null, measures_device_id: null, max_kw: '' })
export const formOf = (m) => (m ? { ...Object.fromEntries(FIELDS.map((k) => [k, m[k] ?? null])), max_kw: m.max_kw ?? '' } : blankForm())

/** 区域平铺 → 按树排好的 [{ id, name, depth, path }]（path = 「1 号楼 / 1 层」，下拉和列表都用它） */
export function areaTree(areas = []) {
  const kids = new Map(), ids = new Set(areas.map((a) => a.id)), out = []
  for (const a of areas) { const p = ids.has(a.parent_id) ? a.parent_id : null; (kids.get(p) || kids.set(p, []).get(p)).push(a) }
  const walk = (p, depth, pre) => (kids.get(p) || []).sort((x, y) => x.name.localeCompare(y.name, 'zh')).forEach((a) => {
    const path = pre ? `${pre} / ${a.name}` : a.name
    out.push({ ...a, depth, path }); if (depth < 20) walk(a.id, depth + 1, path)
  })
  walk(null, 0, '')
  return out
}
/** 某个区域和它的全部下级（改上级时这些不能选，选了会成环） */
export function subtree(areas, id) {
  const out = new Set([id]); let grew = true
  while (grew) { grew = false; for (const a of areas) if (out.has(a.parent_id) && !out.has(a.id)) { out.add(a.id); grew = true } }
  return out
}

/** 细分下拉：所选大类的平台预置 + 本项目自建；cur = 电表现在的细分（大类停用、字典里看不到时也要显示出来） */
export function subOptions(cats, projectSubs, code, cur = null) {
  if (!code) return []
  const c = (cats || []).find((x) => x.code === code)
  const opts = [...(c?.subitems || []).map((s) => ({ id: s.id, name: s.name, own: false })),
    ...(projectSubs || []).filter((s) => s.category_code === code).map((s) => ({ id: s.id, name: s.name, own: true }))]
  if (cur?.id != null && !opts.some((o) => o.id === cur.id)) opts.push({ id: cur.id, name: cur.name || `#${cur.id}`, own: false })
  return opts
}
/** 大类下拉：启用的；电表现在的大类停用了也列出来（标「已停用」），不改它就能原样保存 */
export function catOptions(cats, cur = null) {
  const opts = (cats || []).filter((c) => c.status === 'active').map((c) => ({ code: c.code, name: c.name }))
  if (cur?.code && !opts.some((o) => o.code === cur.code)) opts.push({ code: cur.code, name: `${cur.name || cur.code}（已停用）`, off: true })
  return opts
}

/** 表单里 max_kw 的问题（空串 = 没问题） */
export const kwError = (v) => (v === '' || v == null ? '' : Number.isFinite(+v) && +v > 0 && +v <= 1e6 ? '' : '最大功率要大于 0、不超过 1000000 kW')

/** 一块表的 PATCH 体：只带改了的字段；总表不带大类、细分（后端强制清空）；没有配置行的表保存即确认（带上 is_total，后端建配置行） */
export function meterBody(form, orig) {
  const o = formOf(orig), f = { ...form, max_kw: form.max_kw === '' || form.max_kw == null ? null : +form.max_kw }, b = {}
  if (o.max_kw === '') o.max_kw = null
  for (const k of FIELDS) if (f[k] !== o[k]) b[k] = f[k]
  if ('category_code' in b && !f.is_total) b.subitem_id = f.subitem_id
  if (f.is_total) { delete b.category_code; delete b.subitem_id }
  if (orig && !orig.configured) b.is_total = f.is_total
  return b
}

/** 批量：patch = { category_code?, subitem_id?, area_id? }（不改的键不带）；总表不带大类和细分 */
export function batchBody(meters, patch) {
  return { items: meters.map((m) => {
    const it = { device_id: m.device_id, ...patch }
    if (m.is_total) { delete it.category_code; delete it.subitem_id }
    return it
  }).filter((it) => Object.keys(it).length > 1) }
}

/** 写接口报错 → 一句话。后端 detail 写明了哪块表、哪里不对（批量的开头是「电表 位号：」），原样带上 */
export function energyErr(e, { batch = false } = {}) {
  const d = typeof e?.detail === 'string' ? e.detail : Array.isArray(e?.detail) ? e.detail.map((x) => x?.msg || x).join('；') : ''
  if (!e?.status) return '请求没有发出去（网络不通或服务没响应），这次没有生效，请重试。'
  if (e.status === 403) return '没有权限改用电配置。'
  let t = d || (e.status === 404 ? '项目或对象不存在，或已不在你的可见范围' : `保存失败（HTTP ${e.status}）`)
  if (e.multiTotalCancelled) t += '。没有确认，这次没有保存'
  if (batch && !/整批没有生效/.test(t)) t += '；整批没有生效'
  return t
}

// ---- 多块总表（多路进线）确认（决策记录 2026-12-10）----
// 项目已有在用的总表时再设一块（改用电配置、批量、移回总表），后端回 409 multi_total_confirm，total_meters = 现有总表位号。
// 确认框只有一个，挂在 AdminLayout（MultiTotalConfirm.vue）；这里是它的状态和「收到 409 → 问 → 带 confirm_multi_total 重发」。
export const multiAsk = reactive({ codes: null, resolve: null })
/** 弹确认框列出现有总表 → Promise<boolean>（确认 true；取消、关掉 false）。上一个还没答的按取消算 */
export function askMultiTotal(codes) {
  return new Promise((resolve) => { multiAsk.resolve?.(false); Object.assign(multiAsk, { codes, resolve }) })
}
export function answerMultiTotal(yes) { const r = multiAsk.resolve; Object.assign(multiAsk, { codes: null, resolve: null }); r?.(yes) }
/** 409 multi_total_confirm → 现有总表位号（响应没带列表时从 detail「本项目已有总表 A、B，」里取）；别的错误 → null */
export function multiTotalsOf(e) {
  if (e?.status !== 409 || e.code !== 'multi_total_confirm') return null
  if (Array.isArray(e.totalMeters) && e.totalMeters.length) return e.totalMeters
  const m = /已有总表 (.+?)，/.exec(typeof e.detail === 'string' ? e.detail : '')
  return m ? m[1].split('、') : []
}
/** send(confirm) 发请求；收到 409 multi_total_confirm 时问一次，确认后 send(true) 重发。取消时抛原来的错误（带 multiTotalCancelled） */
export async function withMultiTotal(send) {
  try { return await send(false) } catch (e) {
    const codes = multiTotalsOf(e)
    if (!codes) throw e
    if (!(await askMultiTotal(codes))) { e.multiTotalCancelled = true; throw e }
    return await send(true)
  }
}

/** 一个项目的用电分类数据：大类字典、项目自建细分、区域、项目设备（计量对象下拉、YAML 标记用）。页签和两个对话框共用一份写法 */
// 接口上限（Codex r1 建议 3）：计量对象下拉最多拉前 DEV_CAP 台设备，多出来的按位号搜；批量一次 1–BATCH_MAX 块（docs/api 批量接口）
export const DEV_CAP = 2000, BATCH_MAX = 500
export function useEnergyRefs() {
  const s = reactive({ sid: null, cats: null, subs: [], areas: [], devices: [], devCapped: false, err: '', loading: false })
  async function devicesOf(sid) {
    const out = []; let total = 0
    for (let page = 1; page <= DEV_CAP / 100; page++) {
      const r = await api.configDevices(sid, { page, page_size: 100 })
      out.push(...r.items); total = r.total ?? 0; if (out.length >= total || !r.items.length) break
    }
    return { items: out, capped: total > out.length }
  }
  s.load = async (sid) => {
    s.sid = sid; s.loading = true; s.err = ''
    try {
      const [c, sb, a, d] = await Promise.all([api.energyCategories(), api.energySubitems(sid), api.energyAreas(sid), devicesOf(sid).catch(() => ({ items: [], capped: false }))])
      if (s.sid !== sid) return
      Object.assign(s, { cats: c.items, subs: sb.items, areas: a.items, devices: d.items, devCapped: d.capped })
    } catch (e) { if (s.sid === sid) { s.err = energyErr(e); s.cats ||= [] } } finally { if (s.sid === sid) s.loading = false }
  }
  // 晚到时已换了项目：不并进别的项目的列表
  s.addArea = async (b) => { const sid = s.sid, a = await api.createEnergyArea(sid, b); if (s.sid === sid) s.areas = [...s.areas, a]; return a }
  s.addSub = async (b) => { const sid = s.sid, x = await api.createEnergySubitem(sid, b); if (s.sid === sid) s.subs = [...s.subs, x]; return x }
  // 下拉没列全时按位号 / 名称搜，搜到的并进下拉；返回搜到几台（切了项目返回 0、不并）
  s.findDevices = async (q) => {
    const sid = s.sid, r = await api.configDevices(sid, { q, page: 1, page_size: 100 })
    if (s.sid !== sid) return 0
    const have = new Set(s.devices.map((d) => d.id)); s.devices = [...s.devices, ...r.items.filter((d) => !have.has(d.id))]; return r.items.length
  }
  s.reloadAreas = async () => { s.areas = (await api.energyAreas(s.sid)).items }
  return s
}
