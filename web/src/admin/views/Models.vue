<script setup>
// 型号库（二期第 2 段，计划 §2.1 / §6.1）：型号 / 品牌 / 类别三个页签。接口 /api/admin/models*（newco/api_admin_models.py）。
// 写入口只对 can('models','rw')（平台管理员）显示；服务商管理员只读，后端也只给启用的型号和已发布版本。
// P2-07（开关 AGENT_MODELS）：开时服务商（own）的型号页签里分「公共型号」「我的型号」，能新建自己的型号和品牌、改自己的品牌；
// 平台看得到私有的归哪家。关时和以前一样。
// 用电大类页签（P1-14）：ENERGY_CONFIG 开、平台 / 服务商侧才出（EnergyDictTab，只有平台管理员能改）。
// 3D 图元模板清单（/api/admin/model-library）不在这里，看板「3D 图元库」页还在用；新建型号的模板下拉用 /api/admin/models/twin-templates。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Search, X, Plus, Lock, Eye, MoreHorizontal, CircleAlert } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import Combobox from '@/components/form/Combobox.vue'
import FacetFilter from '../components/FacetFilter.vue'
import ConfirmDanger from '../components/ConfirmDanger.vue'
import { api, errText } from '../api.js'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import { can } from '../me.js'
import { MODEL_STATUS, MODEL_TONE, VERIFY, ROLE, ON_TONE, brandDupHint, dupScope, twinOptions, specOn, ownModels, ownCat, brandFits, TOUCH } from '../models.js'
import EnergyDictTab from '../components/EnergyDictTab.vue'
import { me } from '../me.js'
import { canSeeEnergy } from '../energy.js'
import ModelFormFields from '../components/ModelFormFields.vue'
import { formsOn, blankRated, missing as formMissing, ratedBody } from '../modelForms.js'

const route = useRoute(), router = useRouter()
const rw = computed(() => can('models', 'rw'))
const own = computed(() => ownModels(me.value))
const canEditBrand = (b) => rw.value || (own.value && b.mine === true)
const energy = computed(() => canSeeEnergy(me.value))
// 页签随 me 更新（评审 r1 建议 8，同 ProjectDetail）：开关 / 权限变了，看不见的页签回落型号页，地址里要的页签可见了就切过去
const TABS = computed(() => ['models', 'brands', 'categories', 'station_types', ...(energy.value ? ['energy'] : [])])
const tab = ref(TABS.value.includes(route.query.tab) ? route.query.tab : 'models')
watch(TABS, (t) => { if (!t.includes(tab.value)) tab.value = 'models'; else if (tab.value === 'models' && route.query.tab !== 'models' && t.includes(route.query.tab)) tab.value = route.query.tab })

// 型号页签：服务端页码分页（列表分页规范第 14 项），筛选 / 页码进地址栏；数量来自 facets
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20, debounce: { q: 300 },
  filters: { q: '', category: [], brand_id: [], status: [], ...(own.value ? { vis: '' } : {}) }, facets: rw.value || own.value ? ['category', 'brand', 'status'] : ['category', 'brand'],
  fetch: ({ vis, ...p }) => api.models(own.value ? { ...p, visibility: vis === 'mine' ? 'private' : 'public' } : p) })
const mine = computed(() => own.value && list.filters.vis === 'mine')
// 换公共 / 我的：两边的类别、品牌、状态不一样，筛选从头来
const setVis = (v) => Object.assign(list.filters, { q: '', category: [], brand_id: [], status: [], vis: v })
watch(tab, (t) => list.setQuery({ tab: t === 'models' ? null : t }))
// 规格（P2-02，开关 MODEL_SPEC）：开时列表标题叫「系列」并多一列规格数。列表接口不带规格数，按本页逐个取规格列表（一页 ≤ 20 个）；
// 关时不取、不显示，页面和以前一样
const spec = computed(() => specOn(me.value))
const specN = ref({})
let specSeq = 0
watch(() => [spec.value, list.items], async ([on, items]) => {
  const my = ++specSeq
  if (!on || !items?.length) return
  // 失败的记 null 显示「—」，但不算缓存：翻页、筛选回来再取
  const got = await Promise.all(items.map((m) => (specN.value[m.id] != null ? specN.value[m.id] : api.specs(m.id).then((r) => r.length, () => null))))
  if (my === specSeq) specN.value = { ...specN.value, ...Object.fromEntries(items.map((m, i) => [m.id, got[i]])) }
})
const brands = ref(null), cats = ref(null), dictErr = ref('')
const loadErr = computed(() => (list.error ? `加载失败（${errText(list.error)}）` : dictErr.value))
async function load() {
  dictErr.value = ''
  try { [brands.value, cats.value] = await Promise.all([api.modelBrands(), api.modelCategories()]) }
  catch (e) { dictErr.value = `加载失败（${errText(e)}）`; brands.value ||= []; cats.value ||= [] }
}
load()
// 站房类型（P7）：项目登记用的分类字典。被项目或登记单引用后编码锁定，只能改名称、排序和停用
const stypes = ref(null)
const loadTypes = async () => { try { stypes.value = await api.stationTypes() } catch (e) { stypes.value ||= []; dictErr.value = `加载失败（${errText(e)}）` } }
loadTypes()
const td = reactive({ open: false, busy: false, err: '', code0: null, locked: false, f: {} })
const openType = (t) => Object.assign(td, { open: true, busy: false, err: '', code0: t?.code ?? null, locked: !!t?.locked,
  f: { code: t?.code || '', name: t?.name || '', sort: t?.sort ?? ((stypes.value || []).reduce((a, x) => Math.max(a, x.sort), 0) + 10) } })
