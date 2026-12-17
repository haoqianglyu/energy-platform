<script setup>
// 更换硬件（开关 MODEL_SPEC）：POST /api/admin/config-devices/{id}/replace。位号、曲线不变，只换台账上的那台硬件。
// 选型号（同类别）→ 规格 → 用新硬件（自动建台账）或本项目服务商名下闲置的同型号硬件。规格变了设备额定值跟着换，诊断按新值算。
import { ref, computed, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import SpecPick from './SpecPick.vue'
import { api, errText } from '../api.js'
import { devText, DIALOG_TOUCH } from '../devcfg.js'
import { ratedRows } from '../models.js'

const props = defineProps({ device: { type: Object, default: null }, project: { type: Object, required: true } })
const emit = defineEmits(['close', 'done', 'stale'])
const cur = ref(null), models = ref([]), schema = ref([]), model = ref(''), spec = ref(''), assets = ref([]), hw = ref('new'), oldTo = ref('repair'), reason = ref('')
const ownership = ref('platform'), busy = ref(false), err = ref(''), loading = ref(false)
let seq = 0
watch(() => props.device, async (d) => {
  const my = ++seq
  if (!d) return
  cur.value = d; models.value = []; schema.value = []; model.value = ''; spec.value = ''; assets.value = []; hw.value = 'new'; oldTo.value = 'repair'; reason.value = ''; err.value = ''; busy.value = false
  ownership.value = props.project.agent?.is_direct === true ? 'customer' : 'platform'   // 同添加设备
  if (!d.model_id) { err.value = '这台设备没有型号，不能在这里更换，请移出后重新添加。'; return }
  loading.value = true
  try {
    const m = (await api.model(d.model_id)).model
    const [r, cats] = await Promise.all([api.models({ category: m.category_code, status: 'active', page_size: 100 }), api.modelCategories().catch(() => [])])
    if (my !== seq) return
    models.value = r.items; schema.value = cats.find((c) => c.code === m.category_code)?.spec_schema || []
    if (r.items.some((x) => x.id === d.model_id)) model.value = String(d.model_id)
  } catch (e) { if (my === seq) err.value = errText(e) } finally { if (my === seq) loading.value = false }
}, { immediate: true })
watch(model, async (v) => {
  const my = seq; assets.value = []; hw.value = 'new'
  if (!v) return
  const r = await api.assets({ model_id: +v, status: 'allocated', agent_id: props.project.agent?.id, page_size: 50 }).catch(() => ({ items: [] }))
  if (my === seq && v === model.value) assets.value = r.items
})
const missing = computed(() => [...(model.value ? (spec.value ? [] : ['规格']) : ['新硬件的型号']), ...(oldTo.value === 'scrapped' && !reason.value.trim() ? ['报废原因'] : [])])
const ready = computed(() => !!props.device && !missing.value.length && !busy.value && !loading.value)
async function submit() {
  if (!ready.value) return
  const d = props.device, my = seq
  busy.value = true; err.value = ''
  const b = { ...(hw.value === 'new' ? { model: { model_id: +model.value, spec_id: +spec.value, ownership: ownership.value } } : { asset_id: +hw.value, ...(spec.value === 'asset' ? {} : { spec_id: +spec.value }) }),
    old_to: oldTo.value, ...(reason.value.trim() ? { reason: reason.value.trim() } : {}) }
  try { emit('done', { device: d, result: await api.replaceConfigDevice(d.id, b) }) } catch (e) {
    if (e?.code === 'state_changed') emit('stale')
    if (my === seq) err.value = errText(e)
  } finally { if (my === seq) busy.value = false }
}
const field = 'flex min-w-0 flex-col gap-1.5'
</script>

<template>
  <Dialog :open="!!device" :modal="false" @update:open="(o) => !o && !busy && emit('close')">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-xl', DIALOG_TOUCH]" data-testid="replace-dialog">
      <DialogHeader>
        <DialogTitle class="pr-8 [overflow-wrap:anywhere]">更换 {{ devText(cur) }} 的硬件</DialogTitle>
        <DialogDescription>位号和历史曲线不变。只能换同类别的；不同类别请移出后重新添加。</DialogDescription>
      </DialogHeader>
      <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 rounded-md border bg-muted/40 px-3 py-2 text-sm" data-testid="replace-now">
        <dt class="text-muted-foreground">现在的规格</dt><dd class="break-all font-mono text-xs leading-5">{{ cur?.spec_name || '—' }}</dd>
        <dt class="text-muted-foreground">现在的额定值</dt><dd class="text-xs leading-5 [overflow-wrap:anywhere]">{{ ratedRows(cur?.rated, schema).map((r) => `${r.name} ${r.text}`).join(' · ') || '没有' }}</dd>
      </dl>
      <fieldset :disabled="busy" class="grid min-w-0 gap-3 sm:grid-cols-2">
        <div :class="field"><span class="text-sm">换成哪个型号</span>
          <Select v-model="model" :disabled="!models.length"><SelectTrigger class="w-full max-md:h-10!" aria-label="型号" data-testid="replace-model"><SelectValue :placeholder="loading ? '加载中…' : '选型号'" /></SelectTrigger>
            <SelectContent><SelectItem v-for="m in models" :key="m.id" :value="String(m.id)" class="max-md:min-h-10">{{ m.brand_name }} {{ m.model_no }}</SelectItem></SelectContent></Select></div>
        <SpecPick v-model="spec" :model-id="+model || null" :current="hw === 'new' ? cur?.spec_id ?? null : null" :schema="schema" :idle="hw !== 'new'" :now="cur?.rated" />
        <div :class="field"><span class="text-sm">用哪台硬件</span>
          <Select v-model="hw"><SelectTrigger class="w-full max-md:h-10!" aria-label="硬件" data-testid="replace-hw"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="new" class="max-md:min-h-10">新硬件（自动建台账）</SelectItem><SelectItem v-for="a in assets" :key="a.id" :value="String(a.id)" class="max-md:min-h-10">闲置 · <span class="font-mono">{{ a.asset_code }}</span></SelectItem></SelectContent></Select></div>
        <div v-if="hw === 'new'" :class="field"><span class="text-sm">硬件归属</span>
          <Select v-model="ownership"><SelectTrigger class="w-full max-md:h-10!" aria-label="硬件归属" data-testid="replace-own"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="platform" class="max-md:min-h-10">平台供货</SelectItem><SelectItem value="customer" class="max-md:min-h-10">客户自有</SelectItem></SelectContent></Select></div>
        <div :class="field"><span class="text-sm">换下来的那台</span>
          <Select v-model="oldTo"><SelectTrigger class="w-full max-md:h-10!" aria-label="换下来的那台" data-testid="replace-old"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="repair" class="max-md:min-h-10">送修</SelectItem><SelectItem value="scrapped" class="max-md:min-h-10">报废（不能撤销）</SelectItem></SelectContent></Select></div>
        <div class="sm:col-span-2" :class="field"><label class="text-sm" for="replace-reason">原因<span class="ml-1 text-xs text-muted-foreground">{{ oldTo === 'scrapped' ? '必填' : '选填' }}</span></label>
          <Input id="replace-reason" v-model="reason" maxlength="200" placeholder="如：通讯故障" class="max-md:h-10" data-testid="replace-reason" /></div>
      </fieldset>
      <p class="text-xs text-muted-foreground" data-testid="replace-note">规格和现在不同：设备的额定值马上换成新规格的，之后的诊断按新值算；接线方式、变比等现场设置不变。规格相同：额定值不动。</p>
      <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive [overflow-wrap:anywhere]" data-testid="replace-error">{{ err }}</p>
      <p v-else-if="!loading && missing.length" class="text-xs text-muted-foreground" data-testid="replace-missing">还差：{{ missing.join('、') }}</p>
      <DialogFooter>
        <Button variant="outline" class="max-md:h-10" :disabled="busy" @click="emit('close')">取消</Button>
        <Button class="max-md:h-10" :disabled="!ready" data-testid="replace-ok" @click="submit">{{ busy ? '处理中…' : '更换' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
