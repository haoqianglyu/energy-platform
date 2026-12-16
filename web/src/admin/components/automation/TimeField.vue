<script setup>
// 几点（24 小时制）。不用 type=time：它跟着浏览器语言显示上午 / 下午。边打边往外给（停手就存，不等失焦）：8:00、8：00、800 都认成 08:00，认不出的原样给，让校验说；
// 框里的字打的时候不动，失焦、回车才整理成 08:00。
import { ref, watch } from 'vue'
import { Input } from '@/components/ui/input'
import { parseTime } from '../../rule-draft.js'
const props = defineProps({ modelValue: { type: String, default: '' } })
const emit = defineEmits(['update:modelValue'])
const text = ref(props.modelValue)
watch(() => props.modelValue, (v) => { if (parseTime(text.value) !== v) text.value = v })
</script>
<template><Input :model-value="text" placeholder="08:00" maxlength="10" autocomplete="off" class="w-20 text-center tabular-nums max-md:h-11" @update:model-value="(v) => { text = String(v); emit('update:modelValue', parseTime(v)) }" @change="text = parseTime(text)" /></template>
