<script setup>
// 型号详情（二期第 2 段）：点表用法（variant）→ 版本 → 点表 / 默认告警。草稿用 JSON 文本框新建（复制已有版本或从空白开始），
// 或上传文件（Excel / CSV / JSON，P1-20：预览逐行问题、自动生成轮询块，见 PointmapUpload.vue），发布前后端再校验一次。
// 写入口只对 can('models','rw') 显示；服务商管理员只读，接口只给已发布版本。P2-07（开关 AGENT_MODELS）：服务商自己的私有型号（mine）可以改，草稿也看得到。
// P2-02：开关 MODEL_SPEC 开时页面分「点表」「规格」两个页签（规格见 SpecsPanel.vue，页签进地址栏 ?tab=specs）；关时没有页签，和以前一样。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, Eye, Plus, CircleAlert, Copy, FilePlus2, Ban, Pencil, Lock, FileUp } from '@lucide/vue'
import Combobox from '@/components/form/Combobox.vue'
import PointmapUpload from '../components/PointmapUpload.vue'
import { toast } from 'vue-sonner'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { api, errText } from '../api.js'
import { can } from '../me.js'
import { MODEL_STATUS, MODEL_TONE, PROFILE_STATUS, PROFILE_TONE, VERIFY, TRANSPORT, splitProblems, hex, contentProblems, profileStatus, twinOptions, specOn, ownModels, ownCat, brandFits, TOUCH } from '../models.js'
import { SEVERITY, SEV_TONE } from '../alarms.js'   // 型号默认告警的 level 与告警中心同一套级别（alarm_level 表）
import { keyLabel } from '../pointKeys.js'
import { DIALOG_TOUCH } from '../devcfg.js'
import SpecsPanel from '../components/SpecsPanel.vue'
import { me } from '../me.js'
import ProfileImports from '../components/ProfileImports.vue'
import { importOn } from '../profileImport.js'
import SubmissionPanel from '../components/SubmissionPanel.vue'
import ModelCopyDialog from '../components/ModelCopyDialog.vue'
import { reviewOn } from '../modelReview.js'

const route = useRoute(), router = useRouter()
const own = computed(() => ownModels(me.value))
const review = computed(() => own.value && reviewOn(me.value))   // 提交到公共库、复制为我的型号（P2-10，开关 MODEL_REVIEW）
const frozen = ref(false), copying = ref(false)   // frozen = 待审核，不能改
const rw = computed(() => can('models', 'rw') || (own.value && d.value?.model.mine === true && !frozen.value))
// 自己的型号停产后后端不收新用法、也不让发布（409），按钮一起收起来；平台页面照旧
const ownRetired = computed(() => own.value && d.value?.model.status === 'retired')
const d = ref(null), loadErr = ref('')
const vid = ref(null), pid = ref(null)
let loadSeq = 0   // 切型号时慢的那次后到，不能盖掉新的
async function load(keep) {
  const my = ++loadSeq
  loadErr.value = ''
  try {
    const r = await api.model(route.params.id)
    if (my !== loadSeq) return
    d.value = r
    const vs = d.value.variants
    const want = !keep && d.value.profiles.find((p) => p.id === Number(route.query.profile))   // 从 AI 导入存完草稿跳过来：直接选中那一版
    if (want) { vid.value = want.variant_id; pid.value = want.id; return }
    if (!vs.some((v) => v.id === vid.value)) vid.value = vs[0]?.id ?? null
    if (!keep || !d.value.profiles.some((p) => p.id === pid.value)) pid.value = pickDefault()
  } catch (e) { if (my === loadSeq) loadErr.value = errText(e) }
}
// 规格页签：开关开、而且这次详情真带了 specs 才出（开关刚关上、后端没给就不出）
const spec = computed(() => specOn(me.value) && Array.isArray(d.value?.specs))
const view = computed({ get: () => (spec.value && route.query.tab === 'specs' ? 'specs' : 'profiles'),
  set: (v) => router.replace({ query: { ...route.query, tab: v === 'specs' ? 'specs' : undefined } }) })
const variant = computed(() => d.value?.variants.find((v) => v.id === vid.value) || null)
const versions = computed(() => [...(variant.value?.profiles || [])].sort((a, b) => b.version - a.version))
// 默认看最新的已发布版本，没有就看最新一版
function pickDefault() { const v = versions.value; return (v.find((p) => p.status === 'published') || v[0])?.id ?? null }
const prof = computed(() => versions.value.find((p) => p.id === pid.value) || null)
watch(vid, () => { if (!versions.value.some((p) => p.id === pid.value)) pid.value = pickDefault() })
watch(() => route.params.id, () => { if (route.name !== 'model') return; frozen.value = copying.value = false; if (review.value) d.value = null; load() })
load()

