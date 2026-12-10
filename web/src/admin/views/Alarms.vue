<script setup>
// 告警中心列表（二期第 18 段 PR-H，方案 s18-design §1.3，只读）：页签 + 搜索 + 项目 + 级别，桌面表格 / 手机卡片，写法同网关状态页。
// 游标分页（GET /api/admin/alarms），默认排序是后端的 active（触发中置顶）；筛选进地址栏，默认值不写。
// 页签上的数来自 alarm-counts（本人全部范围），不跟项目 / 级别 / 搜索走，所以有这些筛选时隐藏，只看分页条的「共 N 条」。
// 列表里没有任何写按钮；处置在详情里（PR-J），本人写成功后（alarmWrites 变了）刷新列表当前页（list.reload 按当前页的游标重取）。点一行打开抽屉（?open=<id>，PR-I）。
// 抽屉留住当前这一条（§1.4）：useListDrawer 只在 all 里找 ?open= 的对象、找不到就关；这里传「当前页的行 + 留住的这一条」，
// 这一条从列表里消失（筛选变了、被别人关闭、轮询刷新）时抽屉不关，用户自己关才放掉。上一条 / 下一条（前后链）也走留住的这一条。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, watch, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { Search, X, RotateCw } from '@lucide/vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import AlarmPanel from '../components/drawer/AlarmPanel.vue'
import { useListDrawer } from '../drawer.js'
import Combobox from '@/components/form/Combobox.vue'
import SortHead from '../components/SortHead.vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { api, errText } from '../api.js'
import { can } from '../me.js'
import { counts, refreshAlarmCounts, alarmWrites } from '../alarmCounts.js'
import { tabsFor, effectiveTab, tabParams, DEFAULT_TAB, SEVERITY, SEV_TONE, dur, rowMarks, personName } from '../alarms.js'
import { cst } from '../../monitor.js'
import { pagerShow, fmtTotal } from '@/lib/listing.js'
import { isEventAlarm, conditionText } from '@/lib/alarmKinds.js'

const router = useRouter(), route = useRoute()
const canWrite = computed(() => can('alarms', 'rw'))
const tabs = computed(() => tabsFor(canWrite.value))
const list = useServerList({ mode: 'cursor', url: true, router, route, pageSize: 20, debounce: { q: 300 }, poll: 60000,
  filters: { tab: DEFAULT_TAB, q: '', station_id: '', severity: '' },
  sort: null, timeSort: { desc: '-started_at', asc: 'started_at' }, anchorDir: 'desc',
  fetch: ({ tab, ...p }, { signal }) => api.alarms({ ...p, ...tabParams(tab, canWrite.value) }, { signal }) })
