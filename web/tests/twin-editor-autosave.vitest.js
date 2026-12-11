// 孪生图编辑器 E3b：自动保存、本地副本和恢复、保存后对账（按改动序号丢掉过期的预览）、编辑器里的发布弹窗（编辑器设计 §3.4、§3.6、§3.7）。
// 编辑器用真组件，只 mock 接口；画布抛 move 用 $emit 模拟；30 秒、重试间隔用假定时器（只假 setTimeout，flushPromises 用 setImmediate 不受影响）。
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.reject(new Error(`没 mock：${String(k)}`))) }) }))
import { toast } from 'vue-sonner'
import { me } from '../src/admin/me.js'
import { ApiError } from '../src/admin/api.js'
import { OVERLAY_SCHEMA, moveNode, emptyOverlay } from '../src/admin/twin-editor/model.js'
import { makeAutosave, DELAY, RETRY } from '../src/admin/twin-editor/autosave.js'
import { freeze2D } from '../src/twin/state.js'
import { mockTwinLayout } from '../src/api/mock.js'
import '../src/admin/views/TwinEditor.vue'   // 先载入：门口按需分包，第一次 import 慢
import Canvas from '../src/admin/twin-editor/Canvas.vue'

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const mounted = []
const anim = Element.prototype.animate
// localStorage：node 自带的全局（没给 --localstorage-file 时是空壳）会盖住 happy-dom 的，换成一个 Map（同 p118-brand.vitest.js）
beforeEach(() => { Element.prototype.animate = undefined; vi.clearAllMocks(); const m = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), clear: () => m.clear() }) })
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k]; globalThis.localStorage?.clear?.() })

const P = { id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }
const ST = (o = {}) => ({ station_id: 21, source: 'db', published: { id: 7, seq: 7, mode: 'overlay' }, draft_rev: 3, draft: null, can_edit: true, issues: {}, devices: {}, ...o })
const deferred = () => { let res, rej; const p = new Promise((a, b) => { res = a; rej = b }); return { p, res, rej } }
const KEY = 'newco.twinEditor.local.21.admin'
function stub(o = {}) {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = fixtureMe('platform_admin')
  Object.assign(api, {
    project: async () => P, twin: vi.fn(async () => ST()), twinLive: async () => ({ devices: {} }),
    twinDraft: async () => ({ draft_rev: 5, mode: null, content: null }), twinExport: async () => ({ schema: OVERLAY_SCHEMA }),
    twinPreview: vi.fn(async (sid, { source }) => ({ layout: mockTwinLayout(), issues: source === 'draft' ? [{ level: 'warn', code: 'unbound_point', msg: '必绑测点没有绑', ref: 'f2' }] : [] })),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })), ...o,
  })
}
async function open(o) {
  stub(o)
  const routes = [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }]
  const router = createRouter({ history: createMemoryHistory(), routes }); router.push('/projects/21/twin'); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle()
  return { w, router, cv: w.findComponent(Canvas) }
}
const pos = freeze2D(mockTwinLayout())
const move = async (cv, id, dx) => { cv.vm.$emit('move', id, [pos[id][0] + dx, pos[id][1]]); await settle() }
const state = () => $('twin-save-state').dataset.state
const bar = () => $('twin-issue-bar').textContent

describe('自动保存的节奏（autosave.js）', () => {
  test('最后一次改动后 30 秒存；新改动从头计；没存上重试 3 次（2、5、15 秒）后停；存上了重试计数清零', async () => {
    vi.useFakeTimers()
    const save = vi.fn().mockResolvedValue('ok'), a = makeAutosave(save)
    a.touch(); await vi.advanceTimersByTimeAsync(DELAY - 1); a.touch(); await vi.advanceTimersByTimeAsync(DELAY - 1)
    expect(save).not.toHaveBeenCalled(); await vi.advanceTimersByTimeAsync(1); expect(save).toHaveBeenCalledTimes(1)
    save.mockResolvedValue('error'); a.touch(); await vi.advanceTimersByTimeAsync(DELAY)
    for (const ms of RETRY) { const n = save.mock.calls.length; await vi.advanceTimersByTimeAsync(ms - 1); expect(save.mock.calls.length).toBe(n); await vi.advanceTimersByTimeAsync(1); expect(save.mock.calls.length).toBe(n + 1) }
    expect(a.pending()).toBe(false); expect(save).toHaveBeenCalledTimes(5)   // 1 次成功 + 1 次失败 + 3 次重试
    save.mockResolvedValueOnce('conflict'); a.touch(); await vi.advanceTimersByTimeAsync(DELAY); expect(a.pending()).toBe(false)   // 冲突不重试
  })
})

