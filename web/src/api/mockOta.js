// 网关远程升级的模拟数据（开关 localStorage['newco.mockOta'] = '1'，关时 404，同后端）。上传只记状态，不存文件。
const err = (status, detail, code) => ({ status, json: { detail, code } })
const ok = (json, status = 200) => ({ status, json })
const ago = (h) => new Date(Date.parse('2026-12-16T15:00:00+08:00') - h * 3600e3).toISOString()
const art = (arch, c, uploaded = true) => ({ arch, python: '3.13', size: arch === 'aarch64' ? 6012345 : 6234567, sha256: c.repeat(64), uploaded })
const rel = (id, version, status, h, x = {}) => ({ id, version, status, git_sha: `${id}a3f9c1e`.padEnd(40, '0'), kid: '3f9a1c0e5b7d2a44', rollback_floor: '0.4.0', min_from: '0.4.0', artifacts: [art('aarch64', 'a'), art('x86_64', 'b')],
  notes: '', created_at: ago(h), created_by_name: '平台管理员', ready_at: status === 'uploading' ? null : ago(h), yanked_at: null, yank_reason: '', ...x })
export const otaDb = { releases: [rel(3, '0.4.2', 'uploading', 2, { artifacts: [art('aarch64', 'c'), art('x86_64', 'd', false)] }), rel(2, '0.4.1', 'ready', 30),
  rel(1, '0.4.0', 'yanked', 200, { yanked_at: ago(40), yank_reason: '有的现场总线断开后要很久才重连，用 0.4.1 代替' })] }
// ---------- 升级任务 ----------
const NAMES = ['实验台网关', '1 号空压站网关', '2 号空压站网关', '东区冷却水泵房网关（二期改造）', '西区配电室网关', '循环水站网关', '3 号厂房网关']
const tgt = (i, stage, x = {}) => ({ gateway_id: i ? `gw-demo-${String(i).padStart(2, '0')}` : 'gw-lab-01', name: NAMES[i], station_name: i ? '演示项目' : '实验台', stage, status: 'pending', phase: 'idle', from_version: '0.4.0', to_version: '0.4.1',
  reason: '', needs_review: false, retry_wait: false, online: true, report: {}, sent_at: null, switched_at: null, finished_at: null, ...x })
const DONE = { status: 'confirmed', sent_at: ago(30), switched_at: ago(29), finished_at: ago(28) }
const ro = (id, status, stage, sizes, h, targets, x = {}) => ({ id, release_id: 2, release_version: '0.4.1', status, stage, stage_sizes: sizes, pause_reason: '', note: '', window_start: '10:00', window_end: '16:00', allow_downgrade: false,
  created_by_name: '平台管理员', created_at: ago(h), started_at: stage ? ago(h - 1) : null, finished_at: null, targets, ...x })
otaDb.rollouts = [
  ro(2, 'paused', 2, [1, 4, 7], 32, [tgt(0, 1, DONE), tgt(1, 2, { ...DONE, needs_review: true, report: { result: 'committed', stats: { baseline: { ratio: 0.998 }, trial: { ratio: 0.961 } } } }), tgt(2, 2, { status: 'rolled_back', reason: '串口总线 rs485-a 试运行里一直读不到数，升级前是正常的', sent_at: ago(3), switched_at: ago(2), finished_at: ago(1) }),
    tgt(3, 2, { status: 'trial', phase: 'trial', sent_at: ago(1), switched_at: ago(0.3) }), tgt(4, 3), tgt(5, 3, { online: false }), tgt(6, 3)], { pause_reason: '网关 gw-demo-02 已退回旧版本：串口总线 rs485-a 试运行里一直读不到数，升级前是正常的', note: '先在演示项目走一遍' }),
  ro(1, 'done', 1, [1], 80, [tgt(0, 1, { ...DONE, to_version: '0.4.0', from_version: '0.4.0' })], { release_id: 1, release_version: '0.4.0', finished_at: ago(50) })]
