<script setup>
// 过滤器（手机合并行里是小图标）
import { nodeProps } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <template v-if="x.n.mini">
    <path class="tw-eq" d="M-13,0 L0,-13 L13,0 L0,13 Z" /><path class="tw-eq-l" d="M0,-11 V11" stroke-dasharray="3 3" />
    <text class="tw-tag-s" y="30" text-anchor="middle">{{ x.dev.tag }}</text>
  </template>
  <template v-else>
    <path class="tw-eq" d="M-20,0 L0,-20 L20,0 L0,20 Z" />
    <path class="tw-eq-l" d="M0,-17 V17" stroke-dasharray="3 3" />
    <template v-if="o === 'h'">
      <text class="tw-tag" y="36" text-anchor="middle">{{ x.dev.tag }}</text>
      <text class="tw-lbl" y="51" text-anchor="middle">{{ x.dev.name }}</text>
      <text class="tw-nopt" y="66" text-anchor="middle">无测点</text>
    </template>
    <template v-else><text class="tw-lbl" x="30" y="-3">{{ x.dev.tag }} {{ x.dev.name }}</text><text class="tw-nopt" x="30" y="13">无测点</text></template>
  </template>
</template>
