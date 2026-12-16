<script setup>
// 单选下拉（原生 select：手机上弹系统选择器）。options：[[值, 文字]]；没选时显示 hint。class 给外框（宽度），其余属性给 select。
import { computed } from 'vue'
import { ChevronDown } from '@lucide/vue'
import { cn } from '@/lib/utils'
defineOptions({ inheritAttrs: false })
const props = defineProps({ modelValue: { type: null, default: null }, options: { type: Array, required: true }, hint: { type: String, default: '请选择' } })
const emit = defineEmits(['update:modelValue'])
const at = computed(() => props.options.findIndex(([v]) => v === props.modelValue))
</script>
<template>
  <span :class="cn('relative inline-flex min-w-0 max-md:w-full', $attrs.class)">
    <select v-bind="{ ...$attrs, class: undefined }" :value="at" class="h-9 w-full min-w-0 cursor-pointer appearance-none truncate rounded-md border border-input bg-transparent pr-7 pl-2.5 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 aria-invalid:border-destructive max-md:h-11 max-md:text-base"
      :class="at < 0 && 'text-muted-foreground'" @change="emit('update:modelValue', options[+$event.target.value][0])">
      <option v-if="at < 0" value="-1" disabled>{{ hint }}</option>
      <option v-for="([v, t], i) in options" :key="v" :value="i">{{ t }}</option>
    </select>
    <ChevronDown class="pointer-events-none absolute top-1/2 right-2 size-4 -translate-y-1/2 opacity-50" />
  </span>
</template>
