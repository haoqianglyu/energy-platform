<script setup>
// 项目详情：头部 + 页签（基本信息 / 设备配置 / 账号 / 操作日志 / 设置）。账号、操作日志复用 UsersTable / AuditTable。
// 设置（危险区：换服务商）只给平台管理员。客户侧看不到登记单、服务商编码和换服务商（接口已裁字段）。
// 孪生图页签（组态孪生图 PR-6）：状态、预览、问题清单、版本记录、发布 / 回滚 / 撤回、导入导出（TwinTab）。
// 用电分类页签（P1-14）只在 features.energy_config 开时给平台 / 服务商侧（energy.js canSeeEnergy）。
// 头部下面是项目阶段条（P1-08，StageBar）：标记已签合同 / 已交付后重取项目（许可、阶段字段一起刷新）；重取失败只提示「刷新失败」，不清掉详情。
import { bjDay } from '@/format.js'
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, watch, onUnmounted, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, MapPin, Building2, CalendarDays, ArrowUpRight, Eye } from '@lucide/vue'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Input } from '@/components/ui/input'
import ConfirmDanger from '../components/ConfirmDanger.vue'
import CopyCode from '../components/CopyCode.vue'
import AuditTable from '../components/AuditTable.vue'
import UsersTable from '../components/UsersTable.vue'
import { useServerList } from '@/lib/useServerList.js'
import { patchQuery, queryBusy } from '@/lib/queryChain.js'
import ListPager from '@/components/list/ListPager.vue'
import ProjectFlags from '../components/ProjectFlags.vue'
import ChangeAgentDialog from '../components/ChangeAgentDialog.vue'
import AddressDialog from '../components/AddressDialog.vue'
import RenameDialog from '../components/RenameDialog.vue'
import LicenseCard from '../components/LicenseCard.vue'
import StageBar from '../components/StageBar.vue'
import DeviceConfigTab from '../components/DeviceConfigTab.vue'
import { canSeeDevcfg } from '../devcfg.js'
import EnergyTab from '../components/EnergyTab.vue'
import { canSeeEnergy } from '../energy.js'
import AutomationTab from '../components/automation/AutomationTab.vue'
import { canSeeAutomation } from '../automation.js'
const TwinTab = defineAsyncComponent(() => import('../components/TwinTab.vue'))   // 孪生图组件（2D 图元）单独分包，打开页签才加载
import { canSeeTwin } from '../twin.js'
import { refreshPending } from '../pending.js'
import { api, errText } from '../api.js'
import { me, can } from '../me.js'
import { cityLabel } from '../regions.js'
import { crumb } from '../crumb.js'
import { STATUS, dot } from '../projects.js'

const route = useRoute(), router = useRouter()
const devcfg = computed(() => canSeeDevcfg(me.value))   // 客户侧看不到设备配置（接口 403）
const energy = computed(() => canSeeEnergy(me.value))   // 用电分类（P1-14）：ENERGY_CONFIG 开、平台 / 服务商侧
const rules = computed(() => canSeeAutomation(me.value))   // 自动化（自动化 A 期 R6）：AUTOMATION_RULES 开才有；客户侧只读
const platform = computed(() => me.value?.caps?.projects?.scope === 'platform')
// 页签记在地址栏 ?tab=（P1-10）：从设备配置点资产编码进硬件详情、再「返回」时回到同一个页签。
// 只认当前账号看得见的页签（别人分享的 ?tab=devcfg 到客户侧账号这里回落基本信息，也不去拉看不见的数据）
const twin = computed(() => !!me.value && canSeeTwin()), twinCount = ref(null)   // 孪生图（组态孪生图 PR-6）：caps.twin_layout 不是 none；角标 = 打开页签后的错误 + 提醒条数（有错误红、只有提醒琥珀）
const TABS = computed(() => ['info', ...(devcfg.value ? ['devcfg'] : []), ...(twin.value ? ['twin'] : []), ...(rules.value ? ['automation'] : []), ...(energy.value ? ['energy'] : []), ...(can('users') ? ['users'] : []), ...(can('audit') ? ['logs'] : []),
  ...(platform.value && can('projects', 'rw') ? ['settings'] : [])])
