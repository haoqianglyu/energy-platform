<script setup>
// 设备库（二期第 4 段）：一行一台实物，服务端筛选分页（/api/admin/assets）。点行开右侧抽屉（只读 + 履历），危险操作在详情页。
// 平台管理员：单台录入（类别 → 品牌 → 型号 Combobox 级联）、批量导入、勾选分配 / 收回。代理商管理员只看本代理商名下，没有这些按钮。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, watch, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Plus, Upload, Search, X, Send, Undo2, Warehouse, Handshake, PlugZap, Wifi, Wrench } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import Combobox from '@/components/form/Combobox.vue'
import { useAgentOptions } from '../agentOptions.js'
import AssetPanel from '../components/drawer/AssetPanel.vue'
import ImportWizard from '../components/ImportWizard.vue'
import { api, errText } from '../api.js'
import { can, me } from '../me.js'
import { ago } from '../ledger.js'
import { useListDrawer } from '../drawer.js'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import { ASSET_STATUS, ASSET_TONE, STATUS_FILTERS, runState, RUN, modelLabel } from '../assets.js'

const route = useRoute(), router = useRouter()
const isPlat = computed(() => me.value?.caps?.registry?.scope === 'platform' && can('registry', 'rw'))
const now = ref(Date.now())
// 服务端页码分页（列表分页规范 P4）：筛选 / 页码 / 每页条数进地址栏，切筛选回第一页
const F0 = { status: '', category: '', agent_id: '', batch_id: '', q: '' }
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20, debounce: { q: 250 }, filters: F0, fetch: (p) => api.assets(p) })
if (route.query.batch && !route.query.batch_id) list.filters.batch_id = String(route.query.batch)   // 旧链接 ?batch=
const f = list.filters
const agentSel = computed({ get: () => (f.agent_id ? +f.agent_id : null), set: (v) => { f.agent_id = v == null ? '' : String(v) } })
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const loadErr = computed(() => (list.error ? `加载失败（${errText(list.error)}）` : ''))
watch(() => list.items, () => { now.value = Date.now() })
const load = () => list.reload()
const cats = ref([]), brands = ref([])
const ag = useAgentOptions()   // 代理商下拉远程搜索（列表分页规范第 7 项）
const counts = ref({})
const tiles = computed(() => (isPlat.value ? ['in_stock', 'allocated', 'installed', 'online', 'repair'] : ['allocated', 'installed', 'online', 'repair']))
// 统计卡加色（tokens.md §2.1 / §3）：在库、已分配是盘点 → 设备橄榄；已安装、维修中是状态色；
// 在线是已安装的子集，只给图标块上色、不画色条（同一状态一排只画一次）。数量为 0 一律退回灰。
const TILE = { in_stock: ['在库', 'device', Warehouse], allocated: ['已分配', 'device', Handshake], installed: ['已安装', 'success', PlugZap], online: ['在线', 'success', Wifi, true], repair: ['维修中', 'warning', Wrench] }
const tone = (k) => (counts.value[k] ? TILE[k][1] : 'none')
// 代理商看不到在库的设备，「在库」页签对他永远是空的
const statusTabs = computed(() => STATUS_FILTERS.filter(([v]) => isPlat.value || v !== 'in_stock'))
async function loadCounts() {
  // 生命周期状态的数量一次 facets 拿到（规范 §3.6）。「在线」是算出来的、且是「已安装」的子集，不并进 facets=status
  // （P4 Fable 决定：保持单独请求，数字和点卡片后列表同一条 WHERE；变慢时再做独立的 facets=online 维度）
  const ks = tiles.value
  const [fc, on] = await Promise.all([api.assets({ facets: 'status', page_size: 1 }).then((r) => r.facets?.status || {}).catch(() => null),
    api.assets({ status: 'online', page_size: 1 }).then((r) => r.total).catch(() => null)])
  counts.value = Object.fromEntries(ks.map((k) => [k, k === 'online' ? on : (fc ? fc[k] || 0 : null)]))
}
onMounted(async () => {
  loadCounts()
  const [c, b] = await Promise.all([api.modelCategories(), api.modelBrands()].map((p) => p.catch(() => [])))
  cats.value = c; brands.value = b
  if (isPlat.value) { ag.search(''); ag.ensure(agentSel.value) }
})
// 勾选只在当前页内有效：翻页 / 改筛选 / 改每页条数就清掉，免得批量栏的台数和实际处理的对不上
watch(() => [list.page, list.pageSize, JSON.stringify(list.filters)], () => sel.clear())
const anyFilter = computed(() => f.status || f.category || f.agent_id || f.batch_id || f.q)
const reset = () => Object.assign(f, { ...F0 })
const catFilterOpts = computed(() => cats.value.map((c) => ({ value: c.code, label: c.name, group: c.group_name || '未分组' })))
const agentOpts = ag.options(computed(() => agentSel.value), (a) => ({ value: a.id, label: a.name, hint: a.status === 'active' ? '' : '已停用' }), (a) => !a.is_direct)

