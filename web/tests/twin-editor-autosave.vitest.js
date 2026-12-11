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
import { makeAutosave, retryable, retryAfterMs, MAX_WAIT, DELAY, RETRY } from '../src/admin/twin-editor/autosave.js'
import { freeze2D } from '../src/twin/state.js'
import { mockTwinLayout } from '../src/api/mock.js'
import '../src/admin/views/TwinEditor.vue'   // 先载入：门口按需分包，第一次 import 慢
import Canvas from '../src/admin/twin-editor/Canvas.vue'
// 快捷键按 Mac 的写法断言（⌘Z）；happy-dom 的 platform 随跑测试的机器变，钉成 Mac
beforeEach(() => Object.defineProperty(navigator, 'platform', { configurable: true, get: () => 'MacIntel' }))
afterEach(() => { delete navigator.platform })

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
  test('最后一次改动后 30 秒存；新改动从头计；没存上由 failed() 排重试 3 次（2、5、15 秒）后停；新改动 / reset 清零', async () => {
    vi.useFakeTimers()
    let a, r = 'ok'
    const save = vi.fn(async () => { if (r === 'error') a.failed(); return r })
    a = makeAutosave(save)
    a.touch(); await vi.advanceTimersByTimeAsync(DELAY - 1); a.touch(); await vi.advanceTimersByTimeAsync(DELAY - 1)
    expect(save).not.toHaveBeenCalled(); await vi.advanceTimersByTimeAsync(1); expect(save).toHaveBeenCalledTimes(1)
    r = 'error'; a.touch(); await vi.advanceTimersByTimeAsync(DELAY)
    for (const ms of RETRY) { const n = save.mock.calls.length; await vi.advanceTimersByTimeAsync(ms - 1); expect(save.mock.calls.length).toBe(n); await vi.advanceTimersByTimeAsync(1); expect(save.mock.calls.length).toBe(n + 1) }
    expect(a.pending()).toBe(false); expect(save).toHaveBeenCalledTimes(5)   // 1 次成功 + 1 次失败 + 3 次重试
    a.failed(); expect(a.pending()).toBe(false)   // 用完了：不再排
    a.reset(); a.failed(); expect(a.pending()).toBe(true); a.stop()
  })
  test('只对断网、408、429、5xx 重试；401 / 403 / 413 / 422 不重试', () => {
    expect([undefined, 0, 408, 429, 500, 502].map((status) => retryable({ status }))).toEqual([true, true, true, true, true, true])
    expect([401, 403, 409, 413, 422].map((status) => retryable({ status }))).toEqual([false, false, false, false, false])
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

// ---------- 自审（#162）补的 ----------
const c409 = (rev = 9) => new ApiError(409, 'HTTP 409', 'draft_conflict', undefined, undefined, { message: '别人刚改过', draft_rev: rev, by: '李工', at: '2026-12-10T06:00:00Z' })
const unmountAll = () => { mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' }
const OV1 = () => moveNode(emptyOverlay(), 'c1', [10, 20], { auto: mockTwinLayout(), layout: mockTwinLayout(), freeze: freeze2D })
const lcOf = (key = KEY) => JSON.parse(localStorage.getItem(key))

describe('本地副本的 draft_rev 不被抹掉（自审必须修 1）', () => {
  test('恢复后副本里记的仍是旧的 draft_rev；再崩一次、再恢复，保存还是带旧的，照样报冲突', async () => {
    localStorage.setItem(KEY, JSON.stringify({ overlay: OV1(), rev: 3, count: 1, at: '2026-12-10T05:00:00Z' }))
    const put = vi.fn().mockRejectedValue(c409(5))
    await open({ twinSaveDraft: put })
    $('twin-ask-恢复').click(); await settle()
    expect(lcOf().rev).toBe(3)
    unmountAll()   // 没保存又崩了
    await open({ twinSaveDraft: put })
    $('twin-ask-恢复').click(); await settle(); $('twin-save').click(); await settle()
    expect(put.mock.calls.map((c) => c[1])).toEqual([3]); expect($('twin-conflict')).not.toBeNull()
  })
})

describe('冲突时自动保存真的停（自审必须修 2）', () => {
  test('保存在途时又改了（挂上了 30 秒计时），这次保存回 409、点了「继续编辑」：30 秒后不再发、冲突窗不再弹', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const d = deferred(), put = vi.fn().mockReturnValueOnce(d.p).mockRejectedValue(c409())
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); $('twin-save').click(); await settle()
    await move(cv, 'c2', 40)   // 在途：挂上 30 秒
    d.rej(c409()); await settle()
    expect($('twin-conflict')).not.toBeNull(); $('twin-conflict-keep').click(); await settle()
    await vi.advanceTimersByTimeAsync(DELAY * 2); await settle()
    expect(put).toHaveBeenCalledTimes(1); expect(document.querySelector('[data-testid="twin-conflict"][data-state="open"]')).toBeNull()
  })
})

describe('本地副本按项目 + 账号分开（自审必须修 3）', () => {
  test('A 账号的副本：B 账号打开同一个项目不问；A 打开别的项目也不问；还没拿到账号时不读不写', async () => {
    localStorage.setItem(KEY, JSON.stringify({ overlay: OV1(), rev: 5, count: 1, at: '2026-12-10T05:00:00Z' }))
    stub(); me.value = { ...fixtureMe('agent_admin') }   // 换成另一个账号
    const routes = [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }]
    const mountAt = async (path) => { const router = createRouter({ history: createMemoryHistory(), routes }); router.push(path); await router.isReady(); mounted.push(mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })); await settle() }
    await mountAt('/projects/21/twin')
    expect($('twin-editor-ask')).toBeNull()
    const cv = mounted[0].findComponent(Canvas); await move(cv, 'c1', 40)
    expect(lcOf('newco.twinEditor.local.21.agent_demo')).toMatchObject({ count: 1 }); expect(lcOf().rev).toBe(5)   // 各写各的，A 的那份没被动
    unmountAll(); me.value = fixtureMe('platform_admin')
    await mountAt('/projects/22/twin')
    expect($('twin-editor-ask')).toBeNull()
    unmountAll()
    const { cv: cv2 } = await open(); expect($('twin-editor-ask')).not.toBeNull(); $('twin-ask-不要了').click(); await settle()
    me.value = { ...me.value, username: undefined }   // 账号还没拿到（理论上门口已经拦了，这里只钉住不落到共用的键）
    await move(cv2, 'c1', 40)
    expect(localStorage.getItem('newco.twinEditor.local.21.undefined')).toBeNull(); expect(localStorage.getItem('newco.twinEditor.local.21.-')).toBeNull()
  })
  test('恢复提问不能点外面 / Esc 关掉，只有「恢复」「不要了」两个选择（关掉后一改就盖掉副本）', async () => {
    localStorage.setItem(KEY, JSON.stringify({ overlay: OV1(), rev: 5, count: 1, at: '2026-12-10T05:00:00Z' }))
    await open()
    const box = $('twin-editor-ask')
    expect([...box.querySelectorAll('button')].map((b) => b.textContent.trim()).filter(Boolean)).toEqual(['不要了', '恢复'])
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); await settle()
    expect($('twin-editor-ask')).not.toBeNull(); expect(lcOf()).not.toBeNull()
  })
  test('「不保存，离开」和「载入对方的」都删掉本地副本', async () => {
    let { cv, router } = await open()
    await move(cv, 'c1', 40); expect(lcOf()).not.toBeNull()
    router.push('/projects/21?tab=twin'); await settle(); $('twin-ask-不保存，离开').click(); await settle()
    expect(localStorage.getItem(KEY)).toBeNull(); expect(router.currentRoute.value.fullPath).toBe('/projects/21?tab=twin')
    unmountAll()
    ;({ cv } = await open({ twinSaveDraft: vi.fn().mockRejectedValue(c409()) }))
    await move(cv, 'c1', 40); $('twin-save').click(); await settle(); expect(lcOf()).not.toBeNull()
    api.twin.mockImplementation(async () => ST({ draft: { by: '李工', at: '2026-12-10T06:00:00Z', changes: 2 } }))
    $('twin-conflict-load').click(); await settle()
    expect(localStorage.getItem(KEY)).toBeNull()
  })
})

