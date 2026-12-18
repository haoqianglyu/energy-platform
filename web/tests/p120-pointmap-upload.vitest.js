// P1-20 点表普通上传：文件解析（十六进制 / 十进制地址、功能码缺省、CSV、JSON、坏文件、标准模板）+ 新建草稿对话框里的上传预览交互
// （问题行标出、没放进点表的行挡住保存、就地改一行重新预演、改好后保存的内容）。预演接口用 mock 的同一份实现（src/api/mockModels.js）。
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createRouter, createMemoryHistory } from 'vue-router'
import { readSheet } from 'read-excel-file/node'
import { fixtureMe } from './admin-me-fixtures.mjs'
import { parseAddr, parseFc, normType, tableToPoints, jsonToPoints, planBody, reparse, readPointFile, MAX_ROWS } from '../src/admin/pointmapUpload.js'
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
import { isChoice, setChoice, valOf } from './choice-helper.js'

const WEB = resolve(__dirname, '..') + '/'
const CSV = readFileSync(WEB + 'tests/fixtures/pointmap-upload.csv', 'utf8')
const TPL = WEB + 'public/templates/pointmap-template.xlsx'

// ---------- 解析 ----------
test('地址：0x / H 结尾按十六进制，纯数字按十进制，Excel 数字原样；看不懂 NaN、空 null', () => {
  expect([parseAddr('0x1001'), parseAddr('1001H'), parseAddr('1001h'), parseAddr(' 4097 '), parseAddr(16), parseAddr('0X00ff')]).toEqual([4097, 4097, 4097, 4097, 16, 255])
  expect([parseAddr(''), parseAddr(null), parseAddr(undefined)]).toEqual([null, null, null])
  for (const bad of ['abc', '10.5', 1.5, '0xZZ', '-1', '40001a']) expect(parseAddr(bad), String(bad)).toBeNaN()
  expect([parseFc(''), parseFc('03'), parseFc(4), parseFc('0x04')]).toEqual([null, 3, 4, 4])
  expect(parseFc('读')).toBeNaN()
  expect([normType('FLOAT32'), normType('浮点'), normType('U16'), normType('有符号'), normType(' Int32 ')]).toEqual(['float32', 'float32', 'uint16', 'int16', 'int32'])
})

test('标准模板（xlsx）：读出表头区和 4 个示例行，全对；功能码不填为 null（后端按 03）', async () => {
  const p = tableToPoints(await readSheet(readFileSync(TPL)))
  expect(p.fileProblems).toEqual([])
  expect(p.meta).toEqual({ byte_order: 'ABCD' })   // 手册出处还是占位提示，不当真
  expect(p.rows.map((r) => [r.row, r.fc, r.addr, r.key, r.type, r.interval_s, r.counter, r.problems.length])).toEqual([
    [5, 3, 0, 'freq_hz', 'uint16', 1, false, 0], [6, null, 1, 'i', 'uint16', 1, false, 0], [7, 3, 2, 'p_total', 'float32', 1, false, 0], [8, 4, 16, 'energy_imp_kwh', 'float32', 60, true, 0]])
  expect(p.rows[0]).toMatchObject({ scale: 0.01, range: [0, 50], note: '运行频率；示例行，按手册改', unit: 'Hz' })
  expect(p.rows[2].range).toBeUndefined()
  // 交给预演：同功能码、同读周期、地址首尾相接的合成一块；04 单独一块
  const r = mockPlan(planBody(p))
  expect(r.polls.map((x) => [x.fc, x.start, x.count, x.interval_s])).toEqual([[3, 0, 4, 1], [4, 16, 2, 60]])
  expect(r.errors).toEqual([])
  expect(r.rows.every((x) => x.included && !x.errors.length)).toBe(true)
})

