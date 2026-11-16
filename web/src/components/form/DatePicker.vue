<script setup>
// 日期选择（Popover + 懒加载 Calendar），中文、周一开头，显示 2026-11-16。v-model = 'YYYY-MM-DD' 或 ''（不改原数据格式）。
// shortcuts: [{ label, value }]，value 为 '' 表示清空（如「长期有效」）。
import { ref, defineAsyncComponent } from 'vue'
import { CalendarDays } from '@lucide/vue'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { cn } from '@/lib/utils'

const DatePanel = defineAsyncComponent(() => import('./DatePanel.vue'))
defineOptions({ inheritAttrs: false })
const model = defineModel({ type: String, default: '' })
const props = defineProps({ min: String, max: String, placeholder: { type: String, default: '选择日期' }, shortcuts: Array, disabled: Boolean, invalid: Boolean, id: String, class: null })
const open = ref(false)
function set(v) { model.value = v ?? ''; open.value = false }
</script>

<template>
  <Popover v-model:open="open" :modal="false">
    <PopoverTrigger as-child>
      <button :id="id" type="button" aria-haspopup="dialog" :aria-expanded="open" :disabled="disabled" :aria-invalid="invalid || undefined" v-bind="$attrs"
        :class="cn('flex h-9 w-full min-w-0 items-center gap-2 rounded-md border border-input bg-transparent px-3 text-left text-sm shadow-xs outline-none transition-[color,box-shadow] focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:bg-input/30 dark:hover:bg-input/50', props.class)"
        @keydown.down.prevent="open = true">
        <CalendarDays class="size-4 shrink-0 opacity-60" />
        <span v-if="model" class="flex-1 font-mono tabular-nums">{{ model }}</span>
        <span v-else class="flex-1 truncate text-muted-foreground">{{ placeholder }}</span>
      </button>
    </PopoverTrigger>
    <PopoverContent align="start" :collision-padding="12" class="z-[80] w-auto p-0" data-slot="date-picker-content" data-testid="date-pop">
      <div v-if="shortcuts?.length" class="flex flex-wrap gap-1 border-b p-2">
        <button v-for="s in shortcuts" :key="s.label" type="button" :class="cn('rounded-md border px-2 py-1 text-xs transition-colors hover:bg-accent', (s.value ?? '') === model && 'border-primary bg-primary/5 font-medium')" @click="set(s.value)">{{ s.label }}</button>
      </div>
      <Suspense><DatePanel :model-value="model" :min="min" :max="max" @update:model-value="set" />
        <template #fallback><div class="h-[288px] w-[252px]" /></template></Suspense>
    </PopoverContent>
  </Popover>
</template>
