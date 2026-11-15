import { createRouter, createWebHistory } from 'vue-router'
import { ensureUser, setUnauthorizedHandler } from '../auth.js'
import { NAV, canSee, isAdmin, homePath } from './nav.js'
import AdminLayout from './layouts/AdminLayout.vue'
import Login from './views/Login.vue'

// 占位页都很小，先静态引入
// 。以后业务页变大了再按路由拆分。
import Placeholder from './views/Placeholder.vue'
import Forbidden from './views/Forbidden.vue'

// 线上：管理子域根路径（Caddy 回退到 /admin.html）→ history 路由；
// 本地 / 预览：从 /admin.html 打开（dev server 的回退是看板的 index.html）→ hash 路由
const viaFile = location.pathname.startsWith('/admin.html')
export const router = createRouter({
  history: createWebHistory(viaFile ? '/admin.html#' : '/'),   // '/admin.html#' = hash 模式（等价 createWebHashHistory）
  routes: [
    { path: '/login', name: 'login', component: Login, meta: { title: '登录', public: true } },
    { path: '/forbidden', name: 'forbidden', component: Forbidden, meta: { title: '没有管理权限', bare: true } },
    { path: '/', component: AdminLayout, children: [
      { path: '', name: 'home', redirect: () => '/forbidden' },   // 守卫里按角色改写
      ...NAV.map((n) => ({ path: n.path.slice(1), name: n.name, component: Placeholder, meta: { title: n.title, nav: n } })),
    ] },
    { path: '/:p(.*)*', redirect: '/' },
  ],
})

router.beforeEach(async (to) => {
  const u = await ensureUser()
  if (to.name === 'login') return u ? homePath(u) : true
  if (!u) return { name: 'login', query: to.fullPath === '/' ? {} : { redirect: to.fullPath } }
  if (!isAdmin(u)) return to.name === 'forbidden' ? true : { name: 'forbidden' }
  if (to.name === 'home' || to.name === 'forbidden') return homePath(u)
  if (to.meta.nav && !canSee(to.meta.nav, u)) return homePath(u)
  return true
})
setUnauthorizedHandler(() => {
  const cur = router.currentRoute.value
  if (cur.name !== 'login') router.replace({ name: 'login', query: { redirect: cur.fullPath, expired: '1' } })
})
router.afterEach((to) => { document.title = `${to.meta.title ? to.meta.title + ' · ' : ''}刻度云管理平台` })

