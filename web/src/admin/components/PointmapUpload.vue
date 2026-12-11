<script setup>
// 新建草稿的第三种来源「上传文件」（规划 3.9，P1-20）：选 xlsx / csv / json → 前端解析成测点行 → 后端预演（逐行校验 + 自动轮询块）→ 预览。
// 问题行标红，可以就地改一行（改完重新预演），也可以改好文件重新选。全部行都放进点表、没有本地解析问题时，v-model 给出能保存的点表内容，否则是 null。
import { ref, reactive, computed, watch } from 'vue'
import { FileUp, Download, CircleAlert, CircleCheck, Pencil } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import TickBox from './TickBox.vue'
import FileDropZone from './FileDropZone.vue'
import { api, errText } from '../api.js'
import { KEYS } from '../pointKeys.js'
import { me } from '../me.js'
import { readPointFile, planBody, reparse, hex4, TEMPLATE_URL, TEMPLATE_EXT_URL, pointTypesExt, UPLOAD_TYPES } from '../pointmapUpload.js'

const content = defineModel('content', { default: null })
const loaded = defineModel('loaded', { type: Boolean, default: false })   // 已经选了文件（父组件切走 / 关窗前要确认）
const input = ref(null), file = ref(null), parsed = ref(null), plan = ref(null), busy = ref(''), err = ref(''), onlyBad = ref(false)
const ed = reactive({ row: null, f: {}, init: {} })
// P2-27b：后端开关 POINT_TYPES_EXT 开时认 uint32 / int32 和「位」列，模板换成带「位」列的那份；关时一切照旧
const ext = computed(() => pointTypesExt(me.value))
const tplHref = computed(() => `${import.meta.env.BASE_URL}${ext.value ? TEMPLATE_EXT_URL : TEMPLATE_URL}`)
const types = computed(() => UPLOAD_TYPES(ext.value))
const bitText = (r) => (r.bit != null ? ` 第 ${r.bit} 位` : '')
const isJson = computed(() => /\.json$/i.test(file.value?.name || ''))
const lineName = (n) => (isJson.value ? `第 ${n} 个测点` : `第 ${n} 行`)

// 拖进来的文件走同一个流程（FileDropZone 已查过只有一个、类型对）；不合格的提示放在文件那行下面的 err（面板顶上，预览表很长时也看得见）。
// 手机宽度（< 640）去掉虚线框和内边距：触屏没有文件拖放，预览表的宽度与改动前相同
const onDrop = (f) => pick({ target: { files: [f] } })
async function pick(e) {
  const f = e.target.files?.[0]; e.target.value = ''
  if (!f) return
  file.value = f; loaded.value = true; plan.value = null; err.value = ''; ed.row = null; dropped.value = []; busy.value = '正在读取文件…'
  try { parsed.value = await readPointFile(f, { ext: ext.value }) } catch (x) { parsed.value = null; err.value = `读不了这个文件（${errText(x)}）。请用 xlsx、UTF-8 编码的 csv，或 json。`; busy.value = ''; return }
  busy.value = ''
  await runPlan()
}
async function runPlan() {
  plan.value = null; err.value = ''
  if (!parsed.value || parsed.value.fileProblems.length) return
  busy.value = '正在逐行检查、生成轮询块…'
  try { plan.value = await api.profilePlan(planBody(parsed.value)) } catch (x) { err.value = `检查没做完（${errText(x)}）` } finally { busy.value = '' }
}
// 每行 = 本地解析问题 + 后端问题（按行号对上）
const rows = computed(() => {
  if (!parsed.value) return []
  const back = new Map((plan.value?.rows || []).map((r) => [r.row, r]))
  return parsed.value.rows.map((r) => { const b = back.get(r.row); const problems = [...r.problems, ...(b?.errors || [])]; return { r, problems, included: !r.problems.length && b?.included !== false && !!b } })
})
const bad = computed(() => rows.value.filter((x) => x.problems.length))
const blocked = computed(() => rows.value.filter((x) => !x.included))
const shown = computed(() => (onlyBad.value ? bad.value : rows.value))
watch([plan, parsed], () => {
  content.value = plan.value && !blocked.value.length && !parsed.value.fileProblems.length && !plan.value.gateway_errors?.length ? { ...(parsed.value.extra || {}), ...plan.value.content } : null
})
// JSON 文件里的 alarms / params 原样带上，不参与预演；只在这里先查一条最常见的：告警引用的测点不在点表里（发布校验会拦）
const extraKeys = computed(() => Object.keys(parsed.value?.extra || {}))
const alarmMiss = computed(() => {
  const al = parsed.value?.extra?.alarms
  if (!Array.isArray(al) || !plan.value) return []
  const ks = new Set(plan.value.content.points.map((p) => p.key))
  return al.filter((a) => !ks.has(a?.key)).map((a) => `告警 ${a?.code || '（没写 code）'} 引用的测点 ${a?.key ?? '（空）'} 不在点表里`)
})
const pollText = (p) => `FC${String(p.fc).padStart(2, '0')} ${hex4(p.start)} × ${p.count}，${p.interval_s ? `${p.interval_s} 秒` : '按网关周期（缺省 1 秒）'}`
// 显式丢弃没放进点表的行（产品决策 2026-12-10）：用户点了才丢，并列出丢了哪些；没点就照旧挡保存。重新选文件时清空
const dropped = ref([])
async function dropBlocked() {
  const gone = new Set(blocked.value.map((x) => x.r.row))
  dropped.value = [...dropped.value, ...blocked.value.map((x) => ({ row: x.r.row, label: x.r.name || x.r.note || x.r.key || '（没填名称）' }))]
  parsed.value.rows = parsed.value.rows.filter((r) => !gone.has(r.row))
  ed.row = null
  await runPlan()
}
const scaleText = (s) => (s != null && s !== 1 ? `× ${s}` : '')

