// 组态孪生图 PR-6：管理平台「项目详情 → 孪生图」页签。页签按 caps.twin_layout 显示；只读角色看不到发布 / 回滚 / 导入等写按钮；
// 手机宽度下「编辑」变成提示语；导入坏 JSON 逐项列出、不白屏；回滚 / 撤回要输站码；发布的 409 / 422；D3 默认看哪一份。真组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0 })) }) }
})
import { me } from '../src/admin/me.js'
import { ApiError } from '../src/admin/api.js'
import ProjectDetail from '../src/admin/views/ProjectDetail.vue'
import TwinTab from '../src/admin/components/TwinTab.vue'
import { parseImport, issueRow, twinErr, canEditTwin } from '../src/admin/twin.js'
import { mockTwinLayout } from '../src/api/mock.js'

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s, root = document.body) => [...root.querySelectorAll(`[data-testid="${s}"]`)]
const click = async (s) => { $(s).click(); await settle() }
const type = async (el, v) => { el.value = v; el.dispatchEvent(new Event('input')); await settle() }
const as = (role, access) => { const m = fixtureMe(role); if (access) m.caps.twin_layout = { access, scope: access === 'none' ? null : m.caps.twin_layout.scope }; me.value = m }
let phone = false
const P9 = { id: 9, code: 'st-9', name: '项目 9', tenant: { id: 1, name: '客户' }, agent: { id: 2, name: '代理商', is_direct: false }, status: 'online', stage: null, created_at: '2026-11-01T00:00:00+08:00' }
const V = (seq, o = {}) => ({ id: 30 + seq, seq, mode: 'overlay', note: `第 ${seq} 版备注`, created_at: '2026-12-09T08:00:00+08:00', created_by: '周工', rollback_of_seq: null, current: false, ...o })
const STATUS = (o = {}) => ({ station_id: 9, station_code: 'st-9', twin_auto: true, source: 'db', fallback: null, published: V(7, { current: true }), draft_rev: 4,
  draft: { mode: 'overlay', by: '周工', at: '2026-12-10T06:00:00+08:00', base_seq: 7, changes: 3, summary: '移动 3 台' }, issues: { of: 'draft', error: 0, warn: 1, info: 0 },
  devices: { total: 5, on_map: 5, unplaced: 0, hidden: 0 }, can_edit: true, ...o })
const PREVIEW = (issues = []) => ({ source: 'draft', seq: null, used: 'pick', fallback: null, layout: mockTwinLayout(), issues, counts: { error: 0, warn: issues.length, info: 0 }, devices: {} })
function twinApi(status = STATUS()) {
  Object.assign(api, {
    project: async () => P9,
    twin: vi.fn(async () => status),
    twinVersions: vi.fn(async () => ({ items: [V(7, { current: true }), V(6), V(5, { rollback_of_seq: 3 })], page: 1, page_size: 5, total: 3 })),
    twinPreview: vi.fn(async () => PREVIEW([{ level: 'warn', code: 'unbound_point', msg: '必绑测点 dp 未绑', ref: 'f2' }])),
    twinLive: vi.fn(async () => { throw new ApiError(403, 'forbidden', 'product_not_enabled') }),
  })
}
const mounted = []
async function route(path) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id', component: ProjectDetail }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle(); return w
}
const tab = async () => { const w = mount(TwinTab, { props: { project: P9, devcfg: true }, attachTo: document.body }); mounted.push(w); await settle(); return w }
const WRITE = ['twin-publish', 'twin-import', 'twin-export', 'twin-withdraw', 'twin-discard', 'twin-rollback-6', 'twin-rollback-5', 'twin-rollback-pick', 'twin-edit']
let anim, mm
beforeEach(() => {
  for (const k of Object.keys(api)) delete api[k]; Object.values(toast).forEach((f) => f.mockReset()); phone = false
  anim = Element.prototype.animate; Element.prototype.animate = undefined; mm = window.matchMedia
  window.matchMedia = (q) => ({ matches: phone && /max-width/.test(q), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  twinApi(); as('platform_admin')
})
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = ''; Element.prototype.animate = anim; window.matchMedia = mm })

