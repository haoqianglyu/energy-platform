<script setup>
// 看板：谁能看我的数据（GET /api/stations/{id}/access，计划第 8、9 段）。只读；改账号去管理平台。
// 角色名取接口的 role_name；平台管理员由后端合并成一行「刻度云平台运维」。
import { ref, watch } from 'vue'
import { ExternalLink } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'

const props = defineProps({ open: Boolean, stationId: [Number, String], stationName: String, adminUrl: String })
const emit = defineEmits(['update:open'])
const BASE = import.meta.env.VITE_API_BASE || '/api'
const rows = ref(null), err = ref('')
const day = (t) => (t ? t.slice(0, 10) : '长期')

watch(() => [props.open, props.stationId], async ([o, sid]) => {
  if (!o || sid == null) return
  rows.value = null; err.value = ''
  try {
    const res = await fetch(`${BASE}/stations/${encodeURIComponent(sid)}/access`, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
    if (res.status === 403) { err.value = '你不是这个站点的管理员，看不到授权名单。'; rows.value = []; return }
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    rows.value = (await res.json()).access || []
  } catch (e) { err.value = `加载失败（${e.message}）`; rows.value = [] }
}, { immediate: true })
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="ui-scope sm:max-w-2xl" data-testid="station-access">
      <DialogHeader>
        <DialogTitle>谁能看我的数据</DialogTitle>
        <DialogDescription>{{ stationName || '当前站点' }}目前有效的访问授权。</DialogDescription>
      </DialogHeader>
      <div v-if="!rows" class="flex flex-col gap-2"><Skeleton v-for="i in 4" :key="i" class="h-8 w-full" /></div>
      <template v-else>
        <p v-if="err" class="text-sm text-destructive">{{ err }}</p>
        <div v-else class="max-h-[60vh] overflow-auto">
          <Table>
            <TableHeader><TableRow><TableHead>成员</TableHead><TableHead>角色</TableHead><TableHead class="max-sm:hidden">授权人</TableHead><TableHead class="text-right">到期</TableHead></TableRow></TableHeader>
            <TableBody>
              <TableRow v-for="(r, i) in rows" :key="r.grant_id || i">
                <TableCell><div class="font-medium">{{ r.display_name }}</div><div v-if="r.login" class="text-xs text-muted-foreground">{{ r.login }}</div><div v-else-if="r.agent" class="text-xs text-muted-foreground">{{ r.agent }}</div></TableCell>
                <TableCell><Badge variant="outline">{{ r.role_name }}</Badge></TableCell>
                <TableCell class="text-muted-foreground max-sm:hidden">{{ r.granted_by || '—' }}</TableCell>
                <TableCell class="text-right tabular-nums text-muted-foreground">{{ day(r.expires_at) }}</TableCell>
              </TableRow>
              <TableRow v-if="!rows.length"><TableCell colspan="4" class="h-16 text-center text-muted-foreground">没有其他授权</TableCell></TableRow>
            </TableBody>
          </Table>
        </div>
        <div class="flex justify-end">
          <Button variant="outline" as-child><a :href="adminUrl" target="_blank" rel="noopener" data-testid="go-admin"><ExternalLink />去管理平台管理账号</a></Button>
        </div>
      </template>
    </DialogContent>
  </Dialog>
</template>
