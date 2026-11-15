<script setup>
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { homePath } from '../nav.js'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { DASHBOARD_URL } from '../links.js'
import { login, user } from '../../auth.js'

const route = useRoute(), router = useRouter()
const username = ref(''), password = ref(''), err = ref(''), busy = ref(false)
async function submit() {
  if (busy.value) return
  busy.value = true; err.value = ''
  const e = await login(username.value.trim(), password.value)
  busy.value = false
  if (e) { err.value = e; return }
  const r = typeof route.query.redirect === 'string' && route.query.redirect.startsWith('/') ? route.query.redirect : homePath(user.value)
  router.replace(r)
}
</script>

<template>
  <div class="ui-scope flex min-h-svh items-center justify-center bg-sidebar p-6">
    <div class="w-full max-w-sm">
      <div class="mb-6 flex items-center gap-3">
        <span class="flex size-10 items-center justify-center rounded-lg border bg-background"><img src="/favicon.svg" alt="" class="size-6"></span>
        <div><div class="text-base font-semibold leading-tight">刻度云</div><div class="text-sm text-muted-foreground">管理平台</div></div>
      </div>
      <form class="rounded-xl border bg-card p-6 text-card-foreground shadow-sm" @submit.prevent="submit">
        <h1 class="text-lg font-semibold">登录管理平台</h1>
        <p class="mt-1 text-sm text-muted-foreground">与看板同一套账号；仅平台管理员和代理商管理员可进入。</p>
        <p v-if="route.query.expired && !err" class="mt-3 text-sm text-warning-ink">登录已过期，请重新登录</p>
        <label class="mt-5 block text-sm font-medium" for="u">用户名</label>
        <Input id="u" v-model="username" class="mt-1.5" autocomplete="username" autofocus />
        <label class="mt-4 block text-sm font-medium" for="p">密码</label>
        <Input id="p" v-model="password" class="mt-1.5" type="password" autocomplete="current-password" />
        <p v-if="err" class="mt-3 text-sm text-destructive" role="alert">{{ err }}</p>
        <Button type="submit" class="mt-5 w-full" :disabled="busy || !username || !password">{{ busy ? '登录中…' : '登录' }}</Button>
      </form>
      <p class="mt-4 text-center text-sm text-muted-foreground">要看现场数据？<a :href="DASHBOARD_URL" class="text-primary underline-offset-4 hover:underline">打开看板</a></p>
    </div>
  </div>
</template>
