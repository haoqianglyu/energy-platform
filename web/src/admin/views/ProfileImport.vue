<script setup>
// 点表 AI 导入的任务页（P2-30b）：排队 → AI 整理 → 等人核对 → 存草稿。整理中每 3 秒查一次状态；
// 查状态走列表接口（详情带整份抽出的文字，可能几 MB，只在状态变了时读一次）。换任务 / 离开页面后晚到的结果丢掉（seq）。
import { shallowRef, ref, computed, watch, onBeforeUnmount } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, Check, CircleAlert, LoaderCircle } from '@lucide/vue'
import { toast } from 'vue-sonner'
import TitleIcon from '../components/TitleIcon.vue'
import ImportReview from '../components/ImportReview.vue'
import ConfirmImportCancel from '../components/ConfirmImportCancel.vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { createPoller } from '@/lib/usePolling.js'
import { api } from '../api.js'
import { me } from '../me.js'
import { IMPORT_STATUS, IMPORT_TONE, costText, importBusy, importCancellable, importErrText, importOn, importTime, replyLost, sizeText } from '../profileImport.js'

const POLL_MS = 3000
const route = useRoute(), router = useRouter()
const mid = computed(() => Number(route.params.id)), iid = computed(() => Number(route.params.iid))
const on = computed(() => importOn(me.value))
const d = shallowRef(null)   // 带整份原文，只整体替换，不做深层响应
const err = ref(''), stale = ref(false), ask = ref(false), cancelling = ref(false), cancelErr = ref('')
let seq = 0, act = 0   // act：换任务 / 离开页面才变
async function load() {
  const my = ++seq
  poller.stop(); err.value = ''; stale.value = false
  try {
    const r = await api.profileImport(iid.value)
    if (my !== seq) return
    if (r.model_id !== mid.value) { d.value = null; err.value = '这个型号下没有这次导入'; return }
    d.value = r
    if (importBusy(r.status)) poller.start()
  } catch (e) { if (my === seq) err.value = importErrText(e) }
}
async function tick() {
  const my = seq, id = iid.value
  let x
  try { x = (await api.profileImports({ model_id: mid.value, page_size: 20 })).items.find((i) => i.id === id) || await api.profileImport(id) }
  catch (e) {
    if (my === seq && !replyLost(e) && e.status !== 429) { seq++; poller.stop(); err.value = importErrText(e); return }   // 会话过期、开关关了、没权限：重试没用，停下说原因
    if (my === seq) stale.value = true
    throw e
  }
  if (my !== seq || !d.value) return
  stale.value = false
  if (x.status !== d.value.status && !importBusy(x.status)) return load()   // 跑完了：读一次详情，轮询停
  d.value = { ...d.value, ...x }
}
const poller = createPoller(tick, { interval: POLL_MS, immediate: false, onError: () => {} })
watch(() => [route.name, mid.value, iid.value], () => { act++; cancelling.value = false; if (route.name === 'profile-import' && on.value) { d.value = null; ask.value = false; load() } else { seq++; poller.stop() } }, { immediate: true })
onBeforeUnmount(() => { seq++; act++; poller.stop() })

async function cancel() {
  // 只看还是不是这个任务（act），不看 seq：取消途中轮询可能刚好重读过详情，取消的结果不能因此丢掉
  const my = act; cancelling.value = true; cancelErr.value = ''
  try { await api.cancelProfileImport(iid.value); if (my !== act) return; ask.value = false; toast.success('这次导入已取消'); await load() }
  catch (e) { if (my !== act) return; cancelErr.value = importErrText(e); if (e?.status === 409) load() }
  finally { if (my === act) cancelling.value = false }
}
const back = () => router.push(`/models/${mid.value}`)
const toDraft = () => router.push(`/models/${mid.value}?profile=${d.value.profile_id}`)
function saved() { toast.success('已存成点表草稿'); load() }
// 三步进度：当前这一步转圈，前面的打勾
const STEPS = ['读文件', 'AI 整理', '人工核对']
const at = computed(() => ({ uploaded: 0, running: 1, need_review: 2, saved: 3 })[d.value?.status] ?? -1)
</script>

