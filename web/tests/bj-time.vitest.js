// 时间一律按北京时间显示（12-04 彩排：设备配置「配置版本」时间列显示的是 UTC，第 1 版 07:59 实为北京时间 15:59）。
// 管理接口的时间戳多为 +00:00，前端不能直接截 ISO 字符串，也不能用不带 timeZone 的 toLocale*（跟浏览器时区走）。
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { bjDay, bjMinute } from '../src/format.js'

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

// 守护：src 里不再直接截时间戳字符串显示，不再用不带 timeZone 的 Date#toLocale*
const SRC = resolve(process.cwd(), 'src') + '/'
const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]))
test('没有直接截 ISO 时间戳、没有不带时区的 toLocale 时间格式化', () => {
  const hits = []
  for (const f of walk(SRC).filter((f) => /\.(vue|js)$/.test(f))) {
    readFileSync(f, 'utf8').split('\n').forEach((line, i) => {
      const at = `${f.slice(SRC.length)}:${i + 1}`
      if (/(_at|\bt)\??\.slice\(0, ?(10|16|19)\)|_at\??\.replace\('T'|\bt\.replace\('T', ' '\)/.test(line) && !/cst\(/.test(line)) hits.push(`截字符串 ${at}`)   // 同一行用 cst() 转过的（如 AlarmTable 的 t = cst(...)）已是北京时间文字，截它没问题
      for (const m of line.matchAll(/new Date\([^)]*\)\.toLocale(?:Date|Time)?String\(([^)]*)\)/g)) if (!/timeZone/.test(m[1])) hits.push(`toLocale 无时区 ${at}`)
    })
  }
  expect(hits).toEqual([])
})
