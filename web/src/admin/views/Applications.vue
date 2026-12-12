<script setup>
// 登记单。平台管理员 = 审核（通过 / 驳回，看得到查重命中的是哪个项目并能跳过去）；
// 服务商管理员 = 我的登记（看状态和审核意见、撤回在审的；查重只有「与已有项目疑似重复」，不说是谁）。客户侧路由守卫已挡掉。
// 通过时要不要填许可日期看后端开关 PROJECT_STAGE_FLOW（me.features.project_stage_flow，P1-08）：开 = 审核通过即「跟进」、不建许可，
// 对话框里没有许可日期（挪到项目详情「标记已签合同」）；关 = 旧流程，照旧必须填许可起止日期。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, onMounted, onUnmounted, watchEffect, watch } from 'vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import { useRouter, useRoute } from 'vue-router'
import { ArrowLeft, Plus, MapPin, ArrowUpRight, Inbox, MapPinned, MapPinX, Copy } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Card, CardContent } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import ProjectFlags from '../components/ProjectFlags.vue'
import DatePicker from '@/components/form/DatePicker.vue'
import ApplicationDrawer from '../components/ApplicationDrawer.vue'
import ConfirmDanger from '../components/ConfirmDanger.vue'
import { api, errText } from '../api.js'
import { me, can } from '../me.js'
import { cityLabel } from '../regions.js'
import { refreshPending } from '../pending.js'
import { crumb } from '../crumb.js'
import { APP_STATUS, appDot, approvedText } from '../projects.js'
import { stageFlow } from '../stage.js'
import { DIALOG_TOUCH } from '../devcfg.js'

