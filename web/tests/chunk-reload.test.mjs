// 发版后旧标签页切菜单：路由分包 404 → 整页跳到目标地址，而不是静默停在原页（tests for src/chunkReload.js）
import test from 'node:test'
import assert from 'node:assert/strict'
import { isChunkError, installChunkReload } from '../src/chunkReload.js'

function setup(t0 = 100000) {
  let handler = null, clock = t0
  const router = { onError: (f) => { handler = f }, resolve: (p) => ({ href: p }) }
  const data = new Map(), storage = { getItem: (k) => data.get(k) ?? null, setItem: (k, v) => data.set(k, v) }
  const went = [], location = { href: 'https://a.test/agents', assign: (u) => went.push(u), reload: () => went.push('RELOAD') }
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
  assert.deepEqual(s.went, ['/devices'])
})

test('10 秒内只重载一次，防止断网时无限刷新；过后可以再来', () => {
  const s = setup(), e = new TypeError('Importing a module script failed.')
  s.fire(e); s.tick(3000); s.fire(e)
  assert.equal(s.went.length, 1)
  s.tick(11000); s.fire(e)
  assert.equal(s.went.length, 2)
})

test('存储不可用：点菜单照样跳，首屏失败不跳', () => {
  let handler
  const went = []
  const bad = { getItem: () => { throw new Error('SecurityError') }, setItem: () => { throw new Error('SecurityError') } }
  installChunkReload({ onError: (f) => { handler = f }, resolve: (p) => ({ href: p }) }, { storage: bad, location: { href: 'https://a.test/agents', assign: (u) => went.push(u), reload: () => went.push('RELOAD') } })
  const e = new TypeError('Failed to fetch dynamically imported module: x')
  handler(e, { fullPath: '/logs' }, { name: undefined })   // 首屏：记不下时间戳 → 不重载，防无限刷新
  assert.deepEqual(went, [])
  handler(e, { fullPath: '/logs' }, { name: 'agents' })    // 点菜单：照样跳
  assert.deepEqual(went, ['/logs'])
})

test('hash 路由（/admin.html#/x）：只改 # 不会重载 → 改地址后强制 reload', () => {
  let handler
  const went = [], data = new Map()
  installChunkReload({ onError: (f) => { handler = f }, resolve: (p) => ({ href: '/admin.html#' + p }) },
    { storage: { getItem: (k) => data.get(k) ?? null, setItem: (k, v) => data.set(k, v) }, location: { href: 'http://localhost:5173/admin.html#/agents', assign: (u) => went.push(u), reload: () => went.push('RELOAD') } })
  handler(new TypeError('Failed to fetch dynamically imported module: x'), { fullPath: '/devices' })
  assert.deepEqual(went, ['/admin.html#/devices', 'RELOAD'])
})

const EV = { payload: new TypeError('Failed to fetch dynamically imported module: https://a.test/assets/echarts-abc.js') }

test('页面内懒加载（vite:preloadError）：原地整页刷新，10 s 内只一次；路由已认领时不再刷新', () => {
  const data = new Map(), went = [], ls = {}
  let clock = 50000, handler
  const target = { addEventListener: (n, f) => { ls[n] = f } }
  installChunkReload({ onError: (f) => { handler = f }, resolve: (p) => ({ href: p }) },
    { target, defer: (f) => f(), now: () => clock, storage: { getItem: (k) => data.get(k) ?? null, setItem: (k, v) => data.set(k, v) },
      location: { href: 'https://a.test/', assign: (u) => went.push(u), reload: () => went.push('RELOAD') } })
  ls['vite:preloadError'](EV)
  assert.deepEqual(went, ['RELOAD'])
  clock += 3000; ls['vite:preloadError'](EV)
  assert.deepEqual(went, ['RELOAD'])
  clock += 20000
  handler(new TypeError('Failed to fetch dynamically imported module: x'), { fullPath: '/logs' }, { name: 'home' })
  ls['vite:preloadError'](EV)   // 同一次失败的路由分包：路由先认领，这里不再原地刷新
  assert.deepEqual(went, ['RELOAD', '/logs'])
})

test('vite:preloadError：存储不可用时不刷新（防无限刷新）', () => {
  const went = [], ls = {}
  const bad = { getItem: () => { throw new Error('x') }, setItem: () => { throw new Error('x') } }
  installChunkReload({ onError: () => {} }, { target: { addEventListener: (n, f) => { ls[n] = f } }, defer: (f) => f(), storage: bad, location: { href: 'https://a.test/', reload: () => went.push('RELOAD') } })
  ls['vite:preloadError'](EV)
  assert.deepEqual(went, [])
})

test('vite:preloadError：真实时序（事件先派发 → router.onError → 定时器），非分包错误不管，同一分包失败只刷一次', () => {
  const data = new Map(), went = [], ls = {}, q = []
  let clock = 1e6, handler
  installChunkReload({ onError: (f) => { handler = f }, resolve: (p) => ({ href: p }) },
    { target: { addEventListener: (n, f) => { ls[n] = f } }, defer: (f) => q.push(f), now: () => clock,
      storage: { getItem: (k) => data.get(k) ?? null, setItem: (k, v) => data.set(k, v) },
      location: { href: 'https://a.test/', assign: (u) => went.push(u), reload: () => went.push('RELOAD') } })
  const flush = () => { while (q.length) q.shift()() }
  ls['vite:preloadError']({ payload: new ReferenceError('x is not defined') }); flush()
  assert.deepEqual(went, [])                                   // 模块执行异常：不刷新
  ls['vite:preloadError'](EV); handler(EV.payload, { fullPath: '/logs' }, { name: 'home' }); flush()
  assert.deepEqual(went, ['/logs'])                            // 路由分包：路由先认领，只跳一次
  clock += 20000; data.delete('newco.chunkReloadAt')
  ls['vite:preloadError'](EV); flush()
  assert.deepEqual(went, ['/logs', 'RELOAD'])                  // 页面内懒加载：原地刷新
  clock += 60000; ls['vite:preloadError'](EV); flush()
  assert.deepEqual(went, ['/logs', 'RELOAD'])                  // 刷新后同一分包还失败：不再刷（防慢失败无限刷新）
})
