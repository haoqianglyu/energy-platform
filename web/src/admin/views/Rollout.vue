<script setup>
// 一个升级任务（开关 GATEWAY_OTA，只给平台管理员）：各批进度、每台网关的状态和原因，开始、放行、暂停、继续、取消、重试、已看。
// 没结束的任务 10 秒刷新一次，取消了的刷到每台都有结果；能不能放下一批由后端判，这里只把原因照样列出来。
import TitleIcon from '../components/TitleIcon.vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, TriangleAlert } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import RolloutAct from '../components/ota/RolloutAct.vue'
import { api } from '../api.js'
import { subTime } from '../modelReview.js'
import { R_STATUS, R_TONE, T_OPEN, T_STATUS, T_TONE, countText, otaErr, phaseText, ratioText, retryState, stages, totalOf } from '../ota.js'

const route = useRoute(), router = useRouter()
const d = ref(null), err = ref(''), act = ref(null)
let seq = 0, opens = 0, timer = null
const live = (r) => r.status === 'running' || r.status === 'paused' || (r.status === 'cancelled' && r.targets.some((t) => T_OPEN.has(t.status)))
const again = () => { clearTimeout(timer); if (d.value && live(d.value)) timer = setTimeout(() => (document.hidden ? again() : load()), 10000) }
async function load() {
  const my = ++seq
  clearTimeout(timer)
  try { const r = await api.rollout(route.params.id); if (my === seq) { d.value = r; err.value = '' } } catch (e) { if (my === seq) err.value = e?.code === 'not_found' ? '没有这个升级任务' : otaErr(e, '没收到服务器的回复') }
  if (my === seq) again()
}
watch(() => route.params.id, (id) => { if (route.name === 'gateway-rollout' && id) { d.value = null; err.value = ''; act.value = null; load() } }, { immediate: true })
onBeforeUnmount(() => { seq++; clearTimeout(timer) })
const groups = computed(() => stages(d.value.stage_sizes).map((s) => ({ ...s, items: d.value.targets.filter((t) => t.stage === s.n), state: !d.value.stage || s.n > d.value.stage ? '没放行' : s.n < d.value.stage ? '已放行' : '当前这批' })))
const next = computed(() => (d.value.stage && d.value.stage < d.value.stage_sizes.length ? d.value.stage + 1 : 0))
const facts = computed(() => [['发指令的时段', `每天 ${d.value.window_start} 到 ${d.value.window_end}（北京时间）`], ['建立', `${d.value.created_by_name || '—'}，${subTime(d.value.created_at)}`],
  ['开始', subTime(d.value.started_at)], ['结束', subTime(d.value.finished_at)], ['允许降级', d.value.allow_downgrade && '是'], ['备注', d.value.note]].filter(([, v]) => v && v !== '—'))
async function open(kind, target = null) {
  const my = ++opens         // 取的时候又点了别的（或又点了一次继续）：这一次作废，不能换掉后来打开的确认框
  if (kind === 'resume') { const id = route.params.id; await load(); if (my !== opens || err.value || d.value?.status !== 'paused' || id !== route.params.id) return }   // 继续 = 到现在为止的失败都算看过，先取最新的再列
  act.value = { kind, target, stage: next.value }
}
const btn = 'max-md:h-10 max-sm:flex-1'
</script>

