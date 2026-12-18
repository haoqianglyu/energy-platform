<script setup>
// 新建升级任务，三步：选版本 → 选范围和时段 → 看预览。建出来是草稿，点「开始」以前不发任何指令。
// 先升哪一台在预览里点；改了重新预览。预览和建任务用后端同一套规则，排出来一样。
import { computed, reactive, ref, watch } from 'vue'
import { ChevronDown, X } from '@lucide/vue'
import { toast } from 'vue-sonner'
import TimeField from '@/components/form/TimeField.vue'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import Combobox from '@/components/form/Combobox.vue'
import TickBox from '../TickBox.vue'
import { api } from '../../api.js'
import { TOUCH } from '../../models.js'
import { subTime } from '../../modelReview.js'
import { allPages, artText, otaErr, stages, windowOk } from '../../ota.js'

const open = defineModel('open', { type: Boolean, default: false })
const emit = defineEmits(['created'])
const KINDS = [['all', '全部网关'], ['agent_ids', '按服务商'], ['station_ids', '按项目'], ['gateway_ids', '指定网关']]
const blank = () => ({ step: 1, rels: null, rid: null, kind: 'all', picked: [], opts: {}, from: '10:00', to: '16:00', note: '', down: false, first: null, plan: null, busy: false, err: '', more: false })
const f = reactive(blank()), pick = ref(null)
let gen = 0
const rel = computed(() => f.rels?.find((r) => r.id === f.rid))
const names = { agent_ids: '服务商', station_ids: '项目', gateway_ids: '网关' }
watch(open, (o) => { gen++; if (o) { Object.assign(f, blank()); loadRels() } })
async function loadRels() {
  const my = gen
  f.err = ''
  try { const r = (await allPages((p) => api.otaReleases(p))).filter((x) => x.status === 'ready'); if (my === gen) { f.rels = r; f.rid = r[0]?.id ?? null } } catch (e) { if (my === gen) f.err = `版本没读出来：${otaErr(e, '没收到服务器的回复')}` }
}
const LOAD = {
  agent_ids: async () => (await allPages((p) => api.agents({ view: 'brief', ...p }))).map((a) => ({ value: a.id, label: a.name })),
  station_ids: async () => (await allPages((p) => api.projects({ view: 'brief', ...p }))).map((s) => ({ value: s.id, label: s.name, hint: s.code })),
  gateway_ids: async () => (await allPages((p) => api.gateways(p))).map((g) => ({ value: g.id, label: g.name, hint: `${g.id} ${g.project?.name || ''}` })),
}
async function setKind(k) {
  Object.assign(f, { kind: k, picked: [], err: '' }); pick.value = null
  if (k === 'all' || f.opts[k]) return
  const my = gen
  try { const o = await LOAD[k](); if (my === gen) f.opts[k] = o } catch (e) { if (my === gen) f.err = `${names[k]}没读出来：${otaErr(e, '没收到服务器的回复')}` }
}
watch(pick, (v) => { if (v == null) return; if (!f.picked.includes(v)) f.picked.push(v); pick.value = null })
const left = computed(() => (f.opts[f.kind] || []).filter((o) => !f.picked.includes(o.value)))
const label = (v) => f.opts[f.kind]?.find((o) => o.value === v)?.label || v
const winBad = computed(() => !windowOk(f.from, f.to))
const ok2 = computed(() => (f.kind === 'all' || f.picked.length > 0) && !winBad.value)
const body = () => ({ release_id: f.rid, scope: f.kind === 'all' ? { all: true } : { [f.kind]: [...f.picked] }, first_gateway_id: f.first, allow_downgrade: f.down })
async function preview(first = null) {
  const my = gen, was = f.first
  Object.assign(f, { busy: true, err: '', first })
  try { const p = await api.previewRollout(body()); if (my === gen) Object.assign(f, { plan: p, step: 3 }) } catch (e) { if (my === gen) { f.first = was; f.err = otaErr(e, '没收到服务器的回复，请再试一次') } } finally { if (my === gen) f.busy = false }
}
async function create() {
  const my = gen
  Object.assign(f, { busy: true, err: '' })
  try {
    const r = await api.createRollout({ ...body(), window_start: f.from, window_end: f.to, note: f.note.trim() })
    if (my !== gen) return
    toast.success('草稿建好了，点「开始」才会发'); open.value = false; emit('created', r)
  } catch (e) { if (my === gen) f.err = otaErr(e, '没收到服务器的回复，可能已经建好了，先看看任务列表里有没有') } finally { if (my === gen) f.busy = false }
}
const groups = computed(() => stages(f.plan?.stage_sizes || []).map((s) => ({ ...s, items: f.plan.targets.filter((t) => t.stage === s.n) })))
const shut = (o) => { if (o || !f.busy) open.value = o }
const rowCls = 'flex min-h-10 cursor-pointer items-center gap-3 px-3 py-2'
</script>

