<script setup>
// 日期 + 时间（RangePicker 自定义范围用）。v-model = 'YYYY-MM-DDTHH:mm'（与原 datetime-local 一致），显示 2026-11-16 14:30。
import { ref, watch } from 'vue'
import DatePicker from './DatePicker.vue'
import { cn } from '@/lib/utils'

const model = defineModel({ type: String, default: '' })
const props = defineProps({ label: String, class: null })
const time = ref('')
watch(model, (v) => { time.value = (v || '').slice(11, 16) }, { immediate: true })
const date = () => (model.value || '').slice(0, 10)
function setDate(d) { model.value = d ? `${d}T${time.value || '00:00'}` : '' }
function commitTime() {
  const m = time.value.replace(/[^\d]/g, '').padEnd(4, '0').match(/^(\d{2})(\d{2})/)
  const hh = m && +m[1], mm = m && +m[2]
  if (m && hh < 24 && mm < 60 && date()) model.value = `${date()}T${m[1]}:${m[2]}`
  else time.value = (model.value || '').slice(11, 16)
}
</script>

<template>
  <div :class="cn('flex min-w-0 flex-1 items-center gap-1.5', props.class)">
    <DatePicker :model-value="date()" class="h-full min-w-0 flex-1" :aria-label="`${label}日期`" @update:model-value="setDate" />
    <input v-model="time" inputmode="numeric" maxlength="5" placeholder="00:00" :aria-label="`${label}时间`"
      class="h-full w-[4.25rem] shrink-0 rounded-md border border-input bg-transparent px-2 text-center font-mono text-base tabular-nums shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 sm:text-sm dark:bg-input/30"
      @change="commitTime" @keydown.enter="commitTime" />
  </div>
</template>