// 内容形状不对（polls 不是数组、range 不是数组……）就不渲染表格，改成列出问题，免得整页报错
const shapeErrs = computed(() => (prof.value ? contentProblems(prof.value.content) : []))
const c = computed(() => (shapeErrs.value.length ? {} : prof.value?.content || {}))
const isLora = computed(() => (prof.value?.transport || 'modbus') !== 'modbus')
const fmtNum = (n) => (n == null ? '' : String(+(+n).toPrecision(6)))
const scaleText = (p) => p.convert?.kind === 'ma_linear' ? `${Array.isArray(p.convert.in) ? p.convert.in.join('–') : '?'} mA → ${Array.isArray(p.convert.out) ? p.convert.out.join('–') : '?'}` : p.scale != null && p.scale !== 1 ? `× ${fmtNum(p.scale)}` : ''
const pollText = computed(() => (c.value.polls || []).map((p) => `FC${String(p.fc).padStart(2, '0')} ${hex(p.start)} × ${p.count}${p.interval_s ? `，${p.interval_s} s` : ''}`))
const byteOrder = computed(() => { const b = c.value.byte_order; return !b ? '' : typeof b === 'string' ? b : `字 ${b.word === 'big' ? '高前' : '低前'} / 字节 ${b.byte === 'big' ? '高前' : '低前'}` })
const dur = (s) => (s == null ? '—' : s >= 60 && s % 60 === 0 ? `${s / 60} 分钟` : `${s} 秒`)
const when = (t) => (t ? new Date(t).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }) : '')

// ---------- 编辑型号（第 2 段遗留：建好后没有编辑入口）。有发布过的点表后类别 / 品牌 / 型号号锁定。暂定，按 Fable ----------
const me_ = reactive({ open: false, busy: false, err: '', f: {}, cats: [], brands: [], twins: null, twinsErr: false })
async function openEdit() {
  const m = d.value.model
  Object.assign(me_, { open: true, busy: false, err: '', f: { category_code: m.category_code, brand_id: m.brand_id, model_no: m.model_no, name: m.name || '', verify: m.verify, status: m.status, twin_template: m.twin_template || '', note: m.note || '' } })
  if (!me_.twins) loadTwins()
  const [c, b] = await Promise.all([api.modelCategories(), api.modelBrands()]); me_.cats = c; me_.brands = b
}
// 模板清单：失败不当空清单（否则合法旧值会被标成「清单外」），字段下提示并可重试
async function loadTwins() { me_.twinsErr = false; try { me_.twins = await api.twinTemplates() } catch { me_.twinsErr = true } }
// 清单外的旧值单列一项（不改它就不发，后端也只校验改动的值）；清单没拿到时只列当前值、不判清单外
const editTwins = computed(() => twinOptions(me_.twins, d.value?.model.twin_template || ''))
const editCats = computed(() => me_.cats.filter((c) => (c.status === 'active' && (!own.value || ownCat(c))) || c.code === me_.f.category_code).map((c) => ({ value: c.code, label: c.name, group: c.group_name || '未分组' })))
const editBrands = computed(() => me_.brands.filter((b) => (b.status === 'active' && brandFits(b, d.value?.model, !own.value)) || b.id === me_.f.brand_id).map((b) => ({ value: b.id, label: b.name, hint: b.code })))
async function saveEdit() {
  me_.busy = true; me_.err = ''
  const m = d.value.model, f = me_.f, n = { ...f, model_no: f.model_no.trim(), name: f.name.trim(), twin_template: f.twin_template || null, note: f.note.trim() }
  const diff = Object.fromEntries(Object.entries(n).filter(([k, v]) => v !== (m[k] ?? (k === 'twin_template' ? null : ''))))
  try { if (Object.keys(diff).length) await api.updateModel(m.id, diff); me_.open = false; toast.success('型号已保存'); await load(true) } catch (e) { me_.err = errText(e) } finally { me_.busy = false }
}
const ST_HINT = { draft: '草稿不能用来录入设备。', active: '启用后可以录入这个型号的设备。', retired: '停产后不能再录入这个型号的新设备，已登记、已装上的不受影响。' }

// ---------- 新增用法 ----------
const vd = reactive({ open: false, busy: false, err: '', f: {} })
const openVariant = () => Object.assign(vd, { open: true, busy: false, err: '', f: { code: '', name: '', note: '' } })
async function saveVariant() {
  vd.busy = true; vd.err = ''
  try { const v = await api.createVariant(d.value.model.id, { code: vd.f.code.trim(), name: vd.f.name.trim() || vd.f.code.trim(), note: vd.f.note.trim() }); vd.open = false; toast.success(`已新增用法「${v.name}」`); vid.value = v.id; await load(true) }
  catch (e) { vd.err = errText(e) } finally { vd.busy = false }
}