describe('发布前的保存和弹窗里的 409 / 422（自审必须修 4、建议 1）', () => {
  const VERS = async () => ({ items: [{ seq: 7 }] })
  test('发布前那次保存回 409：弹冲突窗、不开发布弹窗、不发布', async () => {
    const publish = vi.fn()
    const { cv } = await open({ twinSaveDraft: vi.fn().mockRejectedValue(c409()), twinPublish: publish, twinVersions: VERS })
    await move(cv, 'c1', 40); $('twin-editor-publish').click(); await settle()
    expect($('twin-conflict')).not.toBeNull(); expect($('twin-publish-dialog')).toBeNull(); expect(publish).not.toHaveBeenCalled()
  })
  test('存完读状态时别人又存了（draft_rev 比我们存上的大）：按冲突处理，不开发布弹窗', async () => {
    const { cv } = await open({ twinVersions: VERS })
    api.twin.mockImplementation(async () => ST({ draft_rev: 7, draft: { by: '李工', at: '2026-12-10T06:00:00Z', changes: 2, summary: '李工的' } }))
    await move(cv, 'c1', 40); $('twin-editor-publish').click(); await settle()   // 我们存上是 6，读回来是 7
    expect($('twin-publish-dialog')).toBeNull(); expect($('twin-conflict').textContent).toContain('别人刚改过这张图')
  })
  test('弹窗里发布回 409：读一次状态、发布按钮锁住；回 422：弹窗换成「有错误」，留在编辑器', async () => {
    const pub = vi.fn().mockRejectedValueOnce(new ApiError(409, 'HTTP 409', 'draft_conflict', undefined, undefined, { message: '别人刚改过', draft_rev: 9 }))
      .mockRejectedValueOnce(new ApiError(422, 'HTTP 422', 'twin_invalid', [{ level: 'error', code: 'dangling_pipe', msg: '悬空管道', ref: 'd1' }]))
    const { cv, router } = await open({ twinPublish: pub, twinVersions: VERS })
    api.twin.mockImplementation(async () => ST({ draft_rev: 6, draft: { changes: 1, summary: '移动 1 台' } }))
    await move(cv, 'c1', 40); $('twin-editor-publish').click(); await settle()
    const n = api.twin.mock.calls.length
    $('twin-publish-ok').click(); await settle()
    expect(api.twin.mock.calls.length).toBe(n + 1); expect($('twin-publish-ok').disabled).toBe(true); expect($('twin-publish-error')).not.toBeNull()
    $('twin-publish-dialog').querySelector('button[class*="outline"], button').click(); await settle()   // 关掉
    $('twin-editor-publish').click(); await settle(); $('twin-publish-ok').click(); await settle()
    expect($('twin-publish-dialog').textContent).toContain('还不能发布'); expect(router.currentRoute.value.fullPath).toBe('/projects/21/twin')
  })
})

