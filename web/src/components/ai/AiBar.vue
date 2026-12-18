<script setup>
// 总览顶部 AI 巡检条（设计稿 A-overview；2026-11 换 shadcn 外观，设计稿 docs/design/shadcn/kanban.html）：
// 收起 = 一句话结论 + 今日计数 + 上次 / 下次时间；展开 = 结论、今日发现（就地展开原因 / 建议 / 节省）、依据、有用 / 没用。
// 边界态：巡检中（running）/ 网关离线 / 巡检失败 / 数据过期 → 显示上次成功结果并标「结果截至 …」+ 原因；不转圈等 AI。
import { computed, ref } from 'vue'
import { patrolState, savingText, savingSortKey, aiHhmm, unverifiedFor } from '../../ai.js'
import { ChevronDown } from '@lucide/vue'
import { cn } from '@/lib/utils'
import AiSpark from './AiSpark.vue'
import AiText from './AiText.vue'
import AiRead from '../kd/AiRead.vue'
import AiFeedback from '../kd/AiFeedback.vue'
import LevelBadge from '../kd/LevelBadge.vue'
import Est from '../kd/Est.vue'
import Fresh from '../kd/Fresh.vue'
import { patrolTier } from '@/lib/fresh.js'
import { usePreferredReducedMotion } from '@vueuse/core'
import { Tool, ToolHeader, ToolContent } from '@/components/ai-elements/tool'
import { Shimmer } from '@/components/ai-elements/shimmer'

const props = defineProps({ ai: Object, patrols: Array, site: [String, Number] })
const emit = defineEmits(['open'])
const open = ref(false)
const st = computed(() => patrolState(props.ai))
const shown = computed(() => st.value.shown)
const today = computed(() => props.ai?.today || {})
const ORDER = { 待改进: 0, 提示: 1, 正常: 2 }
function detail(f) {
  const s = shown.value
  const fromShown = s?.findings?.find((x) => x.key === f.key)
  if (fromShown && (f.insight_id == null || f.insight_id === s.id)) return { ins: s, f: fromShown }
  const p = (props.patrols || []).find((x) => x.id === f.insight_id)
  const pf = p?.findings?.find((x) => x.key === f.key)
  if (pf) return { ins: p, f: pf }
  return fromShown ? { ins: s, f: fromShown } : null
}
// 今日发现：今天所有成功巡检出现过的（后端按 key 去重取最新）；没有今日计数时退回本次巡检的发现
const list = computed(() => {
  // 今日字段在就用它（空列表 = 今天还没有成功巡检，不拿昨天的结果冒充「今日」）
  const base = Array.isArray(today.value.findings) ? today.value.findings
    : (shown.value?.findings || []).map((f) => ({ key: f.key, title: f.title, level: f.level, insight_id: shown.value.id }))
  // 级别 → 年节省量（大的在前）
  const kwh = (x) => savingSortKey(x?.d?.f?.saving)   // 可忽略的节省排在同级最后（产品决策 A1）
  return base.map((f) => { const d = detail(f); return { ...f, d, sv: savingText(d?.f?.saving) } })
    .sort((a, b) => (ORDER[a.level] ?? 9) - (ORDER[b.level] ?? 9) || kwh(b) - kwh(a))
})
const nImprove = computed(() => today.value.improve ?? list.value.filter((f) => f.level === '待改进').length)
const nNote = computed(() => (today.value.attention != null && today.value.improve != null ? today.value.attention - today.value.improve : list.value.filter((f) => f.level === '提示').length))
const nOk = computed(() => today.value.normal ?? list.value.filter((f) => f.level === '正常').length)
// 收起时一句话：先放结论里「最需 / 优先 / 建议」那句（现状复述放后面，省略号截掉的是它）
const headline = computed(() => {
  const s = shown.value?.summary || ''
  const parts = s.split(/(?<=[。！；])/).filter(Boolean)
  const i = parts.findIndex((p) => /最需|优先|建议|应尽快|需处理/.test(p))
  return i > 0 ? [parts[i], ...parts.filter((_, j) => j !== i)].join('') : s
})
const openKey = ref(null)
function toggle() { open.value = !open.value; if (open.value) emit('open') }
function toggleF(f) { openKey.value = openKey.value === f.key ? null : f.key; if (!f.d) emit('open') }
// 网关离线 / 巡检失败 / 数据过期：左侧细线变琥珀色 + 顶部虚线
const warn = computed(() => ['offline', 'failed', 'stale'].includes(st.value.kind))
const t = (x) => aiHhmm(x)
const dur = computed(() => (shown.value?.duration_s ? `巡检用时 ${Math.round(shown.value.duration_s)} s` : ''))
const every = computed(() => props.ai?.schedule?.every_hours > 1 ? `每 ${props.ai.schedule.every_hours} 小时` : '每小时')
const basis = computed(() => (shown.value?.basis || []).filter((b) => b && b.label))
// 依据三态：出错 / 未取到（ok=false）/ 已取到；不引入 AI SDK 的状态枚举
const basisState = (b) => (b.error ? 'error' : b.ok === false ? 'missing' : 'ok')
const reduce = usePreferredReducedMotion()
</script>