test('CSV：表头区的字节序 / 手册出处；看不懂的地址是本地问题、发给后端时地址为 null；planBody 不带本地问题', () => {
  const p = tableToPoints(parseCsv(CSV))
  expect(p.meta).toEqual({ byte_order: 'CDAB', manual: '通用示例手册 V1.0 附录 Modbus' })
  const at = (n) => p.rows.find((r) => r.row === n)
  expect(at(8)).toMatchObject({ addr: 4097, type: 'int32', counter: true, problems: [] })
  expect(at(9).addr).toBeNull()
  expect(at(9).problems[0]).toContain('地址「abc」看不懂')
  expect(at(10)).toMatchObject({ fc: 4, addr: 16, type: 'int16', scale: 0.1, interval_s: 5 })
  const b = planBody(p)
  expect(b.byte_order).toBe('CDAB')
  expect(b.points.every((x) => !('problems' in x))).toBe(true)
  expect(b.points).toHaveLength(6)
})

test('坏表格：没有表头、缺列、表头下没有测点、行数超限、量程只填一边、累计量乱填、倍率不是数字', () => {
  expect(tableToPoints([['a', 'b'], ['1', '2']]).fileProblems[0]).toContain('没找到表头')
  expect(tableToPoints([['地址', '平台测点键']]).fileProblems[0]).toBe('表头缺少：数据类型')
  expect(tableToPoints([['地址', '平台测点键', '数据类型'], ['', '', '']]).fileProblems).toEqual(['表头下面没有测点'])
  const many = [['地址', '平台测点键', '数据类型'], ...Array.from({ length: MAX_ROWS + 1 }, (_, i) => [i, 'u', 'uint16'])]
  expect(tableToPoints(many).fileProblems[0]).toContain(`超过 ${MAX_ROWS} 行`)
  const p = tableToPoints([['地址(十六进制)', '测点键', '类型', '量程下限', '量程上限', '是否累计量', '倍率'], ['0x10', 'u', 'uint16', '0', '', '也许', 'x']])
  expect(p.rows[0].problems).toEqual(['倍率「x」不是数字', '量程下限和上限要么都填，要么都不填', '是否累计量「也许」请填 是 / 否'])
  expect(tableToPoints([['地址', '平台测点键', '数据类型'], ['1', 'k'.repeat(61), 'uint16']]).rows[0].problems[0]).toContain('超过 60 个字')
  expect(tableToPoints([['寄存器地址', '测点键', '类型', '读周期（秒）'], ['1', 'u', 'uint16', '0.05']]).rows[0].problems).toEqual(['读周期「0.05」要是 0.1–86400 之间的秒数'])
  // 字节序写了说明文字：不发给后端（后端限 8 个字，整批 422），当文件问题报
  const bo = tableToPoints([['字节序', 'CDAB（低字在前）'], ['地址', '平台测点键', '数据类型'], ['1', 'u', 'uint16']])
  expect(bo.meta.byte_order).toBeUndefined()
  expect(bo.fileProblems[0]).toContain('字节序「CDAB（低字在前）」不认识')
})

test('JSON：点表内容（旧轮询块只用来取功能码和读周期）、测点数组、非 Modbus、坏 JSON、alarms 原样带上', () => {
  const doc = { manual: '手册', byte_order: 'abcd', polls: [{ fc: 4, start: 4097, count: 11, interval_s: 1 }], alarms: [{ code: 'x', key: 'i', op: '>', threshold: 1 }],
    points: [{ key: 'freq_hz', addr: 4097, type: 'uint16', unit: 'Hz', scale: 0.01, range: [0, 50], note: '频率' }, { key: 'i', addr: 4100, type: 'uint16', unit: 'A', counter: true }, { key: 'u', addr: 9, unit: 'V' }] }
  const p = jsonToPoints(JSON.stringify(doc))
  expect(p.fileProblems).toEqual([])
  expect(p.meta).toEqual({ byte_order: 'ABCD', manual: '手册' })
  expect(p.extra).toEqual({ alarms: doc.alarms })
  expect(p.rows.map((r) => [r.row, r.fc, r.addr, r.interval_s, r.type, r.counter])).toEqual([[1, 4, 4097, 1, 'uint16', false], [2, 4, 4100, 1, 'uint16', true], [3, null, 9, undefined, 'float32', false]])
  expect(p.rows[0]).toMatchObject({ range: [0, 50], note: '频率', scale: 0.01 })
  expect(jsonToPoints('[{"key":"u","addr":"0x10","type":"uint16","unit":"V"}]').rows[0]).toMatchObject({ addr: 16, problems: [] })
  expect(jsonToPoints('{"transport":"lorawan","points":[]}').fileProblems[0]).toContain('只支持 Modbus')
  expect(jsonToPoints('{oops').fileProblems[0]).toContain('JSON 格式不对')
  expect(jsonToPoints('{"polls":[]}').fileProblems[0]).toContain('points 数组')
  expect(jsonToPoints('{"points":[{"key":"p_tank","addr":1,"type":"uint16","unit":"MPa","convert":{"kind":"ma_linear"}}]}').rows[0].problems[0]).toContain('convert')
  // expected_interval_s 是超时判定周期，不是读周期：不拿来当读周期，带了就报（上传会丢掉它）
  const ei = jsonToPoints('{"points":[{"key":"u","addr":1,"type":"uint16","unit":"V","expected_interval_s":60}]}').rows[0]
  expect(ei.interval_s).toBeUndefined()
  expect(ei.problems[0]).toContain('expected_interval_s')
  expect(jsonToPoints('{"byte_order":"XYZ","points":[{"key":"u","addr":1,"type":"uint16","unit":"V"}]}').fileProblems[0]).toContain('字节序「XYZ」不认识')
})

