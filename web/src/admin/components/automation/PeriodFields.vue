<script setup>
// 哪些天 + 一天里的哪一段。直接改传进来的对象（规则内容里的一段）。两个时间都清空 = 全天。
import Pick from './Pick.vue'
import TimeField from './TimeField.vue'
import { DAYS, dayKey, setDays } from '../../rule-draft.js'
const props = defineProps({ value: { type: Object, required: true }, path: { type: String, required: true }, bad: { type: Function, required: true }, time: { type: Boolean, default: true } })
const WEEK = '一二三四五六日'
const toggle = (n) => { const d = props.value.days; props.value.days = d.includes(n) ? d.filter((x) => x !== n) : [...d, n].sort() }
const at = (i) => (Array.isArray(props.value.during) ? String(props.value.during[i] ?? '') : '')
function put(i, v) { const w = [at(0), at(1)]; w[i] = v; if (w[0] || w[1]) props.value.during = w; else delete props.value.during }
</script>
<template>
  <Pick :model-value="dayKey(value)" class="md:w-52" :options="DAYS" aria-label="哪些天" :aria-invalid="bad(`${path}.days`)" :data-path="`${path}.days`" @update:model-value="(k) => setDays(value, k)" />
  <div v-if="Array.isArray(value.days)" class="flex flex-wrap gap-1" role="group" aria-label="星期几">
    <button v-for="(t, i) in WEEK" :key="t" type="button" :aria-pressed="value.days.includes(i + 1)" :aria-label="`周${t}`" class="size-8 rounded-md border text-sm max-md:size-10" :class="value.days.includes(i + 1) ? 'border-primary bg-primary/10 font-medium text-primary' : 'text-muted-foreground'" @click="toggle(i + 1)">{{ t }}</button>
  </div>
  <div v-if="time" class="flex items-center gap-2">
    <template v-for="(t, i) in ['开始时间', '结束时间']" :key="t"><span v-if="i" class="text-sm text-muted-foreground">到</span>
      <TimeField :model-value="at(i)" :aria-label="t" :aria-invalid="bad(`${path}.during`)" :data-path="i ? undefined : `${path}.during`" class="max-md:flex-1" @update:model-value="(v) => put(i, v)" /></template>
  </div>
</template>
