<script setup>
// 总览告警表（@tanstack/vue-table v9 + shadcn Table）：搜索、级别 / 状态筛选、时间 / 级别 / 持续排序、分页；
// 未确认的可就地确认，也可勾选后批量确认（父组件传 bulkAck：逐条确认、结束后刷新一次，返回失败的 id）
import { ref, computed, h, watch, nextTick } from 'vue'
import { FlexRender, useTable } from '@tanstack/vue-table'
import { Search, CirclePlus, X, TriangleAlert, Info, CircleAlert, Check, ChevronLeft, ChevronRight, ArrowUp, ArrowDown, ChevronsUpDown, Minus } from '@lucide/vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { cst, fmtDur } from '../../monitor.js'
import { duration } from '../../format.js'
import { features } from './tableFeatures.js'
import { isEventAlarm } from '@/lib/alarmKinds.js'
import ListPager from '../list/ListPager.vue'

const props = defineProps({
  ackBusy: { type: Boolean, default: undefined },   // 父组件的真实请求状态：二次确认对话框打开期间不显示「确认中…」
  selKey: { type: String, default: '' },
  alarms: { type: Array, default: () => [] }, now: Number, pending: Boolean,
  names: { type: Object, default: () => ({}) }, // 设备 code → 设备名（告警 subject 对照）
  bulkAck: Function,                            // async (alarms[]) => 失败的 id[]；返回 null = 取消（保留选中、不提示失败）
  // 告警页复用（第 5 段）：每页条数、是否显示前端级别 / 状态筛选（告警页由后端筛选）、站点列、隐藏列、默认排序（[] = 保持后端顺序）、
  // 行可点（emit select，selectedId 高亮）、总数（后端分页时的 total）
  pageSize: { type: Number, default: 8 },
  filters: { type: Boolean, default: true },
  showStation: Boolean,
  hide: { type: Array, default: () => [] },
  defaultSort: { type: Array, default: () => [{ id: 'time', desc: true }] },
  clickable: Boolean,
  selectedId: [String, Number],
  total: Number,
  // 告警页（列表分页 P2）：useServerList 实例。传了就是受控模式：搜索 / 排序 / 翻页都交给服务端，表格不再自己筛、排、切片
  server: Object,
})
const emit = defineEmits(['ack', 'select', 'edge'])
const stop = (fn) => (e) => { e.stopPropagation(); fn() }
const SEV = { critical: { t: '严重', icon: TriangleAlert, cls: 'text-destructive' }, warning: { t: '警告', icon: CircleAlert, cls: 'text-warning' }, info: { t: '提示', icon: Info, cls: 'text-muted-foreground' } }
const STATUS = { active: '进行中', unacked: '已恢复 · 未确认', acked: '已确认' }
const q = ref('')
const sevSel = ref(new Set())
const stSel = ref(new Set())
// 仍在发生的告警即使已确认也算「进行中」（确认接口不改 active），与顶栏活动告警计数一致
const statusOf = (a) => (a.active ? 'active' : a.acked ? 'acked' : 'unacked')
// 一次性事件（gateway_new_ip 等）没有「恢复」：未确认就写「未确认」
const statusText = (a, st) => (st === 'unacked' && isEventAlarm(a) ? '未确认' : STATUS[st])
const toggle = (r, k) => { const s = new Set(r.value); s.has(k) ? s.delete(k) : s.add(k); r.value = s }
const filtered = computed(() => {
  if (props.server) return props.alarms
  const k = q.value.trim().toLowerCase()
  return props.alarms.filter((a) => (!sevSel.value.size || sevSel.value.has(a.severity)) && (!stSel.value.size || stSel.value.has(statusOf(a)))
    && (!k || [a.title, a.desc, a.subject, a.rule, a.rule_name].some((x) => String(x || '').toLowerCase().includes(k))))
})
// 筛选按钮定义（sel 是 ref：放在脚本里，模板取 f.sel 时不会被自动解包）
const FILTERS = [
  { k: 'sev', label: '级别', sel: sevSel, opts: [['critical', '严重'], ['warning', '警告'], ['info', '提示']] },
  { k: 'st', label: '状态', sel: stSel, opts: [['active', '进行中'], ['unacked', '已恢复 · 未确认'], ['acked', '已确认']] },
]
const search = computed({ get: () => (props.server ? props.server.filters.q : q.value), set: (v) => { if (props.server) props.server.filters.q = v; else q.value = v } })
const dirty = computed(() => !props.server && (q.value || sevSel.value.size || stSel.value.size))
const reset = () => { q.value = ''; sevSel.value = new Set(); stSel.value = new Set() }
const durMs = (a) => {
  if (isEventAlarm(a)) return -1   // 事件没有持续时长
  if (a.duration_s != null) return a.duration_s * 1000
  const t0 = Date.parse(a.time)
  if (a.active) return (props.now || Date.now()) - t0
  return a.ended_at ? Date.parse(a.ended_at) - t0 : -1
}
// 告警页列表带 duration_s：不足 1 min 时 duration() 显示「0 min」，改用 fmtDur（秒级）
const dur = (a) => { if (isEventAlarm(a)) return '—'; if (a.duration_s != null) return fmtDur(a.duration_s); const ms = durMs(a); return ms < 0 ? '—' : duration(ms) }
const SEV_RANK = { critical: 3, warning: 2, info: 1 }
const devName = (a) => (a.subject && props.names[a.subject]) || a.subject || '—'
// 可排序表头：点一下切换升 / 降序
const sortHead = (label, right) => ({ column }) => {
  const d = column.getIsSorted()
  return h('button', { type: 'button', class: `-mx-1.5 inline-flex h-7 items-center gap-1 rounded-md px-1.5 hover:bg-accent hover:text-accent-foreground ${right ? 'float-right' : ''}`, onClick: column.getToggleSortingHandler(), 'aria-label': `按${label}排序` },
    [label, h(d === 'asc' ? ArrowUp : d === 'desc' ? ArrowDown : ChevronsUpDown, { class: `size-3.5 ${d ? '' : 'opacity-50'}` })])
}
// 受控模式表头：只开放服务端排序白名单里的列（时间倒 / 正序、严重级），带 aria-sort
const SRV = { time: ['-started_at', 'started_at'], sev: ['-severity'] }
const srvHead = (label, id) => () => {
  const s = props.server.sort, [d0, d1] = SRV[id], on = s === d0 || s === d1
  const next = id === 'time' ? (s === d0 ? d1 : d0) : on ? null : d0
  const Icon = !on ? ChevronsUpDown : s === d1 ? ArrowUp : ArrowDown
  return h('button', { type: 'button', class: '-mx-1.5 inline-flex h-7 items-center gap-1 rounded-md px-1.5 hover:bg-accent hover:text-accent-foreground', 'aria-sort': on ? (s === d1 ? 'ascending' : 'descending') : 'none',
    'aria-label': `按${label}排序`, 'data-sort': id, onClick: () => { props.server.sort = next } }, [label, h(Icon, { class: `size-3.5 ${on ? '' : 'opacity-50'}` })])
}
// 复选框：页面无 preflight、原生 checkbox 被全局样式隐掉，这里用 role=checkbox 的按钮画 shadcn 样式
const CB = 'inline-flex size-4 shrink-0 items-center justify-center rounded-[4px] border border-input align-middle shadow-xs outline-none transition-colors focus-visible:ring-3 focus-visible:ring-ring/30 disabled:cursor-not-allowed disabled:opacity-30 aria-checked:border-primary aria-checked:bg-primary aria-checked:text-primary-foreground aria-[checked=mixed]:border-primary aria-[checked=mixed]:bg-primary aria-[checked=mixed]:text-primary-foreground dark:bg-input/[0.13]'
const checkbox = (state, label, disabled, onToggle) => h('button', { type: 'button', role: 'checkbox', class: CB, 'aria-label': label, 'aria-checked': state === 'mixed' ? 'mixed' : String(!!state), disabled, onClick: stop(onToggle) },
  state === 'mixed' ? h(Minus, { class: 'size-3' }) : state ? h(Check, { class: 'size-3' }) : null)
