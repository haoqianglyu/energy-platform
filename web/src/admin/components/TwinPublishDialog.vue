<script setup>
// 发布草稿（界面设计 1.7、视觉稿 04 / 04b）：打开时重新取草稿的问题清单；有错误 = 「还不能发布」、发布按钮置灰；提醒可以带着发。
// locate：从编辑器里打开时（编辑器设计 §3.6），点一条有设备的问题关掉弹窗、回图上定位。
// 备注选填（D4），不填由后端用自动生成的改动摘要。409 draft_conflict（别人刚改过草稿）/ 422 twin_invalid（服务端重新校验出错误）在弹窗里说清楚，不关弹窗。
import { ref, computed, watch } from 'vue'
import { Upload, TriangleAlert, CircleX, Box } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { api } from '../api.js'
import { twinErr, issueRow, SHEET } from '../twin.js'
import TwinIssues from './TwinIssues.vue'

const props = defineProps({ open: Boolean, project: Object, status: Object, nextSeq: Number, locate: Boolean, view3d: Boolean, place: String })   // view3d：编辑器里给「先看 3D」（关掉弹窗切到 3D 预览）
const emit = defineEmits(['update:open', 'published', 'conflict', 'locate', 'view3d', 'bind', 'fix'])
// stale：发布时遇到 409（别人改了 / 已经发布了），页签已重新载入，但这里的问题清单还是旧草稿的——发布按钮锁住，要关掉重开才能再发
const issues = ref(null), note = ref(''), busy = ref(false), error = ref(''), devices = ref([]), stale = ref(false)
watch(() => props.open, async (o) => {
  if (!o) return
  issues.value = null; note.value = held ?? ''; held = null; error.value = ''; stale.value = false
  try { const r = await api.twinPreview(props.project.id, { source: 'draft' }); devices.value = r.layout?.devices || []; issues.value = r.issues } catch (e) { error.value = twinErr(e); issues.value = [] }
})
// 「看 3D 效果」（编辑器里，Fable 12-12）：关掉弹窗去看 3D，已经写的备注留着，从 3D 提示条「继续发布」回来时填回去
let held = null
function look3d() { held = note.value; emit('view3d') }
const rows = computed(() => (issues.value || []).filter((i) => i.level !== 'info').map((i) => issueRow(i, devices.value)))
const errors = computed(() => rows.value.filter((i) => i.level === 'error').length)
const cur = computed(() => props.status?.published?.seq)
async function go() {
  busy.value = true; error.value = ''
  try {
    const v = await api.twinPublish(props.project.id, { draft_rev: props.status.draft_rev, note: note.value.trim() })
    emit('update:open', false); emit('published', v)
  } catch (e) {
    error.value = twinErr(e)
    if (e.code === 'twin_invalid') issues.value = e.items || []
    if (e.code === 'draft_conflict' || e.code === 'state_changed') { stale.value = true; emit('conflict') }
  } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent :class="['sm:max-w-xl', SHEET]" data-testid="twin-publish-dialog">
      <DialogHeader>
        <DialogTitle>{{ errors ? `还不能发布：有 ${errors} 个错误` : `把草稿发布为第 ${nextSeq} 版？` }}</DialogTitle>
        <DialogDescription>{{ errors ? '错误会让图画不出来，要先解决。提醒可以带着发布。'
          : `发布后，看板和大屏马上显示这一版。${cur ? `不满意随时可以回滚到第 ${cur} 版。` : '之后可以随时撤回。'}` }}</DialogDescription>
      </DialogHeader>
      <div class="flex min-w-0 flex-col gap-4 text-sm">
        <div v-if="status?.draft" class="rounded-lg bg-muted/60 px-4 py-3" data-testid="twin-publish-summary">
          <div class="text-xs text-muted-foreground">相对{{ cur ? `第 ${cur} 版` : '现在客户看到的' }}改了 {{ status.draft.changes }} 处</div>
          <div class="mt-0.5 flex flex-wrap items-baseline gap-x-3 font-medium">{{ status.draft.summary }}
            <button v-if="view3d" type="button" class="ml-auto inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline [&_svg]:size-3.5" data-testid="twin-publish-3d" @click="look3d"><Box />看 3D 效果</button></div>
        </div>
        <div v-if="issues === null" class="h-16 animate-pulse rounded-lg bg-muted" />
        <div v-else-if="rows.length" class="overflow-hidden rounded-lg border" :class="errors ? 'border-destructive/40' : 'border-warning/50'">
          <div class="flex items-center gap-2 px-4 py-2 font-medium" :class="errors ? 'bg-destructive/10 text-destructive' : 'bg-warning/10 text-warning-ink'">
            <component :is="errors ? CircleX : TriangleAlert" class="size-4" />{{ errors ? `${errors} 个错误 · 要先解决` : `${rows.length} 个提醒 · 可以带着发布` }}
          </div>
          <TwinIssues :rows="rows" :locate="locate" :bind="locate" :place="locate ? undefined : place" @bind="(id, k) => emit('bind', id, k)" @fix="(id, k) => emit('fix', id, k)" class="max-h-56 overflow-y-auto" @locate="(id) => emit('locate', id)" />
        </div>
        <label v-if="!errors" class="flex flex-col gap-1.5">
          <span><span class="font-medium">备注</span><span class="text-muted-foreground">（选填，写给以后翻版本记录的人；不填就用上面的改动摘要）</span></span>
          <span class="relative"><input v-model="note" maxlength="200" :placeholder="status?.draft?.summary" data-testid="twin-publish-note"
            class="h-10 w-full rounded-md border border-input bg-transparent pl-3 pr-16 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/40 max-md:text-base" />
            <span class="absolute right-3 top-1/2 -translate-y-1/2 font-mono text-xs text-muted-foreground">{{ note.length }} / 200</span></span>
        </label>
        <p v-if="error" class="text-destructive" role="alert" data-testid="twin-publish-error">{{ error }}</p>
      </div>
      <DialogFooter class="gap-2 sm:items-center sm:justify-between">
        <span class="text-xs text-muted-foreground max-sm:hidden">会记一条操作日志</span>
        <div class="flex gap-2 max-sm:w-full max-sm:flex-col-reverse max-sm:[&>*]:h-11 max-sm:[&>*]:w-full">
          <Button variant="outline" @click="emit('update:open', false)">取消</Button>
          <Button :disabled="busy || stale || issues === null || !!errors" data-testid="twin-publish-ok" @click="go"><Upload />{{ busy ? '发布中…' : `发布第 ${nextSeq} 版` }}</Button>
        </div>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
