// 孪生图编辑器 F4b：绑点位的纯函数（编辑器设计 §4.4、§4.6，视觉稿 f3-bind）。入参不改。
// 绑定存在改动层 bindings[设备 id][标准测点] = "设备:key"；null = 解除自动绑定；没有这一项 = 跟自动底图走。
// points = 模板清单接口（GET …/twin/library）的本站测点：{ ref, device, device_name, key, name, unit, status, measures, value, quality, age_s }
const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const clone = (x) => JSON.parse(JSON.stringify(x))
/** 绑定的两种写法（"设备:key" / { point, … }）→ "设备:key" */
export const refOf = (v) => (typeof v === 'string' ? v : isObj(v) && typeof v.point === 'string' ? v.point : null)
const tplOf = (templates, dev) => (Array.isArray(templates) ? templates : []).find((t) => t.name === dev?.template)
const devIn = (lay, id) => lay?.devices?.find((d) => d.id === id)
const own = (o, k) => isObj(o) && Object.hasOwn(o, k)

/** 绑 / 解除（ref = null）/ 恢复自动（ref = undefined）。和自动底图一样时删掉这一项，空了连上级一起删。
 *  meta = { label, unit }：模板没有这个测点（通用卡片）时带上，跟绑定一起存；只存 "设备:key" 的话看板没处取名称和单位 */
export function setBinding(ov, auto, id, key, ref, meta) {
  const o = clone(ov), base = refOf(devIn(auto, id)?.points?.[key])
  const cur = o.bindings?.[id]
  if (ref && refOf(cur?.[key]) === ref) return o   // 同一个测点：手写的 { point, label… } 原样留着
  if (ref === undefined || ref === base) {
    if (!own(cur, key)) return o
    delete cur[key]
    if (!Object.keys(cur).length) delete o.bindings[id]
    if (!Object.keys(o.bindings).length) delete o.bindings
    return o
  }
  if (!isObj(o.bindings)) o.bindings = {}
  if (!isObj(o.bindings[id])) o.bindings[id] = {}
  o.bindings[id][key] = ref && meta ? { point: ref, ...Object.fromEntries(Object.entries(meta).filter(([, x]) => x)) } : ref
  return o
}

/** 右栏「绑点位」的行：模板的每个标准测点，加上模板外已经绑着的、自动底图绑过的（通用卡片，extra；解除后这一行还在，才能恢复）。模板没读到 → null（不出这一栏） */
export function bindRows(dev, templates, auto, ov, points) {
  const t = tplOf(templates, dev)
  if (!t || !Array.isArray(t.points)) return null
  const by = new Map((points || []).map((p) => [p.ref, p])), ob = ov?.bindings?.[dev.id], ad = devIn(auto, dev.id), ap = ad?.points || {}
  const extra = [...new Set([...Object.keys(ap), ...Object.keys(dev.points || {})])].filter((k) => !t.points.some((p) => p.key === k))
    .map((k) => { const m = dev.values_meta?.[k] || ad?.values_meta?.[k]; return { key: k, label: m?.label || k, unit: m?.unit || '', required: false, extra: true } })
  return [...t.points, ...extra].map((p) => {
    const ref = refOf(dev.points?.[p.key]), base = refOf(ap[p.key]), pt = by.get(ref) || null
    return { ...p, ref, base, point: pt, auto: !!ref && !own(ob, p.key), changed: own(ob, p.key), gone: !!ref && !!points?.length && !pt }
  })
}
/** 必绑没绑的：图上每台设备（示意图元也算，同后端 unbound_point）。模板没读到 → null，用服务端的清单 */
export function unboundRows(layout, templates) {
  if (!Array.isArray(templates) || !templates.length) return null
  return (layout?.devices || []).flatMap((d) => (tplOf(templates, d)?.points || []).filter((p) => p.required && !refOf(d.points?.[p.key]))
    .map((p) => ({ level: 'warn', code: 'unbound_point', ref: d.id, path: `bindings.${d.id}.${p.key}`, msg: `必绑测点 ${p.key}（${p.label}）未绑` })))
}
/** 问题清单里「必绑测点没绑」这一条说的是哪个标准测点（path = bindings.设备.测点）；不是这种问题 → null */
export function bindKey(i) {
  if (i?.code !== 'unbound_point') return null
  const id = i.ref || i.device, pre = `bindings.${id}.`
  return id && String(i.path || '').startsWith(pre) ? i.path.slice(pre.length) : null
}

