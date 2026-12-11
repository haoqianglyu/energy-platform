<script setup>
// 孪生图编辑器（编辑器设计 §3，简易档 E2：外壳和拖动；视觉稿 m1-main / m2-drag / m4-conflict）。由 TwinEditorGate 在电脑宽度、有写能力时才加载。
// 打开时读（§3.6）：项目、状态、草稿原文（draft_rev 一律用它的）、自动底图 preview?source=auto；没草稿但发布过改动层时从已发布的原文改起。
// 画布画「自动底图 + 当前改动层」的即时合并（model.applyOverlay）；还没坐标的空压站按 freeze2D 的自动位置画（和看板一模一样），
// 第一次拖动时 moveNode 先固化整张图再挪这一台，撤销栈里只算一步。状态没变（点一下没挪）不进撤销栈。
// 保存：手动（顶栏 / ⌘S），saver.js 带 draft_rev；409 弹冲突窗。离开时有没保存的改动先问。
// E3a：右栏（这张图 / 选中设备）、改名 / 位号 / 标题、隐藏 / 恢复（H、Del）、回到自动位置、底栏问题条、?select= 进来选中并居中。
// 之后（E3b / E3c）：自动保存和本地恢复、保存后和服务端预览对账、发布弹窗；快捷键表、键盘选中和挪动、读屏播报。
import { ref, shallowRef, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRoute, useRouter, onBeforeRouteLeave } from 'vue-router'
import { toast } from 'vue-sonner'
import { ArrowLeft, Undo2, Redo2, WandSparkles, Eye, Save, Upload, CloudCheck, LoaderCircle, TriangleAlert, CircleAlert, Lock, FileLock2, RotateCw, Box } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { freeze2D } from '@/twin/state.js'
import Canvas from '../twin-editor/Canvas.vue'
import ConflictDialog from '../twin-editor/ConflictDialog.vue'
import Notice from '../twin-editor/Notice.vue'
import Panel from '../twin-editor/Panel.vue'
import IssueBar from '../twin-editor/IssueBar.vue'
import { openOverlay, applyOverlay, moveNode, resetNode, relayout, hideNode, restoreNode, renameNode, setTitle, unplacedIds, pinnedOf, sameOverlay, emptyOverlay } from '../twin-editor/model.js'
import { initHistory, commit, undo, redo, canUndo, canRedo, undoLabel, redoLabel } from '../twin-editor/history.js'
import { makeSaver } from '../twin-editor/saver.js'
import { api, errText } from '../api.js'
import { canEditTwin, SOURCES, shortTime, issueRow } from '../twin.js'
import '../twin-host.css'

const route = useRoute(), router = useRouter(), sid = +route.params.id, tab = `/projects/${sid}?tab=twin`
const phase = ref('loading'), err = ref(''), title = ref(''), st = ref(null), auto = shallowRef(null), fullLay = shallowRef(null), live = ref(null)
const issues = shallowRef([]), h = shallowRef(initHistory(emptyOverlay())), savedAt = ref(0), since = ref(null), hasDraft = ref(false), sel = ref([route.query.select].flat()[0] || null), preview = ref(false)
const saver = makeSaver((rev, c) => api.twinSaveDraft(sid, rev, c), () => h.value.present)
const applied = computed(() => auto.value && applyOverlay(auto.value, h.value.present))
const ctx = computed(() => ({ auto: auto.value, layout: applied.value, freeze: freeze2D }))
// 画布：整份导入的图（full）画服务端合并的结果、只能看；其余画即时合并，没坐标的按自动位置补上
// 右栏正在打的名字（还没回车）先画到图上
const draft = ref(null)
const shown = computed(() => {
  let l = fullLay.value || applied.value
  if (l && !l.view2d?.nodes) l = { ...l, view2d: { ...l.view2d, nodes: freeze2D(l) } }
  if (l && draft.value) l = { ...l, devices: l.devices.map((d) => (d.id === draft.value.id ? { ...d, name: draft.value.name } : d)) }
  return l
})
const unplaced = computed(() => (applied.value && !fullLay.value ? unplacedIds(applied.value, h.value.present, ctx.value) : []))
const editing = computed(() => phase.value === 'ready' && !fullLay.value)
const dirty = computed(() => editing.value && saver.dirty())