async function saveType() {
  td.busy = true; td.err = ''
  const f = { code: td.f.code.trim(), name: td.f.name.trim(), sort: +td.f.sort || 0 }
  try {
    if (td.code0) await api.updateStationType(td.code0, td.locked || f.code === td.code0 ? { name: f.name, sort: f.sort } : f)
    else await api.createStationType(f)
    td.open = false; toast.success(td.code0 ? '站房类型已保存' : `已新建站房类型「${f.name}」`); await loadTypes()
  } catch (e) { td.err = errText(e) } finally { td.busy = false }
}
async function toggleType(t) {
  const on = t.status !== 'active'
  try { await api.setStationTypeStatus(t.code, on); toast.success(`站房类型「${t.name}」已${on ? '启用' : '停用'}`); await loadTypes() } catch (e) { toast.error(errText(e)) }
}

// FacetFilter 要一个 Set；这里包一层，读写落到 list.filters 的数组上（值一律按字符串存，同地址栏）
const arrSet = (k) => ({
  has: (v) => list.filters[k].includes(String(v)), add: (v) => { list.filters[k] = [...list.filters[k], String(v)] },
  delete: (v) => { list.filters[k] = list.filters[k].filter((x) => x !== String(v)) }, clear: () => { list.filters[k] = [] },
  get size() { return list.filters[k].length }, [Symbol.iterator]: () => list.filters[k][Symbol.iterator](),
})
const fCat = arrSet('category'), fBrand = arrSet('brand_id'), fStatus = arrSet('status')
const facets = computed(() => {
  const fc = list.facets || {}, n = (d, v) => fc[d]?.[String(v)] || 0
  return [
    { key: 'category', label: '类别', set: fCat, opts: (cats.value || []).filter((c) => n('category', c.code) || fCat.has(c.code)).map((c) => ({ v: c.code, t: c.name, n: n('category', c.code) })) },
    { key: 'brand', label: '品牌', set: fBrand, opts: (brands.value || []).filter((b) => n('brand', b.id) || fBrand.has(b.id)).map((b) => ({ v: b.id, t: b.name, n: n('brand', b.id) })) },
    ...(rw.value || mine.value ? [{ key: 'status', label: '状态', set: fStatus, opts: Object.entries(MODEL_STATUS).map(([v, t]) => ({ v, t, n: n('status', v) })) }] : []),
  ]
})
const anyFilter = computed(() => list.filters.q || fCat.size || fBrand.size || fStatus.size)
const resetFilter = () => Object.assign(list.filters, { q: '', category: [], brand_id: [], status: [] })

// ---------- 新建型号：类别 → 品牌级联 ----------
const md = reactive({ open: false, busy: false, err: '', f: {} })
const openModel = () => Object.assign(md, { open: true, busy: false, err: '', f: { category_code: '', brand_id: null, model_no: '', name: '', verify: 'manual', twin_template: '', note: '' }, r: blankRated() })
// 按表单族分表单（P2-05，开关 CATEGORY_FORMS）：关时 mdKind 为空，对话框和请求体同以前；换类别清空多填的字段
const mdForms = computed(() => formsOn(me.value))
const mdCat = computed(() => (mdForms.value ? (cats.value || []).find((c) => c.code === md.f.category_code) : null))
const mdKind = computed(() => mdCat.value?.form_kind || null)
const mdMissing = computed(() => (mdKind.value ? formMissing(mdKind.value, md.r, mdCat.value.spec_schema) : []))
watch(() => md.f.category_code, () => { md.r = blankRated() })
// 3D 图元模板下拉：打开弹窗时取一次清单（只给名字 / 中文名 / 类型）。失败不当空清单：字段下提示并可重试
const twins = ref(null), twinsErr = ref(false)
const twinOpts = computed(() => twinOptions(twins.value))
async function loadTwins() { twinsErr.value = false; try { twins.value = await api.twinTemplates() } catch { twinsErr.value = true } }
watch(() => md.open, (o) => { if (o && !twins.value) loadTwins() })
const catOpts = computed(() => (cats.value || []).filter((c) => c.status === 'active' && (!own.value || ownCat(c))).map((c) => ({ value: c.code, label: c.name, group: c.group_name || '未分组', hint: c.code })))
// 品牌：本类别下已有型号的排前面一组，其余品牌在下面一组
const mdBrandN = ref({})
watch(() => md.f.category_code, async (cc) => {
  mdBrandN.value = {}
  if (!cc) return
  const r = await api.models({ category: cc, facets: 'brand', page_size: 1 }).catch(() => null)
  if (cc === md.f.category_code) mdBrandN.value = r?.facets?.brand || {}
})
const brandOpts = computed(() => {
  const inCat = new Map(Object.entries(mdBrandN.value).map(([k, n]) => [+k, n]))
  const act = (brands.value || []).filter((b) => b.status === 'active' && brandFits(b, null, rw.value))
  return [...act.filter((b) => inCat.has(b.id)).map((b) => ({ value: b.id, label: b.name, group: '本类别已有型号', hint: `${inCat.get(b.id)} 个型号` })),
    ...act.filter((b) => !inCat.has(b.id)).map((b) => ({ value: b.id, label: b.name, group: inCat.size ? '其他品牌' : '全部品牌', hint: b.code }))]
})
watch(() => md.f.category_code, () => { if (md.f.brand_id != null && !brandOpts.value.some((o) => o.value === md.f.brand_id)) md.f.brand_id = null })
async function saveModel() {
  md.busy = true; md.err = ''
  try {
    const f = md.f, rated = mdKind.value ? ratedBody(mdKind.value, md.r, mdCat.value.spec_schema) : null
    const x = await api.createModel({ ...f, model_no: f.model_no.trim(), name: f.name.trim(), twin_template: f.twin_template || null, note: f.note.trim(), ...(rated ? { rated } : {}) })
    md.open = false; toast.success(`已新建型号 ${x.model_no}（草稿）`); if (x.hint) toast.warning(x.hint); router.push(`/models/${x.id}`)
  } catch (e) { md.err = errText(e) } finally { md.busy = false }
}