describe('冲突的「对方发布了」判断用打开时的版本号（自审建议 2）', () => {
  test('窗口回前台先刷新出第 8 版，之后保存回 409：弹窗仍写「刚把草稿发布成了第 8 版」，不是「丢弃了」', async () => {
    const { cv } = await open({ twinSaveDraft: vi.fn().mockRejectedValue(c409()) })
    api.twin.mockImplementation(async () => ST({ published: { id: 8, seq: 8, mode: 'overlay' } }))
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => false }); document.dispatchEvent(new Event('visibilitychange')); await settle()
    await move(cv, 'c1', 40); $('twin-save').click(); await settle()
    expect($('twin-conflict').textContent).toContain('刚把草稿发布成了第 8 版'); expect($('twin-conflict').textContent).toContain('第 7 版改出来的')
    delete document.hidden
  })
})

describe('重试（自审建议 6–9）', () => {
  beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }))
  test('手动保存没存上（502）也自动重试；重试 3 次都失败就停，顶栏一直是「没保存上」', async () => {
    const put = vi.fn().mockRejectedValue(new ApiError(502, 'HTTP 502'))
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); $('twin-save').click(); await settle(); expect(toast.error).toHaveBeenCalledTimes(1)
    for (const ms of RETRY) await vi.advanceTimersByTimeAsync(ms)
    await vi.advanceTimersByTimeAsync(60000); await settle()
    expect(put).toHaveBeenCalledTimes(4); expect(state()).toBe('error'); expect(toast.error).toHaveBeenCalledTimes(1)   // 重试不出声
  })
  test('422 不重试；没存上时切走标签页不再发', async () => {
    const put = vi.fn().mockRejectedValue(new ApiError(422, 'HTTP 422'))
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); $('twin-save').click(); await settle()
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true }); document.dispatchEvent(new Event('visibilitychange')); await settle()
    await vi.advanceTimersByTimeAsync(30000); await settle()
    expect(put).toHaveBeenCalledTimes(1)
    delete document.hidden
  })
  test('自动保存在途时点保存：只排一次，不并发；冲突中 / 没改动时切走标签页不发', async () => {
    const d = deferred(), put = vi.fn().mockReturnValueOnce(d.p).mockResolvedValue({ draft_rev: 7 })
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); await vi.advanceTimersByTimeAsync(DELAY); await settle()
    expect(put).toHaveBeenCalledTimes(1)
    $('twin-save').click(); await settle(); expect(put).toHaveBeenCalledTimes(1)   // 在途：排队，不并发
    d.res({ draft_rev: 6 }); await settle(); expect(put).toHaveBeenCalledTimes(1)   // 排的那次内容一样：不发
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true }); document.dispatchEvent(new Event('visibilitychange')); await settle()
    expect(put).toHaveBeenCalledTimes(1)   // 没改动
    delete document.hidden
  })
})

