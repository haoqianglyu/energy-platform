<script setup>
// 有用 / 没用：POST /api/sites/{site}/ai/feedback {insight_id, finding_key（"" = 整条）, useful}；同一人可改
import { ref, watch } from 'vue'
import { postAiFeedback } from '../../api/client.js'
const props = defineProps({ site: [String, Number], insight: Object, fkey: { type: String, default: '' } })
const mine = ref(null)
const busy = ref(false)
const err = ref('')
watch(() => [props.insight?.id, props.fkey], () => {
  const m = props.insight?.feedback?.mine || {}
  mine.value = props.fkey in m ? m[props.fkey] : null
  err.value = ''
}, { immediate: true })
async function send(useful) {
  const ins = props.insight, key = props.fkey
  if (busy.value || !ins?.id || props.site == null) return
  const prev = mine.value
  const still = () => props.insight === ins && props.fkey === key   // 请求期间切了日报 / 巡检：不动新记录的状态
  mine.value = useful
  busy.value = true
  err.value = ''
  try {
    await postAiFeedback(props.site, ins.id, key, useful)
    const fb = ins.feedback || (ins.feedback = { mine: {}, counts: {} })
    fb.mine = { ...(fb.mine || {}), [key]: useful }
  } catch (e) {
    if (still()) { mine.value = prev; err.value = '没有提交成功' }
  } finally { busy.value = false }
}
</script>
<template>
  <span class="ai-fb" role="group" aria-label="这条 AI 结论有用吗">
    <span v-if="err" class="ai-muted" role="status">{{ err }}</span>
    <button type="button" :aria-pressed="mine === true" :disabled="busy" @click.stop="send(true)"><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M4 5.5V10.5H2V5.5zM5 10.5h4.6l1-4.4c.1-.6-.3-1.1-.9-1.1H7.2l.4-2.2c.1-.5-.3-1.3-1-1.3L5 5z" fill="none" stroke="currentColor" stroke-width="1"/></svg>有用</button>
    <button type="button" :aria-pressed="mine === false" :disabled="busy" @click.stop="send(false)"><svg viewBox="0 0 12 12" aria-hidden="true" style="transform:rotate(180deg)"><path d="M4 5.5V10.5H2V5.5zM5 10.5h4.6l1-4.4c.1-.6-.3-1.1-.9-1.1H7.2l.4-2.2c.1-.5-.3-1.3-1-1.3L5 5z" fill="none" stroke="currentColor" stroke-width="1"/></svg>没用</button>
  </span>
</template>
