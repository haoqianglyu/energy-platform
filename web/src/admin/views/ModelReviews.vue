<script setup>
// 型号审核列表（P2-10b，只给平台，开关 MODEL_REVIEW）：服务商提交到公共库的型号。页码分页，页签对应 status，进地址栏；点一行进审核页。
import TitleIcon from '../components/TitleIcon.vue'
import { computed } from 'vue'
import { useRoute, useRouter, RouterLink } from 'vue-router'
import { RotateCw } from '@lucide/vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '../api.js'
import { REVIEW_TABS, SUB_STATUS, SUB_TONE, reviewErrText, subTime } from '../modelReview.js'

const router = useRouter(), route = useRoute()
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20, filters: { tab: 'pending' },
  fetch: ({ tab, ...p }, { signal }) => api.modelSubmissions({ ...p, ...(tab === 'all' ? {} : { status: tab }) }, { signal }) })
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const empty = computed(() => (list.error ? `加载失败：${reviewErrText(list.error)}` : list.filters.tab === 'pending' ? '没有等审核的型号' : '没有记录'))
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="model-reviews">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />型号审核</h1>
        <p class="mt-1 max-w-3xl text-sm text-muted-foreground">服务商提交到公共库的型号。通过后所有服务商都能用，由平台维护。</p>
      </div>
      <Button variant="outline" size="sm" class="h-9 max-md:h-10" :disabled="list.loading" data-testid="rv-refresh" @click="list.reload()"><RotateCw :class="list.loading && 'animate-spin'" />刷新</Button>
    </div>
    <div class="inline-flex h-9 w-fit items-center rounded-md border p-0.5 max-md:h-12" role="tablist" aria-label="按状态筛选">
      <button v-for="[k, t] in REVIEW_TABS" :key="k" type="button" role="tab" :aria-selected="list.filters.tab === k" :data-testid="`rv-tab-${k}`"
        class="h-full min-w-10 shrink-0 rounded-[5px] px-2.5 text-sm whitespace-nowrap transition-colors" :class="list.filters.tab === k ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground hover:text-foreground'" @click="list.filters.tab = k">{{ t }}</button>
    </div>

    <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="rv-cards">
      <template v-if="!rows"><div v-for="i in 3" :key="i" class="p-4"><Skeleton class="h-12 w-full" /></div></template>
      <RouterLink v-for="s in rows" v-else :key="s.id" :to="`/model-reviews/${s.id}`" class="flex flex-col gap-1 p-4 text-sm" :data-testid="`rv-card-${s.id}`">
        <span class="flex items-start justify-between gap-3"><span class="min-w-0 font-medium break-all">{{ s.model_no }}</span><span class="ac-badge shrink-0" :data-ac="SUB_TONE[s.status]">{{ SUB_STATUS[s.status] }}</span></span>
        <span class="text-xs text-muted-foreground">{{ s.agent_name }}，{{ subTime(s.submitted_at) }} 提交</span>
      </RouterLink>
      <div v-if="rows && !rows.length" class="p-8 text-center text-sm text-muted-foreground">{{ empty }}</div>
    </div>
    <div class="hidden rounded-lg border md:block">
      <Table>
        <TableHeader><TableRow><TableHead>型号</TableHead><TableHead>服务商</TableHead><TableHead>状态</TableHead><TableHead>提交时间</TableHead><TableHead>审核时间</TableHead></TableRow></TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 4" :key="i"><TableCell :colspan="5"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="s in rows" v-else :key="s.id" :data-testid="`rv-row-${s.id}`">
            <TableCell class="whitespace-normal"><RouterLink :to="`/model-reviews/${s.id}`" class="font-medium break-all underline-offset-4 hover:underline">{{ s.model_no }}</RouterLink></TableCell>
            <TableCell class="whitespace-normal">{{ s.agent_name }}</TableCell>
            <TableCell><span class="ac-badge" :data-ac="SUB_TONE[s.status]">{{ SUB_STATUS[s.status] }}</span></TableCell>
            <TableCell class="tabular-nums">{{ subTime(s.submitted_at) }}</TableCell><TableCell class="tabular-nums">{{ subTime(s.reviewed_at) || '—' }}</TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell :colspan="5" class="h-24 text-center text-muted-foreground">{{ empty }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" />
  </div>
</template>
