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
  const t = time.value.trim(), parts = t.includes(':') ? t.split(':') : (() => { const d = t.replace(/\D/g, ''); return d.length <= 2 ? [d, '0'] : [d.slice(0, d.length - 2), d.slice(-2)] })()
  const hh = parts[0] === '' ? NaN : +parts[0], mm = parts[1] === undefined || parts[1] === '' ? 0 : +parts[1]
  if (Number.isInteger(hh) && Number.isInteger(mm) && hh >= 0 && hh < 24 && mm >= 0 && mm < 60 && date()) {
    const v = `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`
    time.value = v; model.value = `${date()}T${v}`
  } else time.value = (model.value || '').slice(11, 16)
}
</script>

<template>
  <div :class="cn('flex min-w-0 flex-1 items-center gap-1.5', props.class)">
    <DatePicker :model-value="date()" class="h-full min-w-0 flex-1" :aria-label="`${label}日期`" @update:model-value="setDate" />
    <input v-model="time" inputmode="numeric" maxlength="5" placeholder="00:00" :aria-label="`${label}时间`"
      class="h-full w-[4.25rem] shrink-0 rounded-md border border-input bg-transparent px-2 text-center font-mono text-base tabular-nums shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 sm:text-sm dark:bg-input/[0.13]"
      @change="commitTime" @keydown.enter="commitTime" />
  </div>
</template>
