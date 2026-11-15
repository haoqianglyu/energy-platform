<script setup>
// 统一的时间范围选择（总览曲线、设备侧栏、历史曲线共用）：10 min / 1 h / 24 h / 7 天 / 30 天 + 自定义；
// quick = true 时另有 今天 / 昨天 / 本周 / 本月（历史曲线页）。v-model = { key, start?, end? }（ms，北京时间理解输入框）。
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/popover'
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from '@/components/ui/sheet'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import { RANGE_OPTS, SHORT_OPTS, QUICK_OPTS, quickRange, inputToMs, msToInput } from '../ranges.js'

const props = defineProps({ modelValue: { type: Object, required: true }, quick: Boolean, compact: Boolean, inline: Boolean })
const emit = defineEmits(['update:modelValue'])
const open = ref(false)
const from = ref(''), to = ref('')
const errMsg = ref('')
// < 1100（手机 / 平板）自定义范围用底部 Sheet，桌面仍是非模态 Popover
const narrowMq = window.matchMedia('(max-width:1099.98px)')
const narrow = ref(narrowMq.matches)
const onMq = (e) => { narrow.value = e.matches }
onMounted(() => narrowMq.addEventListener('change', onMq))
onBeforeUnmount(() => narrowMq.removeEventListener('change', onMq))
const SEG = 'inline-flex h-full items-center rounded-md px-2 text-[12.5px] font-medium whitespace-nowrap transition-colors'
const SEG_ON = 'bg-background text-foreground shadow-sm dark:bg-input/30'

function pick(key) {
  if (key === 'custom') {
    open.value = !open.value
    if (!from.value) { const now = Date.now(); to.value = msToInput(now); from.value = msToInput(now - 86400e3) }
    return
  }
  open.value = false
  const q = quickRange(key)
  emit('update:modelValue', q ? { key, ...q } : { key })
}
function apply() {
  const s = inputToMs(from.value), e = inputToMs(to.value)
  if (!s || !e || e <= s) { errMsg.value = '结束时间要晚于开始时间'; return }
  if (e - s > 90 * 86400e3) { errMsg.value = '最长 90 天'; return }
  errMsg.value = ''
  open.value = false
  emit('update:modelValue', { key: 'custom', start: s, end: e })
}
watch(() => props.modelValue, (v) => { if (v.key === 'custom' && v.start) { from.value = msToInput(v.start); to.value = msToInput(v.end) } }, { immediate: true })
</script>

<template>
  <!-- 根 class .kd-range（原 .rp）；分段与实时 / 告警页同一写法，自定义范围桌面用 shadcn Popover（非模态，不锁滚动），< 1100 用底部 Sheet -->
  <div :class="cn('kd-range ui-scope relative ml-auto inline-flex max-w-full', inline && 'flex-col items-stretch gap-2')">
    <Popover :open="open && !narrow && !inline" :modal="false" @update:open="(v) => { if (!v) open = false }">
      <PopoverAnchor as-child>
        <span class="inline-flex min-h-8 max-w-full flex-wrap items-center rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="时间范围">
          <button v-for="[k, l] in (compact ? SHORT_OPTS : RANGE_OPTS)" :key="k" type="button" :class="cn(SEG, 'h-[26px]', modelValue.key === k ? SEG_ON : 'hover:text-foreground')" :aria-pressed="modelValue.key === k" @click="pick(k)">{{ compact ? l : l.replace(' 小时', ' h').replace(' 分钟', ' min') }}</button>
          <button v-for="[k, l] in (quick ? QUICK_OPTS : [])" :key="k" type="button" :class="cn(SEG, 'h-[26px]', modelValue.key === k ? SEG_ON : 'hover:text-foreground')" :aria-pressed="modelValue.key === k" @click="pick(k)">{{ l }}</button>
          <button type="button" :class="cn(SEG, 'h-[26px]', modelValue.key === 'custom' ? SEG_ON : 'hover:text-foreground')" :aria-expanded="open" aria-haspopup="dialog" @click="pick('custom')">自定义</button>
        </span>
      </PopoverAnchor>
      <PopoverContent align="end" :collision-padding="12" class="ui-scope z-[70] flex w-[min(300px,calc(100vw-24px))] flex-col gap-2.5 p-3" role="dialog" aria-label="自定义时间范围" @interact-outside="(e) => e.target?.closest?.('.kd-range') && e.preventDefault()">
        <label class="flex items-center gap-2 text-xs text-muted-foreground">从 <Input v-model="from" type="datetime-local" class="h-8 flex-1 font-mono text-base tabular-nums sm:text-xs" /></label>
        <label class="flex items-center gap-2 text-xs text-muted-foreground">到 <Input v-model="to" type="datetime-local" class="h-8 flex-1 font-mono text-base tabular-nums sm:text-xs" /></label>
        <p v-if="errMsg" class="text-xs text-destructive" role="alert">{{ errMsg }}</p>
        <div class="flex items-center gap-1.5"><span class="mr-auto text-xs text-muted-foreground">北京时间 · 最长 90 天</span>
          <Button variant="ghost" size="sm" @click="open = false">取消</Button><Button size="sm" @click="apply">确定</Button></div>
      </PopoverContent>
    </Popover>
    <!-- inline：在容器内原地展开（设备抽屉里用，避免弹层溢出抽屉） -->
    <div v-if="inline && open" class="flex flex-col gap-2.5 rounded-lg border bg-muted/40 p-3" role="group" aria-label="自定义时间范围">
      <label class="flex items-center gap-2 text-xs text-muted-foreground">从 <Input v-model="from" type="datetime-local" class="h-8 min-w-0 flex-1 font-mono text-base tabular-nums sm:text-xs" /></label>
      <label class="flex items-center gap-2 text-xs text-muted-foreground">到 <Input v-model="to" type="datetime-local" class="h-8 min-w-0 flex-1 font-mono text-base tabular-nums sm:text-xs" /></label>
      <p v-if="errMsg" class="text-xs text-destructive" role="alert">{{ errMsg }}</p>
      <div class="flex items-center gap-1.5"><span class="mr-auto text-xs text-muted-foreground">北京时间 · 最长 90 天</span>
        <Button variant="ghost" size="sm" @click="open = false">取消</Button><Button size="sm" @click="apply">确定</Button></div>
    </div>
    <Sheet v-if="narrow && !inline" :open="open" @update:open="(v) => { if (!v) open = false }">
      <SheetContent side="bottom" class="ui-scope z-[70] gap-0 rounded-t-xl p-4 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <SheetHeader class="p-0 pb-3"><SheetTitle>自定义时间范围</SheetTitle><SheetDescription>北京时间 · 最长 90 天</SheetDescription></SheetHeader>
        <div class="flex flex-col gap-3">
          <label class="flex items-center gap-2 text-sm text-muted-foreground">从 <Input v-model="from" type="datetime-local" class="h-10 flex-1 font-mono text-base tabular-nums" /></label>
          <label class="flex items-center gap-2 text-sm text-muted-foreground">到 <Input v-model="to" type="datetime-local" class="h-10 flex-1 font-mono text-base tabular-nums" /></label>
          <p v-if="errMsg" class="text-xs text-destructive" role="alert">{{ errMsg }}</p>
          <div class="grid grid-cols-2 gap-2 pt-1"><Button variant="outline" class="h-10" @click="open = false">取消</Button><Button class="h-10" @click="apply">确定</Button></div>
        </div>
      </SheetContent>
    </Sheet>
  </div>
</template>
