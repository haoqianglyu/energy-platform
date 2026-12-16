<script setup>
// 触发记录（自动化 A 期 R7）：什么时候触发、当时读数多少、什么时候恢复、为什么判断不了。新的在前，停在最新一页时每分钟刷新。
import { reactive } from 'vue'
import { Check, ChevronDown, CircleHelp, X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import ListPager from '@/components/list/ListPager.vue'
import { useServerList } from '@/lib/useServerList.js'
import { api } from '../../api.js'
import { RUN, ruleErr, runEnd, runFacts, runText, when } from '../../automation.js'

const props = defineProps({ sid: { type: Number, required: true }, rid: { type: Number, required: true } })
const list = useServerList({ mode: 'cursor', pageSize: 20, filters: { kind: '' }, poll: 60000, fetch: (q, o) => api.ruleRuns(props.sid, props.rid, q, o) })
const KINDS = [['', '全部'], ['fired', '触发'], ['cleared', '恢复'], ['skipped_unknown', '判断不了']]
const opened = reactive({})
const SAYS = { true: [Check, 'text-success-ink', '满足'], false: [X, 'text-muted-foreground', '不满足'], null: [CircleHelp, 'text-warning-ink', '没有可信的新数据'] }
</script>
<template>
  <section class="rounded-xl border bg-card" data-testid="rule-runs">
    <div class="border-b px-4 py-3 md:px-5"><h2 class="text-base font-semibold">触发记录</h2>
      <p class="mt-0.5 text-sm text-muted-foreground">触发、恢复、停用，还有缺数据判断不了的时候，各记一条，保留 180 天。情况没出现，或者没持续够时间，不会有记录。</p>
      <div class="mt-3 inline-flex h-9 w-fit max-w-full items-center rounded-md border p-0.5 max-md:h-12 max-md:w-full" role="group" aria-label="看哪一种">
        <button v-for="[k, t] in KINDS" :key="k" type="button" :aria-pressed="list.filters.kind === k" :data-testid="`runs-${k || 'all'}`" class="h-full shrink-0 rounded-[5px] px-2.5 text-sm whitespace-nowrap max-md:flex-1 max-md:px-1" :class="list.filters.kind === k ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground'" @click="list.filters.kind = k">{{ t }}</button>
      </div></div>
    <div v-if="list.error" class="flex flex-wrap items-center gap-3 px-4 py-4 text-sm text-destructive md:px-5" data-testid="runs-error"><span>{{ list.loaded ? '刷新失败，下面可能是旧的' : '加载失败' }}：{{ ruleErr(list.error, '加载') }}</span><Button size="sm" variant="outline" class="max-md:h-10" @click="list.reload()">重试</Button></div>
    <div v-else-if="!list.loaded" class="p-5"><Skeleton class="h-24 w-full" /></div>
    <p v-else-if="!list.items.length" class="px-4 py-10 text-center text-sm text-muted-foreground" data-testid="runs-none">{{ list.loading ? '加载中…' : list.filters.kind ? '没有这种记录' : '还没有记录' }}</p>
    <ol class="divide-y" :aria-busy="list.loading">
      <li v-for="x in list.items" :key="x.id" class="grid gap-x-4 gap-y-1.5 px-4 py-4 text-sm md:grid-cols-[8.5rem_minmax(0,1fr)_auto] md:px-5" :data-testid="`run-${x.id}`">
        <div class="flex items-center gap-2.5 md:flex-col md:items-start md:gap-1"><span class="ac-badge" :data-ac="RUN[x.kind][1]">{{ RUN[x.kind][0] }}</span><span class="text-[13px] text-muted-foreground tabular-nums">{{ when(x.at) }}</span></div>
        <div class="min-w-0">
          <p class="leading-6 break-words">{{ runText(x) }}</p>
          <p class="mt-0.5 text-[13px] break-words text-muted-foreground">{{ [x.subject && (x.device || `${x.subject}（已移出）`), x.kind === 'disabled' ? `第 ${x.seq} 版` : `按第 ${x.seq} 版判断`].filter(Boolean).join(' · ') }}</p>
          <p v-if="runEnd(x)" class="mt-1 tabular-nums" :class="runEnd(x).warn && 'font-medium text-warning-ink'" :data-testid="`run-end-${x.id}`">{{ runEnd(x).text }}</p>
          <ul v-if="opened[x.id]" class="mt-2 flex flex-col gap-2 rounded-lg bg-muted/60 px-4 py-3" :data-testid="`run-facts-${x.id}`">
            <li v-for="(f, i) in runFacts(x.facts)" :key="i"><p v-if="f.lead" class="mb-2 text-[13px] text-muted-foreground">{{ f.lead }}</p><div class="flex gap-2" :class="f.any && 'pl-4'"><component :is="SAYS[f.ok][0]" class="mt-0.5 size-4 shrink-0" :class="SAYS[f.ok][1]" /><span class="min-w-0 break-words">{{ f.tag }}{{ f.text }}<span class="text-muted-foreground">：{{ SAYS[f.ok][2] }}{{ f.value ? `，${f.value}` : '' }}</span></span></div></li>
          </ul>
        </div>
        <Button v-if="x.facts.length > 1" size="sm" variant="ghost" class="text-muted-foreground max-md:h-11 max-md:-ml-3 max-md:justify-self-start" :aria-expanded="!!opened[x.id]" :data-testid="`run-look-${x.id}`" @click="opened[x.id] = !opened[x.id]"><ChevronDown :class="opened[x.id] && 'rotate-180'" />{{ opened[x.id] ? '收起' : '当时每个条件' }}</Button>
      </li>
    </ol>
    <div class="px-4 pb-3 empty:hidden md:px-5"><ListPager :list="list" embedded /></div>
  </section>
</template>
