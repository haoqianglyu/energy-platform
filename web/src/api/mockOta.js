// 网关远程升级的模拟数据（开关 localStorage['newco.mockOta'] = '1'，关时 404，同后端）。上传只记状态，不存文件。
const err = (status, detail, code) => ({ status, json: { detail, code } })
const ok = (json, status = 200) => ({ status, json })
const ago = (h) => new Date(Date.parse('2026-12-16T15:00:00+08:00') - h * 3600e3).toISOString()
const art = (arch, c, uploaded = true) => ({ arch, python: '3.13', size: arch === 'aarch64' ? 6012345 : 6234567, sha256: c.repeat(64), uploaded })
const rel = (id, version, status, h, x = {}) => ({ id, version, status, git_sha: `${id}a3f9c1e`.padEnd(40, '0'), kid: '3f9a1c0e5b7d2a44', rollback_floor: '0.4.0', min_from: '0.4.0', artifacts: [art('aarch64', 'a'), art('x86_64', 'b')],
  notes: '', created_at: ago(h), created_by_name: '平台管理员', ready_at: status === 'uploading' ? null : ago(h), yanked_at: null, yank_reason: '', ...x })
export const otaDb = { releases: [rel(3, '0.4.2', 'uploading', 2, { artifacts: [art('aarch64', 'c'), art('x86_64', 'd', false)] }), rel(2, '0.4.1', 'ready', 30),
  rel(1, '0.4.0', 'yanked', 200, { yanked_at: ago(40), yank_reason: '有的现场总线断开后要很久才重连，用 0.4.1 代替' })] }
const page = (rows, q) => { const n = +(q.get('page_size') || 20), p = +(q.get('page') || 1); return ok({ items: rows.slice((p - 1) * n, p * n), page: p, page_size: n, total: rows.length }) }

export function otaApi(method, p, q, body, me) {
  const gw = method === 'GET' && p.match(/^\/admin\/gateways\/([^/]+)\/ota$/)
  if (!gw && !p.startsWith('/admin/ota/')) return null
  if (me?.features?.gateway_ota !== true) return err(404, '网关远程升级未开启', 'not_found')
  if (gw) return ok({ sw_version: '0.4.1', arch: 'aarch64', python: '3.13', caps_ok: true, online: true, ota: { slot: 'b', prev: '0.4.0', floor: '0.4.0' }, history: [
    { rollout_id: 2, from_version: '0.4.0', to_version: '0.4.1', status: 'confirmed', reason: '', finished_at: ago(20) },
    { rollout_id: 1, from_version: '0.4.0', to_version: '0.4.1', status: 'rolled_back', reason: '串口总线 rs485-a 试运行里一直读不到数，升级前是正常的', finished_at: ago(44) }] })
  if (p === '/admin/ota/releases' && method === 'GET') return page(otaDb.releases, q)
  if (p === '/admin/ota/releases' && method === 'POST') {
    const m = JSON.parse(JSON.parse(body.manifest).payload)
    if (otaDb.releases.some((r) => r.version === m.version)) return err(409, `版本 ${m.version} 已经上传过，版本号不能重复用`, 'version_exists')
    const r = rel(otaDb.releases.length + 1, m.version, 'uploading', 0, { artifacts: m.artifacts.map(({ arch, python, size, sha256 }) => ({ arch, python, size, sha256, uploaded: false })) })
    otaDb.releases.unshift(r)
    return ok(r, 201)
  }
  let m = p.match(/^\/admin\/ota\/releases\/(\d+)\/(yank|artifacts\/([0-9a-f]{64}))$/)
  const r = m && otaDb.releases.find((x) => x.id === +m[1])
  if (!r) return err(404, '版本不存在', 'not_found')
  if (r.status === 'yanked') return err(409, `版本 ${r.version} 已经下架`, 'state_changed')
  if (m[3]) {
    const a = r.artifacts.find((x) => x.sha256 === m[3])
    if (!a) return err(404, '这个版本没有这个哈希的包', 'not_found')
    a.uploaded = true
    if (r.artifacts.every((x) => x.uploaded)) Object.assign(r, { status: 'ready', ready_at: new Date().toISOString() })
    return ok({ sha256: a.sha256, size: a.size, uploaded: true, release_status: r.status })
  }
  if (body?.confirm !== r.version) return err(400, '请输入版本号确认', 'confirm_required')
  return ok(Object.assign(r, { status: 'yanked', yanked_at: new Date().toISOString(), yank_reason: body.reason }))
}
