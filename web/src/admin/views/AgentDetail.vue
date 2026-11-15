<script setup>
// 代理商详情：头部 + 页签（项目 / 账号 / 操作日志 / 设置）。设置页签（危险区：停用 / 启用）只对 can('agents','rw') 显示。
// 一期不做「以代理商视角查看」、许可列、配额。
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
import AuditTable from '../components/AuditTable.vue'
import { api, errText } from '../api.js'
import { me, can } from '../me.js'
import { cityLabel } from '../regions.js'
import { crumb } from '../crumb.js'

const route = useRoute(), router = useRouter()
const a = ref(null), err = ref(''), tab = ref('projects'), sq = ref('')
const drawer = ref(false), danger = reactive({ open: false, busy: false, error: '' })
const rw = computed(() => can('agents', 'rw'))
const isPlatform = computed(() => me.value?.caps?.agents?.scope === 'platform')
const mask = (p) => (p && p.length === 11 ? `${p.slice(0, 3)} **** ${p.slice(7)}` : p || '—')
const day = (t) => (t ? t.slice(0, 10) : '—')
const fmt = (t) => (t ? new Date(t).toLocaleString('zh-CN', { hour12: false }) : '从未登录')
const stations = computed(() => { const k = sq.value.trim().toLowerCase(); return (a.value?.stations || []).filter((s) => !k || [s.name, s.code, s.tenant].some((v) => (v || '').toLowerCase().includes(k))) })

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
    <button v-if="isPlatform" type="button" class="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground" @click="router.push('/agents')"><ArrowLeft class="size-4" />代理商</button>
    <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">加载失败：{{ err }}</p>
    <div v-else-if="!a" class="flex flex-col gap-3"><Skeleton class="h-14 w-96 max-w-full" /><Skeleton class="h-64 w-full" /></div>
    <template v-else>
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="flex min-w-0 items-center gap-4">
          <span class="flex size-14 shrink-0 items-center justify-center rounded-xl text-xl font-medium" :class="a.is_direct ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground'">{{ a.name.slice(0, 1) }}</span>
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <h1 class="text-2xl font-semibold tracking-tight">{{ a.name }}</h1>
              <Badge variant="outline" class="gap-1.5" data-testid="agent-status"><span class="size-1.5 rounded-full" :class="a.status === 'active' ? 'bg-[var(--ui-success)]' : 'bg-muted-foreground'" />{{ a.status === 'active' ? '启用' : '停用' }}</Badge>
              <Badge v-if="a.is_direct" variant="outline" class="border-primary/40 text-primary">直营</Badge>
            </div>
            <div class="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground">
              <span class="flex items-center gap-1"><MapPin class="size-3.5" />{{ a.region_codes.length ? a.region_codes.map(cityLabel).join('、') : '未设负责区域' }}</span>
              <span v-if="a.contact_name" class="flex items-center gap-1"><User class="size-3.5" />联系人 {{ a.contact_name }} · {{ mask(a.contact_phone) }}</span>
              <span class="flex items-center gap-1"><CalendarDays class="size-3.5" />创建于 {{ day(a.created_at) }}</span>
              <span class="font-mono">{{ a.code }}</span>
            </div>
          </div>
        </div>
        <Button v-if="rw" variant="outline" data-testid="detail-edit" @click="drawer = true"><Pencil />编辑</Button>
      </div>

      <Tabs v-model="tab">
        <TabsList class="max-w-full overflow-x-auto">
          <TabsTrigger value="projects" data-testid="tab-projects">项目 <Badge variant="secondary" class="ml-1 px-1.5">{{ a.stations.length }}</Badge></TabsTrigger>
          <TabsTrigger value="users" data-testid="tab-users">账号 <Badge variant="secondary" class="ml-1 px-1.5">{{ a.users.length }}</Badge></TabsTrigger>
          <TabsTrigger value="logs" data-testid="tab-logs">操作日志</TabsTrigger>
          <TabsTrigger v-if="rw" value="settings" data-testid="tab-settings">设置</TabsTrigger>
        </TabsList>

        <TabsContent value="projects" class="mt-4 flex flex-col gap-3">
          <div class="relative w-full sm:w-80"><Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" /><Input v-model="sq" placeholder="搜索项目…" class="pl-8" /></div>
          <div class="overflow-x-auto rounded-lg border">
            <Table>
              <TableHeader><TableRow><TableHead>项目 / 站点</TableHead><TableHead>客户</TableHead><TableHead>组织</TableHead><TableHead>挂入时间</TableHead></TableRow></TableHeader>
              <TableBody>
                <TableRow v-for="s in stations" :key="s.id">
                  <TableCell><div class="font-medium">{{ s.name }}</div><div class="font-mono text-xs text-muted-foreground">{{ s.code }}</div></TableCell>
                  <TableCell>{{ s.tenant }}</TableCell>
                  <TableCell class="text-muted-foreground">{{ s.org_unit }}</TableCell>
                  <TableCell class="tabular-nums text-muted-foreground">{{ day(s.created_at) }}</TableCell>
                </TableRow>
                <TableRow v-if="!stations.length"><TableCell colspan="4" class="h-20 text-center text-muted-foreground">{{ sq ? '没有匹配的项目' : '名下还没有项目' }}</TableCell></TableRow>
              </TableBody>
            </Table>
          </div>
        </TabsContent>

        <TabsContent value="users" class="mt-4">
          <div class="overflow-x-auto rounded-lg border">
            <Table>
              <TableHeader><TableRow><TableHead>账号</TableHead><TableHead>角色</TableHead><TableHead>状态</TableHead><TableHead>最近登录</TableHead></TableRow></TableHeader>
              <TableBody>
                <TableRow v-for="u in a.users" :key="u.id">
                  <TableCell><div class="font-medium">{{ u.display_name }}</div><div class="font-mono text-xs text-muted-foreground">{{ u.login }}</div></TableCell>
                  <TableCell>代理商管理员</TableCell>
                  <TableCell><Badge :variant="u.status === 'active' ? 'secondary' : 'outline'">{{ u.status === 'active' ? '正常' : '停用' }}</Badge></TableCell>
                  <TableCell class="tabular-nums text-muted-foreground">{{ fmt(u.last_login_at) }}</TableCell>
                </TableRow>
                <TableRow v-if="!a.users.length"><TableCell colspan="4" class="h-20 text-center text-muted-foreground">还没有代理商管理员账号</TableCell></TableRow>
              </TableBody>
            </Table>
          </div>
        </TabsContent>

        <TabsContent value="logs" class="mt-4"><AuditTable v-if="tab === 'logs'" :params="{ agent_id: a.id }" /></TabsContent>

        <TabsContent v-if="rw" value="settings" class="mt-4">
          <div class="rounded-lg border border-destructive/40" data-testid="danger-zone">
            <div class="border-b border-destructive/30 px-5 py-3 text-sm font-medium text-destructive">危险区</div>
            <div class="flex flex-wrap items-center justify-between gap-4 px-5 py-4">
              <div class="text-sm">
                <div class="font-medium">{{ a.status === 'active' ? '停用代理商' : '启用代理商' }}</div>
                <p class="mt-1 text-muted-foreground">{{ a.is_direct ? '直营是未归属项目的默认去处，不能停用，编码也不能改。' : a.status === 'active' ? '停用后该代理商的管理员立即退出且无法登录；名下项目不受影响，数据照常采集。' : '启用后该代理商的管理员可重新登录。' }}</p>
              </div>
              <Button v-if="!a.is_direct" :variant="a.status === 'active' ? 'destructive' : 'outline'" data-testid="status-btn" @click="Object.assign(danger, { open: true, error: '' })">{{ a.status === 'active' ? '停用…' : '启用…' }}</Button>
            </div>
          </div>
        </TabsContent>
      </Tabs>

      <AgentDrawer v-model:open="drawer" :agent="a" @saved="onSaved" />
      <ConfirmDanger v-model:open="danger.open" :expect="a.code" :busy="danger.busy" :error="danger.error"
        :title="a.status === 'active' ? `停用「${a.name}」？` : `启用「${a.name}」？`"
        :description="a.status === 'active' ? '停用后该代理商的管理员立即退出且无法登录；名下项目不受影响，数据照常采集。' : '启用后该代理商的管理员可重新登录。'"
        :confirm-text="a.status === 'active' ? '停用' : '启用'" @confirm="doStatus" />
    </template>
  </div>
</template>
