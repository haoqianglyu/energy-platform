<script setup>
// 批量导入向导（二期第 4 段）：选文件（xlsx / csv，前端解析，不上传文件）→ 预检（dry_run）出逐行报告 → 全对才能导入。
// 有一行错就整批不写（后端同样保证）；改好文件重新选即可。xlsx 解析用 read-excel-file，点「选择文件」后才按需加载。暂定，按 Fable。
import { ref, computed, watch } from 'vue'
import { FileSpreadsheet, Download, CircleCheck, CircleAlert } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { api, errText } from '../api.js'
import { parseCsv, tableToRows, fileLineMsg, TEMPLATE_CSV, FIELD_NAME, MAX_IMPORT } from '../assets.js'

const open = defineModel('open', { type: Boolean })
const props = defineProps({ cats: { type: Array, default: () => [] } })
const emit = defineEmits(['done'])
const file = ref(null), parsed = ref(null), report = ref(null), busy = ref(''), err = ref(''), input = ref(null)
watch(open, (v) => { if (v) { file.value = parsed.value = report.value = null; err.value = busy.value = '' } })
const step = computed(() => (report.value && !report.value.errors.length ? 3 : report.value || parsed.value?.problems.length ? 2 : 1))
async function readTable(f) {
  if (/\.csv$/i.test(f.name)) return parseCsv(await f.text())
  // v9 起默认导出返回全部工作表 [{ sheet, data }]；readSheet 只读第一个表，返回二维数组
  const { readSheet } = await import('read-excel-file/browser')
  return readSheet(f)
}
async function pick(e) {
  const f = e.target.files?.[0]; e.target.value = ''
  if (!f) return
  file.value = f; report.value = null; err.value = ''; busy.value = '正在读取文件…'
  try { parsed.value = tableToRows(await readTable(f), props.cats) }
  catch (x) { err.value = `读不了这个文件（${errText(x)}）。请用 xlsx 或 UTF-8 编码的 csv。`; parsed.value = null; busy.value = ''; return }
  // 文件读出来了，接口出错（断网、无权限、字段超长 422）就照实说，不再说成文件格式不对
  try { if (!parsed.value.problems.length) { busy.value = '正在逐行检查…'; report.value = await api.importAssets({ dry_run: true, filename: f.name, rows: parsed.value.rows }) } }
  catch (x) { err.value = `检查没做完（${errText(x)}）`; } finally { busy.value = '' }
}
async function go() {
  busy.value = '正在导入…'; err.value = ''
  try { const r = await api.importAssets({ dry_run: false, filename: file.value.name, rows: parsed.value.rows }); toast.success(`已导入 ${r.created} 台（批次 #${r.batch_id}）`); open.value = false; emit('done', r.batch_id) }
  catch (x) { err.value = errText(x) } finally { busy.value = '' }
}
const line = (r) => parsed.value?.lines[r - 1] ?? r + 1
const raw = (e) => parsed.value?.rows[e.row - 1]?.[e.field] ?? ''
function template() { const u = URL.createObjectURL(new Blob([TEMPLATE_CSV], { type: 'text/csv;charset=utf-8' })); Object.assign(document.createElement('a'), { href: u, download: '设备导入模板.csv' }).click(); setTimeout(() => URL.revokeObjectURL(u), 1000) }
const STEPS = ['选择文件', '检查结果', '导入']
const XLSX_TEMPLATE = `${import.meta.env.BASE_URL}templates/asset-import-template.xlsx`
</script>