async function load() {
  phase.value = 'loading'; err.value = ''; fullLay.value = null
  try {
    const [p, s] = await Promise.all([api.project(sid), api.twin(sid)])
    title.value = [p.tenant?.name, p.name].filter(Boolean).join(' · '); st.value = s
    if (!canEditTwin(s)) { phase.value = 'denied'; return }
    if (['repo', 'local'].includes(s.source)) { phase.value = 'file'; return }   // 客户看到的是文件：平台发布会盖掉手写内容（§3.5）
    const [d, a] = await Promise.all([api.twinDraft(sid), api.twinPreview(sid, { source: 'auto' })])
    const pub = !d.content && s.published ? { mode: s.published.mode, content: s.published.mode === 'overlay' ? await api.twinExport(sid, { source: 'published' }) : {} } : null
    const o = openOverlay(d, pub)
    auto.value = a.layout; hasDraft.value = !!d.content; since.value = null; savedAt.value = 0
    h.value = initHistory(o.overlay || emptyOverlay()); saver.open(o.draft_rev, o.overlay || emptyOverlay(), d.at)
    // 底栏的问题按打开时这一份算（有草稿看草稿、发布过看已发布）；读不到就用自动底图的
    const src = d.content ? 'draft' : s.published ? 'published' : null
    issues.value = (src && o.editable ? await api.twinPreview(sid, { source: src }).catch(() => a) : a).issues || []
    if (!o.editable) fullLay.value = (await api.twinPreview(sid, { source: d.content ? 'draft' : 'published' })).layout
    phase.value = a.layout?.devices?.length ? 'ready' : 'empty'
    if (sel.value && !applied.value?.devices.some((x) => x.id === sel.value)) sel.value = null   // ?select= 指向不存在 / 已隐藏的设备：不选
  } catch (e) { err.value = errText(e); phase.value = 'error' }
}

// 一步操作：和现在一样（点一下没挪、拖回原处）就不进撤销栈
function act(next, label) {
  if (sameOverlay(next, h.value.present)) return
  h.value = commit(h.value, next, label); since.value ??= new Date().toISOString(); tipSeen()
}
function onMove(id, xy) {
  const cur = shown.value.view2d?.nodes?.[id]
  if (cur && cur[0] === xy[0] && cur[1] === xy[1]) return   // 放回原处：连第一次的固化也不做（图没变，不该出草稿）
  const name = applied.value.devices.find((d) => d.id === id)?.name || id
  act(moveNode(h.value.present, id, xy, ctx.value), `${unplaced.value.includes(id) ? '摆上图' : '移动'} ${name}`)
  sel.value = id
}
const doUndo = () => { h.value = undo(h.value) }, doRedo = () => { h.value = redo(h.value) }
const nameOf = (id) => auto.value?.devices.find((d) => d.id === id)?.name || id
const hidden = computed(() => (h.value.present.assets?.hide || []).filter((id) => auto.value?.devices.some((d) => d.id === id)))
// 隐藏时拿掉的位置 / 绑定先记着（本次打开期间），恢复时放回去；打开前就隐藏的没有记录，恢复后落到未摆放（§3.3）。
// 第一次固化前隐藏、之后又恢复的同理：固化时它不在图上，没有坐标可写，也进未摆放，由人摆。
const stash = new Map()
function onHide(id) {
  if (!editing.value || !id || hidden.value.includes(id)) return
  const r = hideNode(h.value.present, id); stash.set(id, r.stash)
  act(r.overlay, `隐藏 ${nameOf(id)}`); if (sel.value === id) sel.value = null
}
function onRestore(id) { if (editing.value) act(restoreNode(h.value.present, id, stash.get(id)), `恢复 ${nameOf(id)}`) }
function onRename(id, v) { act(renameNode(h.value.present, id, v, ctx.value), `改名 ${nameOf(id)}`) }
function onTitle(t) { act(setTitle(h.value.present, t, ctx.value), '改标题') }
function onReset(id) { act(resetNode(h.value.present, id, ctx.value), `回到自动位置 ${nameOf(id)}`) }
// 已隐藏设备在右栏清单里显示隐藏前图上的名字（改过名的话，名字在 stash 里）
const hiddenNames = computed(() => Object.fromEntries(hidden.value.map((id) => [id, stash.get(id)?.patch]).filter(([, p]) => p)))
const canvas = ref(null), panel = ref(null)
function pick(id, center) { sel.value = id; if (center) canvas.value?.focusOn(id) }
// 底栏问题：打开时那一份的服务端预览的问题，去掉已隐藏设备的；「新设备没摆到图上」按本地未摆放即时算。保存后和草稿预览对账在 E3b
const issueRows = computed(() => {
  const on = shown.value?.devices || [], devs = [...on, ...(auto.value?.devices || []).filter((d) => !on.some((x) => x.id === d.id))]   // 图上的名字（含改名）优先，隐藏的退回台账名
  const srv = issues.value.filter((i) => i.code !== 'new_device').map((i) => issueRow(i, devs)).filter((r) => !hidden.value.includes(r.dev))
  const un = unplaced.value.map((id) => issueRow({ level: 'warn', code: 'new_device', msg: '新设备没摆到图上：从「未摆放」框拖到图上', device: id }, devs))
  return [...srv.filter((r) => r.level === 'error'), ...un, ...srv.filter((r) => r.level !== 'error')]
})
const selPos = computed(() => (sel.value && shown.value?.view2d?.nodes?.[sel.value]?.slice(0, 2)) || null)