test('readPointFile 按扩展名分派；不认识的扩展名报文件问题', async () => {
  const f = (name, text) => ({ name, text: async () => text })
  expect((await readPointFile(f('a.txt', ''))).fileProblems[0]).toContain('.xlsx、.csv、.json')
  expect((await readPointFile(f('A.JSON', '[{"key":"u","addr":1,"type":"uint16","unit":"V"}]'))).rows).toHaveLength(1)
  expect((await readPointFile(f('a.csv', CSV))).meta.byte_order).toBe('CDAB')
})

test('reparse：在原行上盖改过的格子，问题重新算', () => {
  const r = tableToPoints(parseCsv(CSV)).rows.find((x) => x.row === 9)
  const n = reparse(r, { addr: '0x20' })
  expect(n).toMatchObject({ row: 9, addr: 32, key: 'u', unit: 'V', problems: [] })
  expect(reparse(n, { scale: 'abc' }).problems).toEqual(['倍率「abc」不是数字'])
})

// ---------- 对话框交互 ----------
const MODEL = { id: 1, category_code: 'vfd', category_name: '变频器', brand_id: 1, brand_name: '通用', model_no: 'VF-1', name: '', rated: {}, status: 'draft', verify: 'manual', twin_template: null, note: '' }
const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const mounted = []
const $ = (sel) => document.body.querySelector(sel)
const click = async (sel) => { const e = $(sel); expect(e, sel).not.toBeNull(); e.click(); await settle() }
async function pickFile(name, text) {
  const input = $('[data-testid=upload-file]')
  const file = new File([text], name, { type: 'text/plain' })
  Object.defineProperty(input, 'files', { value: [file], configurable: true })
  input.dispatchEvent(new Event('change')); await settle()
}
async function setVal(sel, v) { const e = $(sel); if (isChoice(e)) setChoice(e, v); else { e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })) } await settle() }
async function openUpload() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', name: 'model', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/models/1'); await router.isReady()
  mounted.push(mount(ModelDetail, { attachTo: document.body, global: { plugins: [router] } })); await settle()
  await click('[data-testid=draft-new]'); await click('[data-testid=draft-from-upload]')
}
const saveBtn = () => $('[data-testid=draft-save]')
let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  me.value = fixtureMe('platform_admin')
  api.model = vi.fn(async () => ({ model: { ...MODEL }, variants: [{ id: 5, model_id: 1, code: 'default', name: '默认', note: '', source_template: null, status: 'active', profiles: [] }], profiles: [] }))
  api.profilePlan = vi.fn(async (b) => JSON.parse(JSON.stringify(mockPlan(b))))
  api.createProfile = vi.fn(async (id, b) => ({ id: 77, version: 1, ...b }))
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = ''; vi.restoreAllMocks() })