const qTab = () => (TABS.value.includes(route.query.tab) ? route.query.tab : 'info')
const DEVCFG_KEYS = ['gw', 'dst', 'q', 'page']   // 设备配置页签自己的地址栏参数，切走页签时一起清掉
const p = ref(null), err = ref(''), tab = ref(qTab()), change = ref(false), users = ref(null)
const inner = computed(() => ['platform', 'agent'].includes(me.value?.caps?.projects?.scope))
// 修改地址、修改名称（同一套权限）：开关 ADMIN_STATION_ADDRESS_EDIT 开（features.station_address_edit），平台 / 本服务商管理员（后端再按站判）
const addrEdit = computed(() => !!me.value?.features?.station_address_edit && inner.value && can('projects', 'rw')), addrOpen = ref(false), nameOpen = ref(false)
const mask = (s) => (s && s.length === 11 ? `${s.slice(0, 3)} **** ${s.slice(7)}` : s || '—')
const retEdit = ref(false), retDays = ref(90), retAsk = ref(false), retBusy = ref(false), retErr = ref('')
const retOk = computed(() => Number.isInteger(+retDays.value) && +retDays.value >= 90 && +retDays.value <= 3650 && +retDays.value !== p.value?.retention_days)
function retStart() { retDays.value = p.value.retention_days; retErr.value = ''; retEdit.value = true }
async function retSave(confirm) {
  retBusy.value = true; retErr.value = ''
  try { p.value = await api.setRetention(p.value.id, +retDays.value, confirm); retAsk.value = false; retEdit.value = false } catch (e) { retErr.value = errText(e) } finally { retBusy.value = false }
}
const day = (t) => bjDay(t)   // 北京时间取日期，不截 UTC 字符串
async function load() { err.value = ''; try { p.value = await api.project(route.params.id) } catch (e) { err.value = errText(e); p.value = null } }
// 阶段条标记后 / 409 冲突后重取：失败时保留当前详情和打开着的对话框，只在阶段条下面提示一句（不像首次加载那样整页换成报错）
const refreshErr = ref('')
async function refresh() {
  const id = route.params.id
  refreshErr.value = ''
  try { const x = await api.project(id); if (id === route.params.id) p.value = x } catch (e) { if (id === route.params.id) refreshErr.value = `刷新失败（${errText(e)}），页面上可能还是旧状态，请稍后刷新本页` }
}
// 换项目：页签不在这里硬置回 info（P1-08 原写法），交给下面「地址栏 → 页面」按新地址的 ?tab= 定——新地址没带 tab 就是基本信息，
// 带了（前进 / 后退回来）就回到那个页签；两处都写 tab 会互相打架，还会把地址里的 ?tab= 冲掉
watch(() => route.params.id, (id) => { if (id) { p.value = null; users.value = null; twinCount.value = null; refreshErr.value = ''; load() } }, { immediate: true })
// 页面 → 地址栏：走全页共用的写入链（lib/queryChain.js），和设备配置的 ?gw= 等同一 tick 写也不会互相冲掉
watch(tab, (t) => { if (!route.params.id || (route.query.tab || 'info') === t) return
  patchQuery(router, { tab: t === 'info' ? '' : t, ...(t === 'devcfg' ? {} : Object.fromEntries(DEVCFG_KEYS.map((k) => [k, '']))) }) })