// 保存状态（§3.4 表）
const state = computed(() => (saver.status === 'conflict' ? 'conflict' : saver.busy ? 'saving' : saver.status === 'error' ? 'error' : dirty.value ? 'dirty' : hasDraft.value && saver.at ? 'saved' : 'clean'))
const SAVE_ERR = { 413: '草稿太大，保存不了', 422: '保存失败：内容格式不对（程序问题），本地改动还在' }
async function save() {
  if (!editing.value) return
  const r = await saver.save()
  if (r === 'ok') { hasDraft.value = true; savedAt.value = h.value.past.length; if (!saver.dirty()) since.value = null }
  else if (r === 'conflict') await conflict()
  else if (r === 'error') toast.error(SAVE_ERR[saver.error?.status] || `没保存上：${errText(saver.error)}`)
  return r
}
// 等存完再走：正好有一次在途（save 返回 queued）就等它连同排在后面的那次回来；冲突 / 出错由在途那次的 save() 弹窗、提示
async function saveAll() { if ((await save()) === 'queued') await saver.settled() }
// 冲突：再读一次状态，分清对方是存了草稿、发布了还是丢弃了（草稿接口上后两种长得一样，§3.4）
const cf = ref(null), cfOpen = ref(false)
async function conflict() {
  const c = saver.conflict, s = await api.twin(sid).catch(() => null)
  const kind = !s || s.draft ? 'draft' : (s.published?.seq ?? null) !== (st.value.published?.seq ?? null) ? 'published' : 'discarded'
  cf.value = { ...c, kind, seq: s?.published?.seq, theirs: s?.draft }; cfOpen.value = true
}
const mine = computed(() => {
  const ls = h.value.past.slice(Math.min(savedAt.value, h.value.past.length)).map((p) => p.label)
  const moved = new Set(ls.filter((l) => /^(移动|摆上图) /.test(l)).map((l) => l.replace(/^\S+ /, '')))
  return { count: Math.max(ls.length, dirty.value ? 1 : 0), since: since.value, summary: [moved.size && `挪了 ${moved.size} 台设备`, ls.includes('重新自动排布') && '重新自动排布'].filter(Boolean).join('，') }
})
async function cfLoad() { cfOpen.value = false; cf.value = null; await load(); toast.success('已载入最新的内容，撤销记录清空了') }
async function cfOverwrite() {
  const r = await saver.overwrite()
  if (r === 'ok') { cfOpen.value = false; cf.value = null; hasDraft.value = true; savedAt.value = h.value.past.length; since.value = null; toast.success('已用你的改动保存'); st.value = await api.twin(sid).catch(() => st.value) }
  else if (r === 'conflict') await conflict()
  else if (r === 'error') toast.error(`没保存上：${errText(saver.error)}`)
}

