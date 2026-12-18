<script setup>
// 型号详情的「规格」页签（P2-02，开关 MODEL_SPEC 开时才出）。接口见 newco/api_admin_models.py 规格一节（P2-01b）。
// 现有型号当「系列」，规格是系列下的具体型号：后缀、完整型号、额定参数、默认点表用法。默认规格（后缀空）跟随系列，只能改排序。
// 写入口（加一条、粘贴一张表、编辑）由父组件传 rw：平台管理员，或服务商自己的私有型号（P2-07）；其余只读，接口也只给启用的规格。
// 改后缀时后端不重拼完整型号：完整型号还是「系列号 + 旧后缀」的，这里跟着改好并一起传 model_no。
import { ref, reactive, computed, watch } from 'vue'
import { Plus, ClipboardPaste, Pencil, CircleAlert } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import ChoiceSelect from '@/components/form/ChoiceSelect.vue'
import { api } from '../api.js'
import { SPEC_STATUS, SPEC_MAX_BATCH, ratedPretty, ratedLines, parseRated, specModelNo, specKey, specErrText, parseSpecTable } from '../models.js'
import { DIALOG_TOUCH } from '../devcfg.js'

const props = defineProps({ model: { type: Object, required: true }, specs: { type: Array, default: () => [] }, variants: { type: Array, default: () => [] }, rw: Boolean })
// 额定参数显示中文名、单位：取类别的 spec_schema（开关 CATEGORY_FORMS 开时才有；没有就用 models.js 里常用键的中文）
const schema = ref([])
watch(() => props.model.category_code, async (code) => {
  schema.value = []
  try { const cats = await api.modelCategories(); if (code === props.model.category_code) schema.value = cats.find((c) => c.code === code)?.spec_schema || [] } catch { /* 没取到就用键名的中文 */ }
}, { immediate: true })
const pretty = (r) => ratedPretty(r, schema.value)
const emit = defineEmits(['changed'])
const canAdd = computed(() => props.rw && props.model.status !== 'retired')   // 停产系列不能再加规格（改已有的照常）
const vOpts = computed(() => props.variants.filter((v) => v.status !== 'retired' || v.id === sd.old?.variant_id))   // 停用的用法不给选（已经选着的留着）
const vName = (id) => (id == null ? '' : props.variants.find((v) => v.id === id)?.name || '其他用法')   // 服务商看不到的用法（未发布 / 停用）不露 id
const TONE = { active: 'success', retired: 'none' }

// ---------- 加一条 / 编辑 ----------
const sd = reactive({ open: false, busy: false, err: '', old: null, prevSuffix: '', f: {} })
const isDef = computed(() => !!sd.old?.is_default)
function openSpec(s) {
  Object.assign(sd, { open: true, busy: false, err: '', old: s || null, prevSuffix: s?.suffix || '',
    f: { suffix: s?.suffix || '', model_no: s ? s.model_no : '', rated: ratedLines(s?.rated), variant_id: s?.variant_id ?? '', sort: s?.sort ?? 0, status: s?.status || 'active' } })
}
// 编辑时改后缀：完整型号还是「系列号 + 旧后缀」拼出来的，就跟着换成新后缀（后端不会自己重拼）
watch(() => sd.f.suffix, (n) => {
  if (sd.old && n !== sd.prevSuffix && sd.f.model_no === specModelNo(props.model.model_no, sd.prevSuffix)) sd.f.model_no = specModelNo(props.model.model_no, n)
  sd.prevSuffix = n
})
const rated = computed(() => parseRated(sd.f.rated, sd.old?.rated))
const sortBad = computed(() => !/^\d+$/.test(String(sd.f.sort)) || +sd.f.sort > 100000)
// 后缀和本系列已有的重复：本地先说（后端撞唯一索引只给一句笼统的 409）
const sufDup = computed(() => { const k = specKey(sd.f.suffix); return !isDef.value && k ? props.specs.find((x) => x.suffix && x.id !== sd.old?.id && specKey(x.suffix) === k)?.suffix || '' : '' })
const sdMissing = computed(() => (isDef.value ? sortBad.value : !specKey(sd.f.suffix) || !!rated.value.e || sortBad.value || !!sufDup.value))
function specBody() {
  const f = sd.f, vid = f.variant_id === '' ? null : +f.variant_id
  if (isDef.value) return { sort: +f.sort }
  // 编辑时清空完整型号 = 按「系列号 + 后缀」重拼（后端 PATCH 不会自己拼，不传就留着旧的）
  const no = f.model_no.trim() || (sd.old ? specModelNo(props.model.model_no, f.suffix) : '')
  const b = { suffix: f.suffix.trim(), rated: rated.value.o, variant_id: vid, sort: +f.sort, ...(no ? { model_no: no } : {}) }
  if (!sd.old) return b
  const o = sd.old, out = {}
  for (const k of ['suffix', 'model_no', 'variant_id', 'sort']) if (k in b && b[k] !== o[k]) out[k] = b[k]
  if (f.rated !== ratedLines(o.rated) && JSON.stringify(b.rated) !== JSON.stringify(o.rated)) out.rated = b.rated   // 额定参数框没动过就不发，免得按文字解析改了原值的类型
  if (f.status !== o.status) out.status = f.status
  return out
}
async function saveSpec() {
  sd.busy = true; sd.err = ''
  try {
    const b = specBody()
    if (sd.old) { if (Object.keys(b).length) await api.updateSpec(props.model.id, sd.old.id, b); toast.success('规格已保存') }
    else { const x = await api.createSpec(props.model.id, b); toast.success(`已加规格 ${x.model_no}`) }
    sd.open = false; emit('changed')
  } catch (e) { sd.err = specErrText(e) } finally { sd.busy = false }
}

