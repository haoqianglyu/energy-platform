// 网关远程升级（开关 GATEWAY_OTA，只给平台管理员）：页面共用的文案和纯函数。后端见 newco/api_admin_ota.py、api_admin_rollout.py。
import { reviewErrText } from './modelReview.js'

/** 开关只认 /api/admin/me 的 features.gateway_ota === true */
export const otaOn = (me) => me?.role === 'platform_admin' && me?.features?.gateway_ota === true
export const REL_STATUS = { uploading: '包没传齐', ready: '可以升级', yanked: '已下架' }
export const REL_TONE = { uploading: 'warning', ready: 'success', yanked: 'none' }
/** 每台网关在一次升级里的状态 */
export const T_STATUS = { pending: '没轮到', queued: '等着发', sent: '等回音', waiting: '网关离线', accepted: '下载安装中', trial: '试运行', confirmed: '成功', rolled_back: '已退回旧版本',
  failed: '失败', inconclusive: '已退回，旧版本也不正常', timeout: '没等到结果', skipped: '跳过', cancelled: '已取消' }
export const T_TONE = { pending: 'none', queued: 'info', sent: 'info', waiting: 'warning', accepted: 'info', trial: 'info', confirmed: 'success', rolled_back: 'destructive', failed: 'destructive',
  inconclusive: 'warning', timeout: 'destructive', skipped: 'none', cancelled: 'none' }
export const T_LIVE = new Set(['queued', 'sent', 'waiting', 'accepted', 'trial'])
export const ARCH = { aarch64: 'ARM（树莓派）', x86_64: 'x86（工控机）' }
export const archText = (a, py) => `${ARCH[a] || a}${py ? `，Python ${py}` : ''}`
/** 报错原话就是给人看的中文，直接显示 */
export const otaErr = (e, lost) => reviewErrText(e, lost)
/** 一个版本传了几个包 */
export const artText = (arts) => { const n = arts.filter((a) => a.uploaded).length; return n === arts.length ? `${n} 个包，齐了` : `${n} / ${arts.length} 个包` }

/** 读发布清单文件：信封里的 payload 才是内容。这里只为给人看一眼、对包文件，真假由后端和网关验签 */
export function readManifest(text) {
  try {
    const env = JSON.parse(text), p = JSON.parse(env.payload)
    if (p.type !== 'ota.release.v1' || typeof env.sig !== 'string' || typeof p.version !== 'string' || !Array.isArray(p.artifacts) || !p.artifacts.length) return null
    if (!p.artifacts.every((a) => /^[0-9a-f]{64}$/.test(a?.sha256))) return null
    return { version: p.version, git: String(p.git || ''), created_at: String(p.created_at || ''), min_from: String(p.min_from || ''), rollback_floor: String(p.rollback_floor || ''),
      artifacts: p.artifacts.map((a) => ({ arch: a.arch, python: a.python, size: a.size, sha256: a.sha256, uploaded: false })) }
  } catch { return null }
}
/** 页码列表全部取回来，最多 max 页 */
export async function allPages(fetch, max = 20) {
  const out = []
  for (let page = 1; page <= max; page++) { const r = await fetch({ page, page_size: 100 }); out.push(...r.items); if (!r.items.length || out.length >= r.total) break }
  return out
}
export async function sha256Hex(file) {
  const d = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, '0')).join('')
}
