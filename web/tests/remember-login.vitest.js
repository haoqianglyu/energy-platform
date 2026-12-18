// 保持登录：两边登录页都把勾选传给后端（勾了 30 天，不勾 12 小时，时长后端定），勾选照上次的来；不在网页里存密码
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { login } from '../src/auth.js'
import { markLogin, clearMark, keepPref, hadSession } from '../src/admin/session.js'

describe('login(remember)', () => {
  beforeEach(() => { vi.restoreAllMocks() })
  for (const [arg, want] of [[undefined, false], [false, false], [true, true]]) {
    it(`remember=${arg} → 请求体 remember=${want}`, async () => {
      const f = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{"username":"u"}', { status: 200, headers: { 'content-type': 'application/json' } }))
      expect(await login('u', 'secret-pw', arg)).toBeNull()
      const body = JSON.parse(f.mock.calls[0][1].body)
      expect(body).toEqual({ username: 'u', password: 'secret-pw', remember: want })
    })
  }
})

describe('管理平台登录页的勾选', () => {
  const mem = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), dump: () => JSON.stringify([...m]) } }
  let ls, ss
  beforeEach(() => { ls = mem(); ss = mem(); vi.stubGlobal('localStorage', ls); vi.stubGlobal('sessionStorage', ss) })
  it('默认不勾，之后照上次的来；不存密码', () => {
    expect(keepPref()).toBe(false)
    markLogin(true)
    expect([keepPref(), hadSession()]).toEqual([true, true])
    clearMark()   // 回到登录页
    expect([keepPref(), hadSession()]).toEqual([true, false])
    markLogin(false)
    expect(keepPref()).toBe(false)
    expect(ls.dump() + ss.dump()).not.toMatch(/pw|password/i)
  })
})
