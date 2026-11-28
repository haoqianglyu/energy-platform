<script setup>
// 提前结束维护窗口（二期第 18 段 PR-K，方案 s18-design §1.6）：先问一句再提交 POST /api/admin/maintenance-windows/{id}/end。
// 维护窗口页的行上、告警详情的窗口栏共用；调用方只在 w.can_write 为真时给入口。409 window_ended（别人先结束了 / 刚好到期）→ onGone，由调用方重取。
// 结果用回调 prop 而不是 emit：请求挂着时弹窗 / 抽屉可能已关、本组件已卸载。
import { ref, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { api, errText } from '../../api.js'
import { END_ASK, scopeText } from '../../maintenance.js'

const props = defineProps({ open: Boolean, win: { type: Object, default: null }, onDone: { type: Function, required: true }, onGone: { type: Function, required: true } })
const emit = defineEmits(['update:open'])
const busy = ref(false), err = ref('')
watch(() => props.open, (o) => { if (o) err.value = '' })
async function end() {
  const w = props.win
  if (!w || busy.value) return
  busy.value = true; err.value = ''
  try { await api.endWindow(w.id); emit('update:open', false); props.onDone('维护窗口已结束') } catch (e) {
    if (e?.status === 409 && e.code === 'window_ended') { emit('update:open', false); props.onGone('这个窗口已经结束了') } else err.value = errText(e)
  } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="sm:max-w-md" data-testid="end-dialog">
      <DialogHeader>
        <DialogTitle>提前结束维护窗口</DialogTitle>
        <DialogDescription>{{ END_ASK }}</DialogDescription>
      </DialogHeader>
      <p v-if="win" class="text-sm text-muted-foreground">{{ win.station_name || win.station_code }} · {{ scopeText(win) }} · {{ win.reason }}</p>
      <p v-if="err" class="text-sm text-destructive" role="alert" data-testid="end-error">{{ err }}</p>
      <DialogFooter>
        <Button variant="outline" data-testid="end-cancel" @click="emit('update:open', false)">取消</Button>
        <Button variant="destructive" :disabled="busy" data-write data-testid="end-ok" @click="end">{{ busy ? '处理中…' : '提前结束' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
