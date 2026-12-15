// 操作日志页「类别」下拉的选项 [值, 名称]。inner = 平台 / 服务商侧。
const CATS = { user: '账号', grant: '授权', auth: '登录', project: '项目', agent: '服务商', license: '许可', alarm: '告警', tenant: '客户', settings: '平台设置', audit: '日志导出', model: '型号库', station_type: '站房类型' }
const CUSTOMER = ['user', 'grant', 'alarm', 'license']

/** 「通知渠道」只在开关 NOTIFY_CHANNELS 开时出（features.notify_channels === true）；客户侧只给能管渠道的角色，同后端 _notify_audit */
export function auditCats(me, inner) {
  const notify = me?.features?.notify_channels === true && (inner || me?.caps?.notify_channels?.access === 'rw')
  return [...Object.entries(CATS).filter(([k]) => inner || CUSTOMER.includes(k)), ...(notify ? [['notify', '通知渠道']] : [])]
}