<template>
  <div class="flex min-w-0 flex-col gap-6" data-testid="import-page">
    <button type="button" class="flex min-h-10 w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground md:min-h-0" @click="back"><ArrowLeft class="size-4" />型号详情</button>
    <p v-if="!on" class="text-sm text-muted-foreground" data-testid="import-off">点表 AI 导入没有开启，或你的账号不能用。</p>
    <p v-else-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert" data-testid="import-load-error">没读出来：{{ err }}<Button variant="link" class="h-10 px-2" @click="load">重试</Button></p>
    <div v-else-if="!d" class="flex flex-col gap-3"><Skeleton class="h-14 w-96 max-w-full" /><Skeleton class="h-40 w-full" /></div>
    <template v-else>
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2"><h1 class="flex min-w-0 items-center gap-3 font-serif text-2xl font-semibold tracking-tight [overflow-wrap:anywhere]"><TitleIcon />{{ d.filename }}</h1>
            <span class="ac-badge" :data-ac="IMPORT_TONE[d.status]" data-testid="import-status">{{ IMPORT_STATUS[d.status] }}</span></div>
          <p class="mt-1 text-sm text-muted-foreground tabular-nums [overflow-wrap:anywhere]">{{ importTime(d.created_at) }} 上传，{{ sizeText(d.size) }}<template v-if="d.scope">，只看 {{ d.scope }}</template><template v-if="d.cost_cny > 0">，AI 费用 {{ costText(d.cost_cny) }}</template></p>
        </div>
        <Button v-if="importCancellable(d.status)" variant="outline" class="max-md:h-10" data-testid="import-cancel" @click="cancelErr = ''; ask = true">取消导入</Button>
      </div>

      <ol v-if="at >= 0 && at < 3" class="flex flex-wrap gap-x-6 gap-y-2 text-sm" data-testid="import-steps">
        <li v-for="(s, i) in STEPS" :key="s" class="flex items-center gap-1.5" :class="i > at && 'text-muted-foreground'" :aria-current="i === at ? 'step' : undefined">
          <Check v-if="i < at" class="size-4 text-[var(--ui-success)]" /><LoaderCircle v-else-if="i === at && importBusy(d.status)" class="size-4 animate-spin motion-reduce:animate-none" /><span v-else class="grid size-4 place-items-center text-xs tabular-nums">{{ i + 1 }}</span>{{ s }}</li>
      </ol>
      <p class="sr-only" role="status" data-testid="import-live">{{ IMPORT_STATUS[d.status] }}</p>
      <p v-if="importBusy(d.status)" class="text-sm text-muted-foreground" data-testid="import-waiting">{{ d.status === 'uploaded' ? '文件收到了，正在排队。' : 'AI 正在整理寄存器表，一般几分钟。' }}可以先离开，回到型号详情能看到进度。</p>
      <p v-if="stale && importBusy(d.status)" class="text-sm text-[var(--ui-warning)]" data-testid="import-stale">暂时连不上服务器，正在重试。</p>
      <div v-if="d.status === 'failed'" class="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm" role="alert" data-testid="import-failed"><CircleAlert class="mt-0.5 size-4 shrink-0 text-destructive" />
        <div class="min-w-0"><p class="font-medium">这次没整理成功</p><p class="mt-1 [overflow-wrap:anywhere]">{{ d.error || '没有记下原因' }}</p></div></div>
      <p v-if="d.status === 'cancelled'" class="text-sm text-muted-foreground">这次导入已取消，没有存成点表。</p>
      <p v-if="d.status === 'saved'" class="flex flex-wrap items-center gap-x-2 text-sm" data-testid="import-saved">已存成点表草稿，还没发布。<Button variant="link" class="h-10 px-0" data-testid="import-to-draft" @click="toDraft">去看草稿</Button></p>
      <ImportReview v-if="d.status === 'need_review'" :key="d.id" :job="d" @saved="saved" @gone="load" />
    </template>
    <ConfirmImportCancel v-model:open="ask" :busy="cancelling" :error="cancelErr" :review="d?.status === 'need_review'" @confirm="cancel" />
  </div>
</template>
