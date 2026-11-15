<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { Construction, Plus, Eye } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { can } from '../me.js'

const route = useRoute()
const nav = computed(() => route.meta.nav || {})
const writable = computed(() => can(nav.value.cap, 'rw'))   // 只读角色不出写按钮
</script>

<template>
  <div class="flex flex-col gap-6">
    <div class="flex flex-wrap items-start gap-3">
      <div class="min-w-0 flex-1">
      <h1 class="text-2xl font-semibold tracking-tight">{{ nav.title }}</h1>
      <p class="mt-1 text-sm text-muted-foreground">{{ nav.desc }}</p>
      </div>
      <Button v-if="writable && nav.action" size="sm" data-testid="write-action"><Plus />{{ nav.action }}</Button>
      <Badge v-else-if="!writable" variant="secondary" data-testid="readonly"><Eye />只读</Badge>
    </div>
    <div class="flex min-h-80 flex-col items-center justify-center gap-2 rounded-xl border border-dashed p-8 text-center">
      <Construction class="size-6 text-muted-foreground" />
      <div class="text-sm font-medium">建设中</div>
      <div class="max-w-xs text-sm text-muted-foreground">「{{ nav.title }}」页面将在后续开发段接入，这里先占位。</div>
    </div>
  </div>
</template>