// ---------- 新建草稿：复制已有版本 / 从空白开始（JSON 文本框编辑）/ 上传文件（预览后存） ----------
const BLANK = { polls: [{ fc: 3, start: 0, count: 2, interval_s: 5 }], points: [{ key: '', addr: 0, type: 'uint16', unit: '' }], alarms: [] }
const pd = reactive({ open: false, busy: false, err: '', from: 'copy', src: null, text: '', base: '', note: '', problems: [], up: null, upLoaded: false })
const pretty = (o) => JSON.stringify(o, null, 2)
function openDraft() {
  const src = prof.value?.id ?? versions.value[0]?.id ?? null
  Object.assign(pd, { open: true, busy: false, err: '', problems: [], from: src ? 'copy' : 'blank', src, note: '', up: null, upLoaded: false })
  fillDraft()
}
function fillDraft() { const s = versions.value.find((p) => p.id === pd.src); pd.text = pd.base = pretty(pd.from === 'copy' && s ? s.content : BLANK) }
const dirty = computed(() => pd.open && (pd.text !== pd.base || pd.upLoaded))
// 改过 JSON 再切起点 / 源版本、按 Esc：先确认；点框外不关，免得整段丢失
// 取消时把起点改回去，这次改回也会触发 watch：用 reverting 跳过，免得再问一遍（原来 JSON 改过时取消会连问两次）
let reverting = false
watch(() => [pd.from, pd.src], (n, o) => {
  if (reverting) { reverting = false; return }
  if (!pd.open) return
  if (dirty.value && !window.confirm(pd.upLoaded ? '切换会丢掉已上传的文件，继续？' : '切换会覆盖已改的 JSON，继续？')) { reverting = true; [pd.from, pd.src] = o; return }
  pd.up = null; pd.upLoaded = false; fillDraft()
})
function guardClose(e) { if (dirty.value && !window.confirm(pd.upLoaded ? '放弃已上传的文件？' : '放弃已改的 JSON？')) e.preventDefault() }
const draftContent = computed(() => (pd.from === 'upload' ? pd.up : parsed.value.o))
const parsed = computed(() => { try { const o = JSON.parse(pd.text); return o && typeof o === 'object' && !Array.isArray(o) ? { o } : { e: '要是一个 JSON 对象（{ … }）' } } catch (e) { return { e: e.message } } })
async function saveDraft() {
  pd.busy = true; pd.err = ''
  try { const p = await api.createProfile(d.value.model.id, { variant_id: vid.value, content: draftContent.value, note: pd.note.trim() }); pd.open = false; toast.success(`已新建草稿 v${p.version}`); await load(true); pid.value = p.id }
  catch (e) { pd.err = errText(e) } finally { pd.busy = false }
}

