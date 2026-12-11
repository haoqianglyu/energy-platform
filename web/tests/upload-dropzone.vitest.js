// 上传处拖放（FileDropZone）：点表上传（型号详情 → 新建草稿 → 上传文件）、贴牌图片、孪生图导入。
// 拖进合法文件 = 走原来选择文件的流程；类型不对 / 一次多个 → 中文提示、不发请求；拖到拖放区外面 → 浏览器不打开这个文件。
// jsdom 没有 DragEvent / DataTransfer：用普通 Event 挂一个 dataTransfer 假对象。
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createRouter, createMemoryHistory } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'
import { mockPlan } from '../src/api/mockModels.js'

const api = vi.hoisted(() => ({}))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: { success() {}, error() {}, warning() {}, info() {} } }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({})) }) }
})
import { me } from '../src/admin/me.js'
import ModelDetail from '../src/admin/views/ModelDetail.vue'
import BrandPanel from '../src/admin/components/BrandPanel.vue'
import TwinImportDialog from '../src/admin/components/TwinImportDialog.vue'
import FileDropZone, { accepts, acceptText } from '../src/admin/components/FileDropZone.vue'

const CSV = readFileSync(resolve(__dirname, 'fixtures/pointmap-upload.csv'), 'utf8')
const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (sel) => document.body.querySelector(sel)
const mounted = []
const mnt = async (C, opts = {}) => { const w = mount(C, { attachTo: document.body, ...opts }); mounted.push(w); await settle(); return w }
// 发一个拖放事件，返回事件（看 defaultPrevented / dropEffect）
async function drag(el, type, files = []) {
  const e = new Event(type, { bubbles: true, cancelable: true })
  Object.defineProperty(e, 'dataTransfer', { value: { types: ['Files'], files, dropEffect: '' } })
  el.dispatchEvent(e); await settle(); return e
}
const file = (name, text = 'x', type = '') => new File([text], name, { type })
const MODEL = { id: 1, category_code: 'vfd', category_name: '变频器', brand_id: 1, brand_name: '通用', model_no: 'VF-1', name: '', rated: {}, status: 'draft', verify: 'manual', twin_template: null, note: '' }
async function openUpload() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', name: 'model', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/models/1'); await router.isReady()
  await mnt(ModelDetail, { global: { plugins: [router] } })
  $('[data-testid=draft-new]').click(); await settle(); $('[data-testid=draft-from-upload]').click(); await settle()
  return $('[data-testid=upload-panel]').closest('[data-testid=dropzone]')
}
let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  me.value = fixtureMe('platform_admin')
  api.model = vi.fn(async () => ({ model: { ...MODEL }, variants: [{ id: 5, model_id: 1, code: 'default', name: '默认', note: '', source_template: null, status: 'active', profiles: [] }], profiles: [] }))
  api.profilePlan = vi.fn(async (b) => JSON.parse(JSON.stringify(mockPlan(b))))
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = ''; vi.restoreAllMocks() })

test('accept 判断：扩展名不分大小写；MIME 类型对上，或类型为空时退回扩展名', () => {
  const A = '.xlsx,.csv,.json'
  expect(['a.XLSX', 'b.csv', 'c.json'].map((n) => accepts(A, file(n)))).toEqual([true, true, true])
  expect(['a.xls', 'b.txt', 'csv', 'a.csv.pdf'].map((n) => accepts(A, file(n)))).toEqual([false, false, false, false])
  expect([accepts('image/png', file('a.png', 'x', 'image/png')), accepts('image/png', file('a.PNG')), accepts('image/png', file('a.jpg', 'x', 'image/jpeg')), accepts('image/png', file('a.png', 'x', 'image/jpeg'))]).toEqual([true, true, false, false])
  expect(accepts('.json,application/json', file('noext', '{}', 'application/json'))).toBe(true)
  expect([acceptText(A), acceptText('image/png'), acceptText('.json,application/json')]).toEqual(['xlsx / csv / json', 'png', 'json'])
})

