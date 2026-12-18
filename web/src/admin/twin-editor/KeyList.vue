<script setup>
// 键盘列表框（PipeKeys 用，替掉原生 select size）：role=listbox，↑ ↓ / Home / End / PageUp / PageDown 换选中，点一项也选中；↵ 交给外面（@enter）。
// 打字跳到文字以它开头的项（同原生列表框：0.8 秒内连着打算一个词；同一个字连按在以它开头的几项里轮转）。
// options：[{ value, label }]。
import { ref, computed, useId } from 'vue'
const props = defineProps({ options: { type: Array, default: () => [] }, rows: { type: Number, default: 5 } })
const model = defineModel({ type: String, default: '' })
const emit = defineEmits(['enter'])
const el = ref(null), uid = useId()
const at = computed(() => props.options.findIndex((o) => o.value === model.value))
const oid = (i) => `${uid}-o${i}`
function go(i) {
  if (!props.options.length) return
  const n = Math.max(0, Math.min(props.options.length - 1, i))
  model.value = props.options[n].value
  el.value?.querySelector(`#${CSS.escape(oid(n))}`)?.scrollIntoView?.({ block: 'nearest' })
}
let typed = '', typedAt = 0
function seek(ch) {
  const now = Date.now(); typed = now - typedAt < 800 ? typed + ch : ch; typedAt = now
  const n = props.options.length, low = (o) => String(o.label).toLowerCase()
  const same = [...typed].every((c) => c === typed[0])   // 同一个字连按：从下一项起找
  const q = same ? typed[0].toLowerCase() : typed.toLowerCase(), from = same ? at.value + 1 : Math.max(at.value, 0)
  for (let i = 0; i < n; i++) { const j = (from + i) % n; if (low(props.options[j]).startsWith(q)) return go(j) }
}
function key(e) {
  const k = { ArrowDown: at.value + 1, ArrowUp: at.value - 1, Home: 0, End: props.options.length - 1, PageDown: at.value + props.rows, PageUp: at.value - props.rows }[e.key]
  if (k != null) { e.preventDefault(); go(k) } else if (e.key === 'Enter') { e.preventDefault(); emit('enter') }
  else if (e.key.length === 1 && e.key !== ' ' && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); seek(e.key) }
}
defineExpose({ focus: () => el.value?.focus() })
</script>

<template>
  <div ref="el" role="listbox" tabindex="0" :aria-activedescendant="at >= 0 ? oid(at) : undefined" :style="{ maxHeight: `${rows * 2 + 0.5}rem` }"
    class="w-full overflow-y-auto rounded-md border border-input bg-background p-1 text-[13px] outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30" @keydown="key">
    <div v-for="(o, i) in options" :id="oid(i)" :key="o.value" role="option" :aria-selected="i === at" :data-value="o.value"
      class="flex h-8 cursor-pointer items-center rounded-sm px-2 aria-selected:bg-accent aria-selected:text-accent-foreground max-md:h-10" @click="go(i); el?.focus()">{{ o.label }}</div>
  </div>
</template>
