<script setup>
// 点表 AI 导入：上传说明书（P2-30b）。选 / 拖一个文件 → 可写只看哪几页或哪个工作表 → 勾选「会发给大模型」→ 建任务，父组件跳到任务页。
// 上传中不让关窗，免得以为没传又传一遍（每次都花钱）；上传中离开了页面，任务照样在型号详情的导入记录里。
import { ref, computed, watch } from 'vue'
import { FileUp } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import FileDropZone from './FileDropZone.vue'
import TickBox from './TickBox.vue'
import { api } from '../api.js'
import { DIALOG_TOUCH } from '../devcfg.js'
import { IMPORT_ACCEPT, IMPORT_MAX_MB, fileProblem, importErrText, replyLost, scopeHint, sizeText } from '../profileImport.js'

const open = defineModel('open', { type: Boolean, default: false })
const props = defineProps({ modelId: { type: Number, required: true }, variant: { type: Object, default: null } })
const emit = defineEmits(['created', 'unsure'])
const input = ref(null), file = ref(null), scope = ref(''), agreed = ref(false), busy = ref(false), err = ref('')
watch(open, (o) => { if (o) { file.value = null; scope.value = ''; agreed.value = false; busy.value = false; err.value = '' } }, { immediate: true })
function take(f) {
  const bad = fileProblem(f)
  file.value = bad ? null : f; err.value = bad; scope.value = ''   // 范围跟着文件走，换文件就清掉
}
function pick(e) { const f = e.target.files?.[0]; e.target.value = ''; if (f) take(f) }
const sc = computed(() => scopeHint(file.value))
const ready = computed(() => !!file.value && agreed.value && !!props.variant && !busy.value)
async function submit() {
  if (!ready.value) return
  busy.value = true; err.value = ''
  try {
    const r = await api.uploadProfileImport({ model_id: props.modelId, variant_id: props.variant.id, filename: file.value.name, scope: scope.value.trim() }, file.value)
    open.value = false; emit('created', r)
  } catch (e) {
    // 没收到回复 ≠ 没传上去：直接重传可能再花一次钱，先让人看导入记录
    if (!replyLost(e)) err.value = importErrText(e); else { err.value = '没收到服务器回复，文件可能已经传上去了。先关掉窗口看看导入记录里有没有，没有再重传。'; emit('unsure') }
  } finally { busy.value = false }
}
const toggle = (o) => { if (!busy.value) open.value = o }
</script>

<template>
  <Dialog :open="open" :modal="false" @update:open="toggle">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-lg', DIALOG_TOUCH]" data-testid="import-dialog" @interact-outside="(e) => e.preventDefault()">
      <DialogHeader><DialogTitle>AI 导入点表：{{ variant?.name }}</DialogTitle>
        <DialogDescription>上传厂家的通讯说明书，AI 把寄存器表整理成点表。你逐格核对后存成草稿，不会直接发布。</DialogDescription></DialogHeader>
      <form class="flex min-w-0 flex-col gap-4" @submit.prevent="submit">
        <FileDropZone :accept="IMPORT_ACCEPT" :disabled="busy" hide-error class="min-w-0" @file="take" @reject="(m) => { file = null; err = m }">
          <input ref="input" type="file" :accept="IMPORT_ACCEPT" class="hidden" data-testid="import-file" @change="pick" />
          <div class="flex min-w-0 flex-wrap items-center gap-2">
            <Button type="button" variant="outline" class="h-10" :disabled="busy" data-testid="import-pick" @click="input.click()"><FileUp />{{ file ? '换一个文件' : '选择文件' }}</Button>
            <span v-if="file" class="min-w-0 text-sm [overflow-wrap:anywhere]" data-testid="import-filename">{{ file.name }}<span class="ml-2 text-muted-foreground tabular-nums">{{ sizeText(file.size) }}</span></span>
            <span v-else class="text-sm text-muted-foreground max-md:hidden">或者把文件拖到这里</span>
          </div>
          <p class="mt-2 text-xs text-muted-foreground">收 xlsx、csv、docx 和文字版 pdf，不超过 {{ IMPORT_MAX_MB }} MB。扫描件和图片读不出文字，暂时不能用。</p>
        </FileDropZone>
        <div v-if="sc" class="flex flex-col gap-1.5">
          <label class="text-sm font-medium" for="import-scope">{{ sc.label }}</label>
          <Input id="import-scope" v-model="scope" maxlength="200" class="h-10 md:h-9" :disabled="busy" :placeholder="sc.ph" data-testid="import-scope" />
          <p class="text-xs text-muted-foreground">说明书很长时填上，整理得更快，费用也更低。</p>
        </div>
        <TickBox class="items-start text-sm [&>span]:mt-0.5" :checked="agreed" :disabled="busy" data-testid="import-agree" @change="agreed = $event.target.checked"><span class="min-w-0">我知道文件内容会发给大模型服务（阿里云百炼）整理</span></TickBox>
        <p v-if="err" class="text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="import-error">{{ err }}</p>
        <DialogFooter>
          <Button type="button" variant="outline" class="max-md:h-10" :disabled="busy" @click="open = false">取消</Button>
          <Button type="submit" class="max-md:h-10" :disabled="!ready" data-testid="import-submit">{{ busy ? '正在上传…' : '上传并整理' }}</Button>
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>
</template>
