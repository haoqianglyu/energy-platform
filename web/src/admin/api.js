// 管理平台接口（newco/api_admin.py）。本地开发可切到模拟数据：localStorage['newco.adminMock'] = '1'
// （线上还没部署第 5 段接口时用；写操作也在内存里模拟，不发请求）。
import { me } from './me.js'
import { todayBJ } from '@/lib/listing.js'
import { noteServerDate } from '@/lib/fresh.js'

const BASE = import.meta.env.VITE_API_BASE || '/api'
const useMock = () => import.meta.env.DEV && typeof localStorage !== 'undefined' && localStorage.getItem('newco.adminMock') === '1'

export class ApiError extends Error {
  // items = 422 的原始 detail 数组（例如 window_too_long 的 max_s）；detail 统一是一句话；
  // totalMeters = 409 multi_total_confirm 响应顶层的 total_meters（现有在用总表的位号）；info = detail 是对象时的原样（如 409 draft_conflict 的 {by, at}）
  constructor(status, detail, code, items, totalMeters, info) {
    super(typeof detail === 'string' ? detail : `HTTP ${status}`); this.status = status; this.detail = detail; this.code = code; this.items = items; this.totalMeters = totalMeters; this.info = info
  }
}
const detailText = (json, status) => (typeof json?.detail === 'string' ? json.detail : Array.isArray(json?.detail) ? json.detail.map((x) => (typeof x === 'string' ? x : `${(x.loc || []).slice(1).join('.')}: ${x.msg}`)).join('；') : `HTTP ${status}`)
const detailItems = (json) => (Array.isArray(json?.detail) ? json.detail : undefined)
const detailInfo = (json) => (json?.detail && typeof json.detail === 'object' && !Array.isArray(json.detail) ? json.detail : undefined)

// 批量粘贴规格 422 的逐行问题在响应顶层 rows（和 detail、code 并列，P2-01b）
const withRows = (e, json) => { if (Array.isArray(json?.rows)) e.rows = json.rows; return e }
async function req(method, path, body, signal) {
  if (useMock()) {
    const { mockAdmin } = await import('../api/mock.js')
    await new Promise((r) => setTimeout(r, 120))
    const r = mockAdmin(method, path, body && JSON.parse(JSON.stringify(body)), me.value)
    if (r.status >= 400) throw withRows(new ApiError(r.status, detailText(r.json, r.status), r.json.code, detailItems(r.json), r.json.total_meters, detailInfo(r.json)), r.json)
    return r.json
  }
  const sentAt = Date.now()
  const res = await fetch(BASE + path, {
    method, credentials: 'same-origin',
    headers: { Accept: 'application/json', ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
    body: body !== undefined ? JSON.stringify(body) : undefined, signal,
  })
  noteServerDate(res.headers, sentAt)
  const json = (res.headers.get('content-type') || '').includes('json') ? await res.json().catch(() => null) : null
  if (!res.ok) {
    const e = withRows(new ApiError(res.status, detailText(json, res.status), json?.code, detailItems(json), json?.total_meters, detailInfo(json)), json)
    e.retryAfter = res.headers.get('retry-after')   // 429 / 503 时服务端让等多久（秒数或 HTTP 日期）；孪生编辑器的自动重试会照着等
    throw e
  }
  return json
}

// 生成 / 重置开通包：响应是 zip（明文密码只在这一次），不走 req 的 JSON 解析。返回 { blob, filename, action, brokerSync }
async function gatewayCredentials(gid, confirm_id) {
  if (useMock()) throw new ApiError(501, '模拟数据下不能生成开通包', 'mock')
  const res = await fetch(`${BASE}/admin/gateways/${gid}/credentials`, { method: 'POST', credentials: 'same-origin',
    headers: { Accept: 'application/zip, application/json', 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm_id }) })
  if (!res.ok) {
    const j = await res.json().catch(() => null)
    throw new ApiError(res.status, typeof j?.detail === 'string' ? j.detail : `HTTP ${res.status}`, j?.code)
  }
  const cd = res.headers.get('content-disposition') || ''
  return { blob: await res.blob(), filename: (cd.match(/filename="?([^";]+)"?/) || [])[1] || `${gid}-provision.zip`,
    action: res.headers.get('x-credential-action'), brokerSync: res.headers.get('x-broker-sync') }
}

