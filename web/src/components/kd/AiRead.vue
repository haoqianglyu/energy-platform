<script setup>
// AI 解读（shadcn 版，原 ai/AiRead.vue 已删，总览与诊断报告都用本组件）：原因 / 建议 / 节省；「正常」且无节省只给一行
import { computed } from 'vue'
import { savingText, unverifiedFor, evText, aiHhmm, cleanEvidence } from '../../ai.js'
import AiSpark from '../ai/AiSpark.vue'
import AiText from '../ai/AiText.vue'
import AiFeedback from './AiFeedback.vue'
import Est from './Est.vue'
import { ChevronDown } from '@lucide/vue'
import { Sources, SourcesTrigger, SourcesContent } from '@/components/ai-elements/sources'
const props = defineProps({
  site: [String, Number], insight: Object, finding: Object,
  label: { type: String, default: 'AI 解读' }, showEvidence: Boolean, evidenceOpen: Boolean, feedback: { type: Boolean, default: true },
})
const f = computed(() => props.finding)
const sv = computed(() => savingText(f.value?.saving))
const bad = (field) => unverifiedFor(props.insight, f.value?.key, field)
const compact = computed(() => f.value?.level === '正常' && !sv.value)
const ev = computed(() => cleanEvidence(f.value?.evidence))
const t = computed(() => aiHhmm(props.insight?.created_at))
// 证据来源小标：source_tool 对到本次巡检 basis[] 里同名工具的 label，对不上不显示
const srcLabel = (e) => (e.source_tool && (props.insight?.basis || []).find((b) => b?.tool === e.source_tool)?.label) || ''
</script>
<template>
  <div v-if="f && compact && !showEvidence" class="mt-3 flex items-start gap-2 rounded-lg border border-ai-line bg-ai-soft px-3 py-2 text-[13px] leading-relaxed">
    <span class="inline-flex shrink-0 items-center gap-1 pt-0.5 text-xs font-semibold text-ai"><AiSpark class="size-3" />AI</span>
    <span><AiText :text="f.cause || f.suggestion" :bad="bad(f.cause ? 'cause' : 'suggestion')" /></span>
  </div>
  <div v-else-if="f">
    <div class="mt-3 rounded-lg border border-ai-line bg-ai-soft px-3 py-2.5">
      <div v-if="label" class="mb-2 flex items-center gap-2 text-xs">
        <span class="inline-flex items-center gap-1 font-semibold text-ai"><AiSpark class="size-3" />{{ label }}</span><span class="tabular-nums text-muted-foreground">{{ t }}</span></div>
      <Sources v-if="showEvidence && ev.length" :default-open="evidenceOpen" class="mb-2" data-evidence>
        <SourcesTrigger :count="ev.length" class="group/src text-xs text-muted-foreground hover:text-foreground">
          <span class="font-medium">依据 {{ ev.length }} 项数据</span><ChevronDown class="size-3.5 transition-transform group-data-[state=open]/src:rotate-180 motion-reduce:transition-none" />
        </SourcesTrigger>
        <SourcesContent>
          <ul class="flex flex-col gap-1 text-[13px] text-muted-foreground">
            <li v-for="e in ev" :key="e.fact">{{ e.label }} <span class="aiv">{{ evText(e) }}</span><span v-if="e.range"> · {{ e.range }}</span><span v-if="srcLabel(e)" class="ml-1.5 inline-flex h-[18px] items-center rounded-full border px-1.5 align-middle text-[11px]">{{ srcLabel(e) }}</span></li>
          </ul>
        </SourcesContent>
      </Sources>
      <dl class="grid grid-cols-[32px_1fr] gap-x-2 gap-y-1.5 text-[13px] leading-[1.65]">
        <template v-if="f.cause"><dt class="pt-px text-xs text-muted-foreground">原因</dt><dd><AiText :text="f.cause" :bad="bad('cause')" /></dd></template>
        <template v-if="f.suggestion"><dt class="pt-px text-xs text-muted-foreground">建议</dt><dd><AiText :text="f.suggestion" :bad="bad('suggestion')" /></dd></template>
        <template v-if="sv"><dt class="pt-px text-xs text-muted-foreground">节省</dt>
          <dd class="flex flex-wrap items-baseline gap-1.5"><span class="text-lg font-semibold tracking-tight tabular-nums">{{ sv.v }}</span><span class="text-xs text-muted-foreground">{{ sv.u }}</span>
            <Est v-if="sv.est" /><span v-if="sv.cny" class="text-xs text-muted-foreground">{{ sv.cny }}</span>
            <span v-if="sv.method || sv.note" class="basis-full text-[11.5px] leading-normal text-muted-foreground">{{ sv.method }}{{ sv.note ? `；${sv.note}` : '' }}</span></dd></template>
      </dl>
    </div>
    <div v-if="feedback" class="mt-2.5 flex items-center gap-1.5"><span class="mr-auto"><slot name="foot" /></span><AiFeedback :site="site" :insight="insight" :fkey="f.key" /></div>
  </div>
</template>
