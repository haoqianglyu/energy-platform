// 总览「对不上的数」卡：开关关不出卡不发请求、空状态 / 接入中 / 没比电量的说法、折叠 5 条、每类条目的去处、切站丢旧响应、上报来的编号当文字
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const ctl = vi.hoisted(() => ({ calls: [], reply: null }))
vi.mock('../src/api/client.js', async (orig) => ({ ...(await orig()),
  getMismatches: (sid) => { ctl.calls.push(sid); return ctl.reply(sid) },
  getStations: () => new Promise(() => {}), getOverview: () => new Promise(() => {}), getRuns: () => new Promise(() => {}), getAiLatest: () => new Promise(() => {}),
}))
import { stations, stationId, overview } from '../src/store.js'
import { user } from '../src/auth.js'
import { mockOverview, mockMismatches } from '../src/api/mock.js'
import Overview from '../src/views/Overview.vue'
import MismatchCard from '../src/components/kd/MismatchCard.vue'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const ST = (more) => ({ default_station_id: 1, stations: [{ id: 1, code: 'st-a', name: '甲站', path: ['客户', '甲站'], products: ['energy', 'ops'] }, { id: 2, code: 'st-b', name: '乙站', path: ['客户', '乙站'], products: ['energy', 'ops'] }], ...more })
const item = (id, kind = 'silent', level = 'act', target = { type: 'device', code: id, gateway_id: 'g1' }) => ({ id, kind, level, title: `标题 ${id}`, reason: `原因 ${id}`, hint: '怎么办', target })
const res = (items, more) => ({ station_id: 1, computed_at: new Date().toISOString(), pending: false, checks: { energy: 'ok' }, items, total: items.length, truncated: false, ...more })
let w = null
async function at(comp) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }, { path: '/display', name: 'display', component: { render: () => null } }] })
  router.push('/'); await router.isReady()
  w = mount(comp, { attachTo: document.body, global: { plugins: [router], stubs: { TrendPair: true, SceneTrends: true, ProcessCard: true, AlarmTable: true, AiBar: true } } }); await settle()
}
const $ = (id) => w.find(`[data-testid="${id}"]`)
const links = () => w.findAll('li a').map((a) => a.attributes('href'))
let anim
beforeEach(() => {
  vi.stubGlobal('localStorage', { getItem: (k) => (k === 'newco.mockMismatch' ? '1' : null), setItem() {}, removeItem() {} })
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })
  Object.assign(ctl, { calls: [], reply: async () => res([]) })
  user.value = { username: 'u', roles: ['viewer'], scopes: [{}] }; stations.value = ST({ mismatch: true, energy_config: true }); stationId.value = 1
})
afterEach(() => { w?.unmount(); w = null; overview.value = null; stations.value = null; stationId.value = null; Element.prototype.animate = anim; vi.unstubAllGlobals(); document.body.innerHTML = '' })

