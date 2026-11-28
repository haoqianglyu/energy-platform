<script setup>
// 写备注（方案 s18-design §1.5）：始终可加（已关闭的也能加），1–1000 字，带字数。AlarmBody 只在 can_write 为真时渲染。成功调 onDone(提示)（回调 prop：请求回来时本组件可能已卸载）。
import { ref, computed } from 'vue'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { api, errText } from '../../api.js'
import { NOTE_MAX, noteLen, noteOk } from '../../alarms.js'

const props = defineProps({ alarmId: { type: String, required: true }, onDone: { type: Function, required: true } })
const text = ref(''), busy = ref(false)
const n = computed(() => noteLen(text.value))
async function save() {
  if (!noteOk(text.value) || busy.value) return
  busy.value = true
  try { await api.noteAlarm(props.alarmId, text.value.trim()); text.value = ''; props.onDone('已添加备注') } catch (e) { toast.error(`备注没有保存：${errText(e)}`) } finally { busy.value = false }
}
</script>

<template>
  <form class="flex flex-col gap-1.5" data-testid="alarm-note" @submit.prevent="save">
    <label for="alarm-note-text" class="sr-only">写备注</label>
    <textarea id="alarm-note-text" v-model="text" rows="2" placeholder="写一条备注（写了不能改、不能删）" data-write data-testid="note-text"
      class="min-h-14 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/[0.13]" />
    <div class="flex items-center justify-end gap-3">
      <span class="text-xs tabular-nums" :class="n > NOTE_MAX ? 'text-destructive' : 'text-muted-foreground'" data-testid="note-count">{{ n }} / {{ NOTE_MAX }}</span>
      <Button type="submit" size="sm" variant="outline" :disabled="!noteOk(text) || busy" data-write data-testid="note-save">{{ busy ? '保存中…' : '添加备注' }}</Button>
    </div>
  </form>
</template>
