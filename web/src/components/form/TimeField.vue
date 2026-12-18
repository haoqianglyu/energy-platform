<script setup>
// 时间（HH:mm），替代原生 type=time（不弹系统选择器）：键盘直接打 9 / 930 / 9:30，失焦或回车规整成 09:30；
// 也能从每半小时一档的提示里点选 / 方向键选。打得不对就退回原值。v-model = 'HH:mm' 或 ''。
import { ref, watch } from 'vue'
import SuggestInput from './SuggestInput.vue'
import { parseTypedTime } from './dates.js'

defineOptions({ inheritAttrs: false })
const model = defineModel({ type: String, default: '' })
const props = defineProps({ step: { type: Number, default: 30 }, class: null })
const text = ref(model.value || '')
watch(model, (v) => { text.value = v || '' })
const options = Array.from({ length: (24 * 60) / props.step }, (_, i) => { const m = i * props.step; return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}` })
function onText(v) { text.value = v; if (options.includes(v)) model.value = v }   // 点选的整档立刻生效；手打的等失焦 / 回车
function commit(e) {
  if (e?.target && 'value' in e.target) text.value = e.target.value   // 读输入框当下的字：Input 的 v-model 是异步同步上来的
  if (!text.value.trim()) { model.value = ''; return }
  const v = parseTypedTime(text.value)
  if (v) { model.value = v; text.value = v } else text.value = model.value || ''
}
</script>

<template>
  <SuggestInput :model-value="text" :options="options" :limit="48" v-bind="$attrs" :class="['tabular-nums', props.class]" inputmode="numeric" maxlength="5" placeholder="00:00"
    @update:model-value="onText" @change="commit" @keydown.enter="(e) => !e.isComposing && e.keyCode !== 229 && commit(e)" @focusout="commit" />
</template>
