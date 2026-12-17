<script setup>
// 「型号参数有更新」：型号规格的额定参数在这台设备上次写入之后改过。列出同步会改哪几项，人确认了才写到设备上（开关 MODEL_SPEC）。
import { ref, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { api, errText } from '../api.js'
import { devText, DIALOG_TOUCH } from '../devcfg.js'
import { ratedName, ratedVal } from '../models.js'

const props = defineProps({ device: { type: Object, default: null }, editable: { type: Boolean, default: false } })
const emit = defineEmits(['close', 'done', 'stale'])
const cur = ref(null), schema = ref([]), busy = ref(false), err = ref(''), gone = ref(false)
let seq = 0
watch(() => props.device, async (d) => {
  const my = ++seq
  if (!d) return
  cur.value = d; schema.value = []; err.value = ''; busy.value = false; gone.value = false
  try {   // 只为了显示中文名和单位，拿不到就显示键名
    const [m, cats] = await Promise.all([api.model(d.model_id), api.modelCategories()])
    if (my === seq) schema.value = cats.find((c) => c.code === m.model.category_code)?.spec_schema || []
  } catch { /* 显示键名 */ }
}, { immediate: true })
async function submit() {
  if (busy.value || gone.value) return
  const d = props.device, my = seq
  busy.value = true; err.value = ''
  try { await api.syncDeviceSpec(d.id, d.spec_update.rated); emit('done', d) } catch (e) {
    if (e?.code === 'state_changed') emit('stale')
    if (my === seq) { err.value = errText(e); gone.value = e?.code === 'state_changed' }
  } finally { if (my === seq) busy.value = false }
}
const val = (c, k) => ratedVal(c[k], c[k] == null ? '' : ratedName(c.key, schema.value).unit)
</script>

<template>
  <Dialog :open="!!device" :modal="false" @update:open="(o) => !o && !busy && emit('close')">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-lg', DIALOG_TOUCH]" data-testid="sync-dialog">
      <DialogHeader>
        <DialogTitle class="pr-8 [overflow-wrap:anywhere]">型号参数有更新：{{ devText(cur) }}</DialogTitle>
        <DialogDescription>型号 {{ cur?.spec_name }} 的参数改过，这台设备还在用原来的。核对后再同步。</DialogDescription>
      </DialogHeader>
      <table class="w-full table-fixed text-sm" data-testid="sync-changes">
        <thead><tr class="border-b text-left text-xs text-muted-foreground"><th class="py-1.5 font-normal">参数</th><th class="py-1.5 font-normal">设备现在</th><th class="py-1.5 font-normal">同步后</th></tr></thead>
        <tbody><tr v-for="c in cur?.spec_update?.changes || []" :key="c.key" class="border-b last:border-0 align-top [overflow-wrap:anywhere]">
          <td class="py-1.5 pr-2">{{ ratedName(c.key, schema).name }}</td><td class="py-1.5 pr-2 tabular-nums">{{ val(c, 'old') }}</td><td class="py-1.5 font-medium tabular-nums">{{ val(c, 'new') }}</td></tr></tbody>
      </table>
      <p class="text-xs text-muted-foreground">同步后马上生效，之后的诊断按新值算，历史结果不重算；接线方式、变比等现场设置不变。不用提交版本。</p>
      <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive [overflow-wrap:anywhere]" data-testid="sync-error">{{ err }}</p>
      <DialogFooter>
        <Button variant="outline" class="max-md:h-10" :disabled="busy" @click="emit('close')">{{ gone || !editable ? '关闭' : '先不同步' }}</Button>
        <Button v-if="editable" class="max-md:h-10" :disabled="busy || gone" data-testid="sync-ok" @click="submit">{{ busy ? '处理中…' : '同步到这台设备' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
