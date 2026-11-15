<script setup>
import { watch, defineAsyncComponent } from 'vue'
import { user } from './auth.js'
// 页头 / 底栏 / 数据层只在登录后用到：按需加载，登录页首屏不带这些代码
const AppHeader = defineAsyncComponent(() => import('./components/AppHeader.vue'))
const LicenseBanner = defineAsyncComponent(() => import('./components/LicenseBanner.vue'))
const MobileTabbar = defineAsyncComponent(() => import('./components/MobileTabbar.vue'))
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
    <router-view />
    <MobileTabbar />
  </div>
</template>
