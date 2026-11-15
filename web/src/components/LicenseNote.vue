<script setup>
// 报告页 / AI 面板收到 402 license_suspended 时的到期说明（代替报错）。
import { CircleSlash } from '@lucide/vue'
import { SUSPENDED_TEXT } from '../license.js'
defineProps({ what: { type: String, default: '报告' } })
</script>

<template>
  <div class="ui-scope rounded-lg border border-dashed px-6 py-8 text-center text-foreground" role="status" data-testid="license-note">
    <CircleSlash class="mx-auto size-5 text-destructive" />
    <p class="mt-2 text-sm font-medium">{{ SUSPENDED_TEXT }}</p>
    <p class="mt-1 text-[13px] text-muted-foreground">{{ what }}暂停生成；实时数据、历史曲线和告警照常可看。续费请联系服务商。</p>
  </div>
</template>
