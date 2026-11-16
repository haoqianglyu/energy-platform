<script setup>
// 型号库（二期第 2 段，计划 §2.1 / §6.1）：型号 / 品牌 / 类别三个页签。接口 /api/admin/models*（newco/api_admin_models.py）。
// 写入口只对 can('models','rw')（平台管理员）显示；代理商管理员只读，后端也只给启用的型号和已发布版本。
// 3D 图元模板（/api/admin/model-library）不在这里，看板「3D 图元库」页还在用。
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
import { can } from '../me.js'
import { MODEL_STATUS, MODEL_TONE, VERIFY, ROLE, ON_TONE, brandDupHint } from '../models.js'

const route = useRoute(), router = useRouter()
const rw = computed(() => can('models', 'rw'))
const TABS = ['models', 'brands', 'categories']
const tab = ref(TABS.includes(route.query.tab) ? route.query.tab : 'models')
watch(tab, (t) => router.replace({ query: t === 'models' ? {} : { tab: t } }))

const models = ref(null), brands = ref(null), cats = ref(null), loadErr = ref('')
async function load() {
  loadErr.value = ''
  try { [models.value, brands.value, cats.value] = await Promise.all([api.models(), api.modelBrands(), api.modelCategories()]) }
  catch (e) { loadErr.value = `加载失败（${errText(e)}）`; models.value ||= []; brands.value ||= []; cats.value ||= [] }
}
load()

// ---------- 型号页签 ----------
const q = ref(''), fCat = reactive(new Set()), fBrand = reactive(new Set()), fStatus = reactive(new Set())
const facets = computed(() => {
  const r = models.value || [], n = (f) => r.filter(f).length
  const used = (k) => [...new Set(r.map((m) => m[k]))]
  return [
    { key: 'category', label: '类别', set: fCat, opts: (cats.value || []).filter((c) => used('category_code').includes(c.code)).map((c) => ({ v: c.code, t: c.name, n: n((m) => m.category_code === c.code) })) },
    { key: 'brand', label: '品牌', set: fBrand, opts: (brands.value || []).filter((b) => used('brand_id').includes(b.id)).map((b) => ({ v: b.id, t: b.name, n: n((m) => m.brand_id === b.id) })) },
    ...(rw.value ? [{ key: 'status', label: '状态', set: fStatus, opts: Object.entries(MODEL_STATUS).map(([v, t]) => ({ v, t, n: n((m) => m.status === v) })) }] : []),
  ]
})
const filtered = computed(() => {
  const k = q.value.trim().toLowerCase()
  return (models.value || []).filter((m) => (!k || [m.model_no, m.name, m.brand_name].some((s) => (s || '').toLowerCase().includes(k)))
    && (!fCat.size || fCat.has(m.category_code)) && (!fBrand.size || fBrand.has(m.brand_id)) && (!fStatus.size || fStatus.has(m.status)))
})
const anyFilter = computed(() => q.value || fCat.size || fBrand.size || fStatus.size)
const resetFilter = () => { q.value = ''; fCat.clear(); fBrand.clear(); fStatus.clear() }

