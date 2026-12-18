<script setup>
import Combobox from '@/components/form/Combobox.vue'
import { useAgentOptions } from '../agentOptions.js'
// 操作日志（第 17 段）：范围由后端 audit_scope 决定（平台全部 / 服务商本服务商 / 客户侧本项目的客户可见类动作），
// 这里的筛选只会在范围内再收窄。筛选都同步到地址栏；导出 CSV 用同一组筛选（跨度 ≤ 92 天、≤ 5000 条，超出后端报错不截断）。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, watch, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import { Download, Search, X } from '@lucide/vue'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import AuditTable from '../components/AuditTable.vue'
import DateRangePicker from '@/components/form/DateRangePicker.vue'
import { api, errText } from '../api.js'
import { me } from '../me.js'

const route = useRoute(), router = useRouter()
const scope = computed(() => me.value?.caps?.audit?.scope)
const inner = computed(() => ['platform', 'agent'].includes(scope.value))
const CATS = { user: '账号', grant: '授权', auth: '登录', project: '项目', agent: '服务商', license: '许可', alarm: '告警', tenant: '客户', settings: '平台设置', audit: '日志导出', model: '型号库', station_type: '站房类型' }
const catOpts = computed(() => [...Object.entries(CATS).filter(([k]) => inner.value || ['user', 'grant', 'alarm', 'license'].includes(k)),
  ...(inner.value && me.value?.features?.automation ? [['automation', '自动化']] : [])])   // 开关关时接口不认这个类别
const RANGES = [['today', '今天', 0], ['7d', '近 7 天', 6], ['30d', '近 30 天', 29], ['custom', '自定义']]

const SYS = ['ai-agent', 'ai-chat']   // 同后端 audit.SYSTEM_LOGINS
const sysActor = computed(() => { const a = (f.value.actor || '').trim().toLowerCase(); return a.length >= 3 && SYS.some((x) => x.includes(a)) })   // 打一两个字时还看不出是找谁，不提醒
const str = (v) => (typeof v === 'string' ? v : '')
const fromQuery = (q) => ({ range: str(q.range) || '30d', from: str(q.from), to: str(q.to), category: str(q.category),
  result: str(q.result), actor: str(q.actor), project: str(q.project), agent: str(q.agent), system: q.system === '1' ? '1' : '' })
const f = ref(fromQuery(route.query))
const actorInput = ref(f.value.actor)
let t = null
watch(actorInput, (v) => { clearTimeout(t); t = setTimeout(() => { f.value.actor = v.trim().slice(0, 40) }, 300) })

// 北京时间整天
const bjToday = () => new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 10)
const bjShift = (ymd, n) => new Date(Date.parse(ymd + 'T00:00:00Z') + n * 86400e3).toISOString().slice(0, 10)
const bj = (ymd) => `${ymd}T00:00:00+08:00`
const span = computed(() => {
  const r = RANGES.find((x) => x[0] === f.value.range)
  if (f.value.range === 'custom') return { since: f.value.from ? bj(f.value.from) : null, until: f.value.to ? bj(bjShift(f.value.to, 1)) : null }
  return { since: bj(bjShift(bjToday(), -(r?.[2] ?? 29))), until: null }
})
const params = computed(() => ({ ...span.value, category: f.value.category || null, result: f.value.result || null, actor: f.value.actor || null,
  station_id: f.value.project || null, agent_id: scope.value === 'platform' ? f.value.agent || null : null,
  system: scope.value === 'platform' && f.value.system ? 1 : null }))   // 系统账号（巡检、问答）每小时的登录默认不列
watch(f, (v) => {
  const q = Object.fromEntries(Object.entries(v).filter(([k, x]) => x && !(k === 'range' && x === '30d') && !(['from', 'to'].includes(k) && v.range !== 'custom')))
  // 列表自己的地址栏参数（sort / anchor / page_size，useServerList 写）保留，不被筛选覆盖
  const keep = Object.fromEntries(Object.entries(route.query).filter(([k]) => ['sort', 'anchor', 'page_size'].includes(k)))
  router.replace({ query: { ...keep, ...q } })
}, { deep: true })
// 地址栏 → 筛选：同一路由内改 query（前进后退、点站内链接）时控件、请求和导出跟着变
watch(() => route.query, (q) => {
  const n = fromQuery(q)
  if (n.range !== 'custom') { n.from = f.value.range === 'custom' ? '' : f.value.from; n.to = f.value.range === 'custom' ? '' : f.value.to }
  if (JSON.stringify(n) !== JSON.stringify(f.value)) { f.value = n; actorInput.value = n.actor }
})

