<script setup>
// 项目设备列表里的「资产编码」一格（P1-10，代替原来的 SN 列）：在用的行是现在这台硬件；已移出的行是移出前那台（prev_asset）和它的去向
// （闲置 / 维修中 / 已报废 / 已装到别的设备上）。能看设备库（registry 能力）就点进硬件详情。
// 代理商看已不在自己名下的硬件时后端不给状态（status = null），这里既不出状态标签也不给链接（硬件详情会 404）。
import { computed } from 'vue'
import { can } from '../me.js'
import { rowHardware, PREV_TONE } from '../devcfg.js'

const props = defineProps({ device: { type: Object, required: true } })
const h = computed(() => rowHardware(props.device))
const link = computed(() => !!h.value && !h.value.hidden && can('registry'))
</script>

<template>
  <span v-if="!h" class="text-muted-foreground">—</span>
  <span v-else class="inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5" data-testid="hw-code">
    <span v-if="h.prev" class="text-muted-foreground">原</span>
    <RouterLink v-if="link" :to="`/hardware/${h.id}`" class="break-all font-mono underline underline-offset-4 decoration-muted-foreground/40 hover:decoration-foreground max-md:inline-flex max-md:min-h-10 max-md:items-center" data-testid="hw-link">{{ h.code }}</RouterLink>
    <span v-else class="break-all font-mono">{{ h.code }}</span>
    <span v-if="h.stateName" class="ac-badge" :data-ac="PREV_TONE[h.state] || 'none'" data-testid="hw-state">{{ h.stateName }}</span>
  </span>
</template>
