// 二期第 8 段：项目设备配置的纯函数（页签可见性、两版差异、覆盖整理），组件和模拟共用；规则照 newco/siteconf.py。
export const DEVICE_RESERVED = ['id', 'bus', 'template', 'byte_order', 'driver', 'channel_start']
export const BUS_RESERVED = ['id', 'driver']
export const TRANSPORT_BUS = { modbus: ['modbus_tcp', 'modbus_rtu'], lorawan: ['lorawan_ug65'], miot: ['miot_plug'] }
export const POINT_OV_KEYS = ['scale', 'range', 'interval_s', 'disabled']
export const DRIVER = { modbus_rtu: 'Modbus RTU', modbus_tcp: 'Modbus TCP', lorawan_ug65: 'LoRaWAN（UG65）', miot_plug: '米家插座' }

/** 「设备配置」页签只给平台 / 服务商侧（客户侧这组接口 403，看不到连接参数和配置内容）；PROJECT_DEVICE_CONFIG 关时（me.features）隐藏 */
export const canSeeDevcfg = (me) => ['platform', 'agent'].includes(me?.caps?.devices?.scope) && (me?.caps?.devices?.access || 'none') !== 'none'
  && me?.features?.project_device_config !== false
export const canEditDevcfg = (me) => canSeeDevcfg(me) && me.caps.devices.access === 'rw'

/** 配置包压平成 路径 → 值；数组里有 id 的按 id 定位（设备、总线换顺序不算变化） */
export function flatten(o, pre = '', out = {}) {
  if (Array.isArray(o)) {
    const byId = o.length && o.every((x) => x && typeof x === 'object' && !Array.isArray(x) && ('id' in x || 'key' in x))
    if (!byId) { out[pre] = JSON.stringify(o); return out }
    for (const x of o) flatten(x, `${pre}[${x.id ?? x.key}]`, out)
    return out
  }
  if (o && typeof o === 'object') { for (const [k, v] of Object.entries(o)) flatten(v, pre ? `${pre}.${k}` : k, out); if (!Object.keys(o).length && pre) out[pre] = '{}'; return out }
  out[pre] = JSON.stringify(o)
  return out
}

/** 设备引用的点表就地展开（照 newco/siteconf.py build_pack 的包形状）：templates[key] 是套过覆盖的点表 → devices[位号].template，
 *  profiles[key] 是溯源（profile_id / model_id / version）→ devices[位号].profile。两个表都按设备上的 key 对齐；
 *  有覆盖时后端把 key 分叉成 `key@位号`，不展开会整张点表 + 溯源都显示成删 + 增 */
export function inlineTemplates(c) {
  if (!c || typeof c !== 'object' || !Array.isArray(c.devices) || !(c.templates || c.profiles)) return c
  const { templates = {}, profiles = {}, ...rest } = c
  const used = new Set(c.devices.map((d) => d?.template).filter((k) => typeof k === 'string'))
  const left = (t) => Object.fromEntries(Object.entries(t || {}).filter(([k]) => !used.has(k)))   // 没设备引用的键原样留着，不吞掉
  const out = { ...rest, devices: c.devices.map((d) => {
    const k = d?.template
    if (typeof k !== 'string') return d
    return { ...d, ...(templates[k] ? { template: templates[k] } : {}), ...(profiles[k] ? { profile: profiles[k] } : {}) }
  }) }
  const lt = left(c.templates), lp = left(c.profiles)
  if (Object.keys(lt).length) out.templates = lt
  if (Object.keys(lp).length) out.profiles = lp
  return out
}

/** 两版差异：[{path, kind: added|removed|changed, from, to}]，按路径排序；点表行按 key 对齐，只出改了的字段 */
export function diffConfigs(a, b) {
  const x = flatten(inlineTemplates(a) || {}), y = flatten(inlineTemplates(b) || {}), rows = []
  for (const k of new Set([...Object.keys(x), ...Object.keys(y)])) {
    if (!(k in x)) rows.push({ path: k, kind: 'added', from: null, to: y[k] })
    else if (!(k in y)) rows.push({ path: k, kind: 'removed', from: x[k], to: null })
    else if (x[k] !== y[k]) rows.push({ path: k, kind: 'changed', from: x[k], to: y[k] })
  }
  return rows.sort((p, q) => p.path.localeCompare(q.path))
}

