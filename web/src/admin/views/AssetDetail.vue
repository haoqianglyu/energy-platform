<script setup>
// 硬件详情（/hardware/:id，P1-10 前叫设备库的「设备详情」）：完整信息 + 全部履历 + 报修 / 修好 / 报废。报废要输这台的铭牌序列号（或资产编码）确认，只给平台管理员。
// 不进菜单：从项目设备列表、设备台账点资产编码进来；返回回到来的那一页（直接打开的链接回设备台账）。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, Wrench, CircleCheck, Trash2 } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import CopyCode from '../components/CopyCode.vue'
import AssetTimeline from '../components/AssetTimeline.vue'
import ListPager from '@/components/list/ListPager.vue'
import { useServerList } from '@/lib/useServerList.js'
import { api, errText } from '../api.js'
import { can, me } from '../me.js'
import { ago, stamp } from '../ledger.js'
import { ASSET_STATUS, ASSET_TONE, OWNERSHIP, SN_SOURCE, runState, RUN } from '../assets.js'

const route = useRoute(), router = useRouter()
// 有站内的上一页（vue-router 记在 history.state.back）就退回去，带着来源页的地址栏状态（项目详情的页签、网关、筛选）；直接打开的链接回设备台账
const back = () => (router.options.history.state?.back ? router.back() : router.push('/devices'))
const a = ref(null), loadErr = ref('')
// 切换设备时先清掉旧的，并丢弃晚到的旧请求结果
let seq = 0
async function load(fresh) { const my = ++seq, id = route.params.id; if (fresh) a.value = null; try { const r = await api.asset(id); if (my === seq) { a.value = r; loadErr.value = '' } } catch (e) { if (my === seq) loadErr.value = errText(e) } }
// 履历：游标分页（GET /api/admin/assets/{id}/events，新的在前；详情接口只带最近 20 条，这里不用）。换设备 → 回到最新
const ev = useServerList({ fetch: (p) => (route.params.id ? api.assetEvents(route.params.id, p) : Promise.resolve({ items: [], next_cursor: null })),
  mode: 'cursor', sort: '-at', pageSize: 20, timeSort: { desc: '-at', asc: 'at' } })
watch(() => route.params.id, (id, old) => { if (id && old && id !== old) ev.latest() })
watch(() => route.params.id, () => route.name === 'asset' && load(true), { immediate: true })
const rw = computed(() => can('registry', 'rw')), plat = computed(() => rw.value && me.value?.caps?.registry?.scope === 'platform')
const acts = computed(() => !a.value ? [] : [
  rw.value && ['in_stock', 'allocated'].includes(a.value.status) && { k: 'repair', t: '报修', icon: Wrench },
  rw.value && a.value.status === 'repair' && { k: 'return', t: '修好', icon: CircleCheck },
  plat.value && !['installed', 'scrapped'].includes(a.value.status) && { k: 'scrap', t: '报废', icon: Trash2, danger: true }].filter(Boolean))
