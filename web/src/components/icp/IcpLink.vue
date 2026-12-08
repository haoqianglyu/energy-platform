<script setup>
// 备案号链接：ICP 备案号（链工信部）+ 公安备案号（有才显示，链公安备案网）；当前域名不该显示时什么都不渲染（连 prefix 也不渲染）
import { computed } from 'vue'
import { ICP_URL, FILINGS, filingFor, currentHost } from '../../icp.js'
const props = defineProps({
  hostname: { type: String, default: null },
  prefix: { type: String, default: '' },
  filings: { type: Array, default: () => FILINGS },   // 测试用：注入备案表
})
const filing = computed(() => filingFor(props.hostname ?? currentHost(), props.filings))
</script>

<template>
  <template v-if="filing">{{ prefix }}<a class="icp-link" data-testid="icp-link" :href="ICP_URL" target="_blank" rel="noopener noreferrer">{{ filing.icp }}</a><template v-if="filing.psb && filing.psbUrl">{{ ' · ' }}<a class="icp-link" data-testid="psb-link" :href="filing.psbUrl" target="_blank" rel="noopener noreferrer">{{ filing.psb }}</a></template></template>
</template>

<style scoped>
.icp-link{color:inherit;text-decoration:none;white-space:nowrap}
.icp-link:hover{text-decoration:underline;text-underline-offset:3px}
.icp-link:focus-visible{outline:2px solid currentColor;outline-offset:2px;border-radius:2px}
</style>