describe('页签显隐：caps.twin_layout', () => {
  test.each([['platform_admin', null, true], ['agent_admin', null, true], ['tenant_admin', null, true], ['viewer', null, true], ['viewer', 'none', false], ['platform_admin', 'none', false]])(
    '%s（%s）→ 页签 %s', async (role, access, shown) => {
      as(role, access); await route('/projects/9')
      expect(!!$('tab-twin')).toBe(shown)
    })
  test('?tab=twin 直接打开本页签；没有能力时回落基本信息、不去取孪生图', async () => {
    await route('/projects/9?tab=twin')
    expect($('twin-tab')).not.toBeNull(); expect(api.twin).toHaveBeenCalledWith(9)
    mounted.pop().unmount(); document.body.innerHTML = ''; api.twin.mockClear(); as('viewer', 'none')
    await route('/projects/9?tab=twin')
    expect($('twin-tab')).toBeNull(); expect(api.twin).not.toHaveBeenCalled()
  })
  test('页签角标 = 打开后的错误 + 提醒条数', async () => {
    twinApi(STATUS({ issues: { of: 'draft', error: 1, warn: 2, info: 5 } })); await route('/projects/9?tab=twin')
    expect($('tab-twin').textContent).toContain('3')
  })
})

describe('可写 / 只读', () => {
  test('平台管理员有草稿：默认看草稿（黄条写明客户看到的仍是第 7 版），写按钮都在；「编辑孪生图」置灰说明', async () => {
    await tab()
    expect(api.twinPreview).toHaveBeenCalledWith(9, { source: 'draft' })
    expect($('twin-draft-banner').textContent).toContain('客户看到的仍是第 7 版')
    for (const t of ['twin-publish', 'twin-import', 'twin-export', 'twin-withdraw', 'twin-discard', 'twin-rollback-6']) expect($(t), t).not.toBeNull()
    expect($('twin-rollback-7')).toBeNull()   // 当前显示的那一版不能回滚到自己
    expect($('twin-edit').disabled).toBe(true); expect($('twin-readonly')).toBeNull()
  })
  test.each([['tenant_admin', null, false], ['viewer', null, false], ['agent_admin', null, false], ['platform_admin', 'ro', true]])(
    '%s（能力 %s、can_edit %s）：没有任何写按钮，显示「只读」，默认看已发布', async (role, access, canEdit) => {
      as(role, access); twinApi(STATUS({ can_edit: canEdit })); await tab()
      for (const t of WRITE) expect($(t), t).toBeNull()
      expect($('twin-readonly')).not.toBeNull()
      expect(api.twinPreview).toHaveBeenCalledWith(9, { source: 'published' })
      expect(document.body.textContent).not.toContain('回滚到这一版')
      expect(canEditTwin(STATUS({ can_edit: canEdit }))).toBe(false)
    })
  test('从没发布过：默认看客户现在看到的（自动图），版本记录空状态说明', async () => {
    twinApi(STATUS({ source: 'auto', published: null, draft: null })); api.twinVersions = async () => ({ items: [], page: 1, page_size: 5, total: 0 }); await tab()
    expect(api.twinPreview).toHaveBeenCalledWith(9, { source: 'current' })
    expect($('twin-versions-empty').textContent).toContain('还没有发布过')
    expect($('twin-publish').disabled).toBe(true); expect($('twin-withdraw')).toBeNull()
  })
})

describe('手机宽度（< 768）', () => {
  test('「编辑」变成提示语；导入 / 导出不出现；发布、回滚是两个大按钮', async () => {
    phone = true; await tab()
    expect($('twin-edit')).toBeNull(); expect($('twin-edit-hint').textContent).toContain('编辑请用电脑打开')
    expect($('twin-import')).toBeNull(); expect($('twin-export')).toBeNull()
    expect($('twin-publish')).not.toBeNull(); expect($('twin-rollback-pick')).not.toBeNull()
    expect(document.body.textContent).toContain('导入 / 导出 JSON 请用电脑')
  })
  test('只读角色在手机上：只有提示语，没有发布 / 回滚', async () => {
    phone = true; as('viewer'); twinApi(STATUS({ can_edit: false })); await tab()
    expect($('twin-edit-hint')).not.toBeNull(); expect($('twin-publish')).toBeNull(); expect($('twin-rollback-pick')).toBeNull()
  })
})

