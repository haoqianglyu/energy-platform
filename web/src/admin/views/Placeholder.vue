<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { Construction, Plus } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { can, me } from '../me.js'

const route = useRoute()
const nav = computed(() => route.meta.nav || {})
const writable = computed(() => can(nav.value.cap, 'rw'))   // 只读角色不出写按钮
</script>

<template>
  <div class="flex flex-col gap-6">
    <div class="flex flex-wrap items-start gap-3">
      <div class="min-w-0 flex-1">
      <h1 class="text-2xl font-semibold tracking-tight">{{ nav.title }}</h1>
      <p v-if="nav.desc && !me?.customer_side" class="mt-1 text-sm text-muted-foreground">{{ nav.desc }}</p>
      </div>
      <Button v-if="writable && nav.action" size="sm" data-testid="write-action"><Plus />{{ nav.action }}</Button>
    </div>
    <div class="flex min-h-80 flex-col items-center justify-center gap-2 rounded-xl border border-dashed p-8 text-center">
      <Construction class="size-6 text-muted-foreground" />
      <div class="text-sm font-medium">功能即将上线</div>
      <div class="max-w-xs text-sm text-muted-foreground">「{{ nav.title }}」正在建设中，上线后会在这里直接显示，无需另行开通。</div>
    </div>
  </div>
</template>
