<script setup>
// 分页条（列表分页规范 §7.2）。页码列表：页码按钮（7 格折叠）、首页 / 末页、跳页、每页条数；
// 游标列表：最新 / 上一页 / 下一页（正序时显示「更早 / 更晚」）/ 最早 + 跳到日期。容器宽度 < 640px 折叠成两行（按容器不按屏幕）。
import { computed, ref, useTemplateRef } from 'vue'
import { useElementSize } from '@vueuse/core'
import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import DatePicker from '@/components/form/DatePicker.vue'
import { PAGE_SIZES, pagerSlots, parseJump, digitsOnly, pagerShow, todayBJ, fmtTotal } from '@/lib/listing.js'

const props = defineProps({
  list: { type: Object, required: true },        // useServerList 的返回值
  embedded: { type: Boolean, default: false },   // 详情页里的嵌入表
})
const L = props.list
const root = useTemplateRef('root')
const { width } = useElementSize(root)
const narrow = computed(() => width.value > 0 && width.value < 640)
const cursor = computed(() => L.mode === 'cursor')
const show = computed(() => pagerShow({ mode: L.mode, embedded: props.embedded, total: L.total, pages: L.pages, page: L.page, hasNext: L.hasNext, anchor: L.anchor, ascending: L.ascending }))
const slots = computed(() => pagerSlots(L.page, L.pages))
const sizeStr = computed({ get: () => String(L.pageSize), set: (v) => L.setPageSize(Number(v)) })
const jump = ref(''), editing = ref(false)
const mobileVal = computed(() => (editing.value ? jump.value : String(L.page)))
function onJumpInput(e) { jump.value = digitsOnly(e.target.value); e.target.value = jump.value }
function doJump(e) {
  const n = parseJump(jump.value, L.pages)
  if (n != null) L.goto(n)
  jump.value = ''
  e?.target?.blur?.()
}
function endEdit() { editing.value = false; jump.value = '' }
const today = todayBJ()
const anchorLabel = computed(() => (L.anchor ? L.anchor.slice(5) : ''))
function onDate(v) { L.jumpTo(v || null) }
const totalText = computed(() => fmtTotal(L.total, L.totalCapped))
const btn = 'h-10 sm:h-8 min-w-10 sm:min-w-8 px-2 tabular-nums'
</script>