describe('导入 JSON', () => {
  const pick = async (text) => {
    const input = $('twin-import-file'), f = new File([text], 'x.json', { type: 'application/json' })
    Object.defineProperty(input, 'files', { value: [f], configurable: true }); input.dispatchEvent(new Event('change')); await settle()
  }
  test('坏 JSON：弹窗里逐条列出，不发请求、不关弹窗、导入按钮置灰', async () => {
    api.twinImport = vi.fn(); await tab(); await click('twin-import')
    await pick('{ "schema": ')
    const rows = $$('twin-issue', $('twin-import-dialog'))
    expect(rows).toHaveLength(1); expect(rows[0].textContent).toContain('不是合法的 JSON')
    expect(api.twinImport).not.toHaveBeenCalled(); expect($('twin-import-ok').disabled).toBe(true); expect($('twin-import-dialog')).not.toBeNull()
    expect(parseImport('[1]').issues[0].code).toBe('unknown_format')
  })
  test('后端只校验返回 422 twin_invalid：逐项列出（含文档里的位置），不能导入', async () => {
    const items = [{ level: 'error', code: 'other_station', msg: '文件里的 station 不是本项目（拷错文件了？）', path: 'station' },
      { level: 'error', code: 'device_gone', msg: 'assets[0]：引用了不在本站的设备，不能发布', path: 'assets[0]' }]
    api.twinImport = vi.fn(async () => { throw new ApiError(422, 'HTTP 422', 'twin_invalid', items) })
    await tab(); await click('twin-import'); await pick('{"schema":"newco.twin.site/2","assets":[]}')
    expect(api.twinImport).toHaveBeenCalledWith(9, { draft_rev: 4, content: { schema: 'newco.twin.site/2', assets: [] }, check_only: true })
    const rows = $$('twin-issue', $('twin-import-dialog')); expect(rows).toHaveLength(2)
    expect(rows[1].textContent).toContain('assets[0]'); expect(rows[0].textContent).toContain('不是本项目的文件')
    expect($('twin-import-ok').disabled).toBe(true)
  })
  test('只有提醒：「仍然导入为草稿」再带 draft_rev 存；已有草稿时标题说明会替换', async () => {
    api.twinImport = vi.fn(async (sid, b) => ({ saved: !b.check_only, mode: 'full', draft_rev: 5, issues: [{ level: 'warn', code: 'new_device', msg: '图上没有', device: 'c1' }], counts: { error: 0, warn: 1, info: 0 } }))
    await tab(); await click('twin-import')
    expect($('twin-import-dialog').textContent).toContain('用导入的文件替换草稿')
    await pick('{"assets":[]}')
    expect($('twin-import-ok').textContent).toContain('仍然导入为草稿')
    await click('twin-import-ok')
    expect(api.twinImport).toHaveBeenLastCalledWith(9, { draft_rev: 4, content: { assets: [] } })
    expect(toast.success).toHaveBeenCalled()
  })
})

describe('确认弹窗', () => {
  test('回滚：输入站码才能点，请求带 seq + confirm', async () => {
    api.twinRollback = vi.fn(async () => V(8, { current: true })); await tab()
    await click('twin-rollback-5')
    expect($('confirm-danger').textContent).toContain('回滚到第 5 版'); expect($('confirm-ok').disabled).toBe(true)
    await type(document.body.querySelector('#confirm-input'), 'st-x'); expect($('confirm-ok').disabled).toBe(true)
    await type(document.body.querySelector('#confirm-input'), 'st-9'); await click('confirm-ok')
    expect(api.twinRollback).toHaveBeenCalledWith(9, 5, 'st-9'); expect(api.twin).toHaveBeenCalledTimes(2)
  })
  test('撤回：输入站码，后端报错在弹窗里显示', async () => {
    api.twinWithdraw = vi.fn(async () => { throw new ApiError(400, 'confirm 要填项目的站码', 'confirm_required') }); await tab()
    await click('twin-withdraw'); await type(document.body.querySelector('#confirm-input'), 'st-9'); await click('confirm-ok')
    expect(api.twinWithdraw).toHaveBeenCalledWith(9, 'st-9'); expect($('confirm-danger').textContent).toContain('站码不对')
  })
  test('丢弃草稿：409 draft_conflict 说清是谁改的，并重新载入状态', async () => {
    api.twinDiscard = vi.fn(async () => { throw new ApiError(409, { message: 'x', draft_rev: 6, by: '李工', at: '2026-12-10T08:00:00+08:00' }, 'draft_conflict') })
    await tab(); await click('twin-discard'); await click('twin-discard-ok')
    expect(api.twinDiscard).toHaveBeenCalledWith(9, 4)
    expect($('twin-discard-error').textContent).toContain('李工 12-10 08:00 刚改过')
    expect(api.twin).toHaveBeenCalledTimes(2)
  })
})

