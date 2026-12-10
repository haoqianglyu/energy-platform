// 组态孪生图 PR-9a 自审建议 2：看板布局的本地缓存只按站分，按人给的字段（can_edit 编辑链接、layout_warning 问题提示）不进缓存——
// 同一台浏览器换了账号，先画缓存时不带上一个人的链接和提示，等接口按这个人返回再显示。
import { test, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { defineComponent, h } from 'vue'

const L = vi.hoisted(() => ({ next: null }))
vi.mock('@/api/client.js', async (orig) => ({ ...(await orig()), getTwinLayout: async () => L.next(), getTwinLive: async () => ({ devices: {} }) }))
import { useTwin } from '@/twin/useTwin.js'
import { stationId } from '@/store.js'

const lay = (x) => ({ version: 1, station_id: 7, devices: [], links: [], ...x })

test('写进本地缓存的布局不带 can_edit / layout_warning；接口返回后才是这个人的', async () => {
  const store = new Map()
  vi.stubGlobal('localStorage', { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) })
  let seen
  const C = defineComponent({ setup() { seen = useTwin(60000); return () => h('div') } })
  stationId.value = 7
  L.next = async () => lay({ can_edit: true, layout_warning: '手写布局有 1 项…', title: '甲' })
  let w = mount(C); await flushPromises()
  expect(seen.layout.value.can_edit).toBe(true)                            // 编辑者本人：照接口给
  const cached = JSON.parse(store.get('twin-layout:7'))
  expect(cached.title).toBe('甲')
  expect(cached.can_edit).toBe(false)
  expect(cached.layout_warning).toBe(null)
  w.unmount()
  let release
  L.next = () => new Promise((r) => { release = () => r(lay({ can_edit: false, layout_warning: null, title: '甲' })) })   // 换了客户账号，接口还没回来
  w = mount(C); await flushPromises()
  expect(seen.layout.value.title).toBe('甲')                                // 先画缓存
  expect(seen.layout.value.can_edit).toBe(false)                            // 但不带上一个人的链接和提示
  expect(seen.layout.value.layout_warning).toBe(null)
  release(); await flushPromises()
  w.unmount()
  vi.unstubAllGlobals()
})
