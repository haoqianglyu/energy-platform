<script setup>
import { ref, computed } from 'vue'
import { useRoute } from 'vue-router'
import { overview, products, productPages, features } from '../store.js'
import { user } from '../auth.js'
import { tabsFor } from '../nav.js'
// 手机底栏（P1-12 起按当前项目开通的模块排）：nav.js 里带 tab 的前 4 个（两个模块都开 = 总览 / 监控 / 历史 / 告警）+ 「更多」（其余菜单页）；
// 没开设备运维 = 总览 / 历史 / 告警 + 更多（节能对比（规划））。文案与 nav.js 一致；「更多」里没有东西就不出
const tabs = computed(() => tabsFor(user.value, products.value, productPages.value, features.value))
const MAIN = computed(() => tabs.value.main.map((n) => ({ to: n.path, label: n.short, badge: n.name === 'alarms' })))
const MORE = computed(() => tabs.value.more.map((n) => ({ to: n.path, label: n.title + (n.planned ? '（规划）' : '') })))
const route = useRoute()
const more = ref(false)
const unacked = computed(() => overview.value?.kpis?.alarms?.active || 0)   // 只计进行中（Fable 视觉审 3）
const TAB = 'min-h-11 text-[13px] text-muted-foreground [&.on]:font-semibold [&.on]:text-foreground [&.on]:after:absolute [&.on]:after:inset-x-[30%] [&.on]:after:top-0 [&.on]:after:h-0.5 [&.on]:after:rounded-full [&.on]:after:bg-primary'
const moreOn = computed(() => MORE.value.some((m) => m.to === route.path))
</script>

<template>
  <!-- 显隐 / 定位仍走 base.css 的 .tabbar（≤ 600 px 固定贴底）；外观用 --ui-* -->
  <nav class="tabbar ui-scope border-t bg-background/95 backdrop-blur" aria-label="底部导航">
    <router-link v-for="t in MAIN" :key="t.to" :to="t.to" active-class="" exact-active-class="on" :class="TAB" @click="more = false">
      {{ t.label }}<span v-if="t.badge && unacked" class="ml-1 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-xs font-semibold leading-none text-white tabular-nums" :aria-label="`${unacked} 条进行中`">{{ unacked }}</span>
    </router-link>
    <a v-if="MORE.length" href="#" data-testid="tab-more" :class="[TAB, { on: moreOn }]" @click.prevent="more = !more" :aria-expanded="more">更多</a>
    <div v-if="more && MORE.length" class="absolute bottom-[calc(100%+6px)] right-2 flex min-w-40 flex-col rounded-lg border bg-popover p-1 text-popover-foreground shadow-md">
      <router-link v-for="m in MORE" :key="m.to" :to="m.to" class="flex min-h-10 items-center rounded-md px-3 text-sm hover:bg-accent [&.router-link-active]:font-semibold" @click="more = false">{{ m.label }}</router-link>
    </div>
  </nav>
</template>
