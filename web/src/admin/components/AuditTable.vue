<script setup>
// 操作日志表（GET /api/admin/audit，服务端分页）。动作中文名用后端返回的 action_name（audit.ACTION_LABELS，导出同源）。
// 详情页里：params 例 { agent_id: 2 }，每页 10 条，五列（hideActor = 我的账号，四列）。操作日志页（full）：多出角色 / 项目 / IP 列、行展开看详情、每页条数可选。
import { ref, computed, watch } from 'vue'
import { ChevronRight } from '@lucide/vue'
import { useRoute, useRouter } from 'vue-router'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import ListPager from '@/components/list/ListPager.vue'
import { withDaySeparators } from '@/lib/listing.js'
import { useServerList } from '@/lib/useServerList.js'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '../api.js'

const props = defineProps({ params: { type: Object, default: () => ({}) }, pageSize: { type: Number, default: 10 },
  full: Boolean, url: Boolean, hideActor: Boolean, stationNames: { type: Object, default: () => ({}) }, showIp: Boolean })
const emit = defineEmits(['loaded'])
const open = ref(new Set())
const fmt = (t) => (t ? new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '')
// 对象列：优先名称，其次登录名 / 编码；都没有时写「服务商 12」这类中文类型 + id，不露 agent #12
const TYPE = { application: '登记单', agent: '服务商', user: '账号', alarm: '告警', station: '项目', settings: '平台设置', audit: '操作日志', grant: '授权', tenant: '客户' }
const ROLE = { platform_admin: '平台管理员', agent_admin: '服务商管理员', tenant_admin: '租户管理员', site_manager: '管理员', operator: '运维员', viewer: '巡查员' }
const d = (it, k) => it.detail?.[k] || it.detail?.after?.[k] || it.detail?.before?.[k]
// 登录类的对象是账号 id（「账号 12」没人认得）：写登录名；平台操作人脱敏过的用脱敏后的
const authName = (it) => (it.action?.startsWith('auth.') ? (it.actor_login === '刻度云平台运维' ? '' : it.detail?.login) || it.actor_login : '')
const target = (it) => authName(it) || it.detail?.station_name || (it.target_type === 'station' && props.stationNames[it.target_id]) || d(it, 'name') || d(it, 'login') || d(it, 'code') || d(it, 'agent_name') ||
  (it.target_type ? `${TYPE[it.target_type] || it.target_type}${it.target_id ? ' ' + it.target_id : ''}` : '—')
const project = (it) => (it.station_id && !(it.target_type === 'station' && String(it.target_id) === String(it.station_id)) ? props.stationNames[it.station_id] || it.detail?.station_name || `项目 ${it.station_id}` : '—')
const cols = computed(() => (props.full ? 8 + (props.showIp ? 1 : 0) : props.hideActor ? 4 : 5))
// 客户侧展开：详情按中文键值列出，不给原始 JSON 和动作码 / 对象 ID
const KEY = { station_name: '项目', name: '名称', login: '登录名', role: '角色', display_name: '姓名', end_date: '到期日', ends_on: '到期日', from_ends_on: '原到期日', license_ends_on: '许可到期日', starts_on: '开始日', start_date: '开始日', months: '续费月数',
  expires_at: '授权到期', reason: '原因', note: '备注', before: '修改前', after: '修改后', count: '数量', rows: '行数', phone: '电话', code: '编码' }
const kv = (it) => Object.entries(it.detail || {}).filter(([, v]) => v !== null && v !== '' && typeof v !== 'object' || (v && typeof v === 'object' && Object.keys(v).length))
  .map(([k, v]) => [KEY[k] || k, typeof v === 'object' ? Object.entries(v).map(([a, b]) => `${KEY[a] || a}：${b}`).join('，') : ROLE[v] || String(v)])
const who = (it) => (it.actor_name || it.actor_login || '—') + (ROLE[it.actor_role] && it.actor_login !== '刻度云平台运维' ? `（${ROLE[it.actor_role]}）` : '')
const detailText = (it) => (it.detail && Object.keys(it.detail).length ? JSON.stringify(it.detail, null, 2) : '')

