<script setup>
// 我的账号：本人信息 + 本人操作记录（GET /api/admin/audit?mine=1，分页）。「修改密码」用共用组件 components/account/ChangePassword.vue（看板用户菜单同一个）。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, watch } from 'vue'
import { ChevronLeft, ChevronRight } from '@lucide/vue'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import ChangePassword from '@/components/account/ChangePassword.vue'
import { me } from '../me.js'
import { roleLabel } from '../nav.js'

const BASE = import.meta.env.VITE_API_BASE || '/api'
const PAGE_SIZE = 20
const ACTIONS = { 'auth.login': '登录', 'auth.logout': '退出登录', 'auth.login_failed': '登录失败', 'auth.password': '修改密码', 'alarm.ack': '确认告警' }
const pwOpen = ref(false)
const page = ref(1), data = ref(null), err = ref('')
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total || 0) / PAGE_SIZE)))
const fmt = (t) => (t ? new Date(t).toLocaleString('zh-CN', { hour12: false }) : '')
const target = (it) => it.detail?.station_name || it.detail?.station || (it.target_type && it.target_id != null ? `${it.target_type} #${it.target_id}` : '—')

async function load() {
  err.value = ''
  try {
    const res = await fetch(`${BASE}/admin/audit?mine=1&page=${page.value}&page_size=${PAGE_SIZE}`, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    data.value = await res.json()
  } catch (e) { err.value = `操作记录加载失败（${e.message}）`; data.value = { items: [], total: 0 } }
}
watch(page, load, { immediate: true })
const watchReload = () => { page.value === 1 ? load() : (page.value = 1) }   // 改密后刷新记录（auth.password）
</script>

<template>
  <div class="flex flex-col gap-6">
    <div>
      <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />我的账号</h1>
      <p class="mt-1 text-sm text-muted-foreground">本人的账号信息与操作记录。</p>
    </div>

    <Card data-testid="account-info">
      <CardHeader class="flex flex-row items-start justify-between gap-4">
        <CardTitle class="text-base">账号信息</CardTitle>
        <Button variant="outline" size="sm" data-testid="pw-open" @click="pwOpen = true">修改密码</Button>
      </CardHeader>
      <CardContent>
        <dl class="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-[7rem_1fr]">
          <dt class="text-muted-foreground">登录名</dt><dd class="font-mono">{{ me?.username }}</dd>
          <dt class="text-muted-foreground">显示名</dt><dd>{{ me?.display_name || '—' }}</dd>
          <dt class="text-muted-foreground">角色</dt><dd>{{ roleLabel(me) }}</dd>
          <dt class="text-muted-foreground">可见范围</dt>
          <dd class="flex flex-col gap-1.5">
            <div v-for="(s, i) in me?.scopes || []" :key="i" class="flex flex-wrap items-center gap-2">
              <Badge variant="outline">{{ s.role_name }}</Badge><span>{{ s.label }}</span>
            </div>
          </dd>
        </dl>
      </CardContent>
    </Card>

    <Card data-testid="account-audit">
      <CardHeader>
        <CardTitle class="text-base">我的操作记录</CardTitle>
        <CardDescription>登录、退出、确认告警等本人操作，按时间倒序。</CardDescription>
      </CardHeader>
      <CardContent>
        <div v-if="!data" class="flex flex-col gap-2"><Skeleton v-for="i in 4" :key="i" class="h-8 w-full" /></div>
        <template v-else>
          <p v-if="err" class="mb-3 text-sm text-destructive">{{ err }}</p>
          <Table>
            <TableHeader><TableRow><TableHead class="w-44">时间</TableHead><TableHead>操作</TableHead><TableHead>对象</TableHead><TableHead class="w-20 text-right">结果</TableHead></TableRow></TableHeader>
            <TableBody>
              <TableRow v-for="it in data.items" :key="it.id">
                <TableCell class="whitespace-nowrap tabular-nums text-muted-foreground">{{ fmt(it.at) }}</TableCell>
                <TableCell>{{ ACTIONS[it.action] || it.action }}</TableCell>
                <TableCell class="text-muted-foreground">{{ target(it) }}</TableCell>
                <TableCell class="text-right"><Badge :variant="it.result === 'ok' ? 'secondary' : 'destructive'">{{ it.result === 'ok' ? '成功' : '失败' }}</Badge></TableCell>
              </TableRow>
              <TableRow v-if="!data.items.length"><TableCell colspan="4" class="h-20 text-center text-muted-foreground">暂无记录</TableCell></TableRow>
            </TableBody>
          </Table>
          <div class="mt-3 flex items-center justify-end gap-2 text-sm text-muted-foreground" data-testid="pager">
            <span>共 {{ data.total }} 条 · 第 {{ page }} / {{ pages }} 页</span>
            <Button variant="outline" size="icon" class="size-8" aria-label="上一页" :disabled="page <= 1" @click="page--"><ChevronLeft /></Button>
            <Button variant="outline" size="icon" class="size-8" aria-label="下一页" :disabled="page >= pages" data-testid="next" @click="page++"><ChevronRight /></Button>
          </div>
        </template>
      </CardContent>
    </Card>
    <ChangePassword v-model:open="pwOpen" @done="watchReload()" />
  </div>
</template>
