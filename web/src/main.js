import { createApp } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import App from './App.vue'
import Overview from './views/Overview.vue'
import Placeholder from './views/Placeholder.vue'
import { NAV } from './nav.js'
import './theme.js'
import './styles/base.css'
import './styles/themes.css'

// hash 路由：静态文件服务器（Caddy file_server）不需要配 SPA 回退
const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    ...NAV.map((n) => ({ path: n.path, name: n.name, component: n.name === 'overview' ? Overview : Placeholder, meta: { title: n.title } })),
    { path: '/:p(.*)*', redirect: '/' },
  ],
})
router.afterEach((to) => { document.title = `${to.meta.title || ''} · 空压站 AI 节能平台` })

createApp(App).use(router).mount('#app')