const brief = ({ targets, ...r }) => ({ ...r, counts: targets.reduce((c, t) => ({ ...c, [t.status]: (c[t.status] || 0) + 1 }), {}) })
function plan(b) {      // 没有照搬后端那套规则，只给页面一份像样的预览：指定的排第一，五号、六号不能升
  const ids = [0, 1, 2, 3, 4], first = ids.findIndex((i) => tgt(i, 1).gateway_id === b.first_gateway_id)
  if (first > 0) ids.unshift(...ids.splice(first, 1))
  const row = (t) => ({ gateway_id: t.gateway_id, name: t.name, station_name: t.station_name })
  return { release_version: otaDb.releases.find((r) => r.id === b.release_id).version, stage_sizes: [1, 3, 5], targets: ids.map((i, k) => { const t = tgt(i, k < 1 ? 1 : k < 3 ? 2 : 3); return { ...row(t), from_version: '0.4.0', online: i !== 3, stage: t.stage, downgrade: false } }),
    excluded: [{ ...row(tgt(5, 1)), reason_code: 'no_ota', reason: '网关没有开启远程升级，或程序太旧，要先到现场手工升一次' }, { ...row(tgt(6, 1)), reason_code: 'same_version', reason: '已经是 0.4.1' }] }
}
const detail = (r) => {
  const mine = r.targets.filter((t) => t.stage === r.stage), n = mine.filter((t) => ['queued', 'sent', 'waiting', 'accepted', 'trial'].includes(t.status)).length, why = []
  if (r.status === 'running' && r.stage < r.stage_sizes.length) {
    if (n) why.push(`这一批还有 ${n} 台没出结果`)
    if (mine.some((t) => t.status === 'rolled_back')) why.push('这一批有 1 台没升成，先重试或处理')
    if (r.targets.some((t) => t.needs_review)) why.push('有 1 台升完数据变差，要先看过')
  }
  return { ...brief(r), targets: r.targets, can_advance: r.status === 'running' && r.stage < r.stage_sizes.length && !why.length, advance_blockers: why, soak_until: null }
}
/** 详情和各个动作：只改状态，不模拟网关往前走 */
function act(r, [, , k, gw, sub], body) {
  if (!r) return err(404, '升级任务不存在', 'not_found')
  if (!k) return ok(detail(r))
  const t = gw && r.targets.find((x) => x.gateway_id === gw)
  if (sub === 'reviewed') return ok(Object.assign(t, { needs_review: false }))
  if (sub === 'retry') return body.confirm === gw ? ok(Object.assign(t, { status: 'queued', reason: '', finished_at: null })) : err(400, '请输入网关编号确认', 'confirm_required')
  if (k !== 'pause' && body.confirm !== r.release_version) return err(400, '请输入版本号确认', 'confirm_required')
  if (k === 'start' || k === 'advance') { r.stage++; r.started_at ||= new Date().toISOString(); for (const x of r.targets) if (x.stage === r.stage) x.status = 'queued' }
  Object.assign(r, { status: { pause: 'paused', cancel: 'cancelled' }[k] || 'running', pause_reason: k === 'pause' ? `管理员暂停：${body.reason}` : '' })
  if (k === 'cancel') { r.finished_at = new Date().toISOString(); for (const x of r.targets) if (['pending', 'queued'].includes(x.status)) x.status = 'cancelled' }
  return ok(detail(r))
}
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
  if (p === '/admin/ota/rollouts' && method === 'GET') {
    const idle = globalThis.localStorage?.getItem('newco.mockOtaIdle') === '1'      // 手机端检查用：没有在跑的任务，才能点「新建任务」
    return page(otaDb.rollouts.filter((r) => !idle || !['running', 'paused'].includes(r.status)).map(brief), q)
  }
  if (p === '/admin/ota/rollouts/preview') return ok(plan(body))
  if (p === '/admin/ota/rollouts') {
    const d = plan(body), r = ro(otaDb.rollouts.length + 1, 'draft', 0, d.stage_sizes, 0, d.targets.map((t) => ({ ...tgt(0, t.stage), ...t, to_version: d.release_version })),
      { release_id: body.release_id, release_version: d.release_version, note: body.note, window_start: body.window_start, window_end: body.window_end, allow_downgrade: body.allow_downgrade, created_at: new Date().toISOString() })
    otaDb.rollouts.unshift(r)
    return ok(brief(r), 201)
  }
  const o = p.match(/^\/admin\/ota\/rollouts\/(\d+)(?:\/(\w+)(?:\/([^/]+)\/(\w+))?)?$/)
  if (o) return act(otaDb.rollouts.find((r) => r.id === +o[1]), o, body)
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
