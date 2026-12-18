<script setup>
// 开通包：每台网关的 MQTT 账号状态，一台一行。只给平台管理员（开关 GATEWAY_PROVISION）。生成 / 重置和作废的确认框同网关抽屉（GatewayCredDialogs.vue）。
// 这页任何地方都不出现密码和哈希（后端也不给）。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Ban, History, KeyRound, Search, X } from '@lucide/vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import Combobox from '@/components/form/Combobox.vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import SortHead from '../components/SortHead.vue'
import GatewayCredDialogs from '../components/GatewayCredDialogs.vue'
import { api, errText } from '../api.js'
import { ago, stamp } from '../ledger.js'
import { TOUCH } from '../models.js'

const route = useRoute(), router = useRouter()
const meta = ref(null), now = ref(Date.now()), stations = ref([])
let seq = 0   // 页签数字只认最后一次请求
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20, debounce: { q: 300 }, filters: { q: '', state: '', station_id: '' },
  fetch: async (p) => { const my = ++seq, r = await api.gatewayProvisions(p); if (my === seq) { meta.value = { counts: r.counts, auth: r.mqtt_db_auth, broker: r.broker_ok }; now.value = Date.now() } return r } })
onMounted(() => { api.stations().then((s) => { stations.value = s }).catch(() => {}) })
const rows = computed(() => (list.loaded || list.error ? list.items : null)), loadErr = computed(() => (list.error ? `加载失败（${errText(list.error)}）` : ''))
const projOpts = computed(() => stations.value.map((s) => ({ value: String(s.id), label: s.name, hint: s.code })))
const anyFilter = computed(() => !!(list.filters.q || list.filters.state || list.filters.station_id))
const reset = () => Object.assign(list.filters, { q: '', state: '', station_id: '' })
const SEG = [['', '全部'], ['waiting', '已生成未上线'], ['none', '未生成'], ['in_use', '使用中'], ['revoked', '已作废'], ['disabled', '网关已停用'], ['static', '静态账号']]
const TONE = { waiting: 'warning', none: 'none', in_use: 'success', revoked: 'destructive', disabled: 'none', static: 'none' }
const n = (k) => (!meta.value || loadErr.value ? '' : k ? meta.value.counts[k] : Object.values(meta.value.counts).reduce((a, b) => a + b, 0))

const live = (g) => !!g.issued_at && !g.revoked_at                                   // 现在有有效账号
const canIssue = (g) => g.state !== 'static' && g.state !== 'disabled'               // 停用的要先启用
const short = (t) => stamp(t).replace(/:\d\d$/, '')                                  // 到分就够
const issuedText = (g) => (g.issued_at ? `${short(g.issued_at)} · ${g.issued_by || '—'}` : '—')
const dataText = (g) => (g.last_data_at ? ago(g.last_data_at, now.value) : '30 天内没有')
const NOTE = { static: '用静态账号，这里不能操作', disabled: '先在网关详情里启用，才能生成' }

