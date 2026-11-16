<script setup>
// 页头（总览 / 内页共用）：面包屑（手机隐藏）/ 标题 + 标题旁附加（站点码等）/ 描述；右侧操作区
import { ChevronRight } from '@lucide/vue'

defineProps({
  crumbs: { type: Array, default: () => [] }, // 面包屑前缀（不含当前页）
  current: String,                            // 面包屑最后一节（当前页名）
  title: String,
  desc: String,
})
</script>

<template>
  <div class="flex flex-wrap items-end gap-x-4 gap-y-3">
    <div class="min-w-0">
      <nav class="mb-1.5 flex flex-wrap items-center gap-1.5 text-[13px] text-muted-foreground max-[600px]:hidden" aria-label="位置">
        <template v-for="c in crumbs" :key="c"><span>{{ c }}</span><ChevronRight class="size-3.5" /></template><span class="text-foreground">{{ current }}</span>
      </nav>
      <h1 class="flex flex-wrap items-center gap-2.5 font-serif text-2xl leading-tight font-semibold tracking-[-.02em] max-[600px]:text-xl">{{ title }}<slot name="title" /></h1>
      <p v-if="desc || $slots.desc" class="mt-1.5 text-sm text-muted-foreground"><slot name="desc">{{ desc }}</slot></p>
    </div>
    <div v-if="$slots.default" class="ml-auto flex flex-wrap items-center gap-2"><slot /></div>
  </div>
</template>
