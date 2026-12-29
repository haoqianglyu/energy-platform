<script setup>
// 看板右下角 AI 问答（P2-13a，规划 phase2-model-ai.md 2.4 节）。一轮从上到下只有四样：右边的提问气泡、一行过程（AiProcess）、
// 正文（AiMarkdown）、一行来源（AiSources）；过程和来源默认收着。发出后提问贴到内容区顶部，答案在下面长，不再往下滚。
// 按钮只在 /api/stations 返回 ai_chat === true 时出现
// （后端只在 AI_CHAT=1 且是平台管理员时带这个字段；真正的限制在问答接口）。抽屉里：提问 → 建任务 → 每 1 秒轮询，最多 240 秒；
// 步骤只显示当前一步；need_pick 列候选（名称（位号）、区域、类型），点选后带 pick_from 重问；done 的来源读 sources；
// failed / refused / 建任务出错一律显示固定说明，不显示原始错误；只读 steps、answer、candidates、sources、thinking，后端不给 thinking 就没有「思考过程」。
// 截止时间 = 建任务时刻（POST 响应的 created_at）+ 240 秒；连续轮询到截止时间就不再发 GET。关抽屉、换站、卸载都停轮询。
// 重新打开时：没到截止时间就接着轮询；已过截止时间（关着的时候过的）只再取一次——答案可能已经出来了（钱已经花了），
// 或者后端已按超时 failed 返回，只取一次就能把真实结果显示出来，不让人以为没结果去重问；之后不再取（协调人裁定，P2-13a 第 1 轮）。
// 手机上全屏；悬浮按钮出现时给页面底部留出按钮的高度，滚到底不被它盖住。
import { ref, computed, watch, nextTick, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { useMediaQuery } from '@vueuse/core'
import { ArrowUp, Camera, Check, ChevronLeft, ChevronRight, FileText, Images, Plus } from '@lucide/vue'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Button } from '@/components/ui/button'
import AiSpark from './AiSpark.vue'
import AiProcess from './AiProcess.vue'
import AiMarkdown from './AiMarkdown.vue'
import AiSources from './AiSources.vue'
import AiFiles from './AiFiles.vue'
import AiQuote from './AiQuote.vue'
import AiTray from './AiTray.vue'
import { useAiFiles } from './useAiFiles.js'
import { postAiChat, getAiChat } from '../../api/client.js'
import { features, stations, stationId } from '../../store.js'
import { POLL_MS, POLL_MAX_MS, OPEN, FAILED, SENT_MAYBE_TEXT, FILE_ACCEPT, FILE_LIMIT_TEXT, FILE_ONLY_TEXT, endNote, askError, deadlineOf, deviceLabel, pickRows, PICK_TEXT, PICK_NEAR_TEXT, WAIT_TEXT, LOST_TEXT } from './chat.js'

const NOT_FOUND_TEXT = '本站没有找到你说的设备，请换个说法（例如设备名称或位号）再问'

const EXAMPLES = ['1 号空压机现在功率多少', '昨天比前天多用了多少电', '怎么导出日报']

const router = useRouter()
const station = computed(() => (stations.value?.stations || []).find((s) => s.id === stationId.value))
const site = computed(() => station.value?.code || null)
const on = computed(() => features.value.aiChat && !!site.value)
const open = ref(false)
const turns = ref([])
const text = ref('')
const sending = ref(false)
const body = ref(null)
const session = `board-${Math.random().toString(36).slice(2, 12)}`
let timer = null, gen = 0, seq = 0, dead = false

const busy = computed(() => sending.value || turns.value.some((t) => OPEN.includes(t.status)))

// 已用秒数：有没答完的才走
const now = ref(Date.now())
let clock = null
watch([busy, open], ([b, o]) => {
  clearInterval(clock); now.value = Date.now()
  if (b && o) clock = setInterval(() => { now.value = Date.now() }, 1000)
})

function stop() { clearTimeout(timer); timer = null; gen++ }
// 只在自己发问、重新打开时滚：最后一次提问贴到内容区顶部。之后答案出来、来源展开都不动，免得把人从正在看的地方拉走
function scroll() {
  nextTick(() => {
    const el = body.value?.querySelector('[data-testid=ai-chat-turn]:last-of-type')
    if (el) body.value.scrollTop += el.getBoundingClientRect().top - body.value.getBoundingClientRect().top - 12
  })
}