<template>
  <div class="flex max-w-4xl flex-col gap-6" data-testid="ota-rollout">
    <button type="button" class="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground max-md:h-10" @click="router.push('/gateway-ota')"><ArrowLeft class="size-4" />网关升级</button>
    <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert" data-testid="ota-d-err">{{ d ? '刷新失败，下面是上一次的数据' : '加载失败' }}：{{ err }}<Button variant="link" class="h-10 px-2" @click="load">重试</Button></p>
    <div v-if="!d && !err" class="flex flex-col gap-3"><Skeleton class="h-14 w-96 max-w-full" /><Skeleton class="h-64 w-full" /></div>
    <template v-if="d">
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2"><h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />升到 {{ d.release_version }}</h1><span class="ac-badge" :data-ac="R_TONE[d.status]" data-testid="ota-d-status">{{ R_STATUS[d.status] }}</span></div>
          <p class="mt-1 text-sm text-muted-foreground" data-testid="ota-d-count">任务 {{ d.id }}，共 {{ totalOf(d) }} 台，{{ countText(d.counts) }}</p>
        </div>
        <div class="flex flex-wrap gap-2 max-sm:w-full">
          <Button v-if="['draft', 'running', 'paused'].includes(d.status)" variant="outline" :class="btn" data-testid="ota-d-cancel" @click="open('cancel')">取消任务</Button>
          <Button v-if="d.status === 'running'" variant="outline" :class="btn" data-testid="ota-d-pause" @click="open('pause')">暂停</Button>
          <Button v-if="d.status === 'draft'" :class="btn" data-testid="ota-d-start" @click="open('start')">开始</Button>
          <Button v-if="d.status === 'paused'" :class="btn" data-testid="ota-d-resume" @click="open('resume')">继续</Button>
          <Button v-if="d.status === 'running' && next" :class="btn" :disabled="!d.can_advance" data-testid="ota-d-advance" @click="open('advance')">放行第 {{ next }} 批</Button>
        </div>
      </div>
      <p v-if="d.status === 'draft'" class="text-sm">还是草稿，没有发任何指令。点「开始」先升第 1 批那一台。</p>
      <p v-if="d.status === 'paused'" class="flex items-start gap-2 rounded-md border px-3 py-2 text-sm" role="status" data-testid="ota-d-paused"><TriangleAlert class="mt-0.5 size-4 shrink-0" /><span class="min-w-0 break-words">{{ d.pause_reason || '已暂停' }}。没发的不再发，已经发出去的会走完。</span></p>
      <div v-if="d.status === 'running' && next && d.advance_blockers.length" class="text-sm" data-testid="ota-d-blockers"><p>第 {{ next }} 批还不能放：</p><ul class="mt-1 list-disc space-y-1 pl-5 text-muted-foreground"><li v-for="b in d.advance_blockers" :key="b">{{ b }}</li></ul></div>

      <section v-for="g in groups" :key="g.n" class="flex flex-col rounded-lg border" :data-testid="`ota-d-stage-${g.n}`">
        <h2 class="flex items-center justify-between gap-3 border-b bg-muted/50 px-4 py-2 text-sm font-medium"><span>第 {{ g.n }} 批，{{ g.size }} 台</span><span class="font-normal text-muted-foreground">{{ g.state }}</span></h2>
        <ul class="flex flex-col divide-y">
          <li v-for="t in g.items" :key="t.gateway_id" class="flex flex-col gap-1 px-4 py-3 text-sm" :data-testid="`ota-d-gw-${t.gateway_id}`">
            <span class="flex items-start justify-between gap-3"><span class="min-w-0 font-medium break-words">{{ t.name }}</span><span class="ac-badge shrink-0" :data-ac="T_TONE[t.status]">{{ T_STATUS[t.status] || t.status }}</span></span>
            <span class="text-xs text-muted-foreground">{{ t.station_name }}，{{ t.from_version || '—' }} → {{ t.to_version }}{{ t.online ? '' : '，现在不在线' }}{{ t.finished_at ? `，${subTime(t.finished_at)} 出结果` : '' }}</span>
            <span v-if="phaseText(t)">{{ phaseText(t) }}</span>
            <span v-if="t.reason" class="break-words">{{ t.reason }}</span>
            <span v-if="ratioText(t)" class="text-xs text-muted-foreground tabular-nums">{{ ratioText(t) }}</span>
            <span v-if="retryState(d, t) === 'wait'" class="text-xs text-muted-foreground">它切换过新版本，等它上线报出结果才能重试。</span>
            <span v-if="t.needs_review || retryState(d, t) === 'ok'" class="mt-1 flex flex-wrap items-center gap-2">
              <template v-if="t.needs_review"><span>升成功了，但读数明显变差，看过才能放下一批。</span><Button variant="outline" size="sm" class="max-md:h-10" :data-testid="`ota-d-reviewed-${t.gateway_id}`" @click="open('reviewed', t)">看过了，没问题</Button></template>
              <Button v-if="retryState(d, t) === 'ok'" variant="outline" size="sm" class="max-md:h-10" :data-testid="`ota-d-retry-${t.gateway_id}`" @click="open('retry', t)">重试</Button>
            </span>
          </li>
        </ul>
      </section>
      <dl class="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm"><template v-for="[k, v] in facts" :key="k"><dt class="text-muted-foreground">{{ k }}</dt><dd class="break-words">{{ v }}</dd></template></dl>
      <RolloutAct v-model:act="act" :rollout="d" @done="load" />
    </template>
  </div>
</template>