<template>
  <section aria-label="AI 巡检"
           :class="cn('relative overflow-hidden rounded-xl border bg-card text-[13px] text-card-foreground shadow-xs before:absolute before:inset-y-0 before:left-0 before:w-[3px] before:bg-ai',
                      warn && 'border-t-2 border-t-warning [border-top-style:dashed] before:bg-warning')">
    <button type="button" class="flex min-h-[52px] w-full items-center gap-3 py-2 pl-[18px] pr-3 text-left max-[900px]:flex-wrap max-[900px]:gap-x-3 max-[900px]:gap-y-1.5" :aria-expanded="open" @click="toggle">
      <span class="inline-flex shrink-0 items-center gap-1.5 font-semibold text-ai [&_svg]:size-3.5"><AiSpark />AI 巡检</span>
      <span class="flex shrink-0 flex-wrap items-center gap-x-2.5 gap-y-1 whitespace-nowrap text-muted-foreground max-[900px]:min-w-0 max-[900px]:shrink">
        <template v-if="st.kind === 'running'"><span class="inline-flex items-center gap-1.5 text-ai"><i class="size-[7px] animate-pulse rounded-full bg-ai motion-reduce:animate-none" aria-hidden="true" /><template v-if="reduce === 'reduce'">巡检中（{{ st.since }} 开始）</template><Shimmer v-else as="span" :duration="2.5">巡检中（{{ st.since }} 开始）</Shimmer></span><template v-if="shown"><span class="h-3.5 w-px bg-border" />结果截至 <b class="font-semibold text-foreground tabular-nums">{{ t(shown.created_at) }}</b></template></template>
        <template v-else-if="warn"><span class="inline-flex h-5 items-center gap-1.5 rounded-full border border-warning/60 px-2 text-warning-ink"><i class="size-[7px] rounded-full bg-warning" aria-hidden="true" />{{ st.reason }}</span><template v-if="shown"><span class="h-3.5 w-px bg-border" />结果截至 <b class="font-semibold text-foreground tabular-nums">{{ t(shown.created_at) }}</b></template><template v-if="st.next"> · {{ st.next }} 重试</template></template>
        <template v-else-if="st.kind === 'none'">还没有巡检结果<template v-if="st.next"> · 下次 {{ st.next }}</template></template>
        <template v-else><b class="font-semibold text-foreground tabular-nums">{{ t(shown.created_at) }}</b> 巡检 · <Fresh :at="shown.created_at" :tier="patrolTier(ai?.schedule?.every_hours)" /></template>
        <template v-if="shown && list.length"><span class="h-3.5 w-px bg-border" />今日发现
          <span class="inline-flex items-center gap-1.5"><i class="size-1.5 rounded-full bg-warning" aria-hidden="true" /><b class="font-semibold text-foreground">{{ nImprove }}</b> 待改进</span>
          <span class="inline-flex items-center gap-1.5"><i class="size-1.5 rounded-full bg-muted-foreground" aria-hidden="true" /><b class="font-semibold text-foreground">{{ nNote }}</b> 提示</span>
          <span class="inline-flex items-center gap-1.5"><i class="size-1.5 rounded-full bg-success" aria-hidden="true" /><b class="font-semibold text-foreground">{{ nOk }}</b> 正常</span></template>
      </span>
      <span class="min-w-0 flex-1 truncate max-[900px]:order-5 max-[900px]:basis-full max-[900px]:whitespace-normal">
        <span v-if="open || !shown" class="text-muted-foreground">{{ every }}自动巡检一次<template v-if="st.next"> · 下次 {{ st.next }}</template></span>
        <span v-else class="font-serif"><AiText :text="headline" :bad="unverifiedFor(shown, 'summary')" /></span>
      </span>
      <span class="inline-flex h-6 shrink-0 items-center gap-1 rounded-md border bg-background px-2 text-xs font-medium shadow-xs dark:border-input dark:bg-input/[0.13]">{{ open ? '收起' : '结论与依据' }}<ChevronDown :class="cn('size-3 transition-transform', open && 'rotate-180')" /></span>
    </button>

    <div v-if="open && shown" class="grid grid-cols-[minmax(0,1fr)_380px] gap-x-8 border-t py-4 pl-[18px] pr-5 max-[1100px]:grid-cols-1 max-[1100px]:gap-y-4">
      <div class="min-w-0">
        <h5 class="mb-2 text-xs font-medium text-muted-foreground">结论<template v-if="st.asOf"> · 结果截至 {{ st.asOf }}</template></h5>
        <p class="text-sm leading-[1.85]"><AiText :text="shown.summary" :bad="unverifiedFor(shown, 'summary')" /></p>
        <h5 class="mb-1 mt-4 flex items-center gap-2 text-xs font-medium text-muted-foreground">今日发现 <span class="inline-flex h-[18px] items-center rounded-full border border-ai-line bg-ai-soft px-1.5 text-[11px] font-normal text-ai">建议，需人工确认</span></h5>
        <ul v-if="list.length">
          <li v-for="f in list" :key="f.key" class="border-t first:border-t-0">
            <button type="button" class="grid min-h-[38px] w-full grid-cols-[58px_minmax(0,1fr)_auto_auto_72px] items-center gap-2.5 py-1.5 text-left max-[600px]:grid-cols-[58px_minmax(0,1fr)_60px]" :aria-expanded="openKey === f.key" @click="toggleF(f)">
              <LevelBadge :level="f.level" class="justify-self-start" />
              <span class="truncate">{{ f.title }}</span>
              <span class="max-[600px]:hidden"><span v-if="f.sv" class="aiv">{{ f.sv.v }}<small>{{ f.sv.u }}</small></span></span>
              <span class="max-[600px]:hidden"><Est v-if="f.sv?.est" /></span>
              <span class="text-right text-xs text-muted-foreground">{{ openKey === f.key ? '收起 ‹' : '看解读 ›' }}</span>
            </button>
            <div v-if="openKey === f.key" class="mb-3 ml-0.5 border-l-2 border-ai-line pl-3">
              <AiRead v-if="f.d" :site="site" :insight="f.d.ins" :finding="f.d.f" label="AI 解读" show-evidence evidence-open />
              <p v-else class="py-1.5 text-[13px] text-muted-foreground"><template v-if="reduce === 'reduce'">正在取这条发现的详情…</template><Shimmer v-else as="span" :duration="2.5">正在取这条发现的详情…</Shimmer></p>
            </div>
          </li>
        </ul>
        <p v-else class="py-1.5 text-[13px] text-muted-foreground">今天的巡检没有发现需要关注的事。</p>
      </div>
      <div class="min-w-0">
        <h5 class="mb-2 text-xs font-medium text-muted-foreground">依据（巡检时查了这些数据）</h5>
        <div class="flex flex-col gap-1.5 text-[12.5px] text-muted-foreground">
          <Tool v-for="(b, i) in basis" :key="i" :default-open="basisState(b) !== 'ok'"
                :class="basisState(b) !== 'ok' && 'border-warning/60'" data-basis>
            <ToolHeader :title="b.label" :range="b.range" :state="basisState(b)" :by-model="!!b.by_model" />
            <ToolContent class="border-t px-2.5 py-2 text-xs leading-relaxed text-muted-foreground">
              <p v-if="b.note">{{ b.note }}</p>
              <p v-if="b.error" class="text-destructive">出错：{{ b.error }}</p>
              <p v-else-if="b.ok === false" class="text-warning-ink">这项数据巡检时没取到，相关结论仅供参考。</p>
              <p v-if="b.tool" class="mt-1 font-mono text-[11px] text-muted-foreground/80">{{ b.tool }}</p>
              <p v-if="!b.note && !b.error && b.ok !== false && !b.tool">无更多说明。</p>
            </ToolContent>
          </Tool>
        </div>
      </div>
      <div class="col-span-full mt-3 flex flex-wrap items-center gap-x-3.5 gap-y-2 border-t pt-3 text-xs text-muted-foreground">
        <span><span class="aiv">0.316</span> 等宽带底 = 平台计算 / 估算的字段</span><span>·</span><span>正文由 AI 撰写</span>
        <template v-if="dur"><span>·</span><span>{{ dur }}</span></template>
        <template v-if="st.next"><span>·</span><span>下次 {{ st.next }}</span></template>
        <span class="ml-auto"><AiFeedback :site="site" :insight="shown" fkey="" /></span>
      </div>
    </div>
  </section>
</template>