// 确认框：重新自动排布、离开时有没保存的改动
const ask = ref(null), busy = ref(false)
const askRelayout = () => { ask.value = { title: '清掉全部手工位置？', text: '所有设备回到自动排布的位置，管道走线一起重排。名称、绑定、隐藏不受影响。可以撤销（⌘Z）。',
  acts: [{ label: '重新排布', run: () => act(relayout(h.value.present), '重新自动排布') }] } }
let bypass = false
onBeforeRouteLeave((to) => {
  if (bypass || !dirty.value) return true
  ask.value = { title: '有改动没保存', text: `你这 ${mine.value.count} 处改动还没存进草稿，离开就丢了。`, acts: [
    { label: '不保存，离开', variant: 'outline', run: () => go(to.fullPath) },
    { label: '保存并离开', run: async () => { await saveAll(); if (!dirty.value && saver.status === 'saved') go(to.fullPath) } }] }
  return false
})
// 跳转被别的守卫拦下（返回 NavigationFailure）时复位，之后离开照样先问
const go = async (to) => { bypass = true; if (await router.push(to).catch(() => true)) bypass = false }
async function run(a) { busy.value = true; try { await a.run() } finally { busy.value = false; ask.value = null } }
// 发布…：先把没存的存掉，回到页签用发布弹窗（E3 在编辑器里直接开）
async function publish() { if (dirty.value && (await save()) !== 'ok') return; go(tab) }

const UNDO = computed(() => (canUndo(h.value) ? `撤销：${undoLabel(h.value)}（⌘Z）` : '没有可撤销的'))
const REDO = computed(() => (canRedo(h.value) ? `重做：${redoLabel(h.value)}（⇧⌘Z）` : '没有可重做的'))
const TIP_KEY = 'newco.twinEditor.tipSeen'
const ls = (f) => { try { return f(globalThis.localStorage) } catch { return null } }   // 存不了（隐私模式）就每次都提示
const tip = ref(!ls((s) => s.getItem(TIP_KEY)))
function tipSeen() { if (tip.value) { tip.value = false; ls((s) => s.setItem(TIP_KEY, '1')) } }
const hint = computed(() => (editing.value && !preview.value && tip.value ? '拖设备调位置，管道自动跟着走 · ⌘ + 滚轮缩放 · 空格 + 拖动平移' : ''))

function key(e) {
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target?.tagName)) return
  const mod = e.metaKey || e.ctrlKey, k = e.key.toLowerCase()
  if (ask.value || cfOpen.value) { if (mod && 'szy'.includes(k)) e.preventDefault(); return }   // 有对话框：不做，但也不让浏览器弹「另存为」
  if (mod && k === 's') { e.preventDefault(); save() }
  else if (mod && k === 'z' && editing.value) { e.preventDefault(); e.shiftKey ? doRedo() : doUndo() }
  else if (mod && k === 'y' && editing.value) { e.preventDefault(); doRedo() }
  else if (e.key === 'Escape') sel.value = null
  else if (!mod && editing.value && !preview.value && sel.value && (k === 'h' || k === 'delete' || k === 'backspace')) {
    e.preventDefault(); onHide(sel.value)
    if (k !== 'h') toast('已隐藏，可在右栏恢复')
  }
}
const unload = (e) => { if (dirty.value) { e.preventDefault(); e.returnValue = '' } }   // returnValue：Safari 和较老的浏览器只认它
let timer = 0
async function poll() { try { live.value = await api.twinLive(sid) } catch (e) { if ([402, 403, 404].includes(e?.status)) clearInterval(timer) } }
onMounted(() => { load(); poll(); timer = setInterval(poll, 5000); addEventListener('keydown', key); addEventListener('beforeunload', unload) })
onBeforeUnmount(() => { clearInterval(timer); removeEventListener('keydown', key); removeEventListener('beforeunload', unload) })
const G = 'inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium text-foreground hover:bg-muted disabled:pointer-events-none disabled:opacity-40'
</script>

