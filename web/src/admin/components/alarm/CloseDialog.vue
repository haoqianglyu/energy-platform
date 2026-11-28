<script setup>
// 关闭弹窗（方案 s18-design §1.5）：只对已恢复的告警打开。原因五选一（文字照计划 §5.3），「其他」必须填说明，否则提交按钮不可用；说明 ≤ 1000 字。
// 409 alarm_active（提交时刚好又触发）→ onActive（操作区关弹窗、出提示、重取详情）；409 alarm_closed（别人先关了）→ onGone。
// 结果用回调 prop 而不是 emit：请求挂着时弹窗 / 抽屉可能已关、本组件已卸载，emit 会被丢掉。
import { ref, computed, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { api, errText } from '../../api.js'
import { CLOSE_CHOICES, CLOSE_REASON, NOTE_MAX, noteLen, closeReady } from '../../alarms.js'

const props = defineProps({ open: Boolean, alarm: { type: Object, required: true }, onSaved: { type: Function, required: true }, onActive: { type: Function, required: true }, onGone: { type: Function, required: true } })
const emit = defineEmits(['update:open'])
const reason = ref(''), note = ref(''), busy = ref(false), err = ref('')
watch(() => props.open, (o) => { if (o) { reason.value = ''; note.value = ''; err.value = '' } })
const n = computed(() => noteLen(note.value))
const ready = computed(() => closeReady(reason.value, note.value))
async function save() {
  if (!ready.value) return
  busy.value = true; err.value = ''
  try {
    await api.closeAlarm(props.alarm.id, reason.value, note.value.trim() || undefined)
    props.onSaved(`已关闭（${CLOSE_REASON[reason.value]}）`)
  } catch (e) {
    if (e?.status === 409 && e.code === 'alarm_active') props.onActive()
    else if (e?.status === 409 && e.code === 'alarm_closed') props.onGone('这条告警已被关闭')
    else err.value = errText(e)
  } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="sm:max-w-md" data-testid="close-dialog">
      <DialogHeader>
        <DialogTitle>关闭告警</DialogTitle>
        <DialogDescription>{{ alarm.title }}。关闭后不再计入未处理；关闭后仍能加备注。</DialogDescription>
      </DialogHeader>
      <div class="flex flex-col gap-3 text-sm">
        <div class="flex flex-col gap-1.5" role="radiogroup" aria-label="关闭原因">
          <label v-for="k in CLOSE_CHOICES" :key="k" :data-testid="`close-reason-${k}`"
            :class="['flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 transition-colors has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50',
              reason === k ? 'border-primary bg-primary/5 warm:bg-accent font-medium text-foreground' : 'text-muted-foreground hover:bg-muted']">
            <input v-model="reason" type="radio" name="close-reason" :value="k" class="accent-primary" data-write />{{ CLOSE_REASON[k] }}
          </label>
        </div>
        <div class="flex flex-col gap-1.5">
          <label for="close-note" class="text-sm">说明<span v-if="reason === 'other'" class="text-destructive">（必填）</span><span v-else class="text-muted-foreground">（可不填）</span></label>
          <textarea id="close-note" v-model="note" rows="3" :placeholder="reason === 'other' ? '写明原因，例如：客户临时停产' : '例如：更换进气滤芯'" data-write data-testid="close-note"
            class="min-h-16 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/[0.13]" />
          <div class="text-right text-xs tabular-nums" :class="n > NOTE_MAX ? 'text-destructive' : 'text-muted-foreground'" data-testid="close-note-count">{{ n }} / {{ NOTE_MAX }}</div>
        </div>
      </div>
      <p v-if="err" class="text-sm text-destructive" role="alert" data-testid="close-error">{{ err }}</p>
      <DialogFooter>
        <Button variant="outline" data-testid="close-cancel" @click="emit('update:open', false)">取消</Button>
        <Button :disabled="!ready || busy" data-write data-testid="close-save" @click="save">{{ busy ? '提交中…' : '关闭告警' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
