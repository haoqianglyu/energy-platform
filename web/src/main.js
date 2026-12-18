// 必须最先引入：声明 CSS 层顺序（legacy < theme < base < components < utilities），见 styles/tailwind.css
import './styles/tailwind.css'
import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'

// 旧的 #/xxx 链接（书签、展厅大屏）自动转成 /xxx（11/13 改为 history 路由，Shuai 建议）
if (location.hash.startsWith('#/')) history.replaceState(null, '', location.hash.slice(1))
import App from './App.vue'
import Login from './views/Login.vue'
import { ensureUser, setUnauthorizedHandler } from './auth.js'
import { NAV, canSee } from './nav.js'
import './theme.js'
import './styles/base.css'
import './styles/chart-tokens.css'
import './styles/themes.css'
import './styles/monitor.css'
import { syncTitle, boardTitle } from './brand.js'
import { installChunkReload } from './chunkReload.js'

// 路由级拆分：登录页随入口包（首屏只要它）；登录后的页面按需加载（echarts / 孪生 / three 都在这些 chunk 里）
const Overview = () => import('./views/Overview.vue')
const Placeholder = () => import('./views/Placeholder.vue')
const Display = () => import('./views/Display.vue')
const ModelLibrary = () => import('./views/ModelLibrary.vue')
// 能源全景：看板项目下的「全景」页（有 3D 厂区的项目才有菜单）+ 全屏演示 /pano/show（隐藏看板菜单）；three 只在这两页按需加载
const Pano = () => import('./views/Pano.vue')
const Realtime = () => import('./views/Realtime.vue')
const History = () => import('./views/History.vue')
const Alarms = () => import('./views/Alarms.vue')
const Planned = () => import('./views/Planned.vue')
const Report = () => import('./views/Report.vue')
const Energy = () => import('./views/Energy.vue')
// /dev/ui：shadcn-vue 组件陈列（隐藏路由，菜单无入口；开发环境任何人、线上仅平台管理员）
const UiShowcase = () => import('./views/dev/UiShowcase.vue')
const VIEWS = { overview: Overview, library: ModelLibrary, realtime: Realtime, history: History, alarms: Alarms, report: Report, savings: Planned, energy_analysis: Energy, pano: Pano }

// hash 路由：静态文件服务器（Caddy file_server）不需要配 SPA 回退
const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: Login, meta: { title: '登录', public: true } },
    ...NAV.map((n) => ({ path: n.path, name: n.name, component: VIEWS[n.name] || Placeholder, meta: { title: n.title, nav: n } })),
    // 展示模式：全屏孪生；/display?station=1 可直接打开（旧 #/display 也会自动跳转）（展厅大屏开机自动打开）
    { path: '/display', name: 'display', component: Display, meta: { title: '展示模式', fullscreen: true } },
    { path: '/pano/show', name: 'pano-show', component: Pano, meta: { title: '能源全景', fullscreen: true } },
    { path: '/dev/ui', name: 'dev-ui', component: UiShowcase, meta: { title: 'UI 组件', devOnly: true } },
    { path: '/:p(.*)*', redirect: '/' },
  ],
})
// 未登录访问任何页面 → 登录页（?redirect= 记住原页面，登录后回去）
router.beforeEach(async (to) => {
  const u = await ensureUser()
  if (to.name === 'login' && u) return '/'
  if (to.meta.public) return true
  if (!u) return { name: 'login', query: to.fullPath === '/' ? {} : { redirect: to.fullPath } }
  if (to.meta.devOnly && !import.meta.env.DEV && !u.roles?.includes('platform_admin')) return '/'
  if (to.meta.nav && !canSee(to.meta.nav, u)) return '/'   // 角色不够（如模型库只给平台管理员）：回总览
  return true
})
// 接口返回 401（会话过期 / 被登出）→ 登录页，回来后仍到当前页
setUnauthorizedHandler(() => {
  const cur = router.currentRoute.value
  if (cur.name === 'login') return
  router.replace({ name: 'login', query: { ...(cur.fullPath === '/' ? {} : { redirect: cur.fullPath }), expired: '1' } }) // expired → 登录页提示「登录已过期」
})
syncTitle(router, boardTitle)   // 页面标题跟着牌子走（P1-18）；登录页始终是平台缺省（退出时 brand 已复位）

// 菜单切换慢（无锡→香港，首次点开才下载该页代码）：
// 1) 登录进来后空闲时把常用页面的代码预先下载好，点菜单就不用再等网络；
// 2) 切页期间页面顶部显示一条细进度条，点了立刻有反馈。
let prefetched = false
const prefetch = () => {
  if (prefetched) return
  prefetched = true
  const idle = window.requestIdleCallback || ((f) => setTimeout(f, 800))
  idle(() => { [Overview, Realtime, History, Alarms, Report].forEach((f, i) => setTimeout(() => f().catch(() => {}), i * 300)) })
  setTimeout(() => idle(() => { Display().catch(() => {}) }), 4000)
}
const bar = document.createElement('div')
bar.className = 'nav-progress'
document.body.appendChild(bar)
router.beforeEach((to, from) => { if (from.name) bar.classList.add('on') })
router.afterEach((to) => { bar.classList.remove('on'); if (to.name && to.name !== 'login') prefetch() })
router.onError(() => bar.classList.remove('on'))
installChunkReload(router)   // 发版后旧标签页：旧分包 404 时整页跳到目标页，而不是停在原页
const st = document.createElement('style')
st.textContent = '.nav-progress{position:fixed;top:0;left:0;height:2px;width:0;z-index:9999;background:var(--accent,#2f80ed);opacity:0;transition:width 0s,opacity .2s}.nav-progress.on{width:85%;opacity:1;transition:width 2.5s cubic-bezier(.1,.6,.2,1),opacity .1s}'
document.head.appendChild(st)

createApp(App).use(router).mount('#app')