describe('编辑器里的自动保存和对账（§3.4、§3.6）', () => {
  test('改了 30 秒后自动存；存完取草稿预览，底栏换成服务端的问题', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const { cv } = await open()
    await move(cv, 'c1', 40); expect(state()).toBe('dirty')
    await vi.advanceTimersByTimeAsync(DELAY - 100); expect(api.twinSaveDraft).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(100); await settle()
    expect(api.twinSaveDraft).toHaveBeenCalledTimes(1); expect(state()).toBe('saved')
    expect(api.twinPreview).toHaveBeenLastCalledWith(21, { source: 'draft' }); expect(bar()).toContain('必绑测点没有绑')
  })
  test('自动保存没存上：顶栏「没保存上」、不弹提示，2 秒后自动重试并存上', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const put = vi.fn().mockRejectedValueOnce(new ApiError(502, 'HTTP 502')).mockResolvedValue({ draft_rev: 6, at: '2026-12-10T06:40:00Z' })
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); await vi.advanceTimersByTimeAsync(DELAY); await settle()
    expect(state()).toBe('error'); expect(toast.error).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(RETRY[0]); await settle()
    expect(put).toHaveBeenCalledTimes(2); expect(state()).toBe('saved')
  })
  test('冲突后自动保存先停：再改也不自动存，等人在冲突窗里选', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const c409 = new ApiError(409, 'HTTP 409', 'draft_conflict', undefined, undefined, { message: '别人刚改过', draft_rev: 9, by: '李工', at: '2026-12-10T06:00:00Z' })
    const put = vi.fn().mockRejectedValue(c409)
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); await vi.advanceTimersByTimeAsync(DELAY); await settle()
    expect($('twin-conflict')).not.toBeNull(); $('twin-conflict-keep')?.click(); await settle()
    await move(cv, 'c2', 40); await vi.advanceTimersByTimeAsync(DELAY * 2); await settle()
    expect(put).toHaveBeenCalledTimes(1)
  })
  test('保存期间又改了：A 存上后 B 仍在图上、仍算没保存，A 的预览丢掉；下一次存的内容带着 B、带 A 换回来的 draft_rev', async () => {
    const d = deferred(), put = vi.fn().mockReturnValueOnce(d.p).mockResolvedValue({ draft_rev: 7, at: '2026-12-10T06:41:00Z' })
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); $('twin-save').click(); await settle(); expect(state()).toBe('saving')
    await move(cv, 'c2', 30)
    d.res({ draft_rev: 6, at: '2026-12-10T06:40:00Z' }); await settle()
    expect(cv.props('layout').view2d.nodes.c2).toEqual([pos.c2[0] + 30, pos.c2[1]]); expect(state()).toBe('dirty')
    expect(api.twinPreview).toHaveBeenLastCalledWith(21, { source: 'draft' }); expect(bar()).not.toContain('必绑测点没有绑')   // A 的预览：序号变了，丢掉
    $('twin-save').click(); await settle()
    expect(put).toHaveBeenCalledTimes(2); expect(put.mock.calls[1][1]).toBe(6)
    expect(put.mock.calls[1][2].views['2d'].nodes.c2).toEqual([pos.c2[0] + 30, pos.c2[1]])
    expect(state()).toBe('saved'); expect(bar()).toContain('必绑测点没有绑')   // 这次没再改：预览用上
  })
  test('预览晚到：先发的预览比后发的晚回来，丢掉；保存后序号变了的预览也丢掉', async () => {
    const pv = [], put = vi.fn(async (sid, rev) => ({ draft_rev: rev + 1 }))
    const { cv } = await open({ twinSaveDraft: put })
    api.twinPreview.mockImplementation(() => { const d = deferred(); pv.push(d); return d.p })
    await move(cv, 'c1', 40); $('twin-save').click(); await settle()
    await move(cv, 'c2', 40); $('twin-save').click(); await settle()
    expect(pv.length).toBe(2)
    pv[1].res({ issues: [{ level: 'error', code: 'dangling_pipe', msg: '新的', ref: 'd1' }] }); await settle()
    pv[0].res({ issues: [{ level: 'warn', code: 'unbound_point', msg: '旧的', ref: 'f2' }] }); await settle()
    expect(bar()).toContain('新的'); expect(bar()).not.toContain('旧的')
    await move(cv, 'c3', 40); $('twin-save').click(); await settle()
    await move(cv, 'c1', 80)   // 预览回来之前又改了
    pv[2].res({ issues: [] }); await settle()
    expect(bar()).toContain('新的'); expect(state()).toBe('dirty')
  })
})

