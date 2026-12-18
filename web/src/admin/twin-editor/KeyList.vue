<script setup>
// 键盘列表框（PipeKeys 用，替掉原生 select size）：role=listbox，↑ ↓ / Home / End 换选中，点一项也选中；↵ 交给外面（@enter）。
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
function key(e) {
  const k = { ArrowDown: at.value + 1, ArrowUp: at.value - 1, Home: 0, End: props.options.length - 1 }[e.key]
  if (k != null) { e.preventDefault(); go(k) } else if (e.key === 'Enter') { e.preventDefault(); emit('enter') }
}
defineExpose({ focus: () => el.value?.focus() })
</script>

<template>
  <div ref="el" role="listbox" tabindex="0" :aria-activedescendant="at >= 0 ? oid(at) : undefined" :style="{ maxHeight: `${rows * 2 + 0.5}rem` }"
    class="w-full overflow-y-auto rounded-md border border-input bg-background p-1 text-[13px] outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30" @keydown="key">
    <div v-for="(o, i) in options" :id="oid(i)" :key="o.value" role="option" :aria-selected="i === at" :data-value="o.value"
      class="flex h-8 cursor-pointer items-center rounded-sm px-2 aria-selected:bg-accent aria-selected:text-accent-foreground max-md:h-10" @click="go(i)">{{ o.label }}</div>
  </div>
</template>