// ---------- 粘贴一张表 ----------
const SAMPLE = '后缀\t完整型号\trated_kw\tfad_m3min\n-37\t\t37\t6.2\n-55\t\t55\t10'
const pt = reactive({ open: false, busy: false, err: '', text: '', srvRows: [] })
const openPaste = () => Object.assign(pt, { open: true, busy: false, err: '', text: '', srvRows: [] })
const parsed = computed(() => parseSpecTable(pt.text, props.variants, props.specs, props.model.model_no))
watch(() => pt.text, () => { pt.srvRows = []; pt.err = '' })
const srvErr = (row) => pt.srvRows.find((r) => r.row === row)?.errors || []
const localBad = computed(() => parsed.value.rows.filter((r) => r.errors.length).length)
async function savePaste() {
  pt.busy = true; pt.err = ''; pt.srvRows = []
  try { const got = await api.batchSpecs(props.model.id, parsed.value.items); pt.open = false; toast.success(`已加 ${got.length} 条规格`); emit('changed') }
  catch (e) { pt.err = specErrText(e); pt.srvRows = e.rows || [] } finally { pt.busy = false }
}
function guardPaste(e) { if (pt.text.trim() && !window.confirm('放弃已粘贴的表？')) e.preventDefault() }

const label = 'text-sm font-medium'
const field = 'flex flex-col gap-1.5'
const segBtn = (on) => ['h-8 max-md:h-10 rounded-md px-3 text-sm transition-colors', on ? 'bg-background font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground']
</script>

