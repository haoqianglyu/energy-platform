<script setup>
// 选一台硬件是哪个规格（更换、移回时换硬件用；开关 MODEL_SPEC）：拉这个型号的规格，只有一条就自动选上、不出下拉。
// current = 设备现在的规格：在列表里就默认选它；停用了也能接着用。下面一行写这个规格的额定参数，换完设备就按它算。
import { ref, computed, watch } from 'vue'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Button } from '@/components/ui/button'
import { api, errText } from '../api.js'
import { ratedRows } from '../models.js'

const props = defineProps({ modelId: { type: Number, default: null }, current: { type: Number, default: null }, schema: { type: Array, default: () => [] } })
const spec = defineModel({ type: String, default: '' })
const specs = ref([]), err = ref('')
let seq = 0
async function load() {
  const my = ++seq, id = props.modelId
  specs.value = []; spec.value = ''; err.value = ''
  if (!id) return
  try {
    const r = (await api.specs(id)).filter((x) => x.status === 'active' || x.id === props.current); if (my !== seq) return
    specs.value = r
    const hit = r.find((x) => x.id === props.current) || (r.length === 1 ? r[0] : null)
    if (hit) spec.value = String(hit.id)
  } catch (e) { if (my === seq) err.value = errText(e) }
}
watch(() => [props.modelId, props.current], load, { immediate: true })
const chosen = computed(() => specs.value.find((x) => String(x.id) === spec.value))
</script>

<template>
  <div v-if="modelId" class="flex flex-col gap-1.5" data-testid="spec-pick">
    <template v-if="specs.length > 1">
      <span class="text-sm">规格</span>
      <Select v-model="spec"><SelectTrigger class="w-full max-md:h-10!" aria-label="规格" data-testid="spec-select"><SelectValue placeholder="选规格" /></SelectTrigger>
        <SelectContent><SelectItem v-for="s in specs" :key="s.id" :value="String(s.id)" class="max-md:min-h-10"><span class="font-mono">{{ s.model_no }}</span><span v-if="s.is_default" class="text-muted-foreground"> · 默认</span></SelectItem></SelectContent></Select>
    </template>
    <p v-if="err" class="flex flex-wrap items-center gap-2 text-xs text-destructive" data-testid="spec-error">规格没加载出来：{{ err }}<Button size="sm" variant="outline" class="max-md:h-10" @click="load">重试</Button></p>
    <p v-if="chosen" class="text-xs text-muted-foreground [overflow-wrap:anywhere]" data-testid="spec-rated">{{ ratedRows(chosen.rated, schema).map((r) => `${r.name} ${r.text}`).join(' · ') || '这个规格没填额定参数，换上后诊断会按缺省值算' }}</p>
  </div>
</template>
