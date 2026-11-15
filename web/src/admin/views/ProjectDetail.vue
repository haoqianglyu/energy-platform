<script setup>
// 项目详情：头部 + 页签（基本信息 / 账号 / 操作日志 / 设置）。账号、操作日志复用 UsersTable / AuditTable。
// 设置（危险区：换代理商）只给平台管理员。客户侧看不到报备单、代理商编码和换代理商（接口已裁字段）。
import { ref, computed, watch, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, MapPin, Building2, CalendarDays, ArrowUpRight, Eye } from '@lucide/vue'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import AuditTable from '../components/AuditTable.vue'
import UsersTable from '../components/UsersTable.vue'
import ProjectFlags from '../components/ProjectFlags.vue'
import ChangeAgentDialog from '../components/ChangeAgentDialog.vue'
import LicenseCard from '../components/LicenseCard.vue'
import { refreshPending } from '../pending.js'
import { api, errText } from '../api.js'
import { me, can } from '../me.js'
import { cityLabel } from '../regions.js'
import { crumb } from '../crumb.js'
import { STATUS, dot } from '../projects.js'

const route = useRoute(), router = useRouter()
const p = ref(null), err = ref(''), tab = ref('info'), change = ref(false), users = ref(null)
const platform = computed(() => me.value?.caps?.projects?.scope === 'platform')
const inner = computed(() => ['platform', 'agent'].includes(me.value?.caps?.projects?.scope))
const mask = (s) => (s && s.length === 11 ? `${s.slice(0, 3)} **** ${s.slice(7)}` : s || '—')
const day = (t) => (t ? t.slice(0, 10) : '—')
async function load() { err.value = ''; try { p.value = await api.project(route.params.id) } catch (e) { err.value = errText(e); p.value = null } }
watch(() => route.params.id, (id) => { if (id) { p.value = null; users.value = null; tab.value = 'info'; load() } }, { immediate: true })
watch(tab, (t) => { if (t === 'users' && !users.value) api.users(p.value.id).then((r) => { users.value = r.users.map((u) => ({ ...u, grants: u.grants.filter((g) => g.station_id === p.value.id) })).filter((u) => u.grants.length) }).catch(() => { users.value = [] }) })
watch(() => p.value?.name, (n) => { crumb.value = n || '' }, { immediate: true })
onUnmounted(() => { crumb.value = '' })
const info = computed(() => {
  const x = p.value; if (!x) return []
  return [['客户', x.tenant.name], ['地址', x.address || '—'], ['站房类型', x.station_type_name || '—'], ['站码', x.code, 'mono'],
    [inner.value ? '所属代理商' : '服务商', x.agent.name],
    ...(x.agent.contact_name ? [[inner.value ? '代理商联系人' : '服务商联系人', `${x.agent.contact_name} · ${inner.value ? x.agent.contact_phone : mask(x.agent.contact_phone)}`]] : inner.value ? [['代理商联系人', '—']] : []),
    ...(inner.value ? [['所在市', x.city_code ? cityLabel(x.city_code) : '—'], ['创建时间', day(x.created_at)]] : [])]
})
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="project-detail">
    <button type="button" class="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground" @click="router.push('/projects')"><ArrowLeft class="size-4" />项目</button>
    <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">加载失败：{{ err }}</p>
    <div v-else-if="!p" class="flex flex-col gap-3"><Skeleton class="h-14 w-96 max-w-full" /><Skeleton class="h-64 w-full" /></div>
    <template v-else>
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <h1 class="text-2xl font-semibold tracking-tight">{{ p.name }}</h1>
            <Badge variant="outline" class="gap-1.5" data-testid="project-status"><span class="size-1.5 rounded-full" :class="dot[p.status]" />{{ STATUS[p.status] }}</Badge>
            <Badge v-if="!can('projects', 'rw') || !inner" variant="outline" class="gap-1 text-muted-foreground"><Eye class="size-3" />只读</Badge>
          </div>
          <div class="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground">
            <span class="flex items-center gap-1"><Building2 class="size-3.5" />{{ p.tenant.name }}</span>
            <span v-if="p.address" class="flex items-center gap-1"><MapPin class="size-3.5" />{{ p.address }}</span>
            <span v-if="p.created_at" class="flex items-center gap-1"><CalendarDays class="size-3.5" />创建于 {{ day(p.created_at) }}</span>
            <span class="font-mono">{{ p.code }}</span>
          </div>
        </div>
      </div>

      <Tabs v-model="tab">
        <TabsList class="max-w-full overflow-x-auto">
          <TabsTrigger value="info" data-testid="tab-info">基本信息</TabsTrigger>
          <TabsTrigger v-if="can('users')" value="users" data-testid="tab-users">账号</TabsTrigger>
          <TabsTrigger v-if="can('audit')" value="logs" data-testid="tab-logs">操作日志</TabsTrigger>
          <TabsTrigger v-if="platform && can('projects', 'rw')" value="settings" data-testid="tab-settings">设置</TabsTrigger>
        </TabsList>

        <TabsContent value="info" class="mt-4 grid gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
          <dl class="grid grid-cols-[7rem_1fr] gap-x-4 gap-y-3 rounded-lg border p-5 text-sm">
            <template v-for="[k, v, m] in info" :key="k"><dt class="text-muted-foreground">{{ k }}</dt><dd class="min-w-0 break-words" :class="m === 'mono' && 'font-mono'">{{ v }}</dd></template>
          </dl>
          <div class="flex flex-col gap-4">
          <LicenseCard v-if="can('licenses')" :project="p" @changed="(l) => { p = { ...p, license: l }; refreshPending() }" />
          <div v-if="p.application" class="flex flex-col gap-2 rounded-lg border p-5 text-sm" data-testid="project-application">
            <div class="font-medium">报备单 #{{ p.application.id }}</div>
            <p class="text-muted-foreground">{{ p.application.submitted_by_login }} 于 {{ day(p.application.created_at) }} 提交，{{ day(p.application.reviewed_at) }} 通过。</p>
            <ProjectFlags :flags="p.application.flags" />
            <p v-if="p.application.review_comment" class="text-muted-foreground">意见：{{ p.application.review_comment }}</p>
            <Button variant="outline" size="sm" class="mt-1 w-fit" @click="router.push({ path: '/projects/applications', query: { id: p.application.id } })">查看报备单<ArrowUpRight /></Button>
          </div>
          </div>
        </TabsContent>

        <TabsContent v-if="can('users')" value="users" class="mt-4 flex flex-col gap-2">
          <UsersTable v-if="users" :users="users" :actions="false" empty="这个项目还没有客户账号" />
          <Skeleton v-else class="h-32 w-full" />
          <p class="text-xs text-muted-foreground">开账号、撤销授权在「用户与权限」里操作。</p>
        </TabsContent>

        <TabsContent v-if="can('audit')" value="logs" class="mt-4"><AuditTable v-if="tab === 'logs'" :params="{ station_id: p.id }" /></TabsContent>

        <TabsContent v-if="platform" value="settings" class="mt-4">
          <div class="rounded-lg border border-destructive/40" data-testid="danger-zone">
            <div class="border-b border-destructive/30 px-5 py-3 text-sm font-medium text-destructive">危险区</div>
            <div class="flex flex-wrap items-center justify-between gap-4 px-5 py-4">
              <div class="text-sm">
                <div class="font-medium">换代理商</div>
                <p class="mt-1 text-muted-foreground">现在属于 {{ p.agent.name }}。换完原代理商的管理员立即看不到这个项目；客户账号和数据不变。</p>
              </div>
              <Button variant="destructive" data-testid="change-agent-btn" @click="change = true">换代理商…</Button>
            </div>
          </div>
        </TabsContent>
      </Tabs>
      <ChangeAgentDialog v-model:open="change" :project="p" @saved="(x) => (p = { ...p, ...x })" />
    </template>
  </div>
</template>
