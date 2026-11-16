<script setup>
// DateRangePicker 的双月范围日历（懒加载：日历和 @internationalized/date 不进首屏包）。
// 只在起止两端都选好时 emit('select', { from, to })（'YYYY-MM-DD'）；只点了起点不提交。
import { ref, computed } from 'vue'
import { parseDate, today, getLocalTimeZone } from '@internationalized/date'
import { RangeCalendarRoot, RangeCalendarGrid, RangeCalendarGridHead, RangeCalendarGridBody, RangeCalendarGridRow, RangeCalendarHeadCell, RangeCalendarCell, RangeCalendarCellTrigger, RangeCalendarPrev, RangeCalendarNext } from 'reka-ui'
import { ChevronLeft, ChevronRight } from '@lucide/vue'
import { buttonVariants } from '@/components/ui/button'
import { cn } from '@/lib/utils'

const props = defineProps({ from: String, to: String, min: String, max: String, months: { type: Number, default: 2 } })
const emit = defineEmits(['select'])
const p = (s) => { try { return s ? parseDate(s) : undefined } catch { return undefined } }
const value = computed(() => ({ start: p(props.from), end: p(props.to) }))
// 双月时右边一月是结束日（或上限 / 今天）所在月，左边是前一月
const anchor = p(props.to) || p(props.max) || p(props.from) || today(getLocalTimeZone())
const placeholder = ref(anchor.set({ day: 1 }).subtract({ months: props.months - 1 }))
function onUpdate(v) { if (v?.start && v?.end) emit('select', { from: v.start.toString(), to: v.end.toString() }) }
const NAV = cn(buttonVariants({ variant: 'ghost' }), 'size-7 p-0 text-muted-foreground hover:text-foreground')
</script>

<template>
  <RangeCalendarRoot v-slot="{ grid, weekDays }" v-model:placeholder="placeholder" :model-value="value" :min-value="p(min)" :max-value="p(max)" :number-of-months="months"
    locale="zh-CN" calendar-label="选择日期范围" :week-starts-on="1" weekday-format="narrow" fixed-weeks initial-focus prevent-deselect paged-navigation
    :class="cn('relative p-3', months === 1 && 'w-full')" data-slot="range-calendar" @update:model-value="onUpdate">
    <div class="absolute inset-x-3 top-3 flex justify-between">
      <RangeCalendarPrev :class="NAV" aria-label="上个月"><ChevronLeft class="size-4" /></RangeCalendarPrev>
      <RangeCalendarNext :class="NAV" aria-label="下个月"><ChevronRight class="size-4" /></RangeCalendarNext>
    </div>
    <div class="flex justify-center gap-5">
      <div v-for="m in grid" :key="m.value.toString()" :class="months > 1 ? 'w-[15.5rem]' : 'w-full max-w-[22rem]'">
      <div class="mb-2 flex h-7 items-center justify-center text-sm font-medium tabular-nums">{{ m.value.year }} 年 {{ m.value.month }} 月</div>
      <RangeCalendarGrid class="block w-full">
        <RangeCalendarGridHead class="block">
          <RangeCalendarGridRow class="flex">
            <RangeCalendarHeadCell v-for="d in weekDays" :key="d" class="block flex-1 pb-1 text-center text-xs font-normal text-muted-foreground">{{ d }}</RangeCalendarHeadCell>
          </RangeCalendarGridRow>
        </RangeCalendarGridHead>
        <RangeCalendarGridBody class="block">
          <RangeCalendarGridRow v-for="(week, i) in m.rows" :key="i" class="mt-0.5 flex">
            <RangeCalendarCell v-for="d in week" :key="d.toString()" :date="d" class="relative block flex-1 p-0 text-center">
              <RangeCalendarCellTrigger :day="d" :month="m.value"
                :class="cn('relative inline-flex h-8 w-full items-center justify-center rounded-md text-sm tabular-nums outline-none transition-colors hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50',
                  'data-[today]:font-semibold data-[today]:after:absolute data-[today]:after:bottom-1 data-[today]:after:size-1 data-[today]:after:rounded-full data-[today]:after:bg-primary',
                  'data-[selected]:rounded-none data-[selected]:bg-primary/10 warm:data-[selected]:bg-accent dark:data-[selected]:bg-primary/20',
                  'data-[highlighted]:rounded-none data-[highlighted]:bg-accent',
                  'data-[selection-start]:rounded-l-md data-[selection-end]:rounded-r-md data-[highlighted-start]:rounded-l-md data-[highlighted-end]:rounded-r-md',
                  '[&[data-selection-start],&[data-selection-end]]:bg-primary [&[data-selection-start],&[data-selection-end]]:text-primary-foreground [&[data-selection-start],&[data-selection-end]]:after:bg-primary-foreground',
                  'data-[outside-view]:invisible data-[disabled]:pointer-events-none data-[disabled]:text-muted-foreground data-[disabled]:opacity-40')" />
            </RangeCalendarCell>
          </RangeCalendarGridRow>
        </RangeCalendarGridBody>
      </RangeCalendarGrid>
      </div>
    </div>
  </RangeCalendarRoot>
</template>
