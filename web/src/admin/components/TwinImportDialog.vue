<script setup>
// 导入 JSON（界面设计 1.6 末行、1.7）：选文件 → 本地先解析（不是 JSON 也逐条列出）→ 后端只校验（check_only）→ 有错误逐条列出、不关弹窗、不白屏；
// 只有提醒时「仍然导入为草稿」。导入只进草稿，要发布才生效；已有草稿时说明会被替换。
import { ref, computed, watch } from 'vue'
import { FileJson } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { api } from '../api.js'
import { twinErr, parseImport, issueRow, SHEET } from '../twin.js'
import TwinIssues from './TwinIssues.vue'
import FileDropZone from './FileDropZone.vue'

const props = defineProps({ open: Boolean, project: Object, status: Object })
const emit = defineEmits(['update:open', 'imported', 'conflict'])
const file = ref(''), content = ref(null), issues = ref([]), checked = ref(false), busy = ref(false), error = ref(''), stale = ref(false)
const reset = () => { file.value = ''; content.value = null; issues.value = []; checked.value = false; error.value = '' }
// stale：保存时撞上别人改的草稿（409），页签已重新载入；这个弹窗里的文件是对着旧草稿校验的，锁住，关掉重开再导（同发布弹窗）
watch(() => props.open, (o) => { if (o) { reset(); stale.value = false } })
const rows = computed(() => issues.value.map((i) => issueRow(i)))
const errors = computed(() => issues.value.filter((i) => i.level === 'error').length)
const onDrop = (f) => pick({ target: { files: [f] } })   // 拖进来的文件走同一个流程
async function pick(ev) {
  const f = ev.target.files?.[0]; if (!f) return
  reset(); file.value = f.name; busy.value = true
  try {
    const r = parseImport(await f.text())
    if (r.issues.length) { issues.value = r.issues; checked.value = true; return }
    content.value = r.content
    const out = await api.twinImport(props.project.id, { draft_rev: props.status.draft_rev, content: r.content, check_only: true })
    issues.value = out.issues || []
  } catch (e) {
    issues.value = e.code === 'twin_invalid' ? e.items || [] : []
    if (e.code !== 'twin_invalid') error.value = twinErr(e)
  } finally { checked.value = true; busy.value = false; ev.target.value = '' }
}
async function save() {
  busy.value = true; error.value = ''
  try {
    await api.twinImport(props.project.id, { draft_rev: props.status.draft_rev, content: content.value })
    emit('update:open', false); emit('imported')
  } catch (e) {
    error.value = twinErr(e)
    if (e.code === 'twin_invalid') issues.value = e.items || []
    if (e.code === 'draft_conflict' || e.code === 'state_changed') { stale.value = true; emit('conflict') }
  } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent :class="['sm:max-w-xl', SHEET]" data-testid="twin-import-dialog">
      <DialogHeader>
        <DialogTitle>{{ status?.draft ? '用导入的文件替换草稿？' : '导入 JSON 为草稿' }}</DialogTitle>
        <DialogDescription>{{ status?.draft ? `现在的草稿（${status.draft.changes} 处改动）会被替换。` : '' }}导入后只是草稿，要点发布才生效。认得改动层、整份文档和旧格式。</DialogDescription>
      </DialogHeader>
      <div class="flex min-w-0 flex-col gap-3 text-sm">
        <FileDropZone accept=".json,application/json" :disabled="stale || busy" class="p-0" @file="onDrop">
        <label class="flex cursor-pointer items-center gap-3 rounded-lg px-4 py-3 hover:bg-muted/50">
          <FileJson class="size-5 text-muted-foreground" />
          <span class="min-w-0 flex-1 truncate">{{ file || '选择或拖入 .json 文件' }}</span>
          <span class="text-primary">{{ file ? '换一个' : '选择' }}</span>
          <input type="file" accept=".json,application/json" :disabled="stale" class="sr-only" data-testid="twin-import-file" @change="pick" />
        </label>
        </FileDropZone>
        <p v-if="busy && !checked" class="text-muted-foreground">正在检查…</p>
        <div v-if="checked && rows.length" class="overflow-hidden rounded-lg border" :class="errors ? 'border-destructive/40' : 'border-warning/50'" data-testid="twin-import-issues">
          <div class="px-4 py-2 font-medium" :class="errors ? 'bg-destructive/10 text-destructive' : 'bg-warning/10 text-warning-ink'">
            {{ errors ? `有 ${errors} 个错误，不能导入。改好文件再选一次：` : `${rows.length} 个提醒，可以导入后再改` }}</div>
          <TwinIssues :rows="rows" show-path class="max-h-64 overflow-y-auto" />
        </div>
        <p v-else-if="checked && content && !error" class="text-success-ink" data-testid="twin-import-pass">检查通过，没有问题。</p>
        <p v-if="error" class="text-destructive" role="alert" data-testid="twin-import-error">{{ error }}</p>
      </div>
      <DialogFooter class="gap-2 max-sm:flex-col-reverse">
        <Button variant="outline" @click="emit('update:open', false)">取消</Button>
        <Button :disabled="busy || stale || !content || !checked || !!errors || !!error" data-testid="twin-import-ok" @click="save">
          {{ rows.length && !errors ? '仍然导入为草稿' : status?.draft ? '替换草稿' : '导入为草稿' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
