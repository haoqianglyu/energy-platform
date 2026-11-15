<script setup>
// 总览告警表（@tanstack/vue-table v9 + shadcn Table）：搜索、级别 / 状态筛选、分页；未确认的可就地确认
import { ref, computed, h, watch } from 'vue'
import { FlexRender, useTable } from '@tanstack/vue-table'
import { Search, CirclePlus, X, TriangleAlert, Info, CircleAlert, Check, ChevronLeft, ChevronRight } from '@lucide/vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { cst } from '../../monitor.js'
import { duration } from '../../format.js'
import { features } from './tableFeatures.js'

const props = defineProps({ alarms: { type: Array, default: () => [] }, now: Number, pending: Boolean })
const emit = defineEmits(['ack'])
const SEV = { critical: { t: '严重', icon: TriangleAlert, cls: 'text-destructive' }, warning: { t: '警告', icon: CircleAlert, cls: 'text-warning' }, info: { t: '提示', icon: Info, cls: 'text-muted-foreground' } }
const STATUS = { active: '进行中', unacked: '已恢复 · 未确认', acked: '已确认' }
const q = ref('')
const sevSel = ref(new Set())
const stSel = ref(new Set())
const statusOf = (a) => (a.acked ? 'acked' : a.active ? 'active' : 'unacked')
const toggle = (r, k) => { const s = new Set(r.value); s.has(k) ? s.delete(k) : s.add(k); r.value = s }
const filtered = computed(() => {
  const k = q.value.trim().toLowerCase()
  return props.alarms.filter((a) => (!sevSel.value.size || sevSel.value.has(a.severity)) && (!stSel.value.size || stSel.value.has(statusOf(a)))
    && (!k || [a.title, a.desc, a.subject, a.rule].some((x) => String(x || '').toLowerCase().includes(k))))
})
// 筛选按钮定义（sel 是 ref：放在脚本里，模板取 f.sel 时不会被自动解包）
const FILTERS = [
  { k: 'sev', label: '级别', sel: sevSel, opts: [['critical', '严重'], ['warning', '警告'], ['info', '提示']] },
  { k: 'st', label: '状态', sel: stSel, opts: [['active', '进行中'], ['unacked', '已恢复 · 未确认'], ['acked', '已确认']] },
]
const dirty = computed(() => q.value || sevSel.value.size || stSel.value.size)
const reset = () => { q.value = ''; sevSel.value = new Set(); stSel.value = new Set() }
const dur = (a) => {
  const t0 = Date.parse(a.time)
  if (a.active) return `${duration((props.now || Date.now()) - t0)}`
  return a.ended_at ? duration(Date.parse(a.ended_at) - t0) : '—'
}
const columns = [
  { id: 'time', header: '时间', accessorFn: (a) => a.time, cell: ({ row }) => h('span', { class: 'tabular-nums' }, cst(Date.parse(row.original.time)).slice(5, 16)) },
  { id: 'sev', header: '级别', accessorFn: (a) => a.severity, cell: ({ row }) => { const s = SEV[row.original.severity] || SEV.info; return h('span', { class: 'inline-flex items-center gap-1.5' }, [h(s.icon, { class: `size-3.5 ${s.cls}` }), s.t]) } },
  { id: 'title', header: '告警', accessorFn: (a) => a.title, cell: ({ row }) => h('div', { class: 'min-w-0 whitespace-normal' }, [h('div', { class: 'font-medium' }, row.original.title), h('div', { class: 'text-xs text-muted-foreground' }, row.original.desc)]) },
  { id: 'dur', header: () => h('div', { class: 'text-right' }, '持续'), cell: ({ row }) => h('div', { class: 'text-right tabular-nums' }, dur(row.original)) },
  { id: 'status', header: '状态', cell: ({ row }) => {
    const st = statusOf(row.original)
    if (st === 'acked') return h('span', { class: 'inline-flex h-[22px] items-center gap-1 rounded-sm border border-success/25 bg-success/12 px-2 text-xs font-medium text-success' }, [h(Check, { class: 'size-3' }), STATUS.acked])
    return h('span', { class: `inline-flex h-[22px] items-center gap-1.5 rounded-sm border px-2 text-xs font-medium ${st === 'active' ? 'border-destructive/30 text-destructive' : ''}` }, [h('span', { class: `size-1.5 rounded-full ${st === 'active' ? 'bg-destructive' : 'bg-muted-foreground'}` }), STATUS[st]])
  } },
  { id: 'act', header: '', cell: ({ row }) => (row.original.acked ? null : h(Button, { variant: 'outline', size: 'xs', onClick: () => emit('ack', row.original) }, () => '确认')) },
]
const table = useTable({
  features,
  get data() { return filtered.value },
  columns,
  initialState: { pagination: { pageIndex: 0, pageSize: 8 } },
})
watch(filtered, () => { if (table.store.state.pagination.pageIndex >= table.getPageCount()) table.setPageIndex(0) })
const WIDTH = { time: 'w-[120px]', sev: 'w-[84px]', dur: 'w-[110px]', status: 'w-[150px]', act: 'w-[72px]' }
</script>

