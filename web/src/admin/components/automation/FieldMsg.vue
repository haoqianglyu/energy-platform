<script setup>
// 一栏下面的问题（服务端校验回来的）。「还没填」不在这里提醒：刚打开就满屏红字没有用，右边「发布前检查」会列。
// deep = 连下级字段的一起显示（一条条件占一行，不逐格标）。
import { computed, inject } from 'vue'
import { CircleX, TriangleAlert } from '@lucide/vue'
const props = defineProps({ path: { type: String, required: true }, deep: Boolean })
const issues = inject('ruleIssues')
const mine = computed(() => issues.value.filter((i) => i.code !== 'missing' && (i.path === props.path || props.deep && i.path.startsWith(`${props.path}.`))))
</script>
<template>
  <p v-for="i in mine" :key="i.path + i.msg" class="mt-1.5 flex items-start gap-1 text-[13px]" :class="i.level === 'error' ? 'font-medium text-destructive' : 'text-warning-ink'" data-testid="field-msg">
    <component :is="i.level === 'error' ? CircleX : TriangleAlert" class="mt-0.5 size-4 shrink-0" /><span class="min-w-0">{{ i.msg }}</span></p>
</template>
