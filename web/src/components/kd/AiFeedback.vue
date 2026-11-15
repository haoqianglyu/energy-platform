<script setup>
// 有用 / 没用（shadcn 按钮版，原 ai/AiFeedback.vue 已删）：POST /api/sites/{site}/ai/feedback
import { ref, watch } from 'vue'
import { ThumbsUp, ThumbsDown } from '@lucide/vue'
import { postAiFeedback } from '../../api/client.js'
import { Button } from '@/components/ui/button'
const props = defineProps({ site: [String, Number], insight: Object, fkey: { type: String, default: '' } })
const mine = ref(null), busy = ref(false), err = ref('')
watch(() => [props.insight?.id, props.fkey], () => {
  const m = props.insight?.feedback?.mine || {}
  mine.value = props.fkey in m ? m[props.fkey] : null
  err.value = ''
}, { immediate: true })
async function send(useful) {
  const ins = props.insight, key = props.fkey
  if (busy.value || !ins?.id || props.site == null) return
  const prev = mine.value
  const still = () => props.insight === ins && props.fkey === key
  mine.value = useful; busy.value = true; err.value = ''
  try {
    await postAiFeedback(props.site, ins.id, key, useful)
    const fb = ins.feedback || (ins.feedback = { mine: {}, counts: {} })
    fb.mine = { ...(fb.mine || {}), [key]: useful }
  } catch { if (still()) { mine.value = prev; err.value = '没有提交成功' } } finally { busy.value = false }
}
const on = 'border-ai-line bg-ai-soft text-ai hover:bg-ai-soft'
</script>
<template>
  <span class="inline-flex items-center gap-1.5" role="group" aria-label="这条 AI 结论有用吗">
    <span v-if="err" class="text-xs text-destructive" role="status">{{ err }}</span>
    <Button variant="outline" size="xs" :class="mine === true && on" :aria-pressed="mine === true" :disabled="busy" @click.stop="send(true)"><ThumbsUp />有用</Button>
    <Button variant="outline" size="xs" :class="mine === false && on" :aria-pressed="mine === false" :disabled="busy" @click.stop="send(false)"><ThumbsDown />没用</Button>
  </span>
</template>
