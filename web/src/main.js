import { createApp } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import App from './App.vue'
import Overview from './views/Overview.vue'
import Placeholder from './views/Placeholder.vue'
import Login from './views/Login.vue'
import Display from './views/Display.vue'
import { ensureUser, setUnauthorizedHandler } from './auth.js'
import { NAV } from './nav.js'
import './theme.js'
import './styles/base.css'
import './styles/themes.css'

// hash 路由：静态文件服务器（Caddy file_server）不需要配 SPA 回退
const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/login', name: 'login', component: Login, meta: { title: '登录', public: true } },
    ...NAV.map((n) => ({ path: n.path, name: n.name, component: n.name === 'overview' ? Overview : Placeholder, meta: { title: n.title } })),
    // 展示模式：全屏孪生；#/display?station=1 可直接打开（展厅大屏开机自动打开）
    { path: '/display', name: 'display', component: Display, meta: { title: '展示模式', fullscreen: true } },
    { path: '/:p(.*)*', redirect: '/' },
  ],
})
// 未登录访问任何页面 → 登录页（?redirect= 记住原页面，登录后回去）
router.beforeEach(async (to) => {
  const u = await ensureUser()
  if (to.name === 'login' && u) return '/'
  if (to.meta.public) return true
  if (!u) return { name: 'login', query: to.fullPath === '/' ? {} : { redirect: to.fullPath } }
  return true
})
// 接口返回 401（会话过期 / 被登出）→ 登录页，回来后仍到当前页
setUnauthorizedHandler(() => {
  const cur = router.currentRoute.value
  if (cur.name === 'login') return
  router.replace({ name: 'login', query: cur.fullPath === '/' ? {} : { redirect: cur.fullPath } })
})
router.afterEach((to) => { document.title = `${to.meta.title || ''} · 空压站 AI 节能平台` })

createApp(App).use(router).mount('#app')
