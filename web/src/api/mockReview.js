// 型号提交公共库的模拟数据（P2-10；开关 localStorage['newco.mockModelReview'] = '1'，关时 404，同后端，另要 newco.mockAgentModels）。
// 只模拟示例服务商（id 2）：15 号检查没过、16 号待审核、17 号被驳回、18 号还没提交过。
import { modelDb, mockFlag, modelsApi, seedOwn } from './mockModels.js'

const err = (status, detail, code) => ({ status, json: { detail, code } })
const ok = (json, status = 200) => ({ status, json })
const AGENT = { agent_id: 2, agent_name: '示例服务商（无锡）' }
const P = (key, addr, unit, range) => ({ key, addr, type: 'float32', unit, scale: 1, range })
const CONTENT = { manual: '锡能 XN 系列用户手册 V2.1', polls: [{ fc: 3, start: 0, count: 8, interval_s: 5 }], points: [P('p_total', 0, 'kW', [0, 500]), P('energy_imp_kwh', 2, 'kWh', [0, 1e8]), P('freq_hz', 4, 'Hz', [45, 55])], alarms: [] }
const now = () => new Date().toISOString(), ago = (h) => new Date(Date.parse('2026-12-15T10:00:00+08:00') - h * 3600e3).toISOString()
const subs = []
let seeded = false, seq = 0
const pub = (id) => modelDb().profiles.filter((x) => x.model_id === id && x.status === 'published')
const evidence = (mid) => ({ thresholds: { min_devices: 1, hours: 24, min_ratio: 0.95 }, from: ago(24), to: ago(0), problems: [], profiles: pub(mid).map((x) => ({ profile_id: x.id, variant: 'default', version: x.version, latest: true, verified: true, incomplete: false,
  overridden_devices: 0, fresh_devices: 0, simulated_devices: 0, devices: [{ device_id: 801, code: 'm1', name: '一号总表', station_id: 31, station_name: '锡山示范厂', ok: true,
    points: [['p_total', 0.998, 12.4, 318.6, [0, 500]], ['energy_imp_kwh', 0.997, 120344, 121876, [0, 1e8]], ['freq_hz', 0.998, 49.9, 50.1, [45, 55]]].map(([key, ratio, min, max, range]) => ({ key, ratio, samples: 17240, bad_ratio: 0.002, min, max, range, in_range: true })) }] })) })
const add = (model_id, status, h, x = {}) => { const s = { id: ++seq, model_id, ...AGENT, status, submitted_at: h == null ? now() : ago(h), reviewed_at: null, review_comment: '', problems: [], lint_report: [], evidence: evidence(model_id), ...x }; subs.push(s); return s }
function seed() {
  if (seeded) return
  seeded = true; seedOwn()
  const db = modelDb(), b = db.brands.find((x) => x.owner_agent_id === 2)
  for (const [no, name] of [['XN-5500', '三相导轨电表'], ['XN-6600', '三相谐波电表'], ['XN-7700', '单相导轨电表'], ['XN-8800', '直流电表']]) {
    const id = ++db.seq.model, vid = ++db.seq.variant
    db.models.push({ id, category_code: 'power_meter', brand_id: b.id, model_no: no, name, rated: {}, status: 'active', verify: 'manual', twin_template: null, note: '', owner_agent_id: 2 })
    db.variants.push({ id: vid, model_id: id, code: 'default', name: '默认用法', note: '', source_template: null, status: 'active' })
    db.profiles.push({ id: ++db.seq.profile, model_id: id, variant_id: vid, version: 1, transport: 'modbus', content: CONTENT, content_hash: 'f'.repeat(64), status: 'published', note: '按手册录入', created_at: ago(200), published_at: ago(199) })
  }
  const [a, p, r] = db.models.slice(-4).map((x) => x.id)
  add(a, 'need_fix', 5, { problems: ['点表 default v1：最近 24 小时的有效数据不够 95%，最好的一台「一号总表」：p_total 81.2%、energy_imp_kwh 80.9%'] })
  add(p, 'pending', 3, { lint_report: [{ profile_id: 0, variant: 'default', version: 1, items: [{ rule: 'manual_version', level: 'warn', where: 'manual', msg: '出处里看不出手册版本' }] }] }); add(r, 'rejected', 60, { reviewed_at: ago(40), review_comment: '手册写的是 V1.0，跟点表对不上，请换成新版手册再核一遍地址。' })
}

