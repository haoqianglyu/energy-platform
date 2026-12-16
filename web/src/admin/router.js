import { createRouter, createWebHistory } from 'vue-router'
import { ensureUser, logout, setUnauthorizedHandler } from '../auth.js'
import { hadSession, shouldDropOnClose, clearMark } from './session.js'
import { NAV, can, canSee, homePath } from './nav.js'
import { ensureMe, clearMe } from './me.js'
import { api } from './api.js'
import { loadBrand, resetBrand, primeBrand, syncTitle, adminTitle } from '../brand.js'
import AdminLayout from './layouts/AdminLayout.vue'
import { installChunkReload } from '../chunkReload.js'
import Login from './views/Login.vue'

// 业务页按路由拆包（登录页和骨架静态引入，首屏不用等）
const Forbidden = () => import('./views/Forbidden.vue')
const Account = () => import('./views/Account.vue')
const Agents = () => import('./views/Agents.vue')
const AgentDetail = () => import('./views/AgentDetail.vue')
const Users = () => import('./views/Users.vue')
const Projects = () => import('./views/Projects.vue')
const Devices = () => import('./views/Devices.vue')
const Gateways = () => import('./views/Gateways.vue')
const ProjectDetail = () => import('./views/ProjectDetail.vue')
const Applications = () => import('./views/Applications.vue')
const Models = () => import('./views/Models.vue')
const ModelDetail = () => import('./views/ModelDetail.vue')
const ModelReviews = () => import('./views/ModelReviews.vue')   // 型号审核（P2-10b）
const ModelReview = () => import('./views/ModelReview.vue')
const ProfileImport = () => import('./views/ProfileImport.vue')   // 点表 AI 导入任务页（P2-30b）
const AssetDetail = () => import('./views/AssetDetail.vue')
const Logs = () => import('./views/Logs.vue')
const Settings = () => import('./views/Settings.vue')
const Alarms = () => import('./views/Alarms.vue')
const AlarmDetail = () => import('./views/AlarmDetail.vue')
const Maintenance = () => import('./views/Maintenance.vue')
const Overview = () => import('./views/Overview.vue')   // ECharts 只在这一页按需加载
const BrandPage = () => import('./views/BrandPage.vue')
const Rollout = () => import('./views/Rollout.vue')
const Ota = () => import('./views/Ota.vue')   // 网关远程升级
const TwinEditor = () => import('./views/TwinEditorGate.vue')   // 孪生图编辑器：门口先看宽度和权限，编辑器本体再按需分包（编辑器设计 §5）

const PAGES = { overview: Overview, agents: Agents, users: Users, projects: Projects, devices: Devices, gateways: Gateways, models: Models, 'model-reviews': ModelReviews, logs: Logs, settings: Settings, alarms: Alarms, maintenance: Maintenance, brand: BrandPage, 'gateway-ota': Ota }

// 线上：管理子域根路径（Caddy 回退到 /admin.html）→ history 路由；
// 本地 / 预览：从 /admin.html 打开（dev server 的回退是看板的 index.html）→ hash 路由
const viaFile = location.pathname.startsWith('/admin.html')
export const router = createRouter({
  history: createWebHistory(viaFile ? '/admin.html#' : '/'),   // '/admin.html#' = hash 模式（等价 createWebHashHistory）
  routes: [
    { path: '/login', name: 'login', component: Login, meta: { title: '登录', public: true } },
    { path: '/forbidden', name: 'forbidden', component: Forbidden, meta: { title: '没有有效授权', bare: true } },
    // 孪生图编辑器：整页（没有侧栏），只读角色进来看到「没有编辑权限」
    { path: '/projects/:id(\\d+)/twin', name: 'twin-editor', component: TwinEditor, meta: { title: '编辑孪生图', cap: 'twin_layout' } },
    { path: '/', component: AdminLayout, children: [
      { path: '', name: 'home', redirect: () => '/forbidden' },   // 守卫里改写成落地页
      ...NAV.map((n) => ({ path: n.path.slice(1), name: n.name, component: PAGES[n.name], meta: { title: n.title, nav: n, cap: n.cap } })),
      { path: 'agents/:id(\\d+)', name: 'agent', component: AgentDetail, meta: { title: '服务商详情', cap: 'agents', nav: NAV.find((n) => n.name === 'agents') } },
      // 登记单：平台管理员 = 审核；服务商管理员 = 自己的登记（撤回）。客户侧（scope 不是 platform / agent）送回落地页
      { path: 'projects/applications', name: 'applications', component: Applications, meta: { title: '登记审核', cap: 'projects', app: true, nav: NAV.find((n) => n.name === 'projects') } },
      { path: 'projects/:id(\\d+)', name: 'project', component: ProjectDetail, meta: { title: '项目详情', cap: 'projects', nav: NAV.find((n) => n.name === 'projects') } },
      // 规则搭建页（自动化 A 期 R6b）：从项目详情「自动化」页签进；显隐认 caps.automation（开关关时没有这一项，守卫送回落地页）
      { path: 'projects/:id(\\d+)/automation/rules/:rid(\\d+)', name: 'rule', component: () => import('./views/RuleBuilder.vue'), meta: { title: '规则', cap: 'automation', nav: NAV.find((n) => n.name === 'projects') } },
      { path: 'models/:id(\\d+)', name: 'model', component: ModelDetail, meta: { title: '型号详情', cap: 'models', nav: NAV.find((n) => n.name === 'models') } },
      { path: 'models/:id(\\d+)/imports/:iid(\\d+)', name: 'profile-import', component: ProfileImport, meta: { title: 'AI 导入点表', cap: 'models', nav: NAV.find((n) => n.name === 'models') } },
      { path: 'model-reviews/:id(\\d+)', name: 'model-review', component: ModelReview, meta: { title: '审核型号', cap: 'models', gated: true, nav: NAV.find((n) => n.name === 'model-reviews') } },
      { path: 'gateway-ota/:id(\\d+)', name: 'gateway-rollout', component: Rollout, meta: { title: '升级任务', cap: 'gateways', gated: true, nav: NAV.find((n) => n.name === 'gateway-ota') } },
      // 我的账号：从用户菜单进入，不在侧栏
      // 硬件详情（原设备库的设备详情，P1-10 改名）：不进菜单，从项目设备列表、设备台账点资产编码进；侧栏高亮挂在设备台账上。旧链接 /registry/:id 转过来
      { path: 'hardware/:id(\\d+)', name: 'asset', component: AssetDetail, meta: { title: '硬件详情', cap: 'registry', nav: NAV.find((n) => n.name === 'devices') } },
      { path: 'registry/:id(\\d+)', redirect: (to) => `/hardware/${to.params.id}` },
      // 告警完整详情：从看板跳过来（/go/admin/alarms/<id>）、分享链接用
      { path: 'alarms/:id(\\d+)', name: 'alarm', component: AlarmDetail, meta: { title: '告警详情', cap: 'alarms', nav: NAV.find((n) => n.name === 'alarms') } },
      { path: 'account', name: 'account', component: Account, meta: { title: '我的账号', cap: 'account' } },
    ] },
    // 列表分页 P1 演示页：只在开发构建注册（生产构建整段被摇掉）
    ...(import.meta.env.DEV ? [{ path: '/dev/pager', name: 'dev-pager', component: () => import('./views/DevPager.vue'), meta: { title: '分页条演示', public: true, bare: true } }] : []),
    { path: '/:p(.*)*', redirect: '/' },
  ],
})