function apply(t, r) {
  t.status = r?.status
  t.steps = (Array.isArray(r?.steps) ? r.steps : []).map((s) => ({ text: String(s?.text ?? ''), at: s?.at }))
  if (Array.isArray(r?.attachments)) t.files = r.attachments.map((f) => ({ ...f, url: f.url || t.files.find((x) => x.id === f.id)?.url, thumb_url: f.thumb_url || t.files.find((x) => x.id === f.id)?.thumb_url }))
  t.thinking = typeof r?.thinking === 'string' ? r.thinking.trim() : ''   // 模型真实的思考文字；后端现在还不给，给了才显示
  if (!OPEN.includes(t.status)) t.end = Date.parse(r?.finished_at ?? '') || Date.now()
  if (t.status === 'done') {
    t.answer = String(r.answer ?? '')
    t.sources = Array.isArray(r.sources) ? r.sources : []
  } else if (t.status === 'need_pick') {
    t.candidates = Array.isArray(r.candidates) ? r.candidates : []
    t.answer = !t.candidates.length ? NOT_FOUND_TEXT : r.answer === PICK_NEAR_TEXT ? PICK_NEAR_TEXT : PICK_TEXT   // 只认固定句
  } else t.note = endNote(r)
}

function expire(t) { t.status = 'timeout'; t.note = WAIT_TEXT; t.end = Date.now() }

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
  } catch (e) {
    if (stale()) return
    if (e?.status && e.status !== 429 && e.status < 500) { t.status = 'lost'; t.note = LOST_TEXT; t.end = Date.now(); return }   // 404 / 403：不再轮询
  }
  if (!OPEN.includes(t.status)) return
  if (once) return expire(t)
  timer = setTimeout(() => tick(t, my), POLL_MS)
}

async function ask(question, extra = null, pickedLabel = '', from = null, files = []) {
  const s = site.value
  turns.value.push({ key: ++seq, site: s, question, pickedLabel, id: null, status: 'sending', steps: [], answer: '', candidates: [], sources: [], note: null, picked: null, deadline: 0, once: false,
    extra, files, start: Date.now(), end: 0, thinking: '', stepsOpen: false, thinkingOpen: false, sourcesOpen: false })
  const t = turns.value[turns.value.length - 1]
  sending.value = true
  scroll()
  const before = Date.now()
  try {
    const r = await postAiChat(s, { question, session_id: session, ...(files.length ? { attachments: files.map((f) => f.id) } : {}), ...(extra || {}) })
    if (s !== site.value || dead) return
    Object.assign(t, { id: r.id, status: r.status || 'queued', deadline: deadlineOf(r.created_at, before) })
    t.start = t.deadline - POLL_MAX_MS
    stop()
    tick(t, gen)
  } catch (e) {
    Object.assign(t, { status: 'error', note: askError(e, !!extra) })
    if (from && e?.status !== 422) from.picked = null   // 点选重问没建成（限流、网络）：候选还能再点；422 = 候选已失效
  } finally {
    sending.value = false
  }
}

// ---------- 附件（开关 ai_chat_files，默认关：没有入口，拖放和粘贴也不处理） ----------
const canFile = computed(() => features.value.aiChatFiles)
const tray = useAiFiles(site)
const { items: trayItems, over: trayOver } = tray   // 模板只自动解包顶层的 ref
const coarse = useMediaQuery('(pointer: coarse)')
const picker = ref(null), dragging = ref(false), view = ref(null)
const PICKS = [['拍照', Camera, { accept: 'image/*', capture: 'environment' }], ['从相册选', Images, { accept: 'image/*', multiple: true }], ['选文件', FileText, { accept: FILE_ACCEPT, multiple: true }]]
function choose(opt = { accept: FILE_ACCEPT, multiple: true }) {
  const el = picker.value
  el.accept = opt.accept; el.multiple = !!opt.multiple
  if (opt.capture) el.setAttribute('capture', opt.capture); else el.removeAttribute('capture')
  el.value = ''; el.click()
}
const hasFiles = (e) => canFile.value && [...(e.dataTransfer?.types || [])].includes('Files')
function dragOver(e) { if (hasFiles(e)) { e.preventDefault(); dragging.value = true } }
function dragLeave(e) { if (!e.currentTarget.contains(e.relatedTarget)) dragging.value = false }
function drop(e) { if (hasFiles(e)) { e.preventDefault(); dragging.value = false; tray.add(e.dataTransfer.files) } }
function paste(e) { if (canFile.value && e.clipboardData?.files?.length) tray.add(e.clipboardData.files) }
// 看大图：同一轮里的图片可以左右翻；文件交给浏览器打开
function show(f, all = [f]) {
  if (f.kind !== 'image') { if (f.url) window.open(f.url, '_blank', 'noopener'); return }
  const list = all.filter((x) => x.kind === 'image' && x.url && (!x.state || x.state !== 'expired'))
  view.value = { list, i: Math.max(0, list.indexOf(f)) }
}
const turnPic = (d) => { const v = view.value; v.i = (v.i + d + v.list.length) % v.list.length }

