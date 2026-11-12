import { createApp } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import App from './App.vue'
import Login from './views/Login.vue'
import { ensureUser, setUnauthorizedHandler } from './auth.js'
import { NAV, canSee } from './nav.js'
import './theme.js'
import './styles/base.css'
import './styles/themes.css'
import './styles/monitor.css'

// 路由级拆分：登录页随入口包（首屏只要它）；登录后的页面按需加载（echarts / 孪生 / three 都在这些 chunk 里）
const Overview = () => import('./views/Overview.vue')
const Placeholder = () => import('./views/Placeholder.vue')
const Display = () => import('./views/Display.vue')
const ModelLibrary = () => import('./views/ModelLibrary.vue')
const Realtime = () => import('./views/Realtime.vue')
const History = () => import('./views/History.vue')
const Alarms = () => import('./views/Alarms.vue')
const Planned = () => import('./views/Planned.vue')
const VIEWS = { overview: Overview, library: ModelLibrary, realtime: Realtime, history: History, alarms: Alarms, report: Planned, savings: Planned }

// hash 路由：静态文件服务器（Caddy file_server）不需要配 SPA 回退
const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/login', name: 'login', component: Login, meta: { title: '登录', public: true } },
    ...NAV.map((n) => ({ path: n.path, name: n.name, component: VIEWS[n.name] || Placeholder, meta: { title: n.title, nav: n } })),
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
  if (to.meta.nav && !canSee(to.meta.nav, u)) return '/'   // 角色不够（如模型库只给平台管理员）：回总览
  return true
})
// 接口返回 401（会话过期 / 被登出）→ 登录页，回来后仍到当前页
setUnauthorizedHandler(() => {
  const cur = router.currentRoute.value
  if (cur.name === 'login') return
  router.replace({ name: 'login', query: cur.fullPath === '/' ? {} : { redirect: cur.fullPath } })
})
router.afterEach((to) => { document.title = `${to.meta.title || ''} · AI 能效管理平台` })

createApp(App).use(router).mount('#app')
