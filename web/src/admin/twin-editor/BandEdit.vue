<script setup>
// 孪生图编辑器 F4c：右栏「压力带」（编辑器设计 §4.4）。一条刻度示意（画法同看板的储气罐压力条）+ 下限 / 加载 / 卸载 / 上限四个数。
// 四个数都填对了才写进图（缺一个看板画不出来）；填到一半只提示、不改图。全清空 = 不要压力带。
// 改动抛给编辑器：band(设备 id, { low_mpa, load_mpa, unload_mpa, high_mpa } | null)。填完没按回车就点了画布空白、管道、别的设备：
// 换选中之前先把填对的数记在原来那台上
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { BAND, parseBand } from './model.js'
import { bandScale } from '@/twin/state.js'

const props = defineProps({ id: String, band: Object })
const emit = defineEmits(['band'])
const fill = () => Object.fromEntries(BAND.map(([k]) => [k, props.band?.[k] ?? '']))
const f = ref(fill()), dirty = ref(false)
const got = computed(() => parseBand(f.value))
const bar = computed(() => { const b = got.value.band, s = b && bandScale(b); if (!s) return null
  const at = (k) => s.f(b[k]) * 100
  return { lo: at('low_mpa'), a: at('load_mpa'), b: at('unload_mpa'), hi: at('high_mpa') } })
let of = null   // 正在填的是哪台、它原来的压力带：失焦可能晚到，这时选中的已经是别的了
function done() {
  if (!dirty.value || got.value.err) return
  dirty.value = false
  const b = got.value.band
  if (BAND.some(([k]) => (b?.[k] ?? null) !== (of.band?.[k] ?? null))) emit('band', of.id, b)
}
function typing() { if (!dirty.value) { dirty.value = true; of = { id: props.id, band: props.band } } }
watch(() => [props.id, JSON.stringify(props.band ?? null)], () => { done(); f.value = fill(); dirty.value = false }, { flush: 'sync' })
onBeforeUnmount(done)
const enter = (e) => { if (!e.isComposing) done() }
function cancel() { f.value = fill(); dirty.value = false }
</script>

<template>
  <section data-testid="twin-band">
    <h4 class="mb-2 flex items-center text-xs font-medium text-muted-foreground">压力带<span class="ml-auto font-normal">MPa · 人工录入</span></h4>
    <div v-if="bar" class="relative mb-2.5 h-2.5 overflow-hidden rounded-full bg-muted" role="img" :aria-label="`压力带示意：加载 ${f.load_mpa}，卸载 ${f.unload_mpa}，下限 ${f.low_mpa}，上限 ${f.high_mpa}`" data-testid="twin-band-bar">
      <i class="absolute inset-y-0 left-0 bg-destructive/25" :style="{ width: `${bar.lo}%` }" /><i class="absolute inset-y-0 right-0 bg-warning/30" :style="{ width: `${100 - bar.hi}%` }" />
      <i class="absolute inset-y-0 bg-primary/45" :style="{ left: `${bar.a}%`, width: `${bar.b - bar.a}%` }" /></div>
    <div class="grid grid-cols-2 gap-2">
      <label v-for="[k, t] in BAND" :key="k" class="flex items-center gap-2"><span class="w-8 flex-none">{{ t }}</span>
        <input v-model="f[k]" type="number" step="0.01" min="0" inputmode="decimal" placeholder="—" :aria-invalid="dirty && !!got.err" aria-describedby="twin-band-note"
          class="h-8 w-full rounded-md border border-input bg-background px-2.5 font-mono text-[13px] outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30"
          :data-testid="`twin-band-${k}`" @input="typing" @keydown.enter="enter" @keydown.esc.stop="cancel" @blur="done" /></label>
    </div>
    <p id="twin-band-note" class="mt-2 text-xs leading-relaxed" :class="dirty && got.err ? 'text-warning-ink' : 'text-muted-foreground'" data-testid="twin-band-note">{{ dirty && got.err ? `${got.err}。现在还没改到图上。`
      : band ? '低于下限变红，高于上限变黄。发布后看板的压力曲线和日报也用这组数（下限就是末端最低需求），不改告警规则。四个数都清空就不画压力带。' : '填上四个数，罐上就画出压力带。发布后看板的压力曲线和日报也用这组数（下限就是末端最低需求），不改告警规则。' }}</p>
  </section>
</template>
