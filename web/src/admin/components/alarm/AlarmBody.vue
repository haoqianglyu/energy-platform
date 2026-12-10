<script setup>
// 告警详情正文（方案 s18-design §1.4，只读）：抽屉 AlarmPanel.vue 和完整页 views/AlarmDetail.vue 共用。
// 取 GET /api/admin/alarms/{id}：概要、三个状态（条件 / 确认 / 处置）、负责人、覆盖它的生效窗口、上一条 / 下一条、看板曲线外链、时间线。
// 后端遮过的人（「刻度云平台运维」、id 为 null）原样显示。
// 处置（PR-J，§1.5）：操作区 AlarmActions 和备注框 AlarmNote 只在 d.can_write 为真时渲染（巡查员、AI 巡检、只读账号没有这一块，也没有置灰的按钮）。
// 每次写成功：提示一句、alarmWritten()（顶栏的数 + 列表页刷新当前页）、重取详情（不清空正文）。子组件用回调 prop 而不是 emit：
// 写请求还没回来时换了条或关了抽屉（子组件已卸载，emit 会被丢掉），提示和刷新照样做。
// 维护窗口栏（PR-K，§3 PR-K 行）：窗口 can_write 为真时有「提前结束」（先确认，EndWindowDialog），成功和 409 window_ended 都照写成功的做法刷新。
import { ref, watch, onUnmounted } from 'vue'
import { toast } from 'vue-sonner'
import { ChevronLeft, ChevronRight, ExternalLink } from '@lucide/vue'
import { Skeleton } from '@/components/ui/skeleton'
import AlarmTimeline from './AlarmTimeline.vue'
import AlarmActions from './AlarmActions.vue'
import AlarmNote from './AlarmNote.vue'
import EndWindowDialog from './EndWindowDialog.vue'
import { Button } from '@/components/ui/button'
import { alarmWritten } from '../../alarmCounts.js'
import { api, errText } from '../../api.js'
import { stamp } from '../../ledger.js'
import { isEventAlarm } from '@/lib/alarmKinds.js'
import { dashboardUrl } from '../../links.js'
import { SEVERITY, dur, personName, disposition, dashboardAlarmQuery } from '../../alarms.js'

// listTo：403 / 404 时「回告警中心」的去处；抽屉里传 null（抽屉自己有关闭，不跳走、不丢列表的筛选）
const props = defineProps({ id: { type: String, required: true }, listTo: { type: [String, Object], default: '/alarms' } })
const emit = defineEmits(['loaded', 'goto'])
const d = ref(null), err = ref(null)
let seq = 0
// 只认最后一次请求：换条（前后链、地址变了）或写后重取时，晚到的旧响应不覆盖。soft = 写后重取，正文不先清空
async function load(soft = false) {
  const my = ++seq, id = props.id
  if (!soft) { d.value = null; err.value = null; emit('loaded', null) }
  try { const r = await api.alarm(id); if (my === seq) { d.value = r; err.value = null; emit('loaded', r) } } catch (e) {
    if (my !== seq) return
    if (soft && d.value) toast.error(`刷新详情失败：${errText(e)}`); else err.value = e
  }
}
watch(() => props.id, () => load(), { immediate: true })
let dead = false
onUnmounted(() => { dead = true })
// 写成功时正文可能已经换成别的告警（重取的是当前这条，无害）或已卸载（不再重取）
function written(msg) { toast.success(msg); alarmWritten(); if (!dead) load(true) }
function refetch(msg) { if (msg) toast.info(msg); alarmWritten(); if (!dead) load(true) }   // 409：状态是别人改的，列表和顶栏也跟着刷新
const ending = ref(null)   // 要提前结束的窗口
const gone = (e) => e && (e.status === 403 || e.status === 404)
const num = (v) => (v == null ? '' : String(v))
const LINK = 'inline-flex items-center gap-1 underline-offset-4 hover:underline'
</script>

