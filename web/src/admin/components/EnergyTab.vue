<script setup>
// 项目详情「用电分类」页签（P1-14，规划 3.5 条目 8）：本项目全部电表（含 YAML 管理的、已移出的）的总表 / 大类 / 细分 / 区域 / 计量对象 / max_kw，
// 逐块编辑、多选批量设大类 / 细分 / 区域；下面是区域管理。用电配置不进网关配置包，改完立即生效、不用提交版本，所以 YAML 管理的电表也能配。
// 只给平台 / 代理商管理员（features.energy_config 开时）；客户侧看不到本页签。手机上电表是卡片。
import { ref, reactive, computed, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Pencil, Layers, Plus, Trash2, Lock } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import EnergyFields from './EnergyFields.vue'
import TickBox from './TickBox.vue'
import { api } from '../api.js'
import { me } from '../me.js'
import { DIALOG_TOUCH } from '../devcfg.js'
import { AREA_KIND, KEEP, BATCH_MAX, canEditEnergy, useEnergyRefs, formOf, meterBody, batchBody, energyErr, kwError, areaTree, subtree, withMultiTotal } from '../energy.js'

const props = defineProps({ project: { type: Object, required: true } })
const refs = useEnergyRefs(), meters = ref(null), err = ref(''), pick = ref([])   // pick = 多选的 device_id
const editable = computed(() => canEditEnergy(me.value))
async function load() {
  const sid = props.project.id; err.value = ''
  refs.load(sid)
  try { const r = await api.energyMeters(sid); if (sid === props.project.id) meters.value = r.items } catch (e) { if (sid === props.project.id) { err.value = energyErr(e); meters.value = [] } }
}
watch(() => props.project.id, () => { meters.value = null; pick.value = []; load() }, { immediate: true })
const devOf = computed(() => new Map(refs.devices.map((d) => [d.id, d])))
const yaml = (m) => devOf.value.get(m.device_id)?.managed_by === 'yaml'
const areaPath = computed(() => new Map(areaTree(refs.areas).map((a) => [a.id, a.path])))
const measText = (m) => { if (m.measures_device_id == null) return '—'; const d = devOf.value.get(m.measures_device_id); return d ? `${d.code} · ${d.name}` : `设备 #${m.measures_device_id}` }
const put = (rows) => { const by = new Map(rows.map((r) => [r.device_id, r])); if (meters.value) meters.value = meters.value.map((m) => by.get(m.device_id) || m) }
// 写回之前核对还是不是发起时的项目：切到别的项目后，上一个项目晚到的结果丢掉（评审 r1 建议 4）
const gone = (sid) => sid !== props.project.id

// ---- 多选 ----
const allPicked = computed(() => !!meters.value?.length && pick.value.length === meters.value.length)
const toggle = (id) => { pick.value = pick.value.includes(id) ? pick.value.filter((x) => x !== id) : [...pick.value, id] }
const toggleAll = () => { pick.value = allPicked.value ? [] : meters.value.map((m) => m.device_id) }