// ---------- 品牌 ----------
const bd = reactive({ open: false, busy: false, err: '', id: null, f: {} })
const openBrand = (b, pick = false) => Object.assign(bd, { open: true, busy: false, err: '', id: b?.id ?? null, pick, locked: !!b?.locked, f: { code: b?.code || '', name: b?.name || '', aliases: (b?.aliases || []).join('、') } })
const aliasList = computed(() => (bd.f.aliases || '').split(/[,，、;；\n]/).map((s) => s.trim()).filter(Boolean))
const dupWith = computed(() => dupScope(brands.value, bdOld.value, rw.value))
// 编辑时只查改过的：先有的私有品牌可能和后建的公共品牌重名，只加个别名不该被拦（后端也只查改动的）
const bdOld = computed(() => (brands.value || []).find((b) => b.id === bd.id))
const nameDup = computed(() => (bd.open && bd.f.name.trim() !== bdOld.value?.name ? brandDupHint(dupWith.value, [bd.f.name], bd.id) : ''))
const aliasDup = computed(() => (bd.open ? brandDupHint(dupWith.value, aliasList.value.filter((a) => !bdOld.value?.aliases?.includes(a)), bd.id) : ''))
const codeDup = computed(() => (bd.open && !own.value && bd.f.code.trim() !== bdOld.value?.code ? brandDupHint(dupWith.value, [bd.f.code], bd.id) : ''))
async function saveBrand() {
  bd.busy = true; bd.err = ''
  const b = { code: bd.f.code.trim(), name: bd.f.name.trim(), aliases: aliasList.value }
  try {
    if (bd.id) { const o = brands.value.find((x) => x.id === bd.id); await api.updateBrand(bd.id, { ...(o.locked || b.code === o.code ? {} : { code: b.code }), name: b.name, aliases: b.aliases }) }
    else {
      const x = await api.createBrand(own.value ? { name: b.name, aliases: b.aliases } : b)   // 服务商的品牌编码由平台生成
      if (bd.pick) { brands.value = [...(brands.value || []), x]; md.f.brand_id = x.id }   // 从新建型号里来的：建好直接选上
    }
    bd.open = false; toast.success(bd.id ? '品牌已保存' : `已新建品牌「${b.name}」`); brands.value = await api.modelBrands()
  } catch (e) { bd.err = errText(e) } finally { bd.busy = false }
}

// ---------- 类别 ----------
const cd = reactive({ open: false, busy: false, err: '', code0: null, locked: false, f: {} })
const openCat = (c) => Object.assign(cd, { open: true, busy: false, err: '', code0: c?.code ?? null, locked: !!c?.locked,
  f: { code: c?.code || '', name: c?.name || '', group_name: c?.group_name || '', role: c?.role || 'asset', sort: c?.sort ?? ((cats.value || []).reduce((a, x) => Math.max(a, x.sort), 0) + 10) } })
const groups = computed(() => [...new Set((cats.value || []).map((c) => c.group_name).filter(Boolean))])
const catsByGroup = computed(() => { const m = new Map(); for (const c of cats.value || []) { const g = c.group_name || '未分组'; if (!m.has(g)) m.set(g, []); m.get(g).push(c) } return [...m] })
async function saveCat() {
  cd.busy = true; cd.err = ''
  const f = { ...cd.f, code: cd.f.code.trim(), name: cd.f.name.trim(), group_name: cd.f.group_name.trim(), sort: +cd.f.sort || 0 }
  try {
    if (cd.code0) await api.updateCategory(cd.code0, cd.locked ? { name: f.name, group_name: f.group_name, sort: f.sort } : f)
    else await api.createCategory(f)
    cd.open = false; toast.success(cd.code0 ? '类别已保存' : `已新建类别「${f.name}」`); cats.value = await api.modelCategories()
  } catch (e) { cd.err = errText(e) } finally { cd.busy = false }
}

