<script setup>
// 点表 AI 导入：左右对照、逐格核对、存草稿（P2-30b-2）。点开一行 → 左边原文（这几格的出处加亮）、右边 10 个格子；手机上原文在上、格子在下。
// 每次改值 / 核对都由后端重新检查一遍，整份结果换成返回的那份。核对带着看到时的签名，别人先改过就 409 → 重读、让人再看一眼。
// 同一时间只有一个写请求（busy）；只有打开着的那一行能有没保存的修改，换行、离开或刷新页面、存草稿前都先拦。父组件按任务 id 给 key，换任务就重建。
// form = 输入框，base = 填进去时后端的值。每次换成新的结果都 sync：没动过的格跟着更新，动过的留着；重新读到时发现别人也改了同一格就说出来（clash）；改值接口没有版本条件，没重读之前发现不了。
import { ref, reactive, computed, nextTick, onBeforeUnmount } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { Check, ChevronDown, CircleAlert } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import ChoiceSelect from '@/components/form/ChoiceSelect.vue'
import TickBox from './TickBox.vue'
import ImportCards from './ImportCards.vue'
import { api } from '../api.js'
import { me } from '../me.js'
import { KEYS } from '../pointKeys.js'
import SuggestInput from '@/components/form/SuggestInput.vue'
const keyOptions = Object.entries(KEYS).map(([k, v]) => ({ value: k, label: v[1] }))
import { pointTypesExt } from '../pointmapUpload.js'
import { importErrText, replyLost } from '../profileImport.js'
import { FIELDS, FIELD_NAME, RW_NAME, ROW_STATE, cellOf, choices, contextLines, droppedByUser, editValue, flagText, isMissed, isWrite, keyName, pointText, rowState, show, sourceLines, srcIds } from '../importReview.js'

const props = defineProps({ job: { type: Object, required: true } })
const emit = defineEmits(['saved', 'gone'])
const s = ref(null), loadErr = ref(''), err = ref(''), busy = ref(''), openRow = ref(null), focus = ref(''), todoOnly = ref(false), note = ref('')
const form = reactive({}), base = reactive({}), clash = reactive({}), errAt = ref('')   // errAt：报错显示在刚才点的地方（row / draft / top），长表里才看得见
const before = new Map()   // 行 → 点「不导入」之前的读写值，恢复时改回它
let alive = true
const unload = (e) => { if (dirty.value) { e.preventDefault(); e.returnValue = '' } }   // returnValue：Safari 和旧浏览器认这个
window.addEventListener('beforeunload', unload)
onBeforeUnmount(() => { alive = false; window.removeEventListener('beforeunload', unload) })
const ext = computed(() => pointTypesExt(me.value))
const src = sourceLines(props.job.extracted?.blocks)
const origRows = (props.job.result?.rows || []).filter((r) => r && typeof r === 'object' && !Array.isArray(r))   // 行号同后端：只数对象行

async function load() {
  loadErr.value = ''
  try { const r = await api.importReview(props.job.id); if (alive) take(r); return true } catch (e) {
    if (!alive) return false
    if (e?.status === 409) emit('gone'); else loadErr.value = importErrText(e)   // 409 = 任务已取消 / 失败
    return false
  }
}
function take(r) { if (r.status !== 'need_review') return emit('gone'); s.value = r; sync() }
async function reload() { if (busy.value) return; busy.value = 'load'; if (await load() && alive) err.value = ''; busy.value = '' }
load()

const rows = computed(() => (s.value?.rows || []).map((r, i) => ({ r, i, st: rowState(r, i, s.value.pending) })))
const n = computed(() => Object.fromEntries(Object.keys(ROW_STATE).map((k) => [k, rows.value.filter((x) => x.st === k).length])))
const missed = computed(() => rows.value.filter((x) => (x.st === 'error' || x.st === 'pending') && isMissed(x.r)).length)
const todo = computed(() => n.value.error + n.value.pending)
const shown = computed(() => (todoOnly.value ? rows.value.filter((x) => x.st === 'error' || x.st === 'pending' || x.i === openRow.value) : rows.value))
const cur = computed(() => s.value?.rows[openRow.value] || null)
const context = computed(() => (cur.value ? contextLines(src, cur.value) : []))
const hot = computed(() => new Set((focus.value ? [focus.value] : FIELDS.map(([f]) => f)).flatMap((f) => srcIds(cellOf(cur.value, f)))))
const tablePending = (f) => s.value.pending.find((p) => p.row == null && p.field === f)
const pend = (i, f) => s.value.pending.find((p) => p.row === i && p.field === f)
const issuesOf = (r, f) => r.issues.filter((x) => x.field === f)
const others = (r) => r.issues.filter((x) => !FIELD_NAME[x.field])

