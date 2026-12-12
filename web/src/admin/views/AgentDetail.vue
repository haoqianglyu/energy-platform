<script setup>
// 服务商详情：头部 + 页签（项目 / 账号 / 操作日志 / 品牌 / 设置）。设置页签（危险区：停用 / 启用）只对 can('agents','rw') 显示。
// 品牌页签（P1-18）：有「品牌」能力就显示（平台开通 / 关闭、编辑；服务商看自己的），直营不能贴牌、不显示。
// 一期不做「以服务商视角查看」、许可列、配额。
import { bjDay } from '@/format.js'
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, watch, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, MapPin, User, CalendarDays, Pencil, Search } from '@lucide/vue'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import AgentDrawer from '../components/AgentDrawer.vue'
import ConfirmDanger from '../components/ConfirmDanger.vue'
import CopyCode from '../components/CopyCode.vue'
import AuditTable from '../components/AuditTable.vue'
import UsersTable from '../components/UsersTable.vue'
import BrandPanel from '../components/BrandPanel.vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import { api, errText } from '../api.js'
import { me, can } from '../me.js'
import { cityLabel } from '../regions.js'
import { crumb } from '../crumb.js'
import { STATUS, TONE } from '../projects.js'

const route = useRoute(), router = useRouter()
const a = ref(null), err = ref(''), tab = ref('projects')
const drawer = ref(false), danger = reactive({ open: false, busy: false, error: '' })
const rw = computed(() => can('agents', 'rw'))
const brandTab = computed(() => can('brand') && !a.value?.is_direct)
const isPlatform = computed(() => me.value?.caps?.agents?.scope === 'platform')
const mask = (p) => (p && p.length === 11 ? `${p.slice(0, 3)} **** ${p.slice(7)}` : p || '—')
const day = (t) => bjDay(t)   // 北京时间取日期，不截 UTC 字符串
const fmt = (t) => (t ? new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '从未登录')
// 账号页签复用用户与权限的表格：取 /api/admin/users 里挂在本服务商上的授权（角色名取接口 role_name）
// 服务端分页（列表分页规范第 19 项）：/api/admin/users?agent_id= 只回挂在本服务商上的授权，嵌入表每页 10
const users = useServerList({ mode: 'page', pageSize: 10, filters: { agent_id: String(route.params.id) }, fetch: (p) => api.users(p) })
watch(() => route.params.id, (id) => { if (id) users.filters.agent_id = String(id) })
// 项目页签（列表分页规范第 19 项）：详情不再带 stations，改用 /api/admin/projects?agent_id= 服务端分页，搜索发请求，嵌入表每页 10
const projs = useServerList({ mode: 'page', pageSize: 10, debounce: { q: 300 }, filters: { agent_id: String(route.params.id), q: '' }, fetch: (p) => api.projects(p) })
watch(() => route.params.id, (id) => { if (id) Object.assign(projs.filters, { agent_id: String(id), q: '' }) })

