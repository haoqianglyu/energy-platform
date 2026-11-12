<script setup>
// 统一的时间范围选择（总览曲线、设备侧栏、历史曲线共用）：10 min / 1 h / 24 h / 7 天 / 30 天 + 自定义；
// quick = true 时另有 今天 / 昨天 / 本周 / 本月（历史曲线页）。v-model = { key, start?, end? }（ms，北京时间理解输入框）。
import { ref, watch } from 'vue'
import { RANGE_OPTS, SHORT_OPTS, QUICK_OPTS, quickRange, inputToMs, msToInput } from '../ranges.js'

const props = defineProps({ modelValue: { type: Object, required: true }, quick: Boolean, compact: Boolean })
const emit = defineEmits(['update:modelValue'])
const open = ref(false)
const from = ref(''), to = ref('')
const errMsg = ref('')

function pick(key) {
  if (key === 'custom') {
    open.value = !open.value
    if (!from.value) { const now = Date.now(); to.value = msToInput(now); from.value = msToInput(now - 86400e3) }
    return
  }
  open.value = false
  const q = quickRange(key)
  emit('update:modelValue', q ? { key, ...q } : { key })
}
function apply() {
  const s = inputToMs(from.value), e = inputToMs(to.value)
  if (!s || !e || e <= s) { errMsg.value = '结束时间要晚于开始时间'; return }
  if (e - s > 90 * 86400e3) { errMsg.value = '最长 90 天'; return }
  errMsg.value = ''
  open.value = false
  emit('update:modelValue', { key: 'custom', start: s, end: e })
}
watch(() => props.modelValue, (v) => { if (v.key === 'custom' && v.start) { from.value = msToInput(v.start); to.value = msToInput(v.end) } }, { immediate: true })
</script>

<template>
  <div class="rp">
    <span class="seg" role="group" aria-label="时间范围">
      <button v-for="[k, l] in (compact ? SHORT_OPTS : RANGE_OPTS)" :key="k" type="button" :class="{ on: modelValue.key === k }" :aria-pressed="modelValue.key === k" @click="pick(k)">{{ compact ? l : l.replace(' 小时', ' h').replace(' 分钟', ' min') }}</button>
      <button v-for="[k, l] in (quick ? QUICK_OPTS : [])" :key="k" type="button" :class="{ on: modelValue.key === k }" :aria-pressed="modelValue.key === k" @click="pick(k)">{{ l }}</button>
      <button type="button" :class="{ on: modelValue.key === 'custom' }" :aria-expanded="open" @click="pick('custom')">自定义</button>
    </span>
    <div v-if="open" class="rp-pop" role="dialog" aria-label="自定义时间范围">
      <label>从 <input v-model="from" class="sel" type="datetime-local"></label>
      <label>到 <input v-model="to" class="sel" type="datetime-local"></label>
      <div class="rp-act"><span class="rp-note">北京时间 · 最长 90 天</span><span v-if="errMsg" class="rp-err">{{ errMsg }}</span>
        <button type="button" class="btn" @click="open = false">取消</button><button type="button" class="btn pri" @click="apply">确定</button></div>
    </div>
  </div>
</template>

<style>
.rp{position:relative;display:inline-flex;margin-left:auto}
.rp .seg{margin-left:0;flex-wrap:wrap}
.rp-pop{position:absolute;right:0;top:calc(100% + 6px);z-index:45;display:flex;flex-direction:column;gap:8px;padding:12px;min-width:260px;background:var(--panel);border:1px solid var(--line);box-shadow:0 10px 28px rgba(0,0,0,.25);border-radius:8px}
.rp-pop label{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--ink-2)}
.rp-pop input{flex:1;font-size:16px}
@media (min-width:601px){.rp-pop input{font-size:12px}}
.rp-act{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.rp-note{font-size:12px;color:var(--muted);margin-right:auto}
.rp-err{font-size:12px;color:var(--st-crit);width:100%}
@media (max-width:600px){.rp-pop{position:fixed;left:12px;right:12px;top:auto;bottom:80px}}
</style>
