<script setup>
// 冷干机（手机合并行里是小图标）
import { nodeProps } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <template v-if="x.n.mini">
    <rect class="tw-eq" x="-16" y="-12" width="32" height="24" /><path class="tw-eq-l" d="M-16,12 L16,-12" />
    <text class="tw-tag-s" y="30" text-anchor="middle">{{ x.dev.tag }}</text>
  </template>
  <template v-else>
    <rect class="tw-eq" :x="o === 'h' ? -35 : -30" y="-24" :width="o === 'h' ? 70 : 60" height="48" />
    <path class="tw-eq-l" :d="o === 'h' ? 'M-35,24 L35,-24' : 'M-30,24 L30,-24'" />
    <template v-if="o === 'h'">
      <text class="tw-tag" y="40" text-anchor="middle">{{ x.dev.tag }}</text>
      <text class="tw-lbl" y="55" text-anchor="middle">{{ x.dev.name }}</text>
      <text class="tw-nopt" y="70" text-anchor="middle">无测点</text>
    </template>
    <template v-else><text class="tw-lbl" x="40" y="-3">{{ x.dev.tag }} {{ x.dev.name }}</text><text class="tw-nopt" x="40" y="13">无测点</text></template>
  </template>
</template>
