// 孪生图编辑器 E2a：外壳、保存和冲突（编辑器设计 §3.1、§3.3、§3.4、§3.6、§3.7、§5）。
// 纯函数（视窗、取整、保存）直接测；路由门口和编辑器用真组件，只 mock 接口（画布抛 move 用 $emit 模拟）。
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.reject(new Error(`没 mock：${String(k)}`))) }) }))
import { me } from '../src/admin/me.js'
import { ApiError } from '../src/admin/api.js'
import { zoomAt, fitView, toGraph, clampZ, rnd, dropPipes, overlaps, placeLabel } from '../src/admin/twin-editor/view.js'
import { makeSaver } from '../src/admin/twin-editor/saver.js'
import { moveNode, emptyOverlay, OVERLAY_SCHEMA } from '../src/admin/twin-editor/model.js'
import { snapMove } from '../src/admin/twin-editor/snap.js'
import { freeze2D } from '../src/twin/state.js'
import { mockTwinLayout } from '../src/api/mock.js'
import TwinEditor from '../src/admin/views/TwinEditor.vue'
import Canvas from '../src/admin/twin-editor/Canvas.vue'
// 快捷键按 Mac 的写法断言（⌘Z）；happy-dom 的 platform 随跑测试的机器变，钉成 Mac
beforeEach(() => Object.defineProperty(navigator, 'platform', { configurable: true, get: () => 'MacIntel' }))
afterEach(() => { delete navigator.platform })

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const mounted = []
const gone = (s) => !$(s) || $(s).dataset.state === 'closed'
const anim = Element.prototype.animate
beforeEach(() => { Element.prototype.animate = undefined })   // 弹窗动画：happy-dom 的 Animation.cancel 会抛 AbortError，同 alarm-actions.vitest.js
afterEach(() => { Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k]; globalThis.localStorage?.clear?.() })
const conflict409 = (rev) => new ApiError(409, 'HTTP 409', 'draft_conflict', undefined, undefined, { message: '别人刚改过', draft_rev: rev, by: '李工', at: new Date(Date.now() - 4 * 60e3).toISOString() })

describe('视窗和取整（view.js）', () => {
  test('以鼠标为中心缩放：鼠标下面的图坐标不变；缩放夹在 25%–400%', () => {
    const v = { x: 100, y: 50, z: 1 }, at = toGraph(v, 300, 200)
    const v2 = zoomAt(v, 2, 300, 200)
    expect(toGraph(v2, 300, 200)).toEqual(at)
    expect(zoomAt(v, 99, 0, 0).z).toBe(4); expect(clampZ(0.01)).toBe(0.25)
  })
  test('适应窗口：整幅居中放进画布，最大 100%', () => {
    const f = { x: 0, y: 0, w: 2000, h: 600 }, v = fitView(f, 1040, 700, 20)
    expect(v.z).toBeCloseTo(0.5); expect(toGraph(v, 520, 350)).toEqual([1000, 300])   // 画布中心对着整幅中心
    expect(fitView({ x: 0, y: 0, w: 100, h: 100 }, 1000, 800).z).toBe(1)
  })
  test('等间距吸附给半像素时，拖动中画的位置 = 松开后存进改动层的位置（评审意见：取整要一致）', () => {
    const others = [{ id: 'a', x: 0, y: 0, w: 100, h: 60 }, { id: 'b', x: 301, y: 0, w: 100, h: 60 }]
    const s = snapMove({ x: 151, y: 0, w: 100, h: 60 }, others)
    expect(s.x).toBe(150.5)   // 两个邻居正中间是半像素
    const ctx = { auto: { view2d: { nodes: { m: [0, 400] } } } }
    for (const x of [s.x, -2.5, 0.5, -0.5, 7.4999]) {
      const stored = moveNode(emptyOverlay(), 'm', [x, 33.5], ctx).views['2d'].nodes.m
      expect(JSON.stringify([rnd(x), rnd(33.5)])).toBe(JSON.stringify(stored))   // -0 和 0 存出来一样
      expect(Object.is(rnd(x), -0)).toBe(false)
    }
  })
})