// ---------- 停用 / 启用、删除 ----------
async function toggle(kind, x) {
  const status = x.status === 'active' ? 'disabled' : 'active'
  try {
    if (kind === 'brand') { await api.updateBrand(x.id, { status }); brands.value = await api.modelBrands() }
    else { await api.updateCategory(x.code, { status }); cats.value = await api.modelCategories() }
    toast.success(`${kind === 'brand' ? '品牌' : '类别'}「${x.name}」已${status === 'active' ? '启用' : '停用'}`)
  } catch (e) { toast.error(errText(e)) }
}
const del = reactive({ open: false, busy: false, err: '', kind: '', x: null })
const askDel = (kind, x) => Object.assign(del, { open: true, busy: false, err: '', kind, x })
async function doDel() {
  del.busy = true; del.err = ''
  try {
    if (del.kind === 'brand') { await api.deleteBrand(del.x.id); brands.value = await api.modelBrands() }
    else { await api.deleteCategory(del.x.code); cats.value = await api.modelCategories() }
    del.open = false; toast.success(`已删除「${del.x.name}」`)
  } catch (e) { del.err = errText(e) } finally { del.busy = false }
}
const segBtn = (on) => ['h-8 rounded-md px-3 text-sm transition-colors', on ? 'bg-background font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground']
const label = 'text-sm font-medium'
const field = 'flex flex-col gap-1.5'
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="models-page">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />型号库</h1>
        <p class="mt-1 max-w-2xl text-sm text-muted-foreground">{{ own ? '公共型号由平台维护，可以直接用。公共库里没有的，在「我的型号」里自己建，别的服务商看不到。' : rw ? '设备类别、品牌和型号，以及每个型号的点表版本。录入设备时按「类别 → 品牌 → 型号」选，点表发布后才能下发。' : '平台已启用的设备型号和已发布的点表。配设备时按「类别 → 品牌 → 型号」选；型号由平台维护。' }}</p>
      </div>
      <div class="flex flex-wrap gap-2">
        <template v-if="rw || (own && ['models', 'brands'].includes(tab))">
          <Button v-if="tab === 'models'" :class="own && 'max-md:h-10'" data-testid="model-new" @click="openModel"><Plus />新建型号</Button>
          <Button v-else-if="tab === 'brands'" :class="own && 'max-md:h-10'" data-testid="brand-new" @click="openBrand()"><Plus />新建品牌</Button>
          <Button v-else-if="tab === 'station_types'" data-testid="stype-new" @click="openType()"><Plus />新建站房类型</Button>
          <Button v-else-if="tab === 'categories'" data-testid="cat-new" @click="openCat()"><Plus />新建类别</Button>
        </template>
        <Badge v-else variant="outline" class="h-9 gap-1.5 px-3 text-muted-foreground" data-testid="readonly-badge"><Eye class="size-3.5" />只读</Badge>
      </div>
    </div>

    <Tabs v-model="tab">
      <TabsList class="max-w-full overflow-x-auto">
        <TabsTrigger value="models" data-testid="tab-models">{{ spec ? '系列' : '型号' }} <Badge variant="secondary" :class="['ml-1 px-1.5 tabular-nums', own && 'max-sm:hidden']">{{ list.total ?? '–' }}</Badge></TabsTrigger>
        <TabsTrigger value="brands" data-testid="tab-brands">品牌 <Badge variant="secondary" :class="['ml-1 px-1.5 tabular-nums', own && 'max-sm:hidden']">{{ brands?.length ?? '–' }}</Badge></TabsTrigger>
        <TabsTrigger value="categories" data-testid="tab-categories">类别 <Badge variant="secondary" :class="['ml-1 px-1.5 tabular-nums', own && 'max-sm:hidden']">{{ cats?.length ?? '–' }}</Badge></TabsTrigger>
        <TabsTrigger value="station_types" data-testid="tab-station-types">站房类型 <Badge variant="secondary" :class="['ml-1 px-1.5 tabular-nums', own && 'max-sm:hidden']">{{ stypes?.length ?? '–' }}</Badge></TabsTrigger>
        <TabsTrigger v-if="energy" value="energy" data-testid="tab-energy-dict">用电大类</TabsTrigger>
      </TabsList>

      <!-- 型号 -->
      <TabsContent value="models" class="mt-4 flex flex-col gap-3">
        <div v-if="own" class="flex w-fit max-w-full gap-1 rounded-lg bg-muted p-1" role="tablist" aria-label="型号归属" data-testid="models-vis">
          <button v-for="[v, t] in [['', '公共型号'], ['mine', '我的型号']]" :key="v" type="button" role="tab" :aria-selected="list.filters.vis === v" :class="[segBtn(list.filters.vis === v), 'max-md:h-10']" :data-testid="`vis-${v || 'public'}`" @click="list.filters.vis !== v && setVis(v)">{{ t }}</button>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <div class="relative w-full sm:w-80">
            <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input v-model="list.filters.q" placeholder="搜索型号、名称或品牌…" class="pl-8" data-testid="models-search" />
          </div>
          <FacetFilter v-for="fc in facets" :key="fc.key" :fkey="fc.key" :label="fc.label" :set="fc.set" :opts="fc.opts" />
          <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="resetFilter">重置<X /></Button>
        </div>
        <div class="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead :class="own ? 'md:min-w-56' : 'min-w-56'">{{ spec ? '系列' : '型号' }}</TableHead><TableHead class="hidden md:table-cell">品牌</TableHead><TableHead class="hidden md:table-cell">类别</TableHead>
                <TableHead v-if="spec" class="hidden text-right sm:table-cell" data-testid="col-specs">规格</TableHead>
                <TableHead class="text-right">点表用法</TableHead><TableHead class="hidden sm:table-cell">最新版本</TableHead><TableHead>状态</TableHead><TableHead class="hidden lg:table-cell">核实方式</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <template v-if="!list.loaded && !list.error"><TableRow v-for="i in 6" :key="i"><TableCell :colspan="spec ? 8 : 7"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
              <TableRow v-for="m in list.items" v-else :key="m.id" class="cursor-pointer" tabindex="0" :data-testid="`model-row-${m.id}`" @click="router.push(`/models/${m.id}`)" @keydown.enter="router.push(`/models/${m.id}`)">
                <TableCell class="whitespace-normal">
                  <div class="font-medium">{{ m.model_no }}<Badge v-if="rw && m.visibility === 'private'" variant="outline" class="ml-2 font-normal whitespace-normal" :data-testid="`model-owner-${m.id}`">{{ m.owner_name }}的私有型号</Badge></div>
                  <div class="text-xs text-muted-foreground">{{ m.name }}<span class="md:hidden"> · {{ m.brand_name }} · {{ m.category_name }}</span><span v-if="spec && specN[m.id] != null" class="sm:hidden" :data-testid="`spec-n-sub-${m.id}`"> · {{ specN[m.id] }} 个规格</span></div>
                </TableCell>
                <TableCell class="hidden whitespace-nowrap md:table-cell">{{ m.brand_name }}</TableCell>
                <TableCell class="hidden whitespace-nowrap md:table-cell">{{ m.category_name }}</TableCell>
                <TableCell v-if="spec" class="hidden text-right tabular-nums sm:table-cell" :data-testid="`spec-n-${m.id}`">{{ !(m.id in specN) ? '…' : specN[m.id] ?? '—' }}</TableCell>
                <TableCell class="text-right tabular-nums" :class="!m.variant_count && 'text-muted-foreground'">{{ m.variant_count || '—' }}</TableCell>
                <TableCell class="hidden tabular-nums sm:table-cell"><span v-if="m.latest_version" class="font-mono text-xs">v{{ m.latest_version }}</span><span v-else class="text-muted-foreground">未发布</span></TableCell>
                <TableCell><span class="ac-badge" :data-ac="MODEL_TONE[m.status]">{{ MODEL_STATUS[m.status] }}</span></TableCell>
                <TableCell class="hidden whitespace-nowrap text-muted-foreground lg:table-cell">{{ VERIFY[m.verify] || m.verify }}</TableCell>
              </TableRow>
              <TableRow v-if="(list.loaded || list.error) && !list.items.length"><TableCell :colspan="spec ? 8 : 7" :class="['h-24 text-center text-muted-foreground', own && 'whitespace-normal']">{{ loadErr || (anyFilter ? '没有符合条件的型号' : mine ? '还没有自己的型号。公共型号里找不到的，点「新建型号」自己建。' : rw ? '还没有型号。点「新建型号」录第一个。' : '平台还没有启用的型号') }}</TableCell></TableRow>
            </TableBody>
          </Table>
        </div>
        <ListPager :list="list" />
      </TabsContent>

      <!-- 品牌 -->
      <TabsContent value="brands" class="mt-4 flex flex-col gap-3">
        <div class="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader><TableRow><TableHead :class="own ? 'md:min-w-36' : 'min-w-36'">品牌</TableHead><TableHead :class="own && 'max-md:hidden'">编码</TableHead><TableHead :class="['min-w-40', own && 'max-md:hidden']">别名</TableHead><TableHead class="text-right">型号数</TableHead><TableHead>状态</TableHead><TableHead v-if="rw || own" class="w-10" /></TableRow></TableHeader>
            <TableBody>
              <template v-if="!brands"><TableRow v-for="i in 5" :key="i"><TableCell :colspan="6"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
              <TableRow v-for="b in brands" v-else :key="b.id" :data-testid="`brand-row-${b.code}`">
                <TableCell :class="own && 'whitespace-normal'"><span class="flex items-center gap-1.5 font-medium">{{ b.name }}<Lock v-if="b.locked" class="size-3.5 text-muted-foreground" aria-label="已被型号引用（锁定）" /><Badge v-if="b.mine || b.owner_name" variant="outline" class="font-normal whitespace-normal" :data-testid="`brand-owner-${b.id}`">{{ b.mine ? '我的' : `${b.owner_name}的` }}</Badge></span><span v-if="own && b.aliases.length" class="block text-xs text-muted-foreground md:hidden">{{ b.aliases.join('、') }}</span></TableCell>
                <TableCell :class="['font-mono text-xs', own && 'max-md:hidden']">{{ b.code }}</TableCell>
                <TableCell :class="['whitespace-normal', own && 'max-md:hidden']"><span v-if="!b.aliases.length" class="text-muted-foreground">—</span><span v-else class="flex flex-wrap gap-1"><Badge v-for="a in b.aliases" :key="a" variant="secondary" class="font-normal">{{ a }}</Badge></span></TableCell>
                <TableCell class="text-right tabular-nums" :class="!b.model_count && 'text-muted-foreground'">{{ b.model_count }}</TableCell>
                <TableCell><span class="ac-badge" :data-ac="ON_TONE[b.status]">{{ b.status === 'active' ? '启用' : '停用' }}</span></TableCell>
                <TableCell v-if="rw || own">
                  <DropdownMenu v-if="canEditBrand(b)" :modal="false">
                    <DropdownMenuTrigger as-child><Button variant="ghost" size="icon" :class="['size-8', own && 'max-md:size-10']" aria-label="操作" :data-testid="`brand-menu-${b.code}`"><MoreHorizontal /></Button></DropdownMenuTrigger>
                    <DropdownMenuContent align="end" :class="own && 'max-md:[&_[role=menuitem]]:min-h-10'">
                      <DropdownMenuItem @select="openBrand(b)">编辑</DropdownMenuItem>
                      <DropdownMenuItem @select="toggle('brand', b)">{{ b.status === 'active' ? '停用' : '启用' }}</DropdownMenuItem>
                      <template v-if="!b.locked"><DropdownMenuSeparator /><DropdownMenuItem variant="destructive" @select="askDel('brand', b)">删除…</DropdownMenuItem></template>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </div>
        <p class="flex items-center gap-1.5 text-xs text-muted-foreground"><Lock class="size-3" />已被型号引用的品牌不能改编码、不能删除，可以改名称、别名和停用。别名用来防止「正泰 / CHINT / chnt」录成三条。</p>
      </TabsContent>

      <!-- 类别 -->
      <TabsContent value="categories" class="mt-4 flex flex-col gap-3">
        <div class="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader><TableRow><TableHead :class="own ? 'md:min-w-36' : 'min-w-36'">类别</TableHead><TableHead :class="own && 'max-md:hidden'">编码</TableHead><TableHead>角色</TableHead><TableHead class="text-right">型号数</TableHead><TableHead>状态</TableHead><TableHead v-if="rw" class="w-10" /></TableRow></TableHeader>
            <TableBody>
              <template v-if="!cats"><TableRow v-for="i in 6" :key="i"><TableCell :colspan="6"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
              <template v-for="[g, list] in catsByGroup" v-else :key="g">
                <TableRow class="bg-muted/40 hover:bg-muted/40"><TableCell :colspan="rw ? 6 : 5" class="py-1.5 text-xs font-medium text-muted-foreground">{{ g }} <span class="tabular-nums">· {{ list.length }}</span></TableCell></TableRow>
                <TableRow v-for="c in list" :key="c.code" :data-testid="`cat-row-${c.code}`">
                  <TableCell><span class="flex items-center gap-1.5 font-medium">{{ c.name }}<Lock v-if="c.locked" class="size-3.5 text-muted-foreground" aria-label="已被型号引用（锁定）" /></span></TableCell>
                  <TableCell :class="['font-mono text-xs', own && 'max-md:hidden']">{{ c.code }}</TableCell>
                  <TableCell class="whitespace-nowrap">{{ ROLE[c.role] || c.role }}</TableCell>
                  <TableCell class="text-right tabular-nums" :class="!c.model_count && 'text-muted-foreground'">{{ c.model_count }}</TableCell>
                  <TableCell><span class="ac-badge" :data-ac="ON_TONE[c.status]">{{ c.status === 'active' ? '启用' : '停用' }}</span></TableCell>
                  <TableCell v-if="rw">
                    <DropdownMenu :modal="false">
                      <DropdownMenuTrigger as-child><Button variant="ghost" size="icon" class="size-8" aria-label="操作" :data-testid="`cat-menu-${c.code}`"><MoreHorizontal /></Button></DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem @select="openCat(c)">编辑</DropdownMenuItem>
                        <DropdownMenuItem @select="toggle('cat', c)">{{ c.status === 'active' ? '停用' : '启用' }}</DropdownMenuItem>
                        <template v-if="!c.locked"><DropdownMenuSeparator /><DropdownMenuItem variant="destructive" @select="askDel('cat', c)">删除…</DropdownMenuItem></template>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </TableCell>
                </TableRow>
              </template>
            </TableBody>
          </Table>
        </div>
        <p class="flex items-center gap-1.5 text-xs text-muted-foreground"><Lock class="size-3" />已被型号引用的类别不能改编码和角色、不能删除，可以改名称、分组、排序和停用。</p>
      </TabsContent>
      <!-- 站房类型（P7） -->
      <TabsContent value="station_types" class="mt-4 flex flex-col gap-3">
        <div class="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader><TableRow><TableHead :class="own ? 'md:min-w-36' : 'min-w-36'">站房类型</TableHead><TableHead :class="own && 'max-md:hidden'">编码</TableHead><TableHead class="text-right">排序</TableHead><TableHead v-if="rw" class="text-right">项目数</TableHead><TableHead>状态</TableHead><TableHead v-if="rw" class="w-10" /></TableRow></TableHeader>
            <TableBody>
              <template v-if="!stypes"><TableRow v-for="i in 3" :key="i"><TableCell :colspan="6"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
              <TableRow v-for="t in stypes" v-else :key="t.code" :data-testid="`stype-row-${t.code}`">
                <TableCell><span class="flex items-center gap-1.5 font-medium">{{ t.name }}<Lock v-if="t.locked" class="size-3.5 text-muted-foreground" aria-label="已被项目或登记单引用（锁定）" /></span></TableCell>
                <TableCell :class="['font-mono text-xs', own && 'max-md:hidden']">{{ t.code }}</TableCell>
                <TableCell class="text-right tabular-nums text-muted-foreground">{{ t.sort }}</TableCell>
                <TableCell v-if="rw" class="text-right tabular-nums" :class="!t.project_count && 'text-muted-foreground'">{{ t.project_count }}</TableCell>
                <TableCell><span class="ac-badge" :data-ac="ON_TONE[t.status]">{{ t.status === 'active' ? '启用' : '停用' }}</span></TableCell>
                <TableCell v-if="rw">
                  <DropdownMenu :modal="false">
                    <DropdownMenuTrigger as-child><Button variant="ghost" size="icon" class="size-8" aria-label="操作" :data-testid="`stype-menu-${t.code}`"><MoreHorizontal /></Button></DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem @select="openType(t)">编辑</DropdownMenuItem>
                      <DropdownMenuItem :data-testid="`stype-toggle-${t.code}`" @select="toggleType(t)">{{ t.status === 'active' ? '停用' : '启用' }}</DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </div>
        <p class="flex items-center gap-1.5 text-xs text-muted-foreground"><Lock class="size-3" />{{ rw ? '登记项目时按站房类型分类，只用于显示和筛选，不决定工艺图。被项目或登记单引用后编码不能改，可以改名称、排序和停用；停用后新登记选不到，已有项目照常显示。' : '登记项目时可选的站房类型，由平台维护。' }}</p>
      </TabsContent>
      <TabsContent v-if="energy" value="energy" class="mt-4"><EnergyDictTab v-if="tab === 'energy'" /></TabsContent>
    </Tabs>

    <!-- 新建 / 编辑站房类型 -->
    <Dialog :open="td.open" :modal="false" @update:open="(o) => !td.busy && (td.open = o)">
      <DialogContent class="sm:max-w-md" data-testid="stype-dialog">
        <DialogHeader><DialogTitle>{{ td.code0 ? '编辑站房类型' : '新建站房类型' }}</DialogTitle><DialogDescription>站房类型是项目的显示分类，新增类型不会带来新的工艺图或场景。</DialogDescription></DialogHeader>
        <div class="grid gap-4 sm:grid-cols-2">
          <div :class="field"><label :class="label" for="td-name">名称</label><Input id="td-name" v-model="td.f.name" maxlength="40" placeholder="如 锅炉房" data-testid="td-name" /></div>
          <div :class="field"><label :class="label" for="td-code">编码</label><Input id="td-code" v-model="td.f.code" maxlength="40" placeholder="如 boiler" class="font-mono" :disabled="td.locked" data-testid="td-code" /></div>
          <div :class="field"><label :class="label" for="td-sort">排序</label><Input id="td-sort" v-model="td.f.sort" type="number" min="0" class="tabular-nums" /></div>
          <p v-if="td.locked" class="self-end text-xs text-muted-foreground sm:pb-2">已被项目或登记单引用，编码不能改。</p>
        </div>
        <p v-if="td.err" class="text-sm text-destructive" role="alert">{{ td.err }}</p>
        <DialogFooter>
          <Button variant="outline" @click="td.open = false">取消</Button>
          <Button :disabled="!td.f.name.trim() || !td.f.code.trim() || td.busy" data-testid="td-save" @click="saveType">{{ td.busy ? '保存中…' : '保存' }}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>

    <!-- 新建型号 -->
    <Dialog :open="md.open" :modal="false" @update:open="(o) => !md.busy && (md.open = o)">
      <!-- 开关开时表单变长，横屏放不下：限高、对话框里滚（关时不加，和以前一样） -->
      <DialogContent :class="['sm:max-w-lg', mdForms && 'max-h-[92vh] overflow-y-auto', own && TOUCH]" data-testid="model-dialog">
        <DialogHeader><DialogTitle>新建型号</DialogTitle><DialogDescription>先选类别，品牌列表会把这个类别下已有型号的品牌排在前面。新型号是草稿，发布第一版点表后启用。</DialogDescription></DialogHeader>
        <div class="grid gap-4 sm:grid-cols-2">
          <div :class="field"><label :class="label" for="md-cat">类别</label><Combobox id="md-cat" v-model="md.f.category_code" :options="catOpts" placeholder="选择类别" search-placeholder="搜索类别…" data-testid="md-cat" /></div>
          <div :class="field"><label :class="label" for="md-brand">品牌</label><Combobox id="md-brand" v-model="md.f.brand_id" :options="brandOpts" :group-in-trigger="false" :disabled="!md.f.category_code" :placeholder="md.f.category_code ? '选择品牌' : '先选类别'" search-placeholder="搜索品牌或编码…" data-testid="md-brand" />
            <p v-if="own" class="text-xs text-muted-foreground">没有要的品牌？<Button type="button" variant="link" class="h-10 px-1 text-xs sm:h-6" data-testid="md-brand-new" @click="openBrand(null, true)">新建品牌</Button></p></div>
          <div :class="field"><label :class="label" for="md-no">型号号</label><Input id="md-no" v-model="md.f.model_no" maxlength="80" placeholder="厂家型号，如 DTSU666" class="font-mono" /></div>
          <div :class="field"><label :class="label" for="md-name">名称</label><Input id="md-name" v-model="md.f.name" maxlength="80" placeholder="如 三相电子式电能表" /></div>
          <ModelFormFields v-if="mdKind" :kind="mdKind" :schema="mdCat.spec_schema" :f="md.r" />
          <div :class="field" class="sm:col-span-2"><span :class="label">核实方式</span>
            <div class="inline-flex w-fit rounded-lg bg-muted p-1" role="radiogroup"><button v-for="(t, v) in VERIFY" :key="v" type="button" role="radio" :aria-checked="md.f.verify === v" :class="segBtn(md.f.verify === v)" @click="md.f.verify = v">{{ t }}</button></div>
            <p class="text-xs text-muted-foreground">没有真机时如实选「按手册」。</p>
          </div>
          <div :class="field" class="sm:col-span-2" data-testid="md-twin-field"><label :class="label" for="md-twin">3D 图元模板 <span class="font-normal text-muted-foreground">（可空）</span></label><Combobox id="md-twin" v-model="md.f.twin_template" :options="twinOpts" :group-in-trigger="false" placeholder="不关联" clear-text="不关联" search-placeholder="搜索模板名或中文名…" data-testid="md-twin" class="max-md:h-10 max-md:text-base" content-class="max-md:[&_input]:text-base max-md:[&_[role=option]]:min-h-10" />
            <p v-if="twinsErr" class="flex items-center gap-1 text-xs text-destructive" role="alert" data-testid="md-twin-err">模板清单加载失败<Button type="button" variant="link" class="h-10 min-w-10 px-2 text-xs" data-testid="md-twin-retry" @click="loadTwins">重试</Button></p></div>
          <div :class="field"><label :class="label" for="md-note">备注</label><Input id="md-note" v-model="md.f.note" maxlength="500" /></div>
        </div>
        <p v-if="mdMissing.length" class="text-xs text-muted-foreground" data-testid="md-missing">还差：{{ mdMissing.join('、') }}</p>
        <p v-if="md.err" class="text-sm text-destructive" role="alert">{{ md.err }}</p>
        <DialogFooter>
          <Button variant="outline" @click="md.open = false">取消</Button>
          <Button :disabled="!md.f.category_code || md.f.brand_id == null || !md.f.model_no.trim() || md.busy || mdMissing.length > 0" data-testid="md-save" @click="saveModel">{{ md.busy ? '提交中…' : '新建' }}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>

    <!-- 新建 / 编辑品牌：按已加载的名称 + 别名实时查重 -->
    <Dialog :open="bd.open" :modal="false" @update:open="(o) => !bd.busy && (bd.open = o)">
      <DialogContent :class="['sm:max-w-md', own && TOUCH]" data-testid="brand-dialog">
        <DialogHeader><DialogTitle>{{ bd.id ? '编辑品牌' : '新建品牌' }}</DialogTitle><DialogDescription>名称和别名会与已有品牌比对（忽略大小写、空格和连字符），防止同一个品牌录成两条。</DialogDescription></DialogHeader>
        <div class="flex flex-col gap-4">
          <div :class="field"><label :class="label" for="bd-name">名称</label><Input id="bd-name" v-model="bd.f.name" maxlength="40" placeholder="如 正泰" :aria-invalid="!!nameDup || undefined" data-testid="bd-name" />
            <p v-if="nameDup" class="flex items-center gap-1 text-xs text-destructive" data-testid="bd-dup"><CircleAlert class="size-3.5 shrink-0" />{{ nameDup }}</p></div>
          <div v-if="!own" :class="field"><label :class="label" for="bd-code">编码</label><Input id="bd-code" v-model="bd.f.code" maxlength="40" placeholder="小写字母开头，如 chint" class="font-mono" :disabled="bd.locked" :aria-invalid="!!codeDup || undefined" />
            <p v-if="bd.locked" class="text-xs text-muted-foreground">已被型号引用，编码不能改。</p><p v-else-if="codeDup" class="flex items-center gap-1 text-xs text-destructive"><CircleAlert class="size-3.5 shrink-0" />{{ codeDup }}</p></div>
          <div :class="field"><label :class="label" for="bd-alias">别名</label><Input id="bd-alias" v-model="bd.f.aliases" placeholder="用顿号或逗号分隔，如 CHINT、CHNT" :aria-invalid="!!aliasDup || undefined" data-testid="bd-alias" />
            <p v-if="aliasDup" class="flex items-center gap-1 text-xs text-destructive" data-testid="bd-alias-dup"><CircleAlert class="size-3.5 shrink-0" />{{ aliasDup }}</p>
            <p v-else class="text-xs text-muted-foreground">英文名、简称、铭牌上的写法都可以加。</p></div>
        </div>
        <p v-if="bd.err" class="text-sm text-destructive" role="alert">{{ bd.err }}</p>
        <DialogFooter>
          <Button variant="outline" @click="bd.open = false">取消</Button>
          <Button :disabled="!bd.f.name.trim() || (!own && !bd.f.code.trim()) || !!nameDup || !!aliasDup || (!bd.locked && !!codeDup) || bd.busy" data-testid="bd-save" @click="saveBrand">{{ bd.busy ? '保存中…' : '保存' }}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>

    <!-- 新建 / 编辑类别 -->
    <Dialog :open="cd.open" :modal="false" @update:open="(o) => !cd.busy && (cd.open = o)">
      <DialogContent class="sm:max-w-md" data-testid="cat-dialog">
        <DialogHeader><DialogTitle>{{ cd.code0 ? '编辑类别' : '新建类别' }}</DialogTitle><DialogDescription>类别编码沿用标准设备类型（device_types），新编码要和物模型对得上。</DialogDescription></DialogHeader>
        <div class="grid gap-4 sm:grid-cols-2">
          <div :class="field"><label :class="label" for="cd-name">名称</label><Input id="cd-name" v-model="cd.f.name" maxlength="40" placeholder="如 冷却塔" /></div>
          <div :class="field"><label :class="label" for="cd-code">编码</label><Input id="cd-code" v-model="cd.f.code" maxlength="40" placeholder="如 cooling_tower" class="font-mono" :disabled="cd.locked" /></div>
          <div :class="field"><label :class="label" for="cd-group">分组</label><Input id="cd-group" v-model="cd.f.group_name" maxlength="20" list="cd-groups" placeholder="冷站 / 空压站 / 电气…" /><datalist id="cd-groups"><option v-for="g in groups" :key="g" :value="g" /></datalist></div>
          <div :class="field"><label :class="label" for="cd-sort">排序</label><Input id="cd-sort" v-model="cd.f.sort" type="number" min="0" class="tabular-nums" /></div>
          <div :class="field" class="sm:col-span-2"><span :class="label">角色</span>
            <div class="inline-flex w-fit flex-wrap rounded-lg bg-muted p-1" role="radiogroup" :aria-disabled="cd.locked"><button v-for="(t, v) in ROLE" :key="v" type="button" role="radio" :aria-checked="cd.f.role === v" :disabled="cd.locked" :class="[segBtn(cd.f.role === v), cd.locked && 'cursor-not-allowed opacity-60']" @click="cd.f.role = v">{{ t }}</button></div>
            <p v-if="cd.locked" class="text-xs text-muted-foreground">已被型号引用，编码和角色不能改；可以在列表里停用。</p>
          </div>
        </div>
        <p v-if="cd.err" class="text-sm text-destructive" role="alert">{{ cd.err }}</p>
        <DialogFooter>
          <Button variant="outline" @click="cd.open = false">取消</Button>
          <Button :disabled="!cd.f.name.trim() || !cd.f.code.trim() || cd.busy" data-testid="cd-save" @click="saveCat">{{ cd.busy ? '保存中…' : '保存' }}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>

    <ConfirmDanger v-if="del.x" v-model:open="del.open" :expect="del.x.code" :busy="del.busy" :error="del.err" :title="`删除${del.kind === 'brand' ? '品牌' : '类别'}「${del.x.name}」？`"
      description="没有型号引用它，删除后不可恢复。" confirm-text="删除" :content-class="own ? TOUCH : ''" @confirm="doDel" />
  </div>
</template>