const edits = computed(() => (cur.value ? FIELDS.map(([f]) => [f, editValue(f, form[f], base[f])]).filter(([, v]) => v !== undefined) : []))
const dirty = computed(() => edits.value.length > 0)
const okToLeave = () => !dirty.value || window.confirm('这一行改了还没保存，放弃这些修改？')
function fill() { for (const [f] of FIELDS) { form[f] = base[f] = show(cellOf(cur.value, f).v); clash[f] = '' } }
function sync() {
  if (!cur.value) return
  for (const [f] of FIELDS) {
    const now = show(cellOf(cur.value, f).v), touched = editValue(f, form[f], base[f]) !== undefined
    if (now === base[f]) continue
    if (!touched || editValue(f, form[f], now) === undefined) { form[f] = now; clash[f] = '' } else clash[f] = `别人刚把这一格改成了「${now || '空'}」，保存会盖掉它`
    base[f] = now
  }
}
function toggle(i) {
  if (busy.value || !okToLeave()) return
  openRow.value = openRow.value === i ? null : i; focus.value = ''; err.value = ''; fill()
}
onBeforeRouteLeave(okToLeave); onBeforeRouteUpdate(okToLeave)

/** 发一批核对 / 修改。成功返回 true；409 = 别人先动过（或任务已结束），重读一遍。上次没重读成功的，这次只重读不发：页面上的可能是旧的 */
async function send(cells, what, at = 'row', call = () => api.reviewImport(props.job.id, cells)) {
  if (busy.value || !cells.length) return false
  busy.value = what; err.value = ''; errAt.value = at
  if (loadErr.value) { const ok = await load(); busy.value = ''; if (alive) err.value = ok ? '刚才页面上的可能是旧的，没有提交。已重新读取，请看一眼再点' : '最新的核对结果还是没读出来，没有提交。请稍后再试'; return false }
  try { const r = await call(); if (alive) take(r); return alive }
  catch (e) {
    if (!alive) return false
    err.value = importErrText(e)
    if (e?.status === 409 || replyLost(e)) { const ok = await load(); if (alive) err.value += ok ? '。已重新读取，请再看一眼' : '。重新读取也没成功' }
    return false
  } finally { busy.value = '' }
}
async function saveRow() { const i = openRow.value; if (await send(edits.value.map(([field, v]) => ({ row: i, field, v })), 'save')) fill() }
const confirmCells = (ps, at) => send(ps.map(({ row, field, sig }) => ({ row, field, sig })), 'confirm', at)
const card = computed(() => s.value?.cards?.[0] || null)   // 整表字节序卡：开关关、没得合并时没有
const pickOrder = (v) => send([card.value], 'card', 'top', () => api.reviewImportCard(props.job.id, { id: card.value.id, gsig: card.value.gsig, v }))
const rowPending = computed(() => (s.value?.pending || []).filter((p) => p.row === openRow.value && p.row != null))
// 不导入 = 把读写改成「只写」（后端的检查会跳过只写的行）；恢复 = 改回之前的值。刷新过页面就不记得了：用 AI 整理的原值，原值也是只写的按只读，按钮上方说明
function rwBack(i) { const v = before.has(i) ? before.get(i) : cellOf(origRows[i], 'rw').v ?? null; return isWrite(v) ? 'r' : v }
async function drop(i, on) {
  const v = on ? 'w' : rwBack(i)
  if (on && !loadErr.value) before.set(i, cellOf(cur.value, 'rw').v ?? null)
  if (await send([{ row: i, field: 'rw', v }], 'drop')) fill()
}
function useAlt(f) { form[f] = show(cellOf(cur.value, f).alt) }
async function next() { const a = rows.value.filter((x) => x.st === 'error' || x.st === 'pending'); const x = a.find((y) => y.i > (openRow.value ?? -1)) || a[0]; if (!x) return; if (x.i !== openRow.value) toggle(x.i)
  await nextTick(); document.getElementById(`review-li-${openRow.value}`)?.scrollIntoView?.({ block: 'start' }) }

