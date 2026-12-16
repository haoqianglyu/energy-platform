<script setup>
// 网关程序版本：列表、上传、补传、下架。下架不能恢复，走二次确认（输入版本号）。
import { computed, ref } from 'vue'
import { Upload } from '@lucide/vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { toast } from 'vue-sonner'
import ConfirmDanger from '../ConfirmDanger.vue'
import ReleaseUpload from './ReleaseUpload.vue'
import { api } from '../../api.js'
import { subTime } from '../../modelReview.js'
import { REL_STATUS, REL_TONE, artText, otaErr } from '../../ota.js'

const list = useServerList({ mode: 'page', pageSize: 20, filters: {}, fetch: (p) => api.otaReleases(p) })
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const empty = computed(() => (list.error ? `加载失败：${otaErr(list.error)}` : '还没有版本'))
const up = ref(false), fill = ref(null)
const openUp = (r) => { fill.value = r; up.value = true }
const yank = ref(null), reason = ref(''), busy = ref(false), err = ref('')
const askYank = (r) => { yank.value = r; reason.value = ''; err.value = '' }
async function doYank(confirm) {
  busy.value = true; err.value = ''
  try { await api.yankOtaRelease(yank.value.id, { confirm, reason: reason.value.trim() }); toast.success(`${confirm} 已下架`); yank.value = null; list.reload() } catch (e) { err.value = otaErr(e) } finally { busy.value = false }
}
</script>

<template>
  <div class="flex flex-col gap-4" data-testid="ota-releases">
    <div class="flex justify-end"><Button class="max-md:h-10 max-md:w-full" data-testid="ota-upload-open" @click="openUp(null)"><Upload />上传版本</Button></div>
    <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="ota-rel-cards">
      <template v-if="!rows"><div v-for="i in 3" :key="i" class="p-4"><Skeleton class="h-12 w-full" /></div></template>
      <div v-for="r in rows" v-else :key="r.id" class="flex flex-col gap-1 p-4 text-sm" :data-testid="`ota-rel-card-${r.id}`">
        <span class="flex items-start justify-between gap-3"><span class="font-medium tabular-nums">{{ r.version }}</span><span class="ac-badge shrink-0" :data-ac="REL_TONE[r.status]">{{ REL_STATUS[r.status] }}</span></span>
        <span class="text-xs text-muted-foreground">{{ artText(r.artifacts) }}，从 {{ r.min_from }} 及以上能升</span>
        <span class="text-xs text-muted-foreground">{{ r.created_by_name || '—' }}，{{ subTime(r.created_at) }} 上传</span>
        <span v-if="r.yank_reason" class="text-xs break-words">下架原因：{{ r.yank_reason }}</span>
        <span v-if="r.status !== 'yanked'" class="mt-1 flex gap-2"><Button v-if="r.status === 'uploading'" variant="outline" class="h-10 flex-1" @click="openUp(r)">补传包</Button><Button variant="outline" class="h-10 flex-1" @click="askYank(r)">下架</Button></span>
      </div>
      <div v-if="rows && !rows.length" class="p-8 text-center text-sm text-muted-foreground">{{ empty }}</div>
    </div>
    <div class="hidden overflow-x-auto rounded-lg border md:block">
      <Table>
        <TableHeader><TableRow><TableHead>版本</TableHead><TableHead>状态</TableHead><TableHead>包</TableHead><TableHead>能从哪升上来</TableHead><TableHead>代码提交</TableHead><TableHead>上传</TableHead><TableHead /></TableRow></TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 3" :key="i"><TableCell :colspan="7"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="r in rows" v-else :key="r.id" :data-testid="`ota-rel-row-${r.id}`">
            <TableCell class="font-medium tabular-nums">{{ r.version }}</TableCell>
            <TableCell class="whitespace-normal"><span class="ac-badge" :data-ac="REL_TONE[r.status]">{{ REL_STATUS[r.status] }}</span><div v-if="r.yank_reason" class="mt-1 max-w-56 text-xs break-words text-muted-foreground">{{ r.yank_reason }}</div></TableCell>
            <TableCell>{{ artText(r.artifacts) }}</TableCell><TableCell class="tabular-nums">{{ r.min_from }} 及以上</TableCell><TableCell class="font-mono text-xs">{{ r.git_sha.slice(0, 8) }}</TableCell>
            <TableCell class="tabular-nums">{{ subTime(r.created_at) }}<div class="text-xs text-muted-foreground">{{ r.created_by_name }}</div></TableCell>
            <TableCell class="text-right"><span v-if="r.status !== 'yanked'" class="inline-flex gap-2"><Button v-if="r.status === 'uploading'" variant="outline" size="sm" :data-testid="`ota-fill-${r.id}`" @click="openUp(r)">补传包</Button><Button variant="outline" size="sm" :data-testid="`ota-yank-${r.id}`" @click="askYank(r)">下架</Button></span></TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell :colspan="7" class="h-24 text-center text-muted-foreground">{{ empty }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" />
    <ReleaseUpload v-model:open="up" :release="fill" @changed="list.reload()" />
    <ConfirmDanger :open="!!yank" :title="`下架 ${yank?.version || ''}`" description="下架后不能恢复，版本号也不能再用。正在用它的升级任务会自动暂停，但已经发出去的会接着升完，要停得去取消任务。已经装了它的网关不受影响。" :expect="yank?.version || ''" expect-label="版本号"
      confirm-text="下架" :busy="busy" :error="err" :blocked="!reason.trim()" @update:open="(o) => { if (!o && !busy) yank = null }" @confirm="doYank">
      <label for="ota-yank-reason">下架原因</label>
      <textarea id="ota-yank-reason" v-model="reason" rows="2" maxlength="500" class="w-full rounded-md border bg-transparent px-3 py-2 text-base md:text-sm" />
    </ConfirmDanger>
  </div>
</template>
