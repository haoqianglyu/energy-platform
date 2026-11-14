<script setup>
// AI 解读：一条发现的原因 / 建议 / 节省（诊断卡片下、巡检条就地展开共用）
// compact：「正常」级别只给一行（设计稿 A 第三张卡）
import { computed } from 'vue'
import { savingText, unverifiedFor, evText, aiHhmm, cleanEvidence } from '../../ai.js'
import AiMark from './AiMark.vue'
import AiText from './AiText.vue'
import AiFeedback from './AiFeedback.vue'
const props = defineProps({
  site: [String, Number], insight: Object, finding: Object,
  label: { type: String, default: 'AI 解读' }, showEvidence: Boolean, feedback: { type: Boolean, default: true },
})
const f = computed(() => props.finding)
const sv = computed(() => savingText(f.value?.saving))
const bad = (field) => unverifiedFor(props.insight, f.value?.key, field)
const compact = computed(() => f.value?.level === '正常' && !sv.value)
const ev = computed(() => cleanEvidence(f.value?.evidence))
const t = computed(() => aiHhmm(props.insight?.created_at))
</script>
<template>
  <div v-if="f && compact && !showEvidence" class="air air-1"><AiMark /><span><AiText :text="f.cause || f.suggestion" :bad="bad(f.cause ? 'cause' : 'suggestion')" /></span></div>
  <div v-else-if="f" class="air">
    <div v-if="label" class="air-h"><AiMark :label="label" /><span class="ai-muted">{{ t }}</span></div>
    <ul v-if="showEvidence && ev.length" class="ev">
      <li v-for="e in ev" :key="e.fact">{{ e.label }} <span class="aiv">{{ evText(e) }}</span><span class="ai-muted"> · {{ e.range }}</span></li>
    </ul>
    <dl>
      <template v-if="f.cause"><dt>原因</dt><dd><AiText :text="f.cause" :bad="bad('cause')" /></dd></template>
      <template v-if="f.suggestion"><dt>建议</dt><dd><AiText :text="f.suggestion" :bad="bad('suggestion')" /></dd></template>
      <template v-if="sv"><dt>节省</dt><dd class="ai-save"><span class="big">{{ sv.v }}</span><span class="u">{{ sv.u }}</span><span v-if="sv.est" class="tag-est">估算</span><span v-if="sv.cny" class="ai-muted" style="font-size:12px">{{ sv.cny }}</span><span v-if="sv.method || sv.note" class="m">{{ sv.method }}{{ sv.note ? `；${sv.note}` : '' }}</span></dd></template>
    </dl>
    <div v-if="feedback" class="air-foot"><slot name="foot" /><AiFeedback :site="site" :insight="insight" :fkey="f.key" /></div>
  </div>
</template>