describe('发布', () => {
  test('选填备注，带 draft_rev；成功提示「第 8 版已发布」', async () => {
    api.twinPublish = vi.fn(async () => ({ ...V(8, { current: true }), summary: '移动 3 台', draft_rev: 5, issues: [] })); await tab()
    await click('twin-publish')
    expect($('twin-publish-dialog').textContent).toContain('把草稿发布为第 8 版')
    expect($('twin-publish-summary').textContent).toContain('移动 3 台')
    await type($('twin-publish-note'), '  按现场调整 '); await click('twin-publish-ok')
    expect(api.twinPublish).toHaveBeenCalledWith(9, { draft_rev: 4, note: '按现场调整' })
    expect(toast.success.mock.calls[0][0]).toBe('第 8 版已发布，看板已更新')
  })
  test('草稿有错误：标题「还不能发布」，发布按钮置灰', async () => {
    api.twinPreview = vi.fn(async () => PREVIEW([{ level: 'error', code: 'dangling_pipe', msg: '悬空管道 P-7', ref: 'd1' }])); await tab()
    await click('twin-publish')
    expect($('twin-publish-dialog').textContent).toContain('还不能发布：有 1 个错误'); expect($('twin-publish-ok').disabled).toBe(true)
  })
  test('409 draft_conflict：弹窗里说明、页签重新载入；422 twin_invalid：问题清单换成服务端的', async () => {
    api.twinPublish = vi.fn(async () => { throw new ApiError(409, { message: 'x', by: '李工', at: null }, 'draft_conflict') }); await tab()
    await click('twin-publish'); await click('twin-publish-ok')
    expect($('twin-publish-error').textContent).toContain('李工 刚改过'); expect(api.twin).toHaveBeenCalledTimes(2)
    api.twinPublish = vi.fn(async () => { throw new ApiError(422, 'HTTP 422', 'twin_invalid', [{ level: 'error', code: 'device_gone', msg: '引用了不在本站的设备', path: 'assets.add[0]' }]) })
    await click('twin-publish-ok')
    expect($('twin-publish-dialog').textContent).toContain('引用了不在本站的设备'); expect($('twin-publish-ok').disabled).toBe(true)
  })
})

describe('问题清单 / 纯函数', () => {
  test('标题用图上的设备名称 + 位号，找不到用问题码的中文；点一条在图上定位', async () => {
    const devs = mockTwinLayout().devices
    expect(issueRow({ level: 'warn', code: 'unbound_point', msg: '', ref: 'f2' }, devs).title).toBe('精密过滤器 F-02')
    expect(issueRow({ level: 'info', code: 'point_gone', msg: '', path: 'bindings.c3.t' }, devs)).toMatchObject({ title: '测点已不在本站', dev: null })
    expect(issueRow({ level: 'warn', code: 'new_device', msg: '', device: 'c9', name: '9# 空压机' }, devs).title).toBe('9# 空压机')
    await tab()
    expect($('twin-issue').textContent).toContain('精密过滤器 F-02')
  })
  test('报错翻译不露出对象 / 英文', () => {
    expect(twinErr(new ApiError(413, '内容 600 KB', 'too_large'))).toBe('文件太大：超过 512 KB')
    expect(twinErr(new ApiError(409, { by: null }, 'draft_conflict'))).toContain('别人')
  })
  test('实时数据取不到：只画结构，写明没有实时数据', async () => {
    await tab()
    expect($('twin-preview').textContent).toContain('没有实时数据')
  })
  test('实时数据 403（没开通 / 看不到）不再每 5 秒重试；取得到时每 5 秒刷新', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    try {
      await tab(); vi.advanceTimersByTime(20000); await settle()
      expect(api.twinLive).toHaveBeenCalledTimes(1)
      mounted.pop().unmount(); api.twinLive = vi.fn(async () => ({ devices: {} })); await tab(); vi.advanceTimersByTime(10000); await settle()
      expect(api.twinLive).toHaveBeenCalledTimes(3); expect($('twin-preview').textContent).toContain('实时数据 ·')
    } finally { vi.useRealTimers() }
  })
})