/** 编辑表单 → overrides：空值、和点表一致的项都去掉（覆盖只存差异）；表单没管到的原覆盖（如 range、其它 params、点表外的点）原样保留 */
export function buildOverrides({ ct_ratio, byte_order, points }, profilePoints = [], orig = {}, { ct = true } = {}) {
  const ov = JSON.parse(JSON.stringify(orig || {})), base = Object.fromEntries(profilePoints.map((p) => [p.key, p]))
  const params = { ...(ov.params || {}) }
  if (ct) { delete params.ct_ratio; if (ct_ratio !== '' && ct_ratio != null) params.ct_ratio = +ct_ratio }
  if (Object.keys(params).length) ov.params = params; else delete ov.params
  if (byte_order) ov.byte_order = byte_order; else delete ov.byte_order
  const pts = { ...(ov.points || {}) }
  for (const [k, v] of Object.entries(points || {})) {
    const o = { ...(pts[k] || {}) }
    delete o.scale; delete o.interval_s; delete o.disabled
    if (v.scale !== '' && v.scale != null && +v.scale !== (base[k]?.scale ?? 1)) o.scale = +v.scale
    if (v.interval_s !== '' && v.interval_s != null) o.interval_s = +v.interval_s
    if (v.disabled) o.disabled = true
    if (Object.keys(o).length) pts[k] = o; else delete pts[k]
  }
  if (Object.keys(pts).length) ov.points = pts; else delete ov.points
  return ov
}

/** 点表里这个测点多久读一次（秒）：所在轮询块的周期（没写 = 1），没有轮询块的轮询型用点表的 interval_s；推送型（LoRa）是点表写的上报周期（没写 → null）。
 *  网关自己的拍长不在这里算（后端 siteconf.point_intervals 会算），所以只当「点表写的读取周期」显示 */
export function readEvery(content, p) {
  if (!content) return null
  if (content.transport === 'lorawan') return content.report_interval_s || null
  const polls = content.polls || [], n = ['uint16', 'int16'].includes(p.type) ? 1 : 2, a = Number(p.addr)
  if (!polls.length) return content.interval_s || 1
  const hit = polls.filter((x) => a >= Number(x.start) && a + n <= Number(x.start) + Number(x.count))   // 落在几块里：几块都会读，按最快的
  return hit.length ? Math.min(...hit.map((x) => x.interval_s || 1)) : null
}
/** 断数判断周期填得比读取周期小：后端按读取周期算，提示一句 */
export const tooFast = (content, p, v) => { const r = readEvery(content, p); return v !== '' && v != null && r != null && +v < r }

/** 只认最新一次请求：wrap(fn) 返回的函数在被更新的调用超过后，旧调用的结果 resolve 成 STALE（调用方丢弃） */
export const STALE = Symbol('stale')
export function latestOnly(fn) {
  let seq = 0
  return async (...a) => { const my = ++seq; const r = await fn(...a); return my === seq ? r : STALE }
}

/** 只有 Modbus 总线要从站地址 unit_id */
export const isModbus = (driver) => TRANSPORT_BUS.modbus.includes(driver)

