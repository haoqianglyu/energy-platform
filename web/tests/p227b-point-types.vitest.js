// P2-27b 点表上传认新类型（uint32 / int32、「位」列）。开关读 GET /api/admin/me 的 features.point_types_ext，只认 === true。
// 关时：解析结果、发去预演的请求、预演结果、上传面板（模板说明、下载链接、预览、改一行的表单）与改动前逐字相同——
// __snapshots__/p227b/off-*.json / *.html 是在改动前的代码（5c1b2c6）上生成的（提交 3799e09 只加了测试和这几份文件），
// 这里直接读文件比较、不走 toMatchFileSnapshot，vitest -u 也改不了它们。HTML 比较前去掉 Vue 的 v-if 占位注释（<!--v-if-->，看不见）。
// 12-15 加反向有功测点 energy_exp_kwh 后，三份 off-*.html 的测点键下拉各手工加了这一项，其余没动。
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
import { isChoice, setChoice, choiceValues, valOf } from './choice-helper.js'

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
async function setVal(sel, v) { const e = $(sel); if (isChoice(e)) setChoice(e, v); else { e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })) } await settle() }
async function openUpload() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', name: 'model', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/models/1'); await router.isReady()
  mounted.push(mount(ModelDetail, { attachTo: document.body, global: { plugins: [router] } })); await settle()
  await click('[data-testid=draft-new]'); await click('[data-testid=draft-from-upload]')
}
const noIf = (h) => h.replaceAll('<!--v-if-->', '')
const panel = () => noIf($('[data-testid=upload-panel]').outerHTML.replace(/ (id|for|aria-controls|aria-labelledby|aria-describedby)="[^"]*"/g, ''))
const base = (f) => readFileSync(resolve(__dirname, SNAP, f), 'utf8')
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
  expect(JSON.stringify(await offParse(), null, 1)).toBe(base('off-parse.json'))
})

for (const [why, v] of Object.entries(OFF)) {
  test(`开关关（${why}）：上传面板、模板链接、预览、改一行的表单与改动前相同`, async () => {
    withMe(v)
    await openUpload()
    expect(panel()).toBe(noIf(base('off-empty.html')))
    await pickFile('点表.csv', EXT_CSV)
    expect(api.profilePlan.mock.calls[0][0].points.every((x) => !('bit' in x))).toBe(true)
    expect(panel()).toBe(noIf(base('off-preview.html')))
    await click('[data-testid=upload-edit-5]')
    expect(panel()).toBe(noIf(base('off-edit.html')))
    await pickFile('点表.json', EXT_JSON)
    expect(panel()).toBe(noIf(base('off-json.html')))
  })
}

// ---------- 开关开 ----------
const ON = { ext: true }
const BIT_MSG = '按位取值（bit）只能用在 uint16 / int16 上、位号 0–15，且不能再带倍率'   // 同后端 newco/pollplan.py
test('开关只认 features.point_types_ext === true', () => {
  expect([undefined, null, {}, { features: {} }, { features: { point_types_ext: false } }, { features: { point_types_ext: 'true' } }, { features: { point_types_ext: 1 } }]
    .map(U.pointTypesExt)).toEqual([false, false, false, false, false, false, false])
  expect(U.pointTypesExt({ features: { point_types_ext: true } })).toBe(true)
})

test('开：类型别名认 uint32 / int32；「位」列按表头名取', () => {
  expect(['uint32', 'U32', 'DWORD', 'udint', 'int32', 'DINT', 'long', '32位有符号整数', 'float'].map((t) => U.normType(t, ON)))
    .toEqual(['uint32', 'uint32', 'uint32', 'uint32', 'int32', 'int32', 'int32', 'int32', 'float32'])
  for (const h of ['位', '位号', 'bit', 'BIT', '位（0–15）', '按位取值']) {
    expect(U.tableToPoints([['地址', '平台测点键', '数据类型', '单位', h], ['1', 'run', 'uint16', '', '7']], ON).rows[0].bit, h).toBe(7)
  }
})

