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
/* 变淡只作用在文字颜色上，不用整块 opacity：公安备案图标要保持原色（Opus 评审建议）。不支持 color-mix 的旧浏览器退回原来的字色（不变淡） */
.site-icp-foot{margin-top:auto;padding:16px 12px 20px;text-align:center;font-size:12px;line-height:1.5;color:color-mix(in srgb,currentColor 60%,transparent)}
</style>
