// 组态孪生图 PR-6：管理平台孪生图页签的模拟（/api/admin/projects/{id}/twin*）。形状照 newco/api_admin_twin.py，后端才是最终裁决；状态存在内存里。
// 种子：21（惠山一号）= 平台已发布第 7 版 + 一份草稿（2 个提醒、1 个提示）；其余站 = 从没发布过（自动图）。
// localStorage['newco.mock.twinCase'] = 'error'：21 的草稿带 1 个错误（截图「问题清单有错误」「发布被拦」用）。
// 编辑器（E2）：'conflict' / 'conflict-pub' / 'conflict-drop' = 第一次存草稿时先模拟李工 4 分钟前存了草稿 / 刚发布 / 刚丢弃，于是这次存出 409（冲突弹窗的截图和端到端用）。
import { freeze2D } from '../twin/state.js'
const err = (status, detail, code) => ({ status, json: { detail, code } })
const ok = (json, status = 200) => ({ status, json })
const OVERLAY = 'newco.twin.overlay/1'
const ago = (h) => new Date(Date.now() - h * 3600e3).toISOString()
const db = new Map()
const caseOf = () => { try { return localStorage.getItem('newco.mock.twinCase') || '' } catch { return '' } }
const NOTES = ['从仓库文件导入（整份）', '移动 3 台', '试连车间支管', '回滚到第 2 版', '第 4 版管道接反，先退回', '加干罐、精密过滤', '加干罐、精密过滤和两个车间支管']

function seed(sid, ctx) {
  if (db.has(sid)) return db.get(sid)
  const s = { published: null, draft: null, rev: 0, by: null, at: null, versions: [] }
  if (sid === 21) {
    s.versions = NOTES.map((note, i) => ({ id: 300 + i, seq: i + 1, mode: i ? 'overlay' : 'full', note, created_at: ago(24 * (7 - i) + 3),
      created_by: i % 3 ? '周工' : '平台管理员', rollback_of_seq: i === 3 ? 2 : i === 4 ? 3 : null, content: { schema: OVERLAY, views: { '2d': { nodes: {} } } } }))
    s.published = 306
    // 草稿 = 固化过的默认图（编辑器第一次拖动后的样子），之后新录入的 4# 空压机不在里面 → 编辑器里落在「未摆放」
    const nodes = freeze2D(ctx.layout())
    Object.assign(s, { draft: { schema: OVERLAY, views: { '2d': { nodes } } }, draft_mode: 'overlay', rev: 4, by: '周工', at: ago(2) })
  }
  if (sid === 31) {   // 演示空压站（租户「刻度云演示」）：发布过两版、没有草稿——只读角色截图用
    s.versions = NOTES.slice(0, 2).map((note, i) => ({ id: 400 + i, seq: i + 1, mode: 'overlay', note, created_at: ago(30 - i * 20), created_by: '平台管理员', rollback_of_seq: null, content: { schema: OVERLAY } }))
    s.published = 401
  }
  db.set(sid, s); return s
}

// 预览的布局：看板模拟的空压站图（mockTwinLayout）加一台新录入的 4# 空压机。本站有这台设备，所以每一份（草稿 / 已发布 / 自动图）都画它；
// 没有手工坐标时前端自动排布，后端不会对它报「未摆放」（api_admin_twin._evaluate），这里也不报；草稿固化过整张图（见上面 sid 21）而没有 4# 时才报
// 编译后的布局像后端那样带模板和管道拓扑（F2 画管道要接口）：设备按类型给模板，管道按工艺连线补，
// 罐的进口依次 in1、in2…，其余接 out → in（总管 a / b、车间 a），介质都是压缩空气。管道 id p1、p2…（同 twin_auto）
const TPL = { compressor: 'compressor.screw', tank: 'tank.vertical', filter: 'filter.line', dryer: 'dryer.refrigerated', header: 'header.air', workshop: 'zone.workshop', controller: 'cabinet.control' }
const IN = { header: 'a', workshop: 'a' }, OUT = { header: 'b' }
export function withTopology(lay) {
  if (lay.topology?.pipes || lay.view2d?.bars) return lay
  for (const d of lay.devices) if (!d.template && TPL[d.type]) d.template = TPL[d.type]
  const type = Object.fromEntries(lay.devices.map((d) => [d.id, d.type])), n = {}
  lay.topology = { pipes: (lay.links || []).map(([a, b], i) => {
    const pin = type[b] === 'tank' ? `in${(n[b] = (n[b] || 0) + 1)}` : IN[type[b]] || 'in', pout = OUT[type[a]] || 'out'
    return { id: `p${i + 1}`, from: `${a}:${pout}`, to: `${b}:${pin}`, medium: 'air', a: [a, pout], b: [b, pin], kind: 'pipe' }
  }) }
  return lay
}
/** 自动底图原文（export?source=auto）里收窄过接口的资产：储气罐按空压机台数，总管只给 [a, b]（同 twin_auto） */
function autoAssets(lay) {
  return withTopology(lay).devices.filter((d) => d.view !== '3d').map((d) => ({ id: d.id, template: d.template, name: d.name,
    ...(d.type === 'tank' && { ports: [...lay.topology.pipes.filter((p) => p.b[0] === d.id && /^in\d/.test(p.b[1])).map((p) => p.b[1]), 'out'] }),
    ...(d.type === 'header' && { ports: ['a', 'b'] }) }))
}

