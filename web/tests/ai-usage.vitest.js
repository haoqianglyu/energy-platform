// 平台设置「AI 问答用量」：开关开且是平台管理员才出；切换时间范围重新取数，先发后到的旧结果不覆盖；失败能重试；没有人用过时的空状态。
import { test, expect, beforeEach, afterEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const srv = vi.hoisted(() => ({ calls: [], reply: null }))
vi.mock('../src/admin/api.js', async (orig) => {
  const o = await orig()
  return { ...o, api: { ...o.api, settings: async () => ({ editable: [], readonly: [] }), aiChatUsage: (range) => { srv.calls.push(range); return srv.reply(range) } } }
})
const { default: Settings } = await import('../src/admin/views/Settings.vue')
const { me } = await import('../src/admin/me.js')
const { mockAiUsage } = await import('../src/api/mockAiChat.js')

let w
const $ = (id) => w.find(`[data-testid=${id}]`)
async function open(role = 'platform_admin', features = { ai_chat_scope: true }) {
  me.value = { role, features, caps: { settings: { access: 'rw' } } }
  w = mount(Settings, { global: { stubs: { TitleIcon: true } } }); await flushPromises()
}
beforeEach(() => { srv.calls = []; srv.reply = async (r) => mockAiUsage(r) })
afterEach(() => { w?.unmount(); me.value = null })

test.each([['platform_admin', {}], ['platform_admin', null], ['agent_admin', { ai_chat_scope: true }]])('%s %o：不出这一块，也不取数', async (role, f) => {
  await open(role, f)
  expect($('ai-usage').exists()).toBe(false)
  expect(srv.calls).toEqual([])
})

test('默认近 7 天；每人一行加合计；切换时间范围重新取数', async () => {
  await open()
  expect(srv.calls).toEqual(['7d'])
  const rows = w.findAll('tr[data-testid=ai-usage-row]')
  expect(rows).toHaveLength(3)
  expect(rows[0].text()).toContain('demo-ops-a')
  expect(rows[0].text()).toContain('写作翻译 20，编程 8，闲聊 4，其他 4')
  expect(rows[0].text()).toContain('64%')
  expect($('ai-usage-total').text()).toContain('合计（3 人）')
  await $('ai-usage-today').trigger('click'); await flushPromises()
  expect(srv.calls).toEqual(['7d', 'today'])
  expect($('ai-usage-today').attributes('aria-pressed')).toBe('true')
  expect(w.findAll('tr[data-testid=ai-usage-row]')[0].text()).toContain('写作翻译 5')
})

test('人太多只列一部分：说明合计含全部人', async () => {
  srv.reply = async (r) => ({ ...mockAiUsage(r), users: 60 })
  await open()
  expect($('ai-usage').text()).toContain('只列被拦最多的 3 人，合计含全部 60 人')
})

test('先点的后回来：不覆盖后点的结果', async () => {
  await open()
  const wait = {}
  srv.reply = (r) => new Promise((ok) => { wait[r] = () => ok(mockAiUsage(r)) })
  await $('ai-usage-30d').trigger('click'); await $('ai-usage-today').trigger('click')
  wait.today(); await flushPromises(); wait['30d'](); await flushPromises()
  expect(w.findAll('tr[data-testid=ai-usage-row]')[0].text()).toContain('写作翻译 5')
})

test('没有人用过：空状态；加载失败：说明 + 重试', async () => {
  const none = { ...mockAiUsage('7d'), users: 0, accounts: [] }
  srv.reply = async () => none
  await open()
  expect($('ai-usage-empty').exists()).toBe(true)
  srv.reply = async () => { throw new Error('x') }
  await $('ai-usage-30d').trigger('click'); await flushPromises()
  expect($('ai-usage').text()).toContain('加载失败')
  srv.reply = async (r) => mockAiUsage(r)
  await w.findAll('button').find((b) => b.text() === '重试').trigger('click'); await flushPromises()
  expect(w.findAll('tr[data-testid=ai-usage-row]')).toHaveLength(3)
})