// ---- 逐块编辑 ----
const edit = ref(null), form = ref({}), eBusy = ref(false), eErr = ref('')
// 保存中不能取消、不能开别的行（按钮灰，openEdit 也拦）；每次打开一个序号，A 晚到的结果（成功或失败）不落到 B 上（Codex r1 建议 2）
let eSeq = 0
const openEdit = (m) => { if (eBusy.value) return; eSeq++; edit.value = m; form.value = formOf(m); eErr.value = '' }
async function saveEdit() {
  const m = edit.value, b = meterBody(form.value, m)
  if (!Object.keys(b).length) { edit.value = null; return }
  eBusy.value = true; eErr.value = ''
  const sid = props.project.id, my = eSeq, stale = () => gone(sid) || my !== eSeq
  try { const x = await withMultiTotal((c) => api.updateEnergyMeter(sid, m.device_id, c ? { ...b, confirm_multi_total: true } : b)); if (stale()) return; put([x]); edit.value = null; toast.success(`${m.code} 的用电配置已保存，立即生效`) }
  catch (e) { if (!stale()) eErr.value = energyErr(e) } finally { if (my === eSeq) eBusy.value = false }
}
// ---- 批量 ----
const batch = ref(false), bForm = ref({}), bBusy = ref(false), bErr = ref('')
const picked = computed(() => (meters.value || []).filter((m) => pick.value.includes(m.device_id)))
const pickedTotal = computed(() => picked.value.filter((m) => m.is_total).length)
const openBatch = () => { bForm.value = { category_code: KEEP, subitem_id: KEEP, area_id: KEEP }; bErr.value = ''; batch.value = true }
const bPatch = computed(() => Object.fromEntries(Object.entries(bForm.value).filter(([, v]) => v !== KEEP)))
async function saveBatch() {
  if (picked.value.length > BATCH_MAX) { bErr.value = `一次最多批量设置 ${BATCH_MAX} 块，已选 ${picked.value.length} 块；请分几批设置`; return }
  bBusy.value = true; bErr.value = ''
  const body = batchBody(picked.value, bPatch.value)
  try {
    if (!body.items.length) { batch.value = false; return }
    const sid = props.project.id, r = await withMultiTotal((c) => api.batchEnergyMeters(sid, c ? { ...body, confirm_multi_total: true } : body))
    if (gone(sid)) return
    meters.value = r.items; batch.value = false; pick.value = []; toast.success(`已设置 ${body.items.length} 块电表`)
  } catch (e) { bErr.value = energyErr(e, { batch: true }) } finally { bBusy.value = false }
}

