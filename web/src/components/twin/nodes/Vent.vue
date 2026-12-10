<script setup>
// 球阀 + 消音器（放气 = 模拟用气）
import { nodeProps } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <template v-if="o === 'h'">
    <path class="tw-eq" d="M-44,-9 L-28,0 L-44,9 Z M-12,-9 L-28,0 L-12,9 Z" />
    <path class="tw-eq-l" d="M-28,0 V-14 M-34,-14 H-22" />
    <rect class="tw-eq" x="-10" y="-6" width="20" height="12" rx="6" />
    <path class="tw-eq-l" d="M14,-6 l8,-4 M14,0 h9 M14,6 l8,4" />
    <text class="tw-tag" x="-44" y="64">{{ x.dev.tag }} · 球阀 + 消音器</text>
    <text class="tw-lbl" x="-44" y="79">放气（模拟用气）</text>
  </template>
  <template v-else>
    <path class="tw-eq" d="M-9,-16 L0,0 L9,-16 Z M-9,16 L0,0 L9,16 Z" />
    <text class="tw-lbl" x="18" y="-2">{{ x.dev.tag }} 球阀 + 消音器</text><text class="tw-lbl" x="18" y="13">放气（模拟用气）</text>
  </template>
</template>
