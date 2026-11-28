<script setup>
// 维护窗口（二期第 18 段 PR-K，方案 s18-design §1.6）：页码分页（GET /api/admin/maintenance-windows），页签 生效中 / 未开始 / 已结束 / 全部 对应 state，项目筛选；
// 筛选进地址栏，默认值不写。列：项目、范围（设备编号或「整个项目」）、起止时间、原因、创建人、状态、来源告警（链接到那条告警）。桌面表格 / 手机卡片，写法同网关状态页。
// 「新建窗口」只在有 maintenance 写能力时渲染；「提前结束」只在行的 can_write 为真、且没结束时出，点了先确认（EndWindowDialog）。
// 每次写成功（含 409 window_ended）：提示一句、刷新列表当前页、alarmWritten()（顶栏的数；告警中心列表若开着也刷新）。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, onMounted } from 'vue'
import { useRouter, useRoute, RouterLink } from 'vue-router'
import { toast } from 'vue-sonner'
import { Plus, RotateCw, X } from '@lucide/vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import Combobox from '@/components/form/Combobox.vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import MaintDialog from '../components/alarm/MaintDialog.vue'
import EndWindowDialog from '../components/alarm/EndWindowDialog.vue'
import { api, errText } from '../api.js'
import { can } from '../me.js'
import { alarmWritten } from '../alarmCounts.js'
import { MAINT_TABS, DEFAULT_MAINT_TAB, maintTab, maintParams, WIN_STATE, WIN_TONE, scopeText } from '../maintenance.js'
import { cst } from '../../monitor.js'

const router = useRouter(), route = useRoute()
const canWrite = computed(() => can('maintenance', 'rw'))
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20,
  filters: { tab: DEFAULT_MAINT_TAB, station_id: '' },
  fetch: ({ tab, ...p }, { signal }) => api.maintenanceWindows({ ...p, ...maintParams(tab) }, { signal }) })
