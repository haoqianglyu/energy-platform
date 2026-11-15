<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { Construction } from '@lucide/vue'

const route = useRoute()
const nav = computed(() => route.meta.nav || {})
</script>

<template>
  <div class="flex flex-col gap-6">
    <div>
      <h1 class="text-2xl font-semibold tracking-tight">{{ nav.title }}</h1>
      <p class="mt-1 text-sm text-muted-foreground">{{ nav.desc }}</p>
    </div>
    <div class="flex min-h-80 flex-col items-center justify-center gap-2 rounded-xl border border-dashed p-8 text-center">
      <Construction class="size-6 text-muted-foreground" />
      <div class="text-sm font-medium">建设中</div>
      <div class="max-w-xs text-sm text-muted-foreground">「{{ nav.title }}」页面将在后续开发段接入，这里先占位。</div>
    </div>
  </div>
</template>
