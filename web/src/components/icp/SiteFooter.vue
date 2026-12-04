<script setup>
// 主框架页脚：只有备案号；当前域名不显示备案号时整块不渲染（不留空白）
import { computed } from 'vue'
import { icpFor, currentHost } from '../../icp.js'
import IcpLink from './IcpLink.vue'
const props = defineProps({ hostname: { type: String, default: null } })
const host = computed(() => props.hostname ?? currentHost())
</script>

<template>
  <footer v-if="icpFor(host)" class="site-icp-foot" data-testid="site-icp-foot"><IcpLink :hostname="host" /></footer>
</template>

<style scoped>
.site-icp-foot{margin-top:auto;padding:16px 12px 20px;text-align:center;font-size:12px;line-height:1.5;opacity:.6}
</style>
