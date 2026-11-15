<script setup>
// 操作日志表（GET /api/admin/audit，分页）。params 例：{ agent_id: 2 }。
import { ref, computed, watch } from 'vue'
import { ChevronLeft, ChevronRight } from '@lucide/vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '../api.js'

const props = defineProps({ params: { type: Object, default: () => ({}) }, pageSize: { type: Number, default: 10 } })
const ACTIONS = { 'agent.create': '新建代理商', 'agent.update': '修改代理商档案', 'agent.disable': '停用代理商', 'agent.enable': '启用代理商',
  'agent.create_user': '新建代理商管理员', 'agent.assign_station': '分配项目', 'agent.unassign_station': '项目移回直营',
  'auth.login': '登录', 'auth.logout': '退出登录', 'auth.login_failed': '登录失败', 'alarm.ack': '确认告警',
  'project.submit': '提交报备', 'project.withdraw': '撤回报备', 'project.approve': '通过报备', 'project.reject': '驳回报备', 'project.change_agent': '换代理商',
  'license.renew': '续费', 'license.set_end': '改到期日' }
const page = ref(1), data = ref(null), err = ref('')
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total || 0) / props.pageSize)))
const fmt = (t) => (t ? new Date(t).toLocaleString('zh-CN', { hour12: false }) : '')
// 对象列：优先名称，其次登录名 / 编码；都没有时写「代理商 12」这类中文类型 + id，不露 agent #12
const TYPE = { application: '报备单', agent: '代理商', user: '账号', alarm: '告警', station: '项目' }
const d = (it, k) => it.detail?.[k] || it.detail?.after?.[k] || it.detail?.before?.[k]
const target = (it) => it.detail?.station_name || d(it, 'name') || d(it, 'login') || d(it, 'code') || d(it, 'agent_name') ||
  (it.target_type ? `${TYPE[it.target_type] || it.target_type} ${it.target_id}` : '—')

async function load() {
  err.value = ''
  try { data.value = await api.audit({ ...props.params, page: page.value, page_size: props.pageSize }) }
  catch (e) { err.value = `操作日志加载失败（${e.message}）`; data.value = { items: [], total: 0 } }
}
watch([page, () => JSON.stringify(props.params)], load, { immediate: true })
defineExpose({ reload: load })
</script>

<template>
  <div data-testid="audit-table">
    <div v-if="!data" class="flex flex-col gap-2"><Skeleton v-for="i in 4" :key="i" class="h-8 w-full" /></div>
    <template v-else>
      <p v-if="err" class="mb-3 text-sm text-destructive">{{ err }}</p>
      <div class="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader><TableRow><TableHead class="w-44">时间</TableHead><TableHead>操作人</TableHead><TableHead>操作</TableHead><TableHead>对象</TableHead><TableHead class="w-20 text-right">结果</TableHead></TableRow></TableHeader>
          <TableBody>
            <TableRow v-for="it in data.items" :key="it.id">
              <TableCell class="whitespace-nowrap tabular-nums text-muted-foreground">{{ fmt(it.at) }}</TableCell>
              <TableCell class="whitespace-nowrap">{{ it.actor_name || it.actor_login || '—' }}</TableCell>
              <TableCell class="whitespace-nowrap">{{ ACTIONS[it.action] || it.action }}</TableCell>
              <TableCell class="text-muted-foreground">{{ target(it) }}</TableCell>
              <TableCell class="text-right"><Badge :variant="it.result === 'ok' ? 'secondary' : 'destructive'">{{ it.result === 'ok' ? '成功' : '失败' }}</Badge></TableCell>
            </TableRow>
            <TableRow v-if="!data.items.length"><TableCell colspan="5" class="h-20 text-center text-muted-foreground">暂无记录</TableCell></TableRow>
          </TableBody>
        </Table>
      </div>
      <div class="mt-3 flex items-center justify-end gap-2 text-sm text-muted-foreground">
        <span>共 {{ data.total }} 条 · 第 {{ page }} / {{ pages }} 页</span>
        <Button variant="outline" size="icon" class="size-8" aria-label="上一页" :disabled="page <= 1" @click="page--"><ChevronLeft /></Button>
        <Button variant="outline" size="icon" class="size-8" aria-label="下一页" :disabled="page >= pages" @click="page++"><ChevronRight /></Button>
      </div>
    </template>
  </div>
</template>