const fileNote = computed(() => (tray.failed.value ? '有附件没传上去，重试或移除后再发' : ''))
const ready = computed(() => !busy.value && !tray.uploading.value && !tray.failed.value && (!!text.value.trim() || trayItems.value.length > 0))
const box = ref(null)
watch(text, () => nextTick(() => { const el = box.value; if (el) { el.style.height = 'auto'; el.style.height = `${el.scrollHeight}px` } }))

const freeUrls = () => turns.value.flatMap((t) => t.files).forEach((f) => { if (f.url?.startsWith('blob:')) URL.revokeObjectURL(f.url) })

function submit() {
  if (!ready.value) return
  const q = text.value.trim() || FILE_ONLY_TEXT
  text.value = ''
  ask(q, null, '', null, tray.take())
}
function enter(e) {
  if (e.isComposing || coarse.value) return   // 手机上回车是换行，发送靠按钮
  e.preventDefault(); submit()
}
function example(q) { text.value = q; box.value?.focus() }
const quoted = (t) => t.sources.some((s) => s.quote?.rows?.length)
const canRetry = (t) => FAILED.includes(t.status) || (t.status === 'error' && [SENT_MAYBE_TEXT, '提交失败，请稍后再问'].includes(t.note))
const again = (t) => { if (!busy.value) ask(t.question, t.extra, t.pickedLabel, null, t.files) }
function go(to) { open.value = false; router?.push(to) }
function pick(t, c) {
  if (busy.value || t.picked != null) return
  t.picked = c.device_id
  ask(t.question, { pick_from: t.id, picked_device_id: c.device_id }, deviceLabel(c), t, t.files)
}

watch(open, (v) => {
  if (!v) return stop()
  const t = turns.value[turns.value.length - 1]
  if (t?.id && OPEN.includes(t.status)) { stop(); tick(t, gen, Date.now() >= t.deadline) }
  scroll()
})
watch(site, () => { stop(); freeUrls(); turns.value = []; text.value = ''; tray.clear(); view.value = null })
watch(canFile, (v) => { if (!v) { tray.clear(); dragging.value = false } })
watch(on, (v) => {
  if (!v) open.value = false
  document.body.classList.toggle('has-ai-fab', !!v)
}, { immediate: true })
onBeforeUnmount(() => { dead = true; stop(); clearInterval(clock); tray.clear(); freeUrls(); document.body.classList.remove('has-ai-fab') })
</script>