// 游标分页（列表分页规范 §4、§7）：筛选由父组件经 params 传入，进请求不在前端过滤；params 变化 → 回第一页（anchor 保留）。
// full + url：操作日志页顶层，sort / anchor / page_size 写地址栏；详情页里的嵌入表（服务商 / 项目详情、我的账号）不写地址栏。
const list = useServerList({
  fetch: (p, { signal }) => api.audit({ ...props.params, ...p }, { signal }),
  mode: 'cursor', sort: '-at', pageSize: props.pageSize, timeSort: { desc: '-at', asc: 'at' },
  url: props.url, router: props.url ? useRouter() : null, route: props.url ? useRoute() : null,
})
// 错误提示跟 useServerList 的 error 走：只认最后一次请求，晚到的旧请求失败不会显示
const err = computed(() => (list.error ? `操作日志加载失败（${list.error.message}）` : ''))
const data = computed(() => (list.loaded || list.error ? { items: list.items, total: list.total } : null))
const rows = computed(() => (list.ascending ? withDaySeparators(list.items, 'at') : list.items.map((row) => ({ row }))))
watch(() => JSON.stringify(props.params), () => list.first())
watch(() => list.items, () => { open.value = new Set(); emit('loaded', { items: list.items, total: list.total }) })
const toggle = (id) => { if (!props.full) return; const s = new Set(open.value); s.has(id) ? s.delete(id) : s.add(id); open.value = s }
defineExpose({ reload: () => list.first(), list })
</script>

