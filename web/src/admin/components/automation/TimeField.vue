<script setup>
// 几点（24 小时制）。不用 type=time：它跟着浏览器语言显示上午 / 下午。输完（失焦、回车）才往外给：8:00、8：00、800 都认成 08:00；认不出的原样给，让校验说。
import { Input } from '@/components/ui/input'
import { parseTime } from '../../rule-draft.js'
defineProps({ modelValue: { type: String, default: '' } })
const emit = defineEmits(['update:modelValue'])
function put(e) { const v = parseTime(e.target.value); e.target.value = v; emit('update:modelValue', v) }
</script>
<template><Input :default-value="modelValue" :key="modelValue" placeholder="08:00" maxlength="10" autocomplete="off" class="w-20 text-center tabular-nums max-md:h-11" @change="put" /></template>
