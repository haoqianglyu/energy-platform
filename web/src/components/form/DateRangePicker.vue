<script setup>
// 日期范围选择（一个触发按钮 + 懒加载双月 RangeCalendar + 快捷项）。v-model = { from, to }，各为 'YYYY-MM-DD' 或 ''（'' = 不限）。
// 桌面：非模态 Popover；< 640（手机）：底部 Sheet + 单月。日期按北京时间（与操作日志后端口径一致）。
import { ref, computed, defineAsyncComponent, onMounted, onBeforeUnmount } from 'vue'
import { CalendarDays, X } from '@lucide/vue'
import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/popover'
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from '@/components/ui/sheet'
import { cn } from '@/lib/utils'

const Panel = defineAsyncComponent(() => import('./DateRangePanel.vue'))
defineOptions({ inheritAttrs: false })
const model = defineModel({ type: Object, default: () => ({ from: '', to: '' }) })
const open = defineModel('open', { type: Boolean, default: false })
const props = defineProps({ min: String, max: String, placeholder: { type: String, default: '选择日期范围' }, clearable: { type: Boolean, default: true }, presets: { type: Boolean, default: true }, class: null })

const narrowMq = window.matchMedia('(max-width:639.98px)')
const narrow = ref(narrowMq.matches)
const onMq = (e) => { narrow.value = e.matches }
onMounted(() => narrowMq.addEventListener('change', onMq))
onBeforeUnmount(() => narrowMq.removeEventListener('change', onMq))

const bjToday = () => new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 10)
const shift = (ymd, n) => new Date(Date.parse(ymd + 'T00:00:00Z') + n * 86400e3).toISOString().slice(0, 10)
const PRESETS = computed(() => {
  void open.value   // 每次开合重算：页面跨北京时间零点后「今天」等快捷项不过期（Codex 审查）
  const t = bjToday(), m1 = t.slice(0, 8) + '01', pm1 = shift(m1, -1).slice(0, 8) + '01'
  return [['今天', t, t], ['近 7 天', shift(t, -6), t], ['近 30 天', shift(t, -29), t], ['本月', m1, t], ['上月', pm1, shift(m1, -1)]]
})
const from = computed(() => model.value?.from || ''), to = computed(() => model.value?.to || '')
const has = computed(() => !!(from.value || to.value))
const trig = ref(null)
function set(f, t) { model.value = { from: f, to: t }; open.value = false }
function clear() { model.value = { from: '', to: '' }; trig.value?.focus() }
// 触发按钮是 PopoverAnchor（不是 Trigger），reka 关闭时不会自动回焦：键盘选完 / Esc 后手动回到按钮；点外部关闭时不抢焦点（Codex / Fable 审查）
let outside = false
function refocus(e) { e.preventDefault(); if (!outside) trig.value?.focus(); outside = false }
const label = (base) => base && `${base}：${has.value ? `${from.value || '不限'} 至 ${to.value || '不限'}` : '未选择'}`
</script>

<template>
  <div :class="cn('relative inline-flex h-9 min-w-[15.5rem] max-w-full', props.class)">
    <Popover :open="open && !narrow" :modal="false" @update:open="(v) => { if (!v) open = false }">
      <PopoverAnchor as-child>
        <button ref="trig" type="button" aria-haspopup="dialog" :aria-expanded="open" v-bind="$attrs" :aria-label="label($attrs['aria-label'])"
          :class="cn('flex h-full w-full min-w-0 items-center gap-2 whitespace-nowrap rounded-md border border-input bg-transparent px-3 text-left text-sm tabular-nums shadow-xs outline-none transition-[color,box-shadow] hover:bg-accent/50 focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/[0.13] dark:hover:bg-input/[0.21]', clearable && has && 'pr-8')"
          @click="open = !open" @keydown.down.prevent="open = true">
          <CalendarDays class="size-4 shrink-0 text-muted-foreground" />
          <span v-if="has" class="flex-1">{{ from || '不限' }}<span class="px-1.5 text-muted-foreground">–</span>{{ to || '不限' }}</span>
          <span v-else class="flex-1 truncate text-muted-foreground">{{ placeholder }}</span>
        </button>
      </PopoverAnchor>
      <PopoverContent align="start" :collision-padding="12" class="z-[80] flex w-auto p-0" role="dialog" aria-label="选择日期范围" data-testid="range-pop" @open-auto-focus.prevent
        @close-auto-focus="refocus"
        @interact-outside="(e) => { if (trig && trig.contains(e.target)) e.preventDefault(); else outside = true }">
        <div v-if="presets" class="flex w-28 shrink-0 flex-col gap-0.5 border-r p-2" role="group" aria-label="快捷范围">
          <button v-for="[l, f, t] in PRESETS" :key="l" type="button" :class="cn('rounded-md px-2.5 py-1.5 text-left text-sm whitespace-nowrap text-muted-foreground transition-colors hover:bg-accent hover:text-foreground', from === f && to === t && 'bg-accent font-medium text-foreground')" @click="set(f, t)">{{ l }}</button>
          <button v-if="clearable && has" type="button" class="mt-auto rounded-md px-2.5 py-1.5 text-left text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground" @click="set('', '')">清除</button>
        </div>
        <Suspense><Panel :from="from" :to="to" :min="min" :max="max" :months="2" @select="(v) => set(v.from, v.to)" />
          <template #fallback><div class="h-[300px] w-[540px]" /></template></Suspense>
      </PopoverContent>
    </Popover>
    <Sheet v-if="narrow" :open="open" @update:open="(v) => { if (!v) open = false }">
      <SheetContent side="bottom" class="z-[80] max-h-[100dvh] gap-0 overflow-y-auto rounded-t-xl p-4 pb-[max(1rem,env(safe-area-inset-bottom))]"
        @open-auto-focus.prevent @close-auto-focus="refocus">
        <SheetHeader class="p-0 pb-3"><SheetTitle>选择日期范围</SheetTitle><SheetDescription>先点开始日，再点结束日</SheetDescription></SheetHeader>
        <div v-if="presets" class="-mx-1 flex gap-1.5 overflow-x-auto px-1 pb-1" role="group" aria-label="快捷范围">
          <button v-for="[l, f, t] in PRESETS" :key="l" type="button" :class="cn('h-8 shrink-0 rounded-full border px-3 text-sm whitespace-nowrap transition-colors hover:bg-accent', from === f && to === t && 'border-primary bg-primary/5 font-medium warm:bg-accent')" @click="set(f, t)">{{ l }}</button>
          <button v-if="clearable && has" type="button" class="h-8 shrink-0 rounded-full border px-3 text-sm text-muted-foreground hover:bg-accent" @click="set('', '')">清除</button>
        </div>
        <Suspense><Panel :from="from" :to="to" :min="min" :max="max" :months="1" class="mx-auto" @select="(v) => set(v.from, v.to)" />
          <template #fallback><div class="h-[300px]" /></template></Suspense>
      </SheetContent>
    </Sheet>
    <button v-if="clearable && has" type="button" aria-label="清除日期范围" title="清除" data-testid="range-clear"
      class="absolute top-1/2 right-1.5 -translate-y-1/2 rounded-sm p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none" @click="clear"><X class="size-3.5" /></button>
  </div>
</template>
