// 孪生图编辑器 E1：读 / 存草稿（admin/api.js）和模拟后端（api/mockTwin.js）。编辑器设计 §3.6、附录 A。
// 真实请求只替换 fetch，按 docs/api/openapi.json 的 DraftBody 核对请求体的键（后端 extra="forbid"）。
import { describe, test, expect, vi, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { api, draftConflict, ApiError } from '../src/admin/api.js'
import { twinApi } from '../src/api/mockTwin.js'
import { openOverlay, moveNode, emptyOverlay, OVERLAY_SCHEMA } from '../src/admin/twin-editor/model.js'

const SCHEMAS = JSON.parse(readFileSync(resolve(__dirname, '../../docs/api/openapi.json'), 'utf8')).components.schemas
const json = (status, body) => ({ ok: status < 400, status, headers: { get: () => 'application/json' }, json: async () => body })
afterEach(() => vi.unstubAllGlobals())

describe('admin/api.js 草稿接口', () => {
  test('读草稿 GET …/twin/draft；存草稿 PUT 带 { draft_rev, mode: overlay, content }，键和 DraftBody 一致', async () => {
    const calls = []
    vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
      calls.push({ url, method: init.method, body: init.body && JSON.parse(init.body) })
      return init.method === 'PUT' ? json(200, { draft_rev: 6, at: 't' }) : json(200, { draft_rev: 5, mode: null, content: null, by: null, at: null, base_seq: null })
    }))
    expect((await api.twinDraft(21)).draft_rev).toBe(5)
    const content = { schema: OVERLAY_SCHEMA, views: { '2d': { nodes: { c1: [1, 2] } } } }
    expect(await api.twinSaveDraft(21, 5, content)).toEqual({ draft_rev: 6, at: 't' })
    expect(calls.map((c) => [c.method, c.url])).toEqual([['GET', '/api/admin/projects/21/twin/draft'], ['PUT', '/api/admin/projects/21/twin/draft']])
    expect(calls[1].body).toEqual({ draft_rev: 5, mode: 'overlay', content })
    const spec = SCHEMAS.DraftBody
    expect(Object.keys(calls[1].body).sort()).toEqual(Object.keys(spec.properties).sort())
    expect(spec.required.every((k) => k in calls[1].body)).toBe(true)
  })
  test('409 draft_conflict：取出对方、时间和最新 draft_rev；其他错误不是冲突', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(409, { detail: { message: '别人刚改过', draft_rev: 9, by: '李工', at: 't9' }, code: 'draft_conflict' })))
    const e = await api.twinSaveDraft(21, 5, emptyOverlay()).catch((x) => x)
    expect(e).toBeInstanceOf(ApiError)
    expect(draftConflict(e)).toEqual({ draft_rev: 9, by: '李工', at: 't9' })
    expect(draftConflict(new ApiError(409, '没有草稿可发布', 'state_changed'))).toBeNull()
    expect(draftConflict(new ApiError(413, '太大', 'too_large'))).toBeNull()
  })
})

describe('模拟后端：草稿读写', () => {
  const ME = { display_name: '我', caps: { twin_layout: { access: 'rw', scope: 'platform' } }, scopes: [] }
  const ctx = { stationOf: (id) => ({ id, code: `st-${id}`, agent_id: 1 }), layout: () => ({ devices: [], links: [] }), live: () => ({}) }
  const call = (method, sid, body, q = '', me = ME) => twinApi(method, `/admin/projects/${sid}/twin/draft`, new URLSearchParams(q), body, me, ctx)
  test('没草稿：content 为 null、draft_rev 照给；存了以后能读回来，draft_rev 加 1', () => {
    expect(call('GET', 41).json).toMatchObject({ draft_rev: 0, mode: null, content: null })
    const content = moveNode(emptyOverlay(), 'c1', [10, 20], { auto: { view2d: { nodes: { c1: [0, 0] } } } })
    expect(call('PUT', 41, { draft_rev: 0, mode: 'overlay', content }).json.draft_rev).toBe(1)
    expect(call('GET', 41).json).toMatchObject({ draft_rev: 1, mode: 'overlay', content })
  })
  test('draft_rev 不一致 409（带对方和最新 draft_rev），「用我的覆盖」带 409 里的 draft_rev 再存就成功', () => {
    call('PUT', 42, { draft_rev: 0, mode: 'overlay', content: emptyOverlay() })
    const r = call('PUT', 42, { draft_rev: 0, mode: 'overlay', content: { schema: OVERLAY_SCHEMA, title: '我的' } })
    expect(r.status).toBe(409)
    expect(r.json.code).toBe('draft_conflict')
    expect(r.json.detail).toMatchObject({ draft_rev: 1 })
    expect(call('PUT', 42, { draft_rev: r.json.detail.draft_rev, mode: 'overlay', content: { schema: OVERLAY_SCHEMA, title: '我的' } }).status).toBe(200)
    expect(call('GET', 42).json.content.title).toBe('我的')
  })
  test('超过 512 KB 413；mode 和内容对不上 422；只读角色读不了草稿', () => {
    const big = { schema: OVERLAY_SCHEMA, title: 'x'.repeat(512 * 1024) }
    expect(call('PUT', 43, { draft_rev: 0, mode: 'overlay', content: big }).status).toBe(413)
    expect(call('PUT', 43, { draft_rev: 0, mode: 'full', content: emptyOverlay() }).status).toBe(422)
    expect(call('GET', 43, undefined, '', { ...ME, caps: { twin_layout: { access: 'ro', scope: 'platform' } } }).status).toBe(403)
  })
  test('内容里的 station / tenant 不是本项目 422（同后端 _shape），是本项目的照存', () => {
    const tctx = { ...ctx, stationOf: (id) => ({ ...ctx.stationOf(id), tenant: 't-1' }) }   // 同 mock.js projDb 的形状（tenant 字段）
    const put = (content) => twinApi('PUT', '/admin/projects/45/twin/draft', new URLSearchParams(), { draft_rev: 0, mode: 'overlay', content }, ME, tctx)
    for (const extra of [{ station: 'st-other' }, { tenant: 't-2' }]) {
      const r = put({ ...emptyOverlay(), ...extra })
      expect(r.status).toBe(422)
      expect(r.json.detail.map((i) => i.code)).toEqual(['other_station'])
    }
    expect(put({ ...emptyOverlay(), station: 'st-45', tenant: 't-1' }).status).toBe(200)
  })
  test('打开时用草稿接口的 draft_rev：别人建了草稿又丢弃后第一次保存不冲突', () => {
    call('PUT', 44, { draft_rev: 0, mode: 'overlay', content: emptyOverlay() })
    const statusRev = twinApi('GET', '/admin/projects/44/twin', new URLSearchParams(), undefined, ME, ctx).json.draft_rev
    call('DELETE', 44, undefined, `draft_rev=${statusRev}`)   // 别人丢弃了草稿：draft_rev 又加 1
    const open = openOverlay(call('GET', 44).json, null)
    expect(open.draft_rev).toBe(statusRev + 1)
    expect(call('PUT', 44, { draft_rev: statusRev, mode: 'overlay', content: open.overlay }).status).toBe(409)   // 用状态接口那个就白白冲突
    expect(call('PUT', 44, { draft_rev: open.draft_rev, mode: 'overlay', content: open.overlay }).status).toBe(200)
  })
})