test('未摆放的设备不在图上：去掉连着它们的工艺连线和拓扑管道，别的不动', () => {
  const L = { devices: [], links: [['c1', 'v1'], ['c4', 'v1'], ['v1', 'd1']], topology: { pipes: [{ id: 'p1', a: ['c4'], b: ['v1'] }, { id: 'p2', a: ['v1'], b: ['d1'] }] } }
  const o = dropPipes(L, new Set(['c4']))
  expect(o.links).toEqual([['c1', 'v1'], ['v1', 'd1']]); expect(o.topology.pipes.map((p) => p.id)).toEqual(['p2'])
  expect(dropPipes(L, new Set())).toBe(L); expect(dropPipes({ devices: [] }, new Set(['c4']))).toEqual({ devices: [] })
})

test('拖动中的重叠判断：相交算、贴边不算、分开不算（按占位，含名称行）', () => {
  const b = { x: 100, y: 100, w: 100, h: 100 }
  expect(overlaps(b, [{ id: 'a', x: 180, y: 120, w: 100, h: 100 }]).map((o) => o.id)).toEqual(['a'])
  expect(overlaps(b, [{ id: 'edge', x: 200, y: 100, w: 100, h: 100 }, { id: 'far', x: 400, y: 100, w: 100, h: 100 }])).toEqual([])
})

test('对齐线文字的位置：下端会压到管道或坐标小黑条就放上端；都压到时画成小胶囊（clear = false）', () => {
  const up = { x: 100, y: 50, a: 'start' }, down = { x: 100, y: 400, a: 'start' }, W = 120, H = 18
  expect(placeLabel([up, down], W, H, [], [])).toMatchObject({ y: 50, clear: true })   // 都空：取前面的
  const pipe = [[[0, 46], [400, 46]]]   // 一根横管正好从上端文字中间穿过
  expect(placeLabel([up, down], W, H, [], pipe)).toMatchObject({ y: 400, clear: true })
  const chip = { x: 160, y: 396, w: 200, h: 22 }   // 坐标小黑条压在下端
  expect(placeLabel([down, up], W, H, [chip], [])).toMatchObject({ y: 50, clear: true })
  const r = placeLabel([up, down], W, H, [chip], pipe)
  expect(r.clear).toBe(false); expect(r.box).toMatchObject({ w: W, h: H })   // 两头都压着：画胶囊底，框的大小就是文字框
  expect(placeLabel([up], W, H, [], [[[100, 0], [100, 30]]]).clear).toBe(true)   // 竖管在文字框外面（框上沿 ≈ 38）不算
})

describe('保存（saver.js，§3.6 draft_rev 表）', () => {
  const OV = (n) => ({ schema: OVERLAY_SCHEMA, views: { '2d': { nodes: { c1: [n, 0] } } } })
  test('内容没变不发请求；变了带 draft_rev 存，换上返回的新 draft_rev', async () => {
    let cur = OV(1); const put = vi.fn(async (rev) => ({ draft_rev: rev + 1, at: 't' }))
    const s = makeSaver(put, () => cur); s.open(5, OV(1))
    expect(await s.save()).toBe('same'); expect(put).not.toHaveBeenCalled()
    cur = { views: { '2d': { nodes: { c1: [1, 0] } } }, schema: OVERLAY_SCHEMA }   // 键的顺序不算改动
    expect(await s.save()).toBe('same')
    cur = OV(2); expect(await s.save()).toBe('ok')
    expect(put).toHaveBeenCalledWith(5, OV(2)); expect(s.rev).toBe(6); expect(s.dirty()).toBe(false)
  })
  test('同一时间只发一个；保存期间又改了：改动不丢、仍算没保存，下一次存的是最新内容', async () => {
    let cur = OV(2), done; const put = vi.fn(() => new Promise((r) => { done = r }))
    const s = makeSaver(put, () => cur); s.open(5, OV(1))
    const a = s.save()
    cur = OV(3)   // 保存 A 还没回来就改了 B
    expect(await s.save()).toBe('queued'); expect(put).toHaveBeenCalledTimes(1)
    done({ draft_rev: 6, at: 't' }); await settle()
    expect(put).toHaveBeenCalledTimes(2); expect(put.mock.calls[1]).toEqual([6, OV(3)])   // 排在后面的那次用 A 返回的 draft_rev、带上 B
    expect(s.saved).toEqual(OV(2))   // B 还没存上
    done({ draft_rev: 7, at: 't2' }); expect(await a).toBe('ok'); expect(s.rev).toBe(7); expect(s.dirty()).toBe(false)
  })
  test('409：本地改动不动、记下对方；「用我的覆盖」带 409 里的 draft_rev，再 409 再报冲突；其他错误是 error', async () => {
    const cur = OV(2), put = vi.fn().mockRejectedValueOnce(conflict409(9)).mockRejectedValueOnce(conflict409(10)).mockResolvedValueOnce({ draft_rev: 11, at: 't' })
    const s = makeSaver(put, () => cur); s.open(5, OV(1))
    expect(await s.save()).toBe('conflict'); expect(s.status).toBe('conflict'); expect(s.conflict).toMatchObject({ draft_rev: 9, by: '李工' }); expect(s.dirty()).toBe(true)
    expect(await s.overwrite()).toBe('conflict'); expect(put.mock.calls[1][0]).toBe(9)
    expect(await s.overwrite()).toBe('ok'); expect(put.mock.calls[2][0]).toBe(10); expect(s.status).toBe('saved'); expect(s.conflict).toBe(null)
    const s2 = makeSaver(vi.fn().mockRejectedValue(new ApiError(500, '坏了')), () => cur); s2.open(1, OV(1))
    expect(await s2.save()).toBe('error'); expect(s2.status).toBe('error')
  })
})

