<script setup>
// 看板右下角 AI 问答（P2-13a，规划 phase2-model-ai.md 2.4 节）：按钮只在 /api/stations 返回 ai_chat === true 时出现
// （后端只在 AI_CHAT=1 且是平台管理员时带这个字段；真正的限制在问答接口）。抽屉里：提问 → 建任务 → 每 1 秒轮询，最多 240 秒；
// 步骤进度逐行追加；need_pick 列候选（名称（位号）、区域、类型），点选后带 pick_from 重问；done 的数据来源单独一块（读 sources）；
// failed / refused / 建任务出错一律显示固定说明，不显示原始错误；不展示模型的原始思考（只读 steps / answer / candidates / sources）。
// 截止时间 = 建任务时刻（POST 响应的 created_at）+ 240 秒；连续轮询到截止时间就不再发 GET。关抽屉、换站、卸载都停轮询。
// 重新打开时：没到截止时间就接着轮询；已过截止时间（关着的时候过的）只再取一次——答案可能已经出来了（钱已经花了），
// 或者后端已按超时 failed 返回，只取一次就能把真实结果显示出来，不让人以为没结果去重问；之后不再取（协调人裁定，P2-13a 第 1 轮）。
// 手机上全屏；悬浮按钮出现时给页面底部留出按钮的高度，滚到底不被它盖住。
import { ref, computed, watch, nextTick, onBeforeUnmount } from 'vue'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Button } from '@/components/ui/button'
import AiSpark from './AiSpark.vue'
import { postAiChat, getAiChat } from '../../api/client.js'
import { features, stations, stationId } from '../../store.js'
import { POLL_MS, OPEN, endNote, askError, deadlineOf, deviceLabel, pickRows, sourceTime, PICK_TEXT, PICK_NEAR_TEXT, WAIT_TEXT, LOST_TEXT } from './chat.js'

const NOT_FOUND_TEXT = '本站没有找到你说的设备，请换个说法（例如设备名称或位号）再问'

const site = computed(() => (stations.value?.stations || []).find((s) => s.id === stationId.value)?.code || null)
const on = computed(() => features.value.aiChat && !!site.value)
const open = ref(false)
const turns = ref([])
const text = ref('')
const sending = ref(false)
const body = ref(null)
const session = `board-${Math.random().toString(36).slice(2, 12)}`
let timer = null, gen = 0, seq = 0, dead = false

const busy = computed(() => sending.value || turns.value.some((t) => OPEN.includes(t.status)))

function stop() { clearTimeout(timer); timer = null; gen++ }
function scroll() { nextTick(() => { if (body.value) body.value.scrollTop = body.value.scrollHeight }) }

function apply(t, r) {
  t.status = r?.status
  t.steps = (Array.isArray(r?.steps) ? r.steps : []).map((s) => String(s?.text ?? ''))
  if (t.status === 'done') {
    t.answer = String(r.answer ?? '')
    t.sources = Array.isArray(r.sources) ? r.sources : []
  } else if (t.status === 'need_pick') {
    t.candidates = Array.isArray(r.candidates) ? r.candidates : []
    t.answer = !t.candidates.length ? NOT_FOUND_TEXT : r.answer === PICK_NEAR_TEXT ? PICK_NEAR_TEXT : PICK_TEXT   // 只认固定句
  } else t.note = endNote(r)
}

function expire(t) { t.status = 'timeout'; t.note = WAIT_TEXT }

