<script setup>
// 我的账号：本人信息 + 本人操作记录（GET /api/admin/audit?mine=1，游标分页，复用 AuditTable）。「修改密码」用共用组件 components/account/ChangePassword.vue（看板用户菜单同一个）。
import TitleIcon from '../components/TitleIcon.vue'
import { ref } from 'vue'
import AuditTable from '../components/AuditTable.vue'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import ChangePassword from '@/components/account/ChangePassword.vue'
import { me } from '../me.js'
import { roleLabel } from '../nav.js'

const pwOpen = ref(false), audit = ref(null)
const watchReload = () => audit.value?.reload()   // 改密后刷新记录（auth.password）
</script>

<template>
  <div class="flex flex-col gap-6">
    <div>
      <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />我的账号</h1>
      <p class="mt-1 text-sm text-muted-foreground">本人的账号信息与操作记录。</p>
    </div>

    <Card data-testid="account-info">
      <CardHeader class="flex flex-row items-start justify-between gap-4">
        <CardTitle class="text-base">账号信息</CardTitle>
        <Button variant="outline" size="sm" data-testid="pw-open" @click="pwOpen = true">修改密码</Button>
      </CardHeader>
      <CardContent>
        <dl class="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-[7rem_1fr]">
          <dt class="text-muted-foreground">登录名</dt><dd class="font-mono">{{ me?.username }}</dd>
          <dt class="text-muted-foreground">显示名</dt><dd>{{ me?.display_name || '—' }}</dd>
          <dt class="text-muted-foreground">角色</dt><dd>{{ roleLabel(me) }}</dd>
          <dt class="text-muted-foreground">可见范围</dt>
          <dd class="flex flex-col gap-1.5">
            <div v-for="(s, i) in me?.scopes || []" :key="i" class="flex flex-wrap items-center gap-2">
              <Badge variant="outline">{{ s.role_name }}</Badge><span>{{ s.label }}</span>
            </div>
          </dd>
        </dl>
      </CardContent>
    </Card>

    <Card data-testid="account-audit">
      <CardHeader>
        <CardTitle class="text-base">我的操作记录</CardTitle>
        <CardDescription>登录、退出、确认告警等本人操作，按时间倒序。</CardDescription>
      </CardHeader>
      <CardContent>
        <!-- 本人操作记录：游标分页（GET /api/admin/audit?mine=1），嵌入表不写地址栏 -->
        <AuditTable ref="audit" :params="{ mine: 1 }" hide-actor :page-size="20" />
      </CardContent>
    </Card>
    <ChangePassword v-model:open="pwOpen" @done="watchReload()" />
  </div>
</template>