<template>
  <Dialog :open="open" @update:open="shut">
    <DialogContent :class="['flex max-h-[90dvh] flex-col sm:max-w-xl', TOUCH]" data-testid="ota-wizard">
      <DialogHeader>
        <DialogTitle>新建升级任务</DialogTitle>
        <DialogDescription>第 {{ f.step }} 步，共 3 步：{{ ['选版本', '选网关和时段', '核对'][f.step - 1] }}</DialogDescription>
      </DialogHeader>
      <div class="flex min-h-0 min-w-0 flex-1 flex-col gap-4 overflow-y-auto text-sm">
        <div v-if="f.step === 1" class="flex flex-col gap-3">
          <Skeleton v-if="!f.rels && !f.err" class="h-24 w-full" />
          <p v-if="f.rels && !f.rels.length" class="text-muted-foreground">还没有能用的版本，先到「版本」里上传。</p>
          <div v-if="f.rels?.length" class="flex flex-col divide-y rounded-md border" role="radiogroup" aria-label="版本">
            <label v-for="r in f.rels" :key="r.id" :class="rowCls" :data-testid="`ota-w-rel-${r.id}`"><input v-model="f.rid" type="radio" name="ota-rel" :value="r.id" class="size-4 shrink-0 accent-primary max-md:!h-4 max-md:!min-w-4" />
              <span class="flex min-w-0 flex-col"><span class="font-medium tabular-nums">{{ r.version }}</span><span class="text-xs text-muted-foreground">{{ artText(r.artifacts) }}，{{ subTime(r.created_at) }} 上传，从 {{ r.min_from }} 及以上能升</span></span></label>
          </div>
        </div>

        <template v-if="f.step === 2">
          <div class="flex flex-col gap-2">
            <div class="grid grid-cols-2 gap-2 sm:grid-cols-4" role="radiogroup" aria-label="范围">
              <button v-for="[k, t] in KINDS" :key="k" type="button" role="radio" :aria-checked="f.kind === k" :data-testid="`ota-w-kind-${k}`" class="h-9 rounded-md border px-2 max-md:h-10" :class="f.kind === k ? 'border-primary bg-secondary font-medium' : 'text-muted-foreground'" @click="setKind(k)">{{ t }}</button>
            </div>
            <template v-if="f.kind !== 'all'">
              <Skeleton v-if="!f.opts[f.kind] && !f.err" class="h-10 w-full" />
              <Combobox v-else v-model="pick" :options="left" :placeholder="`添加${names[f.kind]}…`" search-placeholder="输入搜索…" class="h-10 w-full" data-testid="ota-w-pick" />
              <ul v-if="f.picked.length" class="flex flex-wrap gap-2" data-testid="ota-w-picked">
                <li v-for="v in f.picked" :key="v" class="inline-flex max-w-full items-center rounded-md border pl-2.5"><span class="min-w-0 truncate">{{ label(v) }}</span><Button variant="ghost" size="icon-sm" :aria-label="`去掉 ${label(v)}`" @click="f.picked = f.picked.filter((x) => x !== v)"><X /></Button></li>
              </ul>
            </template>
          </div>
          <div class="flex flex-col gap-1.5">
            <span id="ota-w-win">每天几点到几点发升级指令（北京时间）</span>
            <div class="flex items-center gap-2" role="group" aria-labelledby="ota-w-win"><div class="min-w-0 flex-1 sm:w-36 sm:flex-none"><TimeField v-model="f.from" class="max-md:h-10 max-md:text-base" aria-label="从几点" data-testid="ota-w-from" /></div>到<div class="min-w-0 flex-1 sm:w-36 sm:flex-none"><TimeField v-model="f.to" class="max-md:h-10 max-md:text-base" aria-label="到几点" data-testid="ota-w-to" /></div></div>
            <p v-if="winBad" class="text-destructive" role="alert">结束要晚于开始</p>
            <p v-else class="text-xs text-muted-foreground">已经在升的不受时段限制，会接着做完。</p>
          </div>
          <TickBox :checked="f.down" data-testid="ota-w-down" @change="f.down = $event.target.checked">允许降级：比这个版本新的网关也装</TickBox>
          <div class="flex flex-col gap-1.5"><label for="ota-w-note">备注（选填）</label><Input id="ota-w-note" v-model="f.note" maxlength="500" /></div>
        </template>

        <template v-if="f.step === 3 && f.plan">
          <p v-if="!f.plan.targets.length" data-testid="ota-w-none">选的网关没有一台能升到 {{ f.plan.release_version }}，原因在下面。</p>
          <p v-else>{{ f.plan.targets.length }} 台网关升到 <span class="font-medium tabular-nums">{{ f.plan.release_version }}</span>，分 {{ groups.length }} 批。每一批都要你点了才放，第一批升完看一天，后面每批看两小时。</p>
          <section v-for="g in groups" :key="g.n" class="flex flex-col rounded-md border" :data-testid="`ota-w-stage-${g.n}`">
            <h3 class="border-b bg-muted/50 px-3 py-2 font-medium">第 {{ g.n }} 批，{{ g.size }} 台</h3>
            <ul class="flex flex-col divide-y">
              <li v-for="t in g.items" :key="t.gateway_id" class="flex items-center justify-between gap-3 px-3 py-2">
                <span class="min-w-0"><span class="font-medium break-words">{{ t.name }}</span><span class="block text-xs text-muted-foreground">{{ t.station_name }}，现在 {{ t.from_version }}{{ t.online ? '' : '，不在线' }}{{ t.downgrade ? '，降级' : '' }}</span></span>
                <Button v-if="g.n > 1" variant="ghost" size="sm" class="shrink-0" :disabled="f.busy" :data-testid="`ota-w-first-${t.gateway_id}`" @click="preview(t.gateway_id)">先升这台</Button>
              </li>
            </ul>
          </section>
          <section v-if="f.plan.excluded.length" class="rounded-md border" data-testid="ota-w-excluded">
            <button type="button" class="flex min-h-10 w-full items-center justify-between gap-2 px-3 text-left" :aria-expanded="f.more" @click="f.more = !f.more">{{ f.plan.excluded.length }} 台不能升<ChevronDown class="size-4 transition-transform" :class="f.more && 'rotate-180'" /></button>
            <ul v-if="f.more" class="flex flex-col divide-y border-t"><li v-for="x in f.plan.excluded" :key="x.gateway_id" class="px-3 py-2"><span class="font-medium break-words">{{ x.name }}</span><span class="block text-xs text-muted-foreground">{{ x.station_name }}：{{ x.reason }}</span></li></ul>
          </section>
        </template>
        <p v-if="f.err" class="break-words text-destructive" role="alert" data-testid="ota-w-err">{{ f.err }}</p>
      </div>
      <DialogFooter class="gap-2">
        <Button v-if="f.step > 1" variant="outline" :disabled="f.busy" data-testid="ota-w-back" @click="f.step--; f.err = ''">上一步</Button>
        <Button v-if="f.step === 1" :disabled="!rel" data-testid="ota-w-next" @click="f.step = 2; f.err = ''">下一步</Button>
        <Button v-else-if="f.step === 2" :disabled="!ok2 || f.busy" data-testid="ota-w-next" @click="preview()">{{ f.busy ? '正在核对…' : '下一步' }}</Button>
        <Button v-else :disabled="f.busy || !f.plan?.targets.length" data-testid="ota-w-create" @click="create">{{ f.busy ? '处理中…' : '建成草稿' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
