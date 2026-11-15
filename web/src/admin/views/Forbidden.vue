<script setup>
import { useRouter } from 'vue-router'
import { ShieldOff } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { DASHBOARD_URL } from '../links.js'
import { user, logout } from '../../auth.js'

const router = useRouter()
async function out() { await logout(); router.replace({ name: 'login' }) }
</script>

<template>
  <div class="ui-scope flex min-h-svh items-center justify-center bg-sidebar p-6">
    <div class="w-full max-w-sm rounded-xl border bg-card p-6 text-center shadow-sm">
      <span class="mx-auto flex size-10 items-center justify-center rounded-full bg-muted"><ShieldOff class="size-5 text-muted-foreground" /></span>
      <h1 class="mt-4 text-lg font-semibold">此账号没有管理权限</h1>
      <p class="mt-1 text-sm text-muted-foreground">{{ user?.display_name || user?.username }} 只能使用看板。管理平台仅对平台管理员和代理商管理员开放。</p>
      <div class="mt-5 flex flex-col gap-2">
        <Button as="a" :href="DASHBOARD_URL">打开看板</Button>
        <Button variant="ghost" @click="out">换个账号登录</Button>
      </div>
    </div>
  </div>
</template>
