<script setup>
// 看板：谁能看我的数据（GET /api/stations/{id}/access，计划第 8、9 段）。只读；改账号去管理平台。
// 角色名取接口的 role_name；平台管理员由后端合并成一行「刻度云平台运维」。
// 代理商管理员行的真实结构（api_admin.station_access）：{ role, role_name, display_name, agent: 代理商名(字符串), scope, expires_at, granted_by: null }，没有 login / grant_id。
// 桌面 Dialog（宽度上限 32rem，看板的全局样式（不在 layer 里）会盖掉 Tailwind 的 max-w / max-sm:hidden，所以用内联 style 兜底）；手机（<640）用底部 Sheet。
import { bjDay } from '@/format.js'
import { ref, watch } from 'vue'
import { useMediaQuery } from '@vueuse/core'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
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
const day = (t) => bjDay(t, '长期')   // 北京时间取日期
const mobile = useMediaQuery('(max-width: 639px)')
const sub = (r) => r.login || (r.agent ? `代理商 · ${typeof r.agent === 'string' ? r.agent : r.agent.name || ''}` : '')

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
  <component :is="mobile ? Sheet : Dialog" :open="open" @update:open="emit('update:open', $event)">
    <component :is="mobile ? SheetContent : DialogContent" v-bind="mobile ? { side: 'bottom' } : {}"
      :class="['ui-scope', mobile ? 'max-h-[85dvh] gap-3 rounded-t-xl px-4 pb-[max(1rem,env(safe-area-inset-bottom))]' : '']"
      :style="mobile ? null : { maxWidth: 'min(32rem, calc(100vw - 2rem))' }" data-testid="station-access" @open-auto-focus.prevent>
      <component :is="mobile ? SheetHeader : DialogHeader" :class="mobile ? 'px-0 pb-0' : ''">
        <component :is="mobile ? SheetTitle : DialogTitle">谁能看我的数据</component>
        <component :is="mobile ? SheetDescription : DialogDescription">{{ stationName || '当前站点' }}目前有效的访问授权。</component>
      </component>
      <div v-if="!rows" class="flex flex-col gap-2"><Skeleton v-for="i in 4" :key="i" class="h-8 w-full" /></div>
      <template v-else>
        <p v-if="err" class="text-sm text-destructive">{{ err }}</p>
        <div v-else class="max-h-[60vh] min-h-0 overflow-auto">
          <Table>
            <TableHeader><TableRow><TableHead>成员</TableHead><TableHead>角色</TableHead><TableHead v-if="!mobile" class="text-right">到期</TableHead></TableRow></TableHeader>
            <TableBody>
              <TableRow v-for="(r, i) in rows" :key="r.grant_id || `${r.role}-${i}`">
                <TableCell class="max-w-48" :class="mobile && 'whitespace-normal'">
                  <div class="truncate font-medium">{{ r.display_name }}</div>
                  <div v-if="sub(r)" class="truncate text-xs text-muted-foreground">{{ sub(r) }}</div>
                  <div v-if="r.granted_by" class="truncate text-xs text-muted-foreground">由 {{ r.granted_by }} 授权</div>
                  <div v-if="mobile" class="text-xs text-muted-foreground">{{ r.expires_at ? `${day(r.expires_at)} 到期` : '长期有效' }}</div>
                </TableCell>
                <TableCell><Badge :variant="r.role === 'operator' || r.role === 'viewer' ? 'outline' : 'default'" :class="r.role === 'viewer' && 'border-dashed font-normal text-muted-foreground'">{{ r.role_name }}</Badge></TableCell>
                <TableCell v-if="!mobile" class="text-right tabular-nums text-muted-foreground">{{ day(r.expires_at) }}</TableCell>
              </TableRow>
              <TableRow v-if="!rows.length"><TableCell :colspan="mobile ? 2 : 3" class="h-16 text-center text-muted-foreground">没有其他授权</TableCell></TableRow>
            </TableBody>
          </Table>
        </div>
        <div class="flex justify-end">
          <Button variant="outline" as-child :class="mobile ? 'w-full' : ''"><a :href="adminUrl" target="_blank" rel="noopener" data-testid="go-admin"><ExternalLink />去管理平台管理账号</a></Button>
        </div>
      </template>
    </component>
  </component>
</template>
