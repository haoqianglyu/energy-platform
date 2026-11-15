// 所有曲线统一的时间范围（11-12 用户要求）：10 min、1 h、24 h、7 天、30 天 + 自定义；历史曲线页另有 今天 / 昨天 / 本周 / 本月。
// 聚合粒度由后端按跨度选：≤ 2 h 原始（总览 / 侧栏的 1 h 沿用 2 s 平均），≤ 2 天 1 min，≤ 10 天 15 min，更长 1 h；图上标出粒度。
import { cst } from './monitor.js'

export const RANGE_OPTS = [['10m', '10 分钟'], ['1h', '1 小时'], ['24h', '24 小时'], ['7d', '7 天'], ['30d', '30 天']]
export const SHORT_OPTS = [['10m', '10 min'], ['1h', '1 h'], ['24h', '24 h'], ['7d', '7 天'], ['30d', '30 天']]
export const QUICK_OPTS = [['today', '今天'], ['yesterday', '昨天'], ['week', '本周'], ['month', '本月']]
export const RANGE_MS = { '10m': 600e3, '1h': 3600e3, '24h': 86400e3, '7d': 7 * 86400e3, '30d': 30 * 86400e3 }
/** 旧接口（/points/{id}/series?minutes=）能覆盖的范围：保持原来的增量刷新行为 */
export const MINUTES = { '10m': 10, '1h': 60, '24h': 1440 }

const day0 = (ms) => Date.parse(cst(ms).slice(0, 10) + 'T00:00:00+08:00')
/** 快捷项 → {start, end}（北京时间） */
export function quickRange(key, now = Date.now()) {
  const t0 = day0(now)
  if (key === 'today') return { start: t0, end: now }
  if (key === 'yesterday') return { start: t0 - 86400e3, end: t0 }
  if (key === 'week') {
    const dow = (new Date(t0 + 8 * 3600e3).getUTCDay() + 6) % 7   // 周一 = 0
    return { start: t0 - dow * 86400e3, end: now }
  }
  if (key === 'month') return { start: Date.parse(cst(now).slice(0, 8) + '01T00:00:00+08:00'), end: now }
  return null
}

/** 聚合粒度文字（图上标注）。bucketS：0 = 原始值 */
export function bucketText(bucketS) {
  if (!bucketS) return '原始值'
  if (bucketS < 60) return bucketS === 1 ? '原始值（1 s）' : `每 ${bucketS} 秒平均`
  if (bucketS < 3600) return `每 ${bucketS / 60} 分钟平均`
  return `每 ${bucketS / 3600} 小时平均`
}

/**
 * 短范围（/series）的标注：上报比聚合粒度稀时，桶里只有一个点 = 原始值，标实际点距。
 * stepS 传平均点距（meanStepS）。达到粒度约 2 倍才切换，避免点距在粒度附近抖动时文字来回跳。
 */
export function seriesAggText(intervalS, stepS) {
  const iv = intervalS || 0
  if (stepS >= Math.max(2 * iv, 2) - 0.25) {
    const s = Math.max(Math.round(stepS), 2 * iv)
    return `原始值（约 ${s < 60 ? s + ' s' : Math.round(s / 60) + ' min'} 一点）`
  }
  return bucketText(intervalS)
}

/** 时间轴刻度：≤ 10 min 带秒；≤ 2 天 时:分；更长 月-日（非零点再带时:分） */
export function axisLabel(ms, spanMs) {
  const s = cst(ms)
  if (spanMs <= 15 * 60e3) return s.slice(11, 19)
  if (spanMs <= 2 * 86400e3) return s.slice(11, 16)
  return s.slice(5, 10) + (s.slice(11, 16) === '00:00' ? '' : ' ' + s.slice(11, 16))
}

/** 自定义输入框（datetime-local，按北京时间理解）↔ ms */
export const inputToMs = (v) => (v ? Date.parse(v + ':00+08:00') : null)
export const msToInput = (ms) => cst(ms).slice(0, 16).replace(' ', 'T')