describe('本地副本和恢复（§3.4）', () => {
  test('改了没存：本地有一份（几处改动、基于哪个 draft_rev）；存上了就删掉', async () => {
    const { cv } = await open()
    await move(cv, 'c1', 40); await move(cv, 'c2', 40)
    const lc = JSON.parse(localStorage.getItem(KEY))
    expect(lc).toMatchObject({ rev: 5, count: 2 }); expect(lc.overlay.views['2d'].nodes.c2).toEqual([pos.c2[0] + 40, pos.c2[1]])
    $('twin-save').click(); await settle(); expect(localStorage.getItem(KEY)).toBeNull()
  })
  test('再进来：问「上次有 2 处改动没保存上」；恢复 = 一步改动、待保存；「不要了」删掉本地副本', async () => {
    const ov = moveNode(moveNode(emptyOverlay(), 'c1', [10, 20], { auto: mockTwinLayout(), layout: mockTwinLayout(), freeze: freeze2D }), 'c2', [10, 300], { auto: mockTwinLayout(), layout: mockTwinLayout(), freeze: freeze2D })
    localStorage.setItem(KEY, JSON.stringify({ overlay: ov, rev: 5, count: 2, at: '2026-12-10T05:00:00Z' }))
    let { cv } = await open()
    expect($('twin-editor-ask').textContent).toContain('2 处改动没保存上')
    $('twin-ask-恢复').click(); await settle()
    expect(cv.props('layout').view2d.nodes.c1).toEqual([10, 20]); expect(state()).toBe('dirty'); expect($('twin-undo').title).toContain('恢复上次没保存的改动')
    $('twin-save').click(); await settle(); expect(api.twinSaveDraft.mock.calls[0][1]).toBe(5)
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    localStorage.setItem(KEY, JSON.stringify({ overlay: ov, rev: 5, count: 2, at: '2026-12-10T05:00:00Z' }));
    ({ cv } = await open())
    $('twin-ask-不要了').click(); await settle()
    expect(localStorage.getItem(KEY)).toBeNull(); expect(state()).toBe('clean')
  })
  test('本地副本基于的 draft_rev 旧了（这期间别人存过）：恢复后带旧的 draft_rev 存，服务端报冲突、弹冲突窗，不悄悄盖掉', async () => {
    localStorage.setItem(KEY, JSON.stringify({ overlay: moveNode(emptyOverlay(), 'c1', [10, 20], { auto: mockTwinLayout(), layout: mockTwinLayout(), freeze: freeze2D }), rev: 3, count: 1, at: '2026-12-10T05:00:00Z' }))
    const c409 = new ApiError(409, 'HTTP 409', 'draft_conflict', undefined, undefined, { message: '别人刚改过', draft_rev: 5, by: '李工', at: '2026-12-10T06:00:00Z' })
    const put = vi.fn().mockRejectedValue(c409)
    await open({ twinSaveDraft: put })
    $('twin-ask-恢复').click(); await settle(); $('twin-save').click(); await settle()
    expect(put.mock.calls[0][1]).toBe(3); expect($('twin-conflict')).not.toBeNull()
  })
})

describe('编辑器里的发布弹窗（§3.6 发布）', () => {
  test('⌘↵：先存，再读状态开发布弹窗（第 8 版、带 draft_rev）；发布成功回页签、删掉本地副本', async () => {
    const publish = vi.fn(async () => ({ seq: 8 }))
    const { cv, router } = await open({ twinPublish: publish, twinVersions: async () => ({ items: [{ seq: 7 }, { seq: 6 }] }) })
    api.twin.mockImplementation(async () => ST({ draft_rev: 6, draft: { mode: 'overlay', changes: 1, summary: '移动 1 台' } }))
    await move(cv, 'c1', 40)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', metaKey: true, cancelable: true })); await settle()
    expect(api.twinSaveDraft).toHaveBeenCalledTimes(1)
    expect($('twin-publish-dialog').textContent).toContain('把草稿发布为第 8 版')
    $('twin-publish-ok').click(); await settle()
    expect(publish).toHaveBeenCalledWith(21, { draft_rev: 6, note: '' })
    expect(router.currentRoute.value.fullPath).toBe('/projects/21?tab=twin'); expect(localStorage.getItem(KEY)).toBeNull()
  })
  test('没存上就不开弹窗；还没有草稿时提示先改点东西', async () => {
    const put = vi.fn().mockRejectedValue(new ApiError(502, 'HTTP 502'))
    const { cv } = await open({ twinSaveDraft: put, twinVersions: async () => ({ items: [] }) })
    await move(cv, 'c1', 40); $('twin-editor-publish').click(); await settle()
    expect($('twin-publish-dialog')).toBeNull(); expect(state()).toBe('error')
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    await open({ twinVersions: async () => ({ items: [] }) })
    $('twin-editor-publish').click(); await settle()
    expect($('twin-publish-dialog')).toBeNull(); expect(toast).toHaveBeenCalledWith('还没有草稿：先改点东西再发布')
  })
  test('窗口回到前台：线上换了版本就更新「基于第 N 版」并提示；切走时有没存的马上存', async () => {
    const { cv } = await open()
    await move(cv, 'c1', 40)
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true }); document.dispatchEvent(new Event('visibilitychange')); await settle()
    expect(api.twinSaveDraft).toHaveBeenCalledTimes(1)
    api.twin.mockImplementation(async () => ST({ published: { id: 8, seq: 8, mode: 'overlay' } }))
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => false }); document.dispatchEvent(new Event('visibilitychange')); await settle()
    expect(toast).toHaveBeenCalledWith('线上已经换成第 8 版'); expect($('twin-editor').textContent).toContain('基于第 8 版')
    delete document.hidden
  })
})
