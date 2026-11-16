<script setup>
// DatePicker 的日历面板（懒加载：日历和 @internationalized/date 不进首屏包）。v-model = 'YYYY-MM-DD' 字符串。
import { computed } from 'vue'
import { parseDate } from '@internationalized/date'
import { Calendar } from '@/components/ui/calendar'

const props = defineProps({ modelValue: String, min: String, max: String })
const emit = defineEmits(['update:modelValue'])
const p = (s) => { try { return s ? parseDate(s) : undefined } catch { return undefined } }
const value = computed(() => p(props.modelValue))
</script>

<template>
  <Calendar :model-value="value" :min-value="p(min)" :max-value="p(max)" :default-placeholder="value || p(min)" locale="zh-CN" calendar-label="选择日期" :week-starts-on="1" weekday-format="narrow"
    initial-focus prevent-deselect class="p-2" @update:model-value="(v) => v && emit('update:modelValue', v.toString())" />
</template>