const router = useRouter(), route = useRoute()
const platform = computed(() => me.value?.caps?.projects?.scope === 'platform')
// 面包屑 / 顶栏标题按角色：服务商是「我的登记」
watchEffect(() => { crumb.value = platform.value ? '登记审核' : '我的登记' })
onUnmounted(() => { crumb.value = '' })
const rw = computed(() => can('projects', 'rw'))
// 服务端页码分页（列表分页规范第 13 项）：状态页签 / 页码进请求和地址栏；页签数量来自 facets=status，统计卡来自 summary
const sum = ref({})
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20, filters: { status: 'pending' }, facets: ['status'],
  fetch: async (p) => { const r = await api.applications({ ...p, status: p.status === 'all' ? null : p.status, ...(p.facets && platform.value ? { summary: 1 } : {}) }); if (r.summary) sum.value = r.summary; return r } })
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const loadErr = computed(() => (list.error ? errText(list.error) : ''))
const tab = computed({ get: () => list.filters.status || 'all', set: (v) => { list.filters.status = v } })
const cur = ref(null), drawer = ref(false)
const act = ref(null), comment = ref(''), busy = ref(false), actErr = ref('')   // act: 'approve' | 'withdraw' | 'reject'
function load() {
  list.reload()
  if (platform.value) api.applications({ page_size: 1, summary: 1 }).then((r) => { sum.value = r.summary }).catch(() => {})
}
// ?id= 打开某一单：走详情接口，不在列表里找（那一单可能不在当前页）
onMounted(() => { if (route.query.id) api.application(+route.query.id).then(open).catch(() => {}) })
const n = (s) => { const f = list.facets?.status || {}; return s === 'all' ? Object.values(f).reduce((x, y) => x + y, 0) : f[s] || 0 }
const hasDup = (a) => !!(a.flags.duplicates?.length || a.flags.duplicate_hint)
const fmt = (t) => (t ? new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—')
const agentCities = ref(new Map())
async function open(a) {
  cur.value = a
  if (platform.value && a.flags.cross_region && !agentCities.value.has(a.agent_id)) {
    const r = await api.agents({ view: 'brief', ids: a.agent_id }).catch(() => ({ items: [] }))
    agentCities.value = new Map([...agentCities.value, ...r.items.map((x) => [x.id, x.region_codes])])
  }
}
const crossText = computed(() => {
  const a = cur.value; if (!a?.flags.cross_region) return ''
  const rc = agentCities.value.get(a.agent_id)
  // 所选与地址不一致时两个市都算（问题 21 建议 A）：只要有一个不在负责区域就算跨区，文字里两个都写
  const where = a.flags.city_mismatch ? `所选${cityLabel(a.city_code)}、地址${cityLabel(a.flags.address_city)}` : `在${cityLabel(a.city_code)}`
  return `项目${where}，${a.flags.city_mismatch ? '至少一个' : ''}${platform.value ? `不在${a.agent.name}负责的${rc?.length ? rc.map(cityLabel).join('、') : '区域'}内` : '不在你负责的区域内'}。只提示，不拦。`
})
const licStart = ref(''), licEnd = ref('')
const flow = computed(() => stageFlow(me.value))
const licOk = computed(() => flow.value || (!!licStart.value && !!licEnd.value && licEnd.value >= licStart.value))
function ask(kind) { act.value = kind; comment.value = ''; actErr.value = ''; licStart.value = todayYmd(); licEnd.value = plusYear(licStart.value) }
watch(licStart, (s, old) => { if (s && old && licEnd.value === plusYear(old)) licEnd.value = plusYear(s) })   // 改起始日时，没手动改过的到期日跟着顺延
async function run(confirm) {
  const a = cur.value; busy.value = true; actErr.value = ''
  try {
    const r = act.value === 'approve' ? (flow.value ? await api.approveApplication(a.id, comment.value.trim() || null) : await api.approveApplication(a.id, comment.value.trim() || null, licStart.value, licEnd.value))
      : act.value === 'reject' ? await api.rejectApplication(a.id, comment.value.trim(), confirm) : await api.withdrawApplication(a.id)
    toast.success({ approve: approvedText(r), reject: '已驳回，服务商会看到你的意见', withdraw: '已撤回' }[act.value])
    cur.value = r; act.value = null; refreshPending(); load()
  } catch (e) { actErr.value = errText(e) } finally { busy.value = false }
}
const goDup = (d) => { if (d.kind === 'station') router.push(`/projects/${d.id}`); else api.application(d.id).then(open).catch(() => {}) }
const field = (k, v) => ({ k, v })
import { todayYmd, plusYear } from '../../license.js'
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="applications-page">
    <button type="button" class="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground" @click="router.push('/projects')"><ArrowLeft class="size-4" />项目</button>
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />{{ platform ? '登记审核' : '我的登记' }}</h1>
        <p class="mt-1 text-sm text-muted-foreground">{{ platform ? `核对跨区和疑似重复后通过或驳回。通过后系统建客户和项目，站码自动生成${flow ? '；项目先进入「跟进」，签合同后再开通许可' : ''}。` : '审核结果和平台意见在这里。还在审的可以撤回。' }}</p>
      </div>
      <Button v-if="rw" data-testid="project-apply" @click="drawer = true"><Plus />登记项目</Button>
    </div>

    <div v-if="platform" class="grid grid-cols-3 gap-4">
      <Card v-for="c in [{ k: '待审核', v: sum.pending ?? 0, icon: Inbox, bar: 1 }, { k: '其中跨区', s: '跨区', v: sum.pending_cross_region ?? 0, icon: MapPinned }, { k: '其中疑似重复', s: '疑似重复', v: sum.pending_duplicate ?? 0, icon: Copy }]" :key="c.k" :class="['gap-0 py-4', c.bar && 'ac-stat']" :data-ac="c.bar ? (rows && c.v ? 'warning' : 'none') : undefined">
        <CardContent class="px-5">
          <div class="flex items-center justify-between text-sm text-muted-foreground"><span class="max-sm:hidden">{{ c.k }}</span><span class="sm:hidden">{{ c.s || c.k }}</span><span class="ac-ico -my-1" :data-ac="rows && c.v ? 'warning' : 'none'"><component :is="c.icon" /></span></div>
          <div class="mt-1 font-serif text-3xl font-semibold tabular-nums">{{ rows ? c.v : '—' }}</div>
        </CardContent>
      </Card>
    </div>

    <Tabs v-model="tab">
      <TabsList class="max-w-full justify-start overflow-x-auto">
        <TabsTrigger v-for="(t, k) in { pending: '待审核', approved: '已通过', rejected: '已驳回', withdrawn: '已撤回', all: '全部' }" :key="k" :value="k" :data-testid="`app-tab-${k}`">{{ t }}<span class="ml-1 text-xs tabular-nums text-muted-foreground">{{ rows ? n(k) : '' }}</span></TabsTrigger>
      </TabsList>
    </Tabs>

    <div class="overflow-x-auto rounded-lg border">
      <Table>
        <TableHeader><TableRow>
          <TableHead class="min-w-56">项目 / 客户</TableHead><TableHead v-if="platform" class="max-sm:hidden">服务商</TableHead><TableHead class="max-sm:hidden">所在市</TableHead>
          <TableHead class="min-w-40 max-sm:hidden">提示</TableHead><TableHead class="max-sm:hidden">提交时间</TableHead><TableHead class="max-sm:hidden">状态</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 4" :key="i"><TableCell colspan="6"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="a in rows" v-else :key="a.id" class="cursor-pointer" :class="cur?.id === a.id ? 'bg-muted/50' : ''" :data-testid="`app-row-${a.id}`" @click="open(a)">
            <TableCell><div class="font-medium">{{ a.project_name }}</div><div class="text-xs text-muted-foreground">{{ a.customer_name }} · {{ a.station_type_name }}</div>
              <div class="mt-1.5 flex flex-wrap items-center gap-1.5 sm:hidden" data-testid="app-row-mobile-meta"><Badge variant="outline" class="gap-1.5 whitespace-nowrap"><span class="size-1.5 rounded-full" :class="appDot[a.status]" />{{ APP_STATUS[a.status] }}</Badge><ProjectFlags :flags="a.flags" compact /><span class="text-xs text-muted-foreground">{{ platform ? a.agent.name + ' · ' : '' }}{{ cityLabel(a.city_code) }}</span></div></TableCell>
            <TableCell v-if="platform" class="whitespace-nowrap max-sm:hidden">{{ a.agent.name }}</TableCell>
            <TableCell class="whitespace-nowrap max-sm:hidden">{{ cityLabel(a.city_code) }}</TableCell>
            <TableCell class="max-sm:hidden"><ProjectFlags :flags="a.flags" compact /><span v-if="!a.flags.cross_region && !a.flags.city_mismatch && !hasDup(a)" class="text-muted-foreground">—</span></TableCell>
            <TableCell class="whitespace-nowrap tabular-nums text-muted-foreground max-sm:hidden">{{ fmt(a.created_at) }}</TableCell>
            <TableCell class="max-sm:hidden"><Badge variant="outline" class="gap-1.5 whitespace-nowrap"><span class="size-1.5 rounded-full" :class="appDot[a.status]" />{{ APP_STATUS[a.status] }}</Badge></TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell colspan="6" class="h-24 text-center text-muted-foreground">{{ loadErr || (tab === 'pending' ? (platform ? '没有待审核的登记' : '没有在审的登记') : '暂无记录') }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" />

    <Sheet :open="!!cur" @update:open="(o) => !o && (cur = null)">
      <SheetContent v-if="cur" class="flex w-full flex-col gap-0 p-0 sm:max-w-lg" data-testid="app-sheet">
        <SheetHeader class="border-b px-6 py-4">
          <div class="flex items-center gap-2"><Badge variant="outline" class="gap-1.5"><span class="size-1.5 rounded-full" :class="appDot[cur.status]" />{{ APP_STATUS[cur.status] }}</Badge><span class="text-xs text-muted-foreground">登记单 #{{ cur.id }}</span></div>
          <SheetTitle class="text-lg">{{ cur.project_name }}</SheetTitle>
          <SheetDescription>{{ cur.customer_name }}</SheetDescription>
        </SheetHeader>
        <div class="flex flex-1 flex-col gap-5 overflow-y-auto px-6 py-5 text-sm">
          <div v-if="cur.flags.city_mismatch" class="flex gap-2.5 rounded-lg border border-destructive/40 bg-destructive/5 p-4" data-testid="app-city-mismatch">
            <MapPinX class="mt-0.5 size-4 shrink-0 text-destructive" />
            <div><div class="font-medium text-destructive">所选与地址不一致</div>
              <p class="mt-0.5">所选 <b>{{ cityLabel(cur.city_code) }}</b>，地址里是 <b>{{ cityLabel(cur.flags.address_city) }}</b>。</p>
              <p class="mt-0.5 text-muted-foreground">已按所选入库，通过后项目所在市也是所选的；判跨区两个市都算。请核对后再审。</p></div>
          </div>
          <div v-if="cur.flags.cross_region || hasDup(cur)" class="flex flex-col gap-3 rounded-lg border border-[var(--ui-warning)]/40 bg-[var(--ui-warning)]/8 p-4" data-testid="app-flags">
            <div v-if="cur.flags.cross_region" class="flex gap-2.5"><MapPinned class="mt-0.5 size-4 shrink-0 text-[var(--ui-warning-ink)]" /><div><div class="font-medium">跨区</div><p class="mt-0.5 text-muted-foreground">{{ crossText }}</p></div></div>
            <div v-if="hasDup(cur)" class="flex gap-2.5">
              <Copy class="mt-0.5 size-4 shrink-0 text-[var(--ui-warning-ink)]" />
              <div class="min-w-0 flex-1">
                <div class="font-medium">{{ cur.flags.duplicates ? (cur.flags.dup_level === 'strong' ? '疑似重复：信用代码相同' : '疑似重复：地址相近') : cur.flags.duplicate_hint }}</div>
                <p v-if="!cur.flags.duplicates" class="mt-0.5 text-muted-foreground">平台审核时会核对，不影响你提交。</p>
                <div v-else class="mt-1.5 flex flex-col gap-1">
                  <button v-for="d in cur.flags.duplicates" :key="d.kind + d.id" type="button" class="group flex items-center gap-2 rounded-md border bg-background px-2.5 py-1.5 text-left hover:border-foreground/30" :data-testid="`dup-${d.kind}-${d.id}`" @click="goDup(d)">
                    <span class="min-w-0 flex-1 truncate">{{ d.name }}</span>
                    <span class="shrink-0 text-xs text-muted-foreground">{{ d.kind === 'station' ? '已有项目' : '另一张在审单' }}</span><ArrowUpRight class="size-3.5 shrink-0 text-muted-foreground group-hover:text-foreground" />
                  </button>
                </div>
              </div>
            </div>
          </div>
          <div v-if="cur.review_comment" class="rounded-lg border px-4 py-3" :class="cur.status === 'rejected' ? 'border-destructive/40 bg-destructive/5' : ''" data-testid="app-comment">
            <div class="text-xs text-muted-foreground">审核意见 · {{ fmt(cur.reviewed_at) }}</div><p class="mt-1">{{ cur.review_comment }}</p>
          </div>
          <dl class="grid grid-cols-[6.5rem_1fr] gap-x-4 gap-y-2.5">
            <template v-for="r in [field('服务商', cur.agent.name), field('信用代码', cur.credit_code || '未填'), field('地址', cur.address), field('所在市', `${cityLabel(cur.city_code)}${cur.flags.city_mismatch ? `（所选；地址里是${cityLabel(cur.flags.address_city)}）` : cur.flags.city_source === 'manual' ? '（提交人选的）' : ''}`),
              field('站房类型', cur.station_type_name), field('客户联系人', [cur.contact_name, cur.contact_phone].filter(Boolean).join(' ') || '未填'), field('备注', cur.note || '—'),
              field('提交人', `${cur.submitted_by_login || '—'} · ${fmt(cur.created_at)}`)]" :key="r.k">
              <dt class="text-muted-foreground">{{ r.k }}</dt><dd class="min-w-0 break-words">{{ r.v }}</dd>
            </template>
            <template v-if="cur.station_id"><dt class="text-muted-foreground">项目</dt><dd><button type="button" class="inline-flex items-center gap-1 font-mono text-primary hover:underline" @click="router.push(`/projects/${cur.station_id}`)">{{ cur.station_code }}<ArrowUpRight class="size-3.5" /></button></dd></template>
          </dl>
        </div>
        <SheetFooter v-if="cur.status === 'pending' && rw" class="flex-row justify-end gap-2 border-t px-6 py-3">
          <template v-if="platform">
            <Button variant="outline" class="text-destructive hover:text-destructive" data-testid="app-reject" @click="ask('reject')">驳回…</Button>
            <Button data-testid="app-approve" @click="ask('approve')">通过</Button>
          </template>
          <Button v-else variant="outline" data-testid="app-withdraw" @click="ask('withdraw')">撤回登记</Button>
        </SheetFooter>
        <!-- 放在 SheetContent 里：嵌套挂载，确认框才会叠在抽屉遮罩之上 -->
        <Dialog :open="act === 'approve' || act === 'withdraw'" @update:open="(o) => !o && (act = null)">
          <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-md', DIALOG_TOUCH]" data-testid="app-act-dialog">
            <DialogHeader>
              <DialogTitle>{{ act === 'approve' ? `通过「${cur?.project_name}」？` : `撤回「${cur?.project_name}」？` }}</DialogTitle>
              <DialogDescription data-testid="approve-desc">{{ act === 'approve' ? `将为${cur?.customer_name}建客户（同信用代码则复用）和项目，挂在${cur?.agent.name}名下。${flow ? '项目进入「跟进」阶段，暂不开通年费许可；签合同后在项目详情「标记已签合同」时填许可日期。' : ''}` : '撤回后这张单子不再审核；要接着做，重新登记一张。' }}</DialogDescription>
            </DialogHeader>
            <template v-if="act === 'approve'">
              <fieldset v-if="!flow" class="grid grid-cols-1 gap-3 rounded-lg border p-3 sm:grid-cols-2" data-testid="approve-license">
                <legend class="px-1 text-sm font-medium">年费许可</legend>
                <label class="flex flex-col gap-1.5 text-sm"><span class="text-muted-foreground">起始日</span><DatePicker v-model="licStart" class="max-md:h-10" data-testid="lic-start" /></label>
                <label class="flex flex-col gap-1.5 text-sm"><span class="text-muted-foreground">到期日</span><DatePicker v-model="licEnd" :min="licStart" :invalid="!licOk" class="max-md:h-10" data-testid="lic-end" /></label>
                <p class="text-xs sm:col-span-2" :class="licOk ? 'text-muted-foreground' : 'text-destructive'">{{ licOk ? `共 ${Math.round((new Date(licEnd) - new Date(licStart)) / 864e5) + 1} 天。到期前 30 天、7 天在站内提醒，过期后 15 天宽限期。` : '到期日不能早于起始日' }}</p>
              </fieldset>
              <label for="approve-comment" class="text-sm">意见（选填）</label>
              <textarea id="approve-comment" v-model="comment" rows="2" maxlength="500" class="w-full rounded-md border border-input bg-transparent px-3 py-2 text-base outline-none md:text-sm focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/[0.13]" />
            </template>
            <p v-if="actErr" class="text-sm text-destructive">{{ actErr }}</p>
            <DialogFooter>
              <Button variant="outline" class="max-md:h-10" data-testid="act-cancel" @click="act = null">取消</Button>
              <Button class="max-md:h-10" :disabled="busy || (act === 'approve' && !licOk)" data-testid="act-ok" @click="run()">{{ busy ? '处理中…' : act === 'approve' ? (flow ? '通过，进入跟进' : '通过并建项目') : '撤回' }}</Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        <ConfirmDanger v-if="cur" :open="act === 'reject'" :expect="cur.project_name" expect-label="项目名" :busy="busy" :error="actErr" :blocked="!comment.trim()"
          :title="`驳回「${cur.project_name}」？`" description="驳回后服务商在「我的登记」里看到你的意见；改好后得重新提交一张登记单。" confirm-text="驳回"
          @update:open="(o) => !o && (act = null)" @confirm="run">
          <label for="reject-comment">驳回意见 <span class="text-destructive">*</span></label>
          <textarea id="reject-comment" v-model="comment" rows="3" maxlength="500" placeholder="说明原因，服务商会看到" data-testid="reject-comment" class="w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/[0.13]" />
        </ConfirmDanger>
      </SheetContent>
    </Sheet>


    <ApplicationDrawer v-model:open="drawer" @submitted="load" @view="(a) => { tab = 'pending'; open(a) }" />
  </div>
</template>