// ---------- 路由门口和编辑器 ----------
const as = (role) => { me.value = fixtureMe(role) }
const P = { id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }
const STATUS = (o = {}) => ({ station_id: 21, source: 'db', published: { id: 7, seq: 7, mode: 'overlay' }, draft_rev: 3, draft: null, can_edit: true, issues: {}, devices: {}, ...o })
function stub(o = {}) {
  Object.assign(api, {
    project: async () => P, twin: vi.fn(async () => STATUS(o.status)), twinLive: async () => ({ devices: {} }),
    twinDraft: vi.fn(async () => ({ draft_rev: 5, mode: null, content: null, by: null, at: null })),   // 状态接口说 3，草稿接口说 5（中间有人建了草稿又丢弃）
    twinExport: async () => ({ schema: OVERLAY_SCHEMA }), twinPreview: vi.fn(async () => ({ layout: mockTwinLayout(), issues: [] })),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })), ...o.api,
  })
}
const mm = (phone) => { window.matchMedia = (q) => ({ matches: phone && q.includes('max-width'), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }) }
async function open(path = '/projects/21/twin') {
  const routes = [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }]
  const router = createRouter({ history: createMemoryHistory(), routes }); router.push(path); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle(); return { w, router }
}

describe('入口和拦截（§3.1、§5）', () => {
  test('只读角色直接敲地址：「没有编辑权限」+ 回到孪生图页签，不读草稿', async () => {
    mm(false); as('viewer'); stub(); await open()
    expect($('twin-notice').textContent).toContain('没有编辑权限'); expect($('twin-editor')).toBeNull(); expect(api.twinDraft).not.toHaveBeenCalled()
  })
  test('有写能力但这个项目编辑不了（can_edit = false）：编辑器显示「没有编辑权限」；客户看到的是仓库文件：不能编辑', async () => {
    mm(false); as('platform_admin'); stub({ status: { can_edit: false } }); await open()
    expect($('twin-notice').textContent).toContain('没有编辑权限'); expect(api.twinDraft).not.toHaveBeenCalled()
    mounted.splice(0).forEach((w) => w.unmount()); stub({ status: { source: 'repo', published: null } }); await open()
    expect($('twin-notice').textContent).toContain('这个站的图现在由文件管')
  })
  test('客户看到的是默认图（TWIN_AUTO 关）：顶栏短短写「基于自动图」，不说「基于默认图」；发布后换掉默认图写在悬停提示里（E3d）', async () => {
    mm(false); as('platform_admin'); stub({ status: { source: 'default', published: null } }); await open()
    expect($('twin-base').textContent).toBe('基于自动图'); expect($('twin-base').getAttribute('title')).toBe('客户现在看到的是默认图，发布后换成这张')
    mounted.splice(0).forEach((w) => w.unmount()); stub({ status: { source: 'mystery', published: null } }); await open()
    expect($('twin-base').textContent).toBe('基于自动图'); expect($('twin-base').hasAttribute('title')).toBe(false)
  })
})