// once = 重新打开时已过截止时间：这一轮只取这一次（t.once 记住已经发过）。这次的结果不跟 gen 作废：
// 取的过程中又关、又开，不再发第二次，等这一次回来照样显示
async function tick(t, my, once = false) {
  if (dead || (!once && (my !== gen || !open.value))) return
  if (once) {
    if (t.once) return
    t.once = true
  } else if (Date.now() >= t.deadline) return expire(t)   // 连续轮询：到截止时间不再发 GET
  const stale = () => dead || (!once && my !== gen)
  try {
    const r = await getAiChat(t.site, t.id)
    if (stale()) return
    apply(t, r)
    scroll()
  } catch (e) {
    if (stale()) return
    if (e?.status && e.status !== 429 && e.status < 500) { t.status = 'lost'; t.note = LOST_TEXT; return }   // 404 / 403：不再轮询
  }
  if (!OPEN.includes(t.status)) return
  if (once) return expire(t)
  timer = setTimeout(() => tick(t, my), POLL_MS)
}

async function ask(question, extra = null, pickedLabel = '', from = null) {
  const s = site.value
  turns.value.push({ key: ++seq, site: s, question, pickedLabel, id: null, status: 'sending', steps: [], answer: '', candidates: [], sources: [], note: null, picked: null, deadline: 0, once: false })
  const t = turns.value[turns.value.length - 1]
  sending.value = true
  scroll()
  const before = Date.now()
  try {
    const r = await postAiChat(s, { question, session_id: session, ...(extra || {}) })
    if (s !== site.value || dead) return
    Object.assign(t, { id: r.id, status: r.status || 'queued', deadline: deadlineOf(r.created_at, before) })
    stop()
    tick(t, gen)
  } catch (e) {
    Object.assign(t, { status: 'error', note: askError(e, !!extra) })
    if (from && e?.status !== 422) from.picked = null   // 点选重问没建成（限流、网络）：候选还能再点；422 = 候选已失效
  } finally {
    sending.value = false
    scroll()
  }
}

function submit() {
  const q = text.value.trim()
  if (!q || busy.value) return
  text.value = ''
  ask(q)
}
function pick(t, c) {
  if (busy.value || t.picked != null) return
  t.picked = c.device_id
  ask(t.question, { pick_from: t.id, picked_device_id: c.device_id }, deviceLabel(c), t)
}

watch(open, (v) => {
  if (!v) return stop()
  const t = turns.value[turns.value.length - 1]
  if (t?.id && OPEN.includes(t.status)) { stop(); tick(t, gen, Date.now() >= t.deadline) }
  scroll()
})
watch(site, () => { stop(); turns.value = []; text.value = '' })
watch(on, (v) => {
  if (!v) open.value = false
  document.body.classList.toggle('has-ai-fab', !!v)
}, { immediate: true })
onBeforeUnmount(() => { dead = true; stop(); document.body.classList.remove('has-ai-fab') })
</script>

