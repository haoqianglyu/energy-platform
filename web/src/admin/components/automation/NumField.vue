<script setup>
// 数字输入：清空 = null；不是数字原样往外给（校验会说「要填数字」）。「0.」「0.60」这种打到一半的不被改写。
import { ref, watch } from 'vue'
import { Input } from '@/components/ui/input'
import { parseNum } from '../../rule-draft.js'
const props = defineProps({ modelValue: { type: [Number, String], default: null } })
const emit = defineEmits(['update:modelValue'])
const text = ref(String(props.modelValue ?? ''))
watch(() => props.modelValue, (v) => { if (parseNum(text.value) !== (v ?? null)) text.value = String(v ?? '') })
</script>
<template><Input :model-value="text" inputmode="decimal" autocomplete="off" class="w-20 text-right tabular-nums max-md:h-11" @update:model-value="(v) => { text = String(v); emit('update:modelValue', parseNum(v)) }" /></template>
