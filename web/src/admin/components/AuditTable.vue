<script setup>
// 操作日志表（GET /api/admin/audit，服务端分页）。动作中文名用后端返回的 action_name（audit.ACTION_LABELS，导出同源）。
// 详情页里：params 例 { agent_id: 2 }，每页 10 条，五列。操作日志页（full）：多出角色 / 项目 / IP 列、行展开看详情、每页条数可选。
import { ref, computed, watch } from 'vue'
import { ChevronLeft, ChevronRight } from '@lucide/vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '../api.js'

const props = defineProps({ params: { type: Object, default: () => ({}) }, pageSize: { type: Number, default: 10 },
  full: Boolean, sizes: { type: Array, default: () => [20, 50, 100] }, stationNames: { type: Object, default: () => ({}) }, showIp: Boolean })
const emit = defineEmits(['loaded'])
const page = ref(1), size = ref(props.pageSize), data = ref(null), err = ref(''), open = ref(new Set())
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total || 0) / size.value)))
const fmt = (t) => (t ? new Date(t).toLocaleString('zh-CN', { hour12: false }) : '')
// 对象列：优先名称，其次登录名 / 编码；都没有时写「代理商 12」这类中文类型 + id，不露 agent #12
const TYPE = { application: '报备单', agent: '代理商', user: '账号', alarm: '告警', station: '项目', settings: '平台设置', audit: '操作日志', grant: '授权', tenant: '客户' }
const ROLE = { platform_admin: '平台管理员', agent_admin: '代理商管理员', tenant_admin: '租户管理员', site_manager: '管理员', operator: '运维员', viewer: '巡查员' }
const d = (it, k) => it.detail?.[k] || it.detail?.after?.[k] || it.detail?.before?.[k]
const target = (it) => it.detail?.station_name || d(it, 'name') || d(it, 'login') || d(it, 'code') || d(it, 'agent_name') ||
  (it.target_type ? `${TYPE[it.target_type] || it.target_type}${it.target_id ? ' ' + it.target_id : ''}` : '—')
const project = (it) => (it.station_id ? props.stationNames[it.station_id] || it.detail?.station_name || `项目 ${it.station_id}` : '—')
const cols = computed(() => (props.full ? 7 + (props.showIp ? 1 : 0) : 5))
const detailText = (it) => (it.detail && Object.keys(it.detail).length ? JSON.stringify(it.detail, null, 2) : '')

async function load() {
  err.value = ''
  try { data.value = await api.audit({ ...props.params, page: page.value, page_size: size.value }) }
  catch (e) { err.value = `操作日志加载失败（${e.message}）`; data.value = { items: [], total: 0 } }
  open.value = new Set(); emit('loaded', data.value)
}
watch(() => JSON.stringify(props.params), () => { if (page.value !== 1) page.value = 1; else load() })
watch([page, size], load, { immediate: true })
watch(size, () => { page.value = 1 })
const toggle = (id) => { if (!props.full) return; const s = new Set(open.value); s.has(id) ? s.delete(id) : s.add(id); open.value = s }
defineExpose({ reload: load })
</script>

