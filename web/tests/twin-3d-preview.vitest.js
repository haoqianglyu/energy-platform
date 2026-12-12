// 管理平台里的 3D 预览（强哥 12-12「2D 结束之后给一个 3D 的预览，不用非得去看板平台」）：
// 编辑器顶栏「编辑 / 2D 预览 / 3D 预览」、发布弹窗「先看 3D」、孪生图页签和手机只读预览的「2D / 3D」。
// Twin3D（three.js）换成桩：只看收到的 props 和它抛的事件；设备够不够（admin/twin3d.js）由测试控制。真组件，只 mock 接口。
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick, defineComponent } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const gl = vi.hoisted(() => ({ ok: true, last: null }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: Object.assign(() => {}, { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() }) }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0 })) }) }))
vi.mock('../src/admin/twin3d.js', () => ({ twin3dOk: () => gl.ok, env3d: () => (gl.ok ? { phone: false, webgl2: true, dpr: 1 } : null) }))
vi.mock('../src/components/twin/Twin3D.vue', () => ({ __esModule: true,
  default: defineComponent({
    props: ['layout', 'live', 'selected', 'theme', 'quality', 'views'], emits: ['select', 'error', 'slow', 'shot'],
    setup(p, { emit }) { gl.last = { p, emit }; return () => h('div', { 'data-testid': 'twin3d-stub' }) },
  }),
}))
import { me } from '../src/admin/me.js'
import { OVERLAY_SCHEMA } from '../src/admin/twin-editor/model.js'
import { freeze2D } from '../src/twin/state.js'
import { mockTwinLayout } from '../src/api/mock.js'
import '../src/admin/views/TwinEditor.vue'
import Canvas from '../src/admin/twin-editor/Canvas.vue'
import TwinTab from '../src/admin/components/TwinTab.vue'
import TwinPublishDialog from '../src/admin/components/TwinPublishDialog.vue'

const settle = async () => { for (let i = 0; i < 12; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const mounted = []
let anim, mm, phone = false
beforeEach(() => {
  gl.ok = true; gl.last = null; phone = false
  anim = Element.prototype.animate; Element.prototype.animate = undefined; mm = window.matchMedia
  window.matchMedia = (q) => ({ matches: phone && /max-width/.test(q), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = fixtureMe('platform_admin')
})
afterEach(() => {
  while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } }
  document.body.innerHTML = ''; Element.prototype.animate = anim; window.matchMedia = mm
  for (const k of Object.keys(api)) delete api[k]; globalThis.localStorage?.clear?.()
})

const P = { id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }
const ST = { station_id: 21, source: 'db', published: { id: 7, seq: 7, mode: 'overlay' }, draft_rev: 3, draft: null, can_edit: true, issues: {}, devices: {} }
function stub() {
  Object.assign(api, {
    project: async () => P, twin: async () => ST,
    twinLive: async () => ({ devices: { c1: { state: 'LOAD', values: [] } } }),
    twinDraft: async () => ({ draft_rev: 5, mode: null, content: null }), twinExport: async () => ({ schema: OVERLAY_SCHEMA }),
    twinPreview: vi.fn(async () => ({ layout: mockTwinLayout(), issues: [] })),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })),
  })
}
async function editor() {
  stub()
  const routes = [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }]
  const router = createRouter({ history: createMemoryHistory(), routes }); router.push('/projects/21/twin'); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle()
  return { w, cv: () => w.findComponent(Canvas) }
}
const pressed = (s) => $(s)?.getAttribute('aria-pressed')