// 手画图的站（newco.mock.twinBoard = chiller）：没发布过时图由仓库文件管，编辑器里要先「转成可编辑的图」（F5）
const drawn = (lay) => !!lay.view2d?.bars
const handDoc = (lay) => ({ schema: 'newco.twin.site/2', assets: lay.devices.map((d) => ({ id: d.id, template: d.template, device: d.device, name: d.name, tag: d.tag })), topology: { pipes: lay.topology.pipes.map(({ a, b, ...p }) => ({ ...p, from: a.join(':'), to: b.join(':') })) }, views: { '2d': lay.view2d } })

function evaluate(s, kind, base) {
  const lay = base(), issues = []
  if (!drawn(lay) && !lay.devices.some((d) => d.id === 'c4' || d.type === 'chiller')) {   // 看板模拟换成 4 台以上的站形时（newco.mock.twinBoard）已经有 4# 了
    lay.devices.splice(3, 0, { ...lay.devices[0], id: 'c4', name: '4# 空压机', tag: 'C-04', meter_tag: 'EM-04', points: { p_kw: { point: 'meter-c4:p_total', status: 'active' } } }); lay.links.push(['c4', 'v1'])
  }
  withTopology(lay)
  if (kind === 'draft' && !drawn(lay)) {
    // msg 和后端 twin_site 一样带位置前缀，界面上由 issueText 换成人话
    issues.push({ level: 'warn', code: 'unbound_point', msg: 'bindings.f2.dp：f2（F-02）：必绑测点 dp（压差）未绑', ref: 'f2', path: 'bindings.f2.dp' },
      { level: 'info', code: 'point_gone', msg: '绑定的测点「排气温度」已不在本站，这条绑定已自动摘除，其余照常显示。', path: 'bindings.c3.t_out' })
    // 草稿固化过整张图（有手工坐标）却没有 4#：后端报「新设备没摆到图上」（页签上出「去摆放」）
    const nodes = s.draft?.views?.['2d']?.nodes
    if (nodes && Object.keys(nodes).length && !('c4' in nodes)) issues.unshift({ level: 'warn', code: 'new_device', msg: '本站有这台设备，图上还没摆。', device: 'c4', name: '4# 空压机' })
    if (caseOf() === 'error') issues.unshift({ level: 'error', code: 'dangling_pipe', msg: '悬空管道 P-7：只有一端（起点是「冷干机 · 出口」，终点是空的）。接到设备接口上，或者删掉这根管。', ref: 'd1', path: 'topology.pipes[6]' })
  }
  if ((kind === 'published' || kind === 'version') && !drawn(lay)) issues.push({ level: 'info', code: 'point_gone', msg: '绑定的测点「排气温度」已不在本站，这条绑定已自动摘除，其余照常显示。', path: 'bindings.c3.t_out' })
  const counts = { error: 0, warn: 0, info: 0 }; issues.forEach((i) => counts[i.level]++)
  const total = lay.devices.filter((d) => d.type === 'compressor' || d.type === 'tank').length
  return { layout: lay, issues, counts, devices: { total, on_map: total, unplaced: 0, hidden: 0 } }
}

