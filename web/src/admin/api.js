// 管理平台接口（newco/api_admin.py）。本地开发可切到模拟数据：localStorage['newco.adminMock'] = '1'
// （线上还没部署第 5 段接口时用；写操作也在内存里模拟，不发请求）。
import { me } from './me.js'

const BASE = import.meta.env.VITE_API_BASE || '/api'
const useMock = () => import.meta.env.DEV && typeof localStorage !== 'undefined' && localStorage.getItem('newco.adminMock') === '1'

export class ApiError extends Error {
  constructor(status, detail) { super(typeof detail === 'string' ? detail : `HTTP ${status}`); this.status = status; this.detail = detail }
}

async function req(method, path, body) {
  if (useMock()) {
    const { mockAdmin } = await import('../api/mock.js')
    await new Promise((r) => setTimeout(r, 120))
    const r = mockAdmin(method, path, body && JSON.parse(JSON.stringify(body)), me.value)
    if (r.status >= 400) throw new ApiError(r.status, r.json.detail)
    return r.json
  }
  const res = await fetch(BASE + path, {
    method, credentials: 'same-origin',
    headers: { Accept: 'application/json', ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  const json = (res.headers.get('content-type') || '').includes('json') ? await res.json().catch(() => null) : null
  if (!res.ok) throw new ApiError(res.status, json?.detail && typeof json.detail === 'string' ? json.detail : `HTTP ${res.status}`)
  return json
}

const qs = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v != null && v !== '')).toString()
export const api = {
  agents: () => req('GET', '/admin/agents').then((r) => r.agents),
  agent: (id) => req('GET', `/admin/agents/${id}`),
  createAgent: (b) => req('POST', '/admin/agents', b),
  updateAgent: (id, b) => req('PATCH', `/admin/agents/${id}`, b),
  setAgentStatus: (id, on, confirm) => req('POST', `/admin/agents/${id}/${on ? 'enable' : 'disable'}`, { confirm }),
  createAgentUser: (id, b) => req('POST', `/admin/agents/${id}/users`, b),
  users: (stationId) => req('GET', `/admin/users${stationId ? `?station_id=${stationId}` : ''}`),
  createUser: (b) => req('POST', '/admin/users', b),
  addGrant: (uid, b) => req('POST', `/admin/users/${uid}/grants`, b),
  updateGrant: (gid, expires_at) => req('PATCH', `/admin/grants/${gid}`, { expires_at }),
  revokeGrant: (gid, confirm) => req('POST', `/admin/grants/${gid}/revoke`, { confirm }),
  setUserStatus: (uid, on, confirm) => req('POST', `/admin/users/${uid}/${on ? 'enable' : 'disable'}`, { confirm }),
  resetPassword: (uid, confirm, password) => req('POST', `/admin/users/${uid}/reset-password`, { confirm, password }),
  devices: (params = {}) => req('GET', `/admin/devices?${qs(params)}`).then((r) => r.devices),
  gateways: (params = {}) => req('GET', `/admin/gateways?${qs(params)}`),
  setRetention: (id, days, confirm) => req('PATCH', `/admin/projects/${id}/retention`, { days, confirm }),
  stations: () => req('GET', '/stations').then((r) => r.stations || []),
  applications: (params = {}) => req('GET', `/admin/applications?${qs(params)}`).then((r) => r.applications),
  application: (id) => req('GET', `/admin/applications/${id}`),
  submitApplication: (b) => req('POST', '/admin/applications', b),
  withdrawApplication: (id) => req('POST', `/admin/applications/${id}/withdraw`, {}),
  approveApplication: (id, comment, license_starts_on, license_ends_on) => req('POST', `/admin/applications/${id}/approve`, { comment, license_starts_on, license_ends_on }),
  licenses: () => req('GET', '/admin/licenses'),
  projectLicense: (id) => req('GET', `/admin/projects/${id}/license`),
  renewLicense: (id, b) => req('POST', `/admin/projects/${id}/license/renew`, b),
  setLicenseEnd: (id, b) => req('POST', `/admin/projects/${id}/license/end-date`, b),
  rejectApplication: (id, comment, confirm) => req('POST', `/admin/applications/${id}/reject`, { comment, confirm }),
  projects: (params = {}) => req('GET', `/admin/projects?${qs(params)}`).then((r) => r.projects),
  project: (id) => req('GET', `/admin/projects/${id}`),
  changeProjectAgent: (id, agentId, confirm) => req('POST', `/admin/projects/${id}/agent`, { agent_id: agentId, confirm }),
  audit: (params) => req('GET', `/admin/audit?${qs(params)}`),
}

/** 把后端错误翻成一句中文（字段名前缀「credit_code: …」原样保留后半句） */
export function errText(e) {
  const d = e?.detail || e?.message || ''
  if (e?.status === 409 && /credit_code/.test(d)) return '该统一社会信用代码已被其他代理商使用'
  if (e?.status === 409 && /code/.test(d)) return '代理商编码已存在'
  if (e?.status === 409 && /login/.test(d)) return '登录名已被占用'
  if (e?.status === 409 && /limit|上限|50/.test(d)) return '该项目的有效授权已达上限（50 条）'
  if (e?.status === 409 && /报备单|application is/.test(d)) return '这张报备单已被审核或撤回，请刷新'
  if (e?.status === 403) return '没有权限执行此操作'
  return d.replace(/^\w+: /, '') || '请求失败'
}
