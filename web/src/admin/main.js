// 管理平台入口（admin.html）。与看板共用构建、登录接口和 auth.js，但不引看板的页面 / 样式 / 数据层。
import './admin.css'
import { createApp } from 'vue'
import App from './App.vue'
import { router } from './router.js'
import '../theme.js'

createApp(App).use(router).mount('#app')
