// P2-27b 点表上传认新类型（uint32 / int32、「位」列）。开关读 GET /api/admin/me 的 features.point_types_ext，只认 === true。
// 关时：解析结果、发去预演的请求、预演结果、上传面板（模板说明、下载链接、预览、改一行的表单）与改动前逐字相同——
// __snapshots__/p227b/off-*.json / *.html 是在改动前的代码（5c1b2c6）上生成的，之后不许 -u 重写。
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createRouter, createMemoryHistory } from 'vue-router'
import { readSheet } from 'read-excel-file/node'
import { fixtureMe } from './admin-me-fixtures.mjs'
import * as U from '../src/admin/pointmapUpload.js'
import { parseCsv } from '../src/admin/assets.js'
import { mockPlan } from '../src/api/mockModels.js'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, model: fw('model'), profilePlan: fw('profilePlan'), createProfile: fw('createProfile') } }
})
import { me } from '../src/admin/me.js'
import ModelDetail from '../src/admin/views/ModelDetail.vue'

const WEB = resolve(__dirname, '..') + '/'
const CSV = readFileSync(WEB + 'tests/fixtures/pointmap-upload.csv', 'utf8')
const EXT_CSV = readFileSync(WEB + 'tests/fixtures/pointmap-upload-ext.csv', 'utf8')
const EXT_JSON = JSON.stringify({ byte_order: 'DCBA', polls: [{ fc: 3, start: 0, count: 4, interval_s: 1 }], points: [
  { key: 'energy_imp_kwh', addr: 0, type: 'uint32', unit: 'kWh', counter: true }, { key: 'run', addr: 2, type: 'uint16', unit: '', bit: 0 },
  { key: 'fault', addr: 2, type: 'int16', unit: '', bit: 15 }, { key: 'fault_code', addr: 3, type: 'uint16', unit: '', bit: -1 }, { key: 'starts', addr: 4, type: 'int32', unit: '次', bit: true }] })
const TPL = WEB + 'public/templates/pointmap-template.xlsx'
const SNAP = '__snapshots__/p227b/'
const OFF = { 'features 里没有这个键（后端关时就是这样）': undefined, '值是 false': false, '值是字符串 "true"': 'true', '值是 1': 1 }

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const mounted = []
const $ = (sel) => document.body.querySelector(sel)
const click = async (sel) => { const e = $(sel); expect(e, sel).not.toBeNull(); e.click(); await settle() }
async function pickFile(name, text) {
  const input = $('[data-testid=upload-file]')
  Object.defineProperty(input, 'files', { value: [new File([text], name, { type: 'text/plain' })], configurable: true })
  input.dispatchEvent(new Event('change')); await settle()
}
async function setVal(sel, v) { const e = $(sel); e.value = v; e.dispatchEvent(new Event(e.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })); await settle() }
async function openUpload() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', name: 'model', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/models/1'); await router.isReady()
  mounted.push(mount(ModelDetail, { attachTo: document.body, global: { plugins: [router] } })); await settle()
  await click('[data-testid=draft-new]'); await click('[data-testid=draft-from-upload]')
}
const panel = () => $('[data-testid=upload-panel]').outerHTML.replace(/ (id|for|aria-controls|aria-labelledby|aria-describedby)="[^"]*"/g, '')
const withMe = (ext) => { const m = fixtureMe('platform_admin'); if (ext !== undefined) m.features = { ...m.features, point_types_ext: ext }; me.value = m }
const MODEL = { id: 1, category_code: 'vfd', category_name: '变频器', brand_id: 1, brand_name: '通用', model_no: 'VF-1', name: '', rated: {}, status: 'draft', verify: 'manual', twin_template: null, note: '' }
let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  withMe(undefined)
  api.model = vi.fn(async () => ({ model: { ...MODEL }, variants: [{ id: 5, model_id: 1, code: 'default', name: '默认', note: '', source_template: null, status: 'active', profiles: [] }], profiles: [] }))
  api.profilePlan = vi.fn(async (b) => JSON.parse(JSON.stringify(mockPlan(b))))
  api.createProfile = vi.fn(async (id, b) => ({ id: 77, version: 1, ...b }))
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = ''; vi.restoreAllMocks() })

// ---------- 开关关：与改动前逐字相同 ----------
const offParse = async () => {
  const out = {}
  for (const [name, p] of [['模板 xlsx', U.tableToPoints(await readSheet(readFileSync(TPL)))], ['有问题的 csv', U.tableToPoints(parseCsv(CSV))],
    ['新类型 csv', U.tableToPoints(parseCsv(EXT_CSV))], ['新类型 json', U.jsonToPoints(EXT_JSON)]]) {
    const body = U.planBody(p)
    out[name] = { parsed: p, body, plan: mockPlan(body), reparse: p.rows.map((r) => U.reparse(r, { type: 'uint32', addr: '0x30' })) }
  }
  out.normType = ['uint32', 'U32', 'DWORD', 'udint', 'int32', 'DINT', 'long', '32位无符号整数', 'bit'].map(U.normType)
  return out
}
test('开关关：解析、发去预演的请求、预演结果、reparse 与改动前相同（快照在 5c1b2c6 上生成）', async () => {
  await expect(JSON.stringify(await offParse(), null, 1)).toMatchFileSnapshot(SNAP + 'off-parse.json')
})

for (const [why, v] of Object.entries(OFF)) {
  test(`开关关（${why}）：上传面板、模板链接、预览、改一行的表单与改动前相同`, async () => {
    withMe(v)
    await openUpload()
    await expect(panel()).toMatchFileSnapshot(SNAP + 'off-empty.html')
    await pickFile('点表.csv', EXT_CSV)
    expect(api.profilePlan.mock.calls[0][0].points.every((x) => !('bit' in x))).toBe(true)
    await expect(panel()).toMatchFileSnapshot(SNAP + 'off-preview.html')
    await click('[data-testid=upload-edit-5]')
    await expect(panel()).toMatchFileSnapshot(SNAP + 'off-edit.html')
    await pickFile('点表.json', EXT_JSON)
    await expect(panel()).toMatchFileSnapshot(SNAP + 'off-json.html')
  })
}
