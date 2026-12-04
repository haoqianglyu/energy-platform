// 设备台账 / 网关状态共用的显示口径（第 15 段）。一期只读：这里没有任何写操作。
export const GW_STATUS = { online: '在线', offline: '离线', pending: '接入中' }
// 网关抽屉按「数据上报」口径说（MQTT 连接另见「配置下发」区的「连接」行），免得和连接状态读成矛盾
export const GW_DATA = { online: '数据正常', offline: '数据中断', pending: '接入中' }
export const GW_DATA_ROW = { online: '正常', offline: '中断', pending: '接入中（还没有数据）' }
export const GW_TONE = { online: 'success', offline: 'destructive', pending: 'warning' }  // 加色稿状态色
export const GW_DOT = { online: 'bg-[var(--ui-success)]', offline: 'bg-destructive', pending: 'bg-[var(--ui-warning)]' }
/** 相对时间：「12 秒前」「3 分钟前」「5 小时前」「4 天前」；空 = 「从未」 */
export function ago(t, now = Date.now()) {
  if (!t) return '从未'
  const s = Math.max(0, Math.round((now - new Date(t).getTime()) / 1000))
  if (s < 60) return `${s} 秒前`
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`
  return `${Math.floor(s / 86400)} 天前`
}
/** 绝对时间（北京时间，到秒），给 title 和手机卡片用 */
export const stamp = (t) => (t ? new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }).replace(/\//g, '-') : '—')
/** 设备数据新鲜度：5 分钟内 = 正常；7 天内有过 = 中断；否则 = 无数据 */
export const freshness = (t, now = Date.now()) => (!t ? 'none' : now - new Date(t).getTime() < 300e3 ? 'fresh' : 'stale')
