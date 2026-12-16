<script setup>
// 网关升级任务列表。同一时刻只能有一个在跑或暂停的任务，所以有的话「新建任务」置灰并说明。
import { computed, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { ChevronRight, Plus } from '@lucide/vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import RolloutWizard from './RolloutWizard.vue'
import { api } from '../../api.js'
import { subTime } from '../../modelReview.js'
import { R_STATUS, R_TONE, countText, otaErr, totalOf } from '../../ota.js'

const on = ref(null)      // 还没走完的那个任务；不一定在当前这一页，有翻页时另查最近 100 个
async function load(p) {
  const r = await api.rollouts(p), near = r.total > r.items.length ? (await api.rollouts({ page: 1, page_size: 100 })).items : r.items
  on.value = near.find((x) => x.status === 'running' || x.status === 'paused') || null
  return r
}
const list = useServerList({ mode: 'page', pageSize: 20, filters: {}, poll: 30000, fetch: load })
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const empty = computed(() => (list.error ? `加载失败：${otaErr(list.error)}` : '还没有升级任务'))
const wiz = ref(false), router = useRouter()
</script>

<template>
  <div class="flex flex-col gap-4" data-testid="ota-rollouts">
    <div class="flex flex-wrap items-center justify-end gap-3"><span v-if="on" class="text-sm text-muted-foreground" data-testid="ota-active">任务 {{ on.id }} 还没结束，结束或取消后才能建新的</span>
      <Button class="max-md:h-10 max-md:w-full" :disabled="!rows || !!on" data-testid="ota-new" @click="wiz = true"><Plus />新建任务</Button></div>
    <div class="flex flex-col divide-y rounded-lg border">
      <template v-if="!rows"><div v-for="i in 3" :key="i" class="p-4"><Skeleton class="h-12 w-full" /></div></template>
      <RouterLink v-for="r in rows" v-else :key="r.id" :to="`/gateway-ota/${r.id}`" class="flex flex-col gap-1.5 p-4 text-sm hover:bg-muted/50" :data-testid="`ota-ro-${r.id}`">
        <span class="flex items-start justify-between gap-3"><span class="inline-flex items-center gap-1 font-medium">任务 {{ r.id }}，升到 {{ r.release_version }}<ChevronRight class="size-4 text-muted-foreground" /></span><span class="ac-badge shrink-0" :data-ac="R_TONE[r.status]">{{ R_STATUS[r.status] }}</span></span>
        <span>共 {{ totalOf(r) }} 台{{ r.stage ? `，放到第 ${r.stage} 批（共 ${r.stage_sizes.length} 批）` : `，分 ${r.stage_sizes.length} 批` }}：{{ countText(r.counts) }}</span>
        <span v-if="r.status === 'paused' && r.pause_reason" class="break-words">暂停原因：{{ r.pause_reason }}</span>
        <span class="text-xs break-words text-muted-foreground">{{ [`${r.created_by_name || '—'}，${subTime(r.created_at)} 建`, r.finished_at && `${subTime(r.finished_at)} 结束`, r.note].filter(Boolean).join('，') }}</span>
      </RouterLink>
      <div v-if="rows && !rows.length" class="p-8 text-center text-sm text-muted-foreground">{{ empty }}</div>
    </div>
    <ListPager :list="list" />
    <RolloutWizard v-model:open="wiz" @created="(r) => router.push(`/gateway-ota/${r.id}`)" />
  </div>
</template>