const tab = computed(() => effectiveTab(list.filters.tab, canWrite.value))
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const kept = ref([])   // 留住的：平时就是当前这一条；前后链换条的那一瞬间是「旧的 + 新的占位」，地址还没变时旧的仍在 all 里
const all = computed(() => { const r = rows.value || [], ids = new Set(r.map((x) => String(x.id))); return [...r, ...kept.value.filter((k) => !ids.has(String(k.id)))] })
const { openId, current: cur, open: openRow, close: closeRow, step, rowAttrs, narrow } = useListDrawer(rows, { all })
watch(cur, (c) => { if (c) kept.value = [c] })
watch(openId, (v) => { if (v == null) kept.value = [] })
// 前后链指向的那条多半不在当前页：先追加一个只有 id 的占位（正文按 id 取详情），再换地址；旧的那条等地址变了（cur 换了）才放掉，
// 所以连着点两次「上一条」（两条都不在列表里）抽屉也不会先关再开
const goto = (id) => { if (!all.value.some((x) => String(x.id) === id)) kept.value = [...kept.value, { id }]; openRow(id) }
const loadErr = computed(() => (list.error ? `加载失败（${errText(list.error)}）` : ''))
const stations = ref([])
onMounted(() => { api.stations().then((s) => { stations.value = s }).catch(() => {}) })
const projOpts = computed(() => stations.value.map((s) => ({ value: String(s.id), label: s.name, hint: s.code })))
const ALL = '__all'
const sev = computed({ get: () => list.filters.severity || ALL, set: (v) => { list.filters.severity = v === ALL ? '' : v } })
const anyFilter = computed(() => !!(list.filters.q || list.filters.station_id || list.filters.severity))
const resetFilters = () => Object.assign(list.filters, { q: '', station_id: '', severity: '' })
// 页签数：没有筛选、计数取到了才显示
const tabCount = (t) => (t.count && !anyFilter.value && counts.value ? counts.value[t.count] ?? null : null)
const reload = () => { list.reload(); refreshAlarmCounts() }
watch(alarmWrites, () => list.reload())
const EMPTY = { open: '没有未处理的告警', active: '没有正在触发的告警', unacked: '没有未确认的告警', mine: '没有指派给你的未处理告警', suppressed: '没有维护窗口内触发的告警', all: '还没有告警' }
const emptyText = computed(() => loadErr.value || (anyFilter.value ? '没有符合条件的告警' : EMPTY[tab.value]))
const stateText = (a) => conditionText(a)
// 时长一栏：一次性事件（99zi）写「发生于 <时间>」，其余写持续时长
const durText = (a) => (isEventAlarm(a) ? `发生于 ${shortTime(a.started_at)}` : dur(a.duration_s))
// 开始时间：今年的省掉年份（MM-DD HH:mm），往年的带年份
const shortTime = (t) => { const s = cst(t); return s.startsWith(cst(Date.now()).slice(0, 5)) ? s.slice(5, 16) : s.slice(0, 16) }
// 有筛选时页签数隐藏、总数看分页条；只有一页时分页条不出，总数写在列表下面
const pagerHidden = computed(() => pagerShow({ mode: list.mode, total: list.total, pages: list.pages, page: list.page, hasNext: list.hasNext, anchor: list.anchor, ascending: list.ascending }) === 'none')
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="alarms-page">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />告警中心</h1>
        <p class="mt-1 max-w-3xl text-sm text-muted-foreground">你负责的项目上的告警。未处理 = 还没关闭的，维护窗口里触发的不算；已经在触发时开了维护窗口的，仍算未处理，标「维护中」。</p>
      </div>
      <Button variant="outline" size="sm" class="h-9" :disabled="list.loading" data-testid="alarms-refresh" @click="reload"><RotateCw :class="list.loading && 'animate-spin'" />刷新</Button>
    </div>

    <div class="flex flex-col gap-2">
      <div class="-mx-4 overflow-x-auto px-4 md:mx-0 md:px-0">
        <div class="inline-flex h-9 items-center rounded-md border p-0.5" role="tablist" aria-label="按处置状态筛选">
          <button v-for="t in tabs" :key="t.key" type="button" role="tab" :aria-selected="tab === t.key" :data-testid="`alarm-tab-${t.key}`"
            class="h-full shrink-0 rounded-[5px] px-2.5 text-sm whitespace-nowrap transition-colors" :class="tab === t.key ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground hover:text-foreground'" @click="list.filters.tab = t.key">
            {{ t.label }}<span v-if="tabCount(t) != null" class="ml-1 text-xs tabular-nums opacity-70" :data-testid="`alarm-tab-n-${t.key}`">{{ tabCount(t) }}</span>
          </button>
        </div>
      </div>
      <div class="grid grid-cols-2 items-center gap-2 sm:flex sm:flex-wrap">
        <div class="relative col-span-2 w-full sm:w-72">
          <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input v-model="list.filters.q" placeholder="搜索告警标题或对象…" class="pl-8" data-testid="alarm-search" />
        </div>
        <Combobox v-model="list.filters.station_id" :options="projOpts" placeholder="全部项目" search-placeholder="搜索项目或站码…" clear-text="全部项目" empty="没有匹配的项目" class="h-9 w-full border-dashed sm:w-48" data-testid="facet-project" />
        <Select v-model="sev">
          <SelectTrigger class="w-full sm:w-28" data-testid="alarm-severity"><SelectValue placeholder="级别" /></SelectTrigger>
          <SelectContent><SelectItem :value="ALL">全部级别</SelectItem><SelectItem v-for="(t, k) in SEVERITY" :key="k" :value="k">{{ t }}</SelectItem></SelectContent>
        </Select>
        <Button v-if="anyFilter" variant="ghost" size="sm" class="col-span-2 h-9 sm:col-span-1" data-testid="alarm-reset" @click="resetFilters">重置<X /></Button>
      </div>
    </div>

    <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="alarm-cards">
      <template v-if="!rows"><div v-for="i in 3" :key="i" class="p-4"><Skeleton class="h-12 w-full" /></div></template>
      <div v-for="a in rows" v-else :key="a.id" v-bind="rowAttrs(a)" role="button" class="flex cursor-pointer flex-col gap-1.5 p-4 text-sm hover:bg-muted/50" :class="a.in_maintenance && 'opacity-60'" :data-maint="a.in_maintenance || undefined" :data-testid="`alarm-card-${a.id}`">
        <div class="flex items-start justify-between gap-3">
          <span class="min-w-0 font-medium">{{ a.title }}</span>
          <span class="ac-badge shrink-0" :data-ac="SEV_TONE[a.severity]">{{ SEVERITY[a.severity] }}</span>
        </div>
        <div class="text-xs text-muted-foreground">{{ a.station_name || a.station_code }}<template v-if="a.subject"> · {{ a.subject }}</template></div>
        <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
          <span :class="a.active && 'font-medium text-destructive'">{{ stateText(a) }} {{ durText(a) }}</span>
          <span class="tabular-nums">{{ shortTime(a.started_at) }}</span>
          <span>{{ a.acked ? '已确认' : '未确认' }}</span>
          <span v-if="personName(a.assignee)">负责人 {{ personName(a.assignee) }}<span v-if="a.assignee_lost" class="ml-1 opacity-70">（已不在本项目）</span></span>
        </div>
        <div v-if="rowMarks(a).length" class="flex flex-wrap gap-1.5">
          <span v-for="m in rowMarks(a)" :key="m.key" class="ac-badge" data-ac="none" :data-testid="`mark-${m.key}`">{{ m.text }}</span>
        </div>
      </div>
      <div v-if="rows && !rows.length" class="p-8 text-center text-sm text-muted-foreground">{{ emptyText }}</div>
    </div>

    <div class="hidden overflow-x-auto rounded-lg border md:block">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>级别</TableHead><TableHead class="min-w-56">告警</TableHead><TableHead>项目</TableHead><TableHead>状态</TableHead>
            <TableHead><SortHead :list="list" field="started_at" label="开始时间" first="desc" /></TableHead><TableHead>确认</TableHead><TableHead>负责人</TableHead><TableHead class="min-w-24">标记</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 4" :key="i"><TableCell :colspan="8"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="a in rows" v-else :key="a.id" v-bind="rowAttrs(a)" class="cursor-pointer" :class="a.in_maintenance && 'opacity-60'" :data-maint="a.in_maintenance || undefined" :data-testid="`alarm-row-${a.id}`">
            <TableCell><span class="ac-badge" :data-ac="SEV_TONE[a.severity]">{{ SEVERITY[a.severity] }}</span></TableCell>
            <TableCell class="max-w-xs"><div class="font-medium">{{ a.title }}</div><div class="truncate text-xs text-muted-foreground" :title="a.desc">{{ a.desc }}</div></TableCell>
            <TableCell><div>{{ a.station_name || a.station_code }}</div><div class="text-xs text-muted-foreground">{{ a.station_code }}</div></TableCell>
            <TableCell class="whitespace-nowrap"><div :class="a.active && 'font-medium text-destructive'">{{ stateText(a) }}</div><div class="text-xs text-muted-foreground">{{ durText(a) }}</div></TableCell>
            <TableCell class="whitespace-nowrap tabular-nums" :title="cst(a.started_at)">{{ shortTime(a.started_at) }}</TableCell>
            <TableCell><template v-if="a.acked"><div class="whitespace-nowrap">已确认</div><div v-if="a.acked_by" class="text-xs text-muted-foreground">{{ a.acked_by }}</div></template><span v-else class="text-muted-foreground">未确认</span></TableCell>
            <TableCell><template v-if="personName(a.assignee)"><div :class="a.assignee_lost && 'text-muted-foreground'">{{ personName(a.assignee) }}</div><div v-if="a.assignee_lost" class="text-xs text-muted-foreground" data-testid="assignee-lost">已不在本项目</div></template><span v-else class="text-muted-foreground">—</span></TableCell>
            <TableCell><div class="flex flex-wrap gap-1.5"><span v-for="m in rowMarks(a)" :key="m.key" class="ac-badge" data-ac="none" :data-testid="`mark-${m.key}`">{{ m.text }}</span></div></TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell :colspan="8" class="h-24 text-center text-muted-foreground">{{ emptyText }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" />
    <AlarmPanel :alarm="cur" :narrow="narrow" @close="closeRow" @step="step" @goto="goto" />
    <p v-if="anyFilter && pagerHidden && rows?.length && list.total != null" class="-mt-3 text-sm text-muted-foreground tabular-nums" data-testid="alarm-total">{{ fmtTotal(list.total, list.totalCapped) }}</p>
  </div>
</template>
