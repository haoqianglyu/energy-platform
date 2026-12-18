// 管理平台菜单与能力判断（纯数据 / 纯函数，tests/admin-nav.test.mjs 覆盖）。
// 菜单和按钮只认 GET /api/admin/me 的 caps（后端 newco/authz.py ADMIN_CAPS），这里不写任何角色列表。
// caps[功能] = { access: 'rw' | 'ro' | 'none', scope: 'platform' | 'agent' | 'tenant' | 'station' | 'self' | null }
// 注意：这里的 agent = 服务商（agent_admin），与 AI 巡检（newco/agent/）无关。

export const NAV_GROUPS = [
  { label: '运营', items: [
    { name: 'overview', path: '/overview', title: '运营概览', icon: 'gauge', cap: 'overview', desc: '待处理事项与近 30 天运行趋势。' },
    { name: 'agents', path: '/agents', title: '服务商', icon: 'building', cap: 'agents', desc: '管理服务商及其名下项目与账号。', action: '新建服务商' },
    { name: 'projects', path: '/projects', title: '项目', icon: 'folder', cap: 'projects', desc: '项目登记、审核与归属。', action: '登记项目' },
    { name: 'users', path: '/users', title: '用户与权限', icon: 'users', cap: 'users', desc: '账号、角色与可见范围。', action: '新建账号' },
  ] },
  { label: '设备', items: [
    // 设备库菜单和列表页 P1-10 删掉（产品决策：设备库不管 SN，加设备直接选型号）；数据、接口和 registry 能力都留着，
    // 硬件详情（/hardware/:id）不进菜单，从项目设备列表和设备台账点资产编码进
    { name: 'devices', path: '/devices', title: '设备台账', icon: 'drive', cap: 'devices', desc: '设备台账（一期只读）。可按资产编码、铭牌序列号找一台硬件。' },
    { name: 'gateways', path: '/gateways', title: '网关状态', icon: 'router', cap: 'gateways', desc: '边缘网关在线状态（一期只读）。' },
    // 开通包（网关 MQTT 账号总清单）：只给平台，开关 GATEWAY_PROVISION 开时才有
    { name: 'gateway-provisions', path: '/gateway-provisions', title: '开通包', icon: 'package', cap: 'gateways', only: 'platform', feature: 'gateway_provision', desc: '每台网关的开通包：生成了没有、上线了没有，可以重置和作废。' },
    // 网关远程升级：只给平台，开关 GATEWAY_OTA 开时才有
    { name: 'gateway-ota', path: '/gateway-ota', title: '网关升级', icon: 'upload', cap: 'gateways', only: 'platform', feature: 'gateway_ota', desc: '给网关远程升级程序：上传版本，分批升级。' },
    { name: 'models', path: '/models', title: '型号库', icon: 'box', cap: 'models', desc: '设备类别、品牌、型号与点表版本；录入设备时按 类别 → 品牌 → 型号 选。' },
    // 型号审核（P2-10b）：只给平台，开关 MODEL_REVIEW 开时才有（feature = /api/admin/me 的 features 里的键）
    { name: 'model-reviews', path: '/model-reviews', title: '型号审核', icon: 'clipboard', cap: 'models', only: 'platform', feature: 'model_review', desc: '服务商提交到公共库的型号，审核通过后所有服务商都能用。' },
  ] },
  // 二期第 18 段：告警中心、维护窗口（PR-K）。两个能力六个角色都有读权限
  { label: '告警', items: [
    { name: 'alarms', path: '/alarms', title: '告警中心', icon: 'bell', cap: 'alarms', desc: '各项目的告警：未处理、触发中、未确认，以及维护窗口内触发的。' },
    { name: 'maintenance', path: '/maintenance', title: '维护窗口', icon: 'wrench', cap: 'maintenance', desc: '检修、调试期间屏蔽告警：窗口内新触发的告警照常记录，不计入未处理，到期自动恢复。' },
  ] },
  { label: '系统', items: [
    { name: 'logs', path: '/logs', title: '操作日志', icon: 'scroll', cap: 'audit', desc: '管理操作审计记录。' },
    { name: 'settings', path: '/settings', title: '平台设置', icon: 'settings', cap: 'settings', desc: '服务联系方式与平台运行参数。' },
    // 贴牌（P1-18）：服务商管理员改自己的牌子。平台管理员不进这个菜单，在服务商详情的「品牌」页签里开通 / 关闭、编辑（only = 只给这个范围）
    { name: 'brand', path: '/brand', title: '品牌设置', icon: 'palette', cap: 'brand', only: 'agent', desc: '你的客户登录后看到的名称、logo 和客服联系方式。' },
  ] },
]
export const NAV = NAV_GROUPS.flatMap((g) => g.items)

/** can(me, 功能, 'ro' | 'rw')：'ro' = 能看（rw 也算），'rw' = 能写 */
export const can = (me, feature, level = 'ro') => {
  const a = me?.caps?.[feature]?.access
  return level === 'rw' ? a === 'rw' : a === 'rw' || a === 'ro'
}
/** 能看到这个菜单：有能力，only（若有）和能力范围一致，feature（若有）的开关开着 */
export const canSee = (me, i) => can(me, i.cap) && (!i.feature || me?.features?.[i.feature] === true) && (!i.only || me?.caps?.[i.cap]?.scope === i.only)
export const visibleGroups = (me) => NAV_GROUPS.map((g) => ({ ...g, items: g.items.filter((i) => canSee(me, i)) })).filter((g) => g.items.length)
/** 落地页：能看到的第一个菜单；没有任何有效授权（scopes 空）或一个菜单都看不到 → /forbidden */
export const homePath = (me) => (me?.scopes?.length ? visibleGroups(me)[0]?.items[0]?.path : null) || '/forbidden'
export const roleLabel = (me) => me?.role_name || '无有效授权'

// 一条授权的简短范围名：服务商名 / 租户名 / 组织节点 / 站名
const short = (s) => {
  if (s.kind === 'platform') return '全部项目'
  if (s.kind === 'agent') return s.agent?.name || s.label
  if (s.kind === 'tenant') return s.label.replace(/（整个租户）$/, '')
  const tail = s.label.split(' / ').pop()
  return s.kind === 'org_unit' ? tail.replace(/（含下级）$/, '') : tail
}
/** 侧栏顶部的范围：最高角色的授权；多于一条时「A 等 N 个」 */
export const scopeLabel = (me) => {
  const ss = (me?.scopes || []).filter((s) => s.role === me.role)
  if (!ss.length) return ''
  const names = [...new Set(ss.map(short))]
  return names.length > 1 ? `${names[0]} 等 ${names.length} 个` : names[0]
}
