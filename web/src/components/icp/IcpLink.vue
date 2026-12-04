<script setup>
// 备案号链接：当前域名不该显示时什么都不渲染（连 prefix 也不渲染）
import { computed } from 'vue'
import { ICP_URL, icpFor, currentHost } from '../../icp.js'
const props = defineProps({ hostname: { type: String, default: null }, prefix: { type: String, default: '' } })
const number = computed(() => icpFor(props.hostname ?? currentHost()))
</script>

<template>
  <template v-if="number">{{ prefix }}<a class="icp-link" :href="ICP_URL" target="_blank" rel="noopener noreferrer">{{ number }}</a></template>
</template>

<style scoped>
.icp-link{color:inherit;text-decoration:none}
.icp-link:hover{text-decoration:underline;text-underline-offset:3px}
.icp-link:focus-visible{outline:2px solid currentColor;outline-offset:2px;border-radius:2px}
</style>