describe('离开以后、离开确认框开着时不再自动存（第 1 轮评审：Codex 必须修 1、Opus 建议 1）', () => {
  beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }))
  const leave = async (router) => { router.push('/projects/21?tab=twin'); await settle(); $('twin-ask-不保存，离开').click(); await settle() }
  test('改 A、保存在途、再改 B、「不保存，离开」、卸载后那次 PUT 回 502：不再重试，本地副本仍是删掉的', async () => {
    const d = deferred(), put = vi.fn().mockReturnValueOnce(d.p).mockResolvedValue({ draft_rev: 9 })
    const { cv, router } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); $('twin-save').click(); await settle()
    await move(cv, 'c2', 40)
    await leave(router); expect(document.querySelector('[data-testid="twin-editor"]')).toBeNull()
    d.rej(new ApiError(502, 'HTTP 502')); await settle()
    await vi.advanceTimersByTimeAsync(RETRY[0]); await vi.advanceTimersByTimeAsync(DELAY * 2); await settle()
    expect(put).toHaveBeenCalledTimes(1); expect(localStorage.getItem(KEY)).toBeNull()
  })
  test('在途那次回来是成功、后面还排着一次（30 秒到点时在途，排上了）：卸载后不发排着的那次，也不写回本地副本', async () => {
    const d = deferred(), put = vi.fn().mockReturnValueOnce(d.p).mockResolvedValue({ draft_rev: 9 })
    const { cv, router } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); $('twin-save').click(); await settle()
    await move(cv, 'c2', 40); await vi.advanceTimersByTimeAsync(DELAY); await settle()   // 自动保存到点：在途，排在后面
    await leave(router)
    d.res({ draft_rev: 6 }); await settle(); await vi.advanceTimersByTimeAsync(DELAY * 2); await settle()
    expect(put).toHaveBeenCalledTimes(1); expect(localStorage.getItem(KEY)).toBeNull()
  })
  test('离开前已经排着重试（502 后 2 秒）：离开后计时清掉，不再发', async () => {
    const put = vi.fn().mockRejectedValue(new ApiError(502, 'HTTP 502'))
    const { cv, router } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); $('twin-save').click(); await settle(); expect(put).toHaveBeenCalledTimes(1)
    await leave(router)
    await vi.advanceTimersByTimeAsync(60000); await settle()
    expect(put).toHaveBeenCalledTimes(1)
  })
  test('离开确认框开着 60 秒：不自动存；点「取消」后从头计 30 秒再存', async () => {
    const put = vi.fn(async (sid, rev) => ({ draft_rev: rev + 1 }))
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); $('twin-editor-back').click(); await settle()
    expect($('twin-editor-ask').textContent).toContain('离开就丢了')
    await vi.advanceTimersByTimeAsync(60000); await settle()
    expect(put).not.toHaveBeenCalled(); expect(state()).toBe('dirty')
    ;[...$('twin-editor-ask').querySelectorAll('button')].find((b) => b.textContent.trim() === '取消').click(); await settle()
    await vi.advanceTimersByTimeAsync(DELAY - 1); expect(put).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1); await settle(); expect(put).toHaveBeenCalledTimes(1); expect(state()).toBe('saved')
  })
})