// ---- 区域管理 ----
const tree = computed(() => areaTree(refs.areas))
const ad = reactive({ open: false, id: null, name: '', kind: 'other', parent: '', busy: false, err: '' })
const openArea = (a) => Object.assign(ad, { open: true, id: a?.id ?? null, name: a?.name || '', kind: a?.kind || 'other', parent: a?.parent_id == null ? '' : String(a.parent_id), busy: false, err: '' })
const parentOpts = computed(() => { const no = ad.id ? subtree(refs.areas, ad.id) : new Set(); return tree.value.filter((a) => !no.has(a.id)) })
async function saveArea() {
  ad.busy = true; ad.err = ''
  const b = { name: ad.name.trim(), kind: ad.kind, parent_id: ad.parent === '' ? null : +ad.parent }
  try {
    const sid = props.project.id
    if (ad.id) { const x = await api.updateEnergyArea(sid, ad.id, b); if (gone(sid)) return; refs.areas = refs.areas.map((a) => (a.id === x.id ? x : a)) } else { await refs.addArea(b); if (gone(sid)) return }
    ad.open = false; toast.success(`区域「${b.name}」已保存`)
  } catch (e) { ad.err = energyErr(e) } finally { ad.busy = false }
}
const del = reactive({ area: null, busy: false, err: '' })
async function doDel() {
  del.busy = true; del.err = ''
  const a = del.area
  const sid = props.project.id
  try { await api.deleteEnergyArea(sid, a.id); if (gone(sid)) return; refs.areas = refs.areas.filter((x) => x.id !== a.id); del.area = null; toast.success(`已删除区域「${a.name}」`) }
  catch (e) { del.err = e?.code === 'in_use' ? `${e.detail}。删不掉：先把下级区域或设备移到别处再删。` : energyErr(e) } finally { del.busy = false }
}
// 换项目：上一个项目的对话框一起关掉
watch(() => props.project.id, () => { eSeq++; edit.value = null; batch.value = false; ad.open = false; del.area = null; eBusy.value = bBusy.value = ad.busy = del.busy = false })
const SEL = 'h-9 w-full rounded-md border border-input bg-transparent px-2 text-sm max-md:h-10 max-md:text-base dark:bg-input/30'
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="energy-tab">
    <p class="rounded-md border bg-muted/40 px-4 py-3 text-sm text-muted-foreground" data-testid="energy-note">
      给每块电表定总表、用电大类、细分和区域，用于统计电用在了哪一类上（未分项 = 总表 − 已归类分表之和）。改完立即生效，不用提交版本；YAML 管理的电表也能在这里配。
      <b class="font-medium text-foreground">车间总表下还有分表的，只录其中一级</b>，两级都录会重复计量。</p>
    <p v-if="err || refs.err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="energy-error">加载失败：{{ err || refs.err }}
      <Button size="sm" variant="outline" class="ml-2" @click="load">重试</Button></p>
    <Skeleton v-if="!meters" class="h-40 w-full" />
    <section v-else class="flex flex-col gap-2" data-testid="energy-meters">
      <div class="flex flex-wrap items-center gap-2">
        <h3 class="text-sm font-medium">电表 <span class="font-normal tabular-nums text-muted-foreground">{{ meters.length }}</span></h3>
        <template v-if="editable && meters.length">
          <TickBox class="px-1 text-xs text-muted-foreground md:hidden" :checked="allPicked" data-testid="pick-all-card" @change="toggleAll">全选</TickBox>
          <Button variant="outline" class="ml-auto max-md:h-10" :disabled="!pick.length || pick.length > BATCH_MAX" data-testid="energy-batch" @click="openBatch"><Layers />批量设置{{ pick.length ? `（${pick.length}）` : '' }}</Button>
          <p v-if="pick.length > BATCH_MAX" class="w-full text-right text-xs text-destructive" data-testid="energy-batch-limit">一次最多批量设置 {{ BATCH_MAX }} 块，已选 {{ pick.length }} 块；请少选一些，分几批设置。</p>
        </template>
      </div>
      <!-- 手机：每块表一张卡片 -->
      <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="energy-cards">
        <div v-for="m in meters" :key="m.device_id" class="flex flex-col gap-1.5 p-4 text-sm" :data-card="m.code" data-testid="energy-card">
          <div class="flex items-start gap-2">
            <TickBox v-if="editable" class="-m-3 shrink-0 justify-center" :checked="pick.includes(m.device_id)" :aria-label="`选 ${m.code}`" data-testid="card-pick" @change="toggle(m.device_id)" />
            <span class="min-w-0 flex-1 font-medium [overflow-wrap:anywhere]">{{ m.name }}</span>
            <span class="flex flex-wrap justify-end gap-1">
              <Badge v-if="m.is_total" data-testid="badge-total">总表</Badge>
              <Badge v-if="!m.configured" variant="outline" class="text-amber-700 dark:text-amber-400" data-testid="badge-unset">未配置</Badge>
              <Badge v-if="m.status === 'retired'" variant="outline" class="text-muted-foreground">已移出</Badge>
              <Badge v-if="yaml(m)" variant="outline" class="gap-1 text-muted-foreground"><Lock class="size-3" />YAML</Badge></span>
          </div>
          <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
            <dt class="text-muted-foreground">位号</dt><dd class="break-all font-mono">{{ m.code }}</dd>
            <template v-if="!m.is_total"><dt class="text-muted-foreground">大类 · 细分</dt><dd>{{ m.category_name || '未归类' }}<span v-if="m.category_status === 'disabled'" class="ml-1 text-destructive" data-testid="cat-off">已停用</span>{{ m.subitem_name ? ` · ${m.subitem_name}` : '' }}</dd></template>
            <dt class="text-muted-foreground">区域</dt><dd class="[overflow-wrap:anywhere]">{{ areaPath.get(m.area_id) || '—' }}</dd>
            <dt class="text-muted-foreground">计量对象</dt><dd class="[overflow-wrap:anywhere]">{{ measText(m) }}</dd>
            <dt class="text-muted-foreground">max_kw</dt><dd class="tabular-nums">{{ m.max_kw ?? '—' }}</dd>
          </dl>
          <Button v-if="editable" variant="outline" class="mt-1.5 h-10" :disabled="eBusy" data-testid="card-energy-edit" @click="openEdit(m)"><Pencil />编辑</Button>
        </div>
        <div v-if="!meters.length" class="p-8 text-center text-sm text-muted-foreground">这个项目还没有电表</div>
      </div>
      <div class="hidden overflow-x-auto rounded-lg border md:block">
        <Table data-testid="energy-table">
          <TableHeader><TableRow>
            <TableHead v-if="editable" class="w-px"><TickBox :checked="allPicked" aria-label="全选" data-testid="pick-all" @change="toggleAll" /></TableHead>
            <TableHead>位号 / 名称</TableHead><TableHead>总表</TableHead><TableHead>大类</TableHead><TableHead>细分</TableHead><TableHead>区域</TableHead><TableHead>计量对象</TableHead>
            <TableHead class="text-right">max_kw</TableHead><TableHead>状态</TableHead><TableHead v-if="editable" class="w-px" /></TableRow></TableHeader>
          <TableBody>
            <TableRow v-for="m in meters" :key="m.device_id" :data-code="m.code">
              <TableCell v-if="editable"><TickBox :checked="pick.includes(m.device_id)" :aria-label="`选 ${m.code}`" data-testid="row-pick" @change="toggle(m.device_id)" /></TableCell>
              <TableCell><div class="font-mono text-xs">{{ m.code }}</div><div class="max-w-48 truncate">{{ m.name }}</div></TableCell>
              <TableCell>{{ m.is_total ? '是' : '' }}</TableCell>
              <TableCell class="whitespace-nowrap"><template v-if="!m.is_total">{{ m.category_name || '未归类' }}<Badge v-if="m.category_status === 'disabled'" variant="outline" class="ml-1 text-destructive" data-testid="cat-off">已停用</Badge></template></TableCell>
              <TableCell>{{ m.subitem_name || '' }}</TableCell>
              <TableCell class="max-w-48 truncate">{{ areaPath.get(m.area_id) || '—' }}</TableCell>
              <TableCell class="max-w-48 truncate text-xs">{{ measText(m) }}</TableCell>
              <TableCell class="text-right tabular-nums">{{ m.max_kw ?? '—' }}</TableCell>
              <TableCell class="whitespace-nowrap"><span class="flex gap-1">
                <Badge v-if="!m.configured" variant="outline" class="text-amber-700 dark:text-amber-400" data-testid="badge-unset">未配置</Badge>
                <Badge v-if="m.status === 'retired'" variant="outline" class="text-muted-foreground">已移出</Badge>
                <Badge v-if="yaml(m)" variant="outline" class="gap-1 text-muted-foreground"><Lock class="size-3" />YAML</Badge>
                <span v-if="m.configured && m.status === 'active' && !yaml(m)" class="text-xs text-muted-foreground">在用</span></span></TableCell>
              <TableCell v-if="editable"><Button size="sm" variant="ghost" :disabled="eBusy" data-testid="energy-edit" @click="openEdit(m)"><Pencil />编辑</Button></TableCell>
            </TableRow>
            <TableRow v-if="!meters.length"><TableCell colspan="10" class="py-8 text-center text-sm text-muted-foreground">这个项目还没有电表</TableCell></TableRow>
          </TableBody>
        </Table>
      </div>
    </section>

    <section class="flex flex-col gap-2" data-testid="energy-areas">
      <div class="flex flex-wrap items-center gap-2"><h3 class="text-sm font-medium">区域</h3>
        <span class="text-xs text-muted-foreground">可多级（楼栋 → 楼层 → 房间），设备和电表都可以挂区域</span>
        <Button v-if="editable" variant="outline" class="ml-auto max-md:h-10" data-testid="area-new" @click="openArea()"><Plus />新建区域</Button></div>
      <ul class="flex flex-col divide-y rounded-lg border text-sm">
        <li v-for="a in tree" :key="a.id" class="flex min-h-10 items-center gap-2 px-3 py-1" :style="{ paddingLeft: `${0.75 + a.depth * 1.25}rem` }" :data-area="a.name">
          <span class="min-w-0 flex-1 [overflow-wrap:anywhere]">{{ a.name }}<span class="ml-2 text-xs text-muted-foreground">{{ AREA_KIND[a.kind] || a.kind }}</span></span>
          <template v-if="editable">
            <Button size="icon" variant="ghost" class="size-10 md:size-8" :aria-label="`改 ${a.name}`" data-testid="area-edit" @click="openArea(a)"><Pencil /></Button>
            <Button size="icon" variant="ghost" class="size-10 text-destructive md:size-8" :aria-label="`删 ${a.name}`" data-testid="area-del" @click="Object.assign(del, { area: a, err: '' })"><Trash2 /></Button></template>
        </li>
        <li v-if="!tree.length" class="p-6 text-center text-muted-foreground">还没有区域</li>
      </ul>
    </section>

    <Dialog :open="!!edit" :modal="false" @update:open="(o) => !o && !eBusy && (edit = null)">
      <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-xl', DIALOG_TOUCH]" data-testid="energy-edit-dialog">
        <DialogHeader><DialogTitle>用电配置 {{ edit?.code }}</DialogTitle><DialogDescription>{{ edit?.name }}。保存后立即生效，不用提交版本。</DialogDescription></DialogHeader>
        <EnergyFields v-if="edit" v-model:form="form" :refs="refs" :orig="edit" :self-id="edit.device_id" :disabled="eBusy" />
        <p v-if="eErr" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="energy-edit-error">{{ eErr }}</p>
        <DialogFooter><Button variant="ghost" class="max-md:h-10" :disabled="eBusy" data-testid="energy-edit-cancel" @click="edit = null">取消</Button>
          <Button class="max-md:h-10" :disabled="eBusy || !!kwError(form.max_kw)" data-testid="energy-save" @click="saveEdit">保存</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <Dialog :open="batch" :modal="false" @update:open="(o) => !o && !bBusy && (batch = false)">
      <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-xl', DIALOG_TOUCH]" data-testid="energy-batch-dialog">
        <DialogHeader><DialogTitle>批量设置 {{ pick.length }} 块电表</DialogTitle>
          <DialogDescription>选「不改」的项保持各表原样。一块不通过整批都不生效。</DialogDescription></DialogHeader>
        <EnergyFields v-model:form="bForm" :refs="refs" batch :disabled="bBusy" />
        <p v-if="pickedTotal && bForm.category_code !== KEEP" class="text-xs text-muted-foreground" data-testid="batch-total-note">选中的 {{ pickedTotal }} 块是总表，不设大类和细分。</p>
        <p v-if="bErr" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="energy-batch-error">{{ bErr }}</p>
        <DialogFooter><Button variant="ghost" class="max-md:h-10" :disabled="bBusy" data-testid="energy-batch-cancel" @click="batch = false">取消</Button>
          <Button class="max-md:h-10" :disabled="bBusy || !Object.keys(bPatch).length" data-testid="energy-batch-save" @click="saveBatch">保存</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <Dialog :open="ad.open" :modal="false" @update:open="(o) => !o && !ad.busy && (ad.open = false)">
      <DialogContent :class="['sm:max-w-md', DIALOG_TOUCH]" data-testid="area-dialog">
        <DialogHeader><DialogTitle>{{ ad.id ? '改区域' : '新建区域' }}</DialogTitle><DialogDescription>上级不能选它自己和它的下级。</DialogDescription></DialogHeader>
        <div class="grid gap-3">
          <Input v-model="ad.name" maxlength="40" placeholder="名称，如 一车间" class="max-md:h-10 max-md:text-base" aria-label="区域名称" data-testid="area-name" />
          <select v-model="ad.kind" :class="SEL" aria-label="区域类型"><option v-for="(t, k) in AREA_KIND" :key="k" :value="k">{{ t }}</option></select>
          <select v-model="ad.parent" :class="SEL" aria-label="上级区域" data-testid="area-parent"><option value="">顶层（没有上级）</option><option v-for="a in parentOpts" :key="a.id" :value="String(a.id)">{{ a.path }}</option></select>
        </div>
        <p v-if="ad.err" class="text-sm text-destructive" role="alert">{{ ad.err }}</p>
        <DialogFooter><Button variant="ghost" class="max-md:h-10" @click="ad.open = false">取消</Button><Button class="max-md:h-10" :disabled="!ad.name.trim() || ad.busy" data-testid="area-save" @click="saveArea">保存</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <Dialog :open="!!del.area" :modal="false" @update:open="(o) => !o && !del.busy && (del.area = null)">
      <DialogContent :class="['sm:max-w-md', DIALOG_TOUCH]" data-testid="area-del-dialog">
        <DialogHeader><DialogTitle>删除区域「{{ del.area?.name }}」？</DialogTitle><DialogDescription>有下级区域或挂着设备的区域删不掉，要先移走。</DialogDescription></DialogHeader>
        <p v-if="del.err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="area-del-error">{{ del.err }}</p>
        <DialogFooter><Button variant="ghost" class="max-md:h-10" @click="del.area = null">取消</Button><Button variant="destructive" class="max-md:h-10" :disabled="del.busy" data-testid="area-del-ok" @click="doDel">删除</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
</template>