test('上传有问题的 CSV：逐行标出，没放进点表的行挡住保存；就地改好三行后能保存，内容是预演拼好的点表', async () => {
  await openUpload()
  expect($('[data-testid=upload-template]').getAttribute('href')).toMatch(/templates\/pointmap-template\.xlsx$/)
  expect(saveBtn().disabled).toBe(true)
  await pickFile('点表.csv', CSV)
  expect(api.profilePlan).toHaveBeenCalledTimes(1)
  expect(api.profilePlan.mock.calls[0][0]).toMatchObject({ byte_order: 'CDAB', manual: '通用示例手册 V1.0 附录 Modbus' })
  const state = () => Object.fromEntries([...document.querySelectorAll('[data-testid^=upload-row-]')].map((e) => [e.dataset.testid.slice(11), e.dataset.bad || 'ok']))
  expect(state()).toEqual({ 5: 'ok', 6: 'warn', 7: 'blocked', 8: 'blocked', 9: 'blocked', 10: 'ok' })
  expect($('[data-testid=upload-row-8]').textContent).toContain('暂不支持')
  expect($('[data-testid=upload-row-7]').textContent).toContain('重叠')
  expect($('[data-testid=upload-row-6]').textContent).toContain('发布前要改')
  expect($('[data-testid=upload-blocked]').textContent).toBe('3')
  expect(saveBtn().disabled).toBe(true)
  // 只看有问题的
  $('[data-testid=upload-only-bad]').click(); await settle()
  expect(Object.keys(state())).toEqual(['6', '7', '8', '9'])
  // 改第 9 行地址、第 8 行类型、第 7 行地址（每次改完重新预演）
  await click('[data-testid=upload-edit-9]'); await setVal('[data-testid=ed-addr]', '0x0020'); await click('[data-testid=ed-apply]')
  await click('[data-testid=upload-edit-8]'); expect(valOf($('[data-testid=ed-type]'))).toBe('int32'); await setVal('[data-testid=ed-type]', 'uint16'); await click('[data-testid=ed-apply]')
  expect(saveBtn().disabled).toBe(true)
  await click('[data-testid=upload-edit-7]'); await setVal('[data-testid=ed-addr]', '48'); await click('[data-testid=ed-apply]')
  expect(api.profilePlan).toHaveBeenCalledTimes(4)
  expect(state()).toEqual({ 6: 'warn' })   // 单位不对：能存草稿，发布前改
  expect(saveBtn().disabled).toBe(false)
  await click('[data-testid=draft-save]')
  const [mid, body] = api.createProfile.mock.calls[0]
  expect(mid).toBe(1)
  expect(body.variant_id).toBe(5)
  expect(body.content.byte_order).toBe('CDAB')
  expect(body.content.points.map((p) => [p.key, p.addr, p.type])).toEqual([['freq_hz', 0, 'uint16'], ['i', 1, 'uint16'], ['p_total', 48, 'float32'], ['energy_imp_kwh', 4097, 'uint16'], ['u', 32, 'uint16'], ['temp_c', 16, 'int16']])
  expect(body.content.polls.map((p) => [p.fc, p.start, p.count])).toEqual([[3, 0, 2], [3, 32, 1], [3, 48, 2], [3, 4097, 1], [4, 16, 1]])
})

test('改一行：选了测点键自动带出字典单位；取消不预演', async () => {
  await openUpload(); await pickFile('a.csv', CSV)
  await click('[data-testid=upload-edit-6]')
  expect($('[data-testid=ed-unit]').value).toBe('mA')
  await setVal('[data-testid=ed-key]', 'u_ab')   // 单位不是跟着上一个键的（mA ≠ A），不动
  expect($('[data-testid=ed-unit]').value).toBe('mA')
  await setVal('[data-testid=ed-unit]', '')
  await setVal('[data-testid=ed-key]', 'i_a')
  expect($('[data-testid=ed-unit]').value).toBe('A')
  const n = api.profilePlan.mock.calls.length
  await click('[data-testid=upload-form-6] button[type=button]:not([data-slot=select-trigger])')
  expect($('[data-testid=upload-form-6]')).toBeNull()
  expect(api.profilePlan.mock.calls.length).toBe(n)
})

