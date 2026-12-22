<script setup>
// 过程行：进行中只有一行（三个点 + 当前这一步 + 已用秒数，下一步原地替换）；做完收成一句总结，点开看每一步。
// 步骤是后端按固定模板写的，不含工具名、参数、测点编号。后端给了模型真实的思考文字（turn.thinking）时，步骤下面多一段「思考过程」，
// 默认收着；没给就没有这一段，不拿步骤冒充。原样当纯文本显示，不解析格式、不做成链接。
import { computed } from 'vue'
import { usePreferredReducedMotion } from '@vueuse/core'
import { CircleAlert } from '@lucide/vue'
import { Shimmer } from '@/components/ai-elements/shimmer'
import AiFold from './AiFold.vue'
import { OPEN, processText, secs, stepName } from './chat.js'

const props = defineProps({ turn: { type: Object, required: true }, now: { type: Number, required: true } })
const still = usePreferredReducedMotion()
const live = computed(() => props.turn.status === 'sending' || OPEN.includes(props.turn.status))
const spent = computed(() => props.now - props.turn.start)
const step = computed(() => props.turn.steps[props.turn.steps.length - 1]?.text || (spent.value >= 3000 ? '排队中' : ''))
const text = computed(() => processText(props.turn))
const bad = computed(() => text.value.startsWith('出错了'))
const total = computed(() => (props.turn.end ? secs(props.turn.end - props.turn.start) : ''))
const rows = computed(() => props.turn.steps.map((s, i, a) => {
  const next = i < a.length - 1 ? Date.parse(a[i + 1].at) : props.turn.end, ms = next - Date.parse(s.at)
  return { text: stepName(s.text), time: ms >= 1000 ? secs(ms) : '', bad: bad.value && i === a.length - 1 }
}))
</script>
<template>
  <div v-if="live" data-testid="ai-chat-live" class="ai-late flex h-7 items-center gap-2 text-xs text-muted-foreground max-[600px]:h-11 max-[600px]:text-[13px]">
    <span class="ai-dots" aria-hidden="true"><i /><i /><i /></span>
    <span role="status" aria-live="polite" class="min-w-0 truncate">
      <template v-if="step"><span v-if="still === 'reduce'">{{ step }}</span><Shimmer v-else :key="step" as="span" class="ai-in">{{ step }}</Shimmer></template>
      <span v-else class="sr-only">已提交</span>
    </span>
    <span v-if="step" aria-hidden="true" class="shrink-0 tabular-nums">{{ secs(spent) }}</span>
  </div>
  <AiFold v-else-if="text && (rows.length || turn.thinking)" v-model:open="turn.stepsOpen" testid="ai-chat-process" :bad="bad" class="ai-in">
    <template #title>
      <CircleAlert v-if="bad" aria-hidden="true" class="size-3.5 shrink-0" />
      <span class="min-w-0">{{ text }}<span v-if="total" class="tabular-nums"> · {{ total }}</span></span>
    </template>
    <ol v-if="rows.length" data-testid="ai-chat-steps" class="space-y-1 py-0.5">
      <li v-for="(r, i) in rows" :key="i" class="flex items-start gap-1.5" :class="r.bad && 'text-[var(--ui-destructive-ink)]'">
        <CircleAlert v-if="r.bad" aria-hidden="true" class="mt-0.5 size-3.5 shrink-0" />
        <span class="min-w-0 flex-1 break-words">{{ r.text }}<template v-if="r.bad">，没完成</template></span>
        <span v-if="r.time" class="shrink-0 tabular-nums">{{ r.time }}</span>
      </li>
    </ol>
    <AiFold v-if="turn.thinking" v-model:open="turn.thinkingOpen" testid="ai-chat-thinking">
      <template #title><span>思考过程</span></template>
      <p class="py-0.5 leading-[1.7] break-words whitespace-pre-wrap">{{ turn.thinking }}</p>
    </AiFold>
  </AiFold>
  <p v-else-if="text" data-testid="ai-chat-process" class="flex items-center gap-1 py-1 text-xs max-[600px]:text-[13px]" :class="bad ? 'text-[var(--ui-destructive-ink)]' : 'text-muted-foreground'">
    <CircleAlert v-if="bad" aria-hidden="true" class="size-3.5 shrink-0" />{{ text }}<template v-if="total"> · {{ total }}</template>
  </p>
</template>
<style scoped>
.ai-late{animation:ai-in .15s .3s both}
.ai-in{animation:ai-in .15s both}
.ai-dots{display:inline-flex;gap:3px}
.ai-dots i{width:4px;height:4px;border-radius:50%;background:var(--ui-muted-foreground);animation:ai-dot 1.2s infinite}
.ai-dots i:nth-child(2){animation-delay:.15s}
.ai-dots i:nth-child(3){animation-delay:.3s}
@keyframes ai-in{from{opacity:0}}
@keyframes ai-dot{0%,60%,100%{transform:none}30%{transform:translateY(-3px)}}
@media (prefers-reduced-motion:reduce){.ai-late,.ai-in,.ai-dots i{animation:none}}
</style>
