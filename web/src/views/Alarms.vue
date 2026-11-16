<script setup>
// 告警：当前（未恢复）/ 未确认 / 历史 / 全部 + 站点（默认跟随页头所选站，可选全部可见站）/ 级别 / 时间筛选；确认（单条 + 批量，
// 批量二次确认）；详情带触发前后曲线（开始前 30 min 到恢复后 10 min）。计数来自后端独立 count 查询，页头、底栏、列表同一套。
// 防抖规则（最短持续时间 + 滞回 + 10 min 内复发合并）在详情「规则」行写明。设计稿 design/monitoring/alarms.html + Fable 修订 v2。
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMediaQuery } from '@vueuse/core'
import { stationId, stations, refreshNow } from '../store.js'
import { getAlarms, getAlarm, ackAlarms } from '../api/client.js'
import { SEV, cst } from '../monitor.js'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { TriangleAlert, CircleAlert, Info, ChevronRight } from '@lucide/vue'
import AlarmTable from '../components/kd/AlarmTable.vue'
import AlarmDetail from '../components/kd/AlarmDetail.vue'
import PageHeader from '../components/kd/PageHeader.vue'

const route = useRoute()
const router = useRouter()
const STATUS = [['active', '当前'], ['unacked', '未确认'], ['history', '历史'], ['all', '全部']]
const SINCE = [['1', '今天'], ['7', '近 7 天'], ['30', '近 30 天']]
// 管理平台运营概览跳过来带 ?status=all&since=30&severity=critical&scope=all（station 由 store.js 处理）
const Q = route.query
const status = ref(['active', 'unacked', 'history', 'all'].includes(Q.status) ? Q.status : 'active')
const scope = ref(Q.scope === 'all' ? 'all' : 'current')          // current = 页头所选站；all = 全部可见站
const sevs = ref(String(Q.severity || '').split(',').filter((v) => ['critical', 'warning', 'info'].includes(v)))
const since = ref(['1', '7', '30'].includes(Q.since) ? Q.since : '7')
const data = ref(null)
const err = ref('')
const selId = ref(route.query.id ? String(route.query.id) : null)
const detail = ref(null)
const busyAck = ref(false)
const offset = ref(0)
const LIMIT = 100
const listEl = ref(null)
// > 1100 左右分栏、详情 sticky 跟随视口；≤ 1100 详情改非模态右侧 Sheet（< 600 全宽），列表仍可点、可 ↑↓ 切换
const wide = useMediaQuery('(min-width: 1101px)')
const phone = useMediaQuery('(max-width: 600px)')   // 全宽 Sheet 盖住列表：焦点进详情，Esc / 关闭按钮回列表
let timer = null, gen = 0, dgen = 0

const multi = computed(() => (stations.value?.stations || []).length > 1)
const stName = computed(() => (stations.value?.stations || []).find((x) => x.id === stationId.value)?.name || '')
function sinceMs() {
  const d = new Date()
  const today = Date.parse(cst(d.getTime()).slice(0, 10) + 'T00:00:00+08:00')
  return today - (Number(since.value) - 1) * 86400000
}
async function load() {
  if (stationId.value == null) return
  const my = ++gen
  try {
    const r = await getAlarms({ station_id: scope.value === 'all' ? 'all' : stationId.value, status: status.value,
      severity: sevs.value.join(','), since: status.value === 'active' ? null : sinceMs(), limit: LIMIT, offset: offset.value })
    if (my !== gen) return
    data.value = r
    err.value = ''
    if (!selId.value && r.items.length && wide.value) selId.value = r.items[0].id
  } catch (e) { if (my === gen) err.value = `告警加载失败（${e.message}）` }
}
async function loadDetail() {
  const id = selId.value
  const my = ++dgen          // 先作废旧请求，再判断（Codex 15：清空选择后旧详情不能回填）
  if (!id) { detail.value = null; return }
  try {
    const d = await getAlarm(id)
    if (my !== dgen) return
    detail.value = d
  } catch (e) { if (my === dgen) detail.value = { error: e.message } }
}
watch([status, scope, sevs, since], () => { offset.value = 0; load() }, { deep: true })
watch(stationId, () => { dgen++; selId.value = null; detail.value = null; offset.value = 0; load() })
watch(selId, (id) => {
  loadDetail()
  // 保留 ?id=：选中项写回地址栏（replace，不进历史），刷新 / 分享链接能回到同一条
  if (String(route.query.id ?? '') !== String(id ?? '')) router.replace({ query: { ...route.query, id: id ?? undefined } })
})
onMounted(() => { load(); loadDetail(); timer = setInterval(() => { load(); if (detail.value?.active) loadDetail() }, 10000) })
onBeforeUnmount(() => { clearInterval(timer); gen++; dgen++ })

