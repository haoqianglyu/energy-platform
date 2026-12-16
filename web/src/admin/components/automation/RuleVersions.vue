<script setup>
// 版本页（自动化 A 期 R7）：发布过的每一版，新的在前；点开看这一版写了什么、和现在差在哪；能改规则的人可以退回到旧版。
// 换规则、发布出新版本时整个重建（搭建页的 :key），不用自己认晚到的结果；同一页里换着点开，各记各的。
import { reactive } from 'vue'
import { ChevronDown, Undo2 } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import ListPager from '@/components/list/ListPager.vue'
import { useServerList } from '@/lib/useServerList.js'
import { api } from '../../api.js'
import { INK, ruleErr, when } from '../../automation.js'
import RuleChanges from './RuleChanges.vue'

const props = defineProps({ sid: { type: Number, required: true }, rid: { type: Number, required: true }, canEdit: Boolean, busy: Boolean })
const emit = defineEmits(['back'])
const list = useServerList({ mode: 'page', pageSize: 20, fetch: (q, o) => api.ruleVersions(props.sid, props.rid, q, o) })
const opened = reactive({})   // 第几版 → { v, err }；没有 = 没点开
async function toggle(seq) {
  if (opened[seq]) return void delete opened[seq]
  const o = (opened[seq] = reactive({ v: null, err: null }))
  try { o.v = await api.ruleVersion(props.sid, props.rid, seq) } catch (e) { o.err = e }
}
const retry = (seq) => { delete opened[seq]; toggle(seq) }
</script>
<template>
  <section class="rounded-xl border bg-card" data-testid="rule-versions">
    <div class="border-b px-4 py-3 md:px-5"><h2 class="text-base font-semibold">发布过的版本</h2><p class="mt-0.5 text-sm text-muted-foreground">每发布一次多一版，旧的都留着。{{ canEdit ? '退回旧版也是发布一个新版本，退错了可以再退回来。' : '' }}</p></div>
    <div v-if="list.error" class="flex flex-wrap items-center gap-3 px-4 py-4 text-sm text-destructive md:px-5" data-testid="versions-error"><span>加载失败：{{ ruleErr(list.error, '加载') }}</span><Button size="sm" variant="outline" class="max-md:h-10" @click="list.reload()">重试</Button></div>
    <div v-else-if="!list.loaded" class="p-5"><Skeleton class="h-24 w-full" /></div>
    <ol class="divide-y">
      <li v-for="v in list.items" :key="v.seq" class="px-4 py-4 md:px-5" :data-testid="`version-${v.seq}`">
        <div class="flex flex-wrap items-start gap-x-4 gap-y-3">
          <div class="min-w-0 flex-1 basis-64">
            <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1"><span class="font-medium">第 {{ v.seq }} 版</span><span v-if="v.current" class="ac-badge" data-ac="success">现行</span><span class="text-[13px] text-muted-foreground">{{ [v.created_by, when(v.created_at)].filter(Boolean).join(' · ') }}</span></div>
            <p class="mt-1 text-sm leading-6 break-words">{{ v.rollback_of_seq ? `退回到第 ${v.rollback_of_seq} 版的内容。` : '' }}{{ v.summary }}</p>
            <p v-if="v.note && !v.rollback_of_seq" class="mt-0.5 text-sm break-words text-muted-foreground">备注：{{ v.note }}</p>
          </div>
          <div class="flex gap-2 max-md:w-full max-md:[&>button]:h-11 max-md:[&>button]:flex-1">
            <Button size="sm" variant="outline" :aria-expanded="!!opened[v.seq]" :data-testid="`version-look-${v.seq}`" @click="toggle(v.seq)"><ChevronDown :class="opened[v.seq] && 'rotate-180'" />{{ opened[v.seq] ? '收起' : '看内容' }}</Button>
            <Button v-if="canEdit && !v.current" size="sm" variant="outline" data-write :disabled="busy" :data-testid="`version-back-${v.seq}`" @click="emit('back', v.seq)"><Undo2 />退回到这一版</Button>
          </div>
        </div>
        <div v-if="opened[v.seq]" class="mt-3 rounded-lg bg-muted/60 px-4 py-3 text-sm" :data-testid="`version-body-${v.seq}`">
          <div v-if="opened[v.seq].err" class="flex flex-wrap items-center gap-3 text-destructive"><span>没有读到：{{ ruleErr(opened[v.seq].err, '读取') }}</span><Button size="sm" variant="outline" class="max-md:h-10" @click="retry(v.seq)">重试</Button></div>
          <Skeleton v-else-if="!opened[v.seq].v" class="h-16 w-full" />
          <template v-else>
            <p class="text-base leading-7 break-words"><span v-for="([x, s], i) in opened[v.seq].v.parts" :key="i" :class="INK[s]">{{ x }}</span></p>
            <dl class="mt-3 grid gap-x-4 gap-y-1.5 md:grid-cols-[auto_minmax(0,1fr)]"><template v-for="[k, x] in opened[v.seq].v.extras" :key="k"><dt class="text-muted-foreground">{{ k }}</dt><dd class="break-words max-md:mb-1.5">{{ x }}</dd></template></dl>
            <div v-if="!v.current" class="mt-3 border-t pt-3">
              <template v-if="opened[v.seq].v.changes.length"><div class="mb-2 font-medium">从现在的第 {{ opened[v.seq].v.current_seq }} 版换成它，会改 {{ opened[v.seq].v.changes.length }} 处</div><RuleChanges :changes="opened[v.seq].v.changes" /></template>
              <p v-else class="text-muted-foreground">和现在的第 {{ opened[v.seq].v.current_seq }} 版一样。</p>
            </div>
          </template>
        </div>
      </li>
    </ol>
    <div class="px-4 pb-3 empty:hidden md:px-5"><ListPager :list="list" embedded /></div>
  </section>
</template>