// 守卫只认 GET /api/admin/me（me.js）：没登录 → 登录页；一个可见菜单都没有 → /forbidden；
// 访问没有能力（access = none）的页面 → 送回落地页（第一个可见菜单）
router.beforeEach(async (to) => {
  let u = await ensureUser()
  if (u && !u.mock && shouldDropOnClose()) { await logout(); clearMark(); u = null }   // 上次没勾「保持登录」
  const m = await ensureMe(u)
  syncBrand(u)
  if (to.name === 'login') return u ? homePath(m) : true
  if (!u) return { name: 'login', query: { ...(to.fullPath === '/' ? {} : { redirect: to.fullPath }), ...(hadSession() ? { expired: '1' } : {}) } }
  const home = homePath(m)
  if (home === '/forbidden') return to.name === 'forbidden' ? true : { name: 'forbidden' }
  if (to.name === 'home' || to.name === 'forbidden') return home
  if (to.meta.cap && !can(m, to.meta.cap)) return home
  if (to.meta.nav?.only && (to.name === to.meta.nav.name || to.meta.gated) && !canSee(m, to.meta.nav)) return home   // 品牌设置只给服务商范围（平台在服务商详情里改）；型号审核只给平台、看开关
  if (to.meta.app && !['platform', 'agent'].includes(m?.caps?.projects?.scope)) return home
  return true
})
setUnauthorizedHandler(() => {
  clearMe(); syncBrand(null)
  const cur = router.currentRoute.value
  if (cur.name !== 'login') router.replace({ name: 'login', query: { redirect: cur.fullPath, expired: '1' } })
})
// 侧栏、页面标题、许可卡片 / 无授权页的客服行跟着牌子走（P1-18）：登录后按账号取一次 /api/brand（不带 station_id = 看板缺省项目那家），
// 换账号重取（先用这个账号上次的缓存），退出 / 未登录回到平台缺省（登录页不换牌）
let brandFor = null
function syncBrand(u) {
  const who = u?.username || null
  if (who === brandFor) return
  brandFor = who
  if (who) { primeBrand(who); loadBrand(() => api.currentBrand()) } else resetBrand()
}
syncTitle(router, adminTitle)
router.afterEach((to) => { if (to.name && to.name !== 'login' && to.name !== 'forbidden') prefetch() })
// 发版后旧标签页：没加载过的页面分包已 404，跳转会被静默中止（菜单点不动、刷新才好）→ 整页跳到目标页
installChunkReload(router)
// 登录后空闲时把各页分包预先下载：点菜单不用再等网络，发版后已开着的页面也少踩上面那种 404
let prefetched = false
function prefetch() {
  if (prefetched) return
  prefetched = true
  const idle = window.requestIdleCallback || ((f) => setTimeout(f, 800))
  idle(() => { [...Object.values(PAGES), AgentDetail, ProjectDetail, Applications, ModelDetail, AlarmDetail, Account].forEach((f, i) => setTimeout(() => f().catch(() => {}), i * 200)) })
}