/** 各总线驱动的设备地址字段（照 newco/siteconf.py DRIVER_CONN / ADDR_KEY / check_conn）：required 的缺了后端 422 */
const UNIT = { key: 'unit_id', label: '从站地址 unit_id', placeholder: '1–247', type: 'number', required: true }
export const CONN_FIELDS = {
  modbus_rtu: [UNIT], modbus_tcp: [UNIT],
  lorawan_ug65: [{ key: 'dev_eui', label: 'DevEUI', placeholder: '16 位十六进制，如 24e124128c147502', required: true }],
  miot_plug: [{ key: 'host', label: '插座 IP / 主机名', placeholder: '如 192.168.10.31', required: true },
    { key: 'port', label: '端口', placeholder: '选填', type: 'number' },
    { key: 'token_env', label: 'token 环境变量名', placeholder: '选填，默认 PLUG_TOKEN' }],
}
/** 一个 UC100 接几块电表（开关 UC100_SPLIT，newco/cfgcheck.py uc100_split）：点表带 params.uc100_split，几块表填同一个 DevEUI，各占 10 个通道 */
export const uc100On = (me) => me?.features?.uc100_split === true
export const isSplit = (content) => content?.params?.uc100_split === true
const SLOT = { key: 'channel_start', label: '第几块表', type: 'number', slot: true, required: true }
export function uc100Slots(cur) {
  const out = [1, 11, 21].map((v, i) => ({ value: v, label: `第 ${i + 1} 块（通道 ${v}–${v + 9}）` }))
  return cur === '' || cur == null || out.some((o) => o.value === +cur) ? out : [...out, { value: +cur, label: `通道 ${+cur}–${+cur + 9}` }]
}
/** split = 这台用的是分表点表：多一项「第几块表」 */
export const connFields = (driver, split = false) => (split && driver === 'lorawan_ug65' ? [...CONN_FIELDS[driver], SLOT] : CONN_FIELDS[driver] || [])
const blank = (v) => v === '' || v == null || (typeof v === 'string' && !v.trim())
/** 单个地址字段的问题（空串 = 没问题）；必填的空值也算问题 */
export function connError(f, v) {
  if (blank(v)) return f.required ? `${f.label}必填` : ''
  const s = String(v).trim()
  if (f.key === 'unit_id') return /^\d+$/.test(s) && +s >= 1 && +s <= 247 ? '' : '从站地址要是 1–247 的整数'
  if (f.slot) return /^\d+$/.test(s) && +s >= 1 && +s <= 23 ? '' : '通道起点要是 1–23 的整数'
  if (f.key === 'dev_eui') return /^[0-9a-fA-F]{16}$/.test(s) ? '' : 'DevEUI 要是 16 位十六进制'
  if (f.key === 'host') return s.length <= 253 ? '' : '主机名太长'
  if (f.key === 'port') return /^\d+$/.test(s) && +s >= 1 && +s <= 65535 ? '' : '端口要是 1–65535'
  return ''
}
/** 表单值 → {字段: 问题}，只列有问题的 */
export const connErrors = (driver, vals = {}, split = false) => Object.fromEntries(connFields(driver, split).map((f) => [f.key, connError(f, vals[f.key])]).filter(([, e]) => e))
/** 表单值 → conn：数字字段转数，空的选填字段不带；原 conn 里本驱动不认的键丢掉（后端多了也 422） */
export function buildConn(driver, vals = {}, split = false) {
  const out = {}
  for (const f of connFields(driver, split)) { const v = vals[f.key]; if (blank(v)) continue; out[f.key] = f.type === 'number' ? +v : String(v).trim() }
  return out
}

/** CT 变比暂不参与采集换算（解码只乘 scale；点表还没有「受 CT 影响」的声明，留到采集 / 点表 schema 段）。
 *  所以本段不让新设 CT：只有已经覆盖过 ct_ratio 的设备显示只读值，允许清除，保存时原样保留。 */
export const CT_NOTE = '暂未参与采集换算'
export const hasCt = (dev) => dev?.overrides?.params?.ct_ratio != null

export const ovCount = (ov) => Object.keys(ov?.points || {}).length + Object.keys(ov?.params || {}).length + (ov?.byte_order ? 1 : 0)

/** 提示里的设备称呼：有名称用「名称（位号）」，没有名称只给位号（12-04 强哥：提示别只显示编号） */
export const devText = (d) => (d?.name && d.name !== d.code ? `${d.name}（${d.code}）` : d?.code || '')

// ---- 移出 / 移回（P1-01）----
// 报错翻译不走 api.js 的 errText：它按关键词翻（409 + detail 里有 code → 「服务商编码已存在」），会误伤这里的 detail。
// 后端的 detail 写明了是哪台设备、哪几处，原样带上，前后再补一句该怎么办。
const said = (e) => (typeof e?.detail === 'string' && e.detail) || ''
const RETRY = '和别人同时进行的操作撞上了，这次没有生效，直接再点一次即可。'
const offline = (e) => (!e?.status ? '请求没有发出去（网络不通或服务没响应），这次没有生效，请重试。' : '')