<template>
  <div v-if="gone(err)" class="flex flex-col items-start gap-3 py-6 text-sm" data-testid="alarm-gone">
    <p>告警不存在，或不在你的范围内。</p>
    <RouterLink v-if="listTo" :to="listTo" :class="LINK" data-testid="alarm-back-list">回告警中心</RouterLink>
  </div>
  <p v-else-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert">加载失败：{{ errText(err) }}</p>
  <div v-else-if="!d" class="flex flex-col gap-3"><Skeleton class="h-28 w-full" /><Skeleton class="h-20 w-full" /><Skeleton class="h-40 w-full" /></div>
  <div v-else class="flex flex-col gap-6" data-testid="alarm-body">
    <AlarmActions v-if="d.can_write" :key="d.id" :d="d" :on-done="written" :on-refetch="refetch" />
    <dl class="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-4 gap-y-3 text-sm" data-testid="alarm-summary">
      <dt class="text-muted-foreground">级别</dt><dd data-testid="f-severity">{{ SEVERITY[d.severity] || d.severity }}</dd>
      <dt class="text-muted-foreground">规则</dt><dd data-testid="f-rule">{{ d.rule_name }}<div v-if="d.rule_text" class="text-xs text-muted-foreground">{{ d.rule_text }}</div></dd>
      <dt class="text-muted-foreground">项目</dt><dd data-testid="f-station">{{ d.station_name || d.station_code }}<span v-if="d.station_name" class="ml-1.5 text-xs text-muted-foreground">{{ d.station_code }}</span></dd>
      <dt class="text-muted-foreground">对象</dt><dd data-testid="f-subject">{{ d.subject || '整个项目' }}</dd>
      <template v-if="d.value != null || d.threshold != null">
        <dt class="text-muted-foreground">触发值</dt><dd class="tabular-nums" data-testid="f-value">{{ num(d.value) || '—' }}<span v-if="d.threshold != null" class="text-muted-foreground">（阈值 {{ d.threshold }}）</span></dd>
      </template>
      <dt class="text-muted-foreground">{{ isEventAlarm(d) ? '发生于' : '开始' }}</dt><dd class="tabular-nums" data-testid="f-started">{{ stamp(d.started_at) }}</dd>
      <template v-if="!isEventAlarm(d)">   <!-- 一次性事件（99zi）：没有恢复 / 持续 -->
        <dt class="text-muted-foreground">恢复</dt><dd class="tabular-nums" data-testid="f-ended">{{ d.ended_at ? stamp(d.ended_at) : '仍在触发' }}</dd>
        <dt class="text-muted-foreground">{{ d.active ? '已持续' : '持续' }}</dt><dd data-testid="f-duration">{{ dur(d.duration_s) }}</dd>
      </template>
      <template v-if="d.repeat_count > 0"><dt class="text-muted-foreground">重复</dt><dd data-testid="f-repeat">{{ d.repeat_count }} 次</dd></template>
    </dl>

    <section class="flex flex-col gap-2" aria-label="状态">
      <h3 class="text-sm font-semibold">状态</h3>
      <dl class="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-4 gap-y-3 text-sm">
        <dt class="text-muted-foreground">条件</dt><dd :class="d.active && 'font-medium text-destructive'" data-testid="f-cond">{{ isEventAlarm(d) ? '一次性事件' : d.active ? '触发中' : '已恢复' }}</dd>
        <dt class="text-muted-foreground">确认</dt>
        <dd data-testid="f-ack"><template v-if="d.acked">{{ d.acked_by || '（未记录确认人）' }}<span class="ml-1.5 text-xs text-muted-foreground tabular-nums">{{ stamp(d.acked_at) }}</span></template><span v-else class="text-muted-foreground">未确认</span></dd>
        <dt class="text-muted-foreground">处置</dt>
        <dd data-testid="f-disp"><template v-if="d.closed">{{ disposition(d).text }}<span class="ml-1.5 text-xs text-muted-foreground">{{ disposition(d).by }}<template v-if="d.closed_at"> · <span class="tabular-nums">{{ stamp(d.closed_at) }}</span></template></span>
          <div v-if="disposition(d).note" class="mt-0.5 text-xs break-words whitespace-pre-line">{{ disposition(d).note }}</div></template><span v-else class="text-muted-foreground">未关闭</span></dd>
        <dt class="text-muted-foreground">负责人</dt>
        <dd data-testid="f-assignee"><template v-if="personName(d.assignee)"><span :class="d.assignee_lost && 'text-muted-foreground'" :data-lost="d.assignee_lost || undefined" data-testid="f-assignee-name">{{ personName(d.assignee) }}</span>
          <div v-if="d.assignee_lost" class="text-xs text-muted-foreground" data-testid="assignee-lost">已不在本项目，可重新指派</div></template><span v-else class="text-muted-foreground">未指派</span></dd>
      </dl>
    </section>

    <section v-if="d.windows?.length" class="flex flex-col gap-2" aria-label="维护窗口" data-testid="alarm-windows">
      <h3 class="text-sm font-semibold">维护窗口</h3>
      <ul class="flex flex-col gap-2 text-sm">
        <li v-for="w in d.windows" :key="w.id" class="flex items-start gap-3 rounded-md border px-3 py-2" data-testid="alarm-window">
          <div class="min-w-0 flex-1">
            <div>{{ w.reason }}</div>
            <div class="text-xs text-muted-foreground">{{ w.device_code || '整个项目' }} · 到 <span class="tabular-nums">{{ stamp(w.ends_at) }}</span> · {{ w.created_by_login }}</div>
          </div>
          <Button v-if="w.can_write" size="xs" variant="outline" class="shrink-0" data-write :data-testid="`window-end-${w.id}`" @click="ending = w">提前结束</Button>
        </li>
      </ul>
      <EndWindowDialog :open="!!ending" :win="ending" :on-done="written" :on-gone="refetch" @update:open="(v) => { if (!v) ending = null }" />
    </section>

    <div class="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
      <button v-if="d.prev" type="button" :class="[LINK, 'text-muted-foreground hover:text-foreground']" data-testid="alarm-prev" @click="emit('goto', String(d.prev.id))"><ChevronLeft class="size-4" />上一条<span class="text-xs tabular-nums">{{ stamp(d.prev.started_at) }}</span></button>
      <button v-if="d.next" type="button" :class="[LINK, 'text-muted-foreground hover:text-foreground']" data-testid="alarm-next" @click="emit('goto', String(d.next.id))">下一条<span class="text-xs tabular-nums">{{ stamp(d.next.started_at) }}</span><ChevronRight class="size-4" /></button>
      <a :href="dashboardUrl(dashboardAlarmQuery(d))" target="_blank" rel="noopener" :class="[LINK, 'ml-auto']" data-testid="alarm-dashboard">在看板查看曲线<ExternalLink class="size-3.5" /></a>
    </div>

    <section class="flex flex-col gap-3" aria-label="时间线">
      <h3 class="text-sm font-semibold">时间线</h3>
      <AlarmNote v-if="d.can_write" :key="d.id" :alarm-id="String(d.id)" :on-done="written" />
      <AlarmTimeline :events="d.events" :truncated="d.events_truncated" />
    </section>
  </div>
</template>