// 点表 AI 导入上传：请求体就是文件字节（不用 multipart），参数都在查询串里。confirm=true = 用户已勾选「会发给大模型」
async function uploadProfileImport(params, file) {
  const path = `/admin/profile-imports?${qs({ ...params, confirm: true })}`
  if (useMock()) return req('POST', path, { size: file.size })
  const res = await fetch(BASE + path, { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'Content-Type': 'application/octet-stream' }, body: file })
  const json = await res.json().catch(() => null)
  if (!res.ok) throw new ApiError(res.status, detailText(json, res.status), json?.code, detailItems(json))
  if (!json?.id) throw new ApiError(0, '回复没收全')   // 201 到了、正文断在半路：已经建了任务，按「没收到回复」处理，不能当成功也不能让人直接重传
  return json
}

// 上传网关程序包：请求体就是文件字节。用 XHR 是为了显示进度
function uploadOtaArtifact(rid, sha256, file, onProgress, signal) {
  const path = `/admin/ota/releases/${rid}/artifacts/${sha256}`
  if (useMock()) return req('PUT', path, {}).then((r) => { onProgress?.(100); return r })
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest()
    x.open('PUT', BASE + path)
    x.setRequestHeader('Accept', 'application/json')
    x.setRequestHeader('Content-Type', 'application/octet-stream')
    x.upload.onprogress = (e) => { if (e.lengthComputable) onProgress?.(Math.floor((e.loaded / e.total) * 100)) }
    signal?.addEventListener('abort', () => x.abort(), { once: true })
    x.onerror = x.ontimeout = x.onabort = () => reject(new ApiError(0, '回复没收全'))
    x.onload = () => {
      let json = null
      try { json = JSON.parse(x.responseText) } catch { /* 不是 JSON 按状态码报 */ }
      if (x.status >= 200 && x.status < 300 && json?.uploaded) resolve(json)
      else reject(new ApiError(x.status >= 300 ? x.status : 0, detailText(json, x.status), json?.code))
    }
    x.send(file)
  })
}

