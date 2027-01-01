// GET /api/admin/me 的缓存（菜单、守卫、按钮显隐都读这里）。与 auth.js 的 user 绑定：换账号 / 退出就重取。
import { ref } from 'vue'
import * as nav from './nav.js'

const BASE = import.meta.env.VITE_API_BASE || '/api'
export const me = ref(null)

/** 路由守卫用：u = auth.js 的 user（null = 未登录） */
export async function ensureMe(u) {
  if (!u) return (me.value = null)
  if (me.value && me.value.username === u.username) return me.value
  // 本地开发 + 模拟数据：localStorage['newco.adminMockRole'] = 'viewer' 等 → 用 tests/admin-me-fixtures.mjs 的样例（截图各角色用）
  const mockRole = import.meta.env.DEV && u.mock && localStorage.getItem('newco.adminMockRole')
  if (mockRole) { const { fixtureMe } = await import('../../tests/admin-me-fixtures.mjs'); return (me.value = withRules({ ...fixtureMe(mockRole), username: u.username, ...(mockFlag('newco.mockModelSpec') || mockFlag('newco.mockCategoryForms') || mockFlag('newco.mockAgentModels') ? { features: {
    ...(mockFlag('newco.mockModelReview') ? { model_review: true } : {}),    ...(mockFlag('newco.mockAgentModels') ? { agent_models: true } : {}), ...(mockFlag('newco.mockModelSpec') ? { model_spec: true } : {}), ...(mockFlag('newco.mockCategoryForms') ? { category_forms: true } : {}) } } : {}) })) }
  try {
    const res = await fetch(BASE + '/admin/me', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
    if (res.ok && (res.headers.get('content-type') || '').includes('json')) me.value = await res.json()
    else me.value = u.mock ? devMe(u) : { ...u, role: null, role_name: null, caps: {}, scopes: [] }
  } catch {
    me.value = u.mock ? devMe(u) : { ...u, role: null, role_name: null, caps: {}, scopes: [] }
  }
  return me.value
}
export const clearMe = () => { me.value = null }

/** 平台专属的写操作：角色是平台管理员，且该功能有写能力（Codex 必修：显隐统一看 can(f, 'rw')） */
export const canPlatformWrite = (feature) => me.value?.role === 'platform_admin' && can(feature, 'rw')
/** 组件里用：can('users', 'rw') */
export const can = (feature, level = 'ro') => nav.can(me.value, feature, level)

// 本地开发后端不可用时（auth.js devUser）：按平台管理员给全部能力。功能开关同后端缺省（PROJECT_STAGE_FLOW 关）；
// localStorage['newco.mockStageFlow'] = '1' 模拟开关打开（审核通过 = 跟进，截图 / 手机端检查用）；['newco.mockEnergy'] = '1' 模拟 ENERGY_CONFIG 开（用电分类，P1-14）；
// ['newco.mockModelSpec'] = '1' 模拟 MODEL_SPEC 开（系列 / 规格，P2-02；按角色模拟 newco.adminMockRole 时也认）
// ['newco.mockCategoryForms'] = '1' 模拟 CATEGORY_FORMS 开（按表单族分添加设备表单，P2-04a；mockModels.js 的类别和电表型号、mockDevcfg.js 的配入也读它）
// ['newco.mockAgentModels'] = '1' 模拟 AGENT_MODELS 开（服务商自己的型号和品牌，P2-07；假数据在 mockModels.js）
// ['newco.mockModelReview'] = '1' 模拟 MODEL_REVIEW 开（提交公共库、复制为我的型号，P2-10；要和 mockAgentModels 一起开，假数据在 mockReview.js）
// ['newco.mockAiChat'] = '1' 模拟 AI_CHAT 开（设备配置页签的「别名」，P2-11c；别名假数据在 mockDevcfg.js）
// ['newco.mockAiScope'] = '1' 模拟 AI_CHAT_SCOPE 开（平台设置「AI 问答用量」；假数据在 api/mockAiChat.js）
// ['newco.mockAddressEdit'] = '1' 模拟 ADMIN_STATION_ADDRESS_EDIT 开（项目详情「修改地址」「修改名称」）
// ['newco.mockAiImport'] = '1' 模拟 PROFILE_AI_IMPORT 开（型号详情「AI 导入」和任务页，P2-30b；假数据在 mockImport.js）
// ['newco.mockPointTypes'] = '1' 模拟 POINT_TYPES_EXT 开（点表上传认 uint32 / int32 和「位」列，P2-27b；假数据的上传预演 mockModels.js 也读它）
// ['newco.mockAutomation'] = '1' 模拟 AUTOMATION_RULES 开（项目详情「自动化」页签；假数据在 mockRules.js，按角色模拟时也认）
// ['newco.mockUc100'] = '1' 模拟 UC100_SPLIT 开（一个 UC100 接几块电表、低频网关登记；mockModels.js 的 DTSU666 多一个 UC100 用法）
// ['newco.mockOta'] = '1' 模拟 GATEWAY_OTA 开（网关升级页、网关抽屉「程序升级」；假数据在 mockOta.js）
const mockFlag = (k) => { try { return localStorage.getItem(k) === '1' } catch { return false } }
/** 按角色模拟时补上自动化：平台 / 服务商管理员可写，其余只读（authz.py ADMIN_CAPS） */
const withRules = (m) => (!mockFlag('newco.mockAutomation') ? m : { ...m, features: { ...m.features, automation: true },
  caps: { ...m.caps, automation: { access: ['platform_admin', 'agent_admin'].includes(m.role) ? 'rw' : 'ro', scope: m.caps.projects.scope } } })
const devMe = (u) => ({ ...u, role: 'platform_admin', role_name: '平台管理员（模拟）', customer_side: false,
  features: { project_device_config: true, project_stage_flow: mockFlag('newco.mockStageFlow'), energy_config: mockFlag('newco.mockEnergy'), model_spec: mockFlag('newco.mockModelSpec'),
    ...(mockFlag('newco.mockPointTypes') ? { point_types_ext: true } : {}), ...(mockFlag('newco.mockAiChat') ? { ai_chat: true } : {}), ...(mockFlag('newco.mockAiScope') ? { ai_chat_scope: true } : {}), ...(mockFlag('newco.mockCategoryForms') ? { category_forms: true } : {}),
    ...(mockFlag('newco.mockAgentModels') ? { agent_models: true } : {}), ...(mockFlag('newco.mockAiImport') ? { profile_ai_import: true } : {}), ...(mockFlag('newco.mockModelReview') ? { model_review: true } : {}),
    ...(mockFlag('newco.mockUc100') ? { uc100_split: true } : {}), ...(mockFlag('newco.mockOta') ? { gateway_ota: true } : {}), ...(mockFlag('newco.mockProvision') ? { gateway_provision: true } : {}), ...(mockFlag('newco.mockAutomation') ? { automation: true } : {}), ...(mockFlag('newco.mockAddressEdit') ? { station_address_edit: true } : {}) },   // P2-27b：同后端，关时不出现这个键
  scopes: [{ role: 'platform_admin', role_name: '平台管理员', kind: 'platform', label: '全部（整个平台）' }],
  // registry 不再对应菜单（P1-10 删了设备库菜单），硬件详情还要它，单独给；licenses 也不对应菜单，项目详情的许可卡片要它（P1-12 截图 / 手机端检查）
  caps: Object.fromEntries(nav.NAV.map((n) => [n.cap, { access: 'rw', scope: 'platform' }]).concat([['registry', { access: 'rw', scope: 'platform' }], ['licenses', { access: 'rw', scope: 'platform' }], ['twin_layout', { access: 'rw', scope: 'platform' }], ...(mockFlag('newco.mockAutomation') ? [['automation', { access: 'rw', scope: 'platform' }]] : []), ['account', { access: 'rw', scope: 'self' }]])) })