const mixed = computed(() => s.value.issues.some((x) => x.code === 'order_mixed'))   // 后端当提示，但存草稿一定会拒
const blocked = computed(() => (loadErr.value ? '最新的核对结果没读出来，上面的可能是旧的' : dirty.value ? '有一行改了还没保存' : mixed.value ? '几行的字节序不一样，要先改成同一种' : s.value.errors.length ? `还有 ${s.value.errors.length} 处必须改` : s.value.pending.length ? `还有 ${s.value.pending.length} 处没核对` : rows.value.length === n.value.skip ? '没有要导入的行' : ''))
async function saveDraft() {
  if (busy.value || blocked.value) return
  busy.value = 'draft'; err.value = ''; errAt.value = 'draft'
  try { const r = await api.saveImportDraft(props.job.id, note.value.trim()); if (alive) emit('saved', r) }
  catch (e) { if (alive) { err.value = importErrText(e); if ([409, 422].includes(e?.status) || replyLost(e)) await load() } }
  finally { busy.value = '' }
}
const inputCls = 'h-10 min-w-0 text-base md:h-9 md:text-sm'
</script>

<template>
  <p v-if="loadErr && !s" class="text-sm text-destructive" role="alert">整理结果没读出来：{{ loadErr }}<Button variant="link" class="h-10 px-2" @click="load">重试</Button></p>
  <Skeleton v-else-if="!s" class="h-64 w-full" />
  <div v-else class="flex min-w-0 flex-col gap-4" data-testid="import-review">
    <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <p class="text-sm tabular-nums" aria-live="polite" data-testid="review-summary">共 {{ rows.length }} 行，导入 {{ rows.length - n.skip }} 行。<template v-if="s.errors.length"><b class="text-destructive">{{ s.errors.length }} 处必须改</b>，</template><template v-if="s.pending.length"><b class="text-[var(--ui-warning)]">{{ s.pending.length }} 处等你核对</b><template v-if="card">，其中 {{ card.n }} 处在下面的卡片里一次确认</template>。</template><template v-else-if="!s.errors.length && !mixed">都核对完了，可以存草稿。</template><template v-else>改完才能存草稿。</template></p>
      <div class="flex flex-wrap items-center gap-3"><TickBox class="text-sm" :checked="todoOnly" data-testid="review-todo-only" @change="todoOnly = $event.target.checked">只看要处理的（{{ todo }} 行）</TickBox>
        <Button v-if="todo" variant="outline" size="sm" class="max-md:h-10" :disabled="!!busy" data-testid="review-next" @click="next">下一处</Button></div>
    </div>
    <p v-if="missed" class="rounded-md bg-[var(--ui-warning)]/10 px-3 py-2 text-sm" data-testid="review-missed">AI 可能漏了 {{ missed }} 行，已照原文补在下面。要的把空着的格子填上，不要的点「不导入这一行」。</p>
    <ul v-if="s.issues.length" class="flex flex-col gap-2" data-testid="table-issues">
      <li v-for="(x, k) in s.issues" :key="k" class="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border px-3 py-2 text-sm" :class="x.level === 'error' ? 'border-destructive/40 bg-destructive/5' : 'bg-[var(--ui-warning)]/10'">
        <span class="min-w-0 flex-1 basis-60 [overflow-wrap:anywhere]">整张表的{{ FIELD_NAME[x.field] || '' }}：{{ x.msg }}<template v-if="x.code === 'order_mixed'">。改成同一种才能存草稿。</template></span>
        <Button v-if="x.level === 'warn' && tablePending(x.field)" variant="outline" size="sm" class="max-md:h-10" :disabled="!!busy" :data-testid="`table-ok-${x.field}`" @click="confirmCells([tablePending(x.field)], 'top')"><Check />核对过了</Button>
      </li>
    </ul>
    <ImportCards v-if="card" :key="card.gsig" :card="card" :rows="s.rows" :src="src" :busy="!!busy" :dirty="dirty" @pick="pickOrder" />
    <p v-if="err && (errAt === 'top' || errAt === 'row' && openRow == null)" class="text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="review-error">{{ err }}</p>

    <ul class="flex flex-col divide-y rounded-lg border" data-testid="review-rows">
      <li v-for="{ r, i, st } in shown" :id="`review-li-${i}`" :key="i" class="scroll-mt-16" :data-testid="`review-row-${i}`" :data-state="st">
        <button type="button" class="flex min-h-11 w-full min-w-0 items-center gap-3 px-3 py-2 text-left text-sm hover:bg-accent/60" :aria-expanded="openRow === i" :data-testid="`review-open-${i}`" @click="toggle(i)">
          <span class="w-6 shrink-0 text-right text-xs text-muted-foreground tabular-nums">{{ i + 1 }}</span>
          <span class="min-w-0 flex-1" :class="st === 'skip' && 'text-muted-foreground'"><span class="block [overflow-wrap:anywhere]">{{ show(cellOf(r, 'name').v) || '（没有名称）' }}</span>
            <span class="block font-mono text-xs text-muted-foreground [overflow-wrap:anywhere]">{{ [cellOf(r, 'addr').v, cellOf(r, 'type').v, mixed ? cellOf(r, 'order').v || '字节序空' : null, cellOf(r, 'unit').v, cellOf(r, 'scale').v == null ? null : `× ${cellOf(r, 'scale').v}`, r.point?.key].filter((x) => x != null && x !== '').join('  ') }}</span></span>
          <span class="ac-badge shrink-0" :data-ac="ROW_STATE[st][1]">{{ ROW_STATE[st][0] }}</span>
          <ChevronDown class="size-4 shrink-0 text-muted-foreground transition-transform" :class="openRow === i && 'rotate-180'" />
        </button>
        <div v-if="openRow === i" class="grid min-w-0 gap-4 border-t bg-muted/30 p-3 lg:grid-cols-2" :data-testid="`review-detail-${i}`">
          <section class="flex min-w-0 flex-col gap-2" aria-label="说明书原文">
            <h3 class="text-sm font-medium">说明书原文</h3>
            <p v-if="!context.length" class="text-sm text-muted-foreground" data-testid="source-none">AI 没指出这一行的出处，请打开说明书核对。</p>
            <ol v-else class="flex flex-col rounded-md border bg-background text-sm lg:sticky lg:top-4" data-testid="source">
              <li v-for="l in context" :key="l.n" class="flex min-w-0 flex-col gap-0.5 px-3 py-1.5" :class="l.gap && 'border-t border-dashed'">
                <span class="text-xs text-muted-foreground tabular-nums">{{ l.at }}</span>
                <span class="flex flex-wrap gap-x-3 [overflow-wrap:anywhere]"><span v-for="c in l.cells" :key="c.b" class="min-w-0" :class="hot.has(c.b) && 'rounded-sm bg-[var(--ui-warning)]/20 px-1 font-medium'" :data-hot="hot.has(c.b) || undefined">{{ c.text }}</span></span>
              </li>
            </ol>
          </section>
          <form class="flex min-w-0 flex-col gap-3" @submit.prevent="saveRow">
            <h3 class="text-sm font-medium">整理成的测点</h3>
            <p v-if="r.point && st !== 'skip'" class="text-xs text-muted-foreground [overflow-wrap:anywhere]" data-testid="point-text">存进点表：{{ pointText(r.point) }}</p>
            <div v-for="[f, label] in FIELDS" :key="f" class="grid min-w-0 grid-cols-[4.5rem_minmax(0,1fr)] items-start gap-x-2 gap-y-1" :data-testid="`cell-${f}`" @focusin="focus = f">
              <label :for="`c-${i}-${f}`" class="pt-2 text-sm text-muted-foreground">{{ label }}</label>
              <ChoiceSelect v-if="choices(f, ext)" :id="`c-${i}-${f}`" v-model="form[f]" :disabled="!!busy" :data-testid="`c-sel-${f}`"
                :options="[['', '（空）'], ...choices(f, ext, cellOf(r, f).v, cellOf(r, f).alt).map((o) => [o, f === 'rw' ? RW_NAME[o] || o : o])]" />
              <SuggestInput v-else-if="f === 'key'" :id="`c-${i}-${f}`" v-model="form[f]" :class="[inputCls, 'font-mono']" mono :options="keyOptions" maxlength="200" autocapitalize="off" :disabled="!!busy" />
              <Input v-else :id="`c-${i}-${f}`" v-model="form[f]" :class="[inputCls, f !== 'name' && 'font-mono']" maxlength="200" autocapitalize="off" :disabled="!!busy" />
              <div class="col-start-2 flex min-w-0 flex-col gap-1 text-xs empty:hidden">
                <span v-if="f === 'key' && keyName(form.key)" class="text-muted-foreground">{{ keyName(form.key) }}</span>
                <span v-if="clash[f] && edits.some(([x]) => x === f)" class="text-destructive [overflow-wrap:anywhere]" role="alert" :data-testid="`clash-${f}`">{{ clash[f] }}</span>
                <template v-if="st !== 'skip' || f === 'rw' && !droppedByUser(r)">
                  <span v-for="t in flagText(cellOf(r, f))" :key="t" :class="['[overflow-wrap:anywhere]', pend(i, f) ? 'text-[var(--ui-warning)]' : 'text-muted-foreground']">{{ t }}</span>
                  <button v-if="cellOf(r, f).flag?.includes('disagree')" type="button" class="flex min-h-10 w-fit items-center text-primary underline underline-offset-4 md:min-h-6" :disabled="!!busy" :data-testid="`alt-${f}`" @click="useAlt(f)">改用另一遍的</button>
                </template>
                <span v-for="x in issuesOf(r, f)" :key="x.code" class="[overflow-wrap:anywhere]" :class="{ error: 'text-destructive', warn: 'text-[var(--ui-warning)]' }[x.level] || 'text-muted-foreground'">{{ x.code === 'write_only' && droppedByUser(r) ? '你选了不导入这一行' : x.msg }}</span>
                <Button v-if="pend(i, f)" type="button" variant="outline" size="sm" class="w-fit max-md:h-10" :disabled="!!busy || dirty" :data-testid="`ok-${f}`" @click="confirmCells([pend(i, f)])"><Check />核对过了</Button>
              </div>
            </div>
            <p v-for="x in others(r)" :key="x.code" class="text-xs text-destructive">{{ x.msg }}</p>
            <p v-if="dirty && rowPending.length" class="text-xs text-muted-foreground">先保存修改，再点核对。</p>
            <p v-if="err && errAt === 'row'" class="text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="review-error">{{ err }}</p>
            <p v-if="droppedByUser(r) && !before.has(i)" class="text-xs text-muted-foreground" data-testid="restore-hint">恢复后「读写」是「{{ RW_NAME[rwBack(i)] || rwBack(i) || '空' }}」（AI 整理的值）；不导入之前改过的话，要再改一次。</p>
            <div class="flex flex-wrap justify-end gap-2">
              <Button v-if="droppedByUser(r)" type="button" variant="outline" class="max-md:h-10" :disabled="!!busy || dirty" data-testid="row-restore" @click="drop(i, false)">恢复导入</Button>
              <Button v-else-if="st !== 'skip'" type="button" variant="outline" class="max-md:h-10" :disabled="!!busy || dirty" data-testid="row-drop" @click="drop(i, true)">不导入这一行</Button>
              <Button v-if="rowPending.length > 1" type="button" variant="outline" class="max-md:h-10" :disabled="!!busy || dirty" data-testid="row-ok" @click="confirmCells(rowPending)"><Check />这一行 {{ rowPending.length }} 处都核对过了</Button>
              <Button type="submit" class="max-md:h-10" :disabled="!dirty || !!busy" data-testid="row-save">{{ busy === 'save' ? '正在保存…' : '保存修改' }}</Button>
            </div>
          </form>
        </div>
      </li>
      <li v-if="!shown.length" class="px-3 py-6 text-center text-sm text-muted-foreground">没有要处理的行了。</li>
    </ul>

    <p v-if="err && errAt === 'draft'" class="text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="review-error">{{ err }}</p>
    <form class="flex flex-col gap-2 rounded-lg border p-3 sm:flex-row sm:items-end" @submit.prevent="saveDraft">
      <div class="flex min-w-0 flex-1 flex-col gap-1.5"><label class="text-sm font-medium" for="review-note">版本说明（选填）</label><Input id="review-note" v-model="note" :class="inputCls" maxlength="500" placeholder="如 按厂家协议 V2.1" :disabled="!!busy" /></div>
      <Button type="submit" class="h-10 md:h-9" :disabled="!!busy || !!blocked" data-testid="review-save">{{ busy === 'draft' ? '正在保存…' : '存成点表草稿' }}</Button>
    </form>
    <p v-if="blocked" class="flex items-center gap-1.5 text-sm text-muted-foreground" data-testid="review-blocked"><CircleAlert class="size-4 shrink-0" /><span>{{ blocked }}，还不能存草稿。</span><Button v-if="loadErr" variant="link" class="h-10 px-1 md:h-8" :disabled="!!busy" data-testid="review-reload" @click="reload">重新读取</Button></p>
  </div>
</template>
