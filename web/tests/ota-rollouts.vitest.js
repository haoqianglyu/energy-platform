// 网关远程升级：任务列表、新建任务三步。真挂载组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

const api = vi.hoisted(() => ({})), NAMES = ['otaReleases', 'rollouts', 'previewRollout', 'createRollout', 'agents', 'projects', 'gateways', 'rollout', 'rolloutAct', 'retryRolloutTarget', 'reviewRolloutTarget']
vi.mock('../src/admin/api.js', async (orig) => { const m = await orig(); return { ...m, api: { ...m.api, ...Object.fromEntries(NAMES.map((k) => [k, (...a) => api[k](...a)])) } } })
const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' }, useRouter: () => ({ push }), useRoute: () => ({ name: 'gateway-rollout', path: '/gateway-ota/5', params: { id: '5' } }) }))
import { ApiError } from '../src/admin/api.js'
import { allPages, countText, phaseText, ratioText, retryState, stages, windowOk } from '../src/admin/ota.js'
import Rollout from '../src/admin/views/Rollout.vue'
import RolloutList from '../src/admin/components/ota/RolloutList.vue'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick(); await new Promise((r) => setTimeout(r, 2)) } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const click = async (t) => { const e = $(t); expect(e, t).not.toBeNull(); e.click(); await settle() }
const type = async (t, v) => { const e = $(t); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
const rel = (id, version, status = 'ready') => ({ id, version, status, min_from: '0.4.0', artifacts: [{ uploaded: true }], created_at: '2026-12-16T01:00:00Z' })
const ro = (x) => ({ id: 5, release_id: 2, release_version: '0.4.1', status: 'done', stage: 1, stage_sizes: [1, 3], counts: { confirmed: 1, pending: 2 }, pause_reason: '', note: '', created_by_name: '张三', created_at: '2026-12-16T01:00:00Z', finished_at: null, ...x })
const t = (gateway_id, stage) => ({ gateway_id, name: `网关 ${gateway_id}`, station_name: '项目', from_version: '0.4.0', online: true, stage, downgrade: false })
const plan = (first = 'a') => { const ids = [first, ...['a', 'b', 'c'].filter((x) => x !== first)]; return { release_version: '0.4.1', stage_sizes: [1, 3], targets: ids.map((g, i) => t(g, i ? 2 : 1)), excluded: [{ gateway_id: 'x', name: '旧网关', station_name: '项目', reason_code: 'no_ota', reason: '程序太旧' }] } }
let w, anim
const open = async (comp = RolloutList) => { w = mount(comp, { attachTo: document.body }); await settle() }
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  api.rollouts = vi.fn(async () => ({ items: [ro()], total: 1, page: 1, page_size: 20 }))
  api.otaReleases = vi.fn(async () => ({ items: [rel(3, '0.4.2', 'uploading'), rel(2, '0.4.1'), rel(1, '0.4.0', 'yanked')], total: 3 }))
  api.previewRollout = vi.fn(async (b) => plan(b.first_gateway_id || 'a'))
  api.createRollout = vi.fn(async () => ro({ id: 6, status: 'draft' }))
})
afterEach(() => { Element.prototype.animate = anim; w?.unmount(); w = null; document.body.innerHTML = '' })

test('小函数：每批几台、台数说明、时段、翻页取全', async () => {
  expect(stages([1, 3, 15])).toEqual([{ n: 1, size: 1 }, { n: 2, size: 2 }, { n: 3, size: 12 }])
  expect(countText({ confirmed: 3, trial: 1, queued: 1, failed: 1, rolled_back: 1, pending: 4 })).toBe('3 台成功，2 台在升，2 台没升成，4 台没轮到')
  expect([windowOk('10:00', '16:00'), windowOk('16:00', '10:00'), windowOk('10:00', '10:00'), windowOk('', '16:00')]).toEqual([true, false, false, false])
  const rows = Array.from({ length: 230 }, (_, i) => i), get = vi.fn(async ({ page }) => ({ items: rows.slice((page - 1) * 100, page * 100), total: 230 }))
  expect(await allPages(get)).toEqual(rows); expect(get).toHaveBeenCalledTimes(3)
})