test('开：带「位」列的模板（xlsx）全对，预演全部放进点表；同一寄存器的两位只占一个寄存器', async () => {
  const p = U.tableToPoints(await readSheet(readFileSync(WEB + 'public/templates/pointmap-template-ext.xlsx')), ON)
  expect(p.fileProblems).toEqual([])
  expect(p.rows.map((r) => [r.row, r.addr, r.key, r.type, r.bit, r.problems.length])).toEqual([
    [5, 0, 'freq_hz', 'uint16', undefined, 0], [6, 1, 'i', 'uint16', undefined, 0], [7, 2, 'p_total', 'float32', undefined, 0], [8, 16, 'energy_imp_kwh', 'float32', undefined, 0],
    [9, 32, 'run_hours', 'uint32', undefined, 0], [10, 34, 'q_total', 'int32', undefined, 0], [11, 36, 'run', 'uint16', 0, 0], [12, 36, 'fault', 'uint16', 3, 0]])
  const r = mockPlan(U.planBody(p), ON)
  expect(r.rows.every((x) => x.included && !x.errors.length)).toBe(true)
  expect(r.errors).toEqual([])
  expect(r.polls.map((x) => [x.fc, x.start, x.count, x.interval_s])).toEqual([[3, 0, 4, 1], [3, 32, 2, 60], [3, 34, 3, 1], [4, 16, 2, 60]])
  // 开关关时同一份模板：新类型和第 2 行同地址都不放进点表（「位」列不认，按完整 16 位算就和上一行重叠）
  const off = mockPlan(U.planBody(U.tableToPoints(await readSheet(readFileSync(WEB + 'public/templates/pointmap-template-ext.xlsx')))))
  expect(off.rows.filter((x) => !x.included).map((x) => x.row)).toEqual([9, 10, 12])
})

test('开：位号不对的行前端先拦（不发给后端，免得整批 422）；类型、倍率不对由预演报，文案同后端', () => {
  const p = U.tableToPoints(parseCsv(EXT_CSV), ON)
  const at = (n) => p.rows.find((r) => r.row === n)
  expect(at(5)).toMatchObject({ type: 'uint32', scale: 0.1, counter: true, problems: [] })
  expect(at(6)).toMatchObject({ type: 'int32', problems: [] })
  expect([at(7).bit, at(8).bit]).toEqual([0, 3])
  expect(at(9).problems).toEqual([`位「16」不对：${BIT_MSG}`])
  expect(at(12).problems).toEqual([`位「a」不对：${BIT_MSG}`])
  const body = U.planBody(p)
  expect(body.points.map((x) => [x.row, x.bit])).toEqual([[5, undefined], [6, undefined], [7, 0], [8, 3], [10, 2], [11, 1]])   // 第 9、12 行位号不对，不发
  const r = mockPlan(body, ON), row = (n) => r.rows.find((x) => x.row === n)
  expect([5, 6, 7, 8].map((n) => [row(n).included, row(n).errors])).toEqual([[true, []], [true, []], [true, []], [true, []]])
  expect(row(10).errors).toEqual([BIT_MSG])
  expect(row(11).errors).toEqual([BIT_MSG])
  expect(r.content.points.filter((x) => 'bit' in x).map((x) => [x.key, x.addr, x.bit])).toEqual([['run', 18, 0], ['fault', 18, 3]])
  expect(r.polls.map((x) => [x.start, x.count])).toEqual([[0, 2], [16, 3]])
  // 位号写错的行不占寄存器：同一寄存器上正常的按位行不被误报重叠；0x3、1e1 这种写法不认
  const q = U.tableToPoints([['地址', '平台测点键', '数据类型', '单位', '位'], ['0x12', 'fault', 'uint16', '', 'x'], ['0x12', 'run', 'uint16', '', '0'], ['1', 'u', 'uint16', 'V', '0x3'], ['2', 'i', 'uint16', 'A', '1e1']], ON)
  expect(q.rows.map((x) => x.problems.length)).toEqual([1, 0, 1, 1])
  expect(mockPlan(U.planBody(q), ON).rows).toEqual([{ row: 3, included: true, errors: [] }])
  expect(U.planBody({ meta: {}, rows: [q.rows[0]] }).points.map((x) => x.key)).toEqual(['fault'])   // 全是坏行时照旧发（后端要至少一行）
})