test('点表上传：拖进来高亮「松开上传」，离开取消；拖进合法 csv = 走选择文件的同一流程（发去预演、显示文件名）', async () => {
  const zone = await openUpload()
  expect(zone).not.toBeNull()
  expect($('[data-testid=dropzone-hint]').textContent).toContain('拖到这个虚线框里')
  expect($('[data-testid=upload-pick]').textContent).toContain('选择文件')   // 按钮还在
  await drag(zone, 'dragenter'); await drag($('[data-testid=upload-pick]'), 'dragenter')   // 进到子元素：计数不掉
  await drag(zone, 'dragleave')
  expect(zone.dataset.over).toBe('true'); expect($('[data-testid=dropzone-over]').textContent).toBe('松开上传')
  const ov = await drag(zone, 'dragover')
  expect(ov.defaultPrevented).toBe(true); expect(ov.dataTransfer.dropEffect).toBe('copy')
  await drag(zone, 'dragleave')
  expect(zone.dataset.over).toBeUndefined(); expect($('[data-testid=dropzone-over]')).toBeNull()
  await drag(zone, 'dragenter')
  const e = await drag(zone, 'drop', [file('点表.csv', CSV, 'text/csv')])
  expect(e.defaultPrevented).toBe(true); expect($('[data-testid=dropzone-over]')).toBeNull()
  expect(api.profilePlan).toHaveBeenCalledTimes(1)
  expect($('[data-testid=upload-filename]').textContent).toBe('点表.csv')
  expect($('[data-testid=upload-summary]')).not.toBeNull()
  expect($('[data-testid=dropzone-error]')).toBeNull()
})

test('点表上传：类型不对、一次多个 → 中文提示、不读不发；之后拖对的文件提示消失', async () => {
  const zone = await openUpload()
  await drag(zone, 'drop', [file('手册.pdf', 'x', 'application/pdf')])
  expect($('[data-testid=upload-panel] [role=alert]').textContent).toBe('「手册.pdf」不是 xlsx / csv / json 文件，只能上传 xlsx / csv / json。')
  await drag(zone, 'drop', [file('a.csv', CSV), file('b.csv', CSV)])
  expect($('[data-testid=upload-panel] [role=alert]').textContent).toBe('一次只能放一个文件，刚才拖进来 2 个，请只拖一个。')
  expect(api.profilePlan).not.toHaveBeenCalled(); expect($('[data-testid=upload-filename]')).toBeNull()
  await drag(zone, 'drop', [file('a.csv', CSV)])
  expect($('[data-testid=upload-panel] [role=alert]')).toBeNull(); expect(api.profilePlan).toHaveBeenCalledTimes(1)
  await drag(zone, 'drop', [file('手册.pdf')])   // 有预览时也在面板顶上（文件那行下面）提示，预览不动
  expect($('[data-testid=upload-panel] > [role=alert]').textContent).toContain('「手册.pdf」不是'); expect($('[data-testid=upload-summary]')).not.toBeNull()
  expect($('[data-testid=dropzone-error]')).toBeNull()
})

test('拖到拖放区外面：dragover 标成不能放、drop 被拦（浏览器不打开文件）；拖文字不管；最后一个拖放区卸掉后不再拦', async () => {
  await openUpload()
  const outside = $('[data-testid=draft-dialog]') || document.body
  const ov = await drag(document.body, 'dragover'), ov2 = await drag(outside, 'dragover')
  expect([ov.defaultPrevented, ov.dataTransfer.dropEffect, ov2.defaultPrevented, ov2.dataTransfer.dropEffect]).toEqual([true, 'none', true, 'none'])
  const d = await drag(document.body, 'drop', [file('a.csv', CSV)])
  expect(d.defaultPrevented).toBe(true)
  const text = new Event('drop', { bubbles: true, cancelable: true }); Object.defineProperty(text, 'dataTransfer', { value: { types: ['text/plain'], files: [] } })
  document.body.dispatchEvent(text); expect(text.defaultPrevented).toBe(false)
  const extra = mount(FileDropZone, { props: { accept: '.csv' }, attachTo: document.body })   // 两个拖放区同时在：卸掉一个仍然拦
  extra.unmount()
  expect((await drag(document.body, 'drop', [file('a.csv')])).defaultPrevented).toBe(true)
  while (mounted.length) mounted.pop().unmount()
  expect((await drag(document.body, 'drop', [file('a.csv')])).defaultPrevented).toBe(false)
})

