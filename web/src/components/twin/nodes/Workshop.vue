<script setup>
// 用气车间（管路终点箭头 +「至××」）
import { nodeProps } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <template v-if="o === 'h'">
    <path class="tw-fillpipe" d="M-40,-8 L-24,0 L-40,8 Z" />
    <text class="tw-lbl" x="-20" y="4">至{{ x.dev.name }}</text>
  </template>
  <template v-else>
    <path class="tw-fillpipe" d="M-8,-14 L0,2 L8,-14 Z" />
    <text class="tw-lbl" x="14" y="-2">至{{ x.dev.name }}</text>
  </template>
</template>
