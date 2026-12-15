// 型号提交公共库（P2-10，开关 MODEL_REVIEW）：页面共用的文案和纯函数。后端见 newco/api_admin_review.py、api_admin_model_copy.py。
import { agentModelsOn } from './models.js'
import { replyLost } from './profileImport.js'

/** 提交没收到回复时隔多久查一次、一共查多久（要比后台检查的约半分钟长）；wait = 读一次提交记录最多等多久 */
export const LOST_POLL = { ms: 5000, total: 40000, wait: 10000 }
/** 通过 / 驳回没收到回复时查结果：这两个请求很快，查十来秒就够 */
export const DECIDE_POLL = { ms: 2000, total: 12000, wait: 5000 }
export const noReply = (e) => replyLost(e) && e?.code !== 'service_unavailable'

/** 开关只认 /api/admin/me 的 features.model_review === true */
export const reviewOn = (me) => agentModelsOn(me) && me?.features?.model_review === true
export const SUB_STATUS = { need_fix: '检查没过', pending: '待审核', approved: '已通过', rejected: '被驳回', withdrawn: '已撤回' }
export const SUB_TONE = { need_fix: 'destructive', pending: 'warning', approved: 'success', rejected: 'destructive', withdrawn: 'none' }
/** 审核列表的页签 → status 参数 */
export const REVIEW_TABS = [['pending', '待审核'], ['approved', '已通过'], ['rejected', '已驳回'], ['all', '全部']]
const fmt = (n, full) => (n == null ? '—' : String(full ? +n : Math.abs(n) >= 1 ? +(+n).toFixed(4) : +(+n).toPrecision(6)))   // 整数位都留着；超量程的原样显示，免得看着和量程一样
/** 一个测点的实测结果 → 一行要显示的字 */
export const pointRow = (p) => ({ key: p.key, ratio: `${Math.floor(p.ratio * 1000) / 10}%`, seen: p.min == null ? '没有好数据' : `${fmt(p.min, p.in_range === false)} 到 ${fmt(p.max, p.in_range === false)}`,
  range: Array.isArray(p.range) ? `${fmt(p.range[0], true)} 到 ${fmt(p.range[1], true)}` : '没写', out: p.in_range === false, bad: p.bad_ratio > 0 ? `${Math.ceil(p.bad_ratio * 1000) / 10}%` : '' })
export const proofOf = (p) => (p.verified ? ['已实测', 'success'] : p.incomplete ? ['没查完', 'warning'] : ['未实测', 'warning'])
export const subTime = (t) => (t ? new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '')
/** 这几个接口的报错原话就是给人看的中文，不走 errText 按关键词的翻译（型号号里的「50」会被误翻成「上限」）；422 拼出来的字段名去掉 */
export function reviewErrText(e, lost = '没收到服务器的回复，可能已经办成了，请刷新页面看一下再试') {
  if (e?.status === 401) return '登录已过期，请刷新页面重新登录'
  if (e?.status === 503 && e.code === 'service_unavailable') return e.detail
  if (replyLost(e)) return lost
  return (typeof e.detail === 'string' && e.detail || e.message || '请求失败').replace(/(^|；)[a-z_.[\]\d]+: /g, '$1')
}
