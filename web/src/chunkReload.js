// 发版后旧标签页切不了菜单的根因：每次部署整包替换 dist，旧版本的路由分包（assets/Xxx-<hash>.js）随即 404；
// 已开着的页面点一个还没加载过的菜单 → 动态 import 失败 → vue-router 中止这次跳转且不报给用户，看上去就是「菜单点不动，刷新才好」。
// 处理：路由分包加载失败时整页跳到目标地址（拿到新版 index / admin.html 和新分包）；10 s 内只做一次，防止网络真断时无限刷新。
const CHUNK_RE = /Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed|Unable to preload CSS|Loading (CSS )?chunk .+ failed/i
const KEY = 'newco.chunkReloadAt'

export const isChunkError = (e) => !!e && CHUNK_RE.test(String(e.message || e))

export function installChunkReload(router, { storage, location = globalThis.location, now = Date.now, windowMs = 10000 } = {}) {
  const store = () => { try { return storage || globalThis.sessionStorage } catch { return null } }   // 禁用存储时读 sessionStorage 本身会抛
  router.onError((err, to) => {
    if (!isChunkError(err)) return
    const s = store()
    let last = 0
    try { last = Number(s?.getItem(KEY)) || 0 } catch { /* 隐私模式 */ }
    if (now() - last < windowMs) return
    try { s?.setItem(KEY, String(now())) } catch { /* 隐私模式 */ }
    location.assign(to ? router.resolve(to.fullPath).href : location.href)
  })
}