<template>
  <template v-if="on">
    <button v-if="!open" type="button" data-testid="ai-chat-open" aria-label="AI 问答"
      class="ui-scope fixed right-4 bottom-6 z-40 inline-flex h-11 items-center justify-center gap-1.5 rounded-full border border-[var(--ui-ai-line)] bg-background px-4 text-sm font-medium shadow-md hover:bg-accent max-[600px]:right-3 max-[600px]:bottom-[calc(76px+env(safe-area-inset-bottom))] max-[600px]:w-11 max-[600px]:px-0"
      @click="open = true">
      <AiSpark class="size-4 shrink-0 text-[var(--ui-ai)]" /><span class="max-[600px]:sr-only">问 AI</span>
    </button>
    <Sheet v-model:open="open">
      <SheetContent side="right" data-testid="ai-chat" close-class="size-10 top-2 right-2 inline-flex items-center justify-center"
        class="w-[440px] gap-0 p-0 sm:max-w-[440px] max-[600px]:w-full max-[600px]:max-w-none">
        <SheetHeader class="border-b px-4 py-3 pr-14">
          <SheetTitle class="flex items-center gap-1.5 text-base"><AiSpark class="size-4 text-[var(--ui-ai)]" />AI 问答</SheetTitle>
          <SheetDescription class="text-xs">问本站设备的运行、用电、告警和平台怎么用；只读，不会操作设备</SheetDescription>
        </SheetHeader>
        <div ref="body" data-sheet-body class="flex-1 space-y-5 px-4 py-3">
          <p v-if="!turns.length" class="text-sm text-muted-foreground">例如：「3 号车间的空压机昨天用了多少电」</p>
          <section v-for="t in turns" :key="t.key" data-testid="ai-chat-turn" :data-status="t.status" class="space-y-2">
            <div class="ml-auto w-fit max-w-[85%] rounded-lg bg-muted px-3 py-2 text-sm break-words whitespace-pre-wrap">{{ t.question }}
              <div v-if="t.pickedLabel" class="mt-1 text-xs text-muted-foreground">选了：{{ t.pickedLabel }}</div>
            </div>
            <p v-if="t.status === 'sending' || (OPEN.includes(t.status) && !t.steps.length)" class="text-xs text-muted-foreground">已提交，等待开始…</p>
            <ol v-if="t.steps.length" data-testid="ai-chat-steps" class="space-y-1 text-xs text-muted-foreground">
              <li v-for="(s, i) in t.steps" :key="i" class="flex gap-1.5 break-words"
                :class="OPEN.includes(t.status) && i === t.steps.length - 1 && 'animate-pulse text-foreground'">
                <span aria-hidden="true" class="w-3 shrink-0 text-center">{{ OPEN.includes(t.status) && i === t.steps.length - 1 ? '·' : '✓' }}</span><span class="min-w-0">{{ s }}</span>
              </li>
            </ol>
            <p v-if="t.answer" data-testid="ai-chat-answer" class="text-sm leading-relaxed break-words whitespace-pre-wrap">{{ t.answer }}</p>
            <ul v-if="t.candidates.length" data-testid="ai-chat-candidates" class="space-y-1.5">
              <li v-for="(row, i) in pickRows(t.candidates)" :key="t.candidates[i].device_id">
                <button type="button" :data-testid="`ai-pick-${t.candidates[i].device_id}`" :disabled="busy || t.picked != null"
                  class="min-h-11 w-full rounded-md border px-3 py-2 text-left hover:bg-accent disabled:opacity-60"
                  :class="t.picked === t.candidates[i].device_id && 'border-primary !opacity-100'" @click="pick(t, t.candidates[i])">
                  <span class="block text-sm font-medium break-words">{{ row.title }}</span>
                  <span class="block text-xs text-muted-foreground break-words">{{ row.sub }}</span>
                </button>
              </li>
            </ul>
            <div v-if="t.sources.length" data-testid="ai-chat-sources" class="rounded-md border bg-muted/40 px-3 py-2 text-xs">
              <div class="mb-1 font-medium">数据来源</div>
              <ul class="space-y-1">
                <li v-for="(s, i) in t.sources" :key="i" class="break-words">
                  <span class="font-medium">{{ s.label }}</span><span v-if="s.devices?.length">：{{ s.devices.join('、') }}</span><span v-if="sourceTime(s)" class="text-muted-foreground">，{{ sourceTime(s) }}</span>
                  <div v-if="s.points?.length" class="font-mono break-all text-muted-foreground">{{ s.points.join('、') }}</div>
                </li>
              </ul>
            </div>
            <p v-if="t.note" data-testid="ai-chat-note" role="alert" class="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100">{{ t.note }}</p>
          </section>
        </div>
        <form class="flex shrink-0 items-end gap-2 border-t p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]" @submit.prevent="submit">
          <textarea v-model="text" data-testid="ai-chat-input" rows="2" maxlength="500" :disabled="busy" placeholder="问本站的设备…"
            aria-label="问题" class="min-w-0 flex-1 resize-none rounded-md border bg-background px-3 py-2 text-base sm:text-sm"
            @keydown.enter.exact="(e) => { if (!e.isComposing) { e.preventDefault(); submit() } }" />
          <Button type="submit" data-testid="ai-chat-send" class="h-11" :disabled="busy || !text.trim()">发送</Button>
        </form>
      </SheetContent>
    </Sheet>
  </template>
</template>