// state_changed 不只是「别人先做了」：数据库的状态约束拦下来的也是这个码，detail 是约束的原话。不是预期的那一句就原样带出，不替它编原因
const changed = (d) => `这次没有生效，设备现在的状态和页面上的可能不一样，列表已刷新。服务器的说明：${d}`
// asset_unavailable 的 detail 里有「带 asset_id」这样的接口说法，界面上换成「换一台硬件」；leave = 这次不该选硬件
function assetSaid(d) {
  if (/客户自有/.test(d)) return { said: '这是客户自有设备，移回时会自动新建台账记录，不用选硬件', leave: true }
  if (/没有型号/.test(d)) return { said: '这台设备没有型号，移回时没法给它新建台账记录，选硬件也不行，请联系平台处理', stuck: true }
  // 型号已停用（P1-09）：客户自有设备换不了硬件，只能请平台重新启用型号；平台硬件还可以换一台同型号的
  if (/型号已停用/.test(d) && !/asset_id/.test(d)) return { said: d.replace(/[。.]$/, ''), stuck: true }
  const m = /原硬件 (\S+) 仍可用/.exec(d)
  if (m) return { said: `原硬件 ${m[1]} 仍可用，移回时不能换硬件（要换，移回后走「原位更换」）`, leave: true }
  const t = d.replace(/[；;，,]\s*可?带 asset_id.*$/, '')
  return { said: /asset_id/.test(t) ? '' : t }
}

/** 移出的报错 → { text, refresh }；refresh = 列表里这一行已经过时，要重新拉 */
export function removeError(e) {
  const d = said(e), c = e?.code, s = e?.status
  if (c === 'scene_referenced') return { text: `${d || '这台设备被本站场景配置引用，不能移出'}。场景公式和场景告警按位号取数，被引用的设备移出后会一直用旧数或缺数，所以要先改场景配置。` }
  if (c === 'state_changed') return { text: !d || /已移出项目/.test(d) ? '这台设备已经被移出了（可能别人刚操作过），列表已刷新。' : changed(d), refresh: true }
  if (c === 'conflict') return { text: RETRY }
  if (c === 'confirm_required') return { text: /原因/.test(d) ? '这是客户自有设备，移出后台账直接报废，要填原因。' : '输入的位号和这台设备不一致。', needReason: /原因/.test(d) }
  if (c === 'yaml_managed') return { text: d || '这台设备由 YAML 管理，只读。' }
  if (s === 404) return { text: '设备不存在，或已不在你的可见范围，列表已刷新。', refresh: true }
  if (s === 403) return { text: '没有权限移出这台设备。' }
  return { text: offline(e) || d || '移出失败，请重试。' }
}

/** 移回的报错 → { text, refresh, pickAsset, addr }；pickAsset = 露出「换一台硬件」，addr = 问题出在地址上；withAsset = 这次请求带了 asset_id */
export function restoreError(e, withAsset = false) {
  const d = said(e), c = e?.code, s = e?.status
  if (c === 'asset_unavailable') { const a = assetSaid(d)
    if (a.stuck) return { text: `${a.said}。` }
    return { text: `${a.said || '原硬件已不可用'}。${a.leave ? '「换一台硬件」不要选，直接点「移回」。' : '要换硬件就在「换一台硬件」里选一台再点「移回」；不换就不选。'}`, pickAsset: true } }
  if (c === 'meter_conflict') return { text: d || '已有在用的电表，不能再移回这一块。' }
  if (c === 'multi_total_confirm') return { text: `${d || '本项目已有总表，多路进线请确认后再设'}。${e.multiTotalCancelled ? '没有确认，这次没有移回。' : ''}` }
  if (c === 'state_changed') return { text: !d || /已在项目里/.test(d) ? '这台设备已经在项目里了（可能别人刚移回），列表已刷新。' : changed(d), refresh: true }
  if (c === 'conflict') return { text: RETRY }
  if (c === 'already_exists') return { text: `换上的硬件在台账里还绑着别的设备，换一台再试。${d ? `（${d}）` : ''}`, pickAsset: true }
  if (c === 'yaml_managed') return { text: d || '这台设备或它的网关由 YAML 管理，只读。' }
  if (c === 'override_not_allowed') return { text: `${d}。这台设备留着的点表覆盖已不符合点表，已移出的设备不能改配置，请联系平台处理。` }
  if (c === 'config_invalid') return /占用/.test(d) ? { text: `${d}。换一个地址再试。`, addr: true } : { text: d || '总线或地址不对。' }
  // 带了 asset_id 的 404 多半是所选硬件不在范围里（设备库里没有这台设备），设备本身还能移回：让人换一台，不锁对话框
  if (s === 404) return withAsset ? { text: '所选硬件不存在，或已不在你的可见范围。换一台再试；如果仍然不行，关掉对话框刷新列表。', pickAsset: true }
    : { text: '设备不存在，或已不在你的可见范围，列表已刷新。', refresh: true }
  if (s === 403) return { text: '没有权限移回这台设备。' }
  return { text: offline(e) || d || '移回失败，请重试。' }
}