// 模板清单（同 config/twin/templates.yaml 的名字、中文名、类型、接口；后端 GET …/twin/library）
const P0 = { key: 'p', label: '压力', unit: 'MPa(G)', dp: 3, required: true }
const LIB_PTS = { 'compressor.screw': [{ key: 'p_kw', label: '有功功率', unit: 'kW', dp: 2, required: true }, { key: 'energy', label: '有功总电能', unit: 'kWh', dp: 2, required: false }],
  'tank.vertical': [P0], 'header.air': [P0], 'manifold.block': [P0], 'filter.line': [{ key: 'dp', label: '压差', unit: 'kPa', dp: 1, required: true }], 'zone.workshop': [{ key: 'flow', label: '用气流量', unit: 'm³/h', dp: 1, required: false }] }
const LIB_MODEL = { 'header.water': { type: 'waterHeader', params: { length: 3000, diameter: 600, legHeight: 700, dn: 200 } }, 'zone.ahu': { type: 'airHandler', params: { length: 3400, width: 1800, height: 2000, dn: 200 } } }   // 3D 预览里要画出来的图元
const LIB_TPL = [['compressor.screw', '螺杆空压机', 'compressor', ['out']], ['tank.vertical', '立式储气罐', 'tank', ['in1', 'in2', 'in3', 'out']],
  ['dryer.refrigerated', '冷冻式干燥机', 'dryer', ['in', 'out']], ['filter.line', '管道过滤器', 'filter', ['in', 'out']], ['header.air', '压缩空气总管', 'header', ['a', 'b', 'b2', 'b3', 'b4']],
  ['manifold.block', '分气块', 'header', ['in', 'out1', 'out2', 'out3', 'out4']], ['zone.workshop', '用气车间（示意）', 'workshop', ['a']], ['valve.vent', '放气球阀', 'vent', ['a', 'b']],
  ['header.water', '分 / 集水器（母管）', 'water_header', ['in1', 'in2', 'in3', 'in4', 'out1', 'out2', 'out3', 'out4', 'bp']], ['zone.ahu', '空调末端 / 用冷区域（示意）', 'zone', ['in', 'out']],
  ['cabinet.control', '联控柜 / 电控柜', 'controller', []], ['shelf.pegboard', '洞洞板货架', 'part', []]]
  .map(([name, label, type, ports]) => ({ name, label, type, ports, points: LIB_PTS[name] || [], extra_points: false, band: type === 'tank', ...(LIB_MODEL[name] && { model: LIB_MODEL[name] }) }))
// 本站测点（F4b 绑点位下拉）：模拟空压站的电表、采集模块、车间流量计、冷干机。值照看板模拟
const PT = (device, device_name, key, name, unit, value, measures = null, o = {}) => ({ ref: `${device}:${key}`, device, device_name, key, name, unit, status: 'active', measures, value, quality: value == null ? null : 'GOOD', age_s: value == null ? null : 0.8, ...o })
const libPoints = () => [...[1, 2, 3, 4].flatMap((i) => [PT(`meter-c${i}`, `${i}# 空压机电表`, 'energy_imp_kwh', '正向有功总电能', 'kWh', 18200 + i * 310, `c${i}`), PT(`meter-c${i}`, `${i}# 空压机电表`, 'p_total', '总有功功率', 'kW', [36.2, 11.8, 0, 35.1][i - 1], `c${i}`)]),
  PT('ai8-01', '采集模块 AI-01', 'dp_f1', '前置压差', 'kPa', 8), PT('ai8-01', '采集模块 AI-01', 'dp_f2', '精滤压差', 'kPa', 6.2, 'f2'), PT('ai8-01', '采集模块 AI-01', 'p_outlet', '总管压力', 'MPa(G)', 0.614),
  PT('ai8-01', '采集模块 AI-01', 'p_tank', '储气罐压力', 'MPa(G)', 0.634), PT('ai8-01', '采集模块 AI-01', 'p_tank2', '干罐压力', 'MPa(G)', null, null, { status: 'pending' }),
  PT('d1', '冷干机', 'dp', '进出口压差', 'kPa', 12), PT('fm-01', '车间流量计', 'flow_m3h', '瞬时流量', 'm³/h', 1260.4), PT('fm-01', '车间流量计', 'temp_c', '气温', '℃', 28.5, null, { age_s: 190 })]
