<script setup>
// 开发构建专用的分页条演示页（列表分页 P1）：页码 / 游标 / 嵌入表三种，接模拟数据公共函数。生产构建不注册这个路由。
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Input } from '@/components/ui/input'
import ListPager from '@/components/list/ListPager.vue'
import { useServerList } from '@/lib/useServerList.js'
import { mockList, withDaySeparators } from '@/lib/listing.js'
import { setThemePref } from '../../theme.js'

const route = useRoute(), router = useRouter()
const NAMES = ['苏州一号空压站', '无锡冷站', '昆山空压站', '常州冷站', '南通空压站']
const devices = Array.from({ length: 196 }, (_, i) => ({ id: i + 1, name: `${NAMES[i % 5]} · 设备 ${String(i + 1).padStart(3, '0')}`, status: ['online', 'offline'][i % 7 === 0 ? 1 : 0] }))
const base = Date.parse('2026-11-16T22:00:00+08:00')
const logs = Array.from({ length: 640 }, (_, i) => ({ id: i + 1, at: new Date(base - (640 - i) * 37 * 60e3).toISOString(), title: ['排气压力偏高', '露点超限', '电流不平衡', '通讯中断'][i % 4] }))
const delay = (v) => new Promise((r) => setTimeout(() => r(v), 120))
const pageList = useServerList({
  fetch: (p) => delay(mockList(devices, p, { sorts: { id: [['id', false]] }, defaultSort: 'id', search: ['name'], filters: { status: 'status' }, facets: ['status'] })),
  filters: { q: '' }, debounce: { q: 300 }, url: true, router, route,
})
const curCfg = { mode: 'cursor', sorts: { '-at': [['at', true], ['id', true]], at: [['at', false], ['id', false]] }, defaultSort: '-at', timeField: 'at' }
const TS = { desc: '-at', asc: 'at' }
const curList = useServerList({ fetch: (p) => delay(mockList(logs, p, curCfg)), mode: 'cursor', sort: '-at', timeSort: TS })   // 操作日志类：跳转后正序
const alarmList = useServerList({ fetch: (p) => delay(mockList(logs, p, curCfg)), mode: 'cursor', sort: '-at', timeSort: TS, anchorDir: 'desc' })   // 告警：跳转后倒序
const curRows = computed(() => withDaySeparators(curList.items, 'at'))
const alarmRows = computed(() => withDaySeparators(alarmList.items, 'at'))
const embList = useServerList({ fetch: (p) => delay(mockList(devices.slice(0, 64), p, { sorts: { id: [['id', false]] }, defaultSort: 'id' })), pageSize: 10 })
const fmt = (s) => new Date(s).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const theme = ref(document.documentElement.dataset.theme || 'light')
const pick = (t) => { theme.value = t; setThemePref(t) }
const themes = computed(() => [['light', '浅色'], ['warm', '暖色'], ['dark', '深色']])
</script>

<template>
  <div class="ui-scope min-h-screen bg-background p-4 sm:p-8 text-foreground">
    <div class="mx-auto flex max-w-5xl flex-col gap-8">
      <header class="flex flex-wrap items-center justify-between gap-3">
        <h1 class="text-lg font-semibold">分页条演示（开发构建）</h1>
        <div class="flex gap-1 text-sm"><button v-for="[k, n] in themes" :key="k" class="rounded-md border border-border px-2 py-1" :class="theme === k && 'bg-secondary'" :data-testid="`theme-${k}`" @click="pick(k)">{{ n }}</button></div>
      </header>
      <section class="flex flex-col gap-3 rounded-xl border border-border bg-card p-4">
        <div class="flex items-center justify-between gap-3"><h2 class="font-medium">页码分页 · 设备（196 条）</h2><Input v-model="pageList.filters.q" placeholder="搜索名称" class="h-8 w-44" data-testid="demo-q" /></div>
        <ul class="divide-y divide-border text-sm" :class="pageList.loading && 'opacity-60'"><li v-for="r in pageList.items" :key="r.id" class="py-1.5">{{ r.name }}</li></ul>
        <ListPager :list="pageList" />
      </section>
      <section class="flex flex-col gap-3 rounded-xl border border-border bg-card p-4">
        <h2 class="font-medium">游标分页 · 操作日志（640 条，约 16 天；跳到日期后最早在前）</h2>
        <ul class="divide-y divide-border text-sm" :class="curList.loading && 'opacity-60'">
          <template v-for="x in curRows" :key="x.day ?? x.row.id">
            <li v-if="x.day" class="bg-muted/50 px-1 py-1 text-xs text-muted-foreground tabular-nums" data-testid="day-sep">{{ x.day }}</li>
            <li v-else class="flex justify-between py-1.5"><span>{{ x.row.title }} #{{ x.row.id }}</span><span class="tabular-nums text-muted-foreground">{{ fmt(x.row.at) }}</span></li>
          </template>
        </ul>
        <ListPager :list="curList" />
      </section>
      <section class="flex flex-col gap-3 rounded-xl border border-border bg-card p-4">
        <h2 class="font-medium">游标分页 · 告警（跳到日期后仍最晚在前）</h2>
        <ul class="divide-y divide-border text-sm" :class="alarmList.loading && 'opacity-60'">
          <template v-for="x in alarmRows" :key="x.day ?? x.row.id">
            <li v-if="x.day" class="bg-muted/50 px-1 py-1 text-xs text-muted-foreground tabular-nums">{{ x.day }}</li>
            <li v-else class="flex justify-between py-1.5"><span>{{ x.row.title }} #{{ x.row.id }}</span><span class="tabular-nums text-muted-foreground">{{ fmt(x.row.at) }}</span></li>
          </template>
        </ul>
        <ListPager :list="alarmList" />
      </section>
      <section class="flex max-w-md flex-col gap-3 rounded-xl border border-border bg-card p-4">
        <h2 class="font-medium">嵌入表（详情页，每页 10）</h2>
        <ul class="divide-y divide-border text-sm"><li v-for="r in embList.items" :key="r.id" class="py-1.5">{{ r.name }}</li></ul>
        <ListPager :list="embList" embedded />
      </section>
    </div>
  </div>
</template>
