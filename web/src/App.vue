<script setup>
import { watch } from 'vue'
import AppHeader from './components/AppHeader.vue'
import MobileTabbar from './components/MobileTabbar.vue'
import { startPolling, stopPolling } from './store.js'
import { user } from './auth.js'
// 只在登录后轮询；退出 / 会话失效时停掉并清空数据
watch(user, (u) => (u ? startPolling() : stopPolling()), { immediate: true })
</script>

<template>
  <router-view v-if="$route.meta.public" />
  <router-view v-else-if="user && $route.meta.fullscreen" />
  <div v-else-if="user" class="app">
    <AppHeader />
    <router-view />
    <MobileTabbar />
  </div>
</template>