describe('总览「对不上的数」', () => {
  it('开关关：不出卡、不发请求；开：告警卡下面出卡', async () => {
    overview.value = mockOverview()
    stations.value = ST({}); await at(Overview)
    expect($('mismatch').exists()).toBe(false); expect(ctl.calls).toEqual([])
    stations.value = ST({ mismatch: true }); await settle()
    expect($('mismatch').exists()).toBe(true); expect(ctl.calls).toEqual([1])
    expect($('mismatch').element.previousElementSibling.querySelector('h2').textContent).toBe('告警')
  })
  it('没有条目：说核对了什么；电量没比的不能说成核对过', async () => {
    await at(MismatchCard)
    expect($('mismatch-empty').text()).toContain('没有对不上的数'); expect($('mismatch-empty').text()).toContain('总表和分表（昨天）')
    expect($('mismatch-skipped').exists()).toBe(false); expect($('fresh').exists()).toBe(true)
    w.unmount(); ctl.reply = async () => res([], { checks: { energy: 'no_total' } }); await at(MismatchCard)
    expect($('mismatch-empty').text()).not.toContain('总表和分表（昨天）'); expect($('mismatch-skipped').text()).toBe('总表和分表没有比：项目没有总表')
  })
  it('还在接入', async () => {
    ctl.reply = async () => res([], { pending: true, checks: { energy: 'pending' } }); await at(MismatchCard)
    expect($('mismatch-pending').text()).toBe('项目还在接入，接通后再核对'); expect($('mismatch-empty').exists()).toBe(false)
  })
  it('6 条：先显示 5 条，点「查看全部 6 条」展开', async () => {
    ctl.reply = async () => res([1, 2, 3, 4, 5, 6].map((i) => item(`d${i}`))); await at(MismatchCard)
    expect(w.findAll('li').length).toBe(5); expect($('mismatch-all').text()).toBe('查看全部 6 条'); expect(w.text()).toContain('另有 1 条')
    await $('mismatch-all').trigger('click')
    expect(w.findAll('li').length).toBe(6); expect($('mismatch-all').text()).toBe('收起')
  })
  it('去处：电量 → 用能分析（没开就看总功率曲线），设备 / 网关 → 管理平台带筛选', async () => {
    const list = [item('e', 'energy_over', 'act', { type: 'energy', code: 'm', gateway_id: null }), item('3# a&b'), item('r', 'reject', 'act', { type: 'gateway', code: '<b>', gateway_id: 'g 1' })]
    ctl.reply = async () => res(list); await at(MismatchCard)
    expect(links()).toEqual(['/energy', '/admin.html#/devices?station_id=1&q=3%23+a%26b', '/admin.html#/gateways?station_id=1&q=g+1'])
    stations.value = ST({ mismatch: true, energy_config: false }); await settle()
    expect(links()[0]).toBe('/history?points=site:p_total&range=24h')
    user.value = { ...user.value, scopes: [] }; await settle()
    expect(links().length).toBe(1)   // 进不了管理平台的账号不给死链接
  })
  it('网关报上来的编号当文字显示', async () => {
    ctl.reply = async () => res([{ ...item('x', 'reject'), title: '网关 g1 多报了 <img src=x onerror=1>' }]); await at(MismatchCard)
    expect(w.find('li img').exists()).toBe(false); expect(w.text()).toContain('<img src=x onerror=1>')
  })
  it('上报来的编号、测点名带引号、&、#、标签：标题、原因、提示都只是文字；进链接后解码还是原值，线上走 /go/admin（不写死域名，贴牌一样）', async () => {
    const bad = `"><b onmouseover=1>&x=1#y '`, list = [{ ...item('d'), title: `T${bad}`, reason: `R${bad}`, hint: `H${bad}`, target: { type: 'device', code: bad, gateway_id: 'g1' } }, { ...item('g', 'reject'), target: { type: 'gateway', code: 'x', gateway_id: bad } }]
    vi.stubEnv('DEV', false); ctl.reply = async () => res(list); await at(MismatchCard); vi.unstubAllEnvs()
    expect(w.find('li b').exists()).toBe(false); expect(w.find('li [onmouseover]').exists()).toBe(false); for (const k of ['T', 'R', 'H']) expect(w.text()).toContain(k + bad)
    const us = links().map((h) => new URL(h, 'https://brand.example')); expect(us.map((u) => u.pathname)).toEqual(['/go/admin/devices', '/go/admin/gateways'])
    for (const u of us) { expect(u.origin).toBe('https://brand.example'); expect([...u.searchParams.keys()]).toEqual(['station_id', 'q']); expect(u.searchParams.get('q')).toBe(bad); expect(u.hash).toBe('') }
  })
  it('切站：已经显示的旧站条目马上清掉', async () => {
    ctl.reply = (sid) => (sid === 1 ? Promise.resolve(res([item('甲')])) : new Promise(() => {}))
    await at(MismatchCard); expect(w.text()).toContain('标题 甲')
    stationId.value = 2; await settle()
    expect(w.text()).not.toContain('标题 甲'); expect(w.text()).toContain('正在核对')
  })
  it('展开后能收起；超过上限时说清只列前几条，数字对得上', async () => {
    ctl.reply = async () => res([1, 2, 3, 4, 5, 6].map((i) => item(`d${i}`))); await at(MismatchCard)
    await $('mismatch-all').trigger('click'); await $('mismatch-all').trigger('click')
    expect(w.findAll('li').length).toBe(5); w.unmount()
    ctl.reply = async () => res([...[1, 2, 3, 4, 5, 6].map((i) => item(`d${i}`)), item('n', 'points', 'note')], { total: 245, truncated: true }); await at(MismatchCard)
    expect($('mismatch-all').text()).toBe('查看前 7 条'); expect(w.text()).toContain('另有 240 条'); expect(w.text()).toContain('6 条要处理 · 共 245 条'); w.unmount()
    ctl.reply = async () => res([1, 2, 3, 4, 5, 6].map((i) => item(`d${i}`)), { total: 245, truncated: true }); await at(MismatchCard); expect(w.text()).toContain('6 条以上要处理')
  })
  it.each(['no_total', 'no_sub', 'incomplete', 'jumps', 'small'])('总表和分表没比（%s）：有没有条目都写原因', async (energy) => {
    for (const items of [[], [item('a')]]) {
      ctl.reply = async () => res(items, { checks: { energy } }); await at(MismatchCard)
      expect($('mismatch-skipped').text()).toMatch(/^总表和分表没有比：.+/); expect(w.text()).not.toContain('总表和分表（昨天）'); w.unmount()
    }
  })
  it('取到过结果以后再失败：旧结果留着，「多久前更新」超时变色', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
    try { ctl.reply = async () => res([item('a')]); await at(MismatchCard)
      ctl.reply = async () => { throw Object.assign(new Error('x'), { status: 500 }) }; await vi.advanceTimersByTimeAsync(120000); await settle(); expect($('fresh').attributes('data-state')).toBe('ok')
      await vi.advanceTimersByTimeAsync(540000); await settle(); expect($('fresh').attributes('data-state')).toBe('dead')
      expect(w.text()).toContain('标题 a'); expect(ctl.calls.length).toBeGreaterThan(1); expect($('fresh').text()).toMatch(/1[01] 分钟前/) } finally { vi.useRealTimers() }
  })
  it('切站：旧站的条目马上清掉，晚到的响应不写回来', async () => {
    let late; ctl.reply = (sid) => (sid === 1 ? new Promise((r) => { late = r }) : Promise.resolve(res([item('乙')])))
    await at(MismatchCard)
    stationId.value = 2; await settle(); late(res([item('甲')])); await settle()
    expect(w.text()).not.toContain('标题 甲'); expect(w.text()).toContain('标题 乙')
  })
  it('加载失败有说明；接口说没开就收起', async () => {
    ctl.reply = async () => { throw Object.assign(new Error('x'), { status: 500 }) }; await at(MismatchCard)
    expect(w.text()).toContain('核对结果加载失败'); w.unmount()
    ctl.reply = async () => { throw Object.assign(new Error('x'), { status: 404, code: 'feature_disabled' }) }; await at(MismatchCard)
    expect($('mismatch').exists()).toBe(false)
  })
  it('模拟数据的形状和接口文档一致', async () => {
    const { readFileSync } = await import('node:fs'), s = JSON.parse(readFileSync('../docs/api/openapi.json', 'utf8')).components.schemas
    const keys = (o) => Object.keys(o).sort(), props = (n) => Object.keys(s[n].properties).sort(), m = mockMismatches()
    expect(keys(m)).toEqual(props('MismatchOut')); expect(m.items.length).toBe(6)
    for (const i of m.items) { expect(keys(i)).toEqual(props('Mismatch')); expect(keys(i.target)).toEqual(props('Target')) }
  })
})