// 点行开抽屉（?open=<id>）
const { current: cur, close: closeRow, step, rowAttrs, narrow } = useListDrawer(rows)

// ---------- 勾选 + 批量分配 / 收回（只给平台管理员）----------
const sel = reactive(new Set())
const selRows = computed(() => (rows.value || []).filter((a) => sel.has(a.id)))
const toggle = (id) => (sel.has(id) ? sel.delete(id) : sel.add(id))
const allOn = computed(() => !!rows.value?.length && rows.value.every((a) => sel.has(a.id)))
const toggleAll = () => (allOn.value ? sel.clear() : rows.value.forEach((a) => sel.add(a.id)))
const bd = reactive({ open: false, kind: 'allocate', agent: null, busy: false, err: '' })
// 批量分配框单独一组选项：保留已选的 bd.agent（不随筛选栏搜索结果变）
const bdOpts = ag.options(computed(() => bd.agent), (a) => ({ value: a.id, label: a.name }), (a) => !a.is_direct && a.status === 'active')
const eligible = computed(() => selRows.value.filter((a) => a.status === (bd.kind === 'allocate' ? 'in_stock' : 'allocated')))
const openBatch = (kind) => Object.assign(bd, { open: true, kind, agent: null, busy: false, err: '' })
async function doBatch() {
  bd.busy = true; bd.err = ''
  try {
    const ids = eligible.value.map((a) => a.id)
    if (bd.kind === 'allocate') await api.allocateAssets(ids, bd.agent); else await api.recallAssets(ids)
    const n = ag.byId(bd.agent)?.name
    toast.success(bd.kind === 'allocate' ? `已把 ${ids.length} 台分配给「${n}」` : `已收回 ${ids.length} 台`); bd.open = false; sel.clear(); load(); loadCounts()
  } catch (e) { bd.err = errText(e) } finally { bd.busy = false }
}

// ---------- 单台录入：类别 → 品牌 → 型号 级联 ----------
const ed = reactive({ open: false, busy: false, err: '', f: {} })
// 级联按需请求（型号可能上百个）：类别 / 品牌只列有已启用型号的（数量来自 facets），型号按类别 + 品牌取，搜索走服务端
const ent = reactive({ catN: {}, brandN: {}, models: [], mTotal: 0, mq: '', picked: null })
function openEntry() {
  Object.assign(ed, { open: true, busy: false, err: '', f: { category: '', brand_id: null, model_id: null, sn: '', noSn: false, mfg_date: '', warranty_until: '', mac: '', dev_eui: '', note: '' } })
  Object.assign(ent, { catN: {}, brandN: {}, models: [], mTotal: 0, mq: '', picked: null })
  api.models({ status: 'active', facets: 'category', page_size: 1 }).then((r) => { ent.catN = r.facets?.category || {} }).catch(() => {})
}
const entryCats = computed(() => cats.value.filter((c) => c.status === 'active' && ent.catN[c.code])
  .map((c) => ({ value: c.code, label: c.name, group: c.group_name || '未分组', hint: `${ent.catN[c.code]} 个型号` })))