<template>
  <div class="ui-scope twin-host flex h-svh flex-col bg-background text-foreground" data-testid="twin-editor">
    <!-- 顶栏 52：返回 | 站名 草稿 基于第 N 版 | 撤销 重做 · 重新自动排布（居中）· 保存状态 预览 保存 发布… -->
    <header class="flex h-[52px] flex-none items-center gap-2 border-b bg-card px-3">
      <button type="button" :class="G" data-testid="twin-editor-back" @click="router.push(tab)"><ArrowLeft class="size-4" />返回项目</button>
      <span class="mx-0.5 h-5 w-px bg-border" />
      <template v-if="phase === 'loading'"><Skeleton class="h-5 w-56" /></template>
      <template v-else>
        <b class="truncate text-[14.5px] font-semibold" data-testid="twin-editor-title">{{ title }}</b>
        <span v-if="hasDraft" class="rounded-md bg-warning/15 px-2 py-0.5 text-xs font-medium text-warning-ink">草稿</span>
        <span v-if="st" class="whitespace-nowrap text-[12.5px] text-muted-foreground max-lg:hidden">{{ st.published ? `基于第 ${st.published.seq} 版` : `基于${SOURCES[st.source] || '自动图'}` }}</span>
      </template>
      <template v-if="editing">
        <span class="mx-0.5 h-5 w-px bg-border" />
        <button type="button" :class="G" class="w-8 justify-center px-0" :disabled="!canUndo(h)" :title="UNDO" :aria-label="UNDO" data-testid="twin-undo" @click="doUndo"><Undo2 class="size-4" /></button>
        <button type="button" :class="G" class="w-8 justify-center px-0" :disabled="!canRedo(h)" :title="REDO" :aria-label="REDO" data-testid="twin-redo" @click="doRedo"><Redo2 class="size-4" /></button>
        <span class="mx-0.5 h-5 w-px bg-border" />
        <button type="button" :class="G" :disabled="!Object.keys(pinnedOf(h.present)).length" title="清掉全部手工位置" aria-label="重新自动排布：清掉全部手工位置" data-testid="twin-relayout" @click="askRelayout"><WandSparkles class="size-4" /><span class="max-lg:hidden">重新自动排布</span></button>
      </template>
      <div class="ml-auto flex items-center gap-2">
        <span v-if="editing" class="inline-flex items-center gap-1.5 whitespace-nowrap text-[12.5px] text-muted-foreground" role="status" data-testid="twin-save-state" :data-state="state">
          <template v-if="state === 'saved'"><CloudCheck class="size-4 text-success" />已保存 {{ shortTime(saver.at).slice(6) }}</template>
          <template v-else-if="state === 'dirty'"><span class="size-1.5 rounded-full bg-muted-foreground" />有改动没保存</template>
          <template v-else-if="state === 'saving'"><LoaderCircle class="size-4 animate-spin" />保存中…</template>
          <template v-else-if="state === 'error'"><CircleAlert class="size-4 text-destructive" /><span class="text-destructive-ink">没保存上</span><button type="button" class="font-medium text-primary hover:underline" @click="save">重试</button></template>
          <template v-else-if="state === 'conflict'"><TriangleAlert class="size-4 text-warning" /><button type="button" class="font-medium text-warning-ink hover:underline" @click="cfOpen = true">别人刚改过这张图</button></template>
        </span>
        <button v-if="phase === 'ready'" type="button" :class="[G, preview && 'bg-primary-soft text-primary']" :aria-pressed="preview" title="只看效果，和看板同一套渲染" data-testid="twin-preview-toggle" @click="preview = !preview; sel = null"><Eye class="size-4" />预览</button>
        <Button v-if="editing" variant="outline" size="sm" class="h-8 gap-1.5" :disabled="saver.busy" data-testid="twin-save" @click="save"><Save />保存<kbd class="ml-0.5 rounded border px-1 font-mono text-[10.5px] text-muted-foreground">⌘S</kbd></Button>
        <Button v-if="editing" size="sm" class="h-8 gap-1.5" title="先存草稿，再回到页签发布" data-testid="twin-editor-publish" @click="publish"><Upload />发布…</Button>
      </div>
    </header>

    <main class="relative flex min-h-0 flex-1">
      <div v-if="phase === 'loading'" class="flex flex-1 items-center justify-center bg-[var(--tw-bg)]"><LoaderCircle class="size-6 animate-spin text-muted-foreground" /></div>
      <div v-else-if="phase !== 'ready'" class="flex flex-1 items-center justify-center bg-[var(--tw-bg)] p-6">
        <div class="w-full max-w-md rounded-2xl border bg-card shadow-sm">
          <Notice v-if="phase === 'denied'" :icon="Lock" title="没有编辑权限" text="这个项目的孪生图你只能看，不能改。调整孪生图请联系服务商。" :to="tab" />
          <Notice v-else-if="phase === 'file'" :icon="FileLock2" title="这个站的图现在由文件管" :to="tab"
            :text="`客户现在看到的是${SOURCES[st?.source]}。在这里发布会改成『自动图 + 你的改动』，手写的内容不会带过来。要接管请先在页签里导入那份文件。`" />
          <Notice v-else-if="phase === 'empty'" :icon="Box" title="还没有设备，所以没有图" text="先在设备配置里录入设备，再回来摆图。" :to="tab" />
          <Notice v-else :icon="CircleAlert" :title="`没打开：${err}`" text="可能是网络或服务器出了问题。" :to="tab">
            <Button variant="outline" class="h-11" data-testid="twin-editor-retry" @click="load"><RotateCw />重试</Button></Notice>
        </div>
      </div>
      <template v-else>
        <p v-if="fullLay" class="absolute inset-x-0 top-0 z-10 flex items-center justify-center gap-2 bg-warning/15 px-4 py-2 text-[13px] text-warning-ink" data-testid="twin-full-banner">
          <TriangleAlert class="size-4" />这张图是整份导入的文件，现在的编辑器改不了。要改请导出 JSON 改好再导入。</p>
        <Canvas ref="canvas" :layout="shown" :live="live" :unplaced="unplaced" :selected="sel" :hint="hint" :preview="preview || !!fullLay" @move="onMove" @select="(id) => (sel = id)"
          @rename="(id) => { sel = id; panel?.focusName() }" />
        <Panel v-if="editing && !preview" ref="panel" :layout="shown" :auto="auto" :selected="sel" :unplaced="unplaced" :hidden="hidden" :names="hiddenNames" :title="shown.title ?? ''" :live="live"
          :cfg-url="router.resolve(`/projects/${sid}?tab=devcfg`).href" @select="pick" @title="onTitle" @rename="onRename" @draft="(d) => (draft = d)" @move="onMove"
          @hide="onHide" @restore="onRestore" @reset="onReset" />
      </template>
    </main>
    <IssueBar v-if="editing && !preview" :rows="issueRows" :pos="selPos" @locate="(id) => pick(id, true)" />

    <ConflictDialog :open="cfOpen" :info="cf" :mine="mine" :pub-seq="st?.published?.seq" :theirs-url="router.resolve(tab).href" :busy="saver.busy"
      @keep="cfOpen = false" @load="cfLoad" @overwrite="cfOverwrite" />
    <Dialog :open="!!ask" @update:open="(o) => !o && !busy && (ask = null)">
      <DialogContent class="sm:max-w-md" data-testid="twin-editor-ask">
        <DialogHeader><DialogTitle>{{ ask?.title }}</DialogTitle><DialogDescription>{{ ask?.text }}</DialogDescription></DialogHeader>
        <DialogFooter class="gap-2"><Button variant="ghost" :disabled="busy" @click="ask = null">取消</Button>
          <Button v-for="a in ask?.acts || []" :key="a.label" :variant="a.variant || 'default'" :disabled="busy" :data-testid="`twin-ask-${a.label}`" @click="run(a)">{{ a.label }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
</template>
