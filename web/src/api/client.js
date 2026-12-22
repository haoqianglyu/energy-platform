// API 客户端。接口约定见 web/README.md。
// - 401（未登录 / 会话过期）→ 通知 auth.js 跳登录页。
// - 后端不可用（网络错误、非 2xx、返回的不是 JSON、超时）：
//     本地开发（import.meta.env.DEV）→ 切到内置模拟数据，模拟模式下每 30 s 探测一次后端，恢复后自动切回；
//     线上构建 → 不回退到模拟数据（避免看到假数据），抛错，页头显示「连接中断」，下一轮轮询自动重试。
import { ref } from 'vue'
import { notifyUnauthorized } from '../auth.js'
import { SUSPENDED_TEXT } from '../license.js'
import { NOT_ENABLED } from '../products.js'
import { noteServerDate } from '@/lib/fresh.js'

const BASE = import.meta.env.VITE_API_BASE || '/api'
const TIMEOUT_MS = 2500
const REPROBE_MS = 30000
const MOCK_ENABLED = import.meta.env.DEV
// 模拟数据模块只在开发时加载，线上构建里不会打包进去
const mock = MOCK_ENABLED ? import('./mock.js') : null

/** 'probing' | 'live' | 'mock' | 'error' */
export const dataSource = ref('probing')
let lastProbe = 0

class Unauthorized extends Error {}

// 403 product_not_enabled：多半是管理平台刚改了模块、看板手里的站点列表还是旧的 → 通知 store 重拉一次站点列表
// （菜单、底栏、ProductGate 跟着变）。30 s 内只通知一次，重拉站点列表本身不会再触发这个码，不会循环。
const NOT_ENABLED_GAP_MS = 30000
let onNotEnabled = () => {}, lastNotEnabled = 0
export function setNotEnabledHandler(fn) { onNotEnabled = fn }
function notifyNotEnabled() {
  const now = Date.now()
  if (now - lastNotEnabled < NOT_ENABLED_GAP_MS) return
  lastNotEnabled = now
  try { onNotEnabled() } catch { /* 刷新失败不影响原错误 */ }
}

async function request(path, init = {}) {
  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), init.timeoutMs || TIMEOUT_MS)
  const sentAt = Date.now()
  try {
    const res = await fetch(BASE + path, { credentials: 'same-origin', ...init, signal: ctl.signal, headers: { Accept: 'application/json', ...(init.headers || {}) } })
    noteServerDate(res.headers, sentAt)
    if (res.status === 401) { notifyUnauthorized(); throw new Unauthorized('HTTP 401') }
    if (!res.ok) {
      // 402 = 年费许可停服（newco/license.py）：带上 code，页面显示到期说明而不是报错
      // 403 product_not_enabled = 项目没开通这个产品模块（P1-11，开关 PRODUCT_ENFORCE 开时）：顶层 code，detail 是给人看的原话
      const j = (res.headers.get('content-type') || '').includes('json') ? await res.json().catch(() => null) : null
      const code = (typeof j?.detail === 'object' ? j.detail.code : null) || (typeof j?.code === 'string' ? j.code : null)
      const msg = code === 'license_suspended' ? SUSPENDED_TEXT : code === NOT_ENABLED ? (typeof j?.detail === 'string' && j.detail) || '该项目未开通这个模块' : `HTTP ${res.status}`
      if (code === NOT_ENABLED) notifyNotEnabled()
      throw Object.assign(new Error(msg), { status: res.status, code, detail: typeof j?.detail === 'string' ? j.detail : null, invalid: Array.isArray(j?.detail) ? j.detail[0] : null,   // detail：后端给人看的原话（字符串时）
        retryAfter: res.status === 429 ? Number(j?.retry_after_s ?? res.headers.get('Retry-After')) || null : null })   // 429 还要等几秒
    }
    if (!(res.headers.get('content-type') || '').includes('json')) throw new Error('not json')
    return await res.json()
  } catch (e) {
    if (e?.name === 'AbortError' || /abort/i.test(e?.message || '')) throw Object.assign(new Error('请求超时'), { timeout: true })
    throw e
  } finally {
    clearTimeout(timer)
  }
}