/** 「去解决」（F4c）：pipe = 接口没接管道，选中那台、换到画管道；broken = 管道接不上，右栏「这张图」里清掉；band = 压力带的数不对 */
export function fixKey(i) {
  if (i?.code === 'open_port') return 'pipe'
  if (i?.code === 'bad_band') return 'band'
  return i?.code === 'overlay_orphan' && /^topology\.pipes\[/.test(i.path || '') ? 'broken' : null
}
/** open_port 说的是哪个接口（后端只写在说明里） */
export const openPort = (i) => (i?.code === 'open_port' && /接口 (\S+) 没有连接/.exec(i.msg || '')?.[1]) || null

export const MAX_SHOWN = 100
/** 下拉里的测点，分组：「量这台设备的」（测点本来就在它身上，或量的是它）排最前，其余按所在设备。q：空格分开的词都要命中 */
export function pointGroups(points, dev, q = '') {
  const ws = String(q).trim().toLowerCase().split(/\s+/).filter(Boolean), me = new Set([dev?.id, dev?.device].filter(Boolean))
  const hit = (points || []).filter((p) => { const s = [p.device_name, p.device, p.name, p.key].join(' ').toLowerCase(); return ws.every((w) => s.includes(w)) })
  const mine = hit.filter((p) => me.has(p.measures) || me.has(p.device)), rest = hit.filter((p) => !mine.includes(p))
  const groups = mine.length ? [{ label: '量这台设备的', mine: true, items: mine }] : [], at = new Map()
  for (const p of rest) { if (!at.has(p.device)) { const g = { label: p.device_name || p.device, items: [] }; at.set(p.device, g); groups.push(g) } at.get(p.device).items.push(p) }
  let left = MAX_SHOWN
  for (const g of groups) { g.items = g.items.slice(0, left); left -= g.items.length }
  return { groups: groups.filter((g) => g.items.length), total: hit.length, shown: MAX_SHOWN - left }
}
const bare = (u) => String(u || '').replace(/\(G\)$/, '').trim().toLowerCase()
/** 流量单位：看板按测点自己的单位写（后端 twin.py 的 FLOW_UNIT 同一条规则），m³/h 和 m³/min 不算对不上 */
const FLOW = /^N?(m³|m3|L|l)\/(h|min|s)$/
const flowUnit = (tpl, own) => (own && FLOW.test(own.trim()) && FLOW.test(tpl || '') ? own : tpl)
/** 测点的单位和模板的对不上（除了流量，看板按模板的单位写，不换算）：两边都有单位、又不一样才提醒 */
export const unitOff = (tplUnit, p) => !!p && !!bare(tplUnit) && !!bare(p.unit) && bare(flowUnit(tplUnit, p.unit)) !== bare(p.unit)

/** 合并到布局上：改动层 bindings → devices[].points / has_points / values_meta（twin_store.apply + compile_site 的镜像，applyOverlay 用）。
 *  types：{ 模板: { points, extra } }；模板没有的测点名跳过（后端也忽略） */
export const META_TYPES = new Set(['sensor', 'panel', 'module', 'lora_gw', 'chiller', 'pump', 'tower', 'water_header', 'zone', 'filter', 'workshop', 'dryer'])
export function mergeBindings(devices, bindings, types) {
  if (!isObj(bindings)) return
  for (const d of devices) {
    const b = own(bindings, d.id) ? bindings[d.id] : null
    if (!isObj(b)) continue
    const t = types?.[d.template] || {}, pts = { ...d.points }, meta = { ...d.values_meta }
    for (const [k, v] of Object.entries(b)) {
      const ref = refOf(v), spec = t.points?.find((p) => p.key === k)
      if (v === null) { delete pts[k]; delete meta[k]; continue }
      if (!ref || (t.points && !spec && !t.extra)) continue
      pts[k] = { point: ref }
      meta[k] = Object.fromEntries(['label', 'unit', 'dp', 'ma'].map((f) => [f, isObj(v) && f in v ? v[f] : spec?.[f]]).filter(([, x]) => x != null))
    }
    d.points = pts; d.has_points = Object.keys(pts).length > 0
    if (META_TYPES.has(d.type) && Object.keys(meta).length) d.values_meta = meta
    else delete d.values_meta
  }
}

/** 编辑时的实时数据：看板的实时接口按客户现在看到的那份算，刚改的绑定它还不知道。绑定和那份（seen = preview?source=current 的布局）
 *  （或图元类型，F4c 换模板）不一样的设备，用测点清单里的最新值顶上，
 *  绑上马上出读数；发布以后看板按完整规则判状态（空压机加载 / 卸载、压力带…），这里只分有读数 / 离线 / 断线 / 无测点。
 *  返回 { live, ids }：ids = 顶上的那几台 */
const MAIN = { compressor: 'p_kw', tank: 'p', header: 'p', plug: 'on' }
const FRESH_S = 180   // 清单里的值多旧算离线：接口不给测点的周期，取最慢的一种（LoRa 60 秒 × 3）
export function previewLive(live, layout, seen, points) {
  if (!live || !points || !seen) return { live, ids: [] }
  const by = new Map(points.map((p) => [p.ref, p])), devices = { ...live.devices }, ids = [], old = new Map((seen.devices || []).map((d) => [d.id, d]))
  for (const d of layout?.devices || []) {
    // 看板只显示主读数的类型（空压机功率、罐和总管压力、插座通断）只比那一个；其余有 values_meta 的全比；别的类型绑了也没有读数，不用管
    const key = MAIN[d.type]
    if (!key && !META_TYPES.has(d.type)) {   // 换成了没有读数的类型：不留原来那种设备的状态和读数
      const was = old.get(d.id)
      if (was && was.type !== d.type) { const a = live.devices?.[d.id]?.alarm; ids.push(d.id); devices[d.id] = { ...(a && { alarm: a }), state: 'NO_POINT', label: '无测点', values: [] } }
      continue
    }
    // 已经不在本站的测点当没绑（后端也摘掉）
    const refsOf = (x) => Object.entries(x?.points || {}).map(([k, v]) => [k, refOf(v)]).filter(([k, r]) => by.has(r) && (!key || k === key))
    const refs = refsOf(d), was = new Map(refsOf(old.get(d.id)))
    if ((!old.has(d.id) || old.get(d.id).type === d.type) && refs.length === was.size && refs.every(([k, r]) => was.get(k) === r)) continue
    const equip = ['chiller', 'pump', 'tower'].includes(d.type) || (d.type === 'dryer' && refs.some(([k]) => k === 'run')), listed = refs.filter(([k]) => !equip || (k !== 'run' && k !== 'fault')), cur = live.devices?.[d.id]
    ids.push(d.id)
    const val = ([k, r]) => {
      const p = by.get(r), ok = p?.status !== 'pending' && p?.value != null && p.quality === 'GOOD' && (p.age_s ?? 0) <= FRESH_S, m = d.values_meta?.[k] || {}
      const bad = ['BAD_OPEN', 'BAD_OVER'].includes(p?.quality) && (p.age_s ?? 0) <= FRESH_S
      return { key: k, label: m.label || p?.name || k, unit: flowUnit(m.unit, p?.unit) ?? (['tank', 'header'].includes(d.type) ? 'MPa(G)' : p?.unit ?? ''), value: ok ? p.value : null, kind: 'measured', point: r,
        quality: p?.status === 'pending' ? 'PENDING' : ok || bad ? p.quality : p?.value != null && p.quality !== 'GOOD' && (p.age_s ?? 0) <= FRESH_S ? p.quality : 'STALE' }
    }
    if (d.type === 'plug') { devices[d.id] = { ...(cur?.alarm && { alarm: cur.alarm }), ...plugOf(refs.map(val)[0]) }; continue }
    const values = listed.map(val), run = equip && refs.find(([k]) => k === 'run'), flt = equip && refs.find(([k]) => k === 'fault')
    const main = equip ? (run ? [val(run)] : []) : values
    devices[d.id] = { ...(cur?.alarm && { alarm: cur.alarm }), ...stateOf(d, main, equip && main[0]?.value != null && flt ? val(flt) : null, equip), values }
  }
  return ids.length ? { live: { ...live, devices }, ids } : { live, ids }
}
function plugOf(v) {   // 同后端 build_live 的 plug：读数写「通电 / 断电」
  if (!v) return { state: 'NO_POINT', label: '无测点', values: [] }
  const on = v.value == null ? null : v.value >= 0.5, t = on ? '通电' : '断电', x = { ...v, label: '插座', unit: null, value: on === null ? null : t }
  return on === null ? { state: 'OFFLINE', label: v.quality === 'PENDING' ? '离线（未接入）' : '离线', values: [x] } : { state: on ? 'RUN' : 'STOP', label: t, values: [x] }
}
function stateOf(d, main, fault, equip) {
  if (!main.length) return d.type === 'workshop' ? { state: 'NONE', label: '' } : { state: 'NO_POINT', label: '无测点' }
  const bad = main.find((v) => v.quality === 'BAD_OPEN' || v.quality === 'BAD_OVER')
  if (bad) return { state: 'FAULT', label: bad.quality === 'BAD_OPEN' ? `${bad.label.split(' ')[0]} 断线` : '超量程' }
  const ok = main.filter((v) => v.value != null)
  if (!ok.length) return main.every((v) => v.quality === 'PENDING') ? { state: 'OFFLINE', label: '离线（未接入）' } : main.some((v) => !['STALE', 'PENDING'].includes(v.quality)) ? { state: 'UNKNOWN', label: '数据质量差' } : { state: 'OFFLINE', label: '离线' }
  if (!equip) return { state: 'MEASURED', label: '实测' }
  if (fault?.value >= 0.5) return { state: 'FAULT', label: '故障停机' }
  const on = ok[0].value >= 0.5
  return { state: on ? 'RUN' : 'STOP', label: on ? '运行' : '停机', running: on, delivering: on }
}