test('开：JSON 里的 bit 也认；不是 0–15 的整数（含 true）本地报问题', () => {
  const p = U.jsonToPoints(EXT_JSON, ON)
  expect(p.rows.map((r) => [r.key, r.type, r.bit, r.problems])).toEqual([['energy_imp_kwh', 'uint32', undefined, []], ['run', 'uint16', 0, []], ['fault', 'int16', 15, []],
    ['fault_code', 'uint16', undefined, [`位「-1」不对：${BIT_MSG}`]], ['starts', 'int32', undefined, [`位「true」不对：${BIT_MSG}`]]])
  // reparse 也按开关来：改好位号问题就没了
  expect(U.reparse(p.rows[3], { bit: '4' }, ON)).toMatchObject({ bit: 4, problems: [] })
  expect(mockPlan({ points: [{ key: 'run', addr: 1, type: 'uint16', unit: '', bit: 1 }] }).rows[0].errors).toEqual(['按位取值（bit）暂不支持'])
})

test('开：上传面板换带「位」列的模板、说明多一句；预览显示第几位；改一行能改位号；保存的内容带 bit', async () => {
  withMe(true)
  api.profilePlan = vi.fn(async (b) => JSON.parse(JSON.stringify(mockPlan(b, ON))))
  await openUpload()
  expect($('[data-testid=upload-template]').getAttribute('href')).toMatch(/templates\/pointmap-template-ext\.xlsx$/)
  expect($('[data-testid=upload-panel]').textContent).toContain('数据类型另认 uint32 / int32')
  await pickFile('点表.csv', EXT_CSV)
  expect($('[data-testid=upload-row-8]').textContent).toContain('uint16 第 3 位')
  const state = () => Object.fromEntries([...document.querySelectorAll('[data-testid^=upload-row-]')].map((e) => [e.dataset.testid.slice(11), e.dataset.bad || 'ok']))
  expect(state()).toEqual({ 5: 'ok', 6: 'ok', 7: 'ok', 8: 'ok', 9: 'blocked', 10: 'blocked', 11: 'blocked', 12: 'blocked' })
  await click('[data-testid=upload-edit-9]')
  expect($('[data-testid=ed-bit]').value).toBe('16')
  expect(choiceValues($('[data-testid=ed-type]'))).toEqual(['float32', 'uint16', 'int16', 'uint32', 'int32'])
  await setVal('[data-testid=ed-bit]', '5'); await click('[data-testid=ed-apply]')
  await click('[data-testid=upload-edit-10]'); await setVal('[data-testid=ed-type]', 'uint16'); await setVal('[data-testid=ed-unit]', ''); await click('[data-testid=ed-apply]')
  await click('[data-testid=upload-edit-11]'); await setVal('[data-testid=ed-bit]', ''); await click('[data-testid=ed-apply]')
  await click('[data-testid=upload-edit-12]'); await setVal('[data-testid=ed-bit]', '15'); await click('[data-testid=ed-apply]')
  expect(Object.values(state()).filter((s) => s === 'blocked')).toEqual([])
  await click('[data-testid=draft-save]')
  const c = api.createProfile.mock.calls[0][1].content
  expect(c.points.filter((p) => 'bit' in p).map((p) => [p.key, p.type, p.addr, p.bit])).toEqual([['run', 'uint16', 18, 0], ['fault', 'uint16', 18, 3], ['fault_code', 'uint16', 19, 5], ['starts', 'uint16', 20, 2], ['u', 'int16', 23, 15]])
  expect(c.points.find((p) => p.key === 'run_hours')).toMatchObject({ type: 'uint16', scale: 0.1 })
})
