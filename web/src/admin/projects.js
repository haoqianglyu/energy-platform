// 项目 / 报备单的状态文字与配色（--ui-* token）
export const STATUS = { online: '运行', offline: '离线', pending: '接入中' }
export const TONE = { online: 'success', offline: 'destructive', pending: 'warning' }  // 加色稿状态色（徽标 / 状态卡）
export const dot = { online: 'bg-[var(--ui-success)]', offline: 'bg-destructive', pending: 'bg-[var(--ui-warning)]' }
export const APP_STATUS = { pending: '待审核', approved: '已通过', rejected: '已驳回', withdrawn: '已撤回' }
export const appDot = { pending: 'bg-[var(--ui-warning)]', approved: 'bg-[var(--ui-success)]', rejected: 'bg-destructive', withdrawn: 'bg-muted-foreground' }
/** 报备审核通过的提示：显示项目名称（12-04 强哥），没有名称才退回站码 */
export const approvedText = (r) => `已通过，已创建项目：${(r?.project_name || '').trim() || r?.station_code || ''}`