const items = computed(() => data.value?.items || [])
const counts = computed(() => data.value?.counts)
// 复用总览告警表：列表字段 started_at → time；没有 subject 的列表不显示「设备 / 测点」列
const rows = computed(() => items.value.map((a) => ({ ...a, time: a.started_at })))
// 整页都不能确认（巡查员）时不留空的 sticky「确认」列
const hideCols = computed(() => [...(items.value.some((a) => a.subject) ? [] : ['dev']), ...(items.value.length && items.value.every((a) => a.can_ack === false) ? ['act'] : [])])
const crumbs = computed(() => (stations.value?.stations || []).find((x) => x.id === stationId.value)?.path?.slice(1) || [])
const SEVI = { critical: { icon: TriangleAlert, cls: 'text-destructive' }, warning: { icon: CircleAlert, cls: 'text-warning' }, info: { icon: Info, cls: 'text-muted-foreground' } }
const CARD = 'rounded-xl border bg-card text-card-foreground shadow-xs'
const SEL = 'h-8 gap-1.5 px-2.5 text-[13px] max-[600px]:w-full'
const CHIP = 'inline-flex h-8 items-center gap-1.5 rounded-md border border-input px-2.5 text-[13px] font-medium whitespace-nowrap shadow-xs transition-colors hover:bg-accent dark:bg-input/[0.13]'
const CHIP_ON = 'border-primary bg-primary text-primary-foreground hover:bg-primary/90 dark:bg-primary [&_svg]:text-current'
function toggleSev(s) { sevs.value = sevs.value.includes(s) ? sevs.value.filter((x) => x !== s) : [...sevs.value, s] }
function select(a) { selId.value = a.id }
// Sheet 非模态：点列表里的行是切换，不算「点外面关闭」；点页面其它地方才关
function refocusRow() { listEl.value?.querySelector(`[data-alarm-rows] [aria-current="true"]`)?.focus() }
function sheetOutside(e) { const t = e.target; if (listEl.value?.contains(t) || t?.closest?.('[data-reka-popper-content-wrapper], [role=listbox], [role=menu]')) e.preventDefault() }
async function ack(ids) {
  if (!ids.length) return
  busyAck.value = true
  try {
    const r = await ackAlarms(ids)
    if (r.skipped?.length) err.value = `${r.skipped.length} 条没有确认权限（巡查员不能确认告警）`
    await load()
    if (selId.value) loadDetail()
    refreshNow()
  } catch (e) { err.value = `确认失败（${e.message}）` } finally { busyAck.value = false }
}

// 批量二次确认：shadcn Dialog（模态；滚动锁走 base.css 8b 段修法，打开时页面不跳）。resolve(true/false)
const bulkDlg = ref({ open: false, n: 0, resolve: null })
function askBulk(n) { return new Promise((resolve) => { bulkDlg.value = { open: true, n, resolve } }) }
function closeBulk(ok) { const r = bulkDlg.value.resolve; bulkDlg.value = { open: false, n: bulkDlg.value.n, resolve: null }; r?.(ok) }
// 表格批量确认：二次确认；取消返回 null（保留选中），请求失败返回全部 id（保留选中）
async function bulkAck(list) {
  const ids = list.map((a) => a.id)
  err.value = ''
  if (!ids.length || !(await askBulk(ids.length))) return null
  try { await ack(ids); return err.value.startsWith('确认失败') ? ids : [] } catch { return ids }
}

</script>

