<script setup>
import { ref, computed } from 'vue'
import { useRoute } from 'vue-router'
import { overview } from '../store.js'
// 手机底栏：常用 4 个（总览 / 监控 / 历史 / 告警）+ 「更多」（诊断报告、节能对比（规划））；文案与 nav.js 一致
const MAIN = [
  { to: '/', label: '总览' }, { to: '/realtime', label: '监控' }, { to: '/history', label: '历史' }, { to: '/alarms', label: '告警', badge: true },
]
import { NAV } from '../nav.js'
const MORE = NAV.filter((n) => n.path === '/report' || n.path === '/savings').map((n) => ({ to: n.path, label: n.title + (n.planned ? '（规划）' : '') }))
const route = useRoute()
const more = ref(false)
const unacked = computed(() => overview.value?.kpis?.alarms?.active || 0)   // 只计进行中（Fable 视觉审 3）
const TAB = 'min-h-11 text-[13px] text-muted-foreground [&.on]:font-semibold [&.on]:text-foreground [&.on]:after:absolute [&.on]:after:inset-x-[30%] [&.on]:after:top-0 [&.on]:after:h-0.5 [&.on]:after:rounded-full [&.on]:after:bg-primary'
const moreOn = computed(() => MORE.some((m) => m.to === route.path))
</script>

<template>
  <!-- 显隐 / 定位仍走 base.css 的 .tabbar（≤ 600 px 固定贴底）；外观用 --ui-* -->
  <nav class="tabbar ui-scope border-t bg-background/95 backdrop-blur" aria-label="底部导航">
    <router-link v-for="t in MAIN" :key="t.to" :to="t.to" active-class="" exact-active-class="on" :class="TAB" @click="more = false">
      {{ t.label }}<span v-if="t.badge && unacked" class="ml-1 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] font-semibold leading-none text-white tabular-nums" :aria-label="`${unacked} 条进行中`">{{ unacked }}</span>
    </router-link>
    <a href="#" :class="[TAB, { on: moreOn }]" @click.prevent="more = !more" :aria-expanded="more">更多</a>
    <div v-if="more" class="absolute bottom-[calc(100%+6px)] right-2 flex min-w-40 flex-col rounded-lg border bg-popover p-1 text-popover-foreground shadow-md">
      <router-link v-for="m in MORE" :key="m.to" :to="m.to" class="flex min-h-10 items-center rounded-md px-3 text-sm hover:bg-accent [&.router-link-active]:font-semibold" @click="more = false">{{ m.label }}</router-link>
    </div>
  </nav>
</template>
