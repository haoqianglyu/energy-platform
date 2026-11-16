// 发版后旧标签页切菜单：路由分包 404 → 整页跳到目标地址，而不是静默停在原页（tests for src/chunkReload.js）
import test from 'node:test'
import assert from 'node:assert/strict'
import { isChunkError, installChunkReload } from '../src/chunkReload.js'

function setup(t0 = 100000) {
  let handler = null, clock = t0
  const router = { onError: (f) => { handler = f }, resolve: (p) => ({ href: '/admin.html#' + p }) }
  const data = new Map(), storage = { getItem: (k) => data.get(k) ?? null, setItem: (k, v) => data.set(k, v) }
  const went = [], location = { href: '/admin.html#/agents', assign: (u) => went.push(u) }
  installChunkReload(router, { storage, location, now: () => clock })
  return { fire: (e, to = { fullPath: '/devices' }) => handler(e, to, null), went, tick: (ms) => { clock += ms } }
}

test('识别各浏览器的分包加载失败', () => {
  for (const m of ['Failed to fetch dynamically imported module: https://x/assets/Devices-abc.js', 'error loading dynamically imported module', 'Importing a module script failed.', 'Unable to preload CSS for /assets/a.css'])
    assert.equal(isChunkError(new TypeError(m)), true, m)
  assert.equal(isChunkError(new Error('Navigation cancelled')), false)
  assert.equal(isChunkError(null), false)
})

test('分包失败 → 整页跳到目标页；普通错误不管', () => {
  const s = setup()
  s.fire(new Error('boom'))
  assert.deepEqual(s.went, [])
  s.fire(new TypeError('Failed to fetch dynamically imported module: /assets/Devices-x.js'))
  assert.deepEqual(s.went, ['/admin.html#/devices'])
})

test('10 秒内只重载一次，防止断网时无限刷新；过后可以再来', () => {
  const s = setup(), e = new TypeError('Importing a module script failed.')
  s.fire(e); s.tick(3000); s.fire(e)
  assert.equal(s.went.length, 1)
  s.tick(11000); s.fire(e)
  assert.equal(s.went.length, 2)
})

test('存储不可用也照样跳转', () => {
  let handler
  const went = []
  const bad = { getItem: () => { throw new Error('SecurityError') }, setItem: () => { throw new Error('SecurityError') } }
  installChunkReload({ onError: (f) => { handler = f }, resolve: (p) => ({ href: p }) }, { storage: bad, location: { assign: (u) => went.push(u) } })
  handler(new TypeError('Failed to fetch dynamically imported module: x'), { fullPath: '/logs' })
  assert.deepEqual(went, ['/logs'])
})
