// 服务联系方式（平台设置里维护，GET /api/admin/settings/public）。许可卡片、无授权页共用；四项都空 → 不显示。
import { ref } from 'vue'
import { api } from './api.js'

export const support = ref(null)
let pending = null
export function loadSupport(force = false) {
  if (!force && (support.value || pending)) return pending
  pending = api.supportContact().then((s) => (support.value = s)).catch(() => (support.value = { name: '', phone: '', email: '', hours: '' })).finally(() => { pending = null })
  return pending
}
export const setSupport = (s) => { support.value = s }
/** 一行文字（§17.2，许可卡片 / 无授权页 / 设置页预览共用）：「平台客服：称呼 电话 邮箱 · 服务时间」；四项全空 → '' */
export const supportLine = (s) => {
  if (!s) return ''
  const main = [s.name, s.phone, s.email].map((x) => (x || '').trim()).filter(Boolean).join(' ')
  const hours = (s.hours || '').trim()
  if (!main && !hours) return ''
  return '平台客服：' + [main, hours].filter(Boolean).join(' · ')
}
