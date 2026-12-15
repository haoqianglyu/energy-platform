// 型号提交公共库（P2-10，开关 MODEL_REVIEW）：页面共用的文案和纯函数。后端见 newco/api_admin_review.py、api_admin_model_copy.py。
import { agentModelsOn } from './models.js'
import { replyLost } from './profileImport.js'

/** 提交没收到回复时隔多久查一次、查几次（后台检查最长约半分钟，合起来要比它长）；wait = 读一次提交记录最多等多久 */
export const LOST_POLL = { ms: 5000, times: 8, wait: 10000 }
export const noReply = (e) => replyLost(e) && e?.code !== 'service_unavailable'

/** 开关只认 /api/admin/me 的 features.model_review === true */
export const reviewOn = (me) => agentModelsOn(me) && me?.features?.model_review === true
export const SUB_STATUS = { need_fix: '检查没过', pending: '待审核', approved: '已通过', rejected: '被驳回', withdrawn: '已撤回' }
export const SUB_TONE = { need_fix: 'destructive', pending: 'warning', approved: 'success', rejected: 'destructive', withdrawn: 'none' }
export const subTime = (t) => (t ? new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '')
/** 这几个接口的报错原话就是给人看的中文，不走 errText 按关键词的翻译（型号号里的「50」会被误翻成「上限」）；422 拼出来的字段名去掉 */
export function reviewErrText(e, lost = '没收到服务器的回复，可能已经办成了，请刷新页面看一下再试') {
  if (e?.status === 401) return '登录已过期，请刷新页面重新登录'
  if (e?.status === 503 && e.code === 'service_unavailable') return e.detail
  if (replyLost(e)) return lost
  return (typeof e.detail === 'string' && e.detail || e.message || '请求失败').replace(/(^|；)[a-z_.[\]\d]+: /g, '$1')
}