// 统一入口：先试后端；失败时开发环境用 mock，线上直接抛错。
async function call(livePath, mockFn, timeoutMs) {
  const now = Date.now()
  if (MOCK_ENABLED && dataSource.value === 'mock' && now - lastProbe < REPROBE_MS) return mockFn(await mock)
  try {
    lastProbe = now
    const data = await request(livePath, timeoutMs ? { timeoutMs } : {})
    dataSource.value = 'live'
    return data
  } catch (e) {
    // 402 停服、403 没开通模块：后端是通的，只是这项不给看 → 原样抛给页面，不把全局数据源标成「连接中断」、也不回退模拟数据
    if (e instanceof Unauthorized || e?.status === 402 || e?.code === NOT_ENABLED) throw e
    if (!MOCK_ENABLED) { dataSource.value = 'error'; throw e }
    if (dataSource.value !== 'mock') console.info('[api] 后端不可用，改用模拟数据（仅本地开发）：', e.message)
    dataSource.value = 'mock'
    return mockFn(await mock)
  }
}

const sq = (stationId) => (stationId == null ? '' : `station_id=${encodeURIComponent(stationId)}`)

/** GET /api/stations：当前用户可见的站点树 { default_station_id, tree, stations } */
export const getStations = () => call('/stations', (m) => m.mockStations())

/** GET /api/brand?station_id=：当前账号该看到的品牌（P1-18）。不走 call()：取失败只是用平台缺省，不把全局数据源标成「连接中断」；
 *  本地开发后端不通时用模拟数据（localStorage['newco.mock.brand'] = '1' 模拟服务商客户的账号，见 mockBrand） */
export async function getBrand(stationId) {
  // 本地开发：后端还没确认是通的（站点列表走了模拟数据，或还没探测过）就直接用模拟数据，不白发一次请求
  if (MOCK_ENABLED && dataSource.value !== 'live') return (await mock).mockBrand(stationId)
  try { return await request(`/brand?${sq(stationId)}`, { timeoutMs: 6000 }) } catch (e) {
    if (MOCK_ENABLED && !(e instanceof Unauthorized) && !e?.status) return (await mock).mockBrand(stationId)
    throw e
  }
}

/** GET /api/overview?station_id= */
export const getOverview = (stationId) => call(`/overview?${sq(stationId)}`, (m) => m.mockOverview(), 6000)

/**
 * GET /api/series?points=a,b&minutes=&since=：一次拿多条（看板趋势图增量刷新用，支持 site:* 虚拟点）
 * 返回 { minutes, station_id, series: { [point]: { unit, data: [[ts_ms, value, quality], ...] } } }
 */
export function getSeriesBatch(points, minutes = 2, since = null, stationId = null) {
  const q = new URLSearchParams({ points: points.join(','), minutes: String(minutes) })
  if (stationId != null) q.set('station_id', String(stationId))
  if (since != null) q.set('since', String(since))
  return call(`/series?${q}`, (m) => ({ minutes, station_id: stationId, series: Object.fromEntries(points.map((p) => {
    const r = m.mockSeries(p, minutes, since)
    return [p, { unit: r.unit, data: r.data }]
  })) }))
}

/**
 * GET /api/points/{point_id}/series?minutes=60[&since=<ms>]
 * 返回 { point_id, unit, interval_s, data: [[ts_ms, value, quality], ...] }
 */
export function getSeries(pointId, minutes = 60, since = null, stationId = null) {
  const q = new URLSearchParams({ minutes: String(minutes) })
  if (stationId != null) q.set('station_id', String(stationId))
  if (since != null) q.set('since', String(since))
  return call(`/points/${encodeURIComponent(pointId)}/series?${q}`, (m) => m.mockSeries(pointId, minutes, since))
}

/**
 * 告警确认：POST /api/alarms/{id}/ack（后端记确认时间和确认人）。
 * 模拟模式下只在前端记一下（反映到 mock overview）。返回 true = 成功。
 */