// ---------- 新建型号：类别 → 品牌级联 ----------
const md = reactive({ open: false, busy: false, err: '', f: {} })
const openModel = () => Object.assign(md, { open: true, busy: false, err: '', f: { category_code: '', brand_id: null, model_no: '', name: '', verify: 'manual', twin_template: '', note: '' } })
const catOpts = computed(() => (cats.value || []).filter((c) => c.status === 'active').map((c) => ({ value: c.code, label: c.name, group: c.group_name || '未分组', hint: c.code })))
// 品牌：本类别下已有型号的排前面一组，其余品牌在下面一组
const brandOpts = computed(() => {
  const cc = md.f.category_code, inCat = new Map()
  for (const m of models.value || []) if (m.category_code === cc) inCat.set(m.brand_id, (inCat.get(m.brand_id) || 0) + 1)
  const act = (brands.value || []).filter((b) => b.status === 'active')
  return [...act.filter((b) => inCat.has(b.id)).map((b) => ({ value: b.id, label: b.name, group: '本类别已有型号', hint: `${inCat.get(b.id)} 个型号` })),
    ...act.filter((b) => !inCat.has(b.id)).map((b) => ({ value: b.id, label: b.name, group: inCat.size ? '其他品牌' : '全部品牌', hint: b.code }))]
})
watch(() => md.f.category_code, () => { if (md.f.brand_id != null && !brandOpts.value.some((o) => o.value === md.f.brand_id)) md.f.brand_id = null })
async function saveModel() {
  md.busy = true; md.err = ''
  try {
    const f = md.f, x = await api.createModel({ ...f, model_no: f.model_no.trim(), name: f.name.trim(), twin_template: f.twin_template.trim() || null, note: f.note.trim() })
    md.open = false; toast.success(`已新建型号 ${x.model_no}（草稿）`); router.push(`/models/${x.id}`)
  } catch (e) { md.err = errText(e) } finally { md.busy = false }
}