// ---------- 发布 / 停用 ----------
const act = reactive({ open: false, busy: false, kind: '', problems: [], err: '' })
const ask = (kind) => Object.assign(act, { open: true, busy: false, kind, problems: [], err: '' })
const ACT = { publish: ['发布', '已发布'], retire: ['停用', '已停用'], void: ['作废', '已作废'] }
async function doAct() {
  act.busy = true; act.err = ''; act.problems = []
  const p = prof.value
  try {
    if (act.kind === 'publish') await api.publishProfile(p.id); else await api.retireProfile(p.id)   // 作废草稿 = 停用草稿
    act.open = false; toast.success(`v${p.version} ${ACT[act.kind][1]}` + (act.kind === 'publish' && d.value.model.status === 'draft' ? '，型号已启用' : '')); await load(true)
  } catch (e) { if (e.status === 422) act.problems = splitProblems(e.message); else act.err = errText(e) } finally { act.busy = false }
}
const segBtn = (on) => ['h-8 max-md:h-10 rounded-md px-3 text-sm transition-colors', on ? 'bg-background font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground']
const label = 'text-sm font-medium'
const field = 'flex flex-col gap-1.5'
// 发布过点表（含已停用的版本）就锁类别 / 品牌 / 型号号。后端 ModelOut 不带 locked，从版本列表推（mock 带 locked 时也认）
const idLocked = computed(() => !!d.value && (d.value.model?.locked === true || (d.value.profiles || []).some((p) => p.published_at)))
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="model-detail">
    <button type="button" :class="['flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground', own && 'max-md:h-10']" @click="router.push(d?.model.mine ? '/models?vis=mine' : '/models')"><ArrowLeft class="size-4" />型号库</button>
    <p v-if="loadErr" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert">加载失败：{{ loadErr }}</p>
    <div v-else-if="!d" class="flex flex-col gap-3"><Skeleton class="h-14 w-96 max-w-full" /><Skeleton class="h-64 w-full" /></div>
    <template v-else>
      <!-- 型号头 -->
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight break-all"><TitleIcon />{{ d.model.model_no }}</h1>
            <span class="ac-badge" :data-ac="MODEL_TONE[d.model.status]" data-testid="model-status">{{ MODEL_STATUS[d.model.status] }}</span>
            <span v-if="d.ai_mark" class="ac-badge" data-ac="warning" data-testid="model-ai-mark">{{ d.ai_mark }}</span>
            <Badge v-if="!rw" variant="outline" class="gap-1 text-muted-foreground" data-testid="readonly-badge"><Eye class="size-3" />只读</Badge>
            <Badge v-if="d.model.visibility === 'private'" variant="outline" class="font-normal whitespace-normal" data-testid="model-owner">{{ d.model.mine ? '我的型号' : `${d.model.owner_name}的私有型号` }}</Badge>
          </div>
          <p class="mt-1 text-sm text-muted-foreground">{{ d.model.name }}<template v-if="d.model.name">，</template>{{ d.model.brand_name }}的{{ d.model.category_name }}</p>
        </div>
        <Button v-if="review && d.model.visibility === 'public'" variant="outline" class="max-md:h-10" data-testid="model-copy" @click="copying = true"><Copy />复制为我的型号</Button>
        <Button v-if="rw" variant="outline" :class="own && 'max-md:h-10'" data-testid="model-edit" @click="openEdit"><Pencil />编辑型号</Button>
      </div>
      <dl class="grid max-w-3xl grid-cols-[6rem_1fr] gap-x-4 gap-y-2 text-sm">
        <dt class="text-muted-foreground">核实方式</dt><dd>{{ VERIFY[d.model.verify] || d.model.verify }}</dd>
        <dt class="text-muted-foreground">3D 图元</dt><dd :class="d.model.twin_template ? 'font-mono' : 'text-muted-foreground'">{{ d.model.twin_template || '未关联' }}</dd>
        <template v-if="d.model.note"><dt class="text-muted-foreground">备注</dt><dd class="min-w-0 break-words">{{ d.model.note }}</dd></template>
      </dl>
      <template v-if="review">
        <SubmissionPanel :model="d.model" :published="d.profiles.some((p) => p.status === 'published')" @pending="(x) => (frozen = x)" @changed="load(true)" />
        <ModelCopyDialog v-if="d.model.visibility === 'public'" v-model:open="copying" :model="d.model" @copied="(m) => { toast.success('已复制，改好后发布点表就能用'); router.push(`/models/${m.id}`) }" />
      </template>

      <div v-if="spec" class="flex w-fit max-w-full gap-1 rounded-lg bg-muted p-1" role="tablist" aria-label="型号详情" data-testid="detail-tabs">
        <button type="button" role="tab" :aria-selected="view === 'profiles'" :class="segBtn(view === 'profiles')" data-testid="tab-profiles" @click="view = 'profiles'">点表</button>
        <button type="button" role="tab" :aria-selected="view === 'specs'" :class="segBtn(view === 'specs')" data-testid="tab-specs" @click="view = 'specs'">规格<span class="ml-1.5 text-xs text-muted-foreground tabular-nums">{{ d.specs.length }}</span></button>
      </div>
      <SpecsPanel v-if="view === 'specs'" :model="d.model" :specs="d.specs" :variants="d.variants" :rw="rw" @changed="load(true)" />

      <template v-else>
      <!-- 点表用法 -->
      <section class="flex flex-col gap-3" aria-labelledby="var-h">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h2 id="var-h" class="text-base font-semibold">点表用法</h2>
          <Button v-if="rw && !ownRetired" variant="outline" size="sm" :class="own && 'max-md:h-10'" data-testid="variant-new" @click="openVariant"><Plus />新增用法</Button>
        </div>
        <p v-if="!d.variants.length" class="rounded-lg border border-dashed px-4 py-8 text-center text-sm text-muted-foreground">{{ rw ? '还没有点表用法。同一个型号接法不同（比如采集模块接压力还是温度），就分成几种用法，各自出点表。' : '这个型号还没有已发布的点表。' }}</p>
        <div v-else class="flex flex-wrap gap-1 rounded-lg bg-muted p-1 w-fit max-w-full" role="tablist" data-testid="variants">
          <button v-for="v in d.variants" :key="v.id" type="button" role="tab" :aria-selected="v.id === vid" :class="segBtn(v.id === vid)" :data-testid="`variant-${v.code}`" @click="vid = v.id">
            {{ v.name }}<span class="ml-1.5 font-mono text-xs text-muted-foreground">{{ v.code }}</span>
          </button>
        </div>
      </section>

      <ProfileImports v-if="importOn(me)" :model="d.model" :variants="d.variants" :variant="variant" />

      <div v-if="variant" class="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[13rem_minmax(0,1fr)]">
        <!-- 版本 -->
        <nav class="flex min-w-0 flex-col gap-2" aria-label="点表版本">
          <div class="flex items-center justify-between"><span class="text-sm font-medium">版本</span>
            <Button v-if="rw && d.model.status !== 'retired'" variant="ghost" size="sm" :class="['h-7 px-2', own && 'max-md:h-10']" data-testid="draft-new" @click="openDraft"><FilePlus2 />新建草稿</Button></div>
          <p v-if="!versions.length" class="text-sm text-muted-foreground">还没有版本。</p>
          <ol class="flex gap-1.5 overflow-x-auto pb-1 lg:flex-col lg:overflow-visible lg:pb-0">
            <li v-for="p in versions" :key="p.id" class="shrink-0">
              <button type="button" class="flex w-full items-center gap-2 rounded-md border px-3 py-2 text-left text-sm transition-colors" :class="p.id === pid ? 'border-foreground/30 bg-accent' : 'border-transparent hover:bg-accent/60'" :aria-current="p.id === pid || undefined" :data-testid="`ver-${p.version}`" @click="pid = p.id">
                <span class="font-mono tabular-nums">v{{ p.version }}</span>
                <span class="ac-badge" :data-ac="PROFILE_TONE[p.status]">{{ profileStatus(p) }}</span>
                <span class="ml-auto hidden text-xs text-muted-foreground tabular-nums lg:inline">{{ when(p.published_at || p.created_at) }}</span>
              </button>
            </li>
          </ol>
        </nav>

        <!-- 选中的版本 -->
        <div v-if="prof" class="flex min-w-0 flex-col gap-5" data-testid="profile">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-2"><h3 class="font-mono text-lg font-semibold">v{{ prof.version }}</h3><span class="ac-badge" :data-ac="PROFILE_TONE[prof.status]">{{ profileStatus(prof) }}</span>
                <Badge variant="secondary" class="font-normal">{{ TRANSPORT[prof.transport] || prof.transport }}</Badge>
                <span v-if="prof.ai_mark" class="ac-badge" data-ac="warning" data-testid="profile-ai-mark">{{ prof.ai_mark }}</span></div>
              <p class="mt-1 text-sm text-muted-foreground">{{ prof.note || '没有说明' }}<template v-if="prof.published_at">。{{ when(prof.published_at) }} 发布</template></p>
            </div>
            <div v-if="rw" :class="['flex gap-2', own && 'max-md:[&_button]:h-10']">
              <Button v-if="prof.status === 'draft'" variant="outline" data-testid="void" @click="ask('void')"><Ban />作废草稿</Button>
              <Button v-if="prof.status === 'draft' && !ownRetired" :disabled="!!prof.errors?.length || !!shapeErrs.length" data-testid="publish" @click="ask('publish')">发布</Button>
              <Button v-else-if="prof.status === 'published'" variant="outline" data-testid="retire" @click="ask('retire')">停用</Button>
            </div>
          </div>

          <div v-if="prof.status === 'draft' && prof.errors?.length" class="rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm" role="alert" data-testid="draft-errors">
            <p class="flex items-center gap-1.5 font-medium text-destructive"><CircleAlert class="size-4" />这一版有 {{ prof.errors.length }} 处校验问题，不能发布</p>
            <ul class="mt-1.5 list-disc space-y-0.5 pl-5 font-mono text-xs text-foreground/80"><li v-for="e in prof.errors" :key="e">{{ e }}</li></ul>
            <p class="mt-2 text-xs text-muted-foreground">草稿保存后内容不能再改：点「新建草稿」复制这一版，改好后发布新的那一版。</p>
          </div>

          <div v-if="shapeErrs.length" class="rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm" role="alert" data-testid="content-shape-errors">
            <p class="flex items-center gap-1.5 font-medium text-destructive"><CircleAlert class="size-4" />内容格式有误，点表和告警没法显示</p>
            <ul class="mt-1.5 list-disc space-y-0.5 pl-5 font-mono text-xs text-foreground/80"><li v-for="e in shapeErrs" :key="e">{{ e }}</li></ul>
          </div>

          <!-- 点表 -->
          <section v-if="!shapeErrs.length" class="flex flex-col gap-2" aria-labelledby="pt-h">
            <div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
              <h4 id="pt-h" class="text-sm font-semibold">点表 <span class="font-normal text-muted-foreground tabular-nums">{{ (c.points || []).length }} 个测点</span></h4>
              <p class="text-xs text-muted-foreground"><template v-if="pollText.length">轮询 {{ pollText.join('；') }}</template><template v-if="byteOrder">。{{ byteOrder }}</template><template v-if="c.decoder">{{ pollText.length ? '。' : '' }}解码器 <span class="font-mono">{{ c.decoder }}</span></template></p>
            </div>
            <ul class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="points-cards">
              <li v-for="(p, i) in c.points || []" :key="i" class="flex flex-col gap-1 px-4 py-3 text-sm">
                <div class="flex items-baseline justify-between gap-3"><span class="font-mono text-xs">{{ p.key }}</span><span class="shrink-0 font-mono text-xs tabular-nums text-muted-foreground">{{ isLora ? p.field : `${hex(p.addr)} · ${p.type}` }}</span></div>
                <div class="text-xs" :class="keyLabel(p.key) ? 'text-muted-foreground' : 'text-destructive'">{{ keyLabel(p.key) || '不在标准测点字典里' }}</div>
                <div class="flex flex-wrap gap-x-3 text-xs tabular-nums"><span v-if="scaleText(p)">{{ scaleText(p) }}</span><span v-if="p.unit">{{ p.unit }}</span><span v-if="Array.isArray(p.range)" class="text-muted-foreground">量程 {{ p.range.join(' – ') }}</span></div>
                <div v-if="p.note" class="text-xs text-muted-foreground">{{ p.note }}</div>
              </li>
            </ul>
            <div class="hidden overflow-x-auto rounded-lg border md:block">
              <Table data-testid="points">
                <TableHeader><TableRow>
                  <TableHead class="min-w-40">测点</TableHead><TableHead>{{ isLora ? '字段' : '地址' }}</TableHead><TableHead v-if="!isLora">类型</TableHead><TableHead>换算</TableHead><TableHead>单位</TableHead><TableHead class="hidden md:table-cell">量程</TableHead><TableHead class="hidden lg:table-cell">备注</TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  <TableRow v-for="(p, i) in c.points || []" :key="i">
                    <TableCell class="whitespace-normal"><div class="font-mono text-xs">{{ p.key }}</div><div class="text-xs" :class="keyLabel(p.key) ? 'text-muted-foreground' : 'text-destructive'">{{ keyLabel(p.key) || '不在标准测点字典里' }}</div></TableCell>
                    <TableCell class="font-mono text-xs tabular-nums">{{ isLora ? p.field : hex(p.addr) }}</TableCell>
                    <TableCell v-if="!isLora" class="font-mono text-xs">{{ p.type }}</TableCell>
                    <TableCell class="whitespace-nowrap text-xs tabular-nums">{{ scaleText(p) || '—' }}</TableCell>
                    <TableCell class="text-xs">{{ p.unit || '—' }}</TableCell>
                    <TableCell class="hidden text-xs tabular-nums md:table-cell">{{ Array.isArray(p.range) ? p.range.join(' – ') : '—' }}</TableCell>
                    <TableCell class="hidden whitespace-normal text-xs text-muted-foreground lg:table-cell">{{ p.note || '' }}</TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </div>
          </section>

          <!-- 默认告警 -->
          <section v-if="!shapeErrs.length" class="flex flex-col gap-2" aria-labelledby="al-h" data-testid="alarms">
            <h4 id="al-h" class="text-sm font-semibold">默认告警 <span class="font-normal text-muted-foreground tabular-nums">{{ (c.alarms || []).length }} 条</span></h4>
            <p v-if="!(c.alarms || []).length" class="text-sm text-muted-foreground">这一版没有带默认告警。项目里可以另配规则。</p>
            <div v-else class="overflow-x-auto rounded-lg border">
              <Table>
                <TableHeader><TableRow><TableHead class="min-w-36">规则</TableHead><TableHead>触发</TableHead><TableHead>恢复</TableHead><TableHead>级别</TableHead><TableHead class="hidden md:table-cell">项目可调范围</TableHead></TableRow></TableHeader>
                <TableBody>
                  <TableRow v-for="a in c.alarms" :key="a.code">
                    <TableCell class="whitespace-normal"><div class="font-mono text-xs">{{ a.code }}</div><div class="text-xs text-muted-foreground">{{ keyLabel(a.key) || a.key }}</div></TableCell>
                    <TableCell class="whitespace-nowrap text-xs tabular-nums"><span class="font-mono">{{ a.key }} {{ a.op }} {{ a.threshold }}</span><div v-if="a.duration_s != null" class="text-muted-foreground" data-testid="al-duration">持续 {{ dur(a.duration_s) }}</div></TableCell>
                    <TableCell class="whitespace-nowrap text-xs tabular-nums" data-testid="al-clear"><span v-if="a.hysteresis != null" class="font-mono">滞回 {{ a.hysteresis }}</span><span v-else class="text-muted-foreground">—</span></TableCell>
                    <TableCell data-testid="al-level"><span v-if="a.level" class="ac-badge" :data-ac="SEV_TONE[a.level] || 'none'">{{ SEVERITY[a.level] || a.level }}</span><span v-else class="text-muted-foreground">—</span></TableCell>
                    <TableCell class="hidden text-xs tabular-nums md:table-cell">{{ Array.isArray(a.bounds) ? a.bounds.join(' – ') : '不可调' }}</TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </div>
          </section>
        </div>
      </div>
      </template>
    </template>

    <!-- 新增用法 -->
    <Dialog :open="vd.open" :modal="false" @update:open="(o) => !vd.busy && (vd.open = o)">
      <DialogContent :class="['sm:max-w-md', own && TOUCH]" data-testid="variant-dialog">
        <DialogHeader><DialogTitle>新增点表用法</DialogTitle><DialogDescription>同一个型号的不同接法各算一种用法，版本号按用法各自递增。</DialogDescription></DialogHeader>
        <div class="flex flex-col gap-4">
          <div :class="field"><label :class="label" for="vd-code">编码</label><Input id="vd-code" v-model="vd.f.code" maxlength="40" placeholder="小写字母开头，如 pressure_1m6" class="font-mono" /></div>
          <div :class="field"><label :class="label" for="vd-name">名称</label><Input id="vd-name" v-model="vd.f.name" maxlength="40" placeholder="如 压力 0–1.6 MPa" /></div>
        </div>
        <p v-if="vd.err" class="text-sm text-destructive" role="alert">{{ vd.err }}</p>
        <DialogFooter><Button variant="outline" @click="vd.open = false">取消</Button><Button :disabled="!vd.f.code.trim() || vd.busy" @click="saveVariant">{{ vd.busy ? '提交中…' : '新增' }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <!-- 新建草稿 -->
    <Dialog :open="pd.open" :modal="false" @update:open="(o) => !pd.busy && (pd.open = o)">
      <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-2xl', DIALOG_TOUCH]" data-testid="draft-dialog" @interact-outside="(e) => e.preventDefault()" @escape-key-down="guardClose">
        <DialogHeader><DialogTitle>新建草稿：{{ variant?.name }}</DialogTitle><DialogDescription>草稿保存后是 v{{ (versions[0]?.version || 0) + 1 }}，发布时后端校验测点 key、单位和地址重叠。</DialogDescription></DialogHeader>
        <div class="flex flex-col gap-3">
          <div class="flex flex-wrap items-center gap-3">
            <div class="inline-flex w-fit max-w-full flex-wrap rounded-lg bg-muted p-1" role="radiogroup" aria-label="起点">
              <button type="button" role="radio" :aria-checked="pd.from === 'copy'" :disabled="!versions.length" :class="[segBtn(pd.from === 'copy'), !versions.length && 'opacity-50']" data-testid="draft-from-copy" @click="pd.from = 'copy'"><Copy class="mr-1 inline size-3.5" />复制已有版本</button>
              <button type="button" role="radio" :aria-checked="pd.from === 'blank'" :class="segBtn(pd.from === 'blank')" data-testid="draft-from-blank" @click="pd.from = 'blank'">从空白开始</button>
              <button type="button" role="radio" :aria-checked="pd.from === 'upload'" :class="segBtn(pd.from === 'upload')" data-testid="draft-from-upload" @click="pd.from = 'upload'"><FileUp class="mr-1 inline size-3.5" />上传文件</button>
            </div>
            <select v-if="pd.from === 'copy'" v-model="pd.src" class="h-9 rounded-md border border-input bg-transparent px-2 text-sm max-md:h-10 max-md:text-base dark:bg-input/[0.13]" aria-label="复制哪个版本" data-testid="draft-src">
              <option v-for="p in versions" :key="p.id" :value="p.id">v{{ p.version }}（{{ profileStatus(p) }}）</option>
            </select>
          </div>
          <PointmapUpload v-if="pd.from === 'upload'" v-model:content="pd.up" v-model:loaded="pd.upLoaded" />
          <textarea v-else v-model="pd.text" spellcheck="false" rows="16" aria-label="点表 JSON" data-testid="draft-json"
            class="min-h-64 w-full rounded-md border border-input bg-transparent px-3 py-2 font-mono text-xs leading-relaxed shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/[0.13]" :aria-invalid="!!parsed.e || undefined" />
          <p v-if="parsed.e && pd.from !== 'upload'" class="flex items-center gap-1 text-xs text-destructive"><CircleAlert class="size-3.5 shrink-0" />JSON 格式不对：{{ parsed.e }}</p>
          <div :class="field"><label :class="label" for="pd-note">改了什么</label><Input id="pd-note" v-model="pd.note" class="max-md:h-10" maxlength="200" placeholder="如 电能改 60 s 一次" data-testid="draft-note" /></div>
        </div>
        <p v-if="pd.err" class="text-sm text-destructive" role="alert">{{ pd.err }}</p>
        <DialogFooter><Button variant="outline" class="max-md:h-10" @click="pd.open = false">取消</Button><Button class="max-md:h-10" :disabled="!draftContent || pd.busy" data-testid="draft-save" @click="saveDraft">{{ pd.busy ? '保存中…' : '保存草稿' }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <!-- 发布 / 停用确认 -->
    <Dialog :open="act.open" :modal="false" @update:open="(o) => !act.busy && (act.open = o)">
      <DialogContent :class="['sm:max-w-md', own && TOUCH]" data-testid="act-dialog">
        <DialogHeader>
          <DialogTitle>{{ ACT[act.kind]?.[0] }} v{{ prof?.version }}？</DialogTitle>
          <DialogDescription>{{ act.kind === 'publish' ? '发布后内容不能再改，新录入的设备可以选这一版。' + (d?.model.status === 'draft' ? '这个型号现在是草稿，发布后会一起启用，' + (own ? '可以用来录入设备。' : '服务商就能看到。') : '') : act.kind === 'void' ? '作废后这一版不能再发布，版本号不回收。要改内容请另建草稿。' : '停用后新设备不能再选这一版，已经在用的设备不受影响。' }}</DialogDescription>
        </DialogHeader>
        <div v-if="act.problems.length" class="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm" role="alert" data-testid="publish-problems">
          <p class="font-medium text-destructive">校验没通过，没有发布：</p>
          <ul class="mt-1 list-disc space-y-0.5 pl-5 font-mono text-xs"><li v-for="e in act.problems" :key="e">{{ e }}</li></ul>
        </div>
        <p v-if="act.err" class="text-sm text-destructive" role="alert">{{ act.err }}</p>
        <DialogFooter><Button variant="outline" @click="act.open = false">{{ act.problems.length ? '关闭' : '取消' }}</Button>
          <Button v-if="!act.problems.length" :variant="act.kind === 'publish' ? 'default' : 'destructive'" :disabled="act.busy" data-testid="act-confirm" @click="doAct">{{ act.busy ? '处理中…' : ACT[act.kind]?.[0] }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
    <Dialog :open="me_.open" :modal="false" @update:open="(o) => !me_.busy && (me_.open = o)">
      <DialogContent :class="['sm:max-w-lg', own && TOUCH]" data-testid="model-edit-dialog">
        <DialogHeader><DialogTitle>编辑型号</DialogTitle><DialogDescription>改名称、核实方式、状态、3D 图元和备注。</DialogDescription></DialogHeader>
        <p v-if="idLocked" class="flex items-start gap-1.5 rounded-md bg-muted px-3 py-2 text-xs text-muted-foreground" data-testid="edit-locked"><Lock class="mt-0.5 size-3 shrink-0" />已经发布过点表：类别、品牌、型号号不能再改（已登记的设备钉在它们上面）。</p>
        <div class="grid gap-4 sm:grid-cols-2">
          <div class="flex flex-col gap-1.5"><label class="text-sm font-medium" for="me-cat">类别</label><Combobox id="me-cat" v-model="me_.f.category_code" :options="editCats" :disabled="idLocked" search-placeholder="搜索类别…" /></div>
          <div class="flex flex-col gap-1.5"><label class="text-sm font-medium" for="me-brand">品牌</label><Combobox id="me-brand" v-model="me_.f.brand_id" :options="editBrands" :disabled="idLocked" search-placeholder="搜索品牌…" /></div>
          <div class="flex flex-col gap-1.5"><label class="text-sm font-medium" for="me-no">型号号</label><Input id="me-no" v-model="me_.f.model_no" maxlength="80" class="font-mono" :disabled="idLocked" /></div>
          <div class="flex flex-col gap-1.5"><label class="text-sm font-medium" for="me-name">名称</label><Input id="me-name" v-model="me_.f.name" maxlength="80" data-testid="me-name" /></div>
          <div class="flex flex-col gap-1.5 sm:col-span-2"><span class="text-sm font-medium">状态</span>
            <div class="inline-flex w-fit rounded-lg bg-muted p-1" role="radiogroup"><button v-for="(t, v) in MODEL_STATUS" :key="v" type="button" role="radio" :aria-checked="me_.f.status === v" :class="segBtn(me_.f.status === v)" :data-testid="`me-st-${v}`" @click="me_.f.status = v">{{ t }}</button></div>
            <p class="text-xs" :class="me_.f.status === 'retired' ? 'text-[var(--ui-warning)]' : 'text-muted-foreground'">{{ ST_HINT[me_.f.status] }}</p></div>
          <div class="flex flex-col gap-1.5 sm:col-span-2"><span class="text-sm font-medium">核实方式</span>
            <div class="inline-flex w-fit rounded-lg bg-muted p-1" role="radiogroup"><button v-for="(t, v) in VERIFY" :key="v" type="button" role="radio" :aria-checked="me_.f.verify === v" :class="segBtn(me_.f.verify === v)" @click="me_.f.verify = v">{{ t }}</button></div></div>
          <div class="flex flex-col gap-1.5 sm:col-span-2" data-testid="me-twin-field"><label class="text-sm font-medium" for="me-twin">3D 图元模板</label><Combobox id="me-twin" v-model="me_.f.twin_template" :options="editTwins" :group-in-trigger="false" placeholder="不关联" clear-text="不关联" search-placeholder="搜索模板名或中文名…" data-testid="me-twin" class="max-md:h-10 max-md:text-base" content-class="max-md:[&_input]:text-base max-md:[&_[role=option]]:min-h-10" />
            <p v-if="me_.twinsErr" class="flex items-center gap-1 text-xs text-destructive" role="alert" data-testid="me-twin-err">模板清单加载失败<Button type="button" variant="link" class="h-10 min-w-10 px-2 text-xs" data-testid="me-twin-retry" @click="loadTwins">重试</Button></p></div>
          <div class="flex flex-col gap-1.5"><label class="text-sm font-medium" for="me-note">备注</label><Input id="me-note" v-model="me_.f.note" maxlength="500" /></div>
        </div>
        <p v-if="me_.err" class="text-sm text-destructive" role="alert">{{ me_.err }}</p>
        <DialogFooter><Button variant="outline" @click="me_.open = false">取消</Button><Button :disabled="!me_.f.model_no?.trim() || me_.busy" data-testid="me-save" @click="saveEdit">{{ me_.busy ? '保存中…' : '保存' }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
</template>