<template>
  <template v-if="on">
    <button v-if="!open" type="button" data-testid="ai-chat-open" aria-label="AI 问答"
      class="ui-scope fixed right-4 bottom-6 z-40 inline-flex h-11 items-center justify-center gap-1.5 rounded-full border border-[var(--ui-ai-line)] bg-background px-4 text-sm font-medium shadow-md hover:bg-accent max-[600px]:right-3 max-[600px]:bottom-[calc(76px+env(safe-area-inset-bottom))] max-[600px]:w-11 max-[600px]:px-0"
      @click="open = true">
      <AiSpark class="size-4 shrink-0 text-[var(--ui-ai)]" /><span class="max-[600px]:sr-only">问 AI</span>
    </button>
    <Sheet v-model:open="open">
      <SheetContent side="right" data-testid="ai-chat" close-class="size-10 top-1 right-2 inline-flex items-center justify-center max-[600px]:top-[calc(0.25rem+env(safe-area-inset-top))]"
        class="w-[480px] gap-0 p-0 sm:max-w-[480px] max-[600px]:w-full max-[600px]:max-w-none"
        @dragenter="dragOver" @dragover="dragOver" @dragleave="dragLeave" @drop="drop">
        <SheetHeader class="flex h-12 flex-row items-center gap-2 space-y-0 border-b px-4 py-0 pr-14 max-[600px]:h-[calc(3rem+env(safe-area-inset-top))] max-[600px]:pt-[env(safe-area-inset-top)]">
          <SheetTitle class="flex shrink-0 items-center gap-1.5 text-base"><AiSpark class="size-4 text-[var(--ui-ai)]" />AI 问答</SheetTitle>
          <span class="min-w-0 truncate text-[13px] text-muted-foreground">{{ station?.name }}</span>
          <SheetDescription class="sr-only">问本站设备的运行、用电、告警和平台怎么用；只读，不会操作设备</SheetDescription>
        </SheetHeader>
        <div ref="body" data-sheet-body class="flex-1 space-y-6 px-4 py-3">
          <div v-if="!turns.length" data-testid="ai-chat-empty" class="space-y-4 text-sm leading-[1.7] max-[600px]:text-[15px]">
            <p>问本站设备的运行、用电、告警，或者平台怎么用。<br><span class="text-muted-foreground">只读，不会操作设备。</span></p>
            <div class="flex flex-col items-start gap-2">
              <Button v-for="q in EXAMPLES" :key="q" type="button" variant="outline" size="sm" class="font-normal max-[600px]:h-11" @click="example(q)">{{ q }}</Button>
            </div>
          </div>
          <section v-for="t in turns" :key="t.key" data-testid="ai-chat-turn" :data-status="t.status" class="last:min-h-full">
            <AiFiles v-if="t.files.length" :files="t.files" class="mb-1.5" @view="(f) => show(f, t.files)" />
            <div data-testid="ai-chat-question" class="mb-2 ml-auto w-fit max-w-[85%] rounded-lg bg-muted px-3 py-2 text-sm leading-[1.7] break-words whitespace-pre-wrap max-[600px]:text-[15px]">{{ t.pickedLabel || t.question }}</div>
            <AiProcess :turn="t" :now="now" />
            <p v-if="t.answer && quoted(t)" data-testid="ai-quote-hint" class="mt-1 text-xs text-muted-foreground max-[600px]:text-[13px]">AI 的解释，数字以下面原文为准</p>
            <AiMarkdown v-if="t.answer" data-testid="ai-chat-answer" class="ai-new mt-1" :text="t.answer" />
            <AiQuote v-if="quoted(t)" class="ai-new mt-3" :sources="t.sources" :files="t.files" @view="(f) => show(f, t.files)" />
            <ul v-if="t.candidates.length" data-testid="ai-chat-candidates" class="mt-2 divide-y overflow-hidden rounded-lg border">
              <li v-for="(row, i) in pickRows(t.candidates)" :key="t.candidates[i].device_id">
                <button type="button" :data-testid="`ai-pick-${t.candidates[i].device_id}`" :disabled="busy || t.picked != null"
                  class="flex min-h-[52px] w-full items-center gap-2 px-3 py-2 text-left outline-none hover:bg-accent focus-visible:bg-accent focus-visible:ring-3 focus-visible:ring-inset focus-visible:ring-ring/50 disabled:hover:bg-transparent max-[600px]:min-h-14"
                  :class="t.picked != null && t.picked !== t.candidates[i].device_id && 'opacity-50'" @click="pick(t, t.candidates[i])">
                  <span class="min-w-0 flex-1"><span class="block text-sm font-medium break-words"><template v-for="(w, k) in row.title.split(/(?<=[，（])/)" :key="k"><span :class="w.length < 16 && 'whitespace-nowrap'">{{ w }}</span><wbr></template></span><span class="block text-xs text-muted-foreground break-words">{{ row.sub }}</span></span>
                  <Check v-if="t.picked === t.candidates[i].device_id" aria-label="已选" class="size-4 shrink-0 text-primary" /><ChevronRight v-else aria-hidden="true" class="size-4 shrink-0 text-muted-foreground" />
                </button>
              </li>
            </ul>
            <div v-if="t.note" class="mt-1 text-sm leading-[1.7] max-[600px]:text-[15px]">
              <span data-testid="ai-chat-note" role="alert">{{ t.note }}</span>
              <Button v-if="canRetry(t)" type="button" variant="link" data-testid="ai-chat-again" class="ml-2 h-auto p-0 max-[600px]:ml-0 max-[600px]:flex max-[600px]:h-11" :disabled="busy" @click="again(t)">重新问</Button>
            </div>
            <AiSources v-if="t.sources.length" v-model:open="t.sourcesOpen" class="mt-2" :sources="t.sources" :files="t.files" @go="go" @view="(f) => show(f, t.files)" />
          </section>
        </div>
        <form class="shrink-0 px-3 pt-3 pb-[max(0.5rem,env(safe-area-inset-bottom))]" @submit.prevent="submit">
          <div class="rounded-xl border bg-background focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/50">
            <AiTray v-if="canFile && (trayItems.length || trayOver)" :items="trayItems" :over="trayOver" @remove="tray.remove" @retry="tray.retry" @view="(f) => show(f, trayItems)" />
            <textarea ref="box" v-model="text" data-testid="ai-chat-input" rows="1" maxlength="500" placeholder="问本站的设备…" aria-label="问题"
              class="block max-h-[10rem] w-full resize-none overflow-y-auto bg-transparent px-3 pt-2.5 pb-1.5 text-sm leading-6 outline-none max-[600px]:text-base" @keydown.enter.exact="enter" @paste="paste" />
            <div class="flex items-center gap-2 px-2 pb-2">
              <template v-if="canFile">
                <input ref="picker" type="file" class="hidden" data-testid="ai-file-input" @change="(e) => tray.add(e.target.files)">
                <DropdownMenu v-if="coarse">
                  <DropdownMenuTrigger as-child><Button type="button" variant="ghost" size="icon" data-testid="ai-file-add" aria-label="添加图片或文件" class="size-11 rounded-full"><Plus /></Button></DropdownMenuTrigger>
                  <DropdownMenuContent align="start" side="top" class="min-w-40"><DropdownMenuItem v-for="[k, icon, opt] in PICKS" :key="k" class="min-h-11" @select="choose(opt)"><component :is="icon" />{{ k }}</DropdownMenuItem></DropdownMenuContent>
                </DropdownMenu>
                <Button v-else type="button" variant="ghost" size="icon-sm" data-testid="ai-file-add" aria-label="添加图片或文件" :title="`添加图片或文件（${FILE_LIMIT_TEXT}）`" class="rounded-full" @click="choose()"><Plus /></Button>
              </template>
              <span class="min-w-0 flex-1 text-right text-xs text-muted-foreground"><span v-if="fileNote" class="text-[var(--ui-destructive-ink)]">{{ fileNote }}</span><span v-else-if="text.length > 450" class="tabular-nums" :class="text.length >= 500 && 'text-[var(--ui-destructive-ink)]'">{{ text.length }} / 500</span></span>
              <Button type="submit" size="icon-sm" data-testid="ai-chat-send" aria-label="发送" class="relative rounded-full before:absolute before:-inset-1.5 max-[600px]:size-10" :disabled="!ready"><ArrowUp /></Button>
            </div>
          </div>
          <p class="mt-1.5 text-center text-[11px] leading-4 text-muted-foreground max-[600px]:text-xs">回答由 AI 生成，数字以来源为准<template v-if="canFile">；附件会发给大模型服务读取</template></p>
        </form>
        <div v-if="dragging" data-testid="ai-drop" class="pointer-events-none absolute inset-0 z-10 bg-background/[0.97] p-4">
          <div class="flex h-full flex-col items-center justify-center gap-1 rounded-xl border-2 border-dashed border-primary text-sm">松开，添加到这次提问<span class="text-xs text-muted-foreground">{{ FILE_LIMIT_TEXT }}</span></div>
        </div>
      </SheetContent>
    </Sheet>
    <Dialog :open="!!view" @update:open="(v) => { if (!v) view = null }">
      <DialogContent v-if="view" class="w-auto gap-3 p-3 pt-11 sm:max-w-[min(90vw,960px)]">
        <DialogTitle class="sr-only">{{ view.list[view.i]?.name }}</DialogTitle><DialogDescription class="sr-only">附件大图</DialogDescription>
        <img :src="view.list[view.i]?.url" :alt="view.list[view.i]?.name" class="mx-auto max-h-[75dvh] max-w-full object-contain">
        <div v-if="view.list.length > 1" class="flex items-center justify-center gap-3 text-xs text-muted-foreground"><Button type="button" variant="ghost" size="icon" aria-label="上一张" @click="turnPic(-1)"><ChevronLeft /></Button>{{ view.i + 1 }} / {{ view.list.length }}<Button type="button" variant="ghost" size="icon" aria-label="下一张" @click="turnPic(1)"><ChevronRight /></Button></div>
      </DialogContent>
    </Dialog>
  </template>
</template>
<style scoped>
.ai-new{animation:ai-new .18s both}
@keyframes ai-new{from{opacity:0}}
@media (prefers-reduced-motion:reduce){.ai-new{animation:none}}
</style>