/** 移回成功后的提示（按响应的 config_pending / draft / latest）→ { submit, lines, errors }
 *  submit = 现在就能去「提交版本」；errors = 草稿的问题清单（要先解决才能提交） */
export function restoreOutcome(r) {
  if (r?.config_pending == null) return { submit: false, lines: ['这台设备没接网关，不用提交版本。'], errors: [] }
  if (r.config_pending === false) return { submit: false, errors: [],
    lines: [`草稿和最新已提交的${r.latest?.seq ? `第 ${r.latest.seq} 版` : '版本'}一致，不用再提交版本。这一版如果还没下发到网关，仍要下发。`] }
  const lines = ['还要「提交版本」并下发，网关才会重新采集这台设备；在此之前会一直报「测点无数据」。']
  if (r.draft && r.draft.ok === false) return { submit: false, errors: r.draft.errors || [], lines: [...lines, `草稿现在有 ${(r.draft.errors || []).length} 个问题，要先解决才能提交：`] }
  if (!r.draft) lines.push('这次没读到草稿的校验结果，以页面上方的草稿状态为准。')
  else if (!r.latest) lines.push('这个网关还没有提交过版本。')
  return { submit: !!r.draft, lines, errors: [] }
}

/** 移出成功后的提示：cfg = 移出后重新读到的网关配置（没读到传 null）→ { submit, lines, errors }，字段同 restoreOutcome */
export function removeOutcome(cfg) {
  const need = '还要「提交版本」并下发，网关才会停止采集这台设备。'
  if (!cfg?.draft) return { submit: true, errors: [], lines: ['这次没读到草稿的状态，不知道要不要提交版本。页面加载出来后看上方的草稿状态：有未提交的变更，就' + need] }
  if (!cfg.draft.ok) return { submit: false, errors: cfg.draft.errors || [], lines: [need, `草稿现在有 ${(cfg.draft.errors || []).length} 个问题，要先解决才能提交：`] }
  // 草稿和最新版本一样 = 这台设备还没进过已提交的版本（刚配入就移出），网关本来就没在采它
  if (cfg.draft.cfg_version === cfg.latest?.cfg_version) return { submit: false, errors: [], lines: ['草稿和最新已提交的版本一致，不用再提交版本。这一版如果还没下发到网关，仍要下发。'] }
  return { submit: true, errors: [], lines: [need] }
}

/** 已移出的设备总线清空了，只剩地址参数：列表里显示成「原地址 #4」 */
export const addrText = (conn) => (conn?.unit_id != null ? `#${conn.unit_id}` : conn?.channel_start != null ? `${conn.dev_eui} 通道 ${conn.channel_start}–${conn.channel_start + 9}` : Object.values(conn || {}).join(' '))

/** 对话框在手机上的可点区域：右上角关闭按钮放大到 40px（共用的 DialogContent 里是 16px 图标，这里只改这两个对话框） */
export const DIALOG_TOUCH = 'max-md:[&>[data-slot=dialog-close]]:top-2 max-md:[&>[data-slot=dialog-close]]:right-2 max-md:[&>[data-slot=dialog-close]]:grid max-md:[&>[data-slot=dialog-close]]:size-10 max-md:[&>[data-slot=dialog-close]]:place-items-center'

// ---- 资产编码列（P1-10）----
/** 项目设备一行的硬件：在用 → 现在绑着的台账；已移出 → 移出前那台（prev_asset）。
 *  → { id, code, prev, state, stateName, hidden } 或 null；hidden = 服务商看不到它的现状（后端 status = null），不出状态、不给链接 */
export function rowHardware(d) {
  if (d?.status === 'retired') {
    const p = d.prev_asset; if (!p) return null
    const hidden = p.status == null
    return { id: p.id, code: p.asset_code, prev: true, state: hidden ? '' : p.state, stateName: hidden ? '' : p.state_name || '', hidden }
  }
  return d?.asset_id ? { id: d.asset_id, code: d.asset_code || '', prev: false, state: '', stateName: '', hidden: false } : null
}
/** 原硬件去向的状态色（admin.css 的 data-ac） */
export const PREV_TONE = { idle: 'none', repair: 'warning', scrapped: 'destructive', installed: 'info' }
