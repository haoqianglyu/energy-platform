<script setup>
import { ref, computed } from 'vue'
import { useRoute } from 'vue-router'
import { overview } from '../store.js'
// 手机底栏：常用 4 个 + 「更多」
const MAIN = [
  { to: '/', label: '总览' }, { to: '/realtime', label: '监控' }, { to: '/alarms', label: '告警', badge: true }, { to: '/report', label: '报告' },
]
const MORE = [{ to: '/history', label: '历史曲线' }, { to: '/savings', label: '节能对比' }]
const route = useRoute()
const more = ref(false)
const unacked = computed(() => overview.value?.kpis?.alarms?.unacked || 0)
const moreOn = computed(() => MORE.some((m) => m.to === route.path))
</script>

<template>
  <nav class="tabbar" aria-label="底部导航">
    <router-link v-for="t in MAIN" :key="t.to" :to="t.to" active-class="" exact-active-class="on" @click="more = false">
      {{ t.label }}<span v-if="t.badge && unacked" class="badge num" :aria-label="`${unacked} 条未确认`">{{ unacked }}</span>
    </router-link>
    <a href="#" :class="{ on: moreOn }" @click.prevent="more = !more" :aria-expanded="more">更多</a>
    <div v-if="more" class="more-sheet">
      <router-link v-for="m in MORE" :key="m.to" :to="m.to" @click="more = false">{{ m.label }}</router-link>
    </div>
  </nav>
</template>