// 编辑框的初值：功能码、类型用解析后的写法（下拉要认得），其余用文件里的原文（看不懂的地址也照原样给用户改）
const cellText = (v) => (v == null ? '' : String(v).trim())
function edit(r) {
  const c = r._cells || {}
  ed.row = r.row
  ed.f = { fc: r.fc == null ? (cellText(c.fc) || '') : String(r.fc).padStart(2, '0'), addr: cellText(c.addr), key: cellText(c.key), unit: cellText(c.unit), type: r.type, scale: cellText(c.scale), ...(ext.value ? { bit: cellText(c.bit) } : {}) }
  ed.init = { ...ed.f }
}
async function apply() {
  const i = parsed.value.rows.findIndex((x) => x.row === ed.row)
  const changed = Object.fromEntries(Object.entries(ed.f).filter(([k, v]) => v !== ed.init[k]))   // 只盖改过的项
  parsed.value.rows[i] = reparse(parsed.value.rows[i], changed, { ext: ext.value })
  ed.row = null
  await runPlan()
}
// 选了测点键就把字典单位填上（只在单位还空着或者跟着上一个键时）
watch(() => ed.f.key, (k, o) => { if (ed.row != null && KEYS[k] && (!ed.f.unit || ed.f.unit === KEYS[o]?.[0])) ed.f.unit = KEYS[k][0] })
const inputCls = 'h-10 text-base md:h-9 md:text-sm'
const selCls = 'h-10 rounded-md border border-input bg-transparent px-2 text-base md:h-9 md:text-sm dark:bg-input/[0.13]'
</script>