<template>
  <nav v-if="show !== 'none'" ref="root" class="ui-scope flex w-full flex-wrap items-center gap-x-4 gap-y-2 text-sm text-muted-foreground"
    :class="narrow ? 'flex-col items-stretch' : 'justify-between'" aria-label="分页" data-testid="list-pager" :data-narrow="narrow || undefined">
    <!-- 信息区：共 N 条 · 每页；游标列表的 anchor / 正序标签 -->
    <div class="flex flex-wrap items-center gap-x-3 gap-y-2" :class="narrow ? 'order-2 justify-between' : ''">
      <label v-if="cursor && narrow" class="relative">
        <span class="sr-only">跳到日期</span>
        <DatePicker :model-value="L.anchor || ''" :max="today" clearable placeholder="跳到日期" aria-label="跳到日期" data-testid="pager-date" class="h-10 w-[10.5rem] text-foreground" @update:model-value="onDate" />
      </label>
      <span class="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span v-if="totalText" class="tabular-nums text-foreground/80" data-testid="pager-total">{{ totalText }}</span>
        <span v-if="cursor && L.anchor" class="inline-flex items-center gap-1 rounded-md bg-secondary px-2 py-0.5 text-xs text-secondary-foreground" data-testid="pager-anchor">
          从 {{ anchorLabel }} 起 · {{ L.ascending ? '最早在前' : '最晚在前' }}
          <button type="button" class="-mr-1 rounded p-0.5 hover:bg-accent" aria-label="清除日期和方向，回到最新" @click="L.latest()"><X class="size-3" /></button>
        </span>
        <span v-else-if="cursor && L.ascending" class="rounded-md bg-secondary px-2 py-0.5 text-xs text-secondary-foreground">最早在前</span>
        <span v-if="!embedded" class="inline-flex items-center gap-2">
          <span v-if="totalText" aria-hidden="true">·</span>每页
          <Select v-model="sizeStr">
            <SelectTrigger size="sm" class="h-10 sm:h-8 w-[4.5rem]" data-testid="pager-size" aria-label="每页条数"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem v-for="n in PAGE_SIZES" :key="n" :value="String(n)">{{ n }}</SelectItem></SelectContent>
          </Select>
        </span>
      </span>
    </div>

    <!-- 页码分页 -->
    <div v-if="!cursor && show === 'full'" class="flex items-center gap-1" :class="narrow ? 'order-1 justify-between' : ''">
      <Button v-if="!embedded" variant="ghost" size="sm" :class="btn" :disabled="!L.hasPrev" aria-label="首页" title="首页" data-testid="pager-first" @click="L.first()"><ChevronsLeft /></Button>
      <Button variant="ghost" size="sm" :class="btn" :disabled="!L.hasPrev" aria-label="上一页" title="上一页" data-testid="pager-prev" @click="L.prev()"><ChevronLeft /></Button>
      <template v-if="narrow">
        <span class="flex items-center gap-1.5 tabular-nums">
          <input v-if="!embedded" :value="mobileVal" inputmode="numeric" aria-label="跳到第几页" data-testid="pager-jump-m"
            style="width:3rem" class="h-10 shrink-0 rounded-md border border-border bg-background text-center text-foreground"
            @focus="editing = true; jump = ''" @input="onJumpInput" @keydown.enter.prevent="doJump" @blur="endEdit" />
          <span v-else class="text-foreground">{{ L.page }}</span>
          <span>/ {{ L.pages }}</span>
        </span>
      </template>
      <template v-else>
        <template v-for="(s, i) in slots" :key="i">
          <span v-if="s === '…'" class="inline-flex min-w-8 justify-center select-none" aria-hidden="true">…</span>
          <Button v-else :variant="s === L.page ? 'outline' : 'ghost'" size="sm" :class="[btn, s === L.page && 'font-semibold text-foreground border-border-strong']"
            :aria-current="s === L.page ? 'page' : undefined" :aria-label="`第 ${s} 页`" :data-testid="`pager-p${s}`" @click="L.goto(s)">{{ s }}</Button>
        </template>
      </template>
      <Button variant="ghost" size="sm" :class="btn" :disabled="!L.hasNext" aria-label="下一页" title="下一页" data-testid="pager-next" @click="L.next()"><ChevronRight /></Button>
      <Button v-if="!embedded" variant="ghost" size="sm" :class="btn" :disabled="!L.hasNext" aria-label="末页" title="末页" data-testid="pager-last" @click="L.last()"><ChevronsRight /></Button>
      <label v-if="!embedded && !narrow" class="ml-3 inline-flex items-center gap-1.5">
        跳至
        <input :value="jump" inputmode="numeric" aria-label="跳到第几页" data-testid="pager-jump"
          style="width:3.5rem" class="h-8 shrink-0 rounded-md border border-border bg-background px-2 text-center text-foreground tabular-nums"
          @input="onJumpInput" @keydown.enter.prevent="doJump" @blur="jump = ''" />
        页
      </label>
    </div>

    <!-- 游标分页 -->
    <div v-if="cursor" class="flex items-center gap-1" :class="narrow ? 'order-1 justify-between' : ''">
      <Button variant="ghost" size="sm" class="h-10 sm:h-8 px-3" :disabled="L.atLatest" data-testid="pager-latest" @click="L.latest()">最新</Button>
      <Button variant="ghost" size="sm" :class="btn" :disabled="!L.hasPrev" :aria-label="L.ascending ? '更早' : '上一页'" :title="L.ascending ? '更早' : '上一页'" data-testid="pager-prev" @click="L.prev()"><ChevronLeft /><span v-if="L.ascending">更早</span></Button>
      <Button variant="ghost" size="sm" :class="btn" :disabled="!L.hasNext" :aria-label="L.ascending ? '更晚' : '下一页'" :title="L.ascending ? '更晚' : '下一页'" data-testid="pager-next" @click="L.next()"><span v-if="L.ascending">更晚</span><ChevronRight /></Button>
      <Button v-if="!embedded" variant="ghost" size="sm" class="h-10 sm:h-8 px-3" :disabled="L.ascending && L.page === 1 && !L.anchor" data-testid="pager-oldest" @click="L.oldest()">最早</Button>
      <label v-if="!narrow" class="ml-3 inline-flex items-center gap-1.5">
        <span>跳到日期</span>
        <DatePicker :model-value="L.anchor || ''" :max="today" clearable placeholder="选择日期" aria-label="跳到日期" data-testid="pager-date" class="h-8 w-[10.5rem] text-foreground" @update:model-value="onDate" />
      </label>
    </div>
  </nav>
</template>