async function load() {
  err.value = ''
  try { a.value = await api.agent(route.params.id) } catch (e) { err.value = errText(e); a.value = null }
}
watch(() => route.params.id, (id) => { if (id) { a.value = null; tab.value = 'projects'; load() } }, { immediate: true })
const onSaved = (x) => { a.value = { ...a.value, ...x } }
async function doStatus(confirm) {
  danger.busy = true; danger.error = ''
  try { onSaved(await api.setAgentStatus(a.value.id, a.value.status !== 'active', confirm)); danger.open = false }
  catch (e) { danger.error = errText(e) } finally { danger.busy = false }
}
watch(() => a.value?.name, (n) => { crumb.value = n || '' }, { immediate: true })
onUnmounted(() => { crumb.value = '' })
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="agent-detail">
    <button v-if="isPlatform" type="button" class="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground" @click="router.push('/agents')"><ArrowLeft class="size-4" />服务商</button>
    <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">加载失败：{{ err }}</p>
    <div v-else-if="!a" class="flex flex-col gap-3"><Skeleton class="h-14 w-96 max-w-full" /><Skeleton class="h-64 w-full" /></div>
    <template v-else>
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="flex min-w-0 items-center gap-4">
          <span class="flex size-14 shrink-0 items-center justify-center rounded-xl text-xl font-medium" :class="a.is_direct ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground'">{{ a.name.slice(0, 1) }}</span>
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />{{ a.name }}</h1>
              <Badge variant="outline" class="gap-1.5" data-testid="agent-status"><span class="size-1.5 rounded-full" :class="a.status === 'active' ? 'bg-[var(--ui-success)]' : 'bg-muted-foreground'" />{{ a.status === 'active' ? '启用' : '停用' }}</Badge>
              <Badge v-if="a.is_direct" variant="outline" class="border-primary/40 text-primary">直营</Badge>
            </div>
            <div class="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground">
              <span class="flex items-center gap-1"><MapPin class="size-3.5" />{{ a.region_codes.length ? a.region_codes.map(cityLabel).join('、') : '未设负责区域' }}</span>
              <span v-if="a.contact_name" class="flex items-center gap-1"><User class="size-3.5" />联系人 {{ a.contact_name }} · {{ mask(a.contact_phone) }}</span>
              <span class="flex items-center gap-1"><CalendarDays class="size-3.5" />创建于 {{ day(a.created_at) }}</span>
              <span class="flex items-center gap-0.5"><span class="font-mono" data-testid="header-code">{{ a.code }}</span><CopyCode :value="a.code" /></span>
            </div>
          </div>
        </div>
        <Button v-if="rw" variant="outline" data-testid="detail-edit" @click="drawer = true"><Pencil />编辑</Button>
      </div>

      <Tabs v-model="tab">
        <TabsList class="max-w-full overflow-x-auto">
          <TabsTrigger value="projects" data-testid="tab-projects">项目 <Badge variant="secondary" class="ml-1 px-1.5">{{ a.project_count ?? projs.total ?? '—' }}</Badge></TabsTrigger>
          <TabsTrigger value="users" data-testid="tab-users">账号 <Badge variant="secondary" class="ml-1 px-1.5">{{ a.user_count }}</Badge></TabsTrigger>
          <TabsTrigger value="logs" data-testid="tab-logs">操作日志</TabsTrigger>
          <TabsTrigger v-if="brandTab" value="brand" data-testid="tab-brand">品牌</TabsTrigger>
          <TabsTrigger v-if="rw" value="settings" data-testid="tab-settings">设置</TabsTrigger>
        </TabsList>

        <TabsContent value="projects" class="mt-4 flex flex-col gap-3">
          <div class="relative w-full sm:w-80"><Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" /><Input v-model="projs.filters.q" placeholder="搜索项目、站码或客户…" class="pl-8" data-testid="agent-project-search" /></div>
          <div class="overflow-x-auto rounded-lg border" :class="projs.loading && projs.loaded ? 'opacity-60' : ''">
            <Table>
              <TableHeader><TableRow><TableHead>项目 / 站点</TableHead><TableHead>客户</TableHead><TableHead>状态</TableHead><TableHead>创建时间</TableHead></TableRow></TableHeader>
              <TableBody>
                <template v-if="!projs.loaded && !projs.error"><TableRow v-for="i in 3" :key="i"><TableCell colspan="4"><Skeleton class="h-7 w-full" /></TableCell></TableRow></template>
                <TableRow v-for="s in projs.items" v-else :key="s.id" class="cursor-pointer" :data-testid="`agent-project-${s.code}`" @click="router.push(`/projects/${s.id}`)">
                  <TableCell><div class="font-medium">{{ s.name }}</div><div class="font-mono text-xs text-muted-foreground">{{ s.code }}</div></TableCell>
                  <TableCell><div class="max-w-64 truncate">{{ s.tenant?.name }}</div></TableCell>
                  <TableCell><span class="ac-badge" :data-ac="TONE[s.status]">{{ STATUS[s.status] }}</span></TableCell>
                  <TableCell class="tabular-nums text-muted-foreground">{{ day(s.created_at) }}</TableCell>
                </TableRow>
                <TableRow v-if="(projs.loaded || projs.error) && !projs.items.length"><TableCell colspan="4" class="h-20 text-center text-muted-foreground">{{ projs.error ? `加载失败（${errText(projs.error)}）` : projs.filters.q ? '没有匹配的项目' : '名下还没有项目' }}</TableCell></TableRow>
              </TableBody>
            </Table>
          </div>
          <ListPager :list="projs" embedded />
        </TabsContent>

        <TabsContent value="users" class="mt-4 flex flex-col gap-2">
          <UsersTable v-if="tab === 'users'" :users="users.items" :actions="false" empty="还没有服务商管理员账号" />
          <ListPager v-if="tab === 'users'" :list="users" embedded />
          <p class="text-xs text-muted-foreground">停用、重置密码在「用户与权限」里操作。</p>
        </TabsContent>

        <TabsContent value="logs" class="mt-4"><AuditTable v-if="tab === 'logs'" :params="{ agent_id: a.id }" /></TabsContent>

        <TabsContent v-if="brandTab" value="brand" class="mt-4"><BrandPanel v-if="tab === 'brand'" :agent-id="a.id" /></TabsContent>

        <TabsContent v-if="rw" value="settings" class="mt-4">
          <div class="rounded-lg border border-destructive/40" data-testid="danger-zone">
            <div class="border-b border-destructive/30 px-5 py-3 text-sm font-medium text-destructive">危险区</div>
            <div class="flex flex-wrap items-center justify-between gap-4 px-5 py-4">
              <div class="text-sm">
                <div class="font-medium">{{ a.status === 'active' ? '停用服务商' : '启用服务商' }}</div>
                <p class="mt-1 text-muted-foreground">{{ a.is_direct ? '直营是未归属项目的默认去处，不能停用，编码也不能改。' : a.status === 'active' ? '停用后该服务商的管理员立即退出且无法登录；名下项目不受影响，数据照常采集。' : '启用后该服务商的管理员可重新登录。' }}</p>
              </div>
              <Button v-if="!a.is_direct" :variant="a.status === 'active' ? 'destructive' : 'outline'" data-testid="status-btn" @click="Object.assign(danger, { open: true, error: '' })">{{ a.status === 'active' ? '停用…' : '启用…' }}</Button>
            </div>
          </div>
        </TabsContent>
      </Tabs>

      <AgentDrawer v-model:open="drawer" :agent="a" @saved="onSaved" />
      <ConfirmDanger v-model:open="danger.open" :expect="a.code" :busy="danger.busy" :error="danger.error"
        :title="a.status === 'active' ? `停用「${a.name}」？` : `启用「${a.name}」？`"
        :description="a.status === 'active' ? '停用后该服务商的管理员立即退出且无法登录；名下项目不受影响，数据照常采集。' : '启用后该服务商的管理员可重新登录。'"
        :confirm-text="a.status === 'active' ? '停用' : '启用'" @confirm="doStatus" />
    </template>
  </div>
</template>