// 自动化规则（ur_<编号>）写规则名，不把编码给人看；内置规则照旧写编码
const ruleText = (a) => (String(a.rule).startsWith('ur_') ? a.rule_name || '自定义规则' : a.rule)
const pageSel = () => table.getRowModel().rows.filter((r) => r.getCanSelect())
const columns = [
  { id: 'sel', enableSorting: false,
    header: () => { const rs = pageSel(); const n = rs.filter((r) => r.getIsSelected()).length
      return checkbox(rs.length > 0 && n === rs.length ? true : n ? 'mixed' : false, '全选本页未确认', !rs.length, () => { const on = n < rs.length; rs.forEach((r) => r.toggleSelected(on)) }) },
    cell: ({ row }) => checkbox(row.getIsSelected(), '选择', !row.getCanSelect(), () => row.toggleSelected(!row.getIsSelected())) },
  { id: 'time', header: props.server ? srvHead('时间', 'time') : sortHead('时间'), enableSorting: !props.server, sortFn: 'basic', sortDescFirst: true, accessorFn: (a) => Date.parse(a.time), cell: ({ row }) => { const a = row.original, t = cst(Date.parse(a.time))
    return h('span', { class: 'tabular-nums' }, [t.slice(5, 16), props.clickable && a.ended_at && !isEventAlarm(a) ? h('span', { class: 'block text-xs text-muted-foreground max-[600px]:ml-1 max-[600px]:inline' }, `– ${cst(Date.parse(a.ended_at)).slice(cst(Date.parse(a.ended_at)).slice(0, 10) === t.slice(0, 10) ? 11 : 5, 16)}`) : null]) } },
  { id: 'sev', header: props.server ? srvHead('级别', 'sev') : sortHead('级别'), enableSorting: !props.server, sortFn: 'basic', sortDescFirst: true, accessorFn: (a) => SEV_RANK[a.severity] || 0, cell: ({ row }) => { const s = SEV[row.original.severity] || SEV.info; return h('span', { class: 'inline-flex items-center gap-1.5' }, [h(s.icon, { class: `size-3.5 ${s.cls}` }), s.t]) } },
  { id: 'title', header: '告警', enableSorting: false, accessorFn: (a) => a.title, cell: ({ row }) => h('div', { class: 'min-w-0 whitespace-normal' }, [h('div', { class: 'font-medium' }, row.original.title), h('div', { class: 'text-xs text-muted-foreground' }, row.original.desc)]) },
  { id: 'dev', header: '设备 / 测点', enableSorting: false, cell: ({ row }) => h('div', { class: 'min-w-0 whitespace-normal' }, [h('div', devName(row.original)), row.original.rule ? h('div', { class: 'font-mono text-[11.5px] text-muted-foreground' }, ruleText(row.original)) : null]) },
  ...(props.showStation ? [{ id: 'site', header: '站点', enableSorting: false, cell: ({ row }) => h('span', { class: 'text-muted-foreground' }, row.original.station_name || '—') }] : []),
  { id: 'dur', header: props.server ? () => h('span', { class: 'float-right' }, '持续') : sortHead('持续', true), enableSorting: !props.server, sortFn: 'basic', sortDescFirst: true, accessorFn: durMs, cell: ({ row }) => h('div', { class: 'text-right tabular-nums' }, dur(row.original)) },
  { id: 'status', header: '状态', enableSorting: false, cell: ({ row }) => {
    const st = statusOf(row.original)
    if (st === 'acked') return h('span', { class: 'inline-flex h-[22px] items-center gap-1 rounded-sm border border-success/25 bg-success/12 px-2 text-xs font-medium text-success-ink' }, [h(Check, { class: 'size-3' }), STATUS.acked])
    return h('span', { class: `inline-flex h-[22px] items-center gap-1.5 rounded-sm border px-2 text-xs font-medium ${st === 'active' ? 'border-destructive/30 text-destructive' : ''}` }, [h('span', { class: `size-1.5 rounded-full ${st === 'active' ? 'bg-destructive' : 'bg-muted-foreground'}` }), statusText(row.original, st)])
  } },
  { id: 'act', header: '', enableSorting: false, cell: ({ row }) => (row.original.acked || row.original.can_ack === false ? null : h(Button, { variant: 'outline', size: 'xs', onClick: stop(() => emit('ack', row.original)) }, () => '确认')) },
].filter((c) => !props.hide.includes(c.id))
const table = useTable({
  features,
  get data() { return filtered.value },
  columns,
  getRowId: (a) => String(a.id),
  autoResetPageIndex: false, // 轮询每秒换数组，不能把翻页重置回第 1 页
  enableSortingRemoval: false, // 点表头只在升 / 降之间切换
  enableRowSelection: (row) => !row.original.acked && row.original.can_ack !== false,
  initialState: { pagination: { pageIndex: 0, pageSize: props.server ? 1000 : props.pageSize }, sorting: props.server ? [] : props.defaultSort, rowSelection: {} },
})
// selKey 变化（切站 / 切状态 / 级别 / 时间）清空勾选，避免旧勾选在切回时重新进入批量确认；普通轮询不变
watch(() => props.selKey, () => table.resetRowSelection(true))
watch(filtered, () => { if (table.store.state.pagination.pageIndex >= table.getPageCount()) table.setPageIndex(0) })
// 选中项：只算当前数据里仍未确认的（刷新后已确认 / 消失的自动剔除）
const selected = computed(() => { const sel = table.store.state.rowSelection || {}; return props.alarms.filter((a) => sel[String(a.id)] && !a.acked) })
const busy = ref(false)
const failN = ref(0)
async function ackSelected() {
  if (!props.bulkAck || busy.value) return
  busy.value = true; failN.value = 0
  try {
    const res = await props.bulkAck(selected.value)
    if (res == null) return
    const failed = new Set(res.map(String))
    failN.value = failed.size
    table.setRowSelection(Object.fromEntries([...failed].map((id) => [id, true])))
  } finally { busy.value = false }
}
// table-fixed 列宽；「告警」列吃剩余宽度。按表格容器宽度（@container，不看视口）收列：卡片窄于 920 藏「设备 / 测点」「持续」「站点」，
// 时间收窄（状态固定 136px，1280 下徽标不截断）；「确认」列 sticky 贴右（.kd-sticky-end 带底色），极窄时横向滚动只兜底、确认始终可见。< 600 视口改卡片
const WIDTH = { sel: 'w-[40px]', time: 'w-[112px] @max-[920px]:w-[96px]', sev: 'w-[76px]', dev: 'w-[150px]', site: 'w-[110px]', dur: 'w-[80px]', status: 'w-[136px]', act: 'w-[72px]' }
// 阈值 = 其余列固定宽合计 + 「告警」列至少 240px：不带站点列 666 + 240 ≈ 920；带站点列再加 110 ≈ 1040
const HIDE = { dev: '@max-[920px]:hidden', dur: '@max-[920px]:hidden', site: '@max-[1040px]:hidden', act: 'kd-sticky-end' }
const rowCls = (row) => [row.original.acked && 'text-muted-foreground', props.clickable && 'cursor-pointer', props.clickable && String(row.original.id) === String(props.selectedId) && 'bg-muted/70 hover:bg-muted/70']
const pick = (row) => props.clickable && emit('select', row.original)
// ↑↓：焦点在列表行上时切换上一条 / 下一条（选中 + 焦点跟过去）；到本页头尾自动翻页
function step(e, d) {
  if (!props.clickable || e.target !== e.currentTarget) return   // 行内按钮 / 复选框上的方向键不接管
  e.preventDefault()
  const rows = table.getRowModel().rows
  // 以当前焦点行为起点（Tab 到别的行再按 ↓ 从那行往下），找不到再退回选中行
  let i = rows.findIndex((r) => r.id === e.currentTarget?.dataset.rowId)
  if (i < 0) i = rows.findIndex((r) => String(r.original.id) === String(props.selectedId))
  let j = i + d
  if (props.server && (j < 0 || j >= rows.length)) { emit('edge', d); return }   // 受控模式：到本页头尾由父组件翻服务端页
  if (j < 0 && table.getCanPreviousPage()) { table.previousPage(); j = table.getRowModel().rows.length - 1 }
  else if (j >= rows.length && table.getCanNextPage()) { table.nextPage(); j = 0 }
  const next = table.getRowModel().rows[Math.max(0, Math.min(j, table.getRowModel().rows.length - 1))]
  if (!next) return
  emit('select', next.original)
  const box = e.currentTarget?.closest('[data-alarm-rows]')
  nextTick(() => box?.querySelector(`[data-row-id="${CSS.escape(next.id)}"]`)?.focus({ preventScroll: false }))
}
const cellOf = (row, id) => row.getVisibleCells().find((c) => c.column.id === id)
</script>