<template>
  <div data-testid="audit-table">
    <div v-if="!data" class="flex flex-col gap-2"><Skeleton v-for="i in 4" :key="i" class="h-8 w-full" /></div>
    <template v-else>
      <p v-if="err" class="mb-3 text-sm text-destructive">{{ err }}</p>
      <!-- 操作日志页的手机视图：一条一张卡片，点开看详情 -->
      <div v-if="full" class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="audit-cards">
        <template v-for="({ day, row: it }, i) in rows" :key="day ? 'd' + day + i : it.id">
        <div v-if="day" class="bg-muted/40 px-4 py-1.5 text-xs font-medium text-muted-foreground tabular-nums" data-testid="audit-day">{{ day }}</div>
        <button v-else type="button" class="flex flex-col gap-1 p-4 text-left text-sm" :aria-expanded="open.has(it.id)" @click="toggle(it.id)">
          <span class="flex items-baseline justify-between gap-3"><span class="flex items-center gap-1 font-medium"><ChevronRight class="size-3.5 shrink-0 text-muted-foreground transition-transform" :class="open.has(it.id) && 'rotate-90'" />{{ it.action_name || it.action }}</span>
            <span class="ac-badge" :data-ac="it.result === 'ok' ? 'success' : 'destructive'">{{ it.result === 'ok' ? '成功' : '失败' }}</span></span>
          <span class="text-xs text-muted-foreground">{{ [who(it), target(it)].join(' · ') }}</span>
          <span class="text-xs text-muted-foreground tabular-nums">{{ [fmt(it.at), project(it) !== '—' ? project(it) : ''].filter(Boolean).join(' · ') }}</span>
          <template v-if="open.has(it.id)">
            <span v-if="showIp" class="mt-1 text-xs text-muted-foreground">动作码 <span class="font-mono text-foreground">{{ it.action }}</span><template v-if="it.ip"> · IP <span class="font-mono">{{ it.ip }}</span></template></span>
            <pre v-if="showIp && detailText(it)" class="mt-1 overflow-x-auto rounded-md border bg-muted/40 p-2 font-mono text-xs whitespace-pre-wrap break-all">{{ detailText(it) }}</pre>
            <dl v-else-if="kv(it).length" class="mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs"><template v-for="[k, v] in kv(it)" :key="k"><dt class="text-muted-foreground">{{ k }}</dt><dd class="break-all">{{ v }}</dd></template></dl>
            <span v-else class="mt-1 text-xs text-muted-foreground">没有更多详情</span>
          </template>
        </button>
        </template>
        <div v-if="!data.items.length" class="p-8 text-center text-sm text-muted-foreground">没有符合条件的记录</div>
      </div>
      <div class="overflow-x-auto rounded-lg border transition-opacity" :class="[full && 'hidden md:block', list.loading && 'opacity-60']">
        <Table>
          <TableHeader><TableRow>
            <TableHead v-if="full" class="w-8 pr-0"><span class="sr-only">展开</span></TableHead><TableHead class="w-44">时间</TableHead><TableHead v-if="!hideActor">操作人</TableHead><TableHead v-if="full">角色</TableHead><TableHead>操作</TableHead><TableHead>对象</TableHead>
            <TableHead v-if="full">项目</TableHead><TableHead v-if="full && showIp">IP</TableHead><TableHead class="w-20 text-right">结果</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            <template v-for="({ day, row: it }, i) in rows" :key="day ? 'd' + day + i : it.id">
              <TableRow v-if="day" class="bg-muted/40 hover:bg-muted/40" data-testid="audit-day"><TableCell :colspan="cols" class="py-1.5 text-xs font-medium text-muted-foreground tabular-nums">{{ day }}</TableCell></TableRow>
              <template v-else>
              <TableRow :class="full && 'cursor-pointer'" :aria-expanded="full ? open.has(it.id) : undefined" :data-testid="`audit-row-${it.id}`" @click="toggle(it.id)">
                <TableCell v-if="full" class="w-8 pr-0"><ChevronRight class="size-4 text-muted-foreground transition-transform" :class="open.has(it.id) && 'rotate-90'" /></TableCell>
                <TableCell class="whitespace-nowrap tabular-nums">{{ fmt(it.at) }}</TableCell>
                <TableCell v-if="!hideActor" class="whitespace-nowrap">{{ it.actor_name || it.actor_login || '—' }}</TableCell>
                <TableCell v-if="full" class="whitespace-nowrap text-muted-foreground">{{ it.actor_login === '刻度云平台运维' ? '—' : ROLE[it.actor_role] || '—' }}</TableCell>
                <TableCell class="whitespace-nowrap">{{ it.action_name || it.action }}</TableCell>
                <TableCell class="text-muted-foreground">{{ target(it) }}</TableCell>
                <TableCell v-if="full" class="whitespace-nowrap text-muted-foreground">{{ project(it) }}</TableCell>
                <TableCell v-if="full && showIp" class="font-mono text-xs whitespace-nowrap text-muted-foreground">{{ it.ip || '—' }}</TableCell>
                <TableCell class="text-right"><span class="ac-badge" :data-ac="it.result === 'ok' ? 'success' : 'destructive'">{{ it.result === 'ok' ? '成功' : '失败' }}</span></TableCell>
              </TableRow>
              <TableRow v-if="full && open.has(it.id)" class="bg-muted/30 hover:bg-muted/30" :data-testid="`audit-detail-${it.id}`">
                <TableCell :colspan="cols" class="py-3">
                  <div class="flex flex-col gap-1 text-xs text-muted-foreground">
                    <span v-if="showIp">动作码 <span class="font-mono text-foreground">{{ it.action }}</span><template v-if="it.target_type"> · 对象 <span class="font-mono text-foreground">{{ it.target_type }}{{ it.target_id ? ' ' + it.target_id : '' }}</span></template></span>
                    <pre v-if="showIp && detailText(it)" class="mt-1 max-w-3xl overflow-x-auto rounded-md border bg-background p-3 font-mono whitespace-pre-wrap break-all text-foreground">{{ detailText(it) }}</pre>
                    <dl v-else-if="!showIp && kv(it).length" class="grid max-w-3xl grid-cols-[auto_1fr] gap-x-4 gap-y-1"><template v-for="[k, v] in kv(it)" :key="k"><dt>{{ k }}</dt><dd class="break-all text-foreground">{{ v }}</dd></template></dl>
                    <span v-else>没有更多详情</span>
                  </div>
                </TableCell>
              </TableRow>
              </template>
            </template>
            <TableRow v-if="!data.items.length"><TableCell :colspan="cols" class="h-20 text-center text-muted-foreground">{{ full ? '没有符合条件的记录' : '暂无记录' }}</TableCell></TableRow>
          </TableBody>
        </Table>
      </div>
      <ListPager :list="list" :embedded="!full" class="mt-3" />
    </template>
  </div>
</template>
