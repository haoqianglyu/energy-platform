<script setup>
// 「按空压站模板生成」（规划 G2b，图 03 第一步）：问几个现场一眼能答的问题。台账和名称里看得出来的先填好，标紫色虚线「建议」；
// 旁通、干罐看不出来，要人选。生成过的再点开带着上次的答案，先列出重新生成会丢掉的手工改动。
import { ref, computed, watch } from 'vue'
import { Plus, X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { airPrefill, airParts, mergeAi, MAX_COMP, MAX_OUT, MAX_DRYER } from './starter-air.js'

const props = defineProps({ open: Boolean, layout: Object, starter: Object, lost: { type: Array, default: () => [] }, ask: Function })   // ask()：让 AI 提建议，返回 Promise<result | null>；没开就不给   // layout：没有改动时的自动图；lost：会丢掉的手工改动
const emit = defineEmits(['update:open', 'run'])   // run(params, { guess, ai })
// AI：打开时问一次，回来只填规则没认出来、人也没动过的；不等它也能直接生成
const ai = ref(null), aiState = ref(''), byAi = ref([]), hint = ref({}), touched = new Set(); let turn = 0
async function askAi() {
  const my = ++turn; ai.value = null; byAi.value = []; hint.value = {}; touched.clear(); aiState.value = ''
  if (!props.ask || again.value) return
  aiState.value = 'wait'; const r = await props.ask().catch(() => null)
  if (my !== turn || !props.open) return
  if (!r) { aiState.value = 'none'; return }
  const m = mergeAi(props.layout, g.value, q.value, r, touched); ai.value = r; g.value = m.guess; q.value = m.params; byAi.value = m.by; hint.value = m.hint; aiState.value = 'done'
}
const saw = (k) => (typeof hint.value[k] === 'boolean' ? (hint.value[k] ? '有' : '没有') : `${hint.value[k]} 级`)
const set = (k, v) => { touched.add(k); delete hint.value[k]; q.value[k] = v }
const q = ref(null), g = ref({ dryers: [], outlets: [] }), again = ref(false), left = ref([])   // left：台账里认出来、没用上的干燥机
watch(() => props.open, (o) => { if (!o) return; const r = airPrefill(props.layout, props.starter); q.value = r.params; g.value = r.guess; again.value = r.again; askAi() }, { immediate: true })
const P = computed(() => airParts(props.layout)), comps = computed(() => P.value.comps.length)
const names = computed(() => Object.fromEntries((props.layout?.devices || []).map((d) => [d.id, d.name || d.id]))), meters = computed(() => P.value.meters.filter((d) => d.device))
const HAVE = [{ v: true, t: '有' }, { v: false, t: '没有' }], KIND = [{ v: 'refrigerated', t: '冷冻式' }, { v: 'adsorption', t: '吸附式' }], MODE = [{ v: 'parallel', t: '并联' }, { v: 'series', t: '串联' }]
const num = (n, from = 0) => Array.from({ length: n - from + 1 }, (_, i) => ({ v: i + from, t: String(i + from) }))
const guessOf = (d) => !again.value && d.id && g.value.dryers.find((x) => x.id === d.id && x.kind === d.kind)
const CONF = { high: '把握高', mid: '把握中', low: '把握低' }
watch(q, () => { left.value = g.value.dryers.filter((x) => !q.value?.dryers.some((d) => d.id === x.id)) }, { deep: true, immediate: true })
const addDryer = () => { touched.add('dryers'); const l = left.value[0]; q.value.dryers.push(l ? { id: l.id, kind: l.kind } : { kind: 'refrigerated' }) }
function setOutlets(k) { const o = q.value.outlets; while (o.length > k) o.pop(); while (o.length < k) { const s = g.value.outlets.find((x) => !o.some((y) => y.meter === x.meter)); o.push(s ? { name: s.name, meter: s.meter } : { name: `用气点 ${o.length + 1}`, meter: null }) } }
const NONE = '_none', free = (o) => meters.value.filter((m) => m.device === o.meter || !q.value.outlets.some((x) => x.meter === m.device))
const over = computed(() => comps.value > MAX_COMP), miss = computed(() => (!q.value ? [] : [q.value.dryers.length && q.value.bypass == null && '旁通', q.value.dry == null && '干罐', q.value.outlets.some((o) => !o.name?.trim()) && '出口名称'].filter(Boolean)))
const run = () => { turn++; emit('run', { ...JSON.parse(JSON.stringify(q.value)), bypass: !!q.value.dryers.length && !!q.value.bypass, outlets: q.value.outlets.map((o) => ({ ...o, name: o.name.trim() })) }, { guess: g.value, ai: ai.value }) }
const ROW = 'grid grid-cols-[72px_1fr] items-start gap-x-3 border-t py-1.5 first:border-t-0', L = 'pt-1.5 text-sm font-medium', HINT = 'ml-auto flex-none text-xs text-muted-foreground'
const SEG = 'inline-flex flex-none rounded-lg border p-0.5', B = (on) => ['h-7 min-w-8 rounded-md px-2.5 text-[13px]', on ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground']
const TIP = 'rounded-md border border-dashed px-1.5 py-0.5 text-xs [border-color:var(--ui-review)] [color:var(--ui-review-ink)] [background:var(--ui-review-soft)]'
</script>

<template>
  <Dialog :open="open" @update:open="(o) => emit('update:open', o)">
    <DialogContent class="sm:max-w-[600px]" data-testid="twin-air">
      <DialogHeader class="text-left"><DialogTitle>{{ again ? '按空压站模板重新生成' : '按空压站模板生成' }}</DialogTitle>
        <DialogDescription>{{ again ? '上次的答案已经填好，改完再生成一遍。' : '先按台账和名称填好了，请核对。' }}生成后都能改，一步能撤销；发布前客户看不到。</DialogDescription></DialogHeader>
      <div v-if="q" class="max-h-[calc(100dvh-230px)] overflow-y-auto pr-1 text-sm">
        <div :class="ROW"><span :class="L">空压机</span><div class="flex min-h-8 items-center">{{ comps }} 台（来自台账）<span :class="HINT">不用选</span></div></div>
        <div :class="ROW"><span :class="L">储气罐</span><div class="flex flex-wrap items-center gap-x-5 gap-y-1.5"><span class="inline-flex items-center gap-2">湿罐<div :class="SEG" role="radiogroup" aria-label="湿罐"><button v-for="x in HAVE" :key="x.t" type="button" role="radio" :aria-checked="q.wet === x.v" :class="B(q.wet === x.v)" :data-testid="`air-wet-${x.v}`" @click="set('wet', x.v)">{{ x.t }}</button></div><span v-if="'wet' in hint" :class="TIP">AI 看是：{{ saw('wet') }}</span></span><span class="inline-flex items-center gap-2">干罐<div :class="SEG" role="radiogroup" aria-label="干罐"><button v-for="x in HAVE" :key="x.t" type="button" role="radio" :aria-checked="q.dry === x.v" :class="B(q.dry === x.v)" :data-testid="`air-dry-${x.v}`" @click="set('dry', x.v)">{{ x.t }}</button></div><span v-if="'dry' in hint" :class="TIP" data-testid="air-hint-dry">AI 看是：{{ saw('dry') }}</span><span v-else-if="q.dry == null" class="text-xs text-warning-ink">请选</span></span></div></div>
        <div :class="ROW"><span :class="L">干燥机</span>
          <div class="flex flex-col gap-2" data-testid="air-dryers">
            <div v-for="(d, i) in q.dryers" :key="i" class="flex flex-wrap items-center gap-2" :data-testid="`air-dryer-${i}`">
              <span class="min-w-0 truncate">{{ d.id ? names[d.id] || d.id : '示意（台账里没有）' }}</span>
              <div :class="SEG" role="radiogroup" :aria-label="`${d.id ? names[d.id] : '干燥机'} 是哪种`"><button v-for="x in KIND" :key="x.v" type="button" role="radio" :aria-checked="d.kind === x.v" :class="B(d.kind === x.v)" :data-kind="x.v" @click="touched.add('dryers'); d.kind = x.v">{{ x.t }}</button></div>
              <span v-if="guessOf(d)" :class="TIP" :title="guessOf(d).why">{{ guessOf(d).src === 'ai' ? 'AI 建议' : '建议' }} · {{ CONF[guessOf(d).conf] }}</span>
              <button type="button" class="ml-auto grid size-8 place-items-center rounded-md text-muted-foreground hover:bg-muted" :aria-label="`去掉第 ${i + 1} 台干燥机`" :data-testid="`air-dryer-del-${i}`" @click="touched.add('dryers'); q.dryers.splice(i, 1)"><X class="size-4" /></button>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <button v-if="q.dryers.length < MAX_DRYER" type="button" class="inline-flex h-8 items-center gap-1 rounded-md border px-2.5 text-[13px] hover:bg-muted" data-testid="air-dryer-add" @click="addDryer"><Plus class="size-3.5" />加一台</button>
              <template v-if="q.dryers.length > 1"><span class="ml-2 text-muted-foreground">接法</span><div :class="SEG" role="radiogroup" aria-label="干燥机接法"><button v-for="x in MODE" :key="x.v" type="button" role="radio" :aria-checked="q.mode === x.v" :class="B(q.mode === x.v)" :data-testid="`air-mode-${x.v}`" @click="q.mode = x.v">{{ x.t }}</button></div><span v-if="q.mode === 'series'" class="text-xs text-muted-foreground">冷冻式在前</span></template>
            </div>
          </div></div>
        <div v-if="q.dryers.length" :class="ROW"><span :class="L">旁通</span><div class="flex items-center"><div :class="SEG" role="radiogroup" aria-label="旁通"><button v-for="x in HAVE" :key="x.t" type="button" role="radio" :aria-checked="q.bypass === x.v" :class="B(q.bypass === x.v)" :data-testid="`air-bypass-${x.v}`" @click="set('bypass', x.v)">{{ x.t }}</button></div><span v-if="'bypass' in hint" :class="[TIP, 'ml-2']" data-testid="air-hint-bypass">AI 看是：{{ saw('bypass') }}</span><span v-else :class="[HINT, q.bypass == null && 'text-warning-ink']">{{ q.bypass == null ? '请选' : '绕过干燥机的管，平时关着' }}</span></div></div>
        <div :class="ROW"><span :class="L">过滤器</span><div class="flex flex-wrap items-center gap-x-4 gap-y-2">
          <span class="inline-flex items-center gap-2">干燥前<span :class="SEG" role="radiogroup" aria-label="干燥前几级"><button v-for="x in num(2)" :key="x.v" type="button" role="radio" :aria-checked="q.pre === x.v" :class="B(q.pre === x.v)" :data-testid="`air-pre-${x.v}`" @click="set('pre', x.v)">{{ x.t }}</button></span></span>
          <span class="inline-flex items-center gap-2">干燥后<span :class="SEG" role="radiogroup" aria-label="干燥后几级"><button v-for="x in num(3)" :key="x.v" type="button" role="radio" :aria-checked="q.post === x.v" :class="B(q.post === x.v)" :data-testid="`air-post-${x.v}`" @click="set('post', x.v)">{{ x.t }}</button></span></span><span v-if="'pre' in hint || 'post' in hint" :class="TIP">AI 看是：{{ ['pre' in hint && `干燥前 ${saw('pre')}`, 'post' in hint && `干燥后 ${saw('post')}`].filter(Boolean).join('、') }}</span></div></div>
        <div :class="ROW"><span :class="L">出口</span>
          <div class="flex flex-col gap-2">
            <div class="flex items-center gap-2"><div :class="SEG" role="radiogroup" aria-label="出口几路"><button v-for="x in num(MAX_OUT, 1)" :key="x.v" type="button" role="radio" :aria-checked="q.outlets.length === x.v" :class="B(q.outlets.length === x.v)" :data-testid="`air-out-${x.v}`" @click="setOutlets(x.v)">{{ x.t }}</button></div>路<span v-if="!again && g.outlets.length" :class="TIP">建议 · 按流量计名称</span></div>
            <div v-for="(o, i) in q.outlets" :key="i" class="flex flex-wrap items-center gap-2" :data-testid="`air-outlet-${i}`">
              <Input v-model="o.name" class="h-8 w-40 max-sm:h-10 max-sm:flex-1" maxlength="40" :aria-label="`第 ${i + 1} 路名称`" />
              <Select v-if="meters.length" :model-value="o.meter || NONE" @update:model-value="(v) => { o.meter = v === NONE ? null : v; o.picked = true }">
                <SelectTrigger class="h-8 w-52 max-sm:w-full" :aria-label="`第 ${i + 1} 路的流量计`"><SelectValue /></SelectTrigger>
                <SelectContent><SelectItem :value="NONE">没有流量计</SelectItem><SelectItem v-for="m in free(o)" :key="m.device" :value="m.device">{{ m.name || m.device }}</SelectItem></SelectContent></Select>
            </div></div></div>
      </div>
      <p v-if="aiState" class="text-xs text-muted-foreground" role="status" data-testid="twin-air-ai">{{ { wait: 'AI 正在看设备清单，不用等它也能生成', done: byAi.length || Object.keys(hint).length || ai?.points?.length ? 'AI 看过了，它的建议都标着，生成后还要逐条核对' : 'AI 看过了，没有要补的', none: 'AI 这次没给出建议，不影响生成' }[aiState] }}</p>
      <p v-if="over" class="rounded-md bg-warning/15 p-2.5 text-sm text-warning-ink" data-testid="twin-air-over">空压机 {{ comps }} 台，超过 {{ MAX_COMP }} 台只摆好、不连管，要手工连。</p>
      <p v-if="lost.length" class="rounded-md bg-warning/15 p-2.5 text-sm text-warning-ink" data-testid="twin-air-lost">{{ again ? '重新生成' : '生成' }}会丢掉这些手工改动：{{ lost.join('、') }}。生成后可以撤销。</p>
      <DialogFooter class="items-center"><span class="mr-auto text-xs text-muted-foreground" data-testid="twin-air-left"><template v-if="miss.length">还没选：{{ miss.join('、') }}</template><template v-else-if="!again">紫色虚线 = 系统的建议，不是确定的</template></span>
        <Button variant="outline" @click="emit('update:open', false)">取消</Button><Button :disabled="!!miss.length" data-testid="twin-air-ok" @click="run">{{ again ? '重新生成' : '生成' }}</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