<template>
  <div>
    <div class="mb-3 flex flex-wrap items-center gap-2">
      <div class="relative w-[260px] max-[600px]:w-full">
        <Search class="pointer-events-none absolute left-2.5 top-2 size-4 text-muted-foreground" />
        <input v-model="q" type="search" placeholder="搜索告警、测点或设备…" aria-label="搜索告警"
               class="h-8 w-full rounded-md border border-input bg-transparent pl-8 pr-2 text-[13px] shadow-xs outline-none transition-[color,box-shadow] placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/30 dark:bg-input/30" />
      </div>
      <DropdownMenu v-for="f in FILTERS" :key="f.k">
        <DropdownMenuTrigger as-child>
          <Button variant="outline" size="sm" class="border-dashed"><CirclePlus />{{ f.label }}
            <template v-if="f.sel.value.size"><span class="mx-0.5 h-4 w-px bg-border" />
              <span v-for="[k, l] in f.opts.filter(([k]) => f.sel.value.has(k))" :key="k" class="rounded-sm bg-secondary px-1.5 text-xs font-normal">{{ l }}</span></template>
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" class="w-44">
          <DropdownMenuCheckboxItem v-for="[k, l] in f.opts" :key="k" :model-value="f.sel.value.has(k)" @select.prevent="toggle(f.sel, k)">{{ l }}</DropdownMenuCheckboxItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Button v-if="dirty" variant="ghost" size="sm" @click="reset">重置<X /></Button>
    </div>
    <div class="overflow-hidden rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow v-for="hg in table.getHeaderGroups()" :key="hg.id">
            <TableHead v-for="header in hg.headers" :key="header.id" :class="['h-10 text-[13px] text-muted-foreground', WIDTH[header.column.id]]">
              <FlexRender v-if="!header.isPlaceholder" :header="header" />
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="table.getRowModel().rows.length">
            <TableRow v-for="row in table.getRowModel().rows" :key="row.id" :class="row.original.acked && 'text-muted-foreground'">
              <TableCell v-for="cell in row.getVisibleCells()" :key="cell.id" class="h-11 py-1.5 text-[13px]"><FlexRender :cell="cell" /></TableCell>
            </TableRow>
          </template>
          <TableRow v-else>
            <TableCell :colspan="columns.length" class="h-20 text-center text-muted-foreground">{{ pending && !alarms.length ? '等待接入' : alarms.length ? '没有符合筛选条件的告警' : '暂无告警' }}</TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>
    <div class="mt-3 flex items-center gap-4 text-[13px]">
      <span class="mr-auto text-muted-foreground">{{ dirty ? `筛选后 ${filtered.length} 条 / ` : '' }}共 {{ alarms.length }} 条</span>
      <span class="text-muted-foreground">每页 8 条</span>
      <span>第 {{ table.store.state.pagination.pageIndex + 1 }} / {{ Math.max(1, table.getPageCount()) }} 页</span>
      <span class="flex gap-1.5">
        <Button variant="outline" size="icon-xs" class="size-7" aria-label="上一页" :disabled="!table.getCanPreviousPage()" @click="table.previousPage()"><ChevronLeft /></Button>
        <Button variant="outline" size="icon-xs" class="size-7" aria-label="下一页" :disabled="!table.getCanNextPage()" @click="table.nextPage()"><ChevronRight /></Button>
      </span>
    </div>
  </div>
</template>
