<script setup>
// 调压过滤器（带机械压力表，无测点）
import { nodeProps } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <path class="tw-eq" d="M-16,0 L0,-16 L16,0 L0,16 Z" />
  <path class="tw-eq-l" d="M-10,6 L10,-6" />
  <path class="tw-pipe-thin" d="M0,-16 V-24" /><circle class="tw-bub" cx="0" cy="-32" r="9" /><path class="tw-eq-l" d="M0,-32 L4,-37" />
  <template v-if="o === 'h'">
    <text class="tw-tag" y="32" text-anchor="middle">{{ x.dev.tag }}</text>
    <text class="tw-lbl" y="46" text-anchor="middle">{{ x.dev.name }}</text>
    <text class="tw-nopt" y="60" text-anchor="middle">机械表 · 无测点</text>
  </template>
  <template v-else><text class="tw-lbl" x="26" y="-3">{{ x.dev.tag }} {{ x.dev.name }}</text><text class="tw-nopt" x="26" y="13">机械表 · 无测点</text></template>
</template>