test('坏文件：报文件问题、不调预演、不能保存；重新选对的文件就好了', async () => {
  await openUpload()
  await pickFile('x.json', '{oops')
  expect($('[data-testid=upload-file-problems]').textContent).toContain('JSON 格式不对')
  expect(api.profilePlan).not.toHaveBeenCalled()
  expect(saveBtn().disabled).toBe(true)
  await pickFile('ok.json', JSON.stringify({ byte_order: 'ABCD', points: [{ key: 'u', addr: 0, type: 'uint16', unit: 'V' }], alarms: [{ code: 'u_hi', key: 'u', op: '>', threshold: 250 }] }))
  expect($('[data-testid=upload-file-problems]')).toBeNull()
  expect($('[data-testid=upload-filename]').textContent).toBe('ok.json')
  expect(saveBtn().disabled).toBe(false)
  await click('[data-testid=draft-save]')
  expect(api.createProfile.mock.calls[0][1].content).toEqual({ alarms: [{ code: 'u_hi', key: 'u', op: '>', threshold: 250 }], byte_order: 'ABCD',
    polls: [{ fc: 3, start: 0, count: 1 }], points: [{ key: 'u', addr: 0, type: 'uint16', unit: 'V' }] })
})

test('预演接口出错：照实说「检查没做完」，不能保存', async () => {
  api.profilePlan = vi.fn(async () => { throw Object.assign(new Error('点表预演太频繁，30 秒后再试'), { status: 429 }) })
  await openUpload(); await pickFile('a.csv', CSV)
  expect(document.body.textContent).toContain('检查没做完')
  expect(saveBtn().disabled).toBe(true)
})

test('选了文件再切回 JSON 起点：先确认，取消就留在上传', async () => {
  await openUpload(); await pickFile('a.csv', CSV)
  const conf = vi.spyOn(window, 'confirm').mockReturnValue(false)
  await click('[data-testid=draft-from-blank]')
  expect(conf).toHaveBeenCalledTimes(1)   // 改回去不再问第二遍
  expect(conf).toHaveBeenCalledWith('切换会丢掉已上传的文件，继续？')
  expect($('[data-testid=upload-panel]')).not.toBeNull()
  conf.mockReturnValue(true)
  await click('[data-testid=draft-from-blank]')
  expect($('[data-testid=upload-panel]')).toBeNull()
  expect($('[data-testid=draft-json]')).not.toBeNull()
})

test('只有前端看得出的问题（倍率不是数字，发给后端时去掉了）也挡保存，改好后才能存', async () => {
  await openUpload()
  await pickFile('s.csv', '地址,平台测点键,数据类型,单位,倍率\n0x0000,u,uint16,V,abc\n')
  const r = api.profilePlan.mock.calls[0][0].points[0]
  expect(r.scale).toBeUndefined()
  expect($('[data-testid=upload-row-2]').dataset.bad).toBe('blocked')
  expect(saveBtn().disabled).toBe(true)
  await click('[data-testid=upload-edit-2]'); await setVal('[data-testid=ed-scale]', '0.1'); await click('[data-testid=ed-apply]')
  expect($('[data-testid=upload-row-2]').dataset.bad).toBeUndefined()
  expect(saveBtn().disabled).toBe(false)
})

test('网关结构上限（轮询块 > 64）：预演报出来，不让保存', async () => {
  await openUpload()
  const csv = '地址,平台测点键,数据类型,单位\n' + Array.from({ length: 65 }, (_, i) => `${i * 2},k${i},uint16,`).join('\n')
  await pickFile('wide.csv', csv)
  expect($('[data-testid=upload-gateway-errors]').textContent).toContain('超过网关上限 64')
  expect(saveBtn().disabled).toBe(true)
})