describe('任务列表', () => {
  test('有没走完的任务就不让新建；暂停的写原因', async () => {
    api.rollouts = vi.fn(async () => ({ items: [ro({ status: 'paused', pause_reason: '有网关失败' })], total: 1, page: 1, page_size: 20 }))
    await open()
    expect($('ota-new').disabled).toBe(true); expect($('ota-active').textContent).toContain('任务 5'); expect($('ota-ro-5').textContent).toContain('有网关失败')
  })
})

test('没走完的任务不在这一页，也不让新建', async () => {
  api.rollouts = vi.fn(async (p) => ({ items: p.page_size === 100 ? [ro({ id: 9, status: 'draft' }), ro({ status: 'running' })] : [ro({ id: 9, status: 'draft' })], total: 2, page: 1, page_size: 1 }))
  await open(); expect($('ota-new').disabled).toBe(true); expect($('ota-active').textContent).toContain('任务 5')
})

describe('新建任务', () => {
  test('全部网关：只列能用的版本，换一台先升会重新排，建出来的就是预览的那样', async () => {
    await open(); await click('ota-new')
    expect($('ota-w-rel-2')).not.toBeNull(); expect($('ota-w-rel-3')).toBeNull(); expect($('ota-w-rel-1')).toBeNull()
    await click('ota-w-next'); await click('ota-w-next')
    expect(api.previewRollout).toHaveBeenLastCalledWith({ release_id: 2, scope: { all: true }, first_gateway_id: null, allow_downgrade: false })
    expect($('ota-w-stage-1').textContent).toContain('网关 a'); expect($('ota-w-excluded').textContent).toContain('1 台不能升')
    await click('ota-w-first-c'); expect($('ota-w-stage-1').textContent).toContain('网关 c')
    await click('ota-w-create')
    expect(api.createRollout).toHaveBeenCalledWith({ release_id: 2, scope: { all: true }, first_gateway_id: 'c', allow_downgrade: false, window_start: '10:00', window_end: '16:00', note: '' })
    expect($('ota-wizard')?.dataset.state).not.toBe('open'); expect(push).toHaveBeenCalledWith('/gateway-ota/6')
  })
  test('按项目没选、时段反了：不让下一步', async () => {
    api.projects = vi.fn(async () => ({ items: [{ id: 9, name: '一号站', code: 's9' }], total: 1 }))
    await open(); await click('ota-new'); await click('ota-w-next')
    await click('ota-w-kind-station_ids'); expect($('ota-w-next').disabled).toBe(true); expect(api.projects).toHaveBeenCalledWith({ view: 'brief', page: 1, page_size: 100 })
    await click('ota-w-kind-all'); expect($('ota-w-next').disabled).toBe(false)
    await type('ota-w-from', '17:00'); expect($('ota-w-next').disabled).toBe(true)
  })
  test('一台都升不了：写原因，不能建；换先升那台失败，还按原来的', async () => {
    api.previewRollout = vi.fn(async () => ({ ...plan(), targets: [], stage_sizes: [] }))
    await open(); await click('ota-new'); await click('ota-w-next'); await click('ota-w-next')
    expect($('ota-w-none')).not.toBeNull(); expect($('ota-w-create').disabled).toBe(true)
    await click('ota-w-back'); api.previewRollout = vi.fn(async (b) => { if (b.first_gateway_id) throw new ApiError(422, '指定先升的 c 不行：没开启', 'first_gateway_invalid'); return plan() })
    await click('ota-w-next'); await click('ota-w-first-c')
    expect($('ota-w-err').textContent).toContain('指定先升的 c 不行'); await click('ota-w-create')
    expect(api.createRollout.mock.calls[0][0].first_gateway_id).toBeNull()
  })
  test('没收到回复：提醒先看列表，不说成失败', async () => {
    api.createRollout = vi.fn(async () => { throw new ApiError(0, '断了') })
    await open(); await click('ota-new'); await click('ota-w-next'); await click('ota-w-next'); await click('ota-w-create')
    expect($('ota-w-err').textContent).toContain('可能已经建好了')
  })
})

