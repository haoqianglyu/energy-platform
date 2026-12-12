// 时间一律按北京时间显示（12-04 彩排：设备配置「配置版本」时间列显示的是 UTC，第 1 版 07:59 实为北京时间 15:59）。
// 管理接口的时间戳多为 +00:00，前端不能直接截 ISO 字符串，也不能用不带 timeZone 的 toLocale*（跟浏览器时区走）。
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { bjDay, bjMinute } from '../src/format.js'
import GrantFields from '../src/admin/components/GrantFields.vue'
import DatePicker from '../src/components/form/DatePicker.vue'
import { api as realApi } from '../src/admin/api.js'

test('bjDay / bjMinute：UTC 时间戳转北京时间；纯日期原样；空值给占位', () => {
  expect(bjMinute('2026-12-04T07:59:12+00:00')).toBe('2026-12-04 15:59')
  expect(bjMinute('2026-12-04T15:59:12+08:00')).toBe('2026-12-04 15:59')
  expect(bjDay('2026-12-03T17:30:00+00:00')).toBe('2026-12-04')   // UTC 前一天 → 北京已是第二天
  expect(bjDay('2026-12-04')).toBe('2026-12-04')
  expect(bjDay(null)).toBe('—'); expect(bjDay('', '长期')).toBe('长期'); expect(bjMinute(undefined)).toBe('—'); expect(bjDay('bad')).toBe('—')
})

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['gateways', 'gatewayConfig', 'configDevices', 'gatewayConfigs', 'model'].map((k) => [k, fw(k)])) } }
})
import { me } from '../src/admin/me.js'
import DeviceConfigTab from '../src/admin/components/DeviceConfigTab.vue'
import UsersTable from '../src/admin/components/UsersTable.vue'
const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const page = (items) => ({ items, page: 1, page_size: 20, total: items.length })
let w, anim
beforeEach(() => { anim = Element.prototype.animate; Element.prototype.animate = undefined })
afterEach(() => { w?.unmount(); w = null; document.body.innerHTML = ''; Element.prototype.animate = anim })

test('设备配置「配置版本」时间列按北京时间显示', async () => {
  me.value = { caps: { devices: { scope: 'platform', access: 'rw' } } }
  Object.assign(api, { gateways: async () => ({ items: [{ id: 'gw-1', name: '网关' }] }),
    gatewayConfig: async (g) => ({ gateway: g, config_source: 'db', buses: [], draft: { ok: true, errors: [], cfg_version: 'v2' }, latest: { id: 1, seq: 1, cfg_version: 'v1' } }),
    configDevices: async () => page([]), model: async () => ({ profiles: [] }),
    gatewayConfigs: async () => page([{ id: 1, seq: 1, cfg_version: 'v1', created_at: '2026-12-04T07:59:12+00:00' }]) })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/'); await router.isReady()
  w = mount(DeviceConfigTab, { props: { project: { id: 1 } }, attachTo: document.body, global: { plugins: [router] } }); await settle()
  const row = document.querySelector('[data-seq="1"]')
  expect(row?.textContent).toContain('2026-12-04 15:59')
  expect(row?.textContent).not.toContain('07:59')
})

test('账号表「到期」按北京日期显示（授权到期写的是 D 日 00:00+08:00，接口回 D-1 日 16:00 UTC）', async () => {
  me.value = { role: 'platform_admin', caps: { users: { scope: 'platform', access: 'ro' } } }
  w = mount(UsersTable, { props: { users: [{ id: 1, login: 'zhang', display_name: '张', status: 'active', last_login_at: null, grants: [{ id: 9, station_id: 1, station_name: '1 号站', role: 'viewer', role_name: '巡查员', expires_at: '2026-12-30T16:00:00+00:00' }] }], stations: [], actions: false }, attachTo: document.body })
  await settle()
  expect(document.body.textContent).toContain('2026-12-31 到期')
  expect(document.body.textContent).not.toContain('2026-12-30 到期')
})