test('忙着（读文件 / 预演中）或禁用时拖进来不高亮、不收', async () => {
  const w = await mnt(FileDropZone, { props: { accept: '.csv', disabled: true } })
  const zone = $('[data-testid=dropzone]')
  await drag(zone, 'dragenter')
  expect($('[data-testid=dropzone-over]')).toBeNull()
  const d = await drag(zone, 'drop', [file('a.csv')])
  expect(d.defaultPrevented).toBe(true); expect(w.emitted('file')).toBeUndefined()
})

test('贴牌图片：拖到缩略图上，不是 PNG → 该图那行提示、不上传；PNG 走原来的校验流程', async () => {
  me.value = { ...fixtureMe('agent_admin') }
  api.agentBrand = vi.fn(async () => ({ agent_id: 2, agent_name: '示例代理商', is_direct: false, configured: true, enabled: true, brand_name: '锡能云', tagline: null,
    support: { name: null, phone: '0510-8000 0512', email: null, hours: null }, show_powered_by: true, images: { logo_light: null, logo_dark: null, icon: null },
    updated_at: null, updated_by: null, can_set_enabled: false, can_set_powered_by: false }))
  api.putBrandImage = vi.fn()
  await mnt(BrandPanel, { props: { agentId: 2 } })
  const zone = $('[data-testid=brand-img-icon] [data-testid=dropzone]')
  await drag(zone, 'drop', [file('logo.jpg', 'x', 'image/jpeg')])
  expect($('[data-testid=brand-img-err-icon]').textContent).toBe('「logo.jpg」不是 png 文件，只能上传 png。')
  await drag(zone, 'drop', [file('a.png', 'x', 'image/png'), file('b.png', 'x', 'image/png')])
  expect($('[data-testid=brand-img-err-icon]').textContent).toContain('一次只能放一个文件')
  await drag(zone, 'drop', [file('a.png', 'not a png', 'image/png')])   // 交给原来的 checkPng：不是真 PNG
  expect($('[data-testid=brand-img-err-icon]').textContent).toContain('只能传 PNG')
  expect(api.putBrandImage).not.toHaveBeenCalled()
})

test('贴牌图片：只读账号的缩略图不收拖放', async () => {
  const m = fixtureMe('agent_admin'); m.caps.brand = { access: 'ro', scope: 'agent' }; me.value = m
  api.agentBrand = vi.fn(async () => ({ agent_id: 2, agent_name: '示例代理商', is_direct: false, configured: true, enabled: true, brand_name: '锡能云', tagline: null,
    support: { name: null, phone: null, email: null, hours: null }, show_powered_by: true, images: { logo_light: null, logo_dark: null, icon: null }, updated_at: null, updated_by: null }))
  await mnt(BrandPanel, { props: { agentId: 2 } })
  const zone = $('[data-testid=brand-img-icon] [data-testid=dropzone]')
  await drag(zone, 'dragenter'); expect($('[data-testid=dropzone-over]')).toBeNull()
})

test('孪生图导入：拖进 json = 走选择文件的流程（本地解析 + 只校验）；拖进别的类型提示、不发请求', async () => {
  api.twinImport = vi.fn(async () => ({ issues: [] }))
  await mnt(TwinImportDialog, { props: { open: true, project: { id: 21 }, status: { draft_rev: 3, draft: null } } })
  const zone = $('[data-testid=twin-import-dialog] [data-testid=dropzone]')
  await drag(zone, 'drop', [file('图.png', 'x', 'image/png')])
  expect($('[data-testid=dropzone-error]').textContent).toBe('「图.png」不是 json 文件，只能上传 json。')
  await drag(zone, 'drop', [file('a.json', '{}'), file('b.json', '{}')])
  expect($('[data-testid=dropzone-error]').textContent).toContain('一次只能放一个文件')
  expect(api.twinImport).not.toHaveBeenCalled()
  await drag(zone, 'drop', [file('twin.json', '{"version":2,"nodes":[]}', 'application/json')])
  expect($('[data-testid=dropzone-error]')).toBeNull()
  expect(document.body.textContent).toContain('twin.json')
})
