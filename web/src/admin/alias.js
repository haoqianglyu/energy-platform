// P2-11c：设备别名的纯函数（显隐、输入校验、查重、报错文案），规则照 newco/devalias.py；后端才是最终裁决。
import { canSeeDevcfg } from './devcfg.js'

export const ALIAS_MAX_LEN = 40, ALIAS_MAX_MANUAL = 20

/** 别名只给平台 / 服务商侧，且 AI_CHAT 开（me.features.ai_chat === true；关时整组接口 404） */
export const canSeeAlias = (me) => canSeeDevcfg(me) && me?.features?.ai_chat === true
/** 加 / 删要「设备台账」写能力（演示账号只读） */
export const canEditAlias = (me) => canSeeAlias(me) && me.caps.devices.access === 'rw'

/** 同 devalias.norm：全角转半角（含全角空格）→ 只把 ASCII A–Z 转小写 → 去首尾半角空格 */
export const aliasNorm = (s) => String(s ?? '').replace(/[！-～]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xFEE0))
  .replace(/　/g, ' ').replace(/[A-Z]/g, (c) => c.toLowerCase()).replace(/^ +| +$/g, '')

// Python str.strip() 去的空白（和 JS trim 不同：含 U+001C–001F、U+0085，不含 U+FEFF）；后端 devalias.clean 用的是它（Codex r1）
const PY_WS = '\\t\\n\\v\\f\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000'
const PY_STRIP = new RegExp(`^[${PY_WS}]+|[${PY_WS}]+$`, 'g')
export const pyStrip = (s) => s.replace(PY_STRIP, '')

/** 同 devalias.clean + 查重：返回 { value, error }，error 为空才能提交 */
export function checkAlias(raw, items = []) {
  const value = pyStrip(String(raw ?? ''))
  if (/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(value)) return { value, error: '别名不能含控制字符、换行或不可见的格式字符' }
  if (!aliasNorm(value)) return { value, error: '别名不能为空' }
  if ([...value].length > ALIAS_MAX_LEN) return { value, error: `别名最多 ${ALIAS_MAX_LEN} 个字` }
  const dup = items.find((x) => aliasNorm(x.alias) === aliasNorm(value))
  if (dup) return { value, error: `这台设备已有别名「${dup.alias}」，和「${value}」算同一个` }
  if (items.filter((x) => x.source === 'manual').length >= ALIAS_MAX_MANUAL) return { value, error: `每台设备最多 ${ALIAS_MAX_MANUAL} 个手工别名，先删掉不用的` }
  return { value, error: '' }
}

const CODE_TEXT = { already_exists: '这台设备已有同名的别名（全角 / 半角、大小写不同也算同名）', limit_reached: `每台设备最多 ${ALIAS_MAX_MANUAL} 个手工别名，先删掉不用的` }
/** 接口报错 → 一句中文；fallback = api.js 的 errText */
export function aliasErrText(e, fallback) {
  if (e?.status === 409 && CODE_TEXT[e.code]) return typeof e.detail === 'string' && /别名/.test(e.detail) ? e.detail : CODE_TEXT[e.code]
  if (e?.status === 404) return '设备或别名已不存在，或 AI 问询已关闭，请刷新'
  if (e?.status === 422 && typeof e.detail === 'string') return e.detail.replace(/^\w+: /, '')
  return fallback(e)
}
