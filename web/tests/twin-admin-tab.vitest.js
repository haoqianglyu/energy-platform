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
import TwinIssues from '../src/admin/components/TwinIssues.vue'
import IssueBar from '../src/admin/twin-editor/IssueBar.vue'
import { parseImport, issueRow, twinErr, canEditTwin } from '../src/admin/twin.js'
import { mockTwinLayout } from '../src/api/mock.js'

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s, root = document.body) => [...root.querySelectorAll(`[data-testid="${s}"]`)]
const click = async (s) => { $(s).click(); await settle() }
const type = async (el, v) => { el.value = v; el.dispatchEvent(new Event('input')); await settle() }
const as = (role, access) => { const m = fixtureMe(role); if (access) m.caps.twin_layout = { access, scope: access === 'none' ? null : m.caps.twin_layout.scope }; me.value = m }
let phone = false
const P9 = { id: 9, code: 'st-9', name: '项目 9', tenant: { id: 1, name: '客户' }, agent: { id: 2, name: '服务商', is_direct: false }, status: 'online', stage: null, created_at: '2026-11-01T00:00:00+08:00' }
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
// 走真实 req（admin/api.js）：stub fetch 返回后端的原样响应，保证错误对象的形状和线上一致（自审建议 1）
const realApi = async () => (await vi.importActual('../src/admin/api.js')).api
const reply = (status, json) => vi.fn(async () => new Response(JSON.stringify(json), { status, headers: { 'content-type': 'application/json' } }))
const CONFLICT = { detail: { message: '别人刚改过这张图的草稿，两份不能自动合并', draft_rev: 6, by: '李工', at: '2026-12-10T08:00:00+08:00' }, code: 'draft_conflict' }
const WRITE = ['twin-publish', 'twin-import', 'twin-export', 'twin-withdraw', 'twin-discard', 'twin-rollback-6', 'twin-rollback-5', 'twin-rollback-pick', 'twin-edit', 'twin-publish-row', 'twin-export-7']   // 最后两个：手机草稿行的「发布…」、当前版本行的「导出」（Opus 第 1 轮必须修 1）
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
  test('平台管理员有草稿：默认看草稿（黄条写明客户看到的仍是第 7 版），写按钮都在；「编辑孪生图」和草稿行「继续编辑」可点（编辑器 E2）', async () => {
    await tab()
    expect(api.twinPreview).toHaveBeenCalledWith(9, { source: 'draft' })
    expect($('twin-draft-banner').textContent).toContain('客户看到的仍是第 7 版')
    for (const t of ['twin-publish', 'twin-import', 'twin-export', 'twin-export-7', 'twin-withdraw', 'twin-discard', 'twin-rollback-6']) expect($(t), t).not.toBeNull()
    expect($('twin-rollback-7')).toBeNull()   // 当前显示的那一版不能回滚到自己
    expect($('twin-edit').disabled).toBeFalsy(); expect($('twin-continue')).not.toBeNull(); expect($('twin-readonly')).toBeNull()
  })
  test.each([['tenant_admin', null, false], ['viewer', null, false], ['agent_admin', null, false], ['platform_admin', 'ro', true]])(
    '%s（能力 %s、can_edit %s）：没有任何写按钮，显示「只读」，默认看已发布', async (role, access, canEdit) => {
      as(role, access); twinApi(STATUS({ can_edit: canEdit })); await tab()
      for (const t of [...WRITE, 'twin-continue']) expect($(t), t).toBeNull()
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
  test('默认图（自动图没开）：来源链上亮的那格写默认图，和上面「客户现在看到的」一致（E3d）', async () => {
    twinApi(STATUS({ source: 'default', twin_auto: false, published: null, draft: null })); api.twinVersions = async () => ({ items: [], page: 1, page_size: 5, total: 0 }); await tab()
    expect($('twin-source').textContent).toBe('默认图（只画空压机）'); expect($('twin-chain-auto').textContent).toBe('默认图（只画空压机）')
  })
})