const stations = ref([])
const agOpt = useAgentOptions()   // 服务商下拉远程搜索（列表分页规范第 7 项）
const agentOpts = agOpt.options(computed(() => (ag.value === ALL ? null : ag.value)), (a) => ({ value: a.id, label: a.name }))
onMounted(async () => {
  api.stations().then((s) => (stations.value = s)).catch(() => {})
  if (scope.value === 'platform') { agOpt.search(''); if (ag.value !== ALL) agOpt.ensure(ag.value) }
})
const stationNames = computed(() => Object.fromEntries(stations.value.map((s) => [s.id, s.name])))
const anyFilter = computed(() => f.value.range !== '30d' || f.value.category || f.value.result || f.value.actor || f.value.project || f.value.agent || f.value.system)
function reset() { actorInput.value = ''; f.value = { range: '30d', from: '', to: '', category: '', result: '', actor: '', project: '', agent: '', system: '' } }
// 自定义范围：一个范围选择器；刚切到「自定义」且还没选过日期时直接展开日历
const custom = computed({ get: () => ({ from: f.value.from, to: f.value.to }), set: (v) => { f.value.from = v.from; f.value.to = v.to } })
const rangeOpen = ref(false)
function pickRange(k) { f.value.range = k; if (k === 'custom' && !f.value.from && !f.value.to) rangeOpen.value = true }
const ALL = '__all'
const sel = (k) => computed({ get: () => f.value[k] || ALL, set: (v) => { f.value[k] = v === ALL ? '' : String(v) } })
const cat = sel('category'), res = sel('result'), proj = sel('project'), ag = sel('agent')

const total = ref(0), exporting = ref(false)
async function doExport() {
  if (!span.value.since) { toast.error('导出需要选择开始日期'); return }
  exporting.value = true
  try { await api.exportAudit(params.value); toast.success(`已导出 ${total.value} 条`) }
  catch (e) { toast.error(`导出失败：${errText(e)}`) } finally { exporting.value = false }
}
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="logs-page">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />操作日志</h1>
        <p class="mt-1 max-w-3xl text-sm text-muted-foreground">{{ inner ? '管理平台上的写操作、登录与告警确认记录，只追加，不能修改或删除。' : '你负责的项目上的账号、授权、告警确认和许可记录。平台运维人员的操作统一显示为「刻度云平台运维」。' }}</p>
      </div>
      <Button variant="outline" :disabled="exporting || !total" data-testid="logs-export" @click="doExport"><Download />{{ exporting ? '导出中…' : '导出 CSV' }}</Button>
    </div>

    <div class="flex flex-col gap-2">
      <div class="flex flex-wrap items-center gap-2">
        <div class="inline-flex h-9 items-center rounded-md border p-0.5" role="group" aria-label="时间范围">
          <button v-for="[k, label] in RANGES" :key="k" type="button" class="h-full rounded px-2.5 text-sm text-muted-foreground transition-colors hover:text-foreground"
            :class="f.range === k && 'bg-muted font-medium text-foreground'" :aria-pressed="f.range === k" :data-testid="`logs-range-${k}`" @click="pickRange(k)">{{ label }}</button>
        </div>
        <DateRangePicker v-if="f.range === 'custom'" v-model="custom" v-model:open="rangeOpen" :max="bjToday()" aria-label="自定义日期范围" data-testid="logs-from" />
      </div>
      <div class="grid grid-cols-2 items-center gap-2 sm:flex sm:flex-wrap">
        <div class="relative col-span-2 w-full sm:w-56">
          <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input v-model="actorInput" maxlength="40" placeholder="操作人登录名…" class="pl-8" data-testid="logs-actor" />
        </div>
        <Select v-model="cat">
          <SelectTrigger class="w-full sm:w-32" data-testid="logs-category"><SelectValue placeholder="类别" /></SelectTrigger>
          <SelectContent><SelectItem :value="ALL">全部类别</SelectItem><SelectItem v-for="[k, label] in catOpts" :key="k" :value="k">{{ label }}</SelectItem></SelectContent>
        </Select>
        <Select v-model="res">
          <SelectTrigger class="w-full sm:w-28" data-testid="logs-result"><SelectValue placeholder="结果" /></SelectTrigger>
          <SelectContent><SelectItem :value="ALL">全部结果</SelectItem><SelectItem value="ok">成功</SelectItem><SelectItem value="fail">失败</SelectItem></SelectContent>
        </Select>
        <Select v-if="stations.length > 1" v-model="proj">
          <SelectTrigger class="w-full sm:w-44" data-testid="logs-project"><SelectValue placeholder="项目" /></SelectTrigger>
          <SelectContent><SelectItem :value="ALL">全部项目</SelectItem><SelectItem v-for="s in stations" :key="s.id" :value="String(s.id)">{{ s.name }}</SelectItem></SelectContent>
        </Select>
        <Combobox v-if="scope === 'platform'" :model-value="ag === ALL ? null : Number(ag)" :options="agentOpts" placeholder="全部服务商" search-placeholder="搜索服务商…" clear-text="全部服务商"
          class="w-full sm:w-48" remote data-testid="logs-agent" @update:model-value="(v) => (ag = v == null || v === '' ? ALL : String(v))" @search="agOpt.search" />
        <label v-if="scope === 'platform'" class="col-span-2 flex h-9 items-center gap-2 text-sm text-muted-foreground" title="AI 巡检和问答用的账号，每小时都会登录">
          <Checkbox :model-value="!!f.system" data-testid="logs-system" @update:model-value="(v) => (f.system = v ? '1' : '')" />显示系统账号登录<span v-if="!f.system && f.actor && sysActor" class="text-xs text-[var(--ui-warning)]" data-testid="logs-system-hint">系统账号登录成功的记录没列，勾上才看得到</span></label>
        <Button v-if="anyFilter" variant="ghost" size="sm" class="col-span-2 h-9 sm:col-span-1" data-testid="logs-reset" @click="reset">重置<X /></Button>
      </div>
    </div>

    <AuditTable full url :page-size="20" :params="params" :station-names="stationNames" :show-ip="inner" @loaded="(d) => (total = d.total)" />
  </div>
</template>