<template>
  <section class="flex min-w-0 flex-col gap-3" aria-labelledby="spec-h" data-testid="specs-panel">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 id="spec-h" class="text-base font-semibold">规格 <span class="font-normal text-muted-foreground tabular-nums">{{ specs.length }} 条</span></h2>
      <div v-if="canAdd" class="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" class="max-md:h-10" data-testid="spec-paste" @click="openPaste"><ClipboardPaste />粘贴规格表</Button>
        <Button variant="outline" size="sm" class="max-md:h-10" data-testid="spec-new" @click="openSpec()"><Plus />加一条规格</Button>
      </div>
    </div>
    <p class="text-sm text-muted-foreground">{{ rw ? '同一系列下的具体型号，各有自己的额定参数。默认规格就是系列本身（跟随系列的型号号和额定参数）。配设备时只有一条规格就不用选。' : '同一系列下的具体型号。配设备时按规格选，只有一条时不用选。' }}</p>

    <!-- 手机：卡片 -->
    <ul class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="specs-cards">
      <li v-for="s in specs" :key="s.id" class="flex flex-col gap-1 px-4 py-3 text-sm" :data-testid="`spec-card-${s.id}`">
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0"><span class="font-mono font-medium break-all">{{ s.model_no }}</span>
            <Badge v-if="s.is_default" variant="secondary" class="ml-1.5 font-normal">默认</Badge></div>
          <span class="ac-badge shrink-0" :data-ac="TONE[s.status]">{{ SPEC_STATUS[s.status] || s.status }}</span>
        </div>
        <div class="text-xs text-muted-foreground">后缀 <span class="font-mono">{{ s.suffix || '（空）' }}</span><template v-if="s.variant_id != null"> · 用法 {{ vName(s.variant_id) }}</template></div>
        <div class="text-xs tabular-nums [overflow-wrap:anywhere]" :class="!pretty(s.rated) && 'text-muted-foreground'">{{ pretty(s.rated) || '没有额定参数' }}</div>
        <Button v-if="rw" variant="link" class="h-10 w-fit px-0 text-xs" :data-testid="`spec-card-edit-${s.id}`" @click="openSpec(s)"><Pencil class="size-3.5" />编辑</Button>
      </li>
    </ul>
    <!-- 电脑：表格 -->
    <div class="hidden overflow-x-auto rounded-lg border md:block">
      <Table data-testid="specs-table">
        <TableHeader><TableRow>
          <TableHead class="min-w-40">完整型号</TableHead><TableHead>后缀</TableHead><TableHead class="min-w-48">额定参数</TableHead><TableHead>点表用法</TableHead><TableHead>状态</TableHead><TableHead class="text-right">排序</TableHead><TableHead v-if="rw" class="w-16" />
        </TableRow></TableHeader>
        <TableBody>
          <TableRow v-for="s in specs" :key="s.id" :data-testid="`spec-row-${s.id}`">
            <TableCell class="whitespace-normal"><span class="font-mono">{{ s.model_no }}</span><Badge v-if="s.is_default" variant="secondary" class="ml-1.5 font-normal">默认</Badge></TableCell>
            <TableCell class="font-mono text-xs" :class="!s.suffix && 'text-muted-foreground'">{{ s.suffix || '（空）' }}</TableCell>
            <TableCell class="whitespace-normal text-xs tabular-nums" :class="!pretty(s.rated) && 'text-muted-foreground'">{{ pretty(s.rated) || '—' }}</TableCell>
            <TableCell class="text-xs" :class="s.variant_id == null && 'text-muted-foreground'">{{ s.variant_id == null ? '取最新' : vName(s.variant_id) }}</TableCell>
            <TableCell><span class="ac-badge" :data-ac="TONE[s.status]">{{ SPEC_STATUS[s.status] || s.status }}</span></TableCell>
            <TableCell class="text-right tabular-nums">{{ s.sort }}</TableCell>
            <TableCell v-if="rw"><Button variant="ghost" size="sm" class="h-7 px-2" :data-testid="`spec-edit-${s.id}`" @click="openSpec(s)"><Pencil />编辑</Button></TableCell>
          </TableRow>
          <TableRow v-if="!specs.length"><TableCell :colspan="rw ? 7 : 6" class="h-20 text-center text-muted-foreground">还没有规格</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>

    <!-- 加一条 / 编辑 -->
    <Dialog :open="sd.open" :modal="false" @update:open="(o) => !sd.busy && (sd.open = o)">
      <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-lg', DIALOG_TOUCH]" data-testid="spec-dialog">
        <DialogHeader><DialogTitle>{{ sd.old ? `编辑规格 ${sd.old.model_no}` : '加一条规格' }}</DialogTitle>
          <DialogDescription>{{ isDef ? '默认规格跟随系列：型号号、额定参数请在「编辑型号」里改，这里只能改排序。' : '已经配入的设备不受影响（设备的额定参数是配入时抄的）。' }}</DialogDescription></DialogHeader>
        <div class="grid gap-4 sm:grid-cols-2">
          <template v-if="!isDef">
            <div :class="field"><label :class="label" for="sd-suffix">后缀</label><Input id="sd-suffix" v-model="sd.f.suffix" maxlength="40" class="font-mono max-md:h-10 max-md:text-base" placeholder="如 -H" data-testid="sd-suffix" :aria-invalid="!!sufDup || undefined" />
              <p v-if="sufDup" class="text-xs text-destructive" data-testid="sd-suffix-dup">本系列已有后缀 {{ sufDup }}</p></div>
            <div :class="field"><label :class="label" for="sd-no">完整型号</label><Input id="sd-no" v-model="sd.f.model_no" maxlength="80" class="font-mono max-md:h-10 max-md:text-base" :placeholder="specModelNo(model.model_no, sd.f.suffix) || '不填 = 系列号 + 后缀'" data-testid="sd-no" />
              <p class="text-xs text-muted-foreground">{{ sd.old ? '改后缀不会自动重拼完整型号；原来是「系列号 + 后缀」的已跟着改，核对后保存。' : '不填 = 系列号 + 后缀。' }}</p></div>
            <div :class="[field, 'sm:col-span-2']"><label :class="label" for="sd-rated">额定参数</label>
              <textarea id="sd-rated" v-model="sd.f.rated" rows="3" spellcheck="false" placeholder="每行一个，如&#10;rated_kw = 37&#10;fad_m3min = 6.2" data-testid="sd-rated" :aria-invalid="!!rated.e || undefined"
                class="w-full rounded-md border border-input bg-transparent px-3 py-2 font-mono text-xs leading-relaxed shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 max-md:text-base dark:bg-input/[0.13]" />
              <p v-if="rated.e" class="flex items-center gap-1 text-xs text-destructive"><CircleAlert class="size-3.5 shrink-0" />{{ rated.e }}</p>
              <p v-else class="text-xs text-muted-foreground">配入这个规格的设备会抄这份额定参数（整份替换，不和系列合并）。</p></div>
            <div :class="field"><label :class="label" for="sd-variant">点表用法</label>
              <ChoiceSelect id="sd-variant" v-model="sd.f.variant_id" data-testid="sd-variant" :options="[['', '取系列最新发布的'], ...vOpts.map((v) => [v.id, `${v.name}（${v.code}）`])]" /></div>
          </template>
          <div :class="field"><label :class="label" for="sd-sort">排序</label><Input id="sd-sort" v-model="sd.f.sort" inputmode="numeric" class="tabular-nums max-md:h-10 max-md:text-base" data-testid="sd-sort" :aria-invalid="sortBad || undefined" /></div>
          <div v-if="sd.old && !isDef" :class="[field, 'sm:col-span-2']"><span :class="label">状态</span>
            <div class="inline-flex w-fit rounded-lg bg-muted p-1" role="radiogroup"><button v-for="(t, v) in SPEC_STATUS" :key="v" type="button" role="radio" :aria-checked="sd.f.status === v" :class="segBtn(sd.f.status === v)" :data-testid="`sd-st-${v}`" @click="sd.f.status = v">{{ t }}</button></div>
            <p v-if="sd.f.status === 'retired'" class="text-xs text-[var(--ui-warning)]">停用后新设备不能再选这个规格，已配入的不受影响。</p></div>
        </div>
        <p v-if="sd.err" class="text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="sd-err">{{ sd.err }}</p>
        <DialogFooter><Button variant="outline" class="max-md:h-10" @click="sd.open = false">取消</Button>
          <Button class="max-md:h-10" :disabled="sdMissing || sd.busy" data-testid="sd-save" @click="saveSpec">{{ sd.busy ? '保存中…' : sd.old ? '保存' : '加规格' }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <!-- 粘贴一张表 -->
    <Dialog :open="pt.open" :modal="false" @update:open="(o) => !pt.busy && (pt.open = o)">
      <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-2xl', DIALOG_TOUCH]" data-testid="spec-paste-dialog" @interact-outside="(e) => e.preventDefault()" @escape-key-down="guardPaste">
        <DialogHeader><DialogTitle>粘贴规格表：{{ model.model_no }}</DialogTitle>
          <DialogDescription>从 Excel 复制整张表粘进来。第一行是表头：「后缀」必有，「完整型号」「排序」「用法」（填用法编码）可选，其余列都当额定参数（列名就是参数名）。一次最多 {{ SPEC_MAX_BATCH }} 行，有一行不对整批不写。</DialogDescription></DialogHeader>
        <textarea v-model="pt.text" rows="7" spellcheck="false" :placeholder="SAMPLE" aria-label="规格表" data-testid="paste-text"
          class="min-h-32 w-full rounded-md border border-input bg-transparent px-3 py-2 font-mono text-xs leading-relaxed shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 max-md:text-base dark:bg-input/[0.13]" />
        <p v-if="parsed.error" class="flex items-center gap-1 text-sm text-destructive" role="alert" data-testid="paste-error"><CircleAlert class="size-4 shrink-0" />{{ parsed.error }}</p>
        <div v-else-if="parsed.rows.length" class="flex flex-col gap-2" data-testid="paste-preview">
          <p class="text-xs text-muted-foreground">{{ parsed.rows.length }} 行<template v-if="parsed.keys.length">；额定参数列：<span class="font-mono">{{ parsed.keys.join('、') }}</span></template><template v-if="localBad">；<span class="text-destructive">{{ localBad }} 行要先改</span></template></p>
          <ul class="flex max-h-64 flex-col divide-y overflow-y-auto rounded-lg border text-xs">
            <li v-for="(r, i) in parsed.rows" :key="r.row" class="flex flex-col gap-0.5 px-3 py-2" :data-testid="`paste-row-${r.row}`">
              <div class="flex flex-wrap items-baseline gap-x-2"><span class="tabular-nums text-muted-foreground">{{ r.row }}</span>
                <span class="font-mono font-medium break-all">{{ parsed.items[i].model_no || specModelNo(model.model_no, parsed.items[i].suffix) }}</span>
                <span class="tabular-nums text-muted-foreground [overflow-wrap:anywhere]">{{ pretty(parsed.items[i].rated) }}</span></div>
              <p v-for="e in [...r.errors, ...srvErr(r.row)]" :key="e" class="text-destructive [overflow-wrap:anywhere]">{{ e }}</p>
            </li>
          </ul>
        </div>
        <p v-if="pt.err" class="text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="paste-srv-err">{{ pt.err }}</p>
        <DialogFooter><Button variant="outline" class="max-md:h-10" @click="pt.open = false">取消</Button>
          <Button class="max-md:h-10" :disabled="!parsed.items.length || !!localBad || pt.busy" data-testid="paste-save" @click="savePaste">{{ pt.busy ? '导入中…' : `导入 ${parsed.items.length} 行` }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </section>
</template>
