<script setup>
import { onMounted } from 'vue'
import AppHeader from './components/AppHeader.vue'
import MobileTabbar from './components/MobileTabbar.vue'
import { startPolling } from './store.js'
onMounted(startPolling)
</script>

<template>
  <div class="app">
    <AppHeader />
    <router-view />
    <MobileTabbar />
  </div>
</template>