const dl = reactive({ open: false, k: '', note: '', sn: '', busy: false, err: '' })
const openAct = (k) => Object.assign(dl, { open: true, k, note: '', sn: '', busy: false, err: '' })
const okToGo = computed(() => dl.k !== 'scrap' || (dl.note.trim() && [a.value?.sn, a.value?.asset_code].includes(dl.sn.trim())))
async function run() {
  dl.busy = true; dl.err = ''
  try {
    const id = a.value.id
    if (dl.k === 'repair') await api.repairAsset(id, dl.note.trim()); else if (dl.k === 'return') await api.returnAsset(id, dl.note.trim()); else await api.scrapAsset(id, dl.note.trim(), dl.sn.trim())
    dl.open = false; toast.success({ repair: '已报修', return: '已修好', scrap: '已报废' }[dl.k]); await load(); ev.latest()   // 履历是独立列表，操作后一并刷新
  } catch (e) { dl.err = errText(e) } finally { dl.busy = false }
}
const TXT = { repair: ['报修', '设备进入「维修中」，修好后回到原来的状态。'], return: ['修好', '设备回到报修前的状态（在库或已分配）。'], scrap: ['报废', '报废后不能恢复，也不能再配进项目。'] }
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="asset-detail">
    <button type="button" class="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground" data-testid="asset-back" @click="back"><ArrowLeft class="size-4" />返回</button>
    <p v-if="loadErr" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert">加载失败：{{ loadErr }}</p>
    <div v-else-if="!a" class="flex flex-col gap-3"><Skeleton class="h-14 w-96 max-w-full" /><Skeleton class="h-64 w-full" /></div>
    <template v-else>
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight break-all"><TitleIcon />{{ a.brand.name }} {{ a.model.model_no }}</h1>
            <span class="ac-badge" :data-ac="ASSET_TONE[a.status]" data-testid="asset-status">{{ ASSET_STATUS[a.status] }}</span>
            <span v-if="runState(a) !== 'na'" class="flex items-center gap-1.5 text-sm"><span class="size-1.5 rounded-full" :class="RUN[runState(a)][1]" />{{ RUN[runState(a)][0] }}</span>
          </div>
          <p class="mt-1 flex items-center text-sm text-muted-foreground"><span class="mr-2 rounded border px-1.5 text-xs">硬件详情</span>资产编码<span class="ml-2 font-mono text-[13px] text-foreground/80">{{ a.asset_code }}</span><CopyCode :value="a.asset_code" label="资产编码" /></p>
        </div>
        <div v-if="acts.length" class="flex flex-wrap gap-2">
          <Button v-for="x in acts" :key="x.k" :variant="x.danger ? 'outline' : 'outline'" :class="x.danger && 'text-destructive hover:text-destructive'" :data-testid="`act-${x.k}`" @click="openAct(x.k)"><component :is="x.icon" />{{ x.t }}</Button>
        </div>
      </div>
      <div class="grid gap-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <dl class="grid h-fit grid-cols-[6rem_minmax(0,1fr)] gap-x-4 gap-y-3 text-sm">
          <dt class="text-muted-foreground">类别</dt><dd>{{ a.category.name }}</dd>
          <dt class="text-muted-foreground">型号</dt><dd><RouterLink v-if="can('models')" :to="`/models/${a.model.id}`" class="underline-offset-4 hover:underline">{{ a.model.model_no }}</RouterLink><span v-else>{{ a.model.model_no }}</span><span v-if="a.model.name" class="text-muted-foreground"> · {{ a.model.name }}</span></dd>
          <template v-if="'spec' in a"><dt class="text-muted-foreground">规格</dt><dd data-testid="asset-spec" :class="!a.spec && 'text-muted-foreground'">
            <span v-if="a.spec" class="font-mono break-all">{{ a.spec.model_no }}</span><template v-else>没记规格</template></dd></template>
          <dt class="text-muted-foreground">铭牌序列号</dt><dd><span class="font-mono text-[13px] break-all">{{ a.sn }}</span><span class="ml-2 text-xs text-muted-foreground">{{ SN_SOURCE[a.sn_source] }}</span></dd>
          <dt class="text-muted-foreground">归属</dt><dd>{{ OWNERSHIP[a.ownership] || a.ownership }}</dd>
          <dt class="text-muted-foreground">服务商</dt><dd :class="!a.agent && 'text-muted-foreground'">{{ a.agent?.name || '未分配' }}</dd>
          <dt class="text-muted-foreground">所在项目</dt><dd :class="!a.project && 'text-muted-foreground'"><RouterLink v-if="a.project && can('projects')" :to="`/projects/${a.project.id}`" class="underline-offset-4 hover:underline">{{ a.project.name }}</RouterLink><template v-else>{{ a.project?.name || '—' }}</template></dd>
          <template v-if="a.status === 'installed'"><dt class="text-muted-foreground">最近数据</dt><dd>{{ a.last_data_at ? `${ago(a.last_data_at)}（${stamp(a.last_data_at)}）` : '—' }}</dd></template>
          <dt class="text-muted-foreground">出厂日期</dt><dd class="tabular-nums">{{ a.mfg_date || '—' }}</dd>
          <dt class="text-muted-foreground">质保到期</dt><dd class="tabular-nums">{{ a.warranty_until || '—' }}</dd>
          <template v-for="(v, k) in a.hw" :key="k"><dt class="text-muted-foreground">{{ { mac: 'MAC', dev_eui: 'DevEUI', rpi_serial: '树莓派序列号' }[k] || k }}</dt><dd class="font-mono text-[13px] break-all">{{ v }}</dd></template>
          <template v-if="a.batch_id"><dt class="text-muted-foreground">导入批次</dt><dd class="tabular-nums">#{{ a.batch_id }}</dd></template>
          <dt class="text-muted-foreground">登记时间</dt><dd class="tabular-nums">{{ stamp(a.created_at) }}</dd>
          <template v-if="a.note"><dt class="text-muted-foreground">备注</dt><dd class="break-words">{{ a.note }}</dd></template>
        </dl>
        <section class="flex flex-col gap-3" aria-labelledby="ev-h"><h2 id="ev-h" class="text-base font-semibold">履历</h2><AssetTimeline :events="ev.loaded || ev.error ? ev.items : null" /><p v-if="ev.error" class="text-sm text-destructive">履历加载失败（{{ errText(ev.error) }}）</p><ListPager :list="ev" embedded /></section>
      </div>
    </template>

    <Dialog :open="dl.open" :modal="false" @update:open="(o) => !dl.busy && (dl.open = o)">
      <DialogContent class="sm:max-w-md" data-testid="act-dialog">
        <DialogHeader><DialogTitle>{{ TXT[dl.k]?.[0] }}</DialogTitle><DialogDescription>{{ TXT[dl.k]?.[1] }}</DialogDescription></DialogHeader>
        <div class="flex flex-col gap-1.5"><label class="text-sm font-medium" for="dl-note">{{ dl.k === 'scrap' ? '报废原因' : '说明' }}<span v-if="dl.k !== 'scrap'" class="font-normal text-muted-foreground">（可空）</span></label><Input id="dl-note" v-model="dl.note" maxlength="200" data-testid="dl-note" /></div>
        <div v-if="dl.k === 'scrap'" class="flex flex-col gap-1.5"><label class="text-sm font-medium" for="dl-sn">输入这台的铭牌序列号或资产编码确认</label>
          <div class="flex items-center text-xs text-muted-foreground">铭牌序列号 <span class="ml-1 font-mono">{{ a?.sn }}</span><CopyCode :value="a?.sn" label="铭牌序列号" /></div>
          <Input id="dl-sn" v-model="dl.sn" class="font-mono" autocomplete="off" data-testid="dl-sn" /></div>
        <p v-if="dl.err" class="text-sm text-destructive" role="alert">{{ dl.err }}</p>
        <DialogFooter><Button variant="outline" @click="dl.open = false">取消</Button><Button :variant="dl.k === 'scrap' ? 'destructive' : 'default'" :disabled="!okToGo || dl.busy" data-testid="dl-go" @click="run">{{ dl.busy ? '提交中…' : TXT[dl.k]?.[0] }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
</template>