export function reviewApi(method, p, q, body, me) {
  let m
  const list = p === '/admin/model-submissions', create = p.match(/^\/admin\/models\/(\d+)\/submissions$/), copy = p.match(/^\/admin\/models\/(\d+)\/copy$/)
  if (!(list || create || copy || p.startsWith('/admin/model-submissions/'))) { if (mockFlag('newco.mockModelReview') && mockFlag('newco.mockAgentModels') && p.startsWith('/admin/models')) seed(); return null }
  if (me?.features?.model_review !== true) return err(404, '提交公共库未开启（MODEL_REVIEW）', 'feature_disabled')
  seed()
  const db = modelDb(), own = me.caps?.models?.scope === 'agent', model = (id) => db.models.find((x) => x.id === id), out = (s) => ({ ...s, model_no: model(s.model_id).model_no })
  if (list && method === 'GET') {
    const rows = subs.filter((s) => (!q.get('model_id') || s.model_id === +q.get('model_id')) && (!q.get('status') || s.status === q.get('status'))).reverse(), n = +(q.get('page_size') || 20), pg = +(q.get('page') || 1)
    return ok({ items: rows.slice((pg - 1) * n, pg * n).map(out), page: pg, page_size: n, total: rows.length })
  }
  const det = p.match(/^\/admin\/model-submissions\/(\d+)(?:\/(approve|reject))?$/)
  if (det) {   // 平台审核（P2-10b）
    const s = subs.find((x) => x.id === +det[1]), x = s && model(s.model_id), b = x && db.brands.find((y) => y.id === x.brand_id)
    if (own) return err(403, '只有平台能审核', 'forbidden')
    if (!s) return err(404, 'submission not found', 'not_found')
    if (!det[2]) {
      const bid = +(q.get('brand_id') || x.brand_id), vs = db.variants.filter((v) => v.model_id === x.id), no4 = x.model_no.slice(0, 4)
      return ok({ ...out(s), snapshot: { model: { ...x }, brand: { ...b }, specs: [], variants: vs, profiles: pub(x.id).map((y) => ({ id: y.id, variant_id: y.variant_id, version: y.version, content_hash: y.content_hash })) },
        changed: [], brand_private: !!b.owner_agent_id, profile_notes: pub(x.id).map((y) => ({ profile_id: y.id, variant: 'default', version: y.version, note: y.note })),
        similar: db.models.filter((y) => !y.owner_agent_id && y.id !== x.id && (y.model_no === x.model_no || (y.brand_id === bid && y.model_no.startsWith(no4)))).map((y) => ({ id: y.id, model_no: y.model_no, name: y.name, status: y.status, brand_id: y.brand_id, brand_name: db.brands.find((z) => z.id === y.brand_id).name, same_no: y.model_no === x.model_no })) })
    }
    if (s.status !== 'pending') return err(409, '这张提交单不是待审核状态', 'state_changed')
    if (det[2] === 'approve') {
      if (b.owner_agent_id && !body.brand) return err(422, '型号挂在服务商的私有品牌下，请选品牌转公共或并入已有的公共品牌')
      if (body.brand === 'publish') b.owner_agent_id = null
      if (body.brand === 'merge') x.brand_id = body.brand_id
      x.owner_agent_id = null
    }
    return ok(out(Object.assign(s, { status: det[2] === 'approve' ? 'approved' : 'rejected', reviewed_at: now(), review_comment: body.comment || '' })))
  }
  if (create && method === 'POST') {
    const x = model(+create[1])
    if (!own || x?.owner_agent_id !== 2) return err(403, '只有型号所属的服务商能提交')
    if (subs.some((s) => s.model_id === x.id && s.status === 'pending')) return err(409, '这个型号已经在待审核了', 'already_exists')
    if (x.status !== 'active' || !pub(x.id).length) return err(409, '型号启用、至少有一份已发布的点表后才能提交', 'conflict')
    return ok(out(add(x.id, 'pending')), 201)
  }
  if (copy && method === 'POST') {
    const x = model(+copy[1]), no = (body.model_no || x?.model_no || '').trim()
    if (!own || !x) return err(403, '没有权限使用这个型号')
    if (x.owner_agent_id) return err(409, '这已经是你自己的型号，不用复制', 'conflict')
    if (db.models.some((y) => y.owner_agent_id === 2 && y.brand_id === x.brand_id && y.model_no === no)) return err(409, `你在该品牌下已有这个型号：${no}`, 'already_exists')
    const id = ++db.seq.model
    db.models.push({ ...x, id, model_no: no, status: 'draft', verify: 'manual', note: `复制自公共型号 ${x.model_no}。${x.note || ''}`, owner_agent_id: 2 })
    for (const v of db.variants.filter((y) => y.model_id === x.id && y.status === 'active')) {
      const vid = ++db.seq.variant, src = pub(x.id).filter((y) => y.variant_id === v.id).sort((a, b) => b.version - a.version)[0]
      db.variants.push({ ...v, id: vid, model_id: id, source_template: null })
      if (src) db.profiles.push({ ...src, id: ++db.seq.profile, model_id: id, variant_id: vid, version: 1, status: 'draft', note: `复制自公共型号 ${x.model_no} ${v.code} v${src.version}`, created_at: now(), published_at: null })
    }
    return ok(modelsApi('GET', `/admin/models/${id}`, q, undefined, me).json.model, 201)
  }
  if ((m = p.match(/^\/admin\/model-submissions\/(\d+)\/withdraw$/)) && method === 'POST') {
    const s = subs.find((x) => x.id === +m[1])
    if (!own || !s) return err(403, '只能撤回自己的提交')
    if (s.status !== 'pending') return err(409, '这张提交单不是待审核状态', 'state_changed')
    s.status = 'withdrawn'; return ok(out(s))
  }
  return err(404, 'not found')
}
