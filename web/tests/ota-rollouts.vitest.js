// 网关远程升级：任务列表、新建任务三步。真挂载组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

const api = vi.hoisted(() => ({})), NAMES = ['otaReleases', 'rollouts', 'previewRollout', 'createRollout', 'agents', 'projects', 'gateways']
vi.mock('../src/admin/api.js', async (orig) => { const m = await orig(); return { ...m, api: { ...m.api, ...Object.fromEntries(NAMES.map((k) => [k, (...a) => api[k](...a)])) } } })
import { ApiError } from '../src/admin/api.js'
import { allPages, countText, stages, windowOk } from '../src/admin/ota.js'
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
const open = async () => { w = mount(RolloutList, { attachTo: document.body }); await settle() }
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
    expect($('ota-wizard')?.dataset.state).not.toBe('open'); expect(api.rollouts).toHaveBeenCalledTimes(2)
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