const target = ref(null), kind = ref(''), said = ref(null)
const fresh = ref(null), checking = ref(false)   // 打开确认框时再问一次这台现在有没有账号：清单可能开了很久，别人生成过的话这次就是重置，会让在用的网关掉线
const active = computed(() => !!target.value && (fresh.value?.id === target.value.id ? fresh.value.live : live(target.value)))
let aseq = 0
async function ask(g, k) {
  const my = ++aseq
  said.value = null; fresh.value = null; target.value = g; kind.value = k; checking.value = k === 'cred'
  if (k !== 'cred') return
  try { const c = (await api.gateway(g.id)).credentials; if (c && my === aseq) fresh.value = { id: g.id, live: c.some((x) => !x.revoked_at) } } catch { /* 问不到就按清单上的 */ }
  if (my === aseq) checking.value = false
}
async function onDone(k, r) {
  if (k === 'revoke') said.value = r?.broker_sync?.ok === false ? { bad: true, t: `${target.value.display_code} 已作废，但还没同步到 broker，网关暂时还能连。后台每分钟重试。` } : { t: `${target.value.display_code} 已作废，${target.value.state === 'in_use' ? '网关几秒内掉线。' : target.value.state === 'waiting' ? '这份开通包不能再用了；如果网关刚上线，几秒内掉线。' : '这份开通包不能再用了。'}` }
  await list.reload()
}
// 签发记录：点开才取
const hist = ref(null), histOpen = ref(false)   // 关的时候内容先留着，等收起动画走完
let hseq = 0
async function openHist(g) {
  const my = ++hseq
  hist.value = { g, rows: null, err: '' }; histOpen.value = true
  let got
  try { got = { g, rows: (await api.gateway(g.id)).credentials || [], err: '' } } catch (e) { got = { g, rows: null, err: errText(e) } }
  if (my === hseq && histOpen.value) hist.value = got   // 关掉了、或又点了别的，就不管这次
}
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="provision-page">
    <div>
      <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />开通包</h1>
      <p class="mt-1 text-sm text-muted-foreground">每台网关连平台用的账号：生成了没有、上线了没有。密码只在下载的开通包里出现一次，平台不保存，这里看不到。</p>
    </div>
    <p v-if="meta && !meta.auth" class="rounded-md bg-muted p-2.5 text-sm text-muted-foreground" data-testid="pv-noauth">服务端没开库生成账号（MQTT_DB_AUTH=0），现在只能看，不能生成和作废。</p>
    <p v-if="meta?.auth && meta.broker === false && !said?.bad" class="rounded-md border border-destructive/40 p-2.5 text-sm text-destructive" data-testid="pv-broker">账号改动还没同步到 broker：刚生成的还用不了，刚作废的暂时还能连。后台每分钟重试。</p>
    <div role="status" :class="!said && 'sr-only'"><p v-if="said" class="rounded-md border p-2.5 text-sm" :class="said.bad && 'border-destructive/40 text-destructive'" data-testid="pv-said">{{ said.t }}</p></div>
    <p v-if="loadErr && rows?.length" role="alert" class="flex flex-wrap items-center gap-x-2 rounded-md border border-destructive/40 p-2.5 text-sm text-destructive" data-testid="pv-stale">{{ loadErr }}，下面是之前的清单。<Button variant="link" size="sm" class="h-10 p-0 md:h-auto" @click="list.reload()">重试</Button></p>

    <div class="flex flex-wrap items-center gap-2">
      <div class="flex w-full min-w-0 flex-wrap gap-1.5" role="group" aria-label="按账号状态筛选">
        <button v-for="[k, t] in SEG" :key="k" type="button" :aria-pressed="list.filters.state === k" :data-testid="`pv-seg-${k || 'all'}`" class="inline-flex h-10 items-center gap-1.5 rounded-md border px-2.5 text-sm md:h-8"
          :class="list.filters.state === k ? 'border-primary/40 bg-secondary font-medium text-foreground' : 'text-muted-foreground hover:text-foreground'" @click="list.filters.state = k">{{ t }}<span class="text-xs tabular-nums opacity-70">{{ n(k) }}</span></button>
      </div>
      <div class="relative w-full sm:w-72"><Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input v-model="list.filters.q" placeholder="搜索网关或项目…" aria-label="搜索网关或项目" class="pl-8" data-testid="pv-search" /></div>
      <Combobox v-model="list.filters.station_id" :options="projOpts" placeholder="全部项目" search-placeholder="搜索项目或站码…" clear-text="全部项目" empty="没有匹配的项目" class="h-9 w-full border-dashed sm:w-48" data-testid="pv-project" />
      <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" data-testid="pv-reset" @click="reset">重置<X /></Button>
    </div>

    <!-- 手机：一台一张卡片 -->
    <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="pv-cards">
      <template v-if="!rows"><div v-for="i in 3" :key="i" class="p-4"><Skeleton class="h-16 w-full" /></div></template>
      <div v-for="g in rows" v-else :key="g.id" class="flex min-w-0 flex-col gap-2 p-4 text-sm" :data-testid="`pv-card-${g.id}`">
        <div class="flex items-start justify-between gap-3"><span class="min-w-0 font-medium [overflow-wrap:anywhere]">{{ g.name }}</span><span class="ac-badge shrink-0" :data-ac="TONE[g.state]">{{ g.state_name }}</span></div>
        <div class="text-xs text-muted-foreground"><code>{{ g.display_code }}</code> · {{ g.project.name }}</div>
        <dl class="grid grid-cols-[4.5rem_1fr] gap-x-3 gap-y-1 text-xs"><dt class="text-muted-foreground">生成</dt><dd class="tabular-nums">{{ issuedText(g) }}</dd>
          <template v-if="g.revoked_at"><dt class="text-muted-foreground">作废</dt><dd class="tabular-nums">{{ short(g.revoked_at) }} · {{ g.revoked_by || '—' }}</dd></template>
          <dt class="text-muted-foreground">首次上线</dt><dd class="tabular-nums">{{ g.first_seen_at ? short(g.first_seen_at) : '还没连上过' }}</dd><dt class="text-muted-foreground">最近数据</dt><dd>{{ dataText(g) }}</dd></dl>
        <p v-if="NOTE[g.state]" class="text-xs text-muted-foreground">{{ NOTE[g.state] }}</p>
        <div class="flex flex-wrap gap-2">
          <Button v-if="canIssue(g)" variant="outline" class="h-10" :disabled="!meta?.auth" :aria-label="`${live(g) ? '重置' : '生成'}并下载，${g.name}`" @click="ask(g, 'cred')"><KeyRound />{{ live(g) ? '重置并下载' : '生成并下载' }}</Button>
          <Button v-if="g.state !== 'static' && live(g)" variant="outline" class="h-10 text-destructive" :disabled="!meta?.auth" :aria-label="`作废，${g.name}`" @click="ask(g, 'revoke')"><Ban />作废</Button>
          <Button v-if="g.issued_at" variant="ghost" class="h-10" :aria-label="`签发记录，${g.name}`" @click="openHist(g)"><History />签发记录</Button>
        </div>
      </div>
      <div v-if="rows && !rows.length" class="p-8 text-center text-sm text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的网关' : '还没有登记网关') }}</div>
    </div>

    <div class="hidden overflow-x-auto rounded-lg border md:block">
      <Table>
        <TableHeader><TableRow><TableHead class="min-w-48">网关</TableHead><TableHead class="min-w-36">项目</TableHead><TableHead>账号状态</TableHead><TableHead class="min-w-40"><SortHead :list="list" field="issued_at" label="生成" first="desc" /></TableHead>
          <TableHead class="whitespace-nowrap">最近数据</TableHead><TableHead class="text-right">操作</TableHead></TableRow></TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 5" :key="i"><TableCell :colspan="6"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="g in rows" v-else :key="g.id" :data-testid="`pv-row-${g.id}`">
            <TableCell class="whitespace-normal"><div class="font-medium">{{ g.name }}</div><code class="text-xs text-muted-foreground">{{ g.display_code }}</code></TableCell>
            <TableCell class="whitespace-normal"><button type="button" class="text-left hover:underline" @click="router.push(`/projects/${g.project.id}`)">{{ g.project.name }}</button></TableCell>
            <TableCell class="whitespace-nowrap"><span class="ac-badge" :data-ac="TONE[g.state]">{{ g.state_name }}</span><div v-if="g.revoked_at" class="mt-1 text-xs text-muted-foreground tabular-nums" :title="`作废人 ${g.revoked_by || '—'}`">{{ short(g.revoked_at) }}</div></TableCell>
            <TableCell class="whitespace-nowrap tabular-nums"><template v-if="g.issued_at">{{ short(g.issued_at) }}<div class="text-xs text-muted-foreground">{{ g.issued_by || '—' }}</div></template><span v-else class="text-muted-foreground">—</span></TableCell>
            <TableCell class="whitespace-nowrap"><span :class="!g.last_data_at && 'text-muted-foreground'">{{ dataText(g) }}</span><div class="text-xs text-muted-foreground tabular-nums">{{ g.first_seen_at ? `首次上线 ${short(g.first_seen_at)}` : '还没连上过' }}</div></TableCell>
            <TableCell><div class="flex items-center justify-end gap-1">
              <span v-if="g.state === 'static'" class="text-xs text-muted-foreground">{{ NOTE.static }}</span>
              <Button v-if="canIssue(g)" size="sm" variant="outline" :disabled="!meta?.auth" :aria-label="`${live(g) ? '重置' : '生成'}，${g.name}`" :data-testid="`pv-issue-${g.id}`" @click="ask(g, 'cred')"><KeyRound />{{ live(g) ? '重置' : '生成' }}</Button>
              <span v-else-if="g.state === 'disabled'" class="text-xs text-muted-foreground" :title="NOTE.disabled">要先启用</span>
              <Button v-if="g.state !== 'static' && live(g)" size="sm" variant="outline" class="text-destructive" :disabled="!meta?.auth" :aria-label="`作废，${g.name}`" :data-testid="`pv-revoke-${g.id}`" @click="ask(g, 'revoke')"><Ban />作废</Button>
              <Button v-if="g.issued_at" size="sm" variant="ghost" :aria-label="`${g.name} 的签发记录`" title="签发记录" :data-testid="`pv-hist-${g.id}`" @click="openHist(g)"><History /></Button></div></TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell :colspan="6" class="h-24 text-center text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的网关' : '还没有登记网关') }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" />

    <GatewayCredDialogs v-model:kind="kind" :gateway-id="target?.id || ''" :active="active" :checking="checking" :offline="['disabled', 'waiting'].includes(target?.state) ? target.state : ''" @done="onDone" @failed="list.reload()" />
    <Dialog :open="histOpen" @update:open="(o) => (histOpen = o)">
      <DialogContent :class="['sm:max-w-md', TOUCH]" data-testid="pv-history">
        <DialogHeader><DialogTitle>签发记录</DialogTitle><DialogDescription>{{ hist?.g.name }} · {{ hist?.g.display_code }}，最近 10 条</DialogDescription></DialogHeader>
        <p v-if="hist?.err" class="text-sm text-destructive">没读出来：{{ hist.err }}<Button variant="link" size="sm" class="h-auto p-0 pl-1" @click="openHist(hist.g)">重试</Button></p>
        <Skeleton v-else-if="!hist?.rows" class="h-16 w-full" />
        <ol v-else class="flex max-h-80 flex-col gap-2 overflow-y-auto text-sm">
          <li v-for="k in hist.rows" :key="k.id" class="flex flex-wrap justify-between gap-x-3 gap-y-0.5 tabular-nums"><span>{{ stamp(k.issued_at) }} · {{ k.issued_by || '—' }}</span><span :class="k.revoked_at && 'text-muted-foreground'">{{ k.revoked_at ? `已吊销 ${stamp(k.revoked_at)}` : '有效' }}</span></li>
        </ol>
      </DialogContent>
    </Dialog>
  </div>
</template>
