// API 客户端。接口约定见 web/README.md。
// 后端不可用（网络错误、非 2xx、返回的不是 JSON、超时）时自动切到内置模拟数据，
// 并在模拟模式下每 30 s 探测一次后端，恢复后自动切回。
import { ref } from 'vue'
import { mockOverview, mockSeries, mockAck } from './mock.js'

const BASE = import.meta.env.VITE_API_BASE || '/api'
const TIMEOUT_MS = 2500
const REPROBE_MS = 30000

/** 'probing' | 'live' | 'mock' */
export const dataSource = ref('probing')
let lastProbe = 0

async function getJSON(path) {
  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS)
  try {
    const res = await fetch(BASE + path, { signal: ctl.signal, headers: { Accept: 'application/json' } })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    if (!(res.headers.get('content-type') || '').includes('json')) throw new Error('not json')
    return await res.json()
  } finally {
    clearTimeout(timer)
  }
}

// 统一入口：先试后端，失败就用 mock。
async function call(livePath, mockFn) {
  const now = Date.now()
  if (dataSource.value === 'mock' && now - lastProbe < REPROBE_MS) return mockFn()
  try {
    lastProbe = now
    const data = await getJSON(livePath)
    dataSource.value = 'live'
    return data
  } catch (e) {
    if (dataSource.value !== 'mock') console.info('[api] 后端不可用，改用模拟数据：', e.message)
    dataSource.value = 'mock'
    return mockFn()
  }
}

/** GET /api/overview */
export const getOverview = () => call('/overview', mockOverview)

/**
 * GET /api/points/{point_id}/series?minutes=60[&since=<ms>]
 * 返回 { point_id, unit, interval_s, data: [[ts_ms, value, quality], ...] }
 */
export function getSeries(pointId, minutes = 60, since = null) {
  const q = new URLSearchParams({ minutes: String(minutes) })
  if (since != null) q.set('since', String(since))
  return call(`/points/${encodeURIComponent(pointId)}/series?${q}`, () => mockSeries(pointId, minutes, since))
}

/** 告警确认：接口未定，本版只在前端记一下（模拟模式下会反映到 overview）。 */
export function ackAlarm(id) {
  mockAck(id)
}

export const POINT = {
  tank: 'ai8-01:p_tank',
  totalPower: 'site:p_total',
}
