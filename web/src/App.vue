<script setup>
import { watch, defineAsyncComponent } from 'vue'
import { user } from './auth.js'
import SiteFooter from './components/icp/SiteFooter.vue'
// 页头 / 底栏 / 数据层只在登录后用到：按需加载，登录页首屏不带这些代码
const AppHeader = defineAsyncComponent(() => import('./components/AppHeader.vue'))
const LicenseBanner = defineAsyncComponent(() => import('./components/LicenseBanner.vue'))
const MobileTabbar = defineAsyncComponent(() => import('./components/MobileTabbar.vue'))
// 没开通模块的页面（开关开时）换成一句说明（P1-12）。不改同步引入：它引 store / client，同步引入会把数据层带进登录页首屏（入口包 +7.6 kB），
// 和上面「数据层登录后才加载」的做法相反；登录后它和页头同一批加载
const ProductGate = defineAsyncComponent(() => import('./components/ProductGate.vue'))
// 复制编码等提示（CopyCode 用 toast）：登录后才加载
// 右下角 AI 问答（P2-13a）：/api/stations 返回 ai_chat === true 时才出按钮，否则什么都不渲染
const AiChat = defineAsyncComponent(() => import('./components/ai/AiChat.vue'))
const Toaster = defineAsyncComponent(() => import('@/components/ui/sonner').then((m) => m.Toaster))
// 只在登录后轮询；退出 / 会话失效时停掉并清空数据
let store = null
watch(user, async (u) => {
  if (!u && !store) return
  store ||= await import('./store.js')
  user.value ? store.startPolling() : store.stopPolling()
}, { immediate: true })
</script>

<template>
  <router-view v-if="$route.meta.public" />
  <router-view v-else-if="user && $route.meta.fullscreen" />
  <div v-else-if="user" class="app">
    <AppHeader />
    <LicenseBanner />
    <ProductGate><router-view /></ProductGate>
    <SiteFooter />
    <MobileTabbar />
    <AiChat />
  </div>
  <Toaster v-if="user" position="top-center" :duration="2500" rich-colors />
</template>
