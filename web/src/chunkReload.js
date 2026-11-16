// 发版后旧标签页切不了菜单的根因：每次部署整包替换 dist，旧版本的路由分包（assets/Xxx-<hash>.js）随即 404；
// 已开着的页面点一个还没加载过的菜单 → 动态 import 失败 → vue-router 中止这次跳转且不报给用户，看上去就是「菜单点不动，刷新才好」。
// 处理：路由分包加载失败时整页跳到目标地址（拿到新版 index / admin.html 和新分包）；10 s 内只做一次，防止网络真断时无限刷新。
const CHUNK_RE = /Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed|Unable to preload CSS|Loading (CSS )?chunk .+ failed/i
const KEY = 'newco.chunkReloadAt'
const PKEY = 'newco.preloadReloadFor'   // 上次因哪个分包失败原地刷新过

export const isChunkError = (e) => !!e && CHUNK_RE.test(String(e.message || e))

// 10 s 防循环：返回 true 表示这次可以重载（并已记下时间戳）。saved=false 说明记不下（隐私模式 / 禁用存储）。
function claim(s, now, windowMs) {
  let last = 0, saved = false
  try { last = Number(s?.getItem(KEY)) || 0 } catch { /* 隐私模式 */ }
  if (now() - last < windowMs) return { ok: false }
  const t = String(now())   // 取一次：跨毫秒时两次 now() 不等会误判「记不下」（fable）
  try { s?.setItem(KEY, t); saved = s?.getItem(KEY) === t } catch { /* 隐私模式 */ }
  return { ok: true, saved }
}

export function installChunkReload(router, { storage, location = globalThis.location, now = Date.now, windowMs = 10000, target = globalThis, defer = (f) => setTimeout(f, 0) } = {}) {
  const store = () => { try { return storage || globalThis.sessionStorage } catch { return null } }   // 禁用存储时读 sessionStorage 本身会抛
  router.onError((err, to, from) => {
    if (!isChunkError(err)) return
    const c = claim(store(), now, windowMs)
    if (!c.ok) return
    // 记不下时间戳就防不了循环：只在点菜单（已有当前页）时重载；首屏加载失败不重载，免得无限刷新（codex）
    if (!c.saved && !from?.name) return
    const href = to ? router.resolve(to.fullPath).href : location.href
    // hash 路由（/admin.html#/x）只改 # 后面不会重新加载文档 → 先改地址再强制 reload（fable）
    const doc = (h) => { const u = new URL(h, location.href); return u.origin + u.pathname + u.search }
    const sameDoc = doc(href) === doc(location.href)
    location.assign(href)
    if (sameDoc) location.reload()
  })
  // 页面内懒加载（概览页 echarts 等，不经过路由）：旧标签页上分包 404 时 Vite 派发 vite:preloadError。
  // 只认分包加载失败（模块执行时的普通异常也会派发到这里，交给调用方，codex）。
  // 推迟一拍再处理：若这次失败其实是路由分包，router.onError 先认领（跳到目标页），这里看到时间戳就不再原地刷新。
  // 不 preventDefault：取消会吞掉异常、import 兑现成 undefined；保留传播，路由和调用方的 catch 照常走。
  // 防循环：同一个分包失败只原地刷新一次（刷新后若还是同一个带 hash 的地址失败，说明不是发版问题，别再刷，codex）；
  // 再叠加 10 s 窗口；记不下时间戳时不刷新。
  target?.addEventListener?.('vite:preloadError', (ev) => {
    const err = ev?.payload
    if (!isChunkError(err)) return
    const msg = String(err.message || err)
    defer(() => {
      const s = store()
      try { if (s?.getItem(PKEY) === msg) return } catch { return }
      const c = claim(s, now, windowMs)
      if (!c.ok || !c.saved) return
      try { s.setItem(PKEY, msg) } catch { return }
      location.reload()
    })
  })
}