<template>
  <Dialog :open="open" :modal="false" @update:open="(o) => !busy && (open = o)">
    <DialogContent class="sm:max-w-2xl" data-testid="import-dialog">
      <DialogHeader><DialogTitle>批量导入设备</DialogTitle>
        <DialogDescription>每行一台，表头要有 类别 / 品牌 / 型号 / SN，可选 出厂日期 / 质保到期 / MAC / DevEUI / 备注。一次最多 {{ MAX_IMPORT }} 行，有任何一行不对就整批不写。</DialogDescription></DialogHeader>
      <ol class="flex items-center gap-2 text-xs" aria-label="导入步骤">
        <li v-for="(s, i) in STEPS" :key="s" class="flex items-center gap-2" :class="i + 1 <= step ? 'text-foreground' : 'text-muted-foreground'" :aria-current="i + 1 === step ? 'step' : undefined">
          <span class="flex size-5 items-center justify-center rounded-full border text-[11px] tabular-nums" :class="i + 1 === step && 'border-foreground bg-foreground text-background'">{{ i + 1 }}</span>{{ s }}<span v-if="i < 2" class="h-px w-6 bg-border" />
        </li>
      </ol>
      <div class="flex flex-wrap items-center gap-2">
        <input ref="input" type="file" accept=".xlsx,.csv" class="hidden" data-testid="import-file" @change="pick" />
        <Button variant="outline" :disabled="!!busy" @click="input.click()"><FileSpreadsheet />{{ file ? '重新选择文件' : '选择文件' }}</Button>
        <span v-if="file" class="min-w-0 truncate text-sm text-muted-foreground" data-testid="import-filename">{{ file.name }}</span>
        <span class="ml-auto flex items-center gap-1 text-sm text-muted-foreground"><Download class="size-4" />下载模板
          <Button as="a" variant="link" size="sm" class="h-auto px-1 !text-primary" :href="XLSX_TEMPLATE" download="设备导入模板.xlsx" data-testid="tpl-xlsx">Excel</Button>
          <Button variant="link" size="sm" class="h-auto px-1 text-primary" data-testid="tpl-csv" @click="template">CSV</Button></span>
      </div>
      <p v-if="busy" class="text-sm text-muted-foreground">{{ busy }}</p>
      <ul v-if="parsed?.problems.length" class="list-disc rounded-md border border-destructive/40 bg-destructive/10 py-2 pr-3 pl-7 text-sm text-destructive" role="alert" data-testid="import-problems"><li v-for="p in parsed.problems" :key="p">{{ p }}</li></ul>
      <div v-if="report" class="flex flex-col gap-3" data-testid="import-report">
        <div class="flex items-center gap-2 text-sm">
          <component :is="report.errors.length ? CircleAlert : CircleCheck" class="size-4" :class="report.errors.length ? 'text-destructive' : 'text-[var(--ui-success)]'" />
          共 <b class="tabular-nums">{{ report.total }}</b> 行，<b class="tabular-nums">{{ report.valid }}</b> 行可以导入<template v-if="report.errors.length">，<b class="tabular-nums text-destructive" data-testid="import-bad">{{ report.total - report.valid }}</b> 行有问题。改好文件后重新选择</template>。
        </div>
        <div v-if="report.errors.length" class="max-h-64 overflow-auto rounded-lg border">
          <table class="w-full text-sm" data-testid="import-errors">
            <thead class="sticky top-0 bg-muted text-left text-xs text-muted-foreground"><tr><th class="px-3 py-2 font-medium whitespace-nowrap">文件行</th><th class="px-3 py-2 font-medium">列</th><th class="hidden px-3 py-2 font-medium sm:table-cell">填的是</th><th class="px-3 py-2 font-medium">问题</th></tr></thead>
            <tbody class="divide-y"><tr v-for="(e, i) in report.errors" :key="i"><td class="px-3 py-2 whitespace-nowrap tabular-nums">{{ line(e.row) }}</td><td class="px-3 py-2 whitespace-nowrap">{{ FIELD_NAME[e.field] || e.field }}</td><td class="hidden max-w-40 truncate px-3 py-2 font-mono text-xs sm:table-cell">{{ raw(e) || '（空）' }}</td><td class="px-3 py-2">{{ fileLineMsg(e.message, parsed?.lines) }}</td></tr></tbody>
          </table>
        </div>
      </div>
      <p v-if="err" class="text-sm text-destructive" role="alert">{{ err }}</p>
      <DialogFooter><Button variant="outline" :disabled="!!busy" @click="open = false">取消</Button>
        <Button :disabled="step !== 3 || !!busy" data-testid="import-go" @click="go">{{ report && !report.errors.length ? `导入 ${report.valid} 台` : '导入' }}</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