// ---------- 品牌 ----------
const bd = reactive({ open: false, busy: false, err: '', id: null, f: {} })
const openBrand = (b) => Object.assign(bd, { open: true, busy: false, err: '', id: b?.id ?? null, locked: !!b?.locked, f: { code: b?.code || '', name: b?.name || '', aliases: (b?.aliases || []).join('、') } })
const aliasList = computed(() => (bd.f.aliases || '').split(/[,，、;；\n]/).map((s) => s.trim()).filter(Boolean))
const nameDup = computed(() => (bd.open ? brandDupHint(brands.value, [bd.f.name], bd.id) : ''))
const aliasDup = computed(() => (bd.open ? brandDupHint(brands.value, aliasList.value, bd.id) : ''))
const codeDup = computed(() => (bd.open ? brandDupHint(brands.value, [bd.f.code], bd.id) : ''))
async function saveBrand() {
  bd.busy = true; bd.err = ''
  const b = { code: bd.f.code.trim(), name: bd.f.name.trim(), aliases: aliasList.value }
  try {
    if (bd.id) { const o = brands.value.find((x) => x.id === bd.id); await api.updateBrand(bd.id, { ...(o.locked || b.code === o.code ? {} : { code: b.code }), name: b.name, aliases: b.aliases }) }
    else await api.createBrand(b)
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
        <p class="mt-1 max-w-2xl text-sm text-muted-foreground">{{ rw ? '设备类别、品牌和型号，以及每个型号的点表版本。录入设备时按「类别 → 品牌 → 型号」选，点表发布后才能下发。' : '平台已启用的设备型号和已发布的点表。配设备时按「类别 → 品牌 → 型号」选；型号由平台维护。' }}</p>
      </div>
      <div class="flex flex-wrap gap-2">
        <template v-if="rw">
          <Button v-if="tab === 'models'" data-testid="model-new" @click="openModel"><Plus />新建型号</Button>
          <Button v-else-if="tab === 'brands'" data-testid="brand-new" @click="openBrand()"><Plus />新建品牌</Button>
          <Button v-else data-testid="cat-new" @click="openCat()"><Plus />新建类别</Button>
        </template>
        <Badge v-else variant="outline" class="h-9 gap-1.5 px-3 text-muted-foreground" data-testid="readonly-badge"><Eye class="size-3.5" />只读</Badge>
      </div>
    </div>

    <Tabs v-model="tab">
      <TabsList class="max-w-full overflow-x-auto">
        <TabsTrigger value="models" data-testid="tab-models">型号 <Badge variant="secondary" class="ml-1 px-1.5 tabular-nums">{{ models?.length ?? '–' }}</Badge></TabsTrigger>
        <TabsTrigger value="brands" data-testid="tab-brands">品牌 <Badge variant="secondary" class="ml-1 px-1.5 tabular-nums">{{ brands?.length ?? '–' }}</Badge></TabsTrigger>
        <TabsTrigger value="categories" data-testid="tab-categories">类别 <Badge variant="secondary" class="ml-1 px-1.5 tabular-nums">{{ cats?.length ?? '–' }}</Badge></TabsTrigger>
      </TabsList>

      <!-- 型号 -->
      <TabsContent value="models" class="mt-4 flex flex-col gap-3">
        <div class="flex flex-wrap items-center gap-2">
          <div class="relative w-full sm:w-80">
            <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input v-model="q" placeholder="搜索型号、名称或品牌…" class="pl-8" data-testid="models-search" />
          </div>
          <FacetFilter v-for="fc in facets" :key="fc.key" :fkey="fc.key" :label="fc.label" :set="fc.set" :opts="fc.opts" />
          <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="resetFilter">重置<X /></Button>
        </div>
        <div class="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead class="min-w-56">型号</TableHead><TableHead class="hidden md:table-cell">品牌</TableHead><TableHead class="hidden md:table-cell">类别</TableHead>
                <TableHead class="text-right">点表用法</TableHead><TableHead class="hidden sm:table-cell">最新版本</TableHead><TableHead>状态</TableHead><TableHead class="hidden lg:table-cell">核实方式</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <template v-if="!models"><TableRow v-for="i in 6" :key="i"><TableCell :colspan="7"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
              <TableRow v-for="m in filtered" v-else :key="m.id" class="cursor-pointer" tabindex="0" :data-testid="`model-row-${m.id}`" @click="router.push(`/models/${m.id}`)" @keydown.enter="router.push(`/models/${m.id}`)">
                <TableCell class="whitespace-normal">
                  <div class="font-medium">{{ m.model_no }}</div>
                  <div class="text-xs text-muted-foreground">{{ m.name }}<span class="md:hidden"> · {{ m.brand_name }} · {{ m.category_name }}</span></div>
                </TableCell>
                <TableCell class="hidden whitespace-nowrap md:table-cell">{{ m.brand_name }}</TableCell>
                <TableCell class="hidden whitespace-nowrap md:table-cell">{{ m.category_name }}</TableCell>
                <TableCell class="text-right tabular-nums" :class="!m.variant_count && 'text-muted-foreground'">{{ m.variant_count || '—' }}</TableCell>
                <TableCell class="hidden tabular-nums sm:table-cell"><span v-if="m.latest_version" class="font-mono text-xs">v{{ m.latest_version }}</span><span v-else class="text-muted-foreground">未发布</span></TableCell>
                <TableCell><span class="ac-badge" :data-ac="MODEL_TONE[m.status]">{{ MODEL_STATUS[m.status] }}</span></TableCell>
                <TableCell class="hidden whitespace-nowrap text-muted-foreground lg:table-cell">{{ VERIFY[m.verify] || m.verify }}</TableCell>
              </TableRow>
              <TableRow v-if="models && !filtered.length"><TableCell :colspan="7" class="h-24 text-center text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的型号' : rw ? '还没有型号。点「新建型号」录第一个。' : '平台还没有启用的型号') }}</TableCell></TableRow>
            </TableBody>
          </Table>
        </div>
        <div class="text-sm text-muted-foreground">共 {{ filtered.length }} 个型号</div>
      </TabsContent>

      <!-- 品牌 -->
      <TabsContent value="brands" class="mt-4 flex flex-col gap-3">
        <div class="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader><TableRow><TableHead class="min-w-36">品牌</TableHead><TableHead>编码</TableHead><TableHead class="min-w-40">别名</TableHead><TableHead class="text-right">型号数</TableHead><TableHead>状态</TableHead><TableHead v-if="rw" class="w-10" /></TableRow></TableHeader>
            <TableBody>
              <template v-if="!brands"><TableRow v-for="i in 5" :key="i"><TableCell :colspan="6"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
              <TableRow v-for="b in brands" v-else :key="b.id" :data-testid="`brand-row-${b.code}`">
                <TableCell><span class="flex items-center gap-1.5 font-medium">{{ b.name }}<Lock v-if="b.locked" class="size-3.5 text-muted-foreground" aria-label="已被型号引用（锁定）" /></span></TableCell>
                <TableCell class="font-mono text-xs">{{ b.code }}</TableCell>
                <TableCell class="whitespace-normal"><span v-if="!b.aliases.length" class="text-muted-foreground">—</span><span v-else class="flex flex-wrap gap-1"><Badge v-for="a in b.aliases" :key="a" variant="secondary" class="font-normal">{{ a }}</Badge></span></TableCell>
                <TableCell class="text-right tabular-nums" :class="!b.model_count && 'text-muted-foreground'">{{ b.model_count }}</TableCell>
                <TableCell><span class="ac-badge" :data-ac="ON_TONE[b.status]">{{ b.status === 'active' ? '启用' : '停用' }}</span></TableCell>
                <TableCell v-if="rw">
                  <DropdownMenu :modal="false">
                    <DropdownMenuTrigger as-child><Button variant="ghost" size="icon" class="size-8" aria-label="操作" :data-testid="`brand-menu-${b.code}`"><MoreHorizontal /></Button></DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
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
            <TableHeader><TableRow><TableHead class="min-w-36">类别</TableHead><TableHead>编码</TableHead><TableHead>角色</TableHead><TableHead class="text-right">型号数</TableHead><TableHead>状态</TableHead><TableHead v-if="rw" class="w-10" /></TableRow></TableHeader>
            <TableBody>
              <template v-if="!cats"><TableRow v-for="i in 6" :key="i"><TableCell :colspan="6"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
              <template v-for="[g, list] in catsByGroup" v-else :key="g">
                <TableRow class="bg-muted/40 hover:bg-muted/40"><TableCell :colspan="rw ? 6 : 5" class="py-1.5 text-xs font-medium text-muted-foreground">{{ g }} <span class="tabular-nums">· {{ list.length }}</span></TableCell></TableRow>
                <TableRow v-for="c in list" :key="c.code" :data-testid="`cat-row-${c.code}`">
                  <TableCell><span class="flex items-center gap-1.5 font-medium">{{ c.name }}<Lock v-if="c.locked" class="size-3.5 text-muted-foreground" aria-label="已被型号引用（锁定）" /></span></TableCell>
                  <TableCell class="font-mono text-xs">{{ c.code }}</TableCell>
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
    </Tabs>

    <!-- 新建型号 -->
    <Dialog :open="md.open" :modal="false" @update:open="(o) => !md.busy && (md.open = o)">
      <DialogContent class="sm:max-w-lg" data-testid="model-dialog">
        <DialogHeader><DialogTitle>新建型号</DialogTitle><DialogDescription>先选类别，品牌列表会把这个类别下已有型号的品牌排在前面。新型号是草稿，发布第一版点表后启用。</DialogDescription></DialogHeader>
        <div class="grid gap-4 sm:grid-cols-2">
          <div :class="field"><label :class="label" for="md-cat">类别</label><Combobox id="md-cat" v-model="md.f.category_code" :options="catOpts" placeholder="选择类别" search-placeholder="搜索类别…" data-testid="md-cat" /></div>
          <div :class="field"><label :class="label" for="md-brand">品牌</label><Combobox id="md-brand" v-model="md.f.brand_id" :options="brandOpts" :group-in-trigger="false" :disabled="!md.f.category_code" :placeholder="md.f.category_code ? '选择品牌' : '先选类别'" search-placeholder="搜索品牌或编码…" data-testid="md-brand" /></div>
          <div :class="field"><label :class="label" for="md-no">型号号</label><Input id="md-no" v-model="md.f.model_no" maxlength="80" placeholder="厂家型号，如 DTSU666" class="font-mono" /></div>
          <div :class="field"><label :class="label" for="md-name">名称</label><Input id="md-name" v-model="md.f.name" maxlength="80" placeholder="如 三相电子式电能表" /></div>
          <div :class="field" class="sm:col-span-2"><span :class="label">核实方式</span>
            <div class="inline-flex w-fit rounded-lg bg-muted p-1" role="radiogroup"><button v-for="(t, v) in VERIFY" :key="v" type="button" role="radio" :aria-checked="md.f.verify === v" :class="segBtn(md.f.verify === v)" @click="md.f.verify = v">{{ t }}</button></div>
            <p class="text-xs text-muted-foreground">没有真机时如实选「按手册」。</p>
          </div>
          <div :class="field"><label :class="label" for="md-twin">3D 图元模板 <span class="font-normal text-muted-foreground">（可空）</span></label><Input id="md-twin" v-model="md.f.twin_template" maxlength="60" placeholder="templates.yaml 里的名字" class="font-mono" /></div>
          <div :class="field"><label :class="label" for="md-note">备注</label><Input id="md-note" v-model="md.f.note" maxlength="500" /></div>
        </div>
        <p v-if="md.err" class="text-sm text-destructive" role="alert">{{ md.err }}</p>
        <DialogFooter>
          <Button variant="outline" @click="md.open = false">取消</Button>
          <Button :disabled="!md.f.category_code || md.f.brand_id == null || !md.f.model_no.trim() || md.busy" data-testid="md-save" @click="saveModel">{{ md.busy ? '提交中…' : '新建' }}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>

    <!-- 新建 / 编辑品牌：按已加载的名称 + 别名实时查重 -->
    <Dialog :open="bd.open" :modal="false" @update:open="(o) => !bd.busy && (bd.open = o)">
      <DialogContent class="sm:max-w-md" data-testid="brand-dialog">
        <DialogHeader><DialogTitle>{{ bd.id ? '编辑品牌' : '新建品牌' }}</DialogTitle><DialogDescription>名称和别名会与已有品牌比对（忽略大小写、空格和连字符），防止同一个品牌录成两条。</DialogDescription></DialogHeader>
        <div class="flex flex-col gap-4">
          <div :class="field"><label :class="label" for="bd-name">名称</label><Input id="bd-name" v-model="bd.f.name" maxlength="40" placeholder="如 正泰" :aria-invalid="!!nameDup || undefined" data-testid="bd-name" />
            <p v-if="nameDup" class="flex items-center gap-1 text-xs text-destructive" data-testid="bd-dup"><CircleAlert class="size-3.5 shrink-0" />{{ nameDup }}</p></div>
          <div :class="field"><label :class="label" for="bd-code">编码</label><Input id="bd-code" v-model="bd.f.code" maxlength="40" placeholder="小写字母开头，如 chint" class="font-mono" :disabled="bd.locked" :aria-invalid="!!codeDup || undefined" />
            <p v-if="bd.locked" class="text-xs text-muted-foreground">已被型号引用，编码不能改。</p><p v-else-if="codeDup" class="flex items-center gap-1 text-xs text-destructive"><CircleAlert class="size-3.5 shrink-0" />{{ codeDup }}</p></div>
          <div :class="field"><label :class="label" for="bd-alias">别名</label><Input id="bd-alias" v-model="bd.f.aliases" placeholder="用顿号或逗号分隔，如 CHINT、CHNT" :aria-invalid="!!aliasDup || undefined" data-testid="bd-alias" />
            <p v-if="aliasDup" class="flex items-center gap-1 text-xs text-destructive" data-testid="bd-alias-dup"><CircleAlert class="size-3.5 shrink-0" />{{ aliasDup }}</p>
            <p v-else class="text-xs text-muted-foreground">英文名、简称、铭牌上的写法都可以加。</p></div>
        </div>
        <p v-if="bd.err" class="text-sm text-destructive" role="alert">{{ bd.err }}</p>
        <DialogFooter>
          <Button variant="outline" @click="bd.open = false">取消</Button>
          <Button :disabled="!bd.f.name.trim() || !bd.f.code.trim() || !!nameDup || !!aliasDup || (!bd.locked && !!codeDup) || bd.busy" data-testid="bd-save" @click="saveBrand">{{ bd.busy ? '保存中…' : '保存' }}</Button>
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
      description="没有型号引用它，删除后不可恢复。" confirm-text="删除" @confirm="doDel" />
  </div>
</template>