describe('任务详情', () => {
  const g = (gateway_id, stage, status, x = {}) => ({ ...t(gateway_id, stage), status, phase: 'idle', to_version: '0.4.1', reason: '', needs_review: false, retry_wait: false, report: {}, sent_at: null, switched_at: null, finished_at: null, ...x })
  const det = (x) => ({ ...ro({ status: 'running', stage: 1, window_start: '10:00', window_end: '16:00', allow_downgrade: false, started_at: null }), can_advance: false, advance_blockers: [], soak_until: null, targets: [g('a', 1, 'confirmed'), g('b', 2, 'pending'), g('c', 2, 'pending')], ...x })
  const fill = async (sel, v) => { const e = document.querySelector(sel); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
  const show = async (x) => { api.rollout = vi.fn(async () => det(x)); api.rolloutAct = vi.fn(async () => det()); await open(Rollout) }

  test('小函数：能不能重试、进度、前后对比', () => {
    const r = { status: 'running', stage: 2 }, st = (s, x) => retryState(r, g('a', 1, s, x))
    expect([st('failed'), st('skipped'), st('confirmed'), st('cancelled'), st('trial')]).toEqual(['ok', 'ok', '', '', ''])
    expect([st('timeout'), st('timeout', { retry_wait: true }), st('failed', { stage: 3 })]).toEqual(['ok', 'wait', ''])
    expect(retryState({ status: 'done', stage: 2 }, g('a', 1, 'failed'))).toBe('')
    expect(phaseText(g('a', 1, 'accepted', { phase: 'downloading', report: { progress: { bytes: 50, size: 200 } } }))).toBe('下载中 25%')
    expect(phaseText(g('a', 1, 'accepted', { phase: 'baseline' }))).toBe('等条件合适（量旧版本、采集程序稳定）再装新版并切换')
    expect(ratioText(g('a', 1, 'confirmed', { report: { stats: { baseline: { ratio: 0.998 }, trial: { ratio: 0.961 } } } }))).toBe('读数成功率：升级前 99.8%，升级后 96.1%')
    expect(ratioText(g('a', 1, 'pending', { report: null }))).toBe('')
  })
  test('草稿：开始要输入版本号', async () => {
    await show({ status: 'draft', stage: 0 }); expect($('ota-d-pause')).toBeNull(); expect($('ota-d-advance')).toBeNull()
    await click('ota-d-start'); expect($('confirm-ok').disabled).toBe(true)
    await fill('#confirm-input', '0.4.1'); await click('confirm-ok')
    expect(api.rolloutAct).toHaveBeenCalledWith(5, 'start', { confirm: '0.4.1' }); expect($('confirm-danger')?.dataset.state).not.toBe('open'); expect(api.rollout).toHaveBeenCalledTimes(2)
  })
  test('放行：后端说不能放就置灰并列原因；能放时带批号', async () => {
    await show({ advance_blockers: ['观察期到 12-18 10:00 才满'] }); expect($('ota-d-advance').disabled).toBe(true); expect($('ota-d-blockers').textContent).toContain('观察期')
    w.unmount(); document.body.innerHTML = ''; await show({ can_advance: true }); await click('ota-d-advance')
    await fill('#confirm-input', '0.4.1'); await click('confirm-ok'); expect(api.rolloutAct).toHaveBeenCalledWith(5, 'advance', { confirm: '0.4.1', stage: 2 })
  })
  test('暂停写原因；继续前列出没升成的；取消要原因', async () => {
    await show(); await click('ota-d-pause'); expect($('ota-note-ok').disabled).toBe(true); await fill('#ota-a-note', '现场检修'); await click('ota-note-ok')
    expect(api.rolloutAct).toHaveBeenCalledWith(5, 'pause', { reason: '现场检修' })
    w.unmount(); document.body.innerHTML = ''; await show({ status: 'paused', pause_reason: '有网关失败', targets: [g('a', 1, 'failed', { reason: '验签不过' })] })
    expect($('ota-d-paused').textContent).toContain('有网关失败'); await click('ota-d-resume'); expect($('ota-a-bad').textContent).toContain('验签不过')
    await click('confirm-cancel'); await click('ota-d-cancel'); await fill('#confirm-input', '0.4.1'); expect($('confirm-ok').disabled).toBe(true)
    await fill('#ota-a-reason', '换版本'); await click('confirm-ok'); expect(api.rolloutAct).toHaveBeenLastCalledWith(5, 'cancel', { confirm: '0.4.1', reason: '换版本' })
  })
  test('继续前先取最新的失败；取不到就不让继续', async () => {
    await show({ status: 'paused', targets: [g('a', 1, 'trial')] })
    api.rollout = vi.fn(async () => det({ status: 'paused', targets: [g('a', 1, 'failed', { reason: '刚出的' })] })); await click('ota-d-resume'); expect($('ota-a-bad').textContent).toContain('刚出的')
    await click('confirm-cancel'); api.rollout = vi.fn(async () => { throw new ApiError(0, '断了') }); await click('ota-d-resume')
    expect($('confirm-danger')?.dataset.state).not.toBe('open'); expect($('ota-d-err')).not.toBeNull()
  })
  test('重试输网关编号，被拦下的原因照实显示；看过了记备注', async () => {
    api.retryRolloutTarget = vi.fn(async () => { throw new ApiError(409, '这台现在不能升：网关不是启用状态', 'state_changed') }); api.reviewRolloutTarget = vi.fn(async () => ({}))
    await show({ targets: [g('a', 1, 'failed'), g('b', 1, 'confirmed', { needs_review: true }), g('c', 2, 'skipped')] })
    expect($('ota-d-retry-c')).toBeNull()      // 没放到的批次不能重试
    await click('ota-d-retry-a'); await fill('#confirm-input', 'a'); await click('confirm-ok')
    expect(api.retryRolloutTarget).toHaveBeenCalledWith(5, 'a', { confirm: 'a' }); expect($('confirm-danger').textContent).toContain('网关不是启用状态')
    await click('confirm-cancel'); await click('ota-d-reviewed-b'); await click('ota-note-ok'); expect(api.reviewRolloutTarget).toHaveBeenCalledWith(5, 'b', { note: '' })
  })
  test('刷新失败留着上一次的数据', async () => {
    await show({ can_advance: true }); api.rollout = vi.fn(async () => { throw new ApiError(0, '断了') })
    await click('ota-d-pause'); await fill('#ota-a-note', 'x'); await click('ota-note-ok')
    expect($('ota-d-err').textContent).toContain('上一次的数据'); expect($('ota-d-gw-a')).not.toBeNull()
  })
  test('取消以后接着刷新，每台都有结果了才停', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      api.rollout = vi.fn(async () => det({ status: 'cancelled', targets: [g('a', 1, 'trial'), g('b', 2, 'pending')] }))
      w = mount(Rollout, { attachTo: document.body }); await vi.advanceTimersByTimeAsync(100)
      api.rollout = vi.fn(async () => det({ status: 'cancelled', targets: [g('a', 1, 'confirmed'), g('b', 2, 'cancelled')] }))
      await vi.advanceTimersByTimeAsync(10000); expect(api.rollout).toHaveBeenCalledTimes(1); expect($('ota-d-gw-b').textContent).toContain('已取消')
      await vi.advanceTimersByTimeAsync(60000); expect(api.rollout).toHaveBeenCalledTimes(1)
    } finally { vi.useRealTimers() }
  })
  test('点了继续还没取回来就点取消：确认框不能换成继续', async () => {
    await show({ status: 'paused' })
    let ok; const wait = new Promise((r) => { ok = r }); api.rollout = vi.fn(() => wait)
    $('ota-d-resume').click(); await settle(); await click('ota-d-cancel')
    await fill('#confirm-input', '0.4.1'); await fill('#ota-a-reason', '换版本')
    ok(det({ status: 'paused' })); await settle()
    await click('confirm-ok')
    expect(api.rolloutAct).toHaveBeenLastCalledWith(5, 'cancel', { confirm: '0.4.1', reason: '换版本' })
  })
  test('连点两次继续，第二次没取到：不拿旧名单打开确认框', async () => {
    await show({ status: 'paused' })
    const go = []; api.rollout = vi.fn(() => new Promise((ok, no) => go.push({ ok, no })))
    $('ota-d-resume').click(); $('ota-d-resume').click(); await settle()
    go[0].ok(det({ status: 'paused' })); await settle()
    expect($('confirm-danger')).toBeNull()
    go[1].no(new Error('网断了')); await settle()
    expect($('confirm-danger')).toBeNull()
  })
})