export async function ackAlarm(id) {
  if (MOCK_ENABLED && dataSource.value === 'mock') { (await mock).mockAck(id); return true }
  try {
    await request(`/alarms/${encodeURIComponent(id)}/ack`, { method: 'POST' })
    return true
  } catch (e) {
    console.warn('[api] 告警确认失败：', e.message)
    return false
  }
}

// 站级虚拟点（后端按所选站解析到该站的采集模块 / 电表）
export const POINT = {
  tank: 'site:p_tank',
  totalPower: 'site:p_total',
}

/** 数字孪生：GET /api/stations/{id}/twin/layout（静态，加载一次）和 /twin/live（状态 + 最新值，1 s 轮询） */
// 布局包较大（实验台几十 KB），无锡→香港 RTT ~340 ms 且有丢包，2.5 s 默认超时会偶发失败 → 单独放宽到 15 s
export const getTwinLayout = (stationId) => call(`/stations/${encodeURIComponent(stationId)}/twin/layout`, (m) => m.mockTwinLayout(), 15000)
export const getTwinLive = (stationId) => call(`/stations/${encodeURIComponent(stationId)}/twin/live`, (m) => m.mockTwinLive(), 6000)
// 设备模型库（只给平台管理员；后端非管理员返回 403）。直接 request()：不回退模拟数据、不改全局数据源状态，403 原样抛给页面
export const getModelLibrary = () => request('/admin/model-library')

// ---------- 数据监控（实时监控 / 历史曲线 / 告警）：直接 request()，不回退模拟数据（页面自己显示错误） ----------
const qs = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v != null && v !== '').map(([k, v]) => [k, String(v)])).toString()
/** GET /api/realtime?station_id= */
export const getRealtime = (stationId) => request(`/realtime?${qs({ station_id: stationId })}`, { timeoutMs: 8000 })
/** GET /api/history/points?station_id= */
export const getHistoryPoints = (stationId) => request(`/history/points?${qs({ station_id: stationId })}`, { timeoutMs: 8000 })
/** GET /api/history?station_id=&points=&range=|start=&end=[&bucket=]（bucket 只会让粒度变粗） */
export const getHistory = (stationId, points, { range, start, end, bucket } = {}) =>
  request(`/history?${qs({ station_id: stationId, points: points.join(','), range, start, end, bucket })}`, { timeoutMs: 20000 })
/** GET /api/alarms?station_id=|all&status=&severity=&since= */
export const getAlarms = (params) => request(`/alarms?${qs(params)}`, { timeoutMs: 8000 })
export const getAlarm = (id) => request(`/alarms/${encodeURIComponent(id)}`, { timeoutMs: 15000 })
/** POST /api/alarms/ack {ids} → {acked, skipped} */
export const ackAlarms = (ids) => request('/alarms/ack', { method: 'POST', body: JSON.stringify({ ids: ids.map(Number) }), headers: { 'Content-Type': 'application/json' } })

// ---------- 用能分析（P1-15 接口，跟 ENERGY_CONFIG，关时 404）----------
// 后端通但回了错误码（404 没开、403 没权限 / 没开通、400 参数）原样抛给页面，不改全局数据源、不回退模拟数据；
// 只有后端整个不通时（本地开发）才用模拟数据
async function callPage(path, mockFn, timeoutMs, init = {}) {
  if (MOCK_ENABLED && dataSource.value === 'mock' && Date.now() - lastProbe < REPROBE_MS) return mockFn(await mock)
  try {
    const d = await request(path, { timeoutMs, ...init })
    dataSource.value = 'live'
    return d
  } catch (e) {
    if (e instanceof Unauthorized || e?.status || !MOCK_ENABLED) throw e
    lastProbe = Date.now(); dataSource.value = 'mock'
    return mockFn(await mock)
  }
}
/** GET /api/stations/{station}/mismatches（跟 DATA_MISMATCH，关时 404）：总览「对不上的数」 */
export const getMismatches = (sid) => callPage(`/stations/${encodeURIComponent(sid)}/mismatches`, (m) => m.mockMismatches(), 20000)
const ep = (sid, what, q) => `/stations/${encodeURIComponent(sid)}/energy/${what}?${qs(q)}`
/** GET /api/stations/{station}/energy/breakdown?range=|start=&end=&by=&category=&subitem= */
export const getEnergyBreakdown = (sid, q) => callPage(ep(sid, 'breakdown', q), (m) => m.mockEnergyBreakdown(q), 20000)
/** GET /api/stations/{station}/energy/trend?range=|start=&end=&interval=day|hour */
export const getEnergyTrend = (sid, q) => callPage(ep(sid, 'trend', q), (m) => m.mockEnergyTrend(q), 20000)

