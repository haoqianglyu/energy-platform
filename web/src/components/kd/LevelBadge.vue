<script setup>
// 诊断级别徽章：待改进（琥珀）/ 提示（灰）/ 正常（绿）；「对不上的数」的 要处理（红）/ 提醒（灰）
import { computed } from 'vue'
import { cn } from '@/lib/utils'
const props = defineProps({ level: String })
const CLS = { 要处理: 'border-destructive/25 bg-destructive/10 text-destructive-ink', 待改进: 'border-warning/30 bg-warning/12 text-warning-ink', 提示: 'border-transparent bg-secondary text-secondary-foreground', 正常: 'border-success/25 bg-success/12 text-success-ink' }
const cls = computed(() => CLS[props.level] || CLS.提示)
</script>
<template><span :class="cn('inline-flex h-[22px] shrink-0 items-center rounded-sm border px-2 text-xs font-medium whitespace-nowrap', cls)">{{ level }}</span></template>