<template>
  <FileDropZone accept=".xlsx,.csv,.json" :disabled="!!busy" :hint="file ? '' : '也可以把文件拖到这个虚线框里。'" hide-error class="min-w-0 max-sm:border-0 max-sm:p-0" @file="onDrop" @reject="err = $event">
  <div class="flex min-w-0 flex-col gap-3" data-testid="upload-panel">
    <div class="flex flex-wrap items-center gap-2">
      <input ref="input" type="file" accept=".xlsx,.csv,.json" class="hidden" data-testid="upload-file" @change="pick" />
      <Button type="button" variant="outline" class="h-10" :disabled="!!busy" data-testid="upload-pick" @click="input.click()"><FileUp />{{ file ? '重新选择文件' : '选择文件' }}</Button>
      <Button as="a" variant="link" class="ml-auto h-10 px-1 !text-primary sm:order-last" :href="tplHref" download="点表标准模板.xlsx" data-testid="upload-template"><Download />下载标准模板</Button>
      <span v-if="file" class="min-w-0 basis-full truncate text-sm text-muted-foreground sm:flex-1 sm:basis-auto" data-testid="upload-filename">{{ file.name }}</span>
    </div>
    <p v-if="!file" class="text-xs text-muted-foreground">支持 Excel（.xlsx，读第一个工作表）、CSV（UTF-8）和点表 JSON。按标准模板填测点，轮询块不用填：平台按地址是否连续自动合并，每块不超过 125 个寄存器。<template v-if="ext">数据类型另认 uint32 / int32（各占 2 个寄存器，字序同字节序）；状态字按位取值时在「位」列填 0–15（只用于 uint16 / int16，不能带倍率）。</template></p>
    <p v-if="busy" class="text-sm text-muted-foreground">{{ busy }}</p>
    <ul v-if="parsed?.fileProblems.length" class="list-disc rounded-md border border-destructive/40 bg-destructive/10 py-2 pr-3 pl-7 text-sm text-destructive" role="alert" data-testid="upload-file-problems"><li v-for="p in parsed.fileProblems" :key="p">{{ p }}</li></ul>
    <p v-if="err" class="text-sm text-destructive" role="alert">{{ err }}</p>

    <template v-if="plan">
      <div class="flex items-start gap-2 text-sm" data-testid="upload-summary">
        <component :is="blocked.length ? CircleAlert : CircleCheck" class="mt-0.5 size-4 shrink-0" :class="blocked.length ? 'text-destructive' : 'text-[var(--ui-success)]'" />
        <p>共 <b class="tabular-nums">{{ rows.length }}</b> 个测点，<b class="tabular-nums">{{ plan.stats.points }}</b> 个放进点表，自动分成 <b class="tabular-nums">{{ plan.stats.polls }}</b> 个轮询块。
          <template v-if="blocked.length"><b class="tabular-nums text-destructive" data-testid="upload-blocked">{{ blocked.length }}</b> 个没放进去，改好这几行、改文件重新选择，或者不导入这几行，才能保存。</template>
          <template v-else-if="bad.length"><b class="tabular-nums">{{ bad.length }}</b> 个有问题，可以先存草稿，发布前要改好。</template></p>
      </div>
      <ul v-if="plan.gateway_errors?.length" class="list-disc rounded-md border border-destructive/40 bg-destructive/10 py-2 pr-3 pl-7 text-sm text-destructive" role="alert" data-testid="upload-gateway-errors"><li v-for="e in plan.gateway_errors" :key="e">{{ e }}</li></ul>
      <Button v-if="blocked.length" type="button" variant="outline" class="h-10 w-fit" :disabled="!!busy" data-testid="upload-drop" @click="dropBlocked">不导入这 {{ blocked.length }} 行（暂不支持 / 有错的）</Button>
      <div v-if="dropped.length" class="rounded-md bg-muted px-3 py-2 text-xs" data-testid="upload-dropped"><p class="font-medium">已不导入 {{ dropped.length }} 行（没存进草稿）：</p>
        <ul class="mt-1 flex flex-col gap-0.5"><li v-for="x in dropped" :key="x.row" :data-testid="`dropped-${x.row}`">{{ lineName(x.row) }} {{ x.label }}</li></ul></div>
      <div v-if="extraKeys.length" class="text-xs text-muted-foreground" data-testid="upload-extra-note">文件里的 {{ extraKeys.join(' / ') }} 原样带上，不参与这里的检查，告警 / 参数发布时再校验。
        <ul v-if="alarmMiss.length" class="mt-1 text-[var(--ui-warning)]" data-testid="upload-alarm-miss"><li v-for="m in alarmMiss" :key="m">发布前要改：{{ m }}</li></ul></div>
      <dl class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
        <dt class="text-muted-foreground">字节序</dt><dd class="font-mono">{{ plan.content.byte_order || '没填（按 ABCD）' }}</dd>
        <template v-if="plan.content.manual"><dt class="text-muted-foreground">手册出处</dt><dd class="break-words">{{ plan.content.manual }}</dd></template>
        <dt class="text-muted-foreground">轮询块</dt>
        <dd class="flex flex-wrap gap-1" data-testid="upload-polls"><span v-for="p in plan.polls" :key="`${p.fc}-${p.start}`" class="rounded bg-muted px-1.5 py-0.5 font-mono">{{ pollText(p) }}</span><span v-if="!plan.polls.length" class="text-muted-foreground">没有</span></dd>
        <dd v-if="plan.polls.length" class="col-start-2 text-muted-foreground" data-testid="upload-polls-note">按地址首尾相接合并，地址有空隙的分开读（读到设备没定义的寄存器会整块失败），所以块数可能比手写的多。</dd>
      </dl>
      <TickBox v-if="bad.length" class="w-fit text-sm" :checked="onlyBad" data-testid="upload-only-bad" @change="onlyBad = $event.target.checked">只看有问题的（{{ bad.length }}）</TickBox>
      <ul class="flex max-h-[45vh] flex-col divide-y overflow-y-auto rounded-lg border" data-testid="upload-rows">
        <li v-for="x in shown" :key="x.r.row" class="flex flex-col gap-1.5 px-3 py-2" :class="x.problems.length && (x.included ? 'bg-[var(--ui-warning)]/10' : 'bg-destructive/5')" :data-testid="`upload-row-${x.r.row}`" :data-bad="x.problems.length ? (x.included ? 'warn' : 'blocked') : undefined">
          <div class="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
            <span class="text-xs text-muted-foreground tabular-nums">{{ lineName(x.r.row) }}</span>
            <span class="font-mono text-xs">{{ x.r.fc == null ? 'FC03' : `FC${String(x.r.fc).padStart(2, '0')}` }} {{ hex4(x.r.addr) }}</span>
            <span class="font-mono font-medium break-all">{{ x.r.key || '（没填键）' }}</span>
            <span class="text-xs text-muted-foreground">{{ KEYS[x.r.key]?.[1] || x.r.note || '' }}</span>
            <span class="font-mono text-xs text-muted-foreground">{{ x.r.type }}{{ bitText(x.r) }} {{ x.r.unit }} {{ scaleText(x.r.scale) }}</span>
            <Button v-if="x.problems.length && ed.row !== x.r.row" type="button" variant="ghost" size="sm" class="ml-auto h-10 min-w-10 px-2" :data-testid="`upload-edit-${x.r.row}`" @click="edit(x.r)"><Pencil />改这一行</Button>
          </div>
          <ul v-if="x.problems.length" class="flex flex-col gap-0.5 text-xs" :class="x.included ? 'text-[var(--ui-warning)]' : 'text-destructive'"><li v-for="p in x.problems" :key="p">{{ x.included ? '发布前要改：' : '' }}{{ p }}</li></ul>
          <form v-if="ed.row === x.r.row" class="grid grid-cols-2 gap-2 sm:grid-cols-3" :data-testid="`upload-form-${x.r.row}`" @submit.prevent="apply">
            <label class="flex flex-col gap-1 text-xs">功能码<select v-model="ed.f.fc" :class="selCls" data-testid="ed-fc"><option value="">不填（03）</option><option value="03">03</option><option value="04">04</option><option v-if="!['', '03', '04'].includes(ed.f.fc)" :value="ed.f.fc">{{ ed.f.fc }}</option></select></label>
            <label class="flex flex-col gap-1 text-xs">地址<Input v-model="ed.f.addr" :class="inputCls" class="font-mono" placeholder="0x1001 或 4097" data-testid="ed-addr" /></label>
            <label class="flex flex-col gap-1 text-xs">平台测点键<Input v-model="ed.f.key" :class="inputCls" class="font-mono" list="upload-keys" data-testid="ed-key" /></label>
            <label class="flex flex-col gap-1 text-xs">单位<Input v-model="ed.f.unit" :class="inputCls" data-testid="ed-unit" /></label>
            <label class="flex flex-col gap-1 text-xs">数据类型<select v-model="ed.f.type" :class="selCls" data-testid="ed-type"><option v-for="t in types" :key="t" :value="t">{{ t }}</option><option v-if="!types.includes(ed.f.type)" :value="ed.f.type">{{ ed.f.type || '（空）' }}（暂不支持）</option></select></label>
            <label class="flex flex-col gap-1 text-xs">倍率<Input v-model="ed.f.scale" :class="inputCls" inputmode="decimal" placeholder="1" data-testid="ed-scale" /></label>
            <label v-if="ext" class="flex flex-col gap-1 text-xs">位（0–15，不按位取值就空着）<Input v-model="ed.f.bit" :class="inputCls" inputmode="numeric" placeholder="空" data-testid="ed-bit" /></label>
            <div class="col-span-2 flex justify-end gap-2 sm:col-span-3"><Button type="button" variant="outline" class="h-10" @click="ed.row = null">取消</Button><Button type="submit" class="h-10" :disabled="!!busy" data-testid="ed-apply">改好了，重新检查</Button></div>
          </form>
        </li>
      </ul>
      <datalist id="upload-keys"><option v-for="(v, k) in KEYS" :key="k" :value="k">{{ v[1] }}</option></datalist>
      <details v-if="plan.errors.length" class="text-xs text-muted-foreground" data-testid="upload-publish-errors"><summary class="flex min-h-10 cursor-pointer items-center">发布校验还有 {{ plan.errors.length }} 条问题</summary><ul class="list-disc pl-5 font-mono"><li v-for="e in plan.errors" :key="e">{{ e }}</li></ul></details>
    </template>
  </div>
  </FileDropZone>
</template>
