<script setup>
// 占位页：菜单里有、还没做的页面（第 10 段换 PageHeader + 卡片外观）
import { useRoute } from 'vue-router'
import PageHeader from '../components/kd/PageHeader.vue'
import { Card, CardContent } from '@/components/ui/card'
import { Construction } from '@lucide/vue'
const route = useRoute()
</script>

<template>
  <main class="ui-scope flex min-w-0 flex-col gap-4 px-6 pb-8 pt-5 text-sm text-foreground max-[600px]:gap-3 max-[600px]:px-3 max-[600px]:pt-3">
    <PageHeader :current="route.meta.title" :title="route.meta.title" />
    <Card class="py-0">
      <CardContent class="flex flex-col items-center gap-2 px-6 py-14 text-center">
        <span class="flex size-10 items-center justify-center rounded-full bg-muted text-muted-foreground"><Construction class="size-5" /></span>
        <p class="font-medium">待做</p>
        <p class="text-[13px] text-muted-foreground">这个页面还在开发，暂时没有内容。</p>
      </CardContent>
    </Card>
  </main>
</template>