<template>
  <div data-testid="audit-table">
    <div v-if="!data" class="flex flex-col gap-2"><Skeleton v-for="i in 4" :key="i" class="h-8 w-full" /></div>
    <template v-else>
      <p v-if="err" class="mb-3 text-sm text-destructive">{{ err }}</p>
      <!-- 操作日志页的手机视图：一条一张卡片，点开看详情 -->
      <div v-if="full" class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="audit-cards">
        <button v-for="it in data.items" :key="it.id" type="button" class="flex flex-col gap-1 p-4 text-left text-sm" :aria-expanded="open.has(it.id)" @click="toggle(it.id)">
          <span class="flex items-baseline justify-between gap-3"><span class="font-medium">{{ it.action_name || it.action }}</span>
            <Badge :variant="it.result === 'ok' ? 'secondary' : 'destructive'">{{ it.result === 'ok' ? '成功' : '失败' }}</Badge></span>
          <span class="text-xs text-muted-foreground">{{ it.actor_name || it.actor_login || '—' }}<template v-if="ROLE[it.actor_role] && it.actor_login !== '刻度云平台运维'">（{{ ROLE[it.actor_role] }}）</template> · {{ target(it) }}</span>
          <span class="text-xs text-muted-foreground tabular-nums">{{ fmt(it.at) }}<template v-if="it.station_id"> · {{ project(it) }}</template></span>
          <pre v-if="open.has(it.id) && detailText(it)" class="mt-1 overflow-x-auto rounded-md bg-muted/50 p-2 font-mono text-xs whitespace-pre-wrap break-all">{{ detailText(it) }}</pre>
        </button>
        <div v-if="!data.items.length" class="p-8 text-center text-sm text-muted-foreground">没有符合条件的记录</div>
      </div>
      <div class="overflow-x-auto rounded-lg border" :class="full && 'hidden md:block'">
        <Table>
          <TableHeader><TableRow>
            <TableHead class="w-44">时间</TableHead><TableHead>操作人</TableHead><TableHead v-if="full">角色</TableHead><TableHead>操作</TableHead><TableHead>对象</TableHead>
            <TableHead v-if="full">项目</TableHead><TableHead v-if="full && showIp">IP</TableHead><TableHead class="w-20 text-right">结果</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            <template v-for="it in data.items" :key="it.id">
              <TableRow :class="full && 'cursor-pointer'" :aria-expanded="full ? open.has(it.id) : undefined" :data-testid="`audit-row-${it.id}`" @click="toggle(it.id)">
                <TableCell class="whitespace-nowrap tabular-nums text-muted-foreground">{{ fmt(it.at) }}</TableCell>
                <TableCell class="whitespace-nowrap">{{ it.actor_name || it.actor_login || '—' }}</TableCell>
                <TableCell v-if="full" class="whitespace-nowrap text-muted-foreground">{{ it.actor_login === '刻度云平台运维' ? '—' : ROLE[it.actor_role] || '—' }}</TableCell>
                <TableCell class="whitespace-nowrap">{{ it.action_name || it.action }}</TableCell>
                <TableCell class="text-muted-foreground">{{ target(it) }}</TableCell>
                <TableCell v-if="full" class="whitespace-nowrap text-muted-foreground">{{ project(it) }}</TableCell>
                <TableCell v-if="full && showIp" class="font-mono text-xs whitespace-nowrap text-muted-foreground">{{ it.ip || '—' }}</TableCell>
                <TableCell class="text-right"><Badge :variant="it.result === 'ok' ? 'secondary' : 'destructive'">{{ it.result === 'ok' ? '成功' : '失败' }}</Badge></TableCell>
              </TableRow>
              <TableRow v-if="full && open.has(it.id)" class="bg-muted/30 hover:bg-muted/30" :data-testid="`audit-detail-${it.id}`">
                <TableCell :colspan="cols" class="py-3">
                  <div class="flex flex-col gap-1 text-xs text-muted-foreground">
                    <span>动作码 <span class="font-mono text-foreground">{{ it.action }}</span><template v-if="it.target_type"> · 对象 <span class="font-mono text-foreground">{{ it.target_type }}{{ it.target_id ? ' ' + it.target_id : '' }}</span></template></span>
                    <pre v-if="detailText(it)" class="mt-1 max-w-3xl overflow-x-auto rounded-md bg-background p-3 font-mono whitespace-pre-wrap break-all text-foreground">{{ detailText(it) }}</pre>
                    <span v-else>没有更多详情</span>
                  </div>
                </TableCell>
              </TableRow>
            </template>
            <TableRow v-if="!data.items.length"><TableCell :colspan="cols" class="h-20 text-center text-muted-foreground">{{ full ? '没有符合条件的记录' : '暂无记录' }}</TableCell></TableRow>
          </TableBody>
        </Table>
      </div>
      <div class="mt-3 flex flex-wrap items-center justify-end gap-2 text-sm text-muted-foreground">
        <span v-if="full" class="mr-auto flex items-center gap-1">每页
          <button v-for="n in sizes" :key="n" type="button" class="rounded px-1.5 py-0.5 tabular-nums hover:text-foreground" :class="size === n && 'bg-muted font-medium text-foreground'" :data-testid="`audit-size-${n}`" @click="size = n">{{ n }}</button>
        </span>
        <span>共 {{ data.total }} 条 · 第 {{ page }} / {{ pages }} 页</span>
        <Button variant="outline" size="icon" class="size-8" aria-label="上一页" :disabled="page <= 1" @click="page--"><ChevronLeft /></Button>
        <Button variant="outline" size="icon" class="size-8" aria-label="下一页" :disabled="page >= pages" @click="page++"><ChevronRight /></Button>
      </div>
    </template>
  </div>
</template>