// 守护：src 里不再直接截时间戳字符串显示，不再用不带 timeZone 的日期格式化（自审：只认变量名 t / *_at 会漏，改成任意 .slice(0, 10|16|19)）
const SRC = resolve(process.cwd(), 'src') + '/'
const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]))
// 已经是北京时间的写法：cst() 文字、先加 8 小时再 toISOString、纯日期按 UTC 做加减、表单里的本地日期时间字段、标了 bj-date 的
const BJ_OK = /cst\(|8 \* 36|T00:00:00Z|model\.value|bj-date/
const TZ_OK = /timeZone: ?('Asia\/Shanghai'|STATION_TZ)/   // 只认北京时区（timeZone: 'UTC' 不算，Codex 建议 1）
function scan(text, name = 'x') {
  const hits = []
  text.split('\n').forEach((line, i) => {
    const at = `${name}:${i + 1}`
    if (/\.slice\(0, ?(10|16|19)\)|\.replace\('T', ' '\)|\.split\('T'\)/.test(line) && !BJ_OK.test(line)) hits.push(`截字符串 ${at}`)
    if (/\.toLocale(?:Date|Time)?String\([^)]*zh-CN/.test(line) && !TZ_OK.test(line)) hits.push(`toLocale 无时区 ${at}`)
    if (/DateTimeFormat\(/.test(line) && !TZ_OK.test(line)) hits.push(`DateTimeFormat 无时区 ${at}`)
  })
  return hits
}
test('没有直接截 ISO 时间戳、没有不带时区的日期格式化', () => {
  const hits = walk(SRC).filter((f) => /\.(vue|js)$/.test(f)).flatMap((f) => scan(readFileSync(f, 'utf8'), f.slice(SRC.length)))
  expect(hits).toEqual([])
})
test('守护本身：各种写法都抓得到，北京时间写法不误报', () => {
  expect(scan('{{ r.soon.slice(0, 10) }}')).toHaveLength(1)
  expect(scan('new Date(Date.parse(x)).toLocaleString(\'zh-CN\', { hour12: false })')).toHaveLength(1)
  expect(scan('d.toLocaleDateString(\'zh-CN\')')).toHaveLength(1)
  expect(scan('new Intl.DateTimeFormat(\'zh-CN\', { hour: \'2-digit\' })')).toHaveLength(1)
  expect(scan('new Date(x).toISOString().slice(0, 10)')).toHaveLength(1)
  expect(scan('const t = cst(ms); t.slice(0, 16)')).toHaveLength(0)
  expect(scan('new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 10)')).toHaveLength(0)
  expect(scan('x.toLocaleString(\'zh-CN\', { timeZone: \'Asia/Shanghai\' })')).toHaveLength(0)
  expect(scan('x.toLocaleString(\'zh-CN\', { timeZone: \'UTC\' })')).toHaveLength(1)
})

// 跨日边界（Codex 第 1 轮必须修 1）：北京时间 12-04 01:00 = UTC 12-03 17:00
test('授权到期日最早可选「北京时间的明天」：北京 12-04 凌晨 → 12-05', async () => {
  vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-12-03T17:00:00Z'))
  try {
    me.value = { role: 'platform_admin', caps: { users: { scope: 'platform', access: 'rw' } } }
    w = mount(GrantFields, { props: { modelValue: { station_id: null, role: null, expires: '' }, stations: [], roleNames: {} }, attachTo: document.body })
    await settle()
    expect(w.findComponent(DatePicker).props('min')).toBe('2026-12-05')
  } finally { vi.useRealTimers() }
})
test('操作日志导出的默认文件名用北京日期', async () => {
  vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-12-03T17:00:00Z'))
  const names = [], click = HTMLAnchorElement.prototype.click, cou = URL.createObjectURL, fetch0 = globalThis.fetch
  HTMLAnchorElement.prototype.click = function () { names.push(this.download) }
  URL.createObjectURL = () => 'blob:x'
  globalThis.fetch = async () => new Response('a,b\n', { status: 200, headers: { 'content-type': 'text/csv' } })
  try {
    await realApi.exportAudit({})
    expect(names).toEqual(['操作日志-2026-12-04.csv'])
  } finally { vi.useRealTimers(); HTMLAnchorElement.prototype.click = click; URL.createObjectURL = cou; globalThis.fetch = fetch0 }
})

test('许可起始日默认值（登记通过 / 续费）用北京日期', async () => {
  const { todayYmd } = await import('@/license.js')
  vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-12-03T17:00:00Z'))
  try { expect(todayYmd()).toBe('2026-12-04') } finally { vi.useRealTimers() }
})