test('不导入暂不支持的行：点了才丢，列出丢了哪几行（行号 + 名称）；剩下的能保存；重新选文件清空', async () => {
  await openUpload(); await pickFile('a.csv', CSV)
  expect($('[data-testid=upload-dropped]')).toBeNull()
  expect(saveBtn().disabled).toBe(true)
  expect($('[data-testid=upload-drop]').textContent).toContain('不导入这 3 行')
  await click('[data-testid=upload-drop]')
  expect([...document.querySelectorAll('[data-testid^=dropped-]')].map((e) => e.textContent.trim())).toEqual(['第 7 行 输出功率', '第 8 行 累计电能', '第 9 行 电压'])
  expect($('[data-testid=upload-row-7]')).toBeNull()
  expect(api.profilePlan.mock.calls.at(-1)[0].points.map((p) => p.row)).toEqual([5, 6, 10])
  expect(api.profilePlan.mock.calls.at(-1)[0].points.every((p) => !('name' in p))).toBe(true)   // 名称只在前端用
  expect($('[data-testid=upload-drop]')).toBeNull()
  expect(saveBtn().disabled).toBe(false)
  await click('[data-testid=draft-save]')
  expect(api.createProfile.mock.calls[0][1].content.points.map((p) => p.key)).toEqual(['freq_hz', 'i', 'temp_c'])
  await pickFile('a.csv', CSV)
  expect($('[data-testid=upload-dropped]')).toBeNull()
  expect(saveBtn().disabled).toBe(true)
})

test('轮询块：没填读周期显示「按网关周期（缺省 1 秒）」，并说明有空隙的分开读', async () => {
  await openUpload()
  await pickFile('g.csv', '地址,平台测点键,数据类型,单位,读周期\n0,u,uint16,V,\n5,i,uint16,A,60\n')
  expect([...document.querySelectorAll('[data-testid=upload-polls] span')].map((e) => e.textContent)).toEqual(['FC03 0x0000 × 1，按网关周期（缺省 1 秒）', 'FC03 0x0005 × 1，60 秒'])
  expect($('[data-testid=upload-polls-note]').textContent).toContain('地址有空隙的分开读')
})

// ---------- 评审第 1 轮：改一行以原始格子为底 ----------
test('reparse 不改任何项：原来的问题都还在（解析失败的读周期 / 量程 / 累计量不会变成「没填」）', () => {
  const t = tableToPoints([['地址', '平台测点键', '数据类型', '单位', '读周期', '量程下限', '量程上限', '是否累计量'], ['0x10', 'u', 'uint16', 'V', '0.01', '0', '', 'x']])
  const before = t.rows[0].problems
  expect(before).toHaveLength(3)
  expect(reparse(t.rows[0], {}).problems).toEqual(before)
})

test('reparse 只改一项：其余原值（读周期、量程、累计量、倍率、名称说明）都保留', () => {
  const t = tableToPoints([['地址', '名称', '平台测点键', '数据类型', '单位', '倍率', '读周期', '量程下限', '量程上限', '是否累计量', '说明'],
    ['abc', '电能', 'energy_imp_kwh', 'float32', 'kWh', '0.1', '60', '0', '9999', '是', '按手册']])
  const n = reparse(t.rows[0], { addr: '0x10' })
  expect(n).toMatchObject({ addr: 16, scale: 0.1, interval_s: 60, range: [0, 9999], counter: true, note: '电能；按手册', name: '电能', problems: [] })
  expect(reparse(n, { key: 'u' })).toMatchObject({ addr: 16, interval_s: 60, counter: true })   // 改过一次的行再改，前一次的修改也留着
})

test('JSON 行上传会丢掉的字段（convert 等）：不管改不改别的项，「暂不支持」照旧带上', () => {
  const j = jsonToPoints(JSON.stringify({ polls: [{ fc: 4, start: 0, count: 2, interval_s: 5 }], points: [{ key: 'p_tank', addr: 0, type: 'uint16', unit: 'MPa', convert: { kind: 'ma_linear' } }] }))
  expect(reparse(j.rows[0], {}).problems[0]).toContain('convert')
  const n = reparse(j.rows[0], { addr: '0x01' })
  expect(n.problems[0]).toContain('convert')
  expect(n).toMatchObject({ fc: 4, interval_s: 5, addr: 1 })
  expect(planBody({ meta: {}, rows: [n] }).points[0]).not.toHaveProperty('_extra')
  expect(planBody({ meta: {}, rows: [n] }).points[0]).not.toHaveProperty('_cells')
})