// 地址栏 → 页面：浏览器前进 / 后退、换项目、地址里是看不见的页签时跟着改；自己的写入还没落地时不回读（不然会被旧地址拉回去）
watch(() => [route.params.id, route.query.tab, TABS.value.join()], () => {
  if (!route.params.id || queryBusy(router)) return
  const t = qTab()
  if (tab.value !== t) tab.value = t
  else if (route.query.tab != null && route.query.tab !== t) patchQuery(router, { tab: t === 'info' ? '' : t })   // 地址里的坏值 / 看不见的页签改成实际显示的
}, { immediate: true })
// 账号页签：/api/admin/users?station_id= 服务端分页（只回这个站上的授权），嵌入表每页 10；切到页签才开始取
const ulist = useServerList({ mode: 'page', pageSize: 10, filters: { station_id: '' }, fetch: (q) => (q.station_id ? api.users(q) : Promise.resolve({ items: [], page: 1, page_size: 10, total: 0 })) })
watch([tab, p], ([t]) => { if (t === 'users' && p.value && can('users')) { users.value = true; ulist.filters.station_id = String(p.value.id) } })
watch(() => p.value?.name, (n) => { crumb.value = n || '' }, { immediate: true })
onUnmounted(() => { crumb.value = '' })
const info = computed(() => {
  const x = p.value; if (!x) return []
  return [['项目名称', x.name, 'name'], ['客户', x.tenant.name], ['地址', x.address || '—', 'addr'], ['站房类型', x.station_type_name || '—'], ['站码', x.code, 'mono'],
    [inner.value ? '所属服务商' : '服务商', x.agent.name],
    ...(x.agent.contact_name ? [['服务商联系人', `${x.agent.contact_name} · ${inner.value ? x.agent.contact_phone : mask(x.agent.contact_phone)}`]] : inner.value ? [['服务商联系人', '—']] : []),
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
            <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />{{ p.name }}</h1>
            <Badge variant="outline" class="gap-1.5" data-testid="project-status" title="运行状态"><span class="size-1.5 rounded-full" :class="dot[p.status]" />{{ STATUS[p.status] }}</Badge>
            <Badge v-if="!can('projects', 'rw') || !inner" variant="outline" class="gap-1 text-muted-foreground"><Eye class="size-3" />只读</Badge>
          </div>
          <div class="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground">
            <span class="flex items-center gap-1"><Building2 class="size-3.5" />{{ p.tenant.name }}</span>
            <span v-if="p.address" class="flex items-center gap-1"><MapPin class="size-3.5" />{{ p.address }}</span>
            <span v-if="p.created_at" class="flex items-center gap-1"><CalendarDays class="size-3.5" />创建于 {{ day(p.created_at) }}</span>
            <span class="flex items-center gap-0.5"><span class="font-mono" data-testid="header-code">{{ p.code }}</span><CopyCode :value="p.code" label="站码" /></span>
          </div>
        </div>
      </div>
      <StageBar v-if="p.stage" :project="p" @changed="refresh(); refreshPending()" />
      <p v-if="refreshErr" role="status" class="-mt-3 text-xs text-destructive" data-testid="stage-refresh-err">{{ refreshErr }}</p>

      <Tabs v-model="tab">
        <TabsList class="max-w-full overflow-x-auto">
          <TabsTrigger value="info" data-testid="tab-info">基本信息</TabsTrigger>
          <TabsTrigger v-if="devcfg" value="devcfg" data-testid="tab-devcfg">设备配置</TabsTrigger>
          <TabsTrigger v-if="twin" value="twin" data-testid="tab-twin">孪生图<span v-if="twinCount?.error || twinCount?.warn" class="ml-1 rounded-full px-1.5 text-[11px]" :class="twinCount.error ? 'bg-destructive/15 text-destructive' : 'bg-warning/20 text-warning-ink'" data-testid="tab-twin-count">{{ twinCount.error + twinCount.warn }}</span></TabsTrigger>
          <TabsTrigger v-if="rules" value="automation" data-testid="tab-automation">自动化</TabsTrigger>
          <TabsTrigger v-if="energy" value="energy" data-testid="tab-energy">用电分类</TabsTrigger>
          <TabsTrigger v-if="can('users')" value="users" data-testid="tab-users">账号</TabsTrigger>
          <TabsTrigger v-if="can('audit')" value="logs" data-testid="tab-logs">操作日志</TabsTrigger>
          <TabsTrigger v-if="platform && can('projects', 'rw')" value="settings" data-testid="tab-settings">设置</TabsTrigger>
        </TabsList>

        <TabsContent value="info" class="mt-4 grid gap-4 data-[state=inactive]:hidden lg:grid-cols-[minmax(0,1fr)_22rem]">
          <dl class="grid grid-cols-[7rem_1fr] gap-x-4 gap-y-3 rounded-lg border p-5 text-sm">
            <template v-for="[k, v, m] in info" :key="k"><dt class="text-muted-foreground">{{ k }}</dt><dd class="min-w-0 break-words" :class="m === 'mono' && 'font-mono'">{{ v }}<Button v-if="m === 'addr' && addrEdit" variant="link" size="sm" class="ml-2 h-auto p-0 align-baseline" data-testid="address-edit" @click="addrOpen = true">修改地址</Button><Button v-if="m === 'name' && addrEdit" variant="link" size="sm" class="ml-2 h-auto p-0 align-baseline" data-testid="name-edit" @click="nameOpen = true">修改名称</Button></dd></template>
            <dt class="text-muted-foreground">数据保留</dt>
            <dd class="min-w-0" data-testid="retention">
              <div v-if="!retEdit" class="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span>原始数据保留 <span class="tabular-nums">{{ p.retention_days ?? 90 }}</span> 天</span>
                <Button v-if="platform" variant="link" size="sm" class="h-auto p-0" data-testid="retention-edit" @click="retStart">修改</Button>
              </div>
              <form v-else class="flex flex-wrap items-center gap-2" @submit.prevent="retOk && (retAsk = true)">
                <Input v-model="retDays" type="number" min="90" max="3650" step="1" class="h-8 w-24 tabular-nums" aria-label="保留天数" data-testid="retention-input" />
                <span class="text-muted-foreground">天</span>
                <Button size="sm" class="h-8" type="submit" :disabled="!retOk" data-testid="retention-save">保存</Button>
                <Button size="sm" variant="ghost" class="h-8" type="button" @click="retEdit = false">取消</Button>
                <span v-if="+retDays < 90" class="w-full text-xs text-destructive">不能少于 90 天</span>
              </form>
              <p class="mt-1 text-xs text-muted-foreground">按客户「{{ p.tenant.name }}」设置，对其名下全部项目生效。当前全平台统一 90 天，此配置在按客户清理任务上线后生效。</p>
            </dd>
          </dl>
          <ConfirmDanger v-model:open="retAsk" :title="`把原始数据保留改为 ${retDays} 天？`" :description="`客户「${p.tenant.name}」名下全部项目一起改，会记一条操作日志。`"
            :expect="p.code" expect-label="站码" confirm-text="确认修改" :busy="retBusy" :error="retErr" @confirm="retSave" />
          <div class="flex flex-col gap-4">
          <LicenseCard v-if="can('licenses')" :key="p.stage" :project="p" @changed="(l) => { p = { ...p, license: l }; refreshPending() }" />
          <div v-if="p.application" class="flex flex-col gap-2 rounded-lg border p-5 text-sm" data-testid="project-application">
            <div class="font-medium">登记单 #{{ p.application.id }}</div>
            <p class="text-muted-foreground">{{ p.application.submitted_by_login }} 于 {{ day(p.application.created_at) }} 提交，{{ day(p.application.reviewed_at) }} 通过。</p>
            <ProjectFlags :flags="p.application.flags" />
            <p v-if="p.application.review_comment" class="text-muted-foreground">意见：{{ p.application.review_comment }}</p>
            <Button variant="outline" size="sm" class="mt-1 w-fit" @click="router.push({ path: '/projects/applications', query: { id: p.application.id } })">查看登记单<ArrowUpRight /></Button>
          </div>
          </div>
        </TabsContent>

        <TabsContent v-if="devcfg" value="devcfg" class="mt-4"><DeviceConfigTab v-if="tab === 'devcfg'" :project="p" /></TabsContent>

        <TabsContent v-if="twin" value="twin" class="mt-4"><TwinTab v-if="tab === 'twin'" :project="p" :devcfg="devcfg" @count="(n) => (twinCount = n)" @goto="(t) => (tab = t)" /></TabsContent>

        <TabsContent v-if="rules" value="automation" class="mt-4"><AutomationTab v-if="tab === 'automation'" :key="p.id" :project="p" /></TabsContent>

        <TabsContent v-if="energy" value="energy" class="mt-4"><EnergyTab v-if="tab === 'energy'" :project="p" /></TabsContent>

        <TabsContent v-if="can('users')" value="users" class="mt-4 flex flex-col gap-2 data-[state=inactive]:hidden">
          <UsersTable v-if="users" :users="ulist.items" :actions="false" empty="这个项目还没有客户账号" />
          <ListPager v-if="users" :list="ulist" embedded />
          <Skeleton v-else class="h-32 w-full" />
          <p class="text-xs text-muted-foreground">开账号、撤销授权在「用户与权限」里操作。</p>
        </TabsContent>

        <TabsContent v-if="can('audit')" value="logs" class="mt-4"><AuditTable v-if="tab === 'logs'" :params="{ station_id: p.id }" /></TabsContent>

        <TabsContent v-if="platform" value="settings" class="mt-4">
          <div class="rounded-lg border border-destructive/40" data-testid="danger-zone">
            <div class="border-b border-destructive/30 px-5 py-3 text-sm font-medium text-destructive">危险区</div>
            <div class="flex flex-wrap items-center justify-between gap-4 px-5 py-4">
              <div class="text-sm">
                <div class="font-medium">换服务商</div>
                <p class="mt-1 text-muted-foreground">现在属于 {{ p.agent.name }}。换完原服务商的管理员立即看不到这个项目；客户账号和数据不变。</p>
              </div>
              <Button variant="destructive" data-testid="change-agent-btn" @click="change = true">换服务商…</Button>
            </div>
          </div>
        </TabsContent>
      </Tabs>
      <ChangeAgentDialog v-model:open="change" :project="p" @saved="(x) => (p = { ...p, ...x })" />
      <RenameDialog v-if="addrEdit" v-model:open="nameOpen" :project="p" @saved="(x) => { if (x.id === p.id) p = { ...p, ...x } }" />
      <AddressDialog v-if="addrEdit" v-model:open="addrOpen" :project="p" @saved="(x) => (p = { ...p, ...x })" />
    </template>
  </div>
</template>