watch(() => ed.f.category, async (cc) => {
  ent.brandN = {}
  if (!cc) { ed.f.brand_id = null; return }
  const r = await api.models({ status: 'active', category: cc, facets: 'brand', page_size: 1 }).catch(() => null)
  if (cc !== ed.f.category) return
  ent.brandN = r?.facets?.brand || {}
  if (ed.f.brand_id != null && !ent.brandN[ed.f.brand_id]) ed.f.brand_id = null
})
const entryBrands = computed(() => brands.value.filter((b) => ent.brandN[b.id]).map((b) => ({ value: b.id, label: b.name, hint: `${ent.brandN[b.id]} 个型号` })))
let mseq = 0, mqt
async function loadEntryModels(fresh) {
  const my = ++mseq, x = ed.f
  if (!x.category || x.brand_id == null) { Object.assign(ent, { models: [], mTotal: 0 }); x.model_id = null; return }
  const r = await api.models({ status: 'active', category: x.category, brand_id: x.brand_id, q: ent.mq.trim() || null, sort: 'model_no', page_size: 100 }).catch(() => null)
  if (my !== mseq) return
  ent.models = r?.items || []; ent.mTotal = r?.total || 0
  if (fresh) { x.model_id = ent.models.length === 1 && ent.mTotal === 1 ? ent.models[0].id : null; ent.picked = x.model_id != null ? ent.models[0] : null }
}
// 换类别 / 品牌：立刻清掉旧型号和选项（请求回来前不能用旧型号提交），并取消残留的搜索防抖
watch(() => [ed.f.category, ed.f.brand_id], () => { clearTimeout(mqt); Object.assign(ent, { mq: '', models: [], mTotal: 0, picked: null }); ed.f.model_id = null; loadEntryModels(true) })
function onModelSearch(t) { if (t === ent.mq) return; ent.mq = t; clearTimeout(mqt); mqt = setTimeout(() => loadEntryModels(false), 250) }
watch(() => ed.f.model_id, (id) => { if (id != null) ent.picked = ent.models.find((m) => m.id === id) || ent.picked })
// 已选的型号不在当前搜索结果里时也留在选项里，触发按钮才显示得出名字
const entryModels = computed(() => {
  const ms = ent.picked && ent.picked.id === ed.f.model_id && !ent.models.some((m) => m.id === ent.picked.id) ? [ent.picked, ...ent.models] : ent.models
  return ms.map((m) => ({ value: m.id, label: m.model_no, hint: m.name }))
})
const modelEmpty = computed(() => (ent.mTotal > ent.models.length ? `只列前 ${ent.models.length} 个，输入型号缩小范围` : '没有匹配项'))
const entryOk = computed(() => ed.f.model_id != null && (ed.f.noSn || ed.f.sn.trim()))
async function saveEntry() {
  ed.busy = true; ed.err = ''
  const x = ed.f, hw = Object.fromEntries([['mac', x.mac.trim()], ['dev_eui', x.dev_eui.trim()]].filter(([, v]) => v))
  try {
    const a = await api.createAsset({ model_id: x.model_id, sn: x.noSn ? null : x.sn.trim(), mfg_date: x.mfg_date || null, warranty_until: x.warranty_until || null, hw, note: x.note.trim() })
    ed.open = false; toast.success(`已录入 ${a.model.model_no}，资产编码 ${a.asset_code}`)
    Object.assign(f, { ...F0 }); await load(); loadCounts(); list.setQuery({ open: String(a.id) })
  } catch (e) { ed.err = errText(e) } finally { ed.busy = false }
}

const imp = ref(false)
// 导入完只看这一批：清掉别的筛选（否则停在「在线」之类的筛选上会显示 0 台）
function imported(bid) { Object.assign(f, { ...F0, batch_id: String(bid) }); loadCounts() }
const segBtn = (on) => ['h-8 shrink-0 rounded-md px-3 text-sm transition-colors', on ? 'bg-background font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground']
const label = 'text-sm font-medium', field = 'flex flex-col gap-1.5'
</script>