describe('手机宽度（< 768）', () => {
  test('手机只看（强哥 12-12）：能编辑的人也没有编辑 / 发布 / 回滚 / 丢弃 / 撤回 / 导入导出，只有「请在电脑上编辑」', async () => {
    phone = true; await tab()
    expect($('twin-edit-hint').textContent).toContain('请在电脑上编辑'); expect($('twin-edit-hint').textContent).not.toContain('发布和回滚')
    for (const t of WRITE) expect($(t), t).toBeNull()
    expect($('twin-continue')).toBeNull()
    expect(document.body.textContent).toContain('编辑、发布、回滚请用电脑')
    // 看还在：版本「查看」、草稿「查看」、2D 预览
    expect($('twin-look-6')).not.toBeNull(); expect($('twin-version-draft').textContent).toContain('查看'); expect($('twin-preview')).not.toBeNull()
  })
  test('横过来的大屏手机（触屏、短边 < 760，宽度过 768）也按手机：只看', async () => {
    const sw = Object.getOwnPropertyDescriptor(window.screen, 'width'), sh = Object.getOwnPropertyDescriptor(window.screen, 'height')
    Object.defineProperty(window.screen, 'width', { configurable: true, get: () => 932 }); Object.defineProperty(window.screen, 'height', { configurable: true, get: () => 430 })
    window.matchMedia = (q) => ({ matches: /pointer: coarse/.test(q), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
    try {
      await tab()
      expect($('twin-edit-hint')).not.toBeNull(); for (const t of WRITE) expect($(t), t).toBeNull()
    } finally {
      for (const [k, d] of [['width', sw], ['height', sh]]) d ? Object.defineProperty(window.screen, k, d) : delete window.screen[k]
    }
  })
  test('只读角色在手机上：只有提示语，没有发布 / 回滚', async () => {
    phone = true; as('viewer'); twinApi(STATUS({ can_edit: false })); await tab()
    expect($('twin-edit-hint')).not.toBeNull()
    for (const t of WRITE) expect($(t), t).toBeNull()   // 含草稿行的「发布…」（twin-publish-row）
  })
  test('状态条压成一行加三小格（界面设计 1.9）：版本 + 草稿一行，下面问题 / 已上图 / 未摆放', async () => {
    phone = true; await tab()
    const s = $('twin-status')
    expect(s.querySelector('.grid-cols-3').children).toHaveLength(3)
    expect(s.textContent).toContain('第 7 版'); expect($('twin-draft').textContent).toContain('草稿 3 处改动')
    const cells = [...s.querySelector('.grid-cols-3').children].map((c) => c.textContent.replace(/\s+/g, ''))
    expect(cells).toEqual(['1个提醒草稿', '5台已上图客户看到的', '0台未摆放客户看到的'])   // 上图台数是客户看到那一版的（Opus 第 2 轮细节 2）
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
  // Codex 第 1 轮必须修 1：导入写路径的 409 / 413，走真实 req（stub fetch 返回后端原样响应）
  test('导入保存撞上 409 draft_conflict：说清是谁改的、页签重新载入状态，弹窗锁住不能再提交也不能换文件', async () => {
    const real = await realApi()
    const f = vi.fn(async (url, init) => (JSON.parse(init.body).check_only
      ? new Response(JSON.stringify({ saved: false, mode: 'overlay', draft_rev: 4, issues: [], counts: { error: 0, warn: 0, info: 0 } }), { status: 200, headers: { 'content-type': 'application/json' } })
      : new Response(JSON.stringify(CONFLICT), { status: 409, headers: { 'content-type': 'application/json' } })))
    vi.stubGlobal('fetch', f); api.twinImport = (...a) => real.twinImport(...a)
    try {
      await tab(); await click('twin-import'); await pick('{"schema":"newco.twin.site.overlay/1"}')
      expect($('twin-import-ok').disabled).toBe(false)
      await click('twin-import-ok')
      expect(f.mock.calls.map((c) => c[0])).toEqual(['/api/admin/projects/9/twin/import', '/api/admin/projects/9/twin/import'])
      expect($('twin-import-error').textContent).toContain('李工 12-10 08:00 刚改过'); expect(api.twin).toHaveBeenCalledTimes(2)
      expect($('twin-import-dialog')).not.toBeNull(); expect($('twin-import-ok').disabled).toBe(true); expect($('twin-import-file').disabled).toBe(true)
      await click('twin-import-ok'); expect(f).toHaveBeenCalledTimes(2)
    } finally { vi.unstubAllGlobals() }
  })
  test('导入文件超过上限（413 too_large，校验时就拒）：弹窗里写明 512 KB 上限、弹窗不关、不能保存', async () => {
    const real = await realApi(), f = reply(413, { detail: '内容 600 KB，超过上限 512 KB', code: 'too_large' })
    vi.stubGlobal('fetch', f); api.twinImport = (...a) => real.twinImport(...a)
    try {
      await tab(); await click('twin-import'); await pick('{"schema":"newco.twin.site/2","assets":[]}')
      expect(f).toHaveBeenCalledTimes(1); expect(JSON.parse(f.mock.calls[0][1].body).check_only).toBe(true)
      expect($('twin-import-error').textContent).toBe('文件太大：超过 512 KB')
      expect($('twin-import-dialog')).not.toBeNull(); expect($('twin-import-ok').disabled).toBe(true)
      await click('twin-import-ok'); expect(f).toHaveBeenCalledTimes(1)
    } finally { vi.unstubAllGlobals() }
  })
})

describe('版本记录翻页 / 不叠加时的样子 / 状态条口径', () => {
  test('101 个版本：先给 5 版；点「更早的」按每页 100 取第 1 页，再点取第 2 页，101 版全列出、按钮消失', async () => {
    const all = Array.from({ length: 101 }, (_, i) => V(101 - i, { current: i === 0 }))
    twinApi(STATUS({ published: all[0] }))
    api.twinVersions = vi.fn(async (sid, { page = 1, page_size: n }) => ({ items: all.slice((page - 1) * n, page * n), page, page_size: n, total: 101 }))
    await tab()
    expect($$('twin-version-101')).toHaveLength(1); expect($('twin-more').textContent).toContain('更早的 96 个版本')
    await click('twin-more')
    expect(api.twinVersions).toHaveBeenLastCalledWith(9, { page: 1, page_size: 100 }); expect($('twin-more').textContent).toContain('更早的 1 个版本')
    await click('twin-more')
    expect(api.twinVersions).toHaveBeenLastCalledWith(9, { page: 2, page_size: 100 })
    expect($('twin-version-1')).not.toBeNull()
    expect(document.body.querySelectorAll('[data-testid^="twin-version-"]:not([data-testid="twin-version-draft"])')).toHaveLength(101)
    expect($('twin-more')).toBeNull()
  })
  test('看草稿（不叠加实时）：黄条说明草稿不显示实时读数；有测点的设备画成中性，不出「状态未知」', async () => {
    await tab()
    const draw = $('twin-preview').querySelector('.tw2d-wrap')
    expect($('twin-preview').textContent).toContain('草稿不显示实时读数'); expect(draw.textContent).not.toContain('状态未知')
    expect(draw.querySelectorAll('.tw-node.st-nopoint rect.tw-tile.dashed').length).toBeGreaterThan(0)   // 本来没测点的过滤器 / 冷干机照样是虚线框
  })
  test('状态条的上图台数写明是客户看到的那一版（和「问题（草稿）」分开说）', async () => {
    await tab()
    expect(document.body.textContent).toContain('设备（客户看到的）')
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
  test('丢弃草稿：409 draft_conflict（走真实 req）说清是谁改的、重新载入状态，确认按钮锁住不能再丢别人的草稿', async () => {
    const real = await realApi(), f = reply(409, CONFLICT); vi.stubGlobal('fetch', f)
    api.twinDiscard = (...a) => real.twinDiscard(...a)
    try {
      await tab(); await click('twin-discard'); await click('twin-discard-ok')
      expect(f.mock.calls[0][0]).toBe('/api/admin/projects/9/twin/draft?draft_rev=4')
      expect($('twin-discard-error').textContent).toContain('李工 12-10 08:00 刚改过')
      expect(api.twin).toHaveBeenCalledTimes(2); expect($('twin-discard-ok').disabled).toBe(true)
      await click('twin-discard-ok'); expect(f).toHaveBeenCalledTimes(1)
    } finally { vi.unstubAllGlobals() }
  })
  test('回滚遇到 409 state_changed：确认按钮锁住，关掉重开才能再点', async () => {
    api.twinRollback = vi.fn(async () => { throw new ApiError(409, '第 5 版就是当前显示的版本', 'state_changed') }); await tab()
    await click('twin-rollback-5'); await type(document.body.querySelector('#confirm-input'), 'st-9'); await click('confirm-ok')
    expect($('confirm-danger').textContent).toContain('第 5 版就是当前显示的版本'); expect($('confirm-ok').disabled).toBe(true)
    await click('confirm-cancel'); await click('twin-rollback-6'); await type(document.body.querySelector('#confirm-input'), 'st-9')
    expect($('confirm-ok').disabled).toBe(false)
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
  test('409 draft_conflict（走真实 req）：弹窗里说明是谁改的、页签重新载入，发布按钮锁住', async () => {
    const real = await realApi(), f = reply(409, { ...CONFLICT, detail: { ...CONFLICT.detail, at: null } }); vi.stubGlobal('fetch', f)
    api.twinPublish = (...a) => real.twinPublish(...a)
    try {
      await tab(); await click('twin-publish'); await click('twin-publish-ok')
      expect(JSON.parse(f.mock.calls[0][1].body)).toEqual({ draft_rev: 4, note: '' })
      expect($('twin-publish-error').textContent).toContain('李工 刚改过'); expect(api.twin).toHaveBeenCalledTimes(2)
      expect($('twin-publish-ok').disabled).toBe(true)
    } finally { vi.unstubAllGlobals() }
  })
  test('422 twin_invalid：问题清单换成服务端的，发布按钮置灰', async () => {
    api.twinPublish = vi.fn(async () => { throw new ApiError(422, 'HTTP 422', 'twin_invalid', [{ level: 'error', code: 'device_gone', msg: '引用了不在本站的设备', path: 'assets.add[0]' }]) }); await tab()
    await click('twin-publish'); await click('twin-publish-ok')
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
    // 页签问题清单：只靠位置区分的行带小字位置，对上设备的行不带
    const w = mount(TwinIssues, { props: { rows: [issueRow({ level: 'info', code: 'point_gone', msg: 'bindings.c3.t_out：绑定的测点已不在本站', path: 'bindings.c3.t_out' }, devs),
      issueRow({ level: 'warn', code: 'unbound_point', msg: 'bindings.f2.dp：f2（F-02）：必绑测点 dp（压差）未绑', ref: 'f2', path: 'bindings.f2.dp' }, devs)] } })
    const [info, named] = w.findAll('[data-testid=twin-issue]')
    expect(info.find('[data-testid=twin-issue-where]').text()).toBe('bindings.c3.t_out'); expect(named.find('[data-testid=twin-issue-where]').exists()).toBe(false)
    w.unmount()
  })
  test('问题说明是人话：不露位置代码（bindings.f-01.dp：）和设备 id，必绑测点 / 接口用中文名（强哥 12-11）', () => {
    const devs = [{ id: 'f-01', name: '精密过滤器', tag: 'F-01' }, { id: 'h1', name: '分水器' }]
    const ub = issueRow({ level: 'warn', code: 'unbound_point', msg: 'bindings.f-01.dp：f-01（F-01）：必绑测点 dp（压差）未绑', ref: 'f-01', path: 'bindings.f-01.dp' }, devs)
    expect(ub).toMatchObject({ title: '精密过滤器 F-01', msg: '必绑测点「压差」还没绑' })
    expect(issueRow({ level: 'warn', code: 'open_port', msg: 'h1：接口 out2 没有连接（管路敞口或漏配拓扑）', ref: 'h1' }, devs).msg).toBe('出口 2 没接管道（管道敞口，或拓扑里漏了这根管）')
    expect(issueRow({ level: 'warn', code: 'open_port', msg: 'h1：接口 bp 没有连接（管路敞口或漏配拓扑）', ref: 'h1' }, devs).msg).toMatch(/^旁通口没接管道/)
    expect(issueRow({ level: 'warn', code: 'unknown_ref', msg: 'assets[2].part_of：h1.part_of 指向不存在的设备 zz', ref: 'h1', path: 'assets[2].part_of' }, devs).msg).toBe('所属设备指向不存在的设备 zz')
    // 找不到设备（标题是问题码的中文）：只去位置前缀，保留设备 id 好排查
    expect(issueRow({ level: 'warn', code: 'unbound_point', msg: 'bindings.x9.dp：x9（）：必绑测点 dp（）未绑', ref: 'x9', path: 'bindings.x9.dp' }, devs).msg).toBe('x9（）：必绑测点「dp」还没绑')
    expect(issueRow({ level: 'warn', code: 'unknown_ref', msg: 'assets[2].part_of：h9.part_of 指向不存在的设备 zz', ref: 'h9', path: 'assets[2].part_of' }, devs).msg).toBe('h9 的所属设备指向不存在的设备 zz')
    expect(issueRow({ level: 'warn', code: 'open_port', msg: 'h1：接口 foo 没有连接（管路敞口或漏配拓扑）', ref: 'h1' }, devs).msg).toMatch(/^接口 foo 没接管道/)
    // 对上了设备但它没有名称和位号（标题退回问题码的中文）：正文保留设备 id，不然分不清是哪台
    const bare = issueRow({ level: 'warn', code: 'open_port', ref: 'h1', msg: 'h1：接口 out 没有连接（管路敞口或漏配拓扑）' }, [{ id: 'h1' }])
    expect(bare.title).toBe('设备没有接管道'); expect(bare.msg).toBe('h1：出口没接管道（管道敞口，或拓扑里漏了这根管）')
    expect(issueRow({ level: 'warn', code: 'unknown_ref', ref: 'h1', msg: 'h1.part_of 指向不存在的设备 zz' }, [{ id: 'h1' }]).msg).toBe('h1 的所属设备指向不存在的设备 zz')
    // 没有设备的结构问题：位置前缀照去，正文不动
    expect(issueRow({ level: 'error', code: 'bad_type', msg: 'topology.pipes[0]：管路应为对象', path: 'topology.pipes[0]' }).msg).toBe('管路应为对象')
    // 只靠位置区分的问题（对不上有名字的设备）：位置挪到 where 单独显示，几条一样的错误分得出来；对上有名字的设备时不给 where
    expect(issueRow({ level: 'error', code: 'device_gone', msg: 'assets[3]：引用了不在本站的设备，不能发布', path: 'assets[3]' }, devs)).toMatchObject({ msg: '引用了不在本站的设备，不能发布', where: 'assets[3]' })
    expect(ub.where).toBeNull()
    // id 里带正则特殊字符也不炸
    expect(issueRow({ level: 'warn', code: 'open_port', msg: 'a.(1：接口 in 没有连接（管路敞口或漏配拓扑）', ref: 'a.(1' }, [{ id: 'a.(1', name: '罐' }]).msg).toMatch(/^进口没接管道/)
  })
  test('报错翻译不露出对象 / 英文', () => {
    expect(twinErr(new ApiError(413, '内容 600 KB', 'too_large'))).toBe('文件太大：超过 512 KB')
    expect(twinErr(new ApiError(409, 'HTTP 409', 'draft_conflict', undefined, undefined, { by: null }))).toContain('别人')
    expect(twinErr(new ApiError(409, 'HTTP 409', 'draft_conflict'))).not.toContain('undefined')
  })
  test('实时读数只叠加在客户现在看到的那一版上：看草稿时不取，切到已发布（平台发布）才取', async () => {
    api.twinLive = vi.fn(async () => ({ devices: {} })); await tab()
    expect(api.twinLive).not.toHaveBeenCalled(); expect($('twin-preview').textContent).toContain('实时读数只叠加在客户现在看到的那一版上')
    await click('twin-view-published')
    expect(api.twinLive).toHaveBeenCalledTimes(1); expect($('twin-preview').textContent).toContain('实时数据 ·')
    await click('twin-view-auto'); expect($('twin-preview').textContent).toContain('实时读数只叠加')
  })
  test('实时数据取不到：只画结构；没有测点的设备不合成「暂无数据」（组件自己显示无测点 / 状态未知）', async () => {
    as('viewer'); twinApi(STATUS({ can_edit: false })); await tab()
    expect(api.twinLive).toHaveBeenCalled()
    expect($('twin-preview').textContent).toContain('没有实时数据'); expect($('twin-preview').textContent).not.toContain('暂无数据')
  })
  test('实时数据多久前：新鲜才是绿点；2 分钟没数据只有红点；从没报过数据不说「超过 1 小时」', async () => {
    const show = async (d) => { while (mounted.length) mounted.pop().unmount(); api.twinLive = vi.fn(async () => ({ devices: {}, ...d })); await tab(); await click('twin-view-published')
      const f = $('twin-preview').querySelector('[data-testid="fresh"]'); return [$('twin-live-dot')?.className.match(/bg-[\w-]+/)?.[0] ?? null, f.dataset.state, f.textContent.trim()] }
    expect(await show({ status: 'active', gateway: { age_s: 3 } })).toEqual(['bg-success', 'ok', '3 秒前'])
    expect(await show({ status: 'active', gateway: { age_s: 125 } })).toEqual([null, 'dead', '2 分钟前 · 没更新'])
    expect(await show({ status: 'active', gateway: { age_s: null } })).toEqual([null, 'dead', '超过 1 小时没更新'])
    expect(await show({ status: 'pending', gateway: { age_s: null } })).toEqual(['bg-muted-foreground', 'ok', '最近 1 小时没有数据'])
  })
  test('实时数据 403（没开通 / 看不到）不再每 5 秒重试；取得到时每 5 秒刷新', async () => {
    as('viewer'); twinApi(STATUS({ can_edit: false }))
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    try {
      await tab(); vi.advanceTimersByTime(20000); await settle()
      expect(api.twinLive).toHaveBeenCalledTimes(1)
      mounted.pop().unmount(); api.twinLive = vi.fn(async () => ({ devices: {} })); await tab(); vi.advanceTimersByTime(10000); await settle()
      expect(api.twinLive).toHaveBeenCalledTimes(3); expect($('twin-preview').textContent).toContain('实时数据 ·')
    } finally { vi.useRealTimers() }
  })
  test('问题行：图标的读屏文字是中文；能定位的行是按钮，Enter / 空格触发定位，不能定位的行不进 Tab 序', async () => {
    const w = mount(TwinIssues, { props: { locate: true, rows: [{ level: 'error', title: 'A', dev: 'f2' }, { level: 'warn', title: 'B', dev: null }] } })
    const [a, b] = w.findAll('[data-testid="twin-issue"]')
    expect(a.find('[aria-label]').attributes('aria-label')).toBe('错误'); expect(b.find('[aria-label]').attributes('aria-label')).toBe('提醒')
    expect([a.attributes('role'), a.attributes('tabindex')]).toEqual(['button', '0']); expect(b.attributes('role')).toBeUndefined(); expect(b.attributes('tabindex')).toBeUndefined()
    await a.trigger('keydown', { key: 'Enter' }); await a.trigger('keydown', { key: ' ' }); await b.trigger('keydown', { key: 'Enter' })
    expect(w.emitted('locate')).toEqual([['f2'], ['f2']]); w.unmount()
  })
  test('页签角标：有错误红、只有提醒琥珀', async () => {
    twinApi(STATUS({ issues: { of: 'draft', error: 1, warn: 2, info: 0 } })); await route('/projects/9?tab=twin')
    expect($('tab-twin-count').className).toContain('text-destructive')
    mounted.pop().unmount(); document.body.innerHTML = ''
    twinApi(STATUS({ issues: { of: 'draft', error: 0, warn: 2, info: 0 } })); await route('/projects/9?tab=twin')
    expect($('tab-twin-count').className).toContain('text-warning-ink'); expect($('tab-twin-count').textContent).toBe('2')
  })
})

describe('评审第 1 轮补的', () => {
  test('图例带上管道介质那一行（传了 layout）', async () => {
    await tab()
    expect($('twin-preview').textContent).toContain('有气，箭头是流向')
  })
  test('error 级的 device_gone / point_gone 标题是「引用了不在本站的…」；info 级仍是「已不在本站」', () => {
    expect(issueRow({ level: 'error', code: 'device_gone', msg: '' }).title).toBe('引用了不在本站的设备')
    expect(issueRow({ level: 'error', code: 'point_gone', msg: '' }).title).toBe('引用了不在本站的测点')
    expect(issueRow({ level: 'info', code: 'point_gone', msg: '' }).title).toBe('测点已不在本站')
  })
  test('手机效果弹窗注明只看排布，不叠加实时读数', async () => {
    await tab(); await click('twin-phone-preview')
    expect($('twin-phone-dialog').textContent).toContain('只看排布')
  })
})

describe('评审第 2 轮补的', () => {
  test('实时读数 403 停取后，换 project prop（同一实例）会重新去取', async () => {
    as('viewer'); twinApi(STATUS({ can_edit: false }))
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    try {
      const w = await tab(); vi.advanceTimersByTime(15000); await settle()
      expect(api.twinLive).toHaveBeenCalledTimes(1)
      api.twinLive = vi.fn(async () => ({ devices: {} }))
      await w.setProps({ project: { ...P9, id: 10, code: 'st-10' } }); await settle()
      vi.advanceTimersByTime(5000); await settle()
      expect(api.twinLive).toHaveBeenCalledWith(10)
    } finally { vi.useRealTimers() }
  })
  test('版本翻页：两页之间有重复的（翻页时刚好发了新版）按 id 去重；取失败回退页数并提示，按钮还能再点', async () => {
    const all = Array.from({ length: 120 }, (_, i) => V(120 - i, { current: i === 0 }))
    twinApi(STATUS({ published: all[0] }))
    let fail = true
    api.twinVersions = vi.fn(async (sid, { page = 1, page_size: n }) => {
      if (n === 100 && fail) throw new ApiError(500, '服务器出错')
      const from = page === 2 ? 99 : 0   // 第 2 页从第 100 条开始，和第 1 页最后一条重叠
      return { items: all.slice(from, from + n), page, page_size: n, total: 120 }
    })
    await tab()
    await click('twin-more')
    expect(toast.error).toHaveBeenCalled(); expect($('twin-more').textContent).toContain('更早的 115 个版本'); expect($('twin-version-21')).toBeNull()
    fail = false
    await click('twin-more'); expect(api.twinVersions).toHaveBeenLastCalledWith(9, { page: 1, page_size: 100 })
    await click('twin-more'); expect(api.twinVersions).toHaveBeenLastCalledWith(9, { page: 2, page_size: 100 })
    const ids = [...document.body.querySelectorAll('[data-testid^="twin-version-"]:not([data-testid="twin-version-draft"])')].map((e) => e.dataset.testid)
    expect(ids).toHaveLength(120); expect(new Set(ids).size).toBe(120)
  })
  test('项目详情：没选中的「基本信息」「账号」面板真正隐藏（不留空面板占位）', async () => {
    await route('/projects/9?tab=twin')
    // 面板自己写了 grid / flex 的会盖掉 hidden 属性，必须带 data-[state=inactive]:hidden；没写的靠 hidden 属性就够
    const shaped = [...document.body.querySelectorAll('[role=tabpanel][data-state=inactive]')].filter((p) => /(^| )(grid|flex)( |$)/.test(p.className))
    expect(shaped.length).toBeGreaterThanOrEqual(2)   // 基本信息（grid）、账号（flex）
    for (const p of shaped) expect(p.className, p.className).toContain('data-[state=inactive]:hidden')
  })
})

describe('问题清单「去绑定」（编辑器 F4b）', () => {
  const UB = [{ level: 'warn', code: 'unbound_point', msg: 'bindings.f2.dp：f2（F-02）：必绑测点 dp（压差）未绑', ref: 'f2', path: 'bindings.f2.dp' }]
  const again = async (setup) => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; setup(); api.twinPreview.mockImplementation(async () => PREVIEW(UB)); await route('/projects/9?tab=twin') }
  const hrefs = () => $$('twin-issue-bind').map((a) => a.getAttribute('href')), to = '/projects/9/twin?select=f2&bind=dp'
  test('能编辑、电脑宽度：页签清单和发布弹窗都链到编辑器那一行', async () => {
    await again(() => {}); expect(hrefs()).toEqual([to])
    await click('twin-publish'); expect($$('twin-issue-bind', $('twin-publish-dialog')).map((a) => a.getAttribute('href'))).toEqual([to])
  })
  test('只读账号、只读能力、手机：问题照列，没有「去绑定」', async () => {
    for (const f of [() => { as('viewer'); twinApi(STATUS({ can_edit: false })) }, () => { as('platform_admin', 'ro'); twinApi() }, () => { phone = true; as('platform_admin'); twinApi() }]) {
      await again(f); expect($('twin-issue-list').textContent).toContain('还没绑'); expect(hrefs()).toEqual([])
    }
  })
})

describe('问题清单「去摆放」（编辑器 E3a）', () => {
  const NEW = [{ level: 'warn', code: 'new_device', msg: '本站有这台设备，图上还没摆。', device: 'c3', name: '3# 空压机' }]
  const again = async (setup) => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; setup(); api.twinPreview.mockImplementation(async () => PREVIEW(NEW)); await route('/projects/9?tab=twin') }
  test('能编辑、电脑宽度：「新设备没摆到图上」那行有「去摆放」，链到编辑器 ?select=；只读角色、手机宽度都没有', async () => {
    await again(() => {})
    expect($$('twin-issue-place').map((a) => a.getAttribute('href'))).toEqual(['/projects/9/twin?select=c3'])
    await again(() => { as('viewer'); twinApi(STATUS({ can_edit: false })) }); expect($$('twin-issue-place')).toEqual([])
    await again(() => { phone = true; as('platform_admin'); twinApi() }); expect($('twin-issue-list')).not.toBeNull(); expect($$('twin-issue-place')).toEqual([])
  })
})

describe('编辑器底栏问题条的位置小字（#196）', () => {
  test('标题不是设备名的行显示位置，翻到下一条跟着换；对上有名字设备的行不显示', async () => {
    const devs = mockTwinLayout().devices
    const rows = [issueRow({ level: 'error', code: 'device_gone', msg: 'assets[3]：引用了不在本站的设备，不能发布', path: 'assets[3]' }, devs),
      issueRow({ level: 'error', code: 'device_gone', msg: 'assets[5]：引用了不在本站的设备，不能发布', path: 'assets[5]' }, devs),
      issueRow({ level: 'warn', code: 'unbound_point', msg: 'bindings.f2.dp：f2（F-02）：必绑测点 dp（压差）未绑', ref: 'f2', path: 'bindings.f2.dp' }, devs)]
    const w = mount(IssueBar, { props: { rows } })
    const cur = () => w.find('[data-testid=twin-issue-cur]').text()
    expect(cur()).toContain('assets[3]'); expect(cur()).toContain('引用了不在本站的设备，不能发布')
    await w.find('button[aria-label=下一条]').trigger('click')
    expect(cur()).toContain('assets[5]'); expect(cur()).not.toContain('assets[3]')
    await w.find('button[aria-label=下一条]').trigger('click')
    expect(cur()).toContain('精密过滤器 F-02'); expect(cur()).not.toMatch(/bindings|assets\[/)
    w.unmount()
  })
})