<template>
  <div>
    <div class="mb-3 flex flex-wrap items-center gap-2">
      <slot name="toolbar" />
      <div class="relative w-[260px] max-[600px]:w-full">
        <Search class="pointer-events-none absolute left-2.5 top-2 size-4 text-muted-foreground" />
        <input v-model="search" type="search" placeholder="搜索告警、测点或设备…" aria-label="搜索告警"
               class="h-8 w-full rounded-md border border-input bg-transparent pl-8 pr-2 text-[13px] shadow-xs outline-none transition-[color,box-shadow] placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/30 dark:bg-input/[0.13]" />
      </div>
      <!-- 非模态：模态菜单会给 body 加 overflow:hidden，而 base.css 里 html,body{height:100%} + html{overflow-x:clip} 让 body 自己裁成一屏高，页面被甩回顶部、菜单跑出视口 -->
      <DropdownMenu v-for="f in (filters ? FILTERS : [])" :key="f.k" :modal="false">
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
      <span v-if="failN" class="ml-auto text-[13px] text-destructive" role="status">{{ failN }} 条确认失败，已保留选中</span>
      <Button v-if="selected.length && bulkAck" size="sm" :class="!failN && 'ml-auto'" :disabled="busy" @click="ackSelected"><Check />{{ (ackBusy ?? busy) ? '确认中…' : `确认所选 ${selected.length} 条` }}</Button>
    </div>
    <!-- @container：列按卡片宽度收；Table 自带 overflow-auto 容器只做极窄时的兜底横滚 -->
    <div class="@container overflow-hidden rounded-lg border max-[600px]:hidden">
      <Table class="table-fixed min-w-[520px]">
        <TableHeader>
          <TableRow v-for="hg in table.getHeaderGroups()" :key="hg.id">
            <TableHead v-for="header in hg.headers" :key="header.id" :class="['h-10 text-[13px] text-muted-foreground', WIDTH[header.column.id], HIDE[header.column.id]]">
              <FlexRender v-if="!header.isPlaceholder" :header="header" />
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody data-alarm-rows>
          <template v-if="table.getRowModel().rows.length">
            <TableRow v-for="row in table.getRowModel().rows" :key="row.id" :data-state="row.getIsSelected() ? 'selected' : undefined" :class="rowCls(row)"
                      :data-row-id="row.id"
                      :tabindex="clickable ? 0 : undefined" :aria-current="clickable && String(row.original.id) === String(selectedId) ? 'true' : undefined" @click="pick(row)" @keydown.enter="pick(row)" @keydown.up="step($event, -1)" @keydown.down="step($event, 1)">
              <TableCell v-for="cell in row.getVisibleCells()" :key="cell.id" :class="['h-11 py-1.5 text-[13px]', HIDE[cell.column.id]]"><FlexRender :cell="cell" /></TableCell>
            </TableRow>
          </template>
          <TableRow v-else>
            <TableCell :colspan="columns.length" class="h-20 text-center text-muted-foreground"><slot name="empty">{{ pending && !alarms.length ? '等待接入' : alarms.length ? '没有符合筛选条件的告警' : '暂无告警' }}</slot></TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>
    <!-- < 600：卡片（标题 / 说明、时间 · 级别 · 设备、状态 + 确认），不横向裁切 -->
    <ul data-alarm-rows class="hidden divide-y rounded-lg border max-[600px]:block">
      <li v-for="row in table.getRowModel().rows" :key="row.id" :data-row-id="row.id" class="flex gap-2.5 px-3 py-2.5 text-[13px]" :class="rowCls(row)" :tabindex="clickable ? 0 : undefined"
          :aria-current="clickable && String(row.original.id) === String(selectedId) ? 'true' : undefined" @click="pick(row)" @keydown.enter="pick(row)" @keydown.up="step($event, -1)" @keydown.down="step($event, 1)">
        <FlexRender v-if="cellOf(row, 'sel')" :render="cellOf(row, 'sel').column.columnDef.cell" :props="cellOf(row, 'sel').getContext()" />
        <div class="min-w-0 flex-1">
          <FlexRender v-if="cellOf(row, 'title')" :render="cellOf(row, 'title').column.columnDef.cell" :props="cellOf(row, 'title').getContext()" />
          <div class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
            <FlexRender v-if="cellOf(row, 'time')" :render="cellOf(row, 'time').column.columnDef.cell" :props="cellOf(row, 'time').getContext()" /><span>·</span>
            <FlexRender v-if="cellOf(row, 'sev')" :render="cellOf(row, 'sev').column.columnDef.cell" :props="cellOf(row, 'sev').getContext()" /><span>·</span>
            <span>{{ showStation ? row.original.station_name : devName(row.original) }}</span><span>· {{ dur(row.original) }}</span>
          </div>
          <div class="mt-1.5 flex items-center justify-between gap-2">
            <FlexRender v-if="cellOf(row, 'status')" :render="cellOf(row, 'status').column.columnDef.cell" :props="cellOf(row, 'status').getContext()" />
            <FlexRender v-if="cellOf(row, 'act')" :render="cellOf(row, 'act').column.columnDef.cell" :props="cellOf(row, 'act').getContext()" />
          </div>
        </div>
      </li>
      <li v-if="!table.getRowModel().rows.length" class="px-3 py-6 text-center text-[13px] text-muted-foreground"><slot name="empty">{{ pending && !alarms.length ? '等待接入' : alarms.length ? '没有符合筛选条件的告警' : '暂无告警' }}</slot></li>
    </ul>
    <ListPager v-if="server" :list="server" class="mt-3" />
    <div v-else class="mt-3 flex items-center gap-4 text-[13px]">
      <span class="mr-auto text-muted-foreground">{{ dirty ? `筛选后 ${filtered.length} 条 / ` : '' }}共 {{ total ?? alarms.length }} 条</span>
      <span class="text-muted-foreground max-[600px]:hidden">每页 {{ pageSize }} 条</span>
      <span>第 {{ table.store.state.pagination.pageIndex + 1 }} / {{ Math.max(1, table.getPageCount()) }} 页</span>
      <span class="flex gap-1.5">
        <Button variant="outline" size="icon-xs" class="size-7" aria-label="上一页" :disabled="!table.getCanPreviousPage()" @click="table.previousPage()"><ChevronLeft /></Button>
        <Button variant="outline" size="icon-xs" class="size-7" aria-label="下一页" :disabled="!table.getCanNextPage()" @click="table.nextPage()"><ChevronRight /></Button>
      </span>
    </div>
  </div>
</template>