describe('编辑器（§3.3、§3.4）', () => {
  const start = async (o) => { mm(false); as('platform_admin'); stub(o); const r = await open(); return { ...r, cv: r.w.findComponent(Canvas) } }
  const pos = freeze2D(mockTwinLayout()).c1
  test('打开：顶栏站名、基于第 7 版；第一次拖动先固化整张图（一步撤销回到完全自动）；点一下没挪动不进撤销栈', async () => {
    const { cv } = await start()
    expect($('twin-editor-title').textContent).toBe('华东精密 · 一号空压站'); expect($('twin-editor').textContent).toContain('基于第 7 版')
    expect($('twin-undo').disabled).toBe(true); expect($('twin-save-state').dataset.state).toBe('clean')
    cv.vm.$emit('move', 'c1', [pos[0], pos[1]]); await settle()   // 原地（固化后和现在一模一样）
    expect($('twin-undo').disabled).toBe(true); expect($('twin-save-state').dataset.state).toBe('clean')
    cv.vm.$emit('move', 'c1', [pos[0] + 40, pos[1]]); await settle()
    expect($('twin-undo').disabled).toBe(false); expect($('twin-undo').title).toBe('撤销：移动 1# 空压机（⌘Z）')
    expect(cv.props('layout').view2d.nodes.c1).toEqual([pos[0] + 40, pos[1]])
    expect(Object.keys(cv.props('layout').view2d.nodes).length).toBeGreaterThan(5)
    expect($('twin-save-state').dataset.state).toBe('dirty')
    $('twin-undo').click(); await settle()
    expect(cv.props('layout').view2d.nodes.c1).toEqual(pos); expect($('twin-save-state').dataset.state).toBe('clean')
    $('twin-redo').click(); await settle(); expect(cv.props('layout').view2d.nodes.c1).toEqual([pos[0] + 40, pos[1]])
  })
  test('保存带草稿接口给的 draft_rev（5，不是状态接口的 3），不出冲突；存完顶栏「已保存」、有草稿徽标', async () => {
    const { cv } = await start()
    cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    $('twin-save').click(); await settle()
    expect(api.twinSaveDraft).toHaveBeenCalledTimes(1); expect(api.twinSaveDraft.mock.calls[0][1]).toBe(5)
    expect(api.twinSaveDraft.mock.calls[0][2].views['2d'].nodes.c1).toEqual([pos[0], pos[1] + 30])
    expect($('twin-save-state').dataset.state).toBe('saved'); expect($('twin-editor').textContent).toContain('草稿')
    $('twin-save').click(); await settle(); expect(api.twinSaveDraft).toHaveBeenCalledTimes(1)   // 没改过不再发
  })
  test('冲突：弹窗（对方是谁、几处改动），默认「继续编辑」保留本地改动；「用我的覆盖」带 409 里的 draft_rev', async () => {
    const save = vi.fn().mockRejectedValueOnce(conflict409(9)).mockResolvedValueOnce({ draft_rev: 10, at: '2026-12-10T06:40:00Z' })
    const { cv } = await start({ api: { twinSaveDraft: save } })
    api.twin.mockResolvedValue(STATUS({ draft: { by: '李工', changes: 3, summary: '移动 3 台' } }))
    cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    $('twin-save').click(); await settle()
    expect($('twin-conflict').textContent).toContain('别人刚改过这张图'); expect($('twin-conflict').textContent).toContain('李工在 4 分钟前保存了草稿')
    expect($('twin-conflict').textContent).toContain('1 处改动：挪了 1 台设备'); expect($('twin-conflict').textContent).toContain('3 处改动：移动 3 台')
    expect($('twin-conflict').textContent).toContain('发布过的第 7 版不受影响')
    $('twin-conflict-keep').click(); await settle()
    expect(gone('twin-conflict')).toBe(true); expect($('twin-save-state').dataset.state).toBe('conflict')
    expect(cv.props('layout').view2d.nodes.c1).toEqual([pos[0], pos[1] + 30])
    $('twin-save-state').querySelector('button').click(); await settle()
    $('twin-conflict-overwrite').click(); await settle()
    expect(save.mock.calls[1][1]).toBe(9); expect(gone('twin-conflict')).toBe(true); expect($('twin-save-state').dataset.state).toBe('saved')
  })
  test('对方已经发布了草稿：弹窗写「刚把草稿发布成了第 8 版」，「载入第 8 版」整份重读、撤销栈清空', async () => {
    const { cv } = await start({ api: { twinSaveDraft: vi.fn().mockRejectedValue(conflict409(9)) } })
    cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    api.twin.mockResolvedValue(STATUS({ published: { id: 8, seq: 8, mode: 'overlay' } }))
    $('twin-save').click(); await settle()
    expect($('twin-conflict').textContent).toContain('李工 刚把草稿发布成了第 8 版'); expect($('twin-conflict').textContent).toContain('发布它会盖掉第 8 版里对方的改动')
    $('twin-conflict-load').click(); await settle()
    expect(api.twinDraft).toHaveBeenCalledTimes(2); expect($('twin-undo').disabled).toBe(true); expect($('twin-editor').textContent).toContain('基于第 8 版')
  })
  test('对方丢弃了草稿：弹窗写「刚丢弃了草稿」；「存成新草稿」带 409 里的 draft_rev；对方发布了时也一样', async () => {
    for (const [kind, status, copy] of [['discarded', {}, '李工 刚丢弃了草稿'], ['published', { published: { id: 8, seq: 8, mode: 'overlay' } }, '刚把草稿发布成了第 8 版']]) {
      const save = vi.fn().mockRejectedValueOnce(conflict409(12)).mockResolvedValueOnce({ draft_rev: 13, at: '2026-12-10T06:40:00Z' })
      const { cv } = await start({ api: { twinSaveDraft: save } })
      cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
      api.twin.mockResolvedValue(STATUS(status))   // 草稿没了；published.seq 没变 = 丢弃，变了 = 发布
      $('twin-save').click(); await settle()
      expect($('twin-conflict').textContent, kind).toContain(copy); expect($('twin-conflict').textContent).toContain('你这边还有 1 处改动没保存')
      if (kind === 'discarded') { expect($('twin-conflict-load').textContent).toBe('丢掉我的'); expect($('twin-conflict').textContent).toContain('发布过的第 7 版不受影响') }
      $('twin-conflict-overwrite').click(); await settle()
      expect(save.mock.calls[1][1]).toBe(12); expect(save.mock.calls[1][2].views['2d'].nodes.c1).toEqual([pos[0], pos[1] + 30])
      expect(gone('twin-conflict')).toBe(true); expect($('twin-save-state').dataset.state).toBe('saved')
      mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    }
  })
  test('冲突后状态接口也读失败：按「对方存了草稿」处理，对方的改动数写「没读到」，不出空白', async () => {
    const { cv } = await start({ api: { twinSaveDraft: vi.fn().mockRejectedValue(conflict409(9)) } })
    cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    api.twin.mockRejectedValue(new ApiError(502, '网关错误'))
    $('twin-save').click(); await settle()
    const t = $('twin-conflict').textContent
    expect(t).toContain('别人刚改过这张图'); expect(t).toContain('改了哪些没读到'); expect(t).toContain('李工那份草稿里的改动会被盖掉'); expect(t).not.toMatch(/那\s+处/)
  })
  test('有对话框时 ⌘S / ⌘Z 不执行，也不放给浏览器（不弹「另存为」）', async () => {
    const { cv } = await start()
    cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    $('twin-relayout').click(); await settle(); expect($('twin-editor-ask').textContent).toContain('清掉全部手工位置')
    for (const key of ['s', 'z']) {
      const e = new KeyboardEvent('keydown', { key, metaKey: true, cancelable: true }); window.dispatchEvent(e)
      expect(e.defaultPrevented, key).toBe(true)
    }
    await settle(); expect(api.twinSaveDraft).not.toHaveBeenCalled(); expect($('twin-undo').disabled).toBe(false)
  })
  test('关标签页：有改动才拦（preventDefault + returnValue）', async () => {
    const { cv } = await start()
    const ev = () => { const e = new Event('beforeunload', { cancelable: true }); e.returnValue = undefined; window.dispatchEvent(e); return e }
    expect(ev().defaultPrevented).toBe(false)
    cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    const e = ev(); expect(e.defaultPrevented).toBe(true); expect(e.returnValue).toBe('')
  })
  test('「保存并离开」：存上了才走；存出 409 留在编辑器、弹冲突窗', async () => {
    let r = await start()
    r.cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    $('twin-editor-back').click(); await settle(); $('twin-ask-保存并离开').click(); await settle()
    expect(api.twinSaveDraft).toHaveBeenCalledTimes(1); expect(r.router.currentRoute.value.fullPath).toBe('/projects/21?tab=twin')
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    r = await start({ api: { twinSaveDraft: vi.fn().mockRejectedValue(conflict409(9)) } })
    r.cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    $('twin-editor-back').click(); await settle(); $('twin-ask-保存并离开').click(); await settle()
    expect(r.router.currentRoute.value.path).toBe('/projects/21/twin'); expect($('twin-conflict').textContent).toContain('选一种处理')
    expect(gone('twin-editor-ask')).toBe(true)
    $('twin-conflict-keep').click(); await settle(); $('twin-editor-back').click(); await settle()
    expect($('twin-editor-ask').textContent).toContain('有改动没保存')   // 那次没走成，之后离开照样先问
  })
  test('「保存并离开」时正好有一次保存在途：等它回来再走，不是点了没反应', async () => {
    let done; const put = vi.fn(() => new Promise((r) => { done = r }))
    const { cv, router } = await start({ api: { twinSaveDraft: put } })
    cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    $('twin-save').click(); await settle(); expect($('twin-save-state').dataset.state).toBe('saving')
    $('twin-editor-back').click(); await settle(); $('twin-ask-保存并离开').click(); await settle()
    expect(router.currentRoute.value.path).toBe('/projects/21/twin'); expect($('twin-editor-ask')).not.toBeNull()   // 还在等，确认框留着（按钮不可点）
    done({ draft_rev: 6, at: '2026-12-10T06:40:00Z' }); await settle()
    expect(put).toHaveBeenCalledTimes(1); expect(router.currentRoute.value.fullPath).toBe('/projects/21?tab=twin')
  })
  test('没有设备：「还没有设备，所以没有图」；第一次打开失败：写原因，点重试打开成功、出画布', async () => {
    let r = await start({ api: { twinPreview: vi.fn(async () => ({ layout: { ...mockTwinLayout(), devices: [] }, issues: [] })) } })
    expect($('twin-notice').textContent).toContain('还没有设备，所以没有图'); expect($('twin-canvas')).toBeNull()
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    r = await start({ api: { twinDraft: vi.fn().mockRejectedValueOnce(new ApiError(502, '网关错误')).mockResolvedValue({ draft_rev: 5, mode: null, content: null }) } })
    expect($('twin-notice').textContent).toContain('没打开'); expect($('twin-canvas')).toBeNull()
    $('twin-editor-retry').click(); await settle()
    expect($('twin-notice')).toBeNull(); expect($('twin-canvas')).not.toBeNull(); expect(r.cv.exists() || r.w.findComponent(Canvas).exists()).toBe(true)
  })
  test('冲突弹窗打开时焦点在「继续编辑」上（Enter / 空格就是最不丢东西的那个）', async () => {
    const { cv } = await start({ api: { twinSaveDraft: vi.fn().mockRejectedValue(conflict409(9)) } })
    cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    $('twin-save').click(); await settle()
    expect(document.activeElement).toBe($('twin-conflict-keep'))
  })
  test('有改动没保存时离开先问；「不保存，离开」才走', async () => {
    const { cv, router } = await start()
    cv.vm.$emit('move', 'c1', [pos[0], pos[1] + 30]); await settle()
    $('twin-editor-back').click(); await settle()
    expect(router.currentRoute.value.path).toBe('/projects/21/twin'); expect($('twin-editor-ask').textContent).toContain('有改动没保存')
    $('twin-ask-不保存，离开').click(); await settle()
    expect(router.currentRoute.value.fullPath).toBe('/projects/21?tab=twin')
  })
  test('整份导入的图（full）：画服务端合并的图、只能看，顶部写明原因', async () => {
    const { cv } = await start({ api: { twinDraft: vi.fn(async () => ({ draft_rev: 2, mode: 'full', content: { schema: 'newco.twin.site/2', assets: [] }, at: 't' })) } })
    expect($('twin-full-banner').textContent).toContain('整份导入的文件'); expect(cv.props('preview')).toBe(true); expect($('twin-save')).toBeNull()
    expect(api.twinPreview).toHaveBeenCalledWith(21, { source: 'draft' })
  })
})