describe('编辑器：编辑 / 2D 预览 / 3D 预览', () => {
  test('3D 预览画的是画布上这份（含刚拖、没保存的位置）；画布、右栏、底栏都收起，只看不改', async () => {
    const { cv } = await editor()
    expect(pressed('twin-mode-edit')).toBe('true'); expect($('twin-mode-3d')).not.toBeNull()
    const [x, y] = freeze2D(mockTwinLayout()).c1
    cv().vm.$emit('move', 'c1', [x + 40, y]); await settle()
    $('twin-mode-3d').click(); await settle()
    expect($('twin3d-stub')).not.toBeNull(); expect($('twin-canvas')).toBeNull()
    expect($('twin-panel')).toBeNull(); expect($('twin-issue-bar')).toBeNull(); expect($('twin-panel-toggle')).toBeNull()
    expect(gl.last.p.layout.view2d.nodes.c1).toEqual([x + 40, y])
    expect(gl.last.p.layout.devices.map((d) => d.id)).toEqual(mockTwinLayout().devices.map((d) => d.id))
    expect(gl.last.p.live.devices.c1.state).toBe('LOAD'); expect(gl.last.p.quality.tier).toBe('high')
    expect($('twin-3d-banner').textContent).toContain('含没发布的改动')
    // 回到编辑：画布回来，刚才那步还能撤销
    $('twin-mode-edit').click(); await settle()
    expect($('twin3d-stub')).toBeNull(); expect(cv().props('preview')).toBe(false); expect($('twin-undo').disabled).toBe(false)
  })
  test('3D 里点设备选中，再点取消；2D 预览照旧（画布只读）', async () => {
    const { cv } = await editor()
    $('twin-mode-3d').click(); await settle()
    gl.last.emit('select', 'c1'); await settle(); expect(gl.last.p.selected).toBe('c1')
    gl.last.emit('select', 'c1'); await settle(); expect(gl.last.p.selected).toBeNull()
    $('twin-mode-2d').click(); await settle()
    expect($('twin3d-stub')).toBeNull(); expect(cv().props('preview')).toBe(true); expect(pressed('twin-mode-2d')).toBe('true')
  })
  test('3D 出错 / 太卡：退回 2D 预览并写原因；再点 3D 原因消失', async () => {
    await editor()
    $('twin-mode-3d').click(); await settle(); gl.last.emit('error', new Error('lost')); await settle()
    expect($('twin3d-stub')).toBeNull(); expect(pressed('twin-mode-2d')).toBe('true'); expect($('twin-3d-fallback').textContent).toContain('WebGL')
    $('twin-mode-3d').click(); await settle(); expect($('twin-3d-fallback')).toBeNull()
    gl.last.emit('slow', 80); await settle(); expect($('twin-3d-fallback').textContent).toContain('80 ms')
  })
  test('设备不够（没有 WebGL 等）：不出「3D 预览」', async () => {
    gl.ok = false; await editor()
    expect($('twin-mode-edit')).not.toBeNull(); expect($('twin-mode-2d')).not.toBeNull(); expect($('twin-mode-3d')).toBeNull()
  })
})

describe('发布弹窗「先看 3D」', () => {
  const dlg = (props) => { const w = mount(TwinPublishDialog, { props: { open: true, project: { id: 21 }, status: { ...ST, draft: { changes: 1 } }, nextSeq: 8, ...props }, attachTo: document.body }); mounted.push(w); return w }
  test('编辑器里给（view3d）：点了抛 view3d；页签里不给', async () => {
    stub()
    let w = dlg({ view3d: true }); await settle()
    $('twin-publish-3d').click(); await settle(); expect(w.emitted('view3d')).toHaveLength(1)
    mounted.pop().unmount(); document.body.innerHTML = ''
    dlg({}); await settle(); expect($('twin-publish-dialog')).not.toBeNull(); expect($('twin-publish-3d')).toBeNull()
  })
})

describe('孪生图页签：预览「2D / 3D」', () => {
  const STATUS = { ...ST, station_code: 'st-21', twin_auto: true, fallback: null, published: { id: 37, seq: 7, mode: 'overlay', current: true }, draft: null, issues: { of: 'published', error: 0, warn: 0, info: 0 } }
  async function tab() {
    Object.assign(api, { twin: vi.fn(async () => STATUS), twinVersions: async () => ({ items: [], total: 0 }), twinPreview: vi.fn(async () => ({ used: 'pick', layout: mockTwinLayout(), issues: [] })), twinLive: async () => ({ devices: {} }) })
    const w = mount(TwinTab, { props: { project: P, devcfg: true }, attachTo: document.body }); mounted.push(w); await settle(); return w
  }
  test('点 3D 画正在看的那一份；出错退回 2D 写原因；设备不够不出开关', async () => {
    await tab()
    expect(pressed('twin-dim-2d')).toBe('true'); expect($('twin3d-stub')).toBeNull()
    $('twin-dim-3d').click(); await settle()
    expect($('twin3d-stub')).not.toBeNull(); expect(gl.last.p.layout.devices.length).toBe(mockTwinLayout().devices.length)
    gl.last.emit('error', new Error('x')); await settle()
    expect($('twin3d-stub')).toBeNull(); expect(pressed('twin-dim-2d')).toBe('true'); expect($('twin-3d-fallback')).not.toBeNull()
    mounted.pop().unmount(); document.body.innerHTML = ''
    gl.ok = false; await tab(); expect($('twin-dim')).toBeNull()
  })
  test('手机宽度：3D 用低档画质', async () => {
    phone = true; await tab()
    $('twin-dim-3d').click(); await settle(); expect(gl.last.p.quality.tier).toBe('low')
  })
})

describe('手机打开编辑器链接：只读预览也能切 3D', () => {
  test('低档画质；出错退回 2D', async () => {
    phone = true; stub(); api.twin = async () => ({ ...ST, draft: { changes: 1 } })
    const routes = [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }]
    const router = createRouter({ history: createMemoryHistory(), routes }); router.push('/projects/21/twin'); await router.isReady()
    const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle()
    expect($('twin-phone-preview')).not.toBeNull(); expect(pressed('twin-dim-2d')).toBe('true')
    $('twin-dim-3d').click(); await settle()
    expect($('twin3d-stub')).not.toBeNull(); expect(gl.last.p.quality.tier).toBe('low')
    gl.last.emit('slow', 90); await settle()
    expect($('twin3d-stub')).toBeNull(); expect($('twin-3d-fallback').textContent).toContain('90 ms')
  })
})
