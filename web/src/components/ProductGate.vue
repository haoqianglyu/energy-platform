<script setup>
// 直接打开没开通模块的页面地址（P1-12）：后端开关 PRODUCT_ENFORCE 开时（/api/stations 的 product_enforced），
// 页面的接口会 403 product_not_enabled，这里先换成一句说明，不白屏、不发这些请求。开关关时照常渲染页面（菜单不显示，知道地址能打开，同后端）。
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { products, productPages, productEnforced, stations, stationId } from '../store.js'
import { needOf, notEnabledText } from '../products.js'
import PageHeader from './kd/PageHeader.vue'
import { Card, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'

const route = useRoute()
const need = computed(() => needOf(route.meta.nav?.name, productPages.value))
const blocked = computed(() => !!need.value && productEnforced.value && !products.value.includes(need.value))
const siteName = computed(() => (stations.value?.stations || []).find((s) => s.id === stationId.value)?.name || '')
</script>

<template>
  <main v-if="blocked" class="ui-scope flex min-w-0 flex-col gap-4 px-6 pb-8 pt-5 text-sm text-foreground max-[600px]:gap-3 max-[600px]:px-3 max-[600px]:pt-3" data-testid="product-gate">
    <PageHeader :current="route.meta.title" :title="route.meta.title" />
    <Card class="py-0">
      <CardContent class="flex flex-col items-center gap-2 px-6 py-14 text-center">
        <p class="font-medium" role="status">{{ notEnabledText(need) }}</p>
        <p class="text-[13px] text-muted-foreground">{{ siteName ? `「${siteName}」` : '当前项目' }}没有开通这部分功能。可以切换到其他项目，或联系服务商开通。</p>
        <Button as-child variant="outline" class="mt-2 min-h-10"><router-link to="/">回到总览</router-link></Button>
      </CardContent>
    </Card>
  </main>
  <slot v-else />
</template>
