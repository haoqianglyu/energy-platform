<script setup>
// 品牌设置（P1-18）：代理商管理员改自己代理商的牌子。只给代理商范围（菜单 only: 'agent'，路由守卫同口径）；
// 平台管理员在代理商详情的「品牌」页签里改。代理商取 /api/admin/me 的 scopes 里第一个代理商（一个账号挂多家代理商时只改第一家）。
import { computed } from 'vue'
import TitleIcon from '../components/TitleIcon.vue'
import BrandPanel from '../components/BrandPanel.vue'
import { me } from '../me.js'

const agentId = computed(() => (me.value?.scopes || []).find((s) => s.kind === 'agent' && s.agent?.id)?.agent.id ?? null)
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="brand-page">
    <div>
      <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />品牌设置</h1>
      <p class="mt-1 text-sm text-muted-foreground">你的客户登录看板和管理平台后看到的名称、logo 和客服联系方式。登录页、浏览器图标和备案号不换。贴牌由平台开通。</p>
    </div>
    <BrandPanel v-if="agentId" :agent-id="agentId" />
    <p v-else class="text-sm text-muted-foreground">这个账号没有挂在任何代理商上。</p>
  </div>
</template>