<template>
  <main class="ui-scope flex min-w-0 flex-col gap-4 px-6 pb-8 pt-5 text-sm text-foreground max-[600px]:gap-3 max-[600px]:px-3 max-[600px]:pt-3">
    <PageHeader :crumbs="crumbs" current="告警" title="告警">
      <template v-if="counts" #desc>进行中 <b class="font-semibold text-foreground tabular-nums">{{ counts.active }}</b> · 未确认 <b class="font-semibold text-foreground tabular-nums">{{ counts.unacked }}</b>（其中已恢复 {{ counts.ended_unacked }}）· 今日 <b class="font-semibold text-foreground tabular-nums">{{ counts.today }}</b></template>
      <div class="inline-flex h-8 items-center rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="状态">
        <button v-for="[k, l] in STATUS" :key="k" type="button" :aria-pressed="status === k" @click="status = k"
                :class="cn('inline-flex h-full items-center rounded-md px-2.5 text-[13px] font-medium whitespace-nowrap transition-colors', status === k ? 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]' : 'hover:text-foreground')">{{ l }}</button>
      </div>
    </PageHeader>
    <div v-if="err" class="rounded-lg border border-destructive/30 bg-destructive/7 px-3 py-2 text-[13px] text-destructive" role="alert">{{ err }}</div>

    <div class="grid items-start gap-4 min-[1101px]:grid-cols-[minmax(0,1fr)_360px] min-[1281px]:grid-cols-[minmax(0,1fr)_400px]">
      <section ref="listEl" :class="cn(CARD, 'min-w-0 p-4 max-[600px]:p-3')" aria-label="告警列表" @keydown.esc="!wide && (selId = null)">
        <div class="mb-3 flex flex-wrap items-baseline gap-x-2.5 gap-y-1"><h2 class="text-base font-semibold">告警列表</h2>
          <span class="text-[13px] text-muted-foreground">默认进行中置顶、其余按开始时间倒序；点表头在已加载的 {{ items.length }} 条内排序</span></div>
        <div v-if="!data && !err" class="py-10 text-center text-[13px] text-muted-foreground">加载中…</div>
        <!-- 列定义在 AlarmTable 建表时固定：站点列 / 隐藏列变化时用 key 重建 -->
        <AlarmTable v-else :key="`${scope}|${hideCols.join()}`" :alarms="rows" :page-size="20" :filters="false" :show-station="scope === 'all'" :hide="hideCols" :default-sort="[]" clickable :sel-key="`${stationId}|${status}|${[...sevs].join()}|${since}`"
                    :selected-id="selId" :total="data?.total" :bulk-ack="bulkAck" :ack-busy="busyAck" @select="select" @ack="(a) => ack([a.id])">
          <template #toolbar>
            <Select v-if="multi" v-model="scope"><SelectTrigger size="sm" :class="SEL" aria-label="站点"><SelectValue /></SelectTrigger><SelectContent position="popper" class="z-[80]"><SelectItem value="current">当前站：{{ stName }}</SelectItem><SelectItem value="all">全部可见站点（{{ stations?.stations?.length }}）</SelectItem></SelectContent></Select>
            <div class="inline-flex flex-wrap items-center gap-1.5" role="group" aria-label="级别">
              <button type="button" :aria-pressed="!sevs.length" :class="cn(CHIP, !sevs.length && CHIP_ON)" @click="sevs = []">全部级别</button>
              <button v-for="k in ['critical', 'warning', 'info']" :key="k" type="button" :aria-pressed="sevs.includes(k)" :class="cn(CHIP, sevs.includes(k) && CHIP_ON)" @click="toggleSev(k)">
                <component :is="SEVI[k].icon" :class="cn('size-3.5', SEVI[k].cls)" />{{ SEV[k] }}<b v-if="counts && status === 'active'" class="font-semibold tabular-nums">{{ counts.active_by_severity[k] }}</b></button>
            </div>
            <Select v-if="status !== 'active'" v-model="since"><SelectTrigger size="sm" :class="SEL" aria-label="时间"><SelectValue /></SelectTrigger><SelectContent position="popper" class="z-[80]"><SelectItem v-for="[k, l] in SINCE" :key="k" :value="k">{{ l }}</SelectItem></SelectContent></Select>
          </template>
          <template #empty>
            <template v-if="status === 'active'">当前没有进行中的告警<template v-if="counts?.ended_unacked"> · {{ counts.ended_unacked }} 条已恢复待确认
              <Button variant="outline" size="sm" class="ml-1 h-8 min-h-8" @click="status = 'unacked'">查看<ChevronRight /></Button></template></template>
            <template v-else>没有符合条件的告警</template>
          </template>
        </AlarmTable>
        <div v-if="data && data.total > LIMIT" class="mt-3 flex items-center justify-center gap-3 border-t pt-3 text-[13px] text-muted-foreground">
          <Button variant="outline" size="sm" :disabled="offset === 0" @click="offset -= LIMIT; load()">上一批</Button>
          <span class="tabular-nums">第 {{ offset + 1 }}–{{ Math.min(offset + LIMIT, data.total) }} 条 / 共 {{ data.total }} 条</span>
          <Button variant="outline" size="sm" :disabled="offset + LIMIT >= data.total" @click="offset += LIMIT; load()">下一批</Button>
        </div>
      </section>

      <!-- 宽屏：详情 sticky 跟随视口（.kd-sticky-aside：顶到顶栏下方 16px、最高一屏、内部可滚），选下面的行不用再往上拉 -->
      <section v-if="wide" :class="cn(CARD, 'kd-sticky-aside min-w-0 p-4')" aria-label="告警详情">
        <div class="mb-3 flex flex-wrap items-baseline gap-x-2.5"><h2 class="text-base font-semibold">告警详情</h2>
          <span v-if="!detail || detail.error" class="text-[13px] text-muted-foreground">点列表行查看，↑↓ 切换</span></div>
        <div v-if="detail?.error" class="text-[13px] text-destructive">详情加载失败（{{ detail.error }}）</div>
        <AlarmDetail v-else-if="detail" :detail="detail" :busy-ack="busyAck" @ack="(id) => ack([id])" />
        <div v-else class="py-10 text-center text-[13px] text-muted-foreground">选择一条告警</div>
      </section>
    </div>
    <!-- ≤ 1100：非模态右侧 Sheet（< 600 全宽），不挡列表、不锁滚动；焦点留在列表，↑↓ 照样切换。高度 / 安全区 / 内部滚动走 tailwind.css 的 [data-sheet-content] 规则 -->
    <!-- v-if 跟着选中项挂 / 卸：非模态时 animate-ui 的退出计数等不到 Overlay，关闭后 Content 会残留屏外、关闭按钮还在 Tab 顺序里 -->
    <Sheet v-if="!wide && selId" :open="true" :modal="false" @update:open="(v) => { if (!v) selId = null }">
      <SheetContent side="right" class="w-[400px] gap-0 p-0 sm:max-w-[400px] max-[600px]:w-full max-[600px]:max-w-none" @interact-outside="sheetOutside" @open-auto-focus="(e) => { if (!phone) e.preventDefault() }" @close-auto-focus.prevent="refocusRow">
        <SheetHeader class="border-b px-4 py-3 pr-12"><SheetTitle class="text-base">告警详情</SheetTitle>
          <SheetDescription class="text-xs">↑↓ 切换上一条 / 下一条，Esc 关闭</SheetDescription></SheetHeader>
        <div data-sheet-body class="flex-1 p-4 max-[600px]:p-3 max-[600px]:pb-[max(0.75rem,env(safe-area-inset-bottom))]">
          <div v-if="detail?.error" class="text-[13px] text-destructive">详情加载失败（{{ detail.error }}）</div>
          <AlarmDetail v-else-if="detail" :detail="detail" :busy-ack="busyAck" @ack="(id) => ack([id])" />
          <div v-else class="py-10 text-center text-[13px] text-muted-foreground">加载中…</div>
        </div>
      </SheetContent>
    </Sheet>
    <p class="text-xs leading-relaxed text-muted-foreground">防抖：「压力带偏宽」「加卸载频繁」条件需持续 5 min 才开告警，回落到恢复阈值以下（0.07 MPa / 10 次/h）并持续 2 min 才恢复；其余规则见详情「条件」。恢复后 10 min 内同一对象再次触发，重新打开原告警，不新增一条。确认只表示已看到，不关闭告警。时间为北京时间。</p>
    <Dialog :open="bulkDlg.open" @update:open="(v) => { if (!v) closeBulk(false) }">
      <DialogContent class="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>确认 {{ bulkDlg.n }} 条告警？</DialogTitle>
          <DialogDescription>确认只表示「已看到」，不会关闭告警；会记录确认人和时间。</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" @click="closeBulk(false)">取消</Button>
          <Button @click="closeBulk(true)">确认 {{ bulkDlg.n }} 条</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </main>
</template>