// ---------- AI 巡检 / 日报（不回退模拟数据；接口 404 / 未启用由页面按 enabled 处理） ----------
const sp = (site) => `/sites/${encodeURIComponent(site)}/ai`
/** GET /api/sites/{site}/ai/latest → {enabled, latest, running, last_ok, today, schedule, next_patrol_at} */
export const getAiLatest = (site) => request(`${sp(site)}/latest`, { timeoutMs: 8000 })
/** GET /api/sites/{site}/ai/daily?date= → {report, index} */
export const getAiDaily = (site, date) => request(`${sp(site)}/daily?${qs({ date })}`, { timeoutMs: 10000 })
/** GET /api/sites/{site}/ai/reports?cursor=&anchor=&sort=-date|date&page_size= → {items: [{date, status, findings, attention}], page_size, next_cursor}（游标分页） */
export const getAiReports = (site, params) => request(`${sp(site)}/reports?${qs(params)}`, { timeoutMs: 10000 })
/** POST /api/sites/{site}/ai/feedback {insight_id, finding_key, useful}（finding_key "" = 整条） */
export const postAiFeedback = (site, insightId, findingKey, useful) => request(`${sp(site)}/feedback`, {
  method: 'POST', timeoutMs: 8000, headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ insight_id: insightId, finding_key: findingKey || '', useful }) })
/** GET /api/runs?station_id=&start=&end=[&machine=] → {starts, starts_by_hour, runs, ...} */
export const getRuns = (stationId, start, end, machine) => request(`/runs?${qs({ station_id: stationId, start, end, machine })}`, { timeoutMs: 15000 })
/** GET /api/sites/{site}/ai/patrols?date= → {items: [巡检…]}（新的在前） */
export const getAiPatrols = (site, date) => request(`${sp(site)}/patrols?${qs({ date })}`, { timeoutMs: 10000 })

// ---------- AI 问答（P2-13a；接口 P2-12a / 12b，只给平台管理员，AI_CHAT 关时 404）----------
// 后端回的错误码原样抛给抽屉；只有后端整个不通时（本地开发）才用模拟数据（mockAiChat.js，不调模型）
/** POST /api/sites/{site}/ai/chat {question, session_id?, pick_from?, picked_device_id?} → 202 {id, status, created_at} */
export const postAiChat = (site, body) => callPage(`${sp(site)}/chat`, (m) => m.mockAiAsk(body), 10000,
  { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
/** GET /api/sites/{site}/ai/chat/{id} → {status, steps, answer, candidates, sources, fail_reason, …} */
export const getAiChat = (site, id) => callPage(`${sp(site)}/chat/${encodeURIComponent(id)}`, (m) => m.mockAiChat(id), 8000)

/** 问答附件上传（ai_chat_files，默认关；后端另做，现在只有假数据用得到）→ {id, name, size, mime, kind, url, thumb_url, expires_at}；progress(百分比) */
export const uploadAiFile = (site, file, progress) => callPage(`${sp(site)}/chat/files?${qs({ filename: file.name })}`, (m) => m.mockAiUpload(file, progress), 60000,
  { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file })

// ---------- 服务商管理（只给平台管理员；后端非管理员 403）：直接 request()，错误由页面显示 ----------
const jpost = (method, body) => ({ method, timeoutMs: 10000, headers: { 'Content-Type': 'application/json' }, ...(body ? { body: JSON.stringify(body) } : {}) })