const tab = computed(() => maintTab(list.filters.tab))
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const loadErr = computed(() => (list.error ? `加载失败（${errText(list.error)}）` : ''))
const stations = ref([])
onMounted(() => { api.stations().then((s) => { stations.value = s }).catch(() => {}) })
const projOpts = computed(() => stations.value.map((s) => ({ value: String(s.id), label: s.name, hint: s.code })))
const anyFilter = computed(() => !!list.filters.station_id)
const creating = ref(false), ending = ref(null)
const canEnd = (w) => w.can_write && w.state !== 'ended'
function written(msg) { toast.success(msg); list.reload(); alarmWritten() }
function refetch(msg) { if (msg) toast.info(msg); list.reload(); alarmWritten() }
const EMPTY = { active: '现在没有生效中的维护窗口', upcoming: '没有未开始的维护窗口', ended: '没有已结束的维护窗口', all: '还没有维护窗口' }
const emptyText = computed(() => loadErr.value || (anyFilter.value ? '这个项目上没有符合条件的维护窗口' : EMPTY[tab.value]))
const span = (w) => `${cst(w.starts_at).slice(0, 16)} – ${cst(w.ends_at).slice(0, 16)}`   // cst 补零（stamp 的 toLocaleString 不补零，不能按位置截）
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="maintenance-page">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />维护窗口</h1>
        <p class="mt-1 max-w-3xl text-sm text-muted-foreground">检修、调试期间屏蔽告警。窗口内新触发的告警照常记录，不计入未处理，到期自动恢复；开窗口时已经在触发的，仍算未处理，标「维护中」。没有永久窗口。</p>
      </div>
      <div class="flex items-center gap-2">
        <Button v-if="canWrite" size="sm" class="h-9" data-write data-testid="maint-new" @click="creating = true"><Plus />新建窗口</Button>
        <Button variant="outline" size="sm" class="h-9" :disabled="list.loading" data-testid="maint-refresh" @click="list.reload()"><RotateCw :class="list.loading && 'animate-spin'" />刷新</Button>
      </div>
    </div>

    <div class="grid grid-cols-1 items-center gap-2 sm:flex sm:flex-wrap">
      <div class="-mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
        <div class="inline-flex h-9 items-center rounded-md border p-0.5" role="tablist" aria-label="按状态筛选">
          <button v-for="t in MAINT_TABS" :key="t.key" type="button" role="tab" :aria-selected="tab === t.key" :data-testid="`maint-tab-${t.key}`"
            class="h-full shrink-0 rounded-[5px] px-2.5 text-sm whitespace-nowrap transition-colors" :class="tab === t.key ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground hover:text-foreground'" @click="list.filters.tab = t.key">{{ t.label }}</button>
        </div>
      </div>
      <div class="flex items-center gap-2">
        <Combobox v-model="list.filters.station_id" :options="projOpts" placeholder="全部项目" search-placeholder="搜索项目或站码…" clear-text="全部项目" empty="没有匹配的项目" class="h-9 w-full border-dashed sm:w-48" data-testid="facet-project" />
        <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" data-testid="maint-reset" @click="list.filters.station_id = ''">重置<X /></Button>
      </div>
    </div>

    <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="maint-cards">
      <template v-if="!rows"><div v-for="i in 3" :key="i" class="p-4"><Skeleton class="h-12 w-full" /></div></template>
      <div v-for="w in rows" v-else :key="w.id" class="flex flex-col gap-1.5 p-4 text-sm" :data-testid="`maint-card-${w.id}`">
        <div class="flex items-start justify-between gap-3">
          <span class="min-w-0 font-medium">{{ w.reason }}</span>
          <span class="ac-badge shrink-0" :data-ac="WIN_TONE[w.state]">{{ WIN_STATE[w.state] }}</span>
        </div>
        <div class="text-xs text-muted-foreground">{{ w.station_name || w.station_code }} · {{ scopeText(w) }}</div>
        <div class="text-xs tabular-nums text-muted-foreground">{{ span(w) }}</div>
        <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
          <span>{{ w.created_by_login }}</span>
          <RouterLink v-if="w.source_alarm_id" :to="`/alarms/${w.source_alarm_id}`" class="underline-offset-4 hover:underline">来源告警 #{{ w.source_alarm_id }}</RouterLink>
          <Button v-if="canEnd(w)" size="xs" variant="outline" class="ml-auto" data-write :data-testid="`maint-end-${w.id}`" @click="ending = w">提前结束</Button>
        </div>
      </div>
      <div v-if="rows && !rows.length" class="p-8 text-center text-sm text-muted-foreground">{{ emptyText }}</div>
    </div>

    <div class="hidden overflow-x-auto rounded-lg border md:block">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>项目</TableHead><TableHead>范围</TableHead><TableHead>起止时间</TableHead><TableHead class="min-w-48">原因</TableHead><TableHead>创建人</TableHead>
            <TableHead>状态</TableHead><TableHead>来源告警</TableHead><TableHead class="w-24"><span class="sr-only">操作</span></TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 4" :key="i"><TableCell :colspan="8"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="w in rows" v-else :key="w.id" :data-testid="`maint-row-${w.id}`">
            <TableCell><div>{{ w.station_name || w.station_code }}</div><div class="text-xs text-muted-foreground">{{ w.station_code }}</div></TableCell>
            <TableCell>{{ scopeText(w) }}</TableCell>
            <TableCell class="whitespace-nowrap tabular-nums text-sm">{{ span(w) }}<div v-if="w.ended_early_at" class="text-xs text-muted-foreground">{{ w.ended_by_login || '有人' }}提前结束</div></TableCell>
            <TableCell class="max-w-xs"><div class="break-words">{{ w.reason }}</div></TableCell>
            <TableCell>{{ w.created_by_login }}</TableCell>
            <TableCell><span class="ac-badge" :data-ac="WIN_TONE[w.state]">{{ WIN_STATE[w.state] }}</span></TableCell>
            <TableCell><RouterLink v-if="w.source_alarm_id" :to="`/alarms/${w.source_alarm_id}`" class="underline-offset-4 hover:underline" :data-testid="`maint-src-${w.id}`">#{{ w.source_alarm_id }}</RouterLink><span v-else class="text-muted-foreground">—</span></TableCell>
            <TableCell class="text-right"><Button v-if="canEnd(w)" size="xs" variant="outline" data-write :data-testid="`maint-end-${w.id}`" @click="ending = w">提前结束</Button></TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell :colspan="8" class="h-24 text-center text-muted-foreground">{{ emptyText }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" />
    <MaintDialog v-if="canWrite" v-model:open="creating" :stations="stations" :on-done="written" />
    <EndWindowDialog :open="!!ending" :win="ending" :on-done="written" :on-gone="refetch" @update:open="(v) => { if (!v) ending = null }" />
  </div>
</template>