const qs = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v != null && v !== '')).toString()
export const api = {
  agents: (params = {}) => req('GET', `/admin/agents?${qs(params)}`),   // 页码分页 {items, page, page_size, total, facets?, summary?}；下拉用 view=brief
  agent: (id) => req('GET', `/admin/agents/${id}`),
  createAgent: (b) => req('POST', '/admin/agents', b),
  updateAgent: (id, b) => req('PATCH', `/admin/agents/${id}`, b),
  setAgentStatus: (id, on, confirm) => req('POST', `/admin/agents/${id}/${on ? 'enable' : 'disable'}`, { confirm }),
  createAgentUser: (id, b) => req('POST', `/admin/agents/${id}/users`, b),
  users: (params = {}) => req('GET', `/admin/users?${qs(params)}`),     // 按账号分页 {items, page, page_size, total, facets?, total_all?, role_names, ...}
  createUser: (b) => req('POST', '/admin/users', b),
  addGrant: (uid, b) => req('POST', `/admin/users/${uid}/grants`, b),
  updateGrant: (gid, expires_at) => req('PATCH', `/admin/grants/${gid}`, { expires_at }),
  revokeGrant: (gid, confirm) => req('POST', `/admin/grants/${gid}/revoke`, { confirm }),
  setUserStatus: (uid, on, confirm) => req('POST', `/admin/users/${uid}/${on ? 'enable' : 'disable'}`, { confirm }),
  resetPassword: (uid, confirm, password) => req('POST', `/admin/users/${uid}/reset-password`, { confirm, password }),
  devices: (params = {}) => req('GET', `/admin/devices?${qs(params)}`),   // 页码分页 {items, page, page_size, total, facets?}
  gateways: (params = {}) => req('GET', `/admin/gateways?${qs(params)}`),   // 页码分页 {items, page, page_size, total, counts, stale_s}；counts 不受 status / q 影响
  overview: () => req('GET', '/admin/overview'),
  systemStatus: () => req('GET', '/admin/system/status'),   // 平台自检，只给平台管理员
  setRetention: (id, days, confirm) => req('PATCH', `/admin/projects/${id}/retention`, { days, confirm }),
  setAddress: (id, address, cityCode) => req('PATCH', `/admin/projects/${id}/address`, { address, city_code: cityCode }),   // 改项目地址（开关 ADMIN_STATION_ADDRESS_EDIT）
  setProjectName: (id, name) => req('PATCH', `/admin/projects/${id}/name`, { name }),   // 改项目名称（权限、开关同改地址）
  stations: () => req('GET', '/stations').then((r) => r.stations || []),
  stationsBrief: (params = {}) => req('GET', `/stations?${qs({ ...params, view: 'brief' })}`).then((r) => r.items || []),   // 下拉用 {id, code, name, tenant}
  applications: (params = {}) => req('GET', `/admin/applications?${qs(params)}`),   // 页码分页 {items, page, page_size, total, facets?, summary?}
  application: (id) => req('GET', `/admin/applications/${id}`),
  submitApplication: (b) => req('POST', '/admin/applications', b),
  resolveCity: (address) => req('GET', `/admin/applications/resolve-city?${qs({ address })}`).then((r) => r.city_code || null),   // 地址 → 市码（P1-04，解析只在后端）
  withdrawApplication: (id) => req('POST', `/admin/applications/${id}/withdraw`, {}),
  approveApplication: (id, comment, license_starts_on, license_ends_on) => req('POST', `/admin/applications/${id}/approve`, { comment, license_starts_on, license_ends_on }),
  licenses: (params = {}) => req('GET', `/admin/licenses?${qs(params)}`),   // 页码分页 {items, page, page_size, total, enforced, today, facets?}
  projectLicense: (id) => req('GET', `/admin/projects/${id}/license`),
  renewLicense: (id, b) => req('POST', `/admin/projects/${id}/license/renew`, b),
  setLicenseEnd: (id, b) => req('POST', `/admin/projects/${id}/license/end-date`, b),
  setLicenseProducts: (id, b) => req('POST', `/admin/projects/${id}/license/products`, b),   // 改开通模块（加购 / 减购，P1-11）：{products, note?, confirm: 站码}，起止日期沿用当前
  rejectApplication: (id, comment, confirm) => req('POST', `/admin/applications/${id}/reject`, { comment, confirm }),
  projects: (params = {}) => req('GET', `/admin/projects?${qs(params)}`),   // 页码分页 {items, page, page_size, total, facets?}；下拉用 view=brief
  project: (id) => req('GET', `/admin/projects/${id}`),
  changeProjectAgent: (id, agentId, confirm) => req('POST', `/admin/projects/${id}/agent`, { agent_id: agentId, confirm }),
  signProject: (id, b) => req('POST', `/admin/projects/${id}/sign`, b),         // 标记已签合同（P1-07）：{contract_no, signed_on, license_starts_on, license_ends_on, products?, confirm: 站码}
  deliverProject: (id, b) => req('POST', `/admin/projects/${id}/deliver`, b),   // 标记已交付：{delivered_on, confirm: 站码}；没网关在线响应带 warning，不拦
  audit: (params, opts) => req('GET', `/admin/audit?${qs(params)}`, undefined, opts?.signal),
  assetEvents: (id, params) => req('GET', `/admin/assets/${id}/events?${qs(params)}`),
  // 设备库（/api/admin/assets*，二期第 3 / 4 段）
  assets: (params = {}) => req('GET', `/admin/assets?${qs(params)}`),
  asset: (id) => req('GET', `/admin/assets/${id}`),
  createAsset: (b) => req('POST', '/admin/assets', b),
  importAssets: (b) => req('POST', '/admin/assets/import', b),
  allocateAssets: (asset_ids, agent_id) => req('POST', '/admin/assets/allocate', { asset_ids, agent_id, confirm: true }),
  recallAssets: (asset_ids) => req('POST', '/admin/assets/recall', { asset_ids, confirm: true }),
  repairAsset: (id, note) => req('POST', `/admin/assets/${id}/repair`, { note }),
  returnAsset: (id, note) => req('POST', `/admin/assets/${id}/return`, { note }),
  scrapAsset: (id, reason, confirm_sn) => req('POST', `/admin/assets/${id}/scrap`, { reason, confirm_sn }),
  // 型号库（/api/admin/models*，第 2 段）
  // 站房类型字典（P7，/api/admin/station-types）：服务商只拿到启用的
  stationTypes: () => req('GET', '/admin/station-types').then((r) => r.items),
  createStationType: (b) => req('POST', '/admin/station-types', b),
  updateStationType: (code, b) => req('PATCH', `/admin/station-types/${code}`, b),
  setStationTypeStatus: (code, on) => req('POST', `/admin/station-types/${code}/${on ? 'enable' : 'disable'}`),
  modelCategories: () => req('GET', '/admin/models/categories').then((r) => r.items),
  createCategory: (b) => req('POST', '/admin/models/categories', b),
  updateCategory: (code, b) => req('PATCH', `/admin/models/categories/${code}`, b),
  deleteCategory: (code) => req('DELETE', `/admin/models/categories/${code}`),
  modelBrands: () => req('GET', '/admin/models/brands').then((r) => r.items),
  createBrand: (b) => req('POST', '/admin/models/brands', b),
  updateBrand: (id, b) => req('PATCH', `/admin/models/brands/${id}`, b),
  deleteBrand: (id) => req('DELETE', `/admin/models/brands/${id}`),
  twinTemplates: () => req('GET', '/admin/models/twin-templates').then((r) => r.items),   // [{name, label, type}]，型号的 3D 图元下拉
  models: (params = {}) => req('GET', `/admin/models?${qs(params)}`),   // 页码分页 {items, page, page_size, total, facets?}
  model: (id) => req('GET', `/admin/models/${id}`),
  createModel: (b) => req('POST', '/admin/models', b),
  updateModel: (id, b) => req('PATCH', `/admin/models/${id}`, b),
  createVariant: (id, b) => req('POST', `/admin/models/${id}/variants`, b),
  updateVariant: (id, vid, b) => req('PATCH', `/admin/models/${id}/variants/${vid}`, b),
  // 型号提交公共库和审核（P2-09 / P2-10，开关 MODEL_REVIEW，关时 404）
  submitModel: (id) => req('POST', `/admin/models/${id}/submissions`, { confirm: true }),   // 要取一天的实测数据，最长约半分钟；没过也是 201，status = need_fix
  withdrawSubmission: (sid) => req('POST', `/admin/model-submissions/${sid}/withdraw`, { confirm: true }),
  modelSubmissions: (params = {}, opts) => req('GET', `/admin/model-submissions?${qs(params)}`, undefined, opts?.signal),   // 页码分页，新在前；服务商只有自己的
  modelSubmission: (id, { brand_id, signal } = {}) => req('GET', `/admin/model-submissions/${id}?${qs({ brand_id })}`, undefined, signal),   // 审核详情，只给平台；brand_id = 打算并入的品牌，按它找相近型号
  approveSubmission: (id, b) => req('POST', `/admin/model-submissions/${id}/approve`, { confirm: true, ...b }),   // {brand?: publish | merge, brand_id?, comment?}
  rejectSubmission: (id, comment) => req('POST', `/admin/model-submissions/${id}/reject`, { confirm: true, comment }),
  copyModel: (id, model_no) => req('POST', `/admin/models/${id}/copy`, model_no ? { model_no } : {}),
  // 规格（P2-01b，开关 MODEL_SPEC，关时 404）：读 = 平台 / 服务商管理员（服务商只看启用的），写只给平台管理员
  specs: (id) => req('GET', `/admin/models/${id}/specs`).then((r) => r.items),
  createSpec: (id, b) => req('POST', `/admin/models/${id}/specs`, b),
  updateSpec: (id, sid, b) => req('PATCH', `/admin/models/${id}/specs/${sid}`, b),   // 只改后缀时完整型号不重拼：要改一起传 model_no
  batchSpecs: (id, items) => req('POST', `/admin/models/${id}/specs/batch`, { items }).then((r) => r.items),   // 422 时 e.rows = [{row, errors}]
  createProfile: (id, b) => req('POST', `/admin/models/${id}/profiles`, b),
  profilePlan: (b) => req('POST', '/admin/models/profile-plan', b),   // 点表上传预演：逐行校验 + 自动轮询块，只算不存（P1-20）
  publishProfile: (pid) => req('POST', `/admin/models/profiles/${pid}/publish`, { confirm: true }),
  // 点表 AI 导入（P2-30b，开关 PROFILE_AI_IMPORT，只给平台管理员）
  uploadProfileImport,
  profileImports: (params = {}) => req('GET', `/admin/profile-imports?${qs(params)}`),   // 不带抽取 / 整理结果
  profileImport: (id) => req('GET', `/admin/profile-imports/${id}`),   // 带抽出的全部文字，可能很大
  importReview: (id) => req('GET', `/admin/profile-imports/${id}/review`),
  reviewImport: (id, cells) => req('POST', `/admin/profile-imports/${id}/review`, { cells }),   // 改值 {row, field, v}；核对 {row, field, sig}
  reviewImportCard: (id, card) => req('POST', `/admin/profile-imports/${id}/review`, { card }),   // 整表字节序卡：{id, gsig, v}，v 为 null = 先空着
  saveImportDraft: (id, note) => req('POST', `/admin/profile-imports/${id}/draft`, { confirm: true, note }),
  cancelProfileImport: (id) => req('POST', `/admin/profile-imports/${id}/cancel`, { confirm: true }),
  retireProfile: (pid) => req('POST', `/admin/models/profiles/${pid}/retire`, { confirm: true }),
  // 项目设备配置（/api/admin/*，二期第 7 / 8 段；PROJECT_DEVICE_CONFIG 关时 404，客户侧 403）
  gatewayConfig: (gid) => req('GET', `/admin/gateways/${gid}/device-config`),
  configDevices: (sid, params = {}) => req('GET', `/admin/projects/${sid}/config-devices?${qs(params)}`),   // 页码分页
  assignDevice: (sid, b) => req('POST', `/admin/projects/${sid}/config-devices`, b),
  updateConfigDevice: (id, b) => req('PATCH', `/admin/config-devices/${id}`, b),
  removeConfigDevice: (id, confirm, reason = '') => req('POST', `/admin/config-devices/${id}/remove`, { confirm, reason }),
  // 移回项目：b = { bus?, conn?, asset_id?, reason? }；返回设备对象 + config_pending（true = 还要提交版本并下发）
  restoreConfigDevice: (id, b = {}) => req('POST', `/admin/config-devices/${id}/restore`, b),
  // 更换硬件：b = { model: {model_id, spec_id?, ownership} | asset_id, spec_id?, old_to, reason? }；同步型号参数：rated = 页面上看到的 spec_update.rated（开关 MODEL_SPEC）
  replaceConfigDevice: (id, b) => req('POST', `/admin/config-devices/${id}/replace`, b),
  syncDeviceSpec: (id, rated) => req('POST', `/admin/config-devices/${id}/sync-spec`, { rated }),
  // 设备别名（P2-11a 接口，P2-11c 前端；AI_CHAT 关时 404）：{device_id, items:[{id, alias, source: manual|learned, created_at}]}
  deviceAliases: (sid, did) => req('GET', `/admin/projects/${sid}/devices/${did}/aliases`),
  addDeviceAlias: (sid, did, alias) => req('POST', `/admin/projects/${sid}/devices/${did}/aliases`, { alias }),   // 409 already_exists / limit_reached，422 validation_failed
  deleteDeviceAlias: (sid, did, aliasId) => req('DELETE', `/admin/projects/${sid}/devices/${did}/aliases/${aliasId}`),
  // 用电分类（P1-13 / P1-14；ENERGY_CONFIG 关时 404，客户侧 403）
  energyCategories: () => req('GET', '/admin/energy-categories'),
  updateEnergyCategory: (code, b) => req('PATCH', `/admin/energy-categories/${code}`, b),
  createPresetSubitem: (code, b) => req('POST', `/admin/energy-categories/${code}/subitems`, b),
  updatePresetSubitem: (id, b) => req('PATCH', `/admin/energy-subitems/${id}`, b),
  energyMeters: (sid) => req('GET', `/admin/projects/${sid}/energy-meters`),
  updateEnergyMeter: (sid, did, b) => req('PATCH', `/admin/projects/${sid}/energy-meters/${did}`, b),
  batchEnergyMeters: (sid, b) => req('PATCH', `/admin/projects/${sid}/energy-meters`, b),
  energyAreas: (sid) => req('GET', `/admin/projects/${sid}/areas`),
  createEnergyArea: (sid, b) => req('POST', `/admin/projects/${sid}/areas`, b),
  updateEnergyArea: (sid, id, b) => req('PATCH', `/admin/projects/${sid}/areas/${id}`, b),
  deleteEnergyArea: (sid, id) => req('DELETE', `/admin/projects/${sid}/areas/${id}`),
  energySubitems: (sid) => req('GET', `/admin/projects/${sid}/energy-subitems`),
  createEnergySubitem: (sid, b) => req('POST', `/admin/projects/${sid}/energy-subitems`, b),
  gatewayConfigs: (gid, params = {}) => req('GET', `/admin/gateways/${gid}/configs?${qs(params)}`),   // 页码分页，新在前
  gatewayConfigAt: (gid, seq) => req('GET', `/admin/gateways/${gid}/configs/${seq}`),
  gatewayRejects: (gid, params = {}) => req('GET', `/admin/gateways/${gid}/rejects?${qs(params)}`),   // 游标分页 {items, page_size, next_cursor, enforce}，最近在前
  submitGatewayConfig: (gid, note) => req('POST', `/admin/gateways/${gid}/configs`, { note }),
  // 网关登记 / 凭据 / 下发（二期第 13 段前端；接口见 api_admin_gateways.py、api_admin_configpush.py）
  gateway: (gid) => req('GET', `/admin/gateways/${gid}`),
  registerGateway: (b) => req('POST', '/admin/gateways', b),
  gatewayProvisions: (params = {}) => req('GET', `/admin/gateway-provisions?${qs(params)}`),   // 开通包清单（开关 GATEWAY_PROVISION）：页码分页，另有 counts（各状态台数）、mqtt_db_auth
  revokeGatewayCredentials: (gid, confirm_id) => req('POST', `/admin/gateways/${gid}/credentials/revoke`, { confirm_id }),
  disableGateway: (gid, confirm_id) => req('POST', `/admin/gateways/${gid}/disable`, { confirm_id }),
  enableGateway: (gid, confirm_id) => req('POST', `/admin/gateways/${gid}/enable`, { confirm_id }),
  configPush: (gid) => req('GET', `/admin/gateways/${gid}/config-push`),
  pushConfig: (gid, confirm) => req('POST', `/admin/gateways/${gid}/config-push`, { confirm }),
  setLowFreq: (gid, period_s) => req('POST', `/admin/gateways/${gid}/low-freq`, { period_s }),   // 低频网关登记周期（UC100_SPLIT），null = 取消
  setConfigSource: (gid, config_source, confirm_id) => req('POST', `/admin/gateways/${gid}/config-source`, { confirm_id, config_source }),
  rollbackConfig: (gid, to_seq, confirm) => req('POST', `/admin/gateways/${gid}/config-rollback`, { to_seq, confirm }),
  gatewayCredentials,
  // 告警中心（二期第 18 段；接口见 api_admin_alarms.py）
  alarms: (params = {}, opts) => req('GET', `/admin/alarms?${qs(params)}`, undefined, opts?.signal),   // 游标分页 {items, page_size, next_cursor, total?, total_capped?}
  alarmCounts: () => req('GET', '/admin/alarm-counts'),   // {open, active, unacked, critical, mine}
  alarm: (id) => req('GET', `/admin/alarms/${encodeURIComponent(id)}`),   // 详情 + 时间线 + 生效窗口 + 前后链（PR-I）
  // 处置（PR-J）：确认幂等；指派只收候选人（422 invalid_assignee），null = 取消指派；备注 1–1000 字；关闭只对已恢复的（409 alarm_active / alarm_closed）
  ackAlarm: (id) => req('POST', `/admin/alarms/${encodeURIComponent(id)}/ack`),
  alarmAssignees: (id) => req('GET', `/admin/alarms/${encodeURIComponent(id)}/assignees`).then((r) => r.items || []),   // [{id, login, display_name, role}]
  assignAlarm: (id, assignee_id) => req('POST', `/admin/alarms/${encodeURIComponent(id)}/assign`, { assignee_id }),
  noteAlarm: (id, text) => req('POST', `/admin/alarms/${encodeURIComponent(id)}/notes`, { text }),
  closeAlarm: (id, reason, note) => req('POST', `/admin/alarms/${encodeURIComponent(id)}/close`, { reason, ...(note ? { note } : {}) }),
  // 维护窗口（PR-K）：页码分页；新建带 alarm_id = 从告警上快捷屏蔽（站和设备取自告警，不另带）；422 window_too_long（detail[0].max_s）；提前结束 409 window_ended
  maintenanceWindows: (params = {}, opts) => req('GET', `/admin/maintenance-windows?${qs(params)}`, undefined, opts?.signal),   // {items, page, page_size, total}
  createWindow: (b) => req('POST', '/admin/maintenance-windows', b),
  endWindow: (id) => req('POST', `/admin/maintenance-windows/${encodeURIComponent(id)}/end`),
  // 自动化规则（自动化 A 期 R6；接口见 newco/api_admin_rules.py、api_admin_rule_versions.py）
  rules: (sid, params = {}, opts) => req('GET', `/admin/projects/${sid}/automation/rules?${qs(params)}`, undefined, opts?.signal),   // {items, page, page_size, total, counts, can_edit, judging, judged_at}
  rule: (sid, rid) => req('GET', `/admin/projects/${sid}/automation/rules/${rid}`),
  ruleLibrary: (sid) => req('GET', `/admin/projects/${sid}/automation/library`),   // {devices: [{id, code, name, states, points: [{key, name, unit, range, interval_s}]}]}
  createRule: (sid, name, content) => req('POST', `/admin/projects/${sid}/automation/rules`, { name, content }),
  renameRule: (sid, rid, name) => req('PATCH', `/admin/projects/${sid}/automation/rules/${rid}`, { name }),
  saveRuleDraft: (sid, rid, draft_rev, content) => req('PUT', `/admin/projects/${sid}/automation/rules/${rid}/draft`, { draft_rev, content }),   // {rev, content, sentence, issues, by, at, base_seq}；409 用 draftConflict(e)
  discardRuleDraft: (sid, rid, draft_rev) => req('DELETE', `/admin/projects/${sid}/automation/rules/${rid}/draft?${qs({ draft_rev })}`),   // → 规则（回到现行版本）
  deleteRule: (sid, rid, draft_rev) => req('DELETE', `/admin/projects/${sid}/automation/rules/${rid}?${qs({ draft_rev })}`),   // 只删得掉从没发布过的
  publishRule: (sid, rid, draft_rev, seen, note) => req('POST', `/admin/projects/${sid}/automation/rules/${rid}/publish`, { draft_rev, seen_status: seen.status, seen_seq: seen.seq, note }),   // seen = 用户看到的那条规则，状态或版本变了 → 409 state_changed。 {seq, summary, issues, rule}；422 rule_invalid 的问题在 e.items
  disableRule: (sid, rid, reason) => req('POST', `/admin/projects/${sid}/automation/rules/${rid}/disable`, { reason }),   // {ended, rule}
  ruleVersions: (sid, rid, params = {}, opts) => req('GET', `/admin/projects/${sid}/automation/rules/${rid}/versions?${qs(params)}`, undefined, opts?.signal),
  ruleVersion: (sid, rid, seq) => req('GET', `/admin/projects/${sid}/automation/rules/${rid}/versions/${seq}`),   // 多带 parts、extras、current_seq、changes（换成它会改什么）、issues
  rollbackRule: (sid, rid, seq, seen) => req('POST', `/admin/projects/${sid}/automation/rules/${rid}/rollback`, { seq, seen_status: seen.status, seen_seq: seen.seq }),   // seen 同发布：对不上 409 state_changed
  ruleRuns: (sid, rid, params = {}, opts) => req('GET', `/admin/projects/${sid}/automation/rules/${rid}/runs?${qs(params)}`, undefined, opts?.signal),
  enableRule: (sid, rid) => req('POST', `/admin/projects/${sid}/automation/rules/${rid}/enable`),
  // 孪生图页签（组态孪生图 PR-6；接口见 newco/api_admin_twin.py）。src = { source } 或 { seq }；写操作都带 draft_rev（409 draft_conflict）
  twin: (sid) => req('GET', `/admin/projects/${sid}/twin`),
  twinPreview: (sid, src) => req('GET', `/admin/projects/${sid}/twin/preview?${qs(src)}`),
  twinVersions: (sid, params = {}) => req('GET', `/admin/projects/${sid}/twin/versions?${qs(params)}`),
  twinExport: (sid, src) => req('GET', `/admin/projects/${sid}/twin/export?${qs(src)}`),
  twinConvert: (sid, b) => req('POST', `/admin/projects/${sid}/twin/convert`, b),   // {draft_rev}：手画的图转成可编辑的草稿
  twinImport: (sid, b) => req('POST', `/admin/projects/${sid}/twin/import`, b),   // {draft_rev, content, check_only?}
  twinDiscard: (sid, draft_rev) => req('DELETE', `/admin/projects/${sid}/twin/draft?${qs({ draft_rev })}`),
  twinPublish: (sid, b) => req('POST', `/admin/projects/${sid}/twin/publish`, b),   // {draft_rev, note?}
  // 编辑器（编辑器设计 §3.6）：读草稿 → {draft_rev, mode, content | null, by, at, base_seq}，draft_rev 没草稿也照给；
  // 存草稿（整份替换，编辑器只存改动层）→ {draft_rev, at}。409 用 draftConflict(e) 取对方信息，413 内容超 512 KB，422 格式不对
  twinSuggest: (sid) => req('POST', `/admin/projects/${sid}/twin/suggest`, {}),   // G4：让 AI 提建议（建任务，开关 TWIN_AI_SUGGEST）
  twinSuggestGet: (sid, id) => req('GET', `/admin/projects/${sid}/twin/suggest/${id}`),
  twinLibrary: (sid) => req('GET', `/admin/projects/${sid}/twin/library`),   // F0：图元模板清单 + 本站测点（编辑器左栏设备库、绑点位）
  twinDraft: (sid) => req('GET', `/admin/projects/${sid}/twin/draft`),
  twinSaveDraft: (sid, draft_rev, content) => req('PUT', `/admin/projects/${sid}/twin/draft`, { draft_rev, mode: 'overlay', content }),
  twinRollback: (sid, seq, confirm) => req('POST', `/admin/projects/${sid}/twin/rollback`, { seq, confirm }),
  twinWithdraw: (sid, confirm) => req('POST', `/admin/projects/${sid}/twin/withdraw`, { confirm }),
  twinLive: (sid) => req('GET', `/stations/${sid}/twin/live`),   // 看板的实时读数（预览叠加用；取不到就只画结构）
  settings: () => req('GET', '/admin/settings'),
  saveSettings: (values) => req('PUT', '/admin/settings', { values, confirm: true }),
  aiChatUsage: (range) => req('GET', `/admin/ai/chat-usage?range=${range}`),
  supportContact: () => req('GET', '/admin/settings/public').then((r) => r.support),
  // 贴牌（P1-17 接口，P1-18 前端）：当前账号看到的品牌（station_id 可选）；服务商的品牌设置读写、三张图上传（PNG 的 base64）/ 删除
  currentBrand: (stationId) => req('GET', `/brand?${qs({ station_id: stationId })}`),
  agentBrand: (id) => req('GET', `/admin/agents/${id}/brand`),
  saveAgentBrand: (id, b) => req('PATCH', `/admin/agents/${id}/brand`, b),
  putBrandImage: (id, kind, png_base64) => req('PUT', `/admin/agents/${id}/brand/images/${kind}`, { png_base64 }),
  deleteBrandImage: (id, kind) => req('DELETE', `/admin/agents/${id}/brand/images/${kind}`),
  // 网关远程升级（开关 GATEWAY_OTA，关时 404；只给平台管理员）
  otaReleases: (params = {}) => req('GET', `/admin/ota/releases?${qs(params)}`),
  createOtaRelease: (b) => req('POST', '/admin/ota/releases', b),
  uploadOtaArtifact,
  yankOtaRelease: (id, b) => req('POST', `/admin/ota/releases/${id}/yank`, b),
  rollouts: (params = {}) => req('GET', `/admin/ota/rollouts?${qs(params)}`),
  previewRollout: (b) => req('POST', '/admin/ota/rollouts/preview', b),
  createRollout: (b) => req('POST', '/admin/ota/rollouts', b),
  rollout: (id) => req('GET', `/admin/ota/rollouts/${id}`),
  rolloutAct: (id, act, b) => req('POST', `/admin/ota/rollouts/${id}/${act}`, b),   // act = start / advance / pause / resume / cancel
  retryRolloutTarget: (id, gw, b) => req('POST', `/admin/ota/rollouts/${id}/targets/${gw}/retry`, b),
  reviewRolloutTarget: (id, gw, b) => req('POST', `/admin/ota/rollouts/${id}/targets/${gw}/reviewed`, b),
  gatewayOta: (id) => req('GET', `/admin/gateways/${id}/ota`),
  exportAudit,
}