describe('离开确认框开着时的另外两条路（第 2 轮评审建议 1）', () => {
  beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }))
  afterEach(() => { delete document.hidden })
  const cancel = async () => { [...$('twin-editor-ask').querySelectorAll('button')].find((b) => b.textContent.trim() === '取消').click(); await settle() }
  test('框开着时切走标签页：不存；取消后从头计 30 秒再存', async () => {
    const put = vi.fn(async (sid, rev) => ({ draft_rev: rev + 1 }))
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); $('twin-editor-back').click(); await settle()
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true }); document.dispatchEvent(new Event('visibilitychange')); await settle()
    expect(put).not.toHaveBeenCalled(); expect(state()).toBe('dirty')
    await cancel(); await vi.advanceTimersByTimeAsync(DELAY); await settle(); expect(put).toHaveBeenCalledTimes(1)
  })
  test('框打开前已有一次在途的保存、框开着时回 502：2 秒后不重试；取消后从头计 30 秒再存', async () => {
    const d = deferred(), put = vi.fn().mockReturnValueOnce(d.p).mockResolvedValue({ draft_rev: 9 })
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); $('twin-save').click(); await settle()
    $('twin-editor-back').click(); await settle(); expect($('twin-editor-ask').textContent).toContain('离开就丢了')
    d.rej(new ApiError(502, 'HTTP 502')); await settle()
    await vi.advanceTimersByTimeAsync(RETRY[0] + 1000); await settle(); expect(put).toHaveBeenCalledTimes(1)
    await cancel(); await vi.advanceTimersByTimeAsync(DELAY - 1); expect(put).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1); await settle(); expect(put).toHaveBeenCalledTimes(2); expect(state()).toBe('saved')
  })
})

describe('「用我的覆盖」后旧预览作废（第 2 轮评审细节 1）', () => {
  test('存上后预览 P1 还在途 → 发布时发现别人存过 → 用我的覆盖（没改动）→ P1 比覆盖后的 P2 晚回来：丢掉 P1', async () => {
    const pv = []
    const { cv } = await open({ twinVersions: async () => ({ items: [{ seq: 7 }] }) })
    api.twinPreview.mockImplementation(() => { const d = deferred(); pv.push(d); return d.p })
    await move(cv, 'c1', 40); $('twin-save').click(); await settle(); expect(pv.length).toBe(1)
    api.twin.mockImplementation(async () => ST({ draft_rev: 9, draft: { by: '李工', at: '2026-12-10T06:00:00Z', changes: 2 } }))
    $('twin-editor-publish').click(); await settle(); expect($('twin-conflict')).not.toBeNull()
    $('twin-conflict-overwrite').click(); await settle(); expect(api.twinSaveDraft).toHaveBeenCalledTimes(2); expect(pv.length).toBe(2)
    pv[1].res({ issues: [{ level: 'error', code: 'dangling_pipe', msg: '覆盖后的', ref: 'd1' }] }); await settle()
    pv[0].res({ issues: [{ level: 'warn', code: 'unbound_point', msg: '覆盖前的', ref: 'f2' }] }); await settle()
    expect(bar()).toContain('覆盖后的'); expect(bar()).not.toContain('覆盖前的')
  })
})

describe('429 的 Retry-After（第 1 轮评审细节）', () => {
  test('秒数和 HTTP 日期都认，最多等 60 秒；不是 429 / 503、没有、看不懂就按 2、5、15 秒', () => {
    const e = (status, retryAfter) => Object.assign(new ApiError(status, 'x'), { retryAfter })
    const now = Date.parse('2026-12-10T06:00:00Z')
    expect(retryAfterMs(e(429, '20'))).toBe(20000)
    expect(retryAfterMs(e(503, '600'))).toBe(MAX_WAIT)
    expect(retryAfterMs(e(429, 'Thu, 10 Dec 2026 06:00:30 GMT'), now)).toBe(30000)
    expect([retryAfterMs(e(429, null)), retryAfterMs(e(429, 'abc')), retryAfterMs(e(502, '20'))]).toEqual([null, null, null])
  })
  test('自动保存回 429、让等 20 秒：2 秒时不重试，20 秒时才重试', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const put = vi.fn().mockRejectedValueOnce(Object.assign(new ApiError(429, 'HTTP 429'), { retryAfter: '20' })).mockResolvedValue({ draft_rev: 9 })
    const { cv } = await open({ twinSaveDraft: put })
    await move(cv, 'c1', 40); await vi.advanceTimersByTimeAsync(DELAY); await settle(); expect(put).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(19999); expect(put).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1); await settle(); expect(put).toHaveBeenCalledTimes(2); expect(state()).toBe('saved')
  })
})
