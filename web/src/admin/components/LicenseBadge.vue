<script setup>
// 年费许可状态徽标（文字 + 色点）。配色与中文名在 src/license.js，看板共用。
// 未开通（not_activated，跟进阶段还没签合同）：中性虚线 + 空心点，不是欠费；悬停说明什么时候开通。
import { computed } from 'vue'
import { Badge } from '@/components/ui/badge'
import { LIC_LABEL, LIC_BADGE, LIC_DOT, licKey, daysText, NOT_ACTIVATED_TIP } from '../../license.js'
const props = defineProps({ lic: Object, days: Boolean })
const k = computed(() => licKey(props.lic))
</script>

<template>
  <span v-if="k" class="inline-flex flex-col items-start gap-0.5">
    <Badge variant="outline" class="gap-1.5 whitespace-nowrap" :class="LIC_BADGE[k]" :data-lic="k" :title="k === 'not_activated' ? NOT_ACTIVATED_TIP : undefined"><span class="size-1.5 rounded-full" :class="LIC_DOT[k]" />{{ LIC_LABEL[k] }}</Badge>
    <span v-if="days && k !== 'internal' && k !== 'active'" class="pl-0.5 text-xs tabular-nums text-muted-foreground">{{ daysText(lic) }}</span>
  </span>
  <span v-else class="text-muted-foreground">—</span>
</template>
