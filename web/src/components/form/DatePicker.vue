<script setup>
// 日期选择（Popover + 懒加载 Calendar），中文、周一开头，显示 2026-11-16。v-model = 'YYYY-MM-DD' 或 ''（不改原数据格式）。
// clearable：可选日期在触发框右侧显示「清除」×，点了 v-model 回到 ''。
// shortcuts: [{ label, value }]，value 为 '' 表示清空（如「长期有效」）。
// 弹层顶上有输入框，键盘直接打 2026-12-18 / 20261218 回车也行（typeable=false 可关）；超出 min / max 或不是真日期就提示，不改值。
import { ref, watch, defineAsyncComponent } from 'vue'
import { parseTypedDate } from './dates.js'
import { CalendarDays, X } from '@lucide/vue'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { cn } from '@/lib/utils'

const DatePanel = defineAsyncComponent(() => import('./DatePanel.vue'))
defineOptions({ inheritAttrs: false })
const model = defineModel({ type: String, default: '' })
const props = defineProps({ min: String, max: String, placeholder: { type: String, default: '选择日期' }, shortcuts: Array, clearable: Boolean, clearLabel: { type: String, default: '清除' }, disabled: Boolean, invalid: Boolean, id: String, class: null, typeable: { type: Boolean, default: true } })
const open = ref(false)
const trig = ref(null)
function clear() { set(''); trig.value?.focus() }
function set(v) { model.value = v ?? ''; open.value = false }
const typed = ref(''), typedErr = ref('')
watch(open, (o) => { if (o) { typed.value = model.value || ''; typedErr.value = '' } })
function commitTyped() {
  const v = parseTypedDate(typed.value)
  if (!v) { typedErr.value = '格式像 2026-12-18'; return }
  if ((props.min && v < props.min) || (props.max && v > props.max)) { typedErr.value = props.max && v > props.max ? `不能晚于 ${props.max}` : `不能早于 ${props.min}`; return }
  set(v); trig.value?.focus()
}
</script>

<template>
  <div :class="cn('relative flex h-9 w-full min-w-[9.5rem]', props.class)">
  <Popover v-model:open="open" :modal="false">
    <PopoverTrigger as-child>
      <button ref="trig" :id="id" type="button" aria-haspopup="dialog" :aria-expanded="open" :disabled="disabled" :aria-invalid="invalid || undefined" v-bind="$attrs"
        :class="cn('flex h-full w-full min-w-0 items-center gap-2 rounded-md border border-input bg-transparent px-3 text-left text-sm shadow-xs outline-none transition-[color,box-shadow] focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:bg-input/[0.13] dark:hover:bg-input/[0.21]', clearable && model && 'pr-8')"
        @keydown.down.prevent="open = true">
        <CalendarDays class="size-4 shrink-0 opacity-60" />
        <span v-if="model" class="flex-1 whitespace-nowrap tabular-nums">{{ model }}</span>
        <span v-else class="flex-1 truncate text-muted-foreground">{{ placeholder }}</span>
      </button>
    </PopoverTrigger>
    <PopoverContent align="start" :collision-padding="12" class="z-[80] w-auto p-0" data-slot="date-picker-content" data-testid="date-pop">
      <div v-if="typeable" class="border-b p-2">
        <div class="flex gap-1.5">
          <input v-model="typed" inputmode="numeric" enterkeyhint="done" autocomplete="off" maxlength="12" placeholder="输入日期，如 2026-12-18" :aria-label="`输入${$attrs['aria-label'] || '日期'}`" data-testid="date-type"
            :aria-invalid="!!typedErr || undefined" class="h-10 min-w-0 flex-1 rounded-md border border-input bg-transparent px-2 text-base tabular-nums outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-invalid:border-destructive sm:h-8 sm:text-sm"
            @input="typedErr = ''" @keydown.enter="(e) => { if (e.isComposing || e.keyCode === 229) return; e.preventDefault(); commitTyped() }" />
          <!-- 手机数字键盘可能没有回车键：给个确定按钮 -->
          <button type="button" class="h-10 shrink-0 rounded-md border px-3 text-sm transition-colors hover:bg-accent sm:h-8 sm:px-2 sm:text-xs" data-testid="date-type-ok" @click="commitTyped">确定</button>
        </div>
        <p v-if="typedErr" class="mt-1 text-xs text-destructive" role="alert" data-testid="date-type-err">{{ typedErr }}</p>
      </div>
      <div v-if="shortcuts?.length" class="flex flex-wrap gap-1 border-b p-2">
        <button v-for="s in shortcuts" :key="s.label" type="button" :class="cn('rounded-md border px-2 py-1 text-xs transition-colors hover:bg-accent', (s.value ?? '') === model && 'border-primary bg-primary/5 warm:bg-accent font-medium')" @click="set(s.value)">{{ s.label }}</button>
      </div>
      <Suspense><DatePanel :model-value="model" :min="min" :max="max" @update:model-value="set" />
        <template #fallback><div class="h-[288px] w-[252px]" /></template></Suspense>
    </PopoverContent>
  </Popover>
  <button v-if="clearable && model && !disabled" type="button" :aria-label="`${clearLabel}${$attrs['aria-label'] || ''}`" :title="clearLabel" data-testid="date-clear"
    class="absolute top-1/2 right-1.5 -translate-y-1/2 rounded-sm p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none" @click="clear"><X class="size-3.5" /></button>
  </div>
</template>