test('界面：带 convert 的 JSON 行点「改这一行」什么都不改直接重新检查，仍然挡保存', async () => {
  await openUpload()
  await pickFile('c.json', JSON.stringify({ points: [{ key: 'p_tank', addr: 0, type: 'uint16', unit: 'MPa', convert: { kind: 'ma_linear' } }, { key: 'u', addr: 1, type: 'uint16', unit: 'V' }] }))
  expect($('[data-testid=upload-row-1]').dataset.bad).toBe('blocked')
  await click('[data-testid=upload-edit-1]'); await click('[data-testid=ed-apply]')
  expect($('[data-testid=upload-row-1]').dataset.bad).toBe('blocked')
  expect($('[data-testid=upload-row-1]').textContent).toContain('convert')
  expect(saveBtn().disabled).toBe(true)
})

test('界面：只改测点键，读周期 / 量程 / 累计量照原文发给后端', async () => {
  await openUpload()
  await pickFile('k.csv', '地址,平台测点键,数据类型,单位,读周期,量程下限,量程上限,是否累计量\n0x10,uu,uint16,kWh,60,0,9999,是\n')
  await click('[data-testid=upload-edit-2]'); await setVal('[data-testid=ed-key]', 'energy_imp_kwh'); await click('[data-testid=ed-apply]')
  expect(api.profilePlan.mock.calls.at(-1)[0].points[0]).toMatchObject({ key: 'energy_imp_kwh', addr: 16, interval_s: 60, range: [0, 9999], counter: true })
})

test('不导入不误丢好行：被重叠排除的行不占测点键，后面同键、地址没问题的行留下', async () => {
  await openUpload()
  await pickFile('d.csv', '地址,名称,平台测点键,数据类型,单位\n0,功率,p_total,float32,kW\n1,电流 A,i,uint16,A\n5,电流 B,i,uint16,A\n')
  expect($('[data-testid=upload-row-3]').dataset.bad).toBe('blocked')
  expect($('[data-testid=upload-row-4]').dataset.bad).toBeUndefined()
  await click('[data-testid=upload-drop]')
  expect([...document.querySelectorAll('[data-testid^=dropped-]')].map((e) => e.textContent.trim())).toEqual(['第 3 行 电流 A'])
  await click('[data-testid=draft-save]')
  expect(api.createProfile.mock.calls[0][1].content.points.map((p) => [p.key, p.addr])).toEqual([['p_total', 0], ['i', 5]])
})

test('mock 和后端一致：倍率 0 / 超 ±1e9、读周期 < 0.1、键名格式不对的行不放进点表', () => {
  const r = mockPlan({ points: [{ addr: 0, key: 'u', type: 'uint16', unit: 'V', scale: 0 }, { addr: 1, key: 'i', type: 'uint16', unit: 'A', scale: 2e9 },
    { addr: 2, key: 'freq', type: 'uint16', unit: 'Hz', interval_s: 0.05 }, { addr: 3, key: '温度', type: 'uint16', unit: '' }, { addr: 4, key: 'u_ab', type: 'uint16', unit: 'V' }] })
  expect(r.rows.map((x) => x.included)).toEqual([false, false, false, false, true])
})

test('JSON 的 alarms / params：预览说明发布时再校验；告警引用的测点不在点表里先提示', async () => {
  await openUpload()
  await pickFile('a.json', JSON.stringify({ params: { x: 1 }, alarms: [{ code: 'u_hi', key: 'u', op: '>', threshold: 1 }, { code: 'gone', key: 'i_a', op: '>', threshold: 1 }],
    points: [{ key: 'u', addr: 0, type: 'uint16', unit: 'V' }] }))
  expect($('[data-testid=upload-extra-note]').textContent).toContain('params / alarms')
  expect($('[data-testid=upload-alarm-miss]').textContent).toContain('告警 gone 引用的测点 i_a 不在点表里')
  expect(saveBtn().disabled).toBe(false)
})

