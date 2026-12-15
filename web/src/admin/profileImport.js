// 点表 AI 导入（P2-30b，开关 PROFILE_AI_IMPORT，只给平台管理员）：页面共用的文案和纯函数。后端见 newco/api_admin_import.py。
import { canPlatformWrite } from './me.js'

/** 开关只认 /api/admin/me 的 features.profile_ai_import === true；后端只放行平台管理员 */
export const importOn = (me) => me?.features?.profile_ai_import === true && canPlatformWrite('models')
export const IMPORT_ACCEPT = '.xlsx,.csv,.docx,.pdf'
export const IMPORT_MAX_MB = 8
export const IMPORT_STATUS = { uploaded: '排队中', running: 'AI 整理中', need_review: '等你核对', saved: '已存草稿', failed: '没成功', cancelled: '已取消' }
export const IMPORT_TONE = { uploaded: 'none', running: 'none', need_review: 'warning', saved: 'success', failed: 'destructive', cancelled: 'none' }
/** 还在后台跑，页面要接着查 */
export const importBusy = (s) => s === 'uploaded' || s === 'running'
export const importCancellable = (s) => importBusy(s) || s === 'need_review'

/** 选好文件先在本地拦一遍（后端还会按文件头再查）；空串 = 可以传 */
export function fileProblem(f) {
  if (!f) return ''
  const ext = ((f.name || '').match(/\.[^.]+$/)?.[0] || '').toLowerCase()
  if (ext === '.xls' || ext === '.doc') return `旧版 ${ext} 读不了，请另存为 ${ext}x 再传`
  if (/^\.(xlsm|xltm|xlsb|xlam|docm|dotm)$/.test(ext)) return '带宏的文件不收，请另存为普通的 xlsx / docx 再传'
  if (!IMPORT_ACCEPT.split(',').includes(ext)) return `只收 xlsx / csv / docx / pdf，「${f.name}」不是`
  if (!f.size) return '文件是空的'
  if (f.size > IMPORT_MAX_MB * 1024 * 1024) return `文件 ${(f.size / 1024 / 1024).toFixed(1)} MB，超过 ${IMPORT_MAX_MB} MB，请只留点表那几页再传`
  return ''
}
/** 能不能只看一部分：pdf 按页、xlsx 按工作表；csv / docx 抽出的文字没有页码，后端认不出范围，不给填 */
export const scopeHint = (f) => ({ pdf: { label: '只看哪几页（选填）', ph: '如 12-15' }, xlsx: { label: '只看哪个工作表（选填）', ph: '填完整的工作表名' } })[(f?.name || '').split('.').pop().toLowerCase()] || null
export const sizeText = (n) => (n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round((n || 0) / 1024))} KB`)
export const costText = (n) => (n > 0 && n < 0.01 ? '不到 0.01 元' : `${(+n || 0).toFixed(2)} 元`)
export const importTime = (t) => (t ? new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '')
/** 没回复或网关 5xx：请求可能已经办成了，也可能没有 */
export const replyLost = (e) => !e?.status || e.status >= 500
/** 这组接口的报错原话就是给人看的中文，不走 errText 按关键词的翻译（「50 次」「code」会被误翻）；422 拼出来的「file: 」这类字段名去掉 */
export function importErrText(e) {
  if (e?.status === 401) return '登录已过期，请刷新页面重新登录'
  if (e?.status === 403) return '没有权限执行此操作'
  if (replyLost(e)) return '暂时连不上服务器，请稍后再试'
  return (typeof e.detail === 'string' && e.detail || e.message || '请求失败').replace(/(^|；)[a-z_.[\]\d]+: /g, '$1')
    .replace(/(任务已?是) ([a-z_]+)/, (m, a, k) => (IMPORT_STATUS[k] ? `${a}「${IMPORT_STATUS[k]}」` : m))
}
