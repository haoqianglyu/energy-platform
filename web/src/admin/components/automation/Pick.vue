<script setup>
// 单选下拉（规则页用的简写，底下是 ChoiceSelect）。options：[[值, 文字]]；没选时显示 hint。class 给触发按钮（宽度），手机上默认占满一行。
import ChoiceSelect from '@/components/form/ChoiceSelect.vue'
import { cn } from '@/lib/utils'
defineOptions({ inheritAttrs: false })
defineProps({ modelValue: { type: null, default: null }, options: { type: Array, required: true }, hint: { type: String, default: '请选择' } })
const emit = defineEmits(['update:modelValue'])
</script>
<template>
  <ChoiceSelect v-bind="{ ...$attrs, class: undefined }" :class="cn('max-md:w-full', $attrs.class)" :model-value="modelValue" :options="options" :placeholder="hint" @update:model-value="emit('update:modelValue', $event)" />
</template>