test('不悄悄截断 / 改写（Codex 第 1 轮必须修）：说明超 300 字、手册出处超 500 字、JSON 量程不是两项，都报问题、原值不改', () => {
  const p = jsonToPoints(JSON.stringify({ manual: 'm'.repeat(501), points: [
    { key: 'u', addr: 0, type: 'uint16', unit: 'V', note: 'n'.repeat(301) },
    { key: 'i', addr: 1, type: 'uint16', unit: 'A', range: [0, 100, 200] },
    { key: 'p', addr: 2, type: 'uint16', unit: 'kW', note: 'n'.repeat(300), range: [0, 100] },
  ] }))
  expect(p.fileProblems.some((x) => x.includes('手册出处超过 500 字'))).toBe(true)
  expect(planBody(p).manual.length).toBe(501)
  expect(p.rows[0].problems.some((x) => x.includes('超过 300 字'))).toBe(true)
  expect(p.rows[0].note.length).toBe(301)
  expect(p.rows[1].problems.some((x) => x.includes('range 要写成'))).toBe(true)
  expect(reparse(p.rows[1], { unit: 'A' }).problems.some((x) => x.includes('range 要写成'))).toBe(true)   // 改别的项重新检查也不消失
  expect(p.rows[2].problems).toEqual([])                                                                 // 正好 300 字、两项量程照常
  const t = tableToPoints([['手册出处', 'x'.repeat(501)], ['地址', '平台测点键', '数据类型', '单位', '说明'], ['0', 'u', 'uint16', 'V', 'd'.repeat(301)]])
  expect(t.fileProblems.some((x) => x.includes('手册出处超过 500 字'))).toBe(true)
  expect(t.rows[0].problems.some((x) => x.includes('超过 300 字'))).toBe(true)
})

test('说明超 300 字：预演请求符合后端上限（不整批 422），页面上这一行标出问题、挡住保存（Codex 第 2 轮必须修）', async () => {
  api.profilePlan = vi.fn(async (b) => {
    if (b.points.some((p) => (p.note || '').length > 300)) throw Object.assign(new Error('422'), { status: 422 })   // 同后端 PlanRow.note max_length=300
    return JSON.parse(JSON.stringify(mockPlan(b)))
  })
  await openUpload()
  await pickFile('p.json', JSON.stringify({ points: [{ key: 'u', addr: 0, type: 'uint16', unit: 'V', note: 'n'.repeat(301) }, { key: 'i', addr: 1, type: 'uint16', unit: 'A' }] }))
  expect(api.profilePlan).toHaveBeenCalledTimes(1)
  expect(api.profilePlan.mock.calls[0][0].points[0].note.length).toBe(300)
  expect($('[data-testid=upload-row-1]').textContent).toContain('超过 300 字')
  expect($('[data-testid=upload-row-1]').dataset.bad).toBe('blocked')
  expect(saveBtn().disabled).toBe(true)
})

test('说明里有表情（代理对）：按码点算字数和截断，不拆开半个字符；正好 300 个码点不报（Codex 第 3 轮必须修）', () => {
  const emo = '😀'
  const at300 = jsonToPoints(JSON.stringify({ points: [{ key: 'u', addr: 0, type: 'uint16', unit: 'V', note: emo.repeat(300) }] }))
  expect(at300.rows[0].problems).toEqual([])
  const p = jsonToPoints(JSON.stringify({ points: [{ key: 'u', addr: 0, type: 'uint16', unit: 'V', note: 'a'.repeat(299) + emo + emo }] }))
  expect(p.rows[0].problems.some((x) => x.includes('超过 300 字（现在 301 字）'))).toBe(true)
  const sent = planBody(p).points[0].note
  expect([...sent].length).toBe(300)
  expect(sent.endsWith(emo)).toBe(true)
  expect(() => new TextEncoder().encode(sent) && encodeURIComponent(sent)).not.toThrow()   // 没有孤立代理项
})

test('单位 / 测点键超长且末尾是表情：按码点截断，发去预演的值没有孤立代理项', () => {
  const p = jsonToPoints(JSON.stringify({ points: [{ key: 'u', addr: 0, type: 'uint16', unit: 'a'.repeat(19) + '😀😀' }] }))
  expect(p.rows[0].problems.some((x) => x.includes('单位超过 20 个字'))).toBe(true)
  const u = planBody(p).points[0].unit
  expect([...u].length).toBe(20)
  expect(u.endsWith('😀')).toBe(true)
  expect(() => encodeURIComponent(u)).not.toThrow()
})
