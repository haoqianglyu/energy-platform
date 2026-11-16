// 二期第 8 段：项目设备配置的纯函数（页签可见性、两版差异、覆盖整理），组件和模拟共用；规则照 newco/siteconf.py。
export const DEVICE_RESERVED = ['id', 'bus', 'template', 'byte_order', 'driver']
export const BUS_RESERVED = ['id', 'driver']
export const TRANSPORT_BUS = { modbus: ['modbus_tcp', 'modbus_rtu'], lorawan: ['lorawan_ug65'], miot: ['miot_plug'] }
export const POINT_OV_KEYS = ['scale', 'range', 'interval_s', 'disabled']
export const DRIVER = { modbus_rtu: 'Modbus RTU', modbus_tcp: 'Modbus TCP', lorawan_ug65: 'LoRaWAN（UG65）', miot_plug: '米家插座' }

/** 「设备配置」页签只给平台 / 代理商侧（客户侧这组接口 403，看不到连接参数和配置内容） */
export const canSeeDevcfg = (me) => ['platform', 'agent'].includes(me?.caps?.devices?.scope) && (me?.caps?.devices?.access || 'none') !== 'none'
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

/** 两版差异：[{path, kind: added|removed|changed, from, to}]，按路径排序 */
export function diffConfigs(a, b) {
  const x = flatten(a || {}), y = flatten(b || {}), rows = []
  for (const k of new Set([...Object.keys(x), ...Object.keys(y)])) {
    if (!(k in x)) rows.push({ path: k, kind: 'added', from: null, to: y[k] })
    else if (!(k in y)) rows.push({ path: k, kind: 'removed', from: x[k], to: null })
    else if (x[k] !== y[k]) rows.push({ path: k, kind: 'changed', from: x[k], to: y[k] })
  }
  return rows.sort((p, q) => p.path.localeCompare(q.path))
}

/** 编辑表单 → overrides：空值、和点表一致的项都去掉（覆盖只存差异） */
export function buildOverrides({ ct_ratio, byte_order, points }, profilePoints = []) {
  const ov = {}, base = Object.fromEntries(profilePoints.map((p) => [p.key, p]))
  if (ct_ratio !== '' && ct_ratio != null) ov.params = { ct_ratio: +ct_ratio }
  if (byte_order) ov.byte_order = byte_order
  const pts = {}
  for (const [k, v] of Object.entries(points || {})) {
    const o = {}
    if (v.scale !== '' && v.scale != null && +v.scale !== (base[k]?.scale ?? 1)) o.scale = +v.scale
    if (v.interval_s !== '' && v.interval_s != null) o.interval_s = +v.interval_s
    if (v.disabled) o.disabled = true
    if (Object.keys(o).length) pts[k] = o
  }
  if (Object.keys(pts).length) ov.points = pts
  return ov
}

export const ovCount = (ov) => Object.keys(ov?.points || {}).length + Object.keys(ov?.params || {}).length + (ov?.byte_order ? 1 : 0)
