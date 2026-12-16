<script setup>
// 停用确认（设计图 6）：原因必填；打开时取一次这条规则，说清会一起结束几条告警。还没取到、取不到也能停，话说得笼统一点。
// 结果用回调 prop 而不是 emit（同 CloseDialog）：请求挂着时页签可能已经切走，emit 会被丢掉。
import { ref, computed, watch } from 'vue'
import { TriangleAlert } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '../../api.js'
import { ruleErr } from '../../automation.js'
import { SHEET } from '../../twin.js'

const CLOSE_BIG = 'max-md:[&>[data-slot=dialog-close]]:top-1 max-md:[&>[data-slot=dialog-close]]:right-1 max-md:[&>[data-slot=dialog-close]]:grid max-md:[&>[data-slot=dialog-close]]:size-11 max-md:[&>[data-slot=dialog-close]]:place-items-center'   // 手机上右上角的叉放大到好点
const props = defineProps({ rule: { type: Object, default: null }, sid: { type: [Number, String], required: true }, onSaved: { type: Function, required: true }, onGone: { type: Function, required: true } })
const emit = defineEmits(['close'])
const shown = ref(null), reason = ref(''), open = ref(null), busy = ref(false), err = ref('')   // shown：关闭动画期间标题不变空；open：开着几条告警，null = 还不知道（在取，或没取到）
watch(() => props.rule, async (r) => {
  if (!r) return
  shown.value = r; reason.value = ''; err.value = ''; open.value = null
  let n = null
  try { n = (await api.rule(props.sid, r.id)).open_alarms } catch { /* 说笼统一点 */ }
  if (props.rule === r) open.value = n
})
const text = computed(() => reason.value.trim()), long = computed(() => [...text.value].length > 200)
async function save() {
  const r = props.rule
  if (!r || busy.value || !text.value || long.value) return
  busy.value = true; err.value = ''
  try { props.onSaved(r.name, (await api.disableRule(props.sid, r.id, text.value)).ended) } catch (e) {
    if (e?.code === 'state_changed') props.onGone('这条规则的状态刚被别人改过，已刷新')
    else if (e?.status === 404 && e.code !== 'feature_disabled') props.onGone(ruleErr(e, '停用'))
    else err.value = ruleErr(e, '停用')
  } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="!!rule" @update:open="(o) => o || emit('close')">
    <DialogContent :class="['sm:max-w-lg', SHEET, CLOSE_BIG]" data-testid="rule-disable-dialog">
      <DialogHeader><DialogTitle class="break-words">停用「{{ shown?.name }}」？</DialogTitle><DialogDescription>停用后不再判断这条规则，随时可以再启用。</DialogDescription></DialogHeader>
      <div v-if="open !== 0" class="flex gap-3 rounded-lg border border-warning/50 bg-warning/10 px-4 py-3 text-sm" data-testid="rule-disable-alarms">
        <TriangleAlert class="mt-0.5 size-4 shrink-0 text-warning-ink" />
        <div><div class="font-medium">{{ open ? `有 ${open} 条正在触发的告警会一起结束` : '如果有正在触发的告警，会一起结束' }}</div><p class="mt-0.5 text-muted-foreground">这些告警会记成已恢复，不会另外通知。</p></div>
      </div>
      <label class="flex flex-col gap-1.5 text-sm"><span>为什么停用<span class="text-destructive">（必填）</span></span>
        <Input v-model="reason" class="max-md:h-11" placeholder="例如：空压机大修两周" data-write data-testid="rule-disable-reason" @keydown.enter="save" /></label>
      <p v-if="long" class="text-sm text-destructive">最多 200 字</p>
      <p v-if="err" role="alert" class="text-sm text-destructive" data-testid="rule-disable-error">{{ err }}</p>
      <DialogFooter><Button variant="outline" class="max-md:h-11" @click="emit('close')">取消</Button>
        <Button class="max-md:h-11" :disabled="busy || !text || long" data-write data-testid="rule-disable-save" @click="save">{{ busy ? '提交中…' : '停用规则' }}</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