/** 操作日志导出 CSV（GET /api/admin/audit/export）：拿到文件后触发浏览器下载；超限等错误抛 ApiError（detail 是后端原话） */
async function exportAudit(params) {
  const path = `/admin/audit/export?${qs(params)}`
  let blob, name = `操作日志-${todayBJ()}.csv`
  if (useMock()) {
    const { mockAdmin } = await import('../api/mock.js')
    const r = mockAdmin('GET', path, undefined, me.value)
    if (r.status >= 400) throw new ApiError(r.status, r.json.detail)
    blob = new Blob([r.text], { type: 'text/csv;charset=utf-8' })
  } else {
    const res = await fetch(BASE + path, { credentials: 'same-origin' })
    if (!res.ok) { const j = await res.json().catch(() => null); throw new ApiError(res.status, typeof j?.detail === 'string' ? j.detail : `HTTP ${res.status}`) }
    const cd = res.headers.get('content-disposition') || '', m = cd.match(/filename\*=UTF-8''([^;]+)/i) || cd.match(/filename="([^"]+)"/i)
    if (m) name = decodeURIComponent(m[1])
    blob = await res.blob()
  }
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(blob), download: name })
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}

/** 存草稿 / 发布 / 丢弃 / 导入的 409 draft_conflict：{ draft_rev: 库里最新的, by: 对方, at: 对方保存时间 }；不是冲突返回 null。
 *  「用我的覆盖」就带这个 draft_rev 再存一次（编辑器设计 §3.6） */
export function draftConflict(e) {
  if (e?.status !== 409 || e.code !== 'draft_conflict' || typeof e.info?.draft_rev !== 'number') return null
  return { draft_rev: e.info.draft_rev, by: e.info.by ?? null, at: e.info.at ?? null }
}

/** 把后端错误翻成一句中文（字段名前缀「credit_code: …」原样保留后半句） */
export function errText(e) {
  const d = e?.detail || e?.message || ''
  if (/station type|站房类型/.test(d)) return /already exists/.test(d) ? '站房类型编码已存在' : d   // 站房类型的报错原话就是中文，别被下面按关键词的翻译误伤
  if (e?.status === 409 && /credit_code/.test(d)) return '该统一社会信用代码已被其他服务商使用'
  if (e?.status === 409 && /code/.test(d)) return '服务商编码已存在'
  if (e?.status === 409 && /login/.test(d)) return '登录名已被占用'
  if (e?.status === 409 && /limit|上限|50/.test(d)) return '该项目的有效授权已达上限（50 条）'
  if (e?.status === 409 && /登记单|application is/.test(d)) return '这张登记单已被审核或撤回，请刷新'
  if (e?.status === 403) return '没有权限执行此操作'
  return d.replace(/^\w+: /, '') || '请求失败'
}