const vout = (s, v) => { const { content, ...x } = v; return { ...x, current: v.id === s.published } }
const draftMeta = (s) => s.draft && { mode: s.draft_mode, by: s.by, at: s.at, base_seq: s.versions.find((v) => v.id === s.published)?.seq ?? null, changes: 3, summary: '移动 3 台' }
const source = (s, lay) => (s.published ? 'db' : drawn(lay) ? 'repo' : 'auto')
// 只读角色看问题清单：同后端 _for_reader——不含外部信息的码原样（去掉 ref），其余只给级别、码和一句通用说明
const SAFE = ['device_gone', 'point_gone', 'pipe_dropped', 'overlay_orphan', 'overlay_bad', 'new_device']
const READER_MSG = { error: '这一份有错误，画不出来或不能发布（详情只给能编辑的人看）', warn: '有一处不完整（详情只给能编辑的人看）', info: '系统已自动处理一处（详情只给能编辑的人看）' }
const forReader = (issues) => issues.map(({ ref, ...i }) => (SAFE.includes(i.code) ? i : { level: i.level, code: i.code, msg: READER_MSG[i.level] }))

/** ctx: { stationOf(id) → {id, code, agent_id, tenant} | undefined（mock.js 的 projDb：租户在 tenant 字段）, layout() → 看板布局, live() → 实时 } */
export function twinApi(method, p, q, body, me, ctx) {
  let m
  if (method === 'GET' && (m = p.match(/^\/stations\/(\d+)\/twin\/live$/))) return ok(ctx.live())
  if (!(m = p.match(/^\/admin\/projects\/(\d+)\/twin(?:\/(\w+))?$/))) return null
  const cap = me?.caps?.twin_layout, st = ctx.stationOf(+m[1]), act = m[2] || ''
  if (!cap || cap.access === 'none') return err(403, 'forbidden', 'forbidden')
  if (!st) return err(404, '项目不存在', 'not_found')
  const mine = new Set((me?.scopes || []).map((x) => x.agent?.id).filter(Boolean))
  const canEdit = cap.access === 'rw' && (cap.scope === 'platform' || mine.has(st.agent_id))
  // 写、草稿原文、导出草稿 / 版本原文只给能编辑的人；只读角色只能导出自动底图（同后端 twin_export）
  const rawExport = act === 'export' && (q.get('seq') || (q.get('source') || 'published') !== 'auto')
  if ((method !== 'GET' || act === 'draft' || act === 'library' || rawExport) && !canEdit) return err(403, 'forbidden', 'forbidden')
  const s = seed(st.id, ctx), pub = s.versions.find((v) => v.id === s.published), now = new Date().toISOString()
  const conflict = (rev) => rev !== s.rev && err(409, { message: '别人刚改过这张图的草稿，两份不能自动合并', draft_rev: s.rev, by: '李工', at: s.at || now }, 'draft_conflict')
  const newVersion = (mode, content, note, rb) => { const v = { id: Math.max(0, ...s.versions.map((x) => x.id)) + 1, seq: s.versions.length + 1, mode, note, created_at: now, created_by: me?.display_name || '我', rollback_of_seq: rb, content }; s.versions.push(v); s.published = v.id; return v }
  if (method === 'GET' && act === '') {
    const ev = evaluate(s, s.draft ? 'draft' : 'published', ctx.layout)
    return ok({ station_id: st.id, station_code: st.code, twin_auto: true, source: source(s, ctx.layout()), fallback: null, published: pub ? vout(s, pub) : null,
      draft_rev: s.rev, draft: draftMeta(s), issues: { of: s.draft ? 'draft' : 'current', ...ev.counts }, devices: evaluate(s, 'published', ctx.layout).devices, can_edit: canEdit })
  }
  if (method === 'GET' && act === 'preview') {
    const seq = +q.get('seq') || null, src = q.get('source') || 'current'
    if (seq && !s.versions.some((v) => v.seq === seq)) return err(404, '版本不存在', 'not_found')
    if (!seq && src === 'draft' && !s.draft) return err(404, '没有草稿', 'not_found')
    if (!seq && src === 'published' && !pub) return err(404, '还没有发布过（或已撤回）', 'not_found')
    const kind = seq ? 'version' : src === 'current' ? (pub ? 'published' : 'auto') : src
    const ev = evaluate(s, kind, ctx.layout)
    return ok({ source: seq ? 'version' : src, seq, used: kind === 'auto' ? 'auto' : 'pick', fallback: null, ...ev, issues: canEdit ? ev.issues : forReader(ev.issues) })
  }
  if (method === 'GET' && act === 'versions') {
    const size = +q.get('page_size') || 20, page = +q.get('page') || 1, all = [...s.versions].reverse()
    return ok({ items: all.slice((page - 1) * size, page * size).map((v) => vout(s, v)), page, page_size: size, total: all.length })
  }
  if (method === 'GET' && act === 'export') {
    const seq = +q.get('seq') || null, src = q.get('source') || 'published'
    const c = seq ? s.versions.find((v) => v.seq === seq)?.content : src === 'draft' ? s.draft : src === 'published' ? pub?.content : { schema: 'newco.twin.site/2', station: st.code, assets: autoAssets(evaluate(s, 'auto', ctx.layout).layout) }
    return c ? ok(c) : err(404, '没有这一份', 'not_found')
  }
  if (method === 'GET' && act === 'library') return ok({ templates: LIB_TPL, points: libPoints() })
  if (method === 'GET' && act === 'draft') {   // 编辑器打开 / 「载入对方的」：没草稿 content 为 null，draft_rev 照给
    return ok({ draft_rev: s.rev, mode: s.draft ? s.draft_mode : null, content: s.draft, by: s.by, at: s.at, base_seq: s.draft ? pub?.seq ?? null : null })
  }
  if (method === 'PUT' && act === 'draft') {   // 存草稿：同后端 twin_draft_save，先查大小和格式，再比 draft_rev
    const c = body?.content
    if (new TextEncoder().encode(JSON.stringify(c)).length > 512 * 1024) return err(413, '内容超过上限 512 KB', 'too_large')
    const got = c?.schema === OVERLAY ? 'overlay' : Array.isArray(c?.assets) || Array.isArray(c?.devices) ? 'full' : null
    const bad = !got || got !== body.mode ? [{ level: 'error', code: got ? 'mode_mismatch' : 'unknown_format', msg: got ? `内容是 ${got} 格式，和 mode = ${body.mode} 对不上` : '认不出格式', path: 'schema' }] : []
    // 同后端 _shape：内容里带的 station / tenant 不是本项目 → 422（E1 Codex 第 1 轮建议 2）
    for (const [k, want] of [['station', st.code], ['tenant', st.tenant_id ?? st.tenant]]) if (c?.[k] != null && want !== undefined && c[k] !== want) bad.push({ level: 'error', code: 'other_station', msg: `文件里的 ${k} 不是本项目（拷错文件了？）`, path: k })
    if (bad.length) return err(422, bad, 'twin_invalid')
    const k = caseOf(); if (k.startsWith('conflict') && !s.raced) {   // 模拟别人抢先一步（每个站只一次）
      s.raced = true; s.rev++; s.at = new Date(Date.now() - 4 * 60e3).toISOString()
      if (k === 'conflict-pub' && s.draft) { newVersion(s.draft_mode, s.draft, '李工发布', null); s.draft = null } else if (k === 'conflict-drop') s.draft = null
      else Object.assign(s, { draft: { schema: OVERLAY }, draft_mode: 'overlay', by: '李工' })
    }
    const cf = conflict(body.draft_rev); if (cf) return cf
    Object.assign(s, { draft: c, draft_mode: got, rev: s.rev + 1, by: me?.display_name || '我', at: now })
    return ok({ draft_rev: s.rev, at: now })
  }
  if (method === 'DELETE' && act === 'draft') {
    const c = conflict(+q.get('draft_rev')); if (c) return c
    Object.assign(s, { draft: null, draft_mode: null, rev: s.rev + 1 }); return ok({ ok: true, draft_rev: s.rev })
  }
  if (method === 'POST' && act === 'convert') {
    const cf = conflict(body.draft_rev); if (cf) return cf
    const lay = ctx.layout(); if (!drawn(lay) || s.published) return err(409, '这个站没有手画图，或者已经能在编辑器里改', 'nothing_to_convert')
    const pipes = lay.topology.pipes.map(({ a, b, pa, pb, ...x }) => x)
    Object.assign(s, { draft: { schema: OVERLAY, base: handDoc(lay), topology: { pipes_mode: 'manual', pipes }, views: { '2d': { pipes: lay.view2d.pipes } } }, draft_mode: 'overlay', rev: s.rev + 1, by: me?.display_name || '我', at: now })
    return ok({ saved: true, mode: 'overlay', draft_rev: s.rev, issues: [], counts: { error: 0, warn: 0, info: 0 } })
  }
  if (method === 'POST' && act === 'import') {
    const c = body.content, bad = []
    if (JSON.stringify(c).length > 512 * 1024) return err(413, '内容超过上限 512 KB', 'too_large')
    const mode = c?.schema === OVERLAY ? 'overlay' : Array.isArray(c?.assets) || Array.isArray(c?.devices) ? 'full' : null
    if (!mode) bad.push({ level: 'error', code: 'unknown_format', msg: `认不出格式：要么是改动层（schema = ${OVERLAY}），要么是 schema 2 文档（assets），要么是旧格式（devices）`, path: 'schema' })
    if (c?.station && c.station !== st.code) bad.push({ level: 'error', code: 'other_station', msg: '文件里的 station 不是本项目（拷错文件了？）', path: 'station' })
    ;(c?.assets || []).forEach((a, i) => { if (a?.device && !/^(c|v|f|d)\d$/.test(a.device)) bad.push({ level: 'error', code: 'device_gone', msg: `assets[${i}]：引用了不在本站的设备，不能发布`, path: `assets[${i}]` }) })
    if (bad.length) return err(422, bad, 'twin_invalid')
    const issues = (c.assets || []).length ? [] : [{ level: 'warn', code: 'new_device', msg: '本站有这台设备，图上没有（整份文档不会自动加新设备）', device: 'c1', name: '1# 空压机' }]
    const counts = { error: 0, warn: issues.length, info: 0 }
    if (body.check_only) return ok({ saved: false, mode, draft_rev: s.rev, issues, counts })
    const cf = conflict(body.draft_rev); if (cf) return cf
    Object.assign(s, { draft: c, draft_mode: mode, rev: s.rev + 1, by: me?.display_name || '我', at: now })
    return ok({ saved: true, mode, draft_rev: s.rev, issues, counts })
  }
  if (method === 'POST' && act === 'publish') {
    if (!s.draft) return err(409, '没有草稿可发布', 'state_changed')
    const cf = conflict(body.draft_rev); if (cf) return cf
    const ev = evaluate(s, 'draft', ctx.layout)
    if (ev.counts.error) return err(422, ev.issues, 'twin_invalid')
    const v = newVersion(s.draft_mode, s.draft, body.note || '移动 3 台', null)
    Object.assign(s, { draft: null, draft_mode: null, rev: s.rev + 1 })
    return ok({ ...vout(s, v), summary: '移动 3 台', draft_rev: s.rev, issues: ev.issues }, 201)
  }
  if (method === 'POST' && (act === 'rollback' || act === 'withdraw')) {
    if (body.confirm !== st.code) return err(400, 'confirm 要填项目的站码', 'confirm_required')
    if (act === 'withdraw') { if (!s.published) return err(409, '没有已发布的版本', 'state_changed'); s.published = null; return ok({ ok: true, source: 'auto' }) }
    const src = s.versions.find((v) => v.seq === body.seq)
    if (!src) return err(404, '版本不存在', 'not_found')
    if (src.id === s.published) return err(409, `第 ${body.seq} 版就是当前显示的版本`, 'state_changed')
    const v = newVersion(src.mode, src.content, body.note || `回滚到第 ${body.seq} 版`, src.seq)
    return ok({ ...vout(s, v), summary: v.note, draft_rev: s.rev, issues: [] }, 201)
  }
  return err(404, 'Not Found', 'not_found')
}