<template>
  <div class="flex w-full min-w-0 flex-col gap-6" data-testid="registry-page">
    <div class="flex flex-wrap items-start justify-between gap-4">
      <div class="min-w-0">
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />设备库</h1>
        <p class="mt-1 max-w-2xl text-sm text-muted-foreground">{{ isPlat ? '每一台实物按 SN 登记一次，分配给代理商后才能配进项目。' : '分配到本代理商名下的设备。配进项目在项目详情里做。' }}</p>
      </div>
      <div v-if="isPlat" class="flex flex-wrap gap-2">
        <Button variant="outline" data-testid="asset-import" @click="imp = true"><Upload />批量导入</Button>
        <Button data-testid="asset-new" @click="openEntry"><Plus />录入设备</Button>
      </div>
    </div>

    <!-- 状态计数兼筛选：点哪个就筛哪个 -->
    <div class="grid grid-cols-[repeat(auto-fit,minmax(9.5rem,1fr))] gap-3" data-testid="asset-counts">
      <button v-for="k in tiles" :key="k" type="button" :aria-pressed="f.status === k"
        class="ac-stat rounded-lg border bg-card px-4 py-3 max-sm:last:odd:col-span-2" :data-ac="TILE[k][3] ? undefined : tone(k)" :data-testid="`count-${k}`" @click="f.status = f.status === k ? '' : k">
        <div class="flex items-center justify-between gap-2 text-sm" :class="f.status === k ? 'font-medium text-foreground' : 'text-muted-foreground'">
          <span class="truncate">{{ TILE[k][0] }}</span><span class="ac-ico -my-1" :data-ac="TILE[k][3] ? tone(k) : undefined"><component :is="TILE[k][2]" /></span>
        </div>
        <div class="mt-1 font-serif text-2xl font-semibold tabular-nums">{{ counts[k] ?? '—' }}</div>
      </button>
    </div>

    <div class="flex flex-col gap-3">
      <div class="-mx-1 flex gap-1 overflow-x-auto px-1"><div class="flex gap-1 rounded-lg bg-muted p-1" role="tablist" aria-label="按状态筛选">
        <button v-for="[v, t] in statusTabs" :key="v" type="button" role="tab" :aria-selected="f.status === v" :class="segBtn(f.status === v)" :data-testid="`st-${v || 'all'}`" @click="f.status = v">{{ t }}</button>
      </div></div>
      <div class="flex flex-wrap items-center gap-2">
        <div class="relative w-full sm:w-72">
          <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input v-model="f.q" placeholder="搜索 SN 或资产编码…" class="pl-8" data-testid="asset-search" />
        </div>
        <Combobox v-model="f.category" :options="catFilterOpts" placeholder="全部类别" search-placeholder="搜索类别…" clear-text="全部类别" class="w-full sm:w-44" data-testid="f-cat" />
        <Combobox v-if="isPlat" v-model="agentSel" :options="agentOpts" placeholder="全部代理商" search-placeholder="搜索代理商…" clear-text="全部代理商" class="w-full sm:w-56" remote data-testid="f-agent" @search="ag.search" />
        <span v-if="f.batch_id" class="flex items-center gap-1 rounded-md border px-2 py-1 text-sm" data-testid="f-batch">导入批次 #{{ f.batch_id }}<button type="button" aria-label="去掉批次筛选" @click="f.batch_id = ''"><X class="size-3.5" /></button></span>
        <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="reset">重置<X /></Button>
      </div>
    </div>

    <!-- 手机：卡片 -->
    <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="asset-cards">
      <template v-if="!rows"><div v-for="i in 4" :key="i" class="p-4"><Skeleton class="h-10 w-full" /></div></template>
      <div v-for="a in rows" v-else :key="a.id" v-bind="rowAttrs(a)" role="button" class="flex cursor-pointer gap-3 p-4 text-sm hover:bg-muted/50 data-[state=selected]:bg-muted" :data-testid="`asset-card-${a.id}`">
        <input v-if="isPlat" type="checkbox" class="appearance-auto mt-1 size-4 shrink-0 accent-primary" :checked="sel.has(a.id)" :aria-label="`选中 ${a.sn}`" @click.stop="toggle(a.id)" />
        <div class="flex min-w-0 flex-1 flex-col gap-1">
          <div class="flex items-baseline justify-between gap-3"><span class="min-w-0 truncate font-medium" :title="modelLabel(a).title || modelLabel(a).main">{{ modelLabel(a).main }}<span v-if="modelLabel(a).placeholder" class="ml-1.5 text-xs font-normal text-muted-foreground">型号未登记</span></span><span class="ac-badge shrink-0" :data-ac="ASSET_TONE[a.status]">{{ ASSET_STATUS[a.status] }}</span></div>
          <div class="truncate font-mono text-xs text-muted-foreground">{{ a.sn }}</div>
          <div class="flex items-center justify-between gap-3 text-xs text-muted-foreground"><span class="truncate">{{ a.project?.name || a.agent?.name || '平台库' }}</span>
            <span v-if="runState(a) !== 'na'" class="flex shrink-0 items-center gap-1.5"><span class="size-1.5 rounded-full" :class="RUN[runState(a)][1]" />{{ RUN[runState(a)][0] }}</span></div>
        </div>
      </div>
      <div v-if="rows && !rows.length" class="p-8 text-center text-sm text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的设备' : isPlat ? '还没有登记设备。点「录入设备」或「批量导入」。' : '还没有分配到本代理商的设备。') }}</div>
    </div>

    <div class="hidden min-w-0 overflow-x-auto rounded-lg border md:block" data-testid="asset-table-wrap">
      <Table class="min-w-[760px] table-fixed">
        <TableHeader><TableRow>
          <TableHead v-if="isPlat" class="w-11"><input type="checkbox" class="appearance-auto size-4 accent-primary align-middle" :checked="allOn" aria-label="全选本页" data-testid="sel-all" @change="toggleAll" /></TableHead>
          <TableHead class="w-[24%]">型号</TableHead><TableHead class="w-[30%]">SN</TableHead><TableHead class="w-24">状态</TableHead><TableHead v-if="isPlat" class="w-[15%]">代理商</TableHead><TableHead>所在项目</TableHead><TableHead class="w-20">运行</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 8" :key="i"><TableCell :colspan="7"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="a in rows" v-else :key="a.id" v-bind="rowAttrs(a)" class="cursor-pointer" :data-testid="`asset-row-${a.id}`">
            <TableCell v-if="isPlat" @click.stop><input type="checkbox" class="appearance-auto size-4 accent-primary align-middle" :checked="sel.has(a.id)" :aria-label="`选中 ${a.sn}`" :data-testid="`sel-${a.id}`" @change="toggle(a.id)" /></TableCell>
            <TableCell :title="modelLabel(a).title || `${modelLabel(a).main}（${modelLabel(a).sub}）`"><div class="truncate font-medium">{{ modelLabel(a).main }}</div><div class="truncate text-xs text-muted-foreground">{{ modelLabel(a).sub }}</div></TableCell>
            <TableCell class="truncate font-mono text-xs" :title="a.sn">{{ a.sn }}</TableCell>
            <TableCell><span class="ac-badge" :data-ac="ASSET_TONE[a.status]">{{ ASSET_STATUS[a.status] }}</span></TableCell>
            <TableCell v-if="isPlat" class="truncate" :class="!a.agent && 'text-muted-foreground'" :title="a.agent?.name || ''">{{ a.agent?.name || '—' }}</TableCell>
            <TableCell class="truncate" :class="!a.project && 'text-muted-foreground'" :title="a.project?.name || ''">{{ a.project?.name || '—' }}</TableCell>
            <TableCell class="whitespace-nowrap"><span v-if="runState(a) !== 'na'" class="flex items-center gap-1.5" :title="a.last_data_at ? `最近数据 ${ago(a.last_data_at, now)}` : ''"><span class="size-1.5 rounded-full" :class="RUN[runState(a)][1]" />{{ RUN[runState(a)][0] }}</span><span v-else class="text-muted-foreground">—</span></TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell :colspan="7" class="h-24 text-center text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的设备' : isPlat ? '还没有登记设备。点「录入设备」或「批量导入」。' : '还没有分配到本代理商的设备。') }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" />

    <!-- 批量栏 -->
    <div v-if="isPlat && sel.size" class="ui-scope sticky bottom-4 z-30 mx-auto flex w-fit max-w-full flex-wrap items-center gap-2 rounded-xl border bg-background px-3 py-2 shadow-lg" data-testid="batch-bar">
      <span class="px-1 text-sm">已选 <b class="tabular-nums">{{ sel.size }}</b> 台</span>
      <Button size="sm" data-testid="batch-allocate" @click="openBatch('allocate')"><Send />分配给代理商</Button>
      <Button size="sm" variant="outline" data-testid="batch-recall" @click="openBatch('recall')"><Undo2 />收回</Button>
      <Button size="sm" variant="ghost" @click="sel.clear()">清除</Button>
    </div>

    <Dialog :open="bd.open" :modal="false" @update:open="(o) => !bd.busy && (bd.open = o)">
      <DialogContent class="sm:max-w-md" data-testid="batch-dialog">
        <DialogHeader><DialogTitle>{{ bd.kind === 'allocate' ? '分配给代理商' : '从代理商收回' }}</DialogTitle>
          <DialogDescription>{{ bd.kind === 'allocate' ? '分配后代理商才能把这些设备配进自己的项目。' : '收回后设备回到平台库。已装进项目的要先移出。' }}</DialogDescription></DialogHeader>
        <p class="text-sm">将处理 <b class="tabular-nums" data-testid="batch-n">{{ eligible.length }}</b> 台<template v-if="eligible.length < sel.size">；另有 {{ sel.size - eligible.length }} 台不是「{{ bd.kind === 'allocate' ? '在库' : '已分配' }}」，会跳过</template>。</p>
        <div v-if="bd.kind === 'allocate'" :class="field"><label :class="label" for="bd-agent">代理商</label>
          <Combobox id="bd-agent" v-model="bd.agent" :options="bdOpts" placeholder="选择代理商" search-placeholder="搜索代理商…" remote data-testid="bd-agent" @search="ag.search" /></div>
        <p v-if="bd.err" class="text-sm text-destructive" role="alert">{{ bd.err }}</p>
        <DialogFooter><Button variant="outline" @click="bd.open = false">取消</Button>
          <Button :disabled="!eligible.length || (bd.kind === 'allocate' && bd.agent == null) || bd.busy" data-testid="bd-confirm" @click="doBatch">{{ bd.busy ? '提交中…' : bd.kind === 'allocate' ? `分配 ${eligible.length} 台` : `收回 ${eligible.length} 台` }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <Dialog :open="ed.open" :modal="false" @update:open="(o) => !ed.busy && (ed.open = o)">
      <DialogContent class="sm:max-w-lg" data-testid="entry-dialog">
        <DialogHeader><DialogTitle>录入设备</DialogTitle><DialogDescription>按 类别 → 品牌 → 型号 选。只列出已启用、有已发布点表的型号；没有的先去型号库建。</DialogDescription></DialogHeader>
        <div class="grid gap-4 sm:grid-cols-3">
          <div :class="field"><label :class="label" for="ed-cat">类别</label><Combobox id="ed-cat" v-model="ed.f.category" :options="entryCats" placeholder="选择类别" search-placeholder="搜索类别…" :group-in-trigger="false" data-testid="ed-cat" /></div>
          <div :class="field"><label :class="label" for="ed-brand">品牌</label><Combobox id="ed-brand" v-model="ed.f.brand_id" :options="entryBrands" :disabled="!ed.f.category" :placeholder="ed.f.category ? '选择品牌' : '先选类别'" search-placeholder="搜索品牌…" data-testid="ed-brand" /></div>
          <div :class="field"><label :class="label" for="ed-model">型号</label><Combobox id="ed-model" v-model="ed.f.model_id" :options="entryModels" :empty="modelEmpty" :disabled="ed.f.brand_id == null" :placeholder="ed.f.brand_id != null ? '选择型号' : '先选品牌'" search-placeholder="搜索型号…" data-testid="ed-model" @search="onModelSearch" /></div>
          <div :class="field" class="sm:col-span-2"><label :class="label" for="ed-sn">SN</label><Input id="ed-sn" v-model="ed.f.sn" maxlength="80" :disabled="ed.f.noSn" placeholder="铭牌上的序列号" class="font-mono" data-testid="ed-sn" />
            <label class="flex items-center gap-2 text-xs text-muted-foreground"><input v-model="ed.f.noSn" type="checkbox" class="appearance-auto size-3.5 accent-primary" />铭牌看不清，用资产编码代替</label></div>
          <div :class="field"><label :class="label" for="ed-mfg">出厂日期</label><Input id="ed-mfg" v-model="ed.f.mfg_date" type="date" /></div>
          <div :class="field"><label :class="label" for="ed-wu">质保到期</label><Input id="ed-wu" v-model="ed.f.warranty_until" type="date" /></div>
          <div :class="field"><label :class="label" for="ed-mac">MAC <span class="font-normal text-muted-foreground">（可空）</span></label><Input id="ed-mac" v-model="ed.f.mac" maxlength="64" class="font-mono" /></div>
          <div :class="field"><label :class="label" for="ed-eui">DevEUI <span class="font-normal text-muted-foreground">（可空）</span></label><Input id="ed-eui" v-model="ed.f.dev_eui" maxlength="64" class="font-mono" /></div>
          <div :class="field" class="sm:col-span-3"><label :class="label" for="ed-note">备注</label><Input id="ed-note" v-model="ed.f.note" maxlength="200" /></div>
        </div>
        <p v-if="ed.err" class="text-sm text-destructive" role="alert">{{ ed.err }}</p>
        <DialogFooter><Button variant="outline" @click="ed.open = false">取消</Button><Button :disabled="!entryOk || ed.busy" data-testid="ed-save" @click="saveEntry">{{ ed.busy ? '提交中…' : '录入' }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <ImportWizard v-if="isPlat" v-model:open="imp" :cats="cats" @done="imported" />
    <AssetPanel :asset="cur" :now="now" :narrow="narrow" @close="closeRow" @step="step" />
  </div>
</template>
