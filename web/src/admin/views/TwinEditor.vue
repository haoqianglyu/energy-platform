<script setup>
// 孪生图编辑器（编辑器设计 §3，简易档 E2：外壳和拖动；视觉稿 m1-main / m2-drag / m4-conflict）。由 TwinEditorGate 在电脑宽度、有写能力时才加载。
// 打开时读（§3.6）：项目、状态、草稿原文（draft_rev 一律用它的）、底图 preview?source=base（自动的，或手画图转来的那份，§4.10）；没草稿但发布过改动层时从已发布的原文改起。
// 画布画「自动底图 + 当前改动层」的即时合并（model.applyOverlay）；还没坐标的空压站按 freeze2D 的自动位置画（和看板一模一样），
// 第一次拖动时 moveNode 先固化整张图再挪这一台，撤销栈里只算一步。状态没变（点一下没挪）不进撤销栈。
// 保存：手动（顶栏 / ⌘S），saver.js 带 draft_rev；409 弹冲突窗。离开时有没保存的改动先问。
// E3a：右栏（这张图 / 选中设备）、改名 / 位号 / 标题、隐藏 / 恢复（H、Del）、回到自动位置、底栏问题条、?select= 进来选中并居中。
// E3b：自动保存（30 秒、重试、冲突时停）、本地副本和恢复、保存后取草稿预览更新底栏问题（按改动序号丢掉过期的）、编辑器里直接开发布弹窗（⌘↵）。
// 3D 预览（强哥 12-12）：顶栏「编辑 / 2D 预览 / 3D 预览」三选一；3D 画的就是画布上这份（草稿即时合并，没保存的也算），用看板同一个 Twin3D，只看不改。
//   设备不够不给 3D（admin/twin3d.js）；3D 出错 / 太卡退回 2D 预览并写原因。发布弹窗里也有「先看 3D」。
// E3c：? 快捷键表（Windows 写 Ctrl / Alt）、方向键挪（连续按算一步）、↵ / F2 改名、读屏播报区、] 收起右栏（窄屏 / 放大 200% 默认收起）、F6 在四块之间跳。
// F1（完整档 §4.1、§4.3、§4.5、§4.6）：三栏（左栏设备库 252、右栏 316；窄于 1280 左栏默认收起、展开时盖在画布上，[ 切换）；
//   从左栏拖上画布 / 点格子再点画布 / 键盘放到可见区中间；示意图元进改动层 assets.add（id = m- + 8 位，不和设备编码、已有 id 撞），
//   Del 真删除（连着它的管道、绑定一起删），本站设备 Del 仍是隐藏；⌘D 再来一个；多选（框选、⇧ 点、⌘A）、对齐和等距（一次一步撤销）、
//   整体拖动 / 方向键整体挪；东西放到图幅边上时 views.2d.size 跟着加大（model.growSize）。
// F2（完整档 §4.2、§4.6，视觉稿 f1-pipe）画管道：顶栏「选择 V / 管道 P」工具；接口显形、从接口拖到接口连管（Canvas），介质（右栏六个色块，默认上一次的）、
//   流向（对调 X）、删管道（Del）、⇧P 用键盘连。第一次动管道先确认一次，再把图上现在的全部管道（id 不变）抄进改动层、之后整套归人管
//   （model.takeover，和这次改动算撤销栈里一步）；右栏「这张图」里「把管道交还自动」。拖一进一出的图元到管道上 = 串进去，删掉它两段并回一根。
//   接口收窄过的（自动底图的总管只给 [a, b]）从 export?source=auto 读，用到收窄掉的口时加回 assets.patch.ports。
// 按冷站模板生成（starter.js，StarterDialog.vue）：图上有冷机时顶栏多一个按钮，摆好、补图元、连好两个环路，算撤销栈里一步。
// F4b（§4.4，视觉稿 f3-bind）绑点位：右栏每个标准测点一行，下拉选本站测点；必绑没绑的即时算进底栏；刚改的绑定用测点清单的最新值先出读数（bind.previewLive）；
//   「去绑定」= ?select=&bind=、底栏、发布弹窗，都落到 goBind。
import { ref, shallowRef, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { useMediaQuery } from '@vueuse/core'
import { useRoute, useRouter, onBeforeRouteLeave } from 'vue-router'
import { toast } from 'vue-sonner'
import { ArrowLeft, Undo2, Redo2, WandSparkles, Eye, Pencil, Layers, Save, Upload, CloudCheck, LoaderCircle, TriangleAlert, CircleAlert, Lock, FileLock2, RotateCw, Box, PanelRightClose, PanelRightOpen, PanelLeftClose, PanelLeftOpen, Keyboard, MousePointer2, Spline, Type, SquareDashed, Workflow } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { bandFull, freeze2D, boxH } from '@/twin/state.js'
import Canvas from '../twin-editor/Canvas.vue'
import ConflictDialog from '../twin-editor/ConflictDialog.vue'
import Notice from '../twin-editor/Notice.vue'
import Panel from '../twin-editor/Panel.vue'
import IssueBar from '../twin-editor/IssueBar.vue'
import Shortcuts from '../twin-editor/Shortcuts.vue'
import Library from '../twin-editor/Library.vue'
import AlignBar from '../twin-editor/AlignBar.vue'
import { followEnds } from '../twin-editor/bends.js'
import { handOf, setTemplate, templateLoss, setBand, parseBand } from '../twin-editor/model.js'
import { addMark, setMark, removeMark, moveMark, hasMarks, inside } from '../twin-editor/marks.js'
import { notesOf, areasOf } from '@/twin/marks.js'
import { openPort, fixKey, setBinding, bindRows, unboundRows, previewLive } from '../twin-editor/bind.js'
import { starterState, buildStarter } from '../twin-editor/starter.js'
import { airState, buildAir, airLost, airIds, airGuess, airReview, guessedMeters } from '../twin-editor/starter-air.js'
import { withGuesses, reviewList, tidyReview, asSeen, confirmReview, dropReview, pruneReview } from '../twin-editor/review.js'
import ReviewList from '../twin-editor/ReviewList.vue'
import StarterAirDialog from '../twin-editor/StarterAirDialog.vue'
import StarterDialog from '../twin-editor/StarterDialog.vue'
import PipeKeys from '../twin-editor/PipeKeys.vue'
import { schematicTiles, isCold, typesOf, newElementId, nextName, SCHEMATIC } from '../twin-editor/library.js'
import { align, distribute, preview as alignPreview, ALIGNS, DISTS } from '../twin-editor/align.js'
import { kbd, typing } from '../twin-editor/keys.js'
import { openOverlay, opened, applyOverlay, moveNode, resetNode, relayout, hideNode, restoreNode, renameNode, setTitle, unplacedIds, pinnedOf, sameOverlay, emptyOverlay,
  addedOf, addElement, deleteElement, duplicateElement, renameElement, moveNodes, growSize,
  isManual, pipesNow, livePipes, brokenPipes, dropBroken, takeover, usedPorts, canConnect, connectPipe, deletePipe, swapPipe, setPipeMedium, setPipeBypass, giveBackPipes, splitPipe, setRoute, rotateNodes, followRoutes, routesOf, endOf, newPipeId } from '../twin-editor/model.js'
import { portLabel, inlinePorts, templatePorts, hasPort, anchorsOf, box2D, portOffset, insertSpot, routes2D } from '@/twin/ports.js'
import { MEDIA, autoLook } from '@/twin/state.js'
import { initHistory, commit, undo, redo, canUndo, canRedo, undoLabel, redoLabel } from '../twin-editor/history.js'
import { makeSaver } from '../twin-editor/saver.js'
import { makeAutosave, local, retryable, retryAfterMs } from '../twin-editor/autosave.js'
import TwinPublishDialog from '../components/TwinPublishDialog.vue'
import TwinView3D from '../components/TwinView3D.vue'
import { twin3dOk } from '../twin3d.js'
import { me } from '../me.js'
import { api, errText } from '../api.js'
import { canEditTwin, SOURCES, shortTime, downloadJson, issueRow, twinErr } from '../twin.js'
import '../twin-host.css'

const route = useRoute(), router = useRouter(), sid = +route.params.id, tab = `/projects/${sid}?tab=twin`
const phase = ref('loading'), err = ref(''), title = ref(''), st = ref(null), auto = shallowRef(null), fullLay = shallowRef(null), live = ref(null)
const issues = shallowRef([]), h = shallowRef(initHistory(emptyOverlay())), savedAt = ref(0), since = ref(null), hasDraft = ref(false), sel = ref([route.query.select].flat()[0] || null)
// 改动序号：每做 / 撤销 / 重做一步加 1；发保存时记下（sentSeq），保存后的预览只在序号没变时才用（§3.6「保存期间又改了」）
const seq = ref(0); let sentSeq = 0
const saver = makeSaver((rev, c) => api.twinSaveDraft(sid, rev, c), () => h.value.present, () => { sentSeq = seq.value })
const user = () => me.value?.username
// 模板清单（F0 GET …/twin/library）：左栏示意图元格子、即时画 assets.add 用；读不到按内置表
const tpls = shallowRef(null), points = shallowRef(null), tiles = computed(() => schematicTiles(tpls.value, isCold(applied.value))), types = computed(() => typesOf(tpls.value))
// 自动底图原文里收窄过的接口（储气罐按空压机台数、总管只给 [a, b]）：{ 设备 id: [口…] }，读不到 = 按模板全部
const own = shallowRef(null)
const applied = computed(() => auto.value && applyOverlay(auto.value, preview.value ? asSeen(h.value.present, auto.value) : withGuesses(h.value.present), types.value))   // 猜的绑定只在编辑时叠在画面上，不进草稿的 bindings；预览（2D / 3D）和客户看到的一样，不叠
// 图上的示意图元（改动层 assets.add 里、合并后真画出来的）
const added = computed(() => { const on = new Set((applied.value?.devices || []).map((d) => d.id)); return addedOf(h.value.present).map((a) => a.id).filter((id) => on.has(id)) })
const isEl = (id) => added.value.includes(id)
// 多选（≥ 2 个）：和单选 sel 互斥；setPick 统一进出。placing：点了左栏格子、等着在画布上点位置的那个图元
const group = ref([]), placing = ref(null), hoverAlign = ref(null)
// F2：工具（select 选择 / pipe 管道）、选中的管道（和选中设备、多选互斥）、新管道的介质（记住上次选的）
const tool = ref('select'), selPipe = ref(null), keyPipe = ref(false)
const MED_KEY = 'newco.twinEditor.medium'
const medium = ref((() => { try { const m = localStorage.getItem(MED_KEY); return m in MEDIA ? m : 'air' } catch { return 'air' } })())
watch(medium, (m) => { try { localStorage.setItem(MED_KEY, m) } catch { /* 隐私模式 */ } })
watch(sel, (id) => { if (id && group.value.length) group.value = []; if (id) selPipe.value = null })
watch(group, (g) => { if (g.length) selPipe.value = null })
function setPick(ids) { ids = [...new Set(ids)]; if (ids.length > 1) { sel.value = null; group.value = ids } else { group.value = []; sel.value = ids[0] ?? null } }
// 看哪种：edit 编辑 / 2d 预览（和看板同一套 2D）/ 3d 预览。整份导入的图不能编辑，只有 2d / 3d
const mode = ref('edit'), preview = computed(() => mode.value !== 'edit'), can3d = twin3dOk(), fb3d = ref('')
const active = computed(() => (fullLay.value && mode.value === 'edit' ? '2d' : mode.value))
// 切模式：3D 里选中的那台回到编辑时留着（编辑 ↔ 2D 预览照旧清掉）；退回 2D 的原因只在刚退回的那次显示。
// 3D 没出来（出错 / 太卡 / 加载中点「回到 2D」）回到进 3D 之前的那一态（Fable 12-12）；从发布弹窗「看 3D 效果」来的，提示条上有「继续发布」
let before3d = 'edit'
const fromPub = ref(false)
function setMode(m) {
  if (m === '3d' && mode.value !== '3d') before3d = mode.value
  if (m !== '3d') fromPub.value = false
  if (!(m === 'edit' && mode.value === '3d')) sel.value = null
  group.value = []; placing.value = null; hoverAlign.value = null; selPipe.value = null; mark.value = null; tool.value = 'select'; keyPipe.value = false
  mode.value = m; fb3d.value = ''
}
function leave3d(why = '') { setMode(before3d); fb3d.value = why }
// 有没有客户还看不到的改动：草稿、没存上的、这次打开后做过的；没发布过、客户看的也不是这张自动图（默认图 / 文件）时，整张都算客户还看不到（Opus #192 建议 1）
const unpublished = computed(() => hasDraft.value || dirty.value || h.value.past.length > 0 || !!(st.value && !st.value.published && st.value.source !== 'auto'))
const banner3d = computed(() => (fullLay.value ? '3D 预览 · 整份导入的图 · 只看不改'
  : unpublished.value ? `3D 预览 · ${hasDraft.value || dirty.value || h.value.past.length ? '草稿' : '还没发布过'}，客户还看不到 · 只看不改`
  : `3D 预览 · 和${st.value?.published ? `已发布的第 ${st.value.published.seq} 版` : '客户现在看到的'}一样 · 只看不改`))
const modes = computed(() => [...(fullLay.value ? [] : [{ k: 'edit', label: '编辑', short: '编辑', icon: Pencil, tip: '拖设备调位置' }]),
  { k: '2d', label: fullLay.value ? '2D' : '2D 预览', short: '2D', icon: Layers, tip: '只看效果，和看板同一套 2D' },
  ...(can3d ? [{ k: '3d', label: '3D 预览', short: '3D', icon: Box, tip: '这份图在看板 3D 孪生里的样子（含没发布的改动）' }] : [])])
// 编辑器就绪后浏览器空闲时先把 3D 分包取下来（电脑才进得了编辑器；手机门口不预取），点 3D 时就不用等下载
let prefetched = false
function prefetch3d() {
  if (prefetched) return; prefetched = true
  const go = () => import('@/components/twin/Twin3D.vue').catch(() => {})   // 失败不管：点 3D 时会再取、再报
  globalThis.requestIdleCallback ? requestIdleCallback(go, { timeout: 5000 }) : setTimeout(go, 2000)
}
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

// 自动底图收窄过的接口。读不到时 own 留 null，连管道那一步再读一次（不知道就存，服务端会把接到收窄口上的管道丢掉）
const loadOwn = () => api.twinExport(sid, { source: 'base' }).then((r) => { if (alive) own.value = Object.fromEntries((Array.isArray(r?.assets) ? r.assets : []).filter((a) => a && Array.isArray(a.ports)).map((a) => [a.id, a.ports])) }).catch(() => {})
// 模板清单 + 本站测点（带最新值）。测点值会旧：打开下拉时、有绑定要靠它出读数时再读
let libAt = 0
const loadLib = () => { libAt = Date.now(); return api.twinLibrary(sid).then((r) => { if (!alive) return; if (Array.isArray(r?.templates)) tpls.value = r.templates; if (Array.isArray(r?.points)) points.value = r.points; aiOn.value = r?.ai_suggest === true }).catch(() => {}) }
const freshLib = (ms) => { if (Date.now() - libAt >= ms) loadLib() }
// 客户现在看到的那份布局：实时接口按它算，和画布上的绑定比一比才知道哪几台的读数要换（读不到就不换）
const seenLay = shallowRef(null)
let seenBad = false, seenNo = 0   // 没读到：跟着下一次 poll 再读；seenNo：晚到的旧结果不盖新的
function loadSeen(s) {
  const no = ++seenNo; seenBad = false
  if (!s.published && s.source === 'auto') { seenLay.value = auto.value; return }
  return api.twinPreview(sid, { source: 'current' }).then((r) => { if (alive && no === seenNo) seenLay.value = r?.layout || null }).catch(() => { if (no === seenNo) seenBad = true })
}
let bindTo = route.query.bind ? { id: sel.value, key: String([route.query.bind].flat()[0]) } : null   // ?bind= 只用一次（载入对方的会再走一遍 load）
let fixTo = ['pipe', 'broken', 'band'].find((k) => k === [route.query.fix].flat()[0]) || null   // ?fix=（「去解决」）也只用一次
let asked = false   // 「管道改成你来管？」本次打开问过了
async function load() {
  phase.value = 'loading'; err.value = ''; fullLay.value = null; seq.value++; autos.stop()   // 载入对方的：在途的旧预览（序号对不上）、排着的自动保存都作废
  try {
    const [p, s] = await Promise.all([api.project(sid), api.twin(sid)])
    title.value = [p.tenant?.name, p.name].filter(Boolean).join(' · '); st.value = s
    if (!canEditTwin(s)) { phase.value = 'denied'; return }
    const isFile = ['repo', 'local'].includes(s.source), d0 = isFile ? await api.twinDraft(sid) : null
    if (isFile && !handOf(d0.content)) { phase.value = 'file'; return }   // 客户看到的是文件：先转成可编辑的（§4.10），不然平台发布会盖掉手写内容（§3.5）
    const lib0 = loadLib()   // 读不到：格子按内置表出、右栏不出绑点位
    asked = false; loadOwn()
    const [d, a] = await Promise.all([d0 || api.twinDraft(sid), api.twinPreview(sid, { source: 'base' })])
    const pub = !d.content && s.published ? { mode: s.published.mode, content: s.published.mode === 'overlay' ? await api.twinExport(sid, { source: 'published' }) : {} } : null
    const o = openOverlay(d, pub)
    auto.value = a.layout; seenLay.value = null; loadSeen(s); hasDraft.value = !!d.content; since.value = null; savedAt.value = 0; baseSeq.value = s.published?.seq ?? null
    mark.value = null; h.value = initHistory(tidyReview(o.overlay) || emptyOverlay()); saver.open(o.draft_rev, o.overlay || emptyOverlay(), d.at)
    const lv = o.editable && local.read(sid, user()), sameBase = lv && sameOverlay(lv.overlay.base ?? null, h.value.present.base ?? null), lc = sameBase && { ...lv, overlay: tidyReview(opened(lv.overlay)) }   // 旧副本里没写编号的管道也补上
    if (lc && sameOverlay(lc.overlay, h.value.present)) local.clear(sid, user())
    // 这个框不能点外面 / Esc 关掉（must）：关掉后一改就会用新内容盖掉这份副本，上次的改动就无声丢了，所以只给两个明确的选择
    else if (lc) ask.value = { must: true, title: '有上次没保存上的改动', text: `上次（${shortTime(lc.at)}）有 ${lc.count} 处改动没保存上，要恢复吗？`, acts: [
      { label: '不要了', variant: 'outline', run: () => local.clear(sid, user()) }, { label: '恢复', run: () => restoreLocal(lc) }] }
    else if (lv) ask.value = { must: true, title: '有上次没保存上的改动', text: `上次（${shortTime(lv.at)}）有 ${lv.count} 处改动没保存上。这张图的底图后来换过了，这些改动接不上，恢复不了。要留一份就先下载。`, acts: [
      { label: '不要了', variant: 'outline', run: () => local.clear(sid, user()) }, { label: '下载后清掉', run: () => { downloadJson(lv.overlay, `twin-${sid}-没保存的改动.json`); local.clear(sid, user()) } }] }
    // 底栏的问题按打开时这一份算（有草稿看草稿、发布过看已发布）；读不到就用自动底图的
    const src = d.content ? 'draft' : s.published ? 'published' : null
    issues.value = (src && o.editable ? await api.twinPreview(sid, { source: src }).catch(() => a) : a).issues || []
    if (!o.editable) fullLay.value = (await api.twinPreview(sid, { source: d.content ? 'draft' : 'published' })).layout
    phase.value = a.layout?.devices?.length ? 'ready' : 'empty'
    if (can3d && phase.value === 'ready') prefetch3d()
    if (sel.value && !applied.value?.devices.some((x) => x.id === sel.value)) sel.value = null   // ?select= 指向不存在 / 已隐藏的设备：不选
    const bk = bindTo, fx = fixTo; bindTo = fixTo = null
    if (fx && o.editable && phase.value === 'ready') { const id = sel.value; await lib0; if (alive && sel.value === id) goFix(id, fx) }
    if (bk?.id && sel.value === bk.id && o.editable && phase.value === 'ready') { await lib0; if (alive && sel.value === bk.id) goBind(bk.id, bk.key) }
  } catch (e) { err.value = errText(e); phase.value = 'error' }
}

// 一步操作：和现在一样（点一下没挪、拖回原处）就不进撤销栈
// 存了手工走线的管道跟着设备走（F3）：比这一步前后图上的坐标；保不住的退回自动走线，说一声。raw：整份换进来的（恢复本地副本），坐标和走线本来就是一套，不调
const coords = (l) => l?.view2d?.nodes || (l ? freeze2D(l) : {})
function act(next, label, raw) {
  if (sameOverlay(next, h.value.present)) return
  if (!raw && Object.keys(routesOf(next)).length) {
    const L = applyOverlay(auto.value, next, types.value), r = followRoutes(next, coords(applied.value), coords(L), L)
    next = r.overlay
    if (r.lost.length) toast(`${r.lost.length === 1 ? '有一根管道' : `有 ${r.lost.length} 根管道`}的拐点保不住，已回到自动走线。${kbd('⌘Z')} 可以撤销`, { id: 'twin-lost-route' })   // 同一个 id：方向键连着挪只占一条
  }
  next = pruneReview(h.value.present, next)   // 人手改过的那一项自动去掉「待核对」
  h.value = commit(h.value, next, label); since.value ??= new Date().toISOString(); tipSeen(); changed()
}
// 每一步改动之后：序号加 1、本地副本跟上、30 秒后自动存（冲突没处理完时不自动存，等人在冲突窗里选）
function changed() { seq.value++; prune(); keepLocal(); if (saver.status !== 'conflict') autos.touch() }
// 撤销 / 重做 / 任何一步之后：选中、多选里图上已经没有的（撤掉了刚加的图元、重做了删除）去掉，
// 不然 Del 会把一个不存在的 id 当本站设备去隐藏（写出 assets.hide: ['m-…']，服务端报 overlay_orphan），⌘D 也会报错
function prune() {
  const has = (id) => applied.value?.devices.some((d) => d.id === id)
  if (sel.value && !has(sel.value)) sel.value = null
  if (group.value.some((id) => !has(id))) setPick(group.value.filter(has))
  if (selPipe.value && !pipeInfo.value) selPipe.value = null
  if (mark.value && !markInfo.value) mark.value = null
}
const keepLocal = () => (dirty.value ? local.write(sid, user(), { overlay: h.value.present, rev: saver.rev, count: mine.value.count }) : local.clear(sid, user()))
// 恢复本地副本：算一步改动。草稿在这期间被人存过（draft_rev 变大了）就带当时的 draft_rev 存，让服务端报冲突、弹冲突窗，不悄悄盖掉别人的
// 先改 draft_rev 再 act：act 会马上把本地副本重写一遍，要写进去的是旧的 draft_rev，不然再崩一次、再恢复就带着新的 draft_rev 悄悄盖掉对方
function restoreLocal(lc) { if (lc.rev != null && lc.rev < saver.rev) saver.rev = lc.rev; act(lc.overlay, '恢复上次没保存的改动', true) }
function onMove(id, xy, pipeId) {
  const cur = shown.value.view2d?.nodes?.[id]
  if (cur && cur[0] === xy[0] && cur[1] === xy[1]) return   // 放回原处：连第一次的固化也不做（图没变，不该出草稿）
  const name = applied.value.devices.find((d) => d.id === id)?.name || id
  if (pipeId && isEl(id)) xy = insertSpot(applied.value, pipeId, applied.value.devices.find((d) => d.id === id) || { id }, xy)
  const next = growSize(moveNode(h.value.present, id, xy, ctx.value), [id], ctx.value)
  if (pipeId && isEl(id)) { insertInto(pipeId, id, next, `${name} 串进管道`, `${name} 串进了这根管道`, () => { sel.value = id }); return }
  act(next, `${unplaced.value.includes(id) ? '摆上图' : '移动'} ${name}`)
  sel.value = id; say(`已移到 X ${xy[0]} Y ${xy[1]}`)
}
// 多选整体拖动 / 对齐 / 等距：一次一步
function onMoveMany(moves, label = `移动 ${Object.keys(moves).length} 台`) {
  const ids = Object.keys(moves)
  if (!editing.value || !ids.length) return
  act(growSize(moveNodes(h.value.present, moves, ctx.value), ids, ctx.value), label)
}
// 方向键挪：连续按同一台（中间没做别的、间隔不到 1 秒）算一步撤销。记下这一串开始前的历史 base，每按一次都从 base 重算一步
// （h = base 再 act），不靠「再撤销一次」——来回按挪回原处时那一步没提交，再撤销就会撤掉之前无关的一步（第 1 轮评审必须修）。
// 挪回原处（这一串的净结果是没动）：回到 base，这一串结束，下一次按重新开始
let nudging = null
function onNudge(id, dx, dy) { nudgeIds([id], dx, dy) }
// 多选时方向键整体挪（F1）：规则同单台，这一组（同一批 id）连着按算一步
function nudgeIds(ids, dx, dy) {
  const N = shown.value.view2d?.nodes, key = ids.join('\n')
  if (!editing.value || !ids.length || ids.some((id) => !N?.[id])) return
  const moves = Object.fromEntries(ids.map((id) => [id, [N[id][0] + dx, N[id][1] + dy]]))
  const again = nudging?.id === key && nudging.last === h.value && Date.now() - nudging.t < 1000
  const base = again ? nudging.base : h.value
  const next = growSize(ids.length === 1 ? moveNode(base.present, ids[0], moves[ids[0]], ctx.value) : moveNodes(base.present, moves, ctx.value), ids, ctx.value)   // 挪出图幅：图幅跟着长（同拖动）
  const xy = moves[ids[0]]
  sayLater(ids.length === 1 ? `已移到 X ${xy[0]} Y ${xy[1]}` : `${ids.length} 个一起${dx ? `${dx > 0 ? '右' : '左'}移 ${Math.abs(dx)}` : `${dy > 0 ? '下' : '上'}移 ${Math.abs(dy)}`}`)
  if (sameOverlay(next, base.present)) { if (again) { h.value = base; changed() } nudging = null; return }
  h.value = base; act(next, ids.length === 1 ? `${unplaced.value.includes(ids[0]) ? '摆上图' : '移动'} ${nameOf(ids[0])}` : `移动 ${ids.length} 台`)
  nudging = { id: key, base, last: h.value, t: Date.now() }
}
// 按住方向键会连着触发：等停下 400 ms 再念最后的坐标，不一格一格念
const said = ref('')
let sayT = 0
function say(t) { clearTimeout(sayT); said.value = ''; nextTick(() => { said.value = t }) }
function sayLater(t) { clearTimeout(sayT); sayT = setTimeout(() => say(t), 400) }
// 撤销 / 重做后文字和框的序号可能指到另一条：选中一律清掉，不然 Del 会删错
const doUndo = () => { if (canUndo(h.value)) { mark.value = null; h.value = undo(h.value); changed() } }, doRedo = () => { if (canRedo(h.value)) { mark.value = null; h.value = redo(h.value); changed() } }
const nameOf = (id) => applied.value?.devices.find((d) => d.id === id)?.name || auto.value?.devices.find((d) => d.id === id)?.name || id
const hidden = computed(() => (h.value.present.assets?.hide || []).filter((id) => auto.value?.devices.some((d) => d.id === id)))
// 隐藏时拿掉的位置 / 绑定先记着（本次打开期间），恢复时放回去；打开前就隐藏的没有记录，恢复后落到未摆放（§3.3）。
// 第一次固化前隐藏、之后又恢复的同理：固化时它不在图上，没有坐标可写，也进未摆放，由人摆。
// 顶栏「基于…」：没发布过时编辑器总从自动图开始（TWIN_AUTO 关着也一样），别说成客户现在看到的那份。
// 顶栏只放短的，客户现在看到的是哪份放在悬停提示里（长了会把按钮挤成两行）
const isHand = computed(() => !!handOf(h.value?.present)), relayoutName = computed(() => (isHand.value ? '回到手画的位置' : '重新自动排布'))   // 手画图转来的（§4.10）
const baseLine = computed(() => (st.value?.published ? `基于第 ${st.value.published.seq} 版` : isHand.value ? '基于手画图' : '基于自动图'))
const baseHint = computed(() => { const s = st.value
  if (!s || s.published || s.source === 'auto' || !SOURCES[s.source]) return undefined   // 不认识的来源：别写出「是undefined」
  return `客户现在看到的是${s.source === 'default' ? '默认图' : SOURCES[s.source]}，发布后换成这张` })
const stash = new Map()
async function onHide(id) {
  if (!editing.value || !id || hidden.value.includes(id)) return
  if (!auto.value?.devices.some((d) => d.id === id)) return   // 只隐藏本站设备：示意图元、图上没有的 id 写进 assets.hide 服务端会报 overlay_orphan
  // 用键盘隐藏的（焦点在图上、小浮条上或者没有焦点）：被隐藏的节点会卸载，焦点改落到下一台（没有就上一台），不掉回页面开头
  const cv = document.querySelector('[data-testid=twin-canvas]'), a = document.activeElement
  const ids = canvas.value?.order?.() || [], i = ids.indexOf(id), next = ids[i + 1] ?? ids[i - 1]
  const r = hideNode(h.value.present, id); stash.set(id, r.stash)
  act(r.overlay, `隐藏 ${nameOf(id)}`); if (sel.value === id) sel.value = null; say(`已隐藏 ${nameOf(id)}，可在右栏恢复`)
  if (!a || a === document.body || cv?.contains(a)) { await nextTick(); next ? canvas.value?.focusNode(next) : cv?.focus() }
}
function onRestore(id) { if (editing.value) { act(restoreNode(h.value.present, id, stash.get(id), auto.value, own.value, types.value), `恢复 ${nameOf(id)}`); say(`已恢复 ${nameOf(id)}`) } }
function onRename(id, v) { act(isEl(id) ? renameElement(h.value.present, id, v) : renameNode(h.value.present, id, v, ctx.value), `改名 ${nameOf(id)}`) }

// ---------- F1：示意图元 ----------
// 放下（左栏拖上来、点格子再点画布、键盘）：本站设备 = 摆上图（同拖动）；示意图元 = 加进 assets.add，自动选中，右栏马上能改名
const takenIds = () => new Set([...(auto.value?.devices || []).flatMap((d) => [d.id, d.device].filter(Boolean)), ...addedOf(h.value.present).map((a) => a.id)])
function onPlace(item, xy, pipeId) {
  placing.value = null
  if (!editing.value || preview.value) return
  if (item.kind === 'device') return onMove(item.id, xy)
  const id = newElementId(takenIds()), name = nextName(item.name || item.label, (applied.value?.devices || []).map((d) => d.name))
  if (pipeId) xy = insertSpot(applied.value, pipeId, { id, template: item.template, type: item.type }, xy)
  const next = growSize(addElement(h.value.present, { id, template: item.template, name }, xy, ctx.value), [id], ctx.value)
  if (pipeId) { insertInto(pipeId, id, next, `加 ${name}，串进管道`, `已加上 ${name}，串进了这根管道`, () => { sel.value = id }); return id }
  act(next, `加 ${name}`)
  sel.value = id; say(`已加上 ${name}，在 X ${xy[0]} Y ${xy[1]}`)
  return id
}
// 键盘放：画布可见区中间最近的网格点，和已有的东西重叠就往右挪到空处；放完焦点进这个图元（接着能用方向键挪）
async function onDropKey(item) {
  const c = canvas.value?.center?.() || [400, 300], L = shown.value, N = L?.view2d?.nodes || {}
  const me = boxH({ type: item.type, name: item.name || item.label }), bs = (L?.devices || []).filter((d) => N[d.id]).map((d) => ({ x: N[d.id][0], y: N[d.id][1], ...boxH(d) }))
  let x = Math.max(Math.round(c[0] / 10) * 10, me.w / 2 + 20), y = Math.max(Math.round(c[1] / 10) * 10, me.h / 2 + 20)
  for (let i = 0; i < 60 && bs.some((b) => Math.abs(b.x - x) < (b.w + me.w) / 2 && Math.abs(b.y - y) < (b.h + me.h) / 2); i++) x += 40
  const id = onPlace(item, [x, y])
  if (id) { await nextTick(); canvas.value?.focusOn(id); canvas.value?.focusNode(id) }
}
async function onDelete(id, quiet = false, stay = false) {   // quiet：Del 键删的，提示条已经说了，不再念一遍；stay：在右栏清单里删的，焦点留在清单，不跳去画布
  if (!editing.value || !id) return
  if (!isEl(id)) return onHide(id)
  const cv = document.querySelector('[data-testid=twin-canvas]'), a = document.activeElement
  const ids = canvas.value?.order?.() || [], i = ids.indexOf(id), next = ids[i + 1] ?? ids[i - 1], name = nameOf(id)
  act(deleteElement(h.value.present, id), `删除 ${name}`); if (sel.value === id) sel.value = null
  if (!quiet) say(`已删除 ${name}，${kbd('⌘Z')} 可以撤销`)
  if (!stay && (!a || a === document.body || cv?.contains(a))) { await nextTick(); next ? canvas.value?.focusNode(next) : cv?.focus() }
}
// 旋转 90°（F6）：一台或多台，一步；不能转的图元跳过并说一声
function onRotate(ids) {
  if (!editing.value) return
  if (!ids.length) return toast(`先选中要转的图元，再按 ${kbd('⇧R')}`)
  const off = ids.filter((id) => unplaced.value.includes(id)); if (off.length === ids.length) return toast('还没摆上图，先拖到图上再转')
  const r = rotateNodes(h.value.present, ids.filter((id) => !off.includes(id)), ctx.value), what = ids.length > 1 ? `${r.n} 个` : nameOf(ids[0])
  if (!r.n) return toast(ids.length > 1 ? '选中的这些都不能转' : `「${nameOf(ids[0])}」不能转：只有泵、流量计、过滤器、调压阀、放气阀、总管能转`)
  act(r.overlay, `旋转 ${what}`, true)
  const tail = [ids.length > r.n && `${ids.length - r.n} 个不能转，没动`, r.lost && `${r.lost} 根管道的手工走线回到自动`].filter(Boolean).join('，')
  say(`${what} 转了 90°${tail ? `。${tail}` : ''}`); if (tail) toast(`${tail}。${kbd('⌘Z')} 可以撤销`, { id: 'twin-rotate' })
}
function onDuplicate(id) {
  if (!editing.value || !id) return
  if (!isEl(id)) return toast('本站设备不能复制：新设备要先在设备配置里录入')
  const src = addedOf(h.value.present).find((a) => a.id === id), p = shown.value.view2d?.nodes?.[id]
  if (!src || !p) return
  const nid = newElementId(takenIds()), base = SCHEMATIC.find((s) => s.template === src.template), name = nextName(src.name?.replace(/ \d+$/, '') || base?.name || base?.label, (applied.value?.devices || []).map((d) => d.name))
  act(growSize(duplicateElement(h.value.present, id, nid, name, [p[0] + 40, p[1] + 40], ctx.value), [nid], ctx.value), `再来一个 ${name}`)
  sel.value = nid; say(`已再加一个 ${name}`)
}
// 多选：从图上拿掉（本站设备隐藏、示意图元删除），一步
function onRemoveMany() {
  const ids = group.value.filter((id) => applied.value?.devices.some((d) => d.id === id))
  if (!editing.value || !ids.length) return
  let o = h.value.present
  for (const id of ids) { if (isEl(id)) o = deleteElement(o, id); else { const r = hideNode(o, id); stash.set(id, r.stash); o = r.overlay } }
  act(o, `从图上拿掉 ${ids.length} 个`); setPick([]); say(`已从图上拿掉 ${ids.length} 个，${kbd('⌘Z')} 可以撤销`)
}
// 对齐 / 等距：按画布上的占位（同吸附的 boxH）算；悬停按钮时画布上画虚框预告
// 框用画布上画出来的图元本体（同选中框；名称行不算），不用吸附的占位：占位把名称、状态行都算进去，三台空压机上下排时占位正好挨着，间距全算成 0
const gBoxes = computed(() => { const L = shown.value, N = L?.view2d?.nodes || {}
  if (canvas.value?.drawn) return canvas.value.drawn(group.value)
  return group.value.map((id) => L?.devices.find((d) => d.id === id)).filter((d) => d && N[d.id]).map((d) => ({ id: d.id, x: N[d.id][0], y: N[d.id][1], ...boxH(d), dx: 0, dy: 0 })) })
// 对齐 / 等距按本体算出的是本体中心，换回节点坐标（减去本体相对节点的偏移）；没挪的不出现
const alignMoves = (k) => { const N = shown.value?.view2d?.nodes || {}, m = k === 'x' || k === 'y' ? distribute(gBoxes.value, k) : align(gBoxes.value, k)
  return Object.fromEntries(Object.entries(m).map(([id, p]) => { const b = gBoxes.value.find((x) => x.id === id); return [id, [Math.round(p[0] - b.dx) + 0, Math.round(p[1] - b.dy) + 0]] })
    .filter(([id, p]) => p[0] !== N[id]?.[0] || p[1] !== N[id]?.[1])) }
const alignLabel = (k) => [...ALIGNS, ...DISTS].find((a) => a.k === k)?.label
const alignTips = computed(() => { const nm = Object.fromEntries(gBoxes.value.map((b) => [b.id, nameOf(b.id)]))
  return group.value.length > 1 ? Object.fromEntries([...ALIGNS, ...DISTS].map((a) => [a.k, alignPreview(gBoxes.value, a.k, nm)])) : {} })
const ghosts = computed(() => (hoverAlign.value && group.value.length > 1 ? alignMoves(hoverAlign.value) : null))
function onAlign(k) {
  hoverAlign.value = null
  const moves = alignMoves(k), n = Object.keys(moves).length
  if (!n) return say(`已经${k === 'x' || k === 'y' ? '等距' : alignLabel(k)}了`)
  onMoveMany(moves, `${alignLabel(k)} ${gBoxes.value.length} 个`); say(`已${alignLabel(k)}，挪了 ${n} 个`)
}
function selectAll() { setPick((canvas.value?.order?.() || []).filter((id) => !unplaced.value.includes(id))); if (group.value.length > 1) say(`已选 ${group.value.length} 个`) }
// 左栏：窄于 1280 默认收起、展开时盖在画布上；[ 或顶栏按钮切换。/ 跳到搜索框（收着就先展开）
const narrowL = useMediaQuery('(max-width: 1279.98px)'), libOpen = ref(true), lib = ref(null)
watch(narrowL, (n) => { libOpen.value = !n }, { immediate: true })
async function toggleLib() {
  const inLib = !!document.querySelector('[data-testid=twin-library]')?.contains(document.activeElement)
  libOpen.value = !libOpen.value
  if (!libOpen.value && inLib) { await nextTick(); document.querySelector('[data-testid=twin-lib-toggle]')?.focus() }
}
async function findInLib() { libOpen.value = true; await nextTick(); lib.value?.focusSearch() }
// ---------- F2：管道 ----------
const pipes = computed(() => (applied.value ? pipesNow(h.value.present, applied.value) : []))
const live2 = computed(() => (applied.value ? livePipes(h.value.present, applied.value) : []))
const used = computed(() => [...usedPorts(live2.value)])
const manual = computed(() => isManual(h.value.present))
const devOf = (id) => applied.value?.devices.find((d) => d.id === id)
const endName = (e) => { const m = endOf(e), d = m && devOf(m[0]); return d ? `${d.name} · ${portLabel(d, m[1])}` : e }
// 右栏的管道属性：选中的那根（图上画得出来的）
const pipeInfo = computed(() => { const p = selPipe.value && pipes.value.find((x) => x.id === selPipe.value)
  return p && applied.value?.topology?.pipes?.some((x) => x.id === p.id) ? { id: p.id, from: endName(p.from), to: endName(p.to), medium: p.medium in MEDIA ? p.medium : 'air', bypass: !!p.bypass, bent: !!routesOf(h.value.present)[p.id] } : null })
// 模板清单没读到、又换成了内置表里没有的模板：图上还按原来的模板画，接口对不对得上说不准，不说断头、不给「清掉」
const unsure = computed(() => !tpls.value && Object.values(h.value.present.assets?.patch || {}).some((p) => p?.template && !types.value[p.template]))
const broken = computed(() => (applied.value && !unsure.value ? brokenPipes(h.value.present, applied.value, auto.value) : []))
function onDropBroken() { const n = broken.value.length; if (!editing.value || preview.value || !n) return
  act(dropBroken(h.value.present, applied.value, auto.value), `清掉 ${n} 根接不上的管道`); say(`已清掉 ${n} 根接不上的管道`) }
// 悬空管道（人管的管道里一端的设备或接口图上没有，服务端会去掉它）：还接着的那一端画红圈
const dangling = computed(() => { if (!manual.value || !shown.value) return []
  const N = shown.value.view2d?.nodes || {}, out = []
  for (const p of broken.value) {
    const ends = [p.from, p.to].map((e) => { const m = endOf(e), d = m && devOf(m[0]); return d && hasPort(d, m[1]) ? m : null })
    if (ends.every(Boolean)) continue   // 两头都在、只是接口被后画的管占了：那个口接得好好的，不画红圈
    const ok = ends.find(Boolean), d = ok && devOf(ok[0]), o = d && N[ok[0]] && portOffset(d, ok[1], box2D(d, autoLook(shown.value), N[ok[0]]))
    if (o) out.push({ x: N[ok[0]][0] + o[0], y: N[ok[0]][1] + o[1] })
  }
  return out })
/** 动管道的一步：管道还是自动的，先确认一次（之后整套归人管），继续了再做；这一步（接管 + 这次改动）撤销栈里算一步 */
function pipeEdit(run, label, text, done) {
  if (!editing.value || preview.value) return
  const go = () => { act(run(takeover(h.value.present, applied.value, auto.value)), label); done?.(); if (text) say(text) }
  if (manual.value || asked) return go()
  ask.value = { title: '管道改成你来管？', text: '动了管道以后，管道就全部由你来管，以后新加的设备要自己连。继续？', acts: [{ label: '继续', run: () => { asked = true; go() } }] }
}
const WHY = { used: '这个接口已经接了管。要分支，拖一个「分气块」上来', self: '不能接到同一台设备上', port: '这台设备没有这个接口', missing: '设备不在图上' }
async function onConnect({ from, to }) {
  if (!own.value) { await loadOwn(); if (!alive) return }
  if (!own.value) { const t = '设备的接口清单没读到，这根管道先没连。检查网络后再试一次'; toast(t); say(t); return }
  const c = canConnect(h.value.present, applied.value, from, to)
  if (!c.ok) { toast(WHY[c.why]); say(WHY[c.why]); return }
  const id = newPipeId(pipes.value.map((p) => p.id)), A = endName(`${from.id}:${from.port}`), B = endName(`${to.id}:${to.port}`)
  pipeEdit((o) => connectPipe(o, applied.value, { id, from, to, medium: medium.value }, own.value), `连管道 ${nameOf(from.id)} → ${nameOf(to.id)}`, `已连上：${A} 到 ${B}，${MEDIA[medium.value]}`)
  return id
}
function pickPipe(id) { selPipe.value = id; if (id) { sel.value = null; group.value = []; say(`已选中管道：${pipeInfo.value?.from} 到 ${pipeInfo.value?.to}`) } }
function onDeletePipe() { const p = pipeInfo.value; if (!p) return
  pipeEdit((o) => deletePipe(o, applied.value, p.id), '删管道', `已删除管道，${kbd('⌘Z')} 可以撤销`) }
function onSwap() { const p = pipeInfo.value; if (!p) return
  pipeEdit((o) => swapPipe(o, applied.value, p.id), '对调流向', `已对调：现在从 ${p.to} 流到 ${p.from}`) }
function onMedium(m) {
  medium.value = m
  const p = pipeInfo.value
  if (p && p.medium !== m) pipeEdit((o) => setPipeMedium(o, applied.value, p.id, m), '改介质', `介质改成 ${MEDIA[m]}`)
}
function onBypass(on) { const p = pipeInfo.value; if (!p) return
  pipeEdit((o) => setPipeBypass(o, applied.value, p.id, on), on ? '标成旁通' : '取消旁通', on ? '已标成旁通：画成细虚线，不算气流' : '已取消旁通') }
// 管道刚从自动改成人管：走线从「按类型」换成「按接口」（冷机冷冻水口偏 24…），折线的两头跟到接口上
function onPorts(o, id, pts) {
  const L = applyOverlay(auto.value, o, types.value), q = routes2D({ ...L, view2d: { ...L.view2d, nodes: coords(L) } }).find((r) => r.p.id === id)?.pts
  const d = (a, b) => [a[0] - b[0], a[1] - b[1]]
  const r = q && followEnds(pts, d(q[0], pts[0]), d(q.at(-1), pts.at(-1)))
  if (!r) toast('拐点对不上接口，已按自动走线画')
  return r || null
}
// F3：拐点。pts：拖 / 加 / 删之后的折线；null = 回到自动走线；undefined = 这一段太短，加不下
function onBend(id, pts) {
  if (pts === undefined) { const t = '这一段太短，加不下拐点'; toast(t); return say(t) }
  selPipe.value = id
  if (!pts && !routesOf(h.value.present)[id]) { const t = '这个拐点是自动走线要用的，删不掉。拖动它可以改走线'; toast(t); return say(t) }
  const was = manual.value
  pipeEdit((o) => setRoute(o, id, pts && !was ? onPorts(o, id, pts) : pts, ctx.value), pts ? '改走线' : '回到自动走线', pts ? '' : '已回到自动走线')
}
// 手画的图转成可编辑的（§4.10）：只存草稿，客户看到的不变。从哪份转由服务端定：草稿是整份的用草稿，否则客户看到的那份
function askConvert() {
  const s = st.value, mine = s?.draft?.mode === 'full', n = s?.devices?.unplaced || 0
  ask.value = { title: '转成可编辑的图？', text: `${mine ? '会把这份导入的草稿转成可编辑的，接着在这里改。' : `会把客户现在看到的图做成草稿，接着在这里改。${s?.draft ? '现在的草稿会被替换。' : ''}`}${!mine && n ? `本站有、图上没画的 ${n} 台会放进「已隐藏」。` : ''}发布之前客户看到的不变。`,
    acts: [{ label: '转', run: async () => {
      try { const r = await api.twinConvert(sid, { draft_rev: phase.value === 'file' ? s.draft_rev : saver.rev }); local.clear(sid, user()); ask.value = null; { const n = (r?.issues || []).filter((i) => i.code === 'convert_changed'); if (n.length) toast(`转好了。有 ${n.length} 处和原来不一样`, { description: n.map((i) => i.msg).join('；'), duration: 12000 }); else toast.success('转好了，可以改了') }; await load() } catch (e) { toast.error(`没转成：${e?.code === 'twin_invalid' ? e.items?.find((i) => i.level === 'error')?.msg || '这张图本身有错误' : twinErr(e)}`); if (e?.code === 'draft_conflict') load() }
    } }] } }
function askGiveBack() { ask.value = { title: '把管道交还自动？', text: `手画的管道会全部丢掉，管道回到按设备清单自动连。可以撤销（${kbd('⌘Z')}）。`,
  acts: [{ label: '交还自动', variant: 'destructive', run: () => { act(giveBackPipes(h.value.present), '把管道交还自动'); asked = false; selPipe.value = null; say('管道已交还自动') } }] } }
const TOOL_SAY = { pipe: '管道工具：从一个接口拖到另一个接口', note: '文字工具：在画布上点一下，直接打字', area: '区域框工具：在画布上拖出一个框', select: '选择工具' }
function setTool(t) { if (!editing.value || preview.value) return; tool.value = t; if (t !== 'select') placing.value = null; if (t === 'note' || t === 'area') pickMark(null, true); else if (t === 'pipe') mark.value = null; say(TOOL_SAY[t]) }
// ---------- F3b：文字、区域框（{ kind, i }）；和设备、管道只选中一样 ----------
const mark = ref(null)
const marks = computed(() => { const V = applied.value?.view2d
  return [...notesOf(V).map(({ m, i }) => ({ kind: 'note', i, text: m.text, size: m.size || 's' })), ...areasOf(V).map(({ m, i }) => ({ kind: 'area', i, text: String(m.label ?? ''), view: m.view !== false, dir: m.dir || 'iso' }))] })
const markInfo = computed(() => (mark.value && marks.value.find((m) => m.kind === mark.value.kind && m.i === mark.value.i)) || null)
const markName = (m) => (m.kind === 'note' ? `文字「${m.text}」` : m.text ? `区域框「${m.text}」` : '区域框')
function pickMark(m, clear) { if (m || clear) { sel.value = null; group.value = []; selPipe.value = null } mark.value = m; if (m && markInfo.value) say(`已选中${markName(markInfo.value)}`) }
watch([sel, group, selPipe], () => { if (sel.value || group.value.length || selPipe.value) mark.value = null }, { flush: 'sync' })
function onMarkAdd(kind, item) {
  if (!editing.value) return
  act(addMark(h.value.present, kind, item, ctx.value), kind === 'note' ? '加文字' : '加区域框'); tool.value = 'select'
  const m = marks.value.filter((x) => x.kind === kind).at(-1); if (m) pickMark({ kind, i: m.i })
  say(`已加上${kind === 'note' ? `文字「${item.text}」` : item.label ? `区域框「${item.label}」` : '区域框'}`)
}
// 同一条连着改（方向键、右栏打字，间隔不到 1 秒）算一步撤销：做法同 nudgeIds，每次都从这一串开始前的 base 重算。
// first：这一串开始时记下的东西，后面几次沿用（框里有什么按开始那一刻算，同拖动，不会把路过的设备扫进来）
function markStep(key, label, run, first) {
  const again = nudging?.id === key && nudging.last === h.value && Date.now() - nudging.t < 1000, base = again ? nudging.base : h.value
  const kept = again ? nudging.kept : first?.(), next = run(base.present, kept)
  if (sameOverlay(next, base.present)) { if (again) { h.value = base; changed() } nudging = null; return }
  h.value = base; act(next, label); nudging = { id: key, base, kept, last: h.value, t: Date.now() }
}
const markKey = (m) => `mark ${m.kind} ${m.i}`
function onMarkSet(patch) { const m = markInfo.value; if (editing.value && m) markStep(`${markKey(m)} ${Object.keys(patch)}`, `改${markName(m)}`, (o) => setMark(o, m, patch, ctx.value)) }
function onMarkText(m, text) { if (editing.value) act(setMark(h.value.present, m, m.kind === 'note' ? { text } : { label: text || undefined }, ctx.value), m.kind === 'note' ? '改文字' : '改区域框标题') }
function onMarkMove(m, d, box) { if (editing.value) act(moveMark(h.value.present, m, d, ctx.value, { nodes: coords(applied.value), ...box }), m.kind === 'note' ? '移动文字' : '移动区域框') }
function onMarkRect(i, rect) { if (editing.value) act(setMark(h.value.present, { kind: 'area', i }, { rect, labelAt: undefined }, ctx.value), '改区域框大小') }
function onMarkNudge(dx, dy) { const m = markInfo.value; if (!editing.value || !m) return
  const V = applied.value.view2d
  markStep(markKey(m), `移动${markName(m)}`, (o, k) => { k.d = [k.d[0] + dx, k.d[1] + dy]; return k.d[0] || k.d[1] ? moveMark(o, m, k.d, ctx.value, k) : o },
    () => ({ d: [0, 0], nodes: coords(applied.value), ...(m.kind === 'area' && inside(V, V.areas[m.i].rect, unplaced.value)) })) }
function onMarkDel(m = mark.value) {
  const it = m && marks.value.find((x) => x.kind === m.kind && x.i === m.i)
  if (!editing.value || !it) return
  act(removeMark(h.value.present, it, ctx.value), `删除${markName(it)}`); mark.value = null; say(`已删除${markName(it)}，${kbd('⌘Z')} 可以撤销`)
}
// 串进管道：放下的示意图元（左栏拖来的 / 图上挪过去的）压在一根管道上 → 加 / 挪 + 断管串进去，一步
function insertInto(pipeId, id, base, label, text, done) {
  const dev = { id, template: addedOf(base).find((a) => a.id === id)?.template }
  if (!inlinePorts(dev)) { act(base, label); done?.(); return }
  const nid = newPipeId(pipes.value.map((p) => p.id))
  pipeEdit(() => splitPipe(takeover(base, applied.value, auto.value), applied.value, pipeId, dev, nid), label, text, done)
}
// ⇧P：选中设备后用键盘连管道（§6）
function openKeyPipe() { if (!editing.value || preview.value) return; if (!sel.value) { toast('先选中一台设备，再按 ⇧P 连管道'); return } keyPipe.value = true }
const keyOpts = computed(() => { if (!keyPipe.value || !shown.value) return { from: [], to: [] }
  const N = shown.value.view2d?.nodes || {}, u = new Set(used.value), on = (shown.value.devices || []).filter((d) => N[d.id] && d.view !== '3d' && !unplaced.value.includes(d.id))
  // 一个接入点一项（同画布上的圈：储气罐 in1–in8 合成「进口」，接到第一个空着的口）
  const free = (d) => anchorsOf(d, [0, 0], box2D(d, autoLook(shown.value))).map((a) => ({ ...a, free: a.ports.filter((p) => !u.has(`${d.id}:${p}`)) }))
    .filter((a) => a.free.length).map((a) => ({ id: d.id, port: a.free[0], label: `${d.name} · ${a.label}` }))
  const me = on.find((d) => d.id === sel.value)
  return { from: me ? free(me) : [], to: on.filter((d) => d.id !== sel.value).flatMap(free) } })
async function onKeyConnect(from, to) { keyPipe.value = false; onConnect({ from, to }); await nextTick(); if (sel.value) canvas.value?.focusNode(sel.value) }
function onTitle(t) { act(setTitle(h.value.present, t, ctx.value), '改标题') }
function onReset(id) { const w = isHand.value ? '原来的' : '自动'; act(resetNode(h.value.present, id, ctx.value), `回到${w}位置 ${nameOf(id)}`); say(`${nameOf(id)} 回到了${w}位置`) }
// 已隐藏设备在右栏清单里显示隐藏前图上的名字（改过名的话，名字在 stash 里）
const hiddenNames = computed(() => Object.fromEntries(hidden.value.map((id) => [id, stash.get(id)?.patch]).filter(([, p]) => p)))
const canvas = ref(null), panel = ref(null)
// 右栏：窗口窄（< 1100，含电脑上放大到 200%）默认收起、展开时盖在画布上（不挤出横向滚动条）；] 或顶栏按钮切换
const narrow = useMediaQuery('(max-width: 1099.98px)'), panelOpen = ref(true)
watch(narrow, (n) => { panelOpen.value = !n }, { immediate: true })
// 右栏里改完名称 / 位号 / 坐标（回车或 Esc）：焦点回到图上这台，接着能用方向键
const backToNode = () => { if (sel.value) canvas.value?.focusNode(sel.value) }
// ] 或顶栏按钮收起右栏时焦点在右栏里：落到切换按钮上，不掉回页面开头
async function togglePanel() {
  const inPanel = !!document.querySelector('[data-testid=twin-panel]')?.contains(document.activeElement)
  panelOpen.value = !panelOpen.value
  if (!panelOpen.value && inPanel) { await nextTick(); document.querySelector('[data-testid=twin-panel-toggle]')?.focus() }
}
async function renameKey(id) { sel.value = id; panelOpen.value = true; rvOpen.value = false; await nextTick(); panel.value?.focusName() }
function pick(id, center) { sel.value = id; group.value = []; if (center) canvas.value?.focusOn(id) }
// 底栏问题：打开时那一份的服务端预览的问题，去掉已隐藏设备的；「新设备没摆到图上」按本地未摆放即时算。保存后和草稿预览对账在 E3b
// 打开以后已经解决了的：接口接上了 / 换了模板没这个接口了，断头管道清掉了，压力带改对了
function solved(i) {
  const p = openPort(i), d = (p || i.code === 'bad_band') && applied.value?.devices.find((x) => x.id === i.ref)
  if (p) return !!d && (used.value.includes(`${d.id}:${p}`) || !templatePorts(d).includes(p))
  if (i.code === 'bad_band') return !!d && (d.type !== 'tank' || !d.band || (bandFull(d.band) && !!parseBand(d.band).band))
  return fixKey(i) === 'broken' && !unsure.value && !broken.value.length
}
const issueRows = computed(() => {
  const on = shown.value?.devices || [], devs = [...on, ...(auto.value?.devices || []).filter((d) => !on.some((x) => x.id === d.id))]   // 图上的名字（含改名）优先，隐藏的退回台账名
  const ub = unboundRows(applied.value, tpls.value)   // 必绑没绑：模板读到了就按本地的绑定即时算
  const srv = [...issues.value.filter((i) => i.code !== 'new_device' && !(ub && i.code === 'unbound_point') && !solved(i)), ...(ub || [])].map((i) => issueRow(i, devs)).filter((r) => !hidden.value.includes(r.dev))
  const un = unplaced.value.map((id) => issueRow({ level: 'warn', code: 'new_device', msg: '新设备没摆到图上：从「未摆放」框拖到图上', device: id }, devs))
  return [...srv.filter((r) => r.level === 'error'), ...un, ...srv.filter((r) => r.level === 'warn'), ...srv.filter((r) => !['error', 'warn'].includes(r.level))]
})
// ---------- F4b：绑点位 ----------
const selDev = computed(() => sel.value && applied.value?.devices.find((d) => d.id === sel.value))
const binds = computed(() => (selDev.value ? bindRows(selDev.value, tpls.value, auto.value, h.value.present, points.value) : null))
const plive = computed(() => (applied.value && !fullLay.value ? previewLive(live.value, applied.value, seenLay.value, points.value) : { live: live.value, ids: [] }))
function onBind(id, key, to) {
  if (!editing.value) return
  const r = bindRows(devOf(id) || {}, tpls.value, auto.value, h.value.present, points.value)?.find((x) => x.key === key), p = points.value?.find((x) => x.ref === to)
  if (!r) return
  const rk = `bind:${id}.${key}`, guess = h.value.present.review?.[rk]
  if (guess && to == null) { rvDrop(rk); rvReturn(); return }   // 解除的是系统猜的那个：等同「先不绑」
  act(setBinding(h.value.present, auto.value, id, key, to, r.extra && p ? { label: p.name || p.key, unit: p.unit } : undefined), `${to === null ? '解除绑定' : '绑点位'} ${nameOf(id)}`)
  rvReturn()
  say(to === null ? `已解除 ${r.label} 的绑定` : to === undefined ? `${r.label} 已恢复自动绑定` : `${r.label} 已绑到 ${p ? `${p.device_name} ${p.name || p.key}` : to}`)
}
// 「去绑定」：选中那台、展开右栏、打开那一行的下拉。正在预览就先回到编辑
async function goBind(id, key) {
  if (preview.value) { setMode('edit'); await nextTick() }
  if (tool.value !== 'select') setTool('select')
  pick(id, true); panelOpen.value = true; rvOpen.value = false; await nextTick(); panel.value?.openBind(key)
}
// ---------- F4c：换模板、压力带、「去解决」 ----------
function onTemplate(id, name) {
  if (!editing.value) return
  const ov = h.value.present, next = setTemplate(ov, id, name, { auto: auto.value, layout: applied.value }, types.value)
  if (sameOverlay(next, ov)) return
  const was = nameOf(id), label = types.value[name]?.label || name, x = templateLoss(ov, next, applied.value, applyOverlay(auto.value, next, types.value), id, types.value)
  const go = () => { if (!sameOverlay(h.value.present, ov)) return; act(next, `换模板 ${was}`); say(`${was} 已换成${label}`) }
  const lost = [x.pipes && `去掉 ${x.pipes} 根管道${x.hid ? `（${x.hid} 根连着已隐藏的设备）` : ''}`, x.routes && `${x.routes} 根管道的手工走线回到自动`, x.binds.length && `解除 ${x.binds.length} 条绑定（${x.binds.join('、')}）`, x.band && '去掉压力带'].filter(Boolean)
  if (!lost.length) return go()
  ask.value = { title: `换成「${label}」？`, text: `新的图元接口、测点和原来的不一样，会${lost.join('、')}。可以撤销（${kbd('⌘Z')}）。`, acts: [{ label: '换', run: go }] }
}
function onBand(id, band) { if (editing.value && id) { act(setBand(h.value.present, id, band, auto.value), `压力带 ${nameOf(id)}`); say(band ? `${nameOf(id)} 的压力带已改` : `${nameOf(id)} 不画压力带了`) } }
async function goFix(id, kind) {
  if (preview.value) { setMode('edit'); await nextTick() }
  panelOpen.value = true; rvOpen.value = false
  if (kind === 'broken') { setTool('select'); pickMark(null, true); await nextTick(); return panel.value?.openMap() }
  if (!id) return
  setTool('select'); pick(id, true); await nextTick()
  if (kind === 'band') return panel.value?.openBand()
  setTool('pipe'); toast(`从「${nameOf(id)}」空着的接口拖到另一台设备，就接上了`, { id: 'twin-fix-pipe' })
}
const selPos = computed(() => (sel.value && shown.value?.view2d?.nodes?.[sel.value]?.slice(0, 2)) || null)

// 保存状态（§3.4 表）
const state = computed(() => (saver.status === 'conflict' ? 'conflict' : saver.busy ? 'saving' : saver.status === 'error' ? 'error' : dirty.value ? 'dirty' : hasDraft.value && saver.at ? 'saved' : 'clean'))
const SAVE_ERR = { 413: '草稿太大，保存不了', 422: '保存失败：内容格式不对（程序问题），本地改动还在' }
// quiet：自动保存，没存上只在顶栏显示（会自动重试），不弹提示。没存上（断网、5xx）不管是手动还是自动，都排自动重试
async function save(quiet) {
  if (!editing.value) return
  autos.stop(); if (quiet !== true) autos.reset()
  const r = await saver.save()
  if (!alive) return r   // 已经离开编辑器（比如选了「不保存，离开」）：在途那次回来什么都不做，不重试、不写本地副本
  if (r === 'ok') { autos.reset(); saved(); if (quiet !== true) say('已保存') }   // 自动保存不念：顶栏的保存状态本来就会念
  else if (r === 'conflict') await conflict()
  else if (r === 'error') {
    if (retryable(saver.error)) autos.failed(retryAfterMs(saver.error))
    if (quiet !== true) toast.error(SAVE_ERR[saver.error?.status] || `没保存上：${errText(saver.error)}`)
  }
  return r
}
// 冲突没处理完：自动保存什么都不做（保存在途时改的东西会挂上 30 秒计时，那次保存回 409 后计时也不该再发）。
// 离开确认框开着时也不存：30 秒到点、切走标签页（vis → now）、在途那次失败排上的重试都走这里，一处关住；取消后由下面的 watch 重新计时
const autos = makeAutosave(() => (!alive || leaving() ? 'same' : saver.status === 'conflict' ? 'conflict' : save(true)))
const leaving = () => !!ask.value?.leave
let alive = true
function saved() { hasDraft.value = true; savedAt.value = h.value.past.length; if (!saver.dirty()) since.value = null; keepLocal(); reconcile(sentSeq) }
// 存完取一次草稿预览，用服务端的问题清单替换底栏的；这期间又改了、载入了对方的（序号都会变），这份就丢掉。
// 只看序号就够：普通保存成功前都改过（序号相同的内容存第二次会是 same，不发请求、不取预览）；唯一不改也会再存的是「用我的覆盖」
// （带了新的 draft_rev），它成功时 cfOverwrite 让序号加 1，之前那份还在途的预览就对不上了。所以不会有两份同序号的预览在途
async function reconcile(at) {
  const r = await api.twinPreview(sid, { source: 'draft' }).catch(() => null)
  if (r && alive && seq.value === at) issues.value = r.issues || []
}
// 等存完再走：正好有一次在途（save 返回 queued）就等它连同排在后面的那次回来；冲突 / 出错由在途那次的 save() 弹窗、提示
async function saveAll() { if ((await save()) === 'queued') await saver.settled() }
// 冲突：再读一次状态，分清对方是存了草稿、发布了还是丢弃了（草稿接口上后两种长得一样，§3.4）。
// 比的是打开时（或上次覆盖存上时）的发布版本号 baseSeq，不是顶栏的 st：窗口回前台时 st 会被刷新成最新的，拿它比会把「对方发布了」错判成「丢弃了」
const cf = ref(null), cfOpen = ref(false)
const baseSeq = ref(null)
async function conflict() {
  autos.stop(); say('别人刚改过这张图')
  const c = saver.conflict, s = await api.twin(sid).catch(() => null)
  if (!alive) return
  const kind = !s || s.draft ? 'draft' : (s.published?.seq ?? null) !== baseSeq.value ? 'published' : 'discarded'
  cf.value = { ...c, kind, seq: s?.published?.seq, theirs: s?.draft }; cfOpen.value = true
}
const mine = computed(() => {
  const ls = h.value.past.slice(Math.min(savedAt.value, h.value.past.length)).map((p) => p.label)
  const moved = new Set(ls.filter((l) => /^(移动|摆上图) /.test(l)).map((l) => l.replace(/^\S+ /, '')))
  return { count: Math.max(ls.length, dirty.value ? 1 : 0), since: since.value, summary: [moved.size && `挪了 ${moved.size} 台设备`, ls.includes('重新自动排布') && '重新自动排布'].filter(Boolean).join('，') }
})
async function cfLoad() { cfOpen.value = false; cf.value = null; local.clear(sid, user()); await load(); toast.success('已载入最新的内容，撤销记录清空了') }
async function cfOverwrite() {
  const r = await saver.overwrite()
  if (!alive) return
  if (r === 'ok') {
    const fresh = sentSeq === seq.value; seq.value++; if (fresh) sentSeq = seq.value   // 见 reconcile 上面的说明；发出后又改了的（fresh 为假），这次的预览照旧丢掉
    cfOpen.value = false; cf.value = null; saved(); toast.success('已用你的改动保存'); st.value = await api.twin(sid).catch(() => st.value); baseSeq.value = st.value?.published?.seq ?? null }
  else if (r === 'conflict') await conflict()
  else if (r === 'error') toast.error(`没保存上：${errText(saver.error)}`)
}

// 确认框：重新自动排布、离开时有没保存的改动
const ask = ref(null), busy = ref(false)
const askRelayout = () => { const run = () => act(relayout(h.value.present, ctx.value, hasMarks(h.value.present, ctx.value)), relayoutName.value, isHand.value)   // 手画图：坐标和走线一起换回去，线不用再跟一次
  if (isHand.value) { ask.value = { title: '清掉全部手工位置？', text: `所有设备和管道走线回到手画图原来的样子。名称、绑定、隐藏不受影响。可以撤销（${kbd('⌘Z')}）。`, acts: [{ label: '回到原来的位置', run }] }; return }
  ask.value = { title: '清掉全部手工位置？', text: `所有设备回到自动排布的位置，管道走线一起重排。名称、绑定、隐藏不受影响。${hasMarks(h.value.present, ctx.value) ? '文字和区域框留在原处，可能要重新对一下。' : ''}可以撤销（${kbd('⌘Z')}）。`,
  acts: [{ label: '重新排布', run }] } }
// ---------- 按空压站模板生成（starter-air.js、StarterAirDialog.vue） ----------
const airOpen = ref(false), air = computed(() => (editing.value ? airState(applied.value, h.value.present) : { show: false }))
const airBuild = (params, guessed) => buildAir({ layout: auto.value, auto: auto.value }, params, { guessed, types: types.value, points: points.value || [], newId: airIds((auto.value?.devices || []).map((d) => d.id)) })
// 会丢掉的手工改动：和「用上次的答案刚生成出来」的样子比；没生成过就和空改动层比
const airGone = computed(() => { if (!airOpen.value) return []; const s = h.value.present.starter
  return airLost(h.value.present, s?.template === 'air' ? airBuild(s.params, guessedMeters(s.params)).overlay : null) })
// AI 建议（开关 TWIN_AI_SUGGEST）：建任务、每秒取一次，最多等 60 秒；没开、失败、超时都当没有
const aiOn = ref(false)
async function askAi() {
  let r = await api.twinSuggest(sid), miss = 0
  for (let i = 0; i < 60 && alive && ['queued', 'running'].includes(r.status); i++) { await new Promise((ok) => setTimeout(ok, 1000)); try { r = await api.twinSuggestGet(sid, r.id); miss = 0 } catch (e) { if (++miss > 2) throw e } }   // 偶尔一次没取到接着等
  return r.status === 'done' ? r.result : null
}
function onAir(params, { guess, ai } = {}) {
  airOpen.value = false
  if (!air.value.ok) return
  const g = guess || airGuess(auto.value), guessed = guessedMeters(params)
  const r = airBuild(params, guessed), rv = airReview(applyOverlay(auto.value, r.overlay, types.value), params, r, g, points.value || [], ai)
  if (Object.keys(rv).length) r.overlay.review = rv
  const more = [r.skipped, ...r.notes].filter(Boolean)
  sel.value = null; group.value = []; selPipe.value = null
  act(r.overlay, '按空压站模板生成', true)
  toast([`已生成：连了 ${r.piped} 根管道，补了 ${r.added} 个图元。${kbd('⌘Z')} 可以撤销`, ...more].join('\n'), { id: 'twin-starter', duration: more.length ? 8000 : 5000, style: { whiteSpace: 'pre-line' } })
  say(['已按空压站模板生成', ...more].join('。'))
  rvOpen.value = true; if (r.overlay.review) libOpen.value = false   // 先核对：左栏收起来，图大一点看得清读数
  nextTick(() => reviewEl.value?.focus()); setTimeout(() => { if (alive) canvas.value?.fit?.() }, 80)   // 等左栏收完、画布量到新的宽度再适应窗口
}
// ---------- 待核对（review.js、ReviewList.vue，规划 G3） ----------
const reviewEl = ref(null), rvAt = ref(null), review = computed(() => (editing.value ? reviewList(h.value.present, applied.value) : []))
const rvLabels = computed(() => Object.fromEntries(review.value.filter((r) => r.kind === 'bind').map((r) => [r.k, types.value[r.dev.template]?.points?.find((p) => p.key === r.key)?.label || { p: '压力', flow: '流量', dew_c: '露点', p_kw: '功率' }[r.key] || r.key])))
const rvCur = computed(() => (review.value.some((r) => r.k === rvAt.value) ? rvAt.value : review.value[0]?.k))
function rvPick(k) { rvAt.value = k; const r = review.value.find((x) => x.k === k); if (!r) return; if (r.kind === 'pipe') pickPipe(r.id); else pick(r.id, true); nextTick(() => reviewEl.value?.focus()) }
function rvStep(k, next, label, word) {   // 过完一条，停在下一条
  const l = review.value, i = l.findIndex((r) => r.k === k), n = l[i + 1] || l[i - 1]
  act(next, label, true); rvAt.value = n?.k ?? null; say(`${word}，还有 ${review.value.length} 处待核对`)
  nextTick(() => reviewEl.value?.focus())
}
// 核对时右栏整栏给清单（一眼看得到五六条）；点到不用核对的设备、「换一个点 / 去改」时收成一条，让出属性栏，改完再展开
const rvOpen = ref(true); let rvBack = false
watch(sel, (id) => { if (!id || !review.value.length) return; const r = review.value.find((x) => x.id === id); if (!r) rvOpen.value = false; else if (rvOpen.value && !review.value.some((x) => x.k === rvAt.value && x.id === id)) rvAt.value = r.k })
const rvOk = (k) => rvStep(k, confirmReview(h.value.present, k), '核对：对', '已确认'), rvDrop = (k) => rvStep(k, dropReview(h.value.present, k, auto.value), '核对：先不绑', '先不绑')
// 选了管道、多选、文字标注：属性都在下面那栏，清单让开；选中的就是要核对的那根管时停在那一条
watch(selPipe, (id) => { if (!id || !review.value.length) return; const r = review.value.find((x) => x.kind === 'pipe' && x.id === id); if (r) rvAt.value = r.k; else rvOpen.value = false })
watch([() => group.value.length > 1, () => !!mark.value], ([g, m]) => { if (g || m) rvOpen.value = false })
function rvToggle() { rvOpen.value = !rvOpen.value; rvBack = false }
function rvReturn() { if (!rvBack) return; rvBack = false; rvOpen.value = true; nextTick(() => reviewEl.value?.focus()) }   // 从「换一个点」过来的，绑完回到清单
function rvChange(r) { rvAt.value = r.k; rvOpen.value = false; rvBack = r.kind === 'bind'; if (r.kind === 'bind') goBind(r.id, r.key); else if (r.kind === 'pipe') pickPipe(r.id); else pick(r.id, true) }
// ---------- 按冷站模板生成 ----------
const startOpen = ref(false), start = computed(() => (editing.value ? starterState(applied.value, h.value.present) : { show: false }))
function onStarter(roles) {
  startOpen.value = false
  if (!start.value.ok) return
  const taken = takenIds(), newId = () => { const id = newElementId(taken); taken.add(id); return id }
  const r = buildStarter(h.value.present, ctx.value, { roles, points: points.value, newId })
  sel.value = null; group.value = []
  act(r.overlay, '按冷站模板生成', true)   // 坐标和走线是一起算好的，不能再按「生成前 → 生成后」的位移挪一遍走线
  const more = [...r.skipped.map((s) => `${s.loop} ${s.n} 根没连，超过 4 台请手工连`), ...r.notes]
  toast([`已生成：补了 ${r.added} 个图元，连了 ${r.piped} 根管道。${kbd('⌘Z')} 可以撤销`, ...more].join('\n'), { id: 'twin-starter', duration: more.length ? 8000 : 5000, style: { whiteSpace: 'pre-line' } })
  say(['已按冷站模板生成', ...more].join('。'))
  nextTick(() => canvas.value?.fit?.())
}
let bypass = false
onBeforeRouteLeave((to) => {
  if (bypass || !dirty.value) return true
  autos.stop()   // 框开着时不自动存：选「不保存，离开」就真的不存；取消了再从头计 30 秒（下面的 watch）
  ask.value = { leave: true, title: '有改动没保存', text: `你这 ${mine.value.count} 处改动还没存进草稿，离开就丢了。`, acts: [
    { label: '不保存，离开', variant: 'outline', run: () => { local.clear(sid, user()); go(to.fullPath) } },
    { label: '保存并离开', run: async () => { await saveAll(); if (!dirty.value && saver.status === 'saved') go(to.fullPath) } }] }
  return false
})
// 跳转被别的守卫拦下（返回 NavigationFailure）时复位，之后离开照样先问
const go = async (to) => { bypass = true; if (await router.push(to).catch(() => true)) bypass = false }
watch(ask, (n, o) => { if (o?.leave && !n && alive && dirty.value && saver.status !== 'conflict' && !autos.pending()) autos.touch() })
async function run(a) { busy.value = true; try { await a.run() } finally { busy.value = false; ask.value = null } }
// 发布…（⌘↵）：先把没存的存掉，再读一次状态（draft_rev、改动摘要、线上第几版），在编辑器里开页签同一个发布弹窗；发布成功回页签
const pubOpen = ref(false), nextSeq = ref(1)
async function publish() {
  if (!editing.value || pubOpen.value) return
  await saveAll()
  if (saver.status === 'conflict') return
  if (dirty.value) return toast.error('改动还没存上，存上了才能发布')   // 自动保存那次失败是不出声的，这里补一句
  try {
    const [s, v] = await Promise.all([api.twin(sid), api.twinVersions(sid, { page_size: 5 }).catch(() => null)])
    st.value = s
    if (!s.draft) return toast('还没有草稿：先改点东西再发布')
    // 我们存完、读状态之前别人又存了：发布会发出对方的草稿（带的是读回来的 draft_rev，服务端不报冲突）。按冲突处理，不开弹窗
    if (s.draft_rev !== saver.rev) { Object.assign(saver, { status: 'conflict', conflict: { draft_rev: s.draft_rev, by: s.draft.by, at: s.draft.at } }); return conflict() }
    nextSeq.value = Math.max(s.published?.seq || 0, ...(v?.items || []).map((x) => x.seq)) + 1; pubOpen.value = true
  } catch (e) { toast.error(`没打开发布：${errText(e)}`) }
}
function onPublished(v) { local.clear(sid, user()); toast.success(`第 ${v.seq} 版已发布，看板已更新`); go(tab) }
// 回滚、撤回发布不动 draft_rev，编辑器收不到冲突：窗口回到前台时读一次状态，线上换了版本就更新「基于第 N 版」并提示
async function refresh() {
  const s = await api.twin(sid).catch(() => null)
  if (!s || !st.value) return
  if ((s.published?.seq ?? null) !== (st.value.published?.seq ?? null)) { loadSeen(s); toast(s.published ? `线上已经换成第 ${s.published.seq} 版` : '线上的发布已经撤回') }
  st.value = s
}
// 切走标签页：有没存的马上存；回来：读状态
// 没存上（error）时不在这里再发：自动重试在排着，每切一次标签页就打一次服务端没意义
const vis = () => { if (document.hidden) { if (dirty.value && !['conflict', 'error'].includes(saver.status)) autos.now() } else if (phase.value === 'ready') refresh() }

const UNDO = computed(() => (canUndo(h.value) ? `撤销：${undoLabel(h.value)}（${kbd('⌘Z')}）` : '没有可撤销的'))
const REDO = computed(() => (canRedo(h.value) ? `重做：${redoLabel(h.value)}（${kbd('⇧⌘Z')}）` : '没有可重做的'))
const TIP_KEY = 'newco.twinEditor.tipSeen'
const ls = (f) => { try { return f(globalThis.localStorage) } catch { return null } }   // 存不了（隐私模式）就每次都提示
const tip = ref(!ls((s) => s.getItem(TIP_KEY)))
function tipSeen() { if (tip.value) { tip.value = false; ls((s) => s.setItem(TIP_KEY, '1')) } }
// 画布顶上的提示条：悬停对齐按钮时写预告（「点『左对齐』后 2# 会左移 18」），多选时写怎么挪
const canvasHint = computed(() => (hoverAlign.value && alignTips.value[hoverAlign.value]) || (group.value.length > 1 && editing.value && !preview.value
  ? kbd(`已选 ${group.value.length} 个 · 整体拖动或用方向键挪 · 对齐按钮在顶栏和右栏`) : hint.value))
const hint = computed(() => (editing.value && !preview.value && tip.value && tool.value === 'select' ? kbd('拖设备调位置，管道自动跟着走 · ⌘ + 滚轮缩放 · 空格 + 拖动平移 · ? 快捷键') : ''))

// F6：顶栏 → 画布 → 右栏 → 底栏之间跳（§6），焦点落到那一块的第一个能聚焦的东西（画布落到选中的那台或第一台）
const keysOpen = ref(false)
function hop(d) {
  const zones = ['header', '[data-testid=twin-library]', '[data-testid=twin-canvas]', '[data-testid=twin-panel]', '[data-testid=twin-issue-bar]'].map((q) => document.querySelector(`[data-testid=twin-editor] ${q}`)).filter(Boolean)
  const i = zones.findIndex((z) => z.contains(document.activeElement)), z = zones[(i + d + zones.length) % zones.length]
  const first = (sel.value && z.querySelector(`.tw-node[data-id="${CSS.escape(sel.value)}"]`)) || z.querySelector('button:not([disabled]), input, a[href], [tabindex="0"]')
  ;(first || z).focus()   // 底栏没问题时一个按钮都没有：落到底栏本身（tabindex=-1），不然 F6 走不过去
}
function key(e) {
  if (e.isComposing || (typing(e) && e.key !== 'F6')) return   // 打字、输入法选词时快捷键都不管；F6 是跳区键，输入框里也放行
  const mod = e.metaKey || e.ctrlKey, k = e.key.toLowerCase()
  if (ask.value || cfOpen.value || pubOpen.value || keysOpen.value || keyPipe.value) { if (mod && 'szy'.includes(k)) e.preventDefault(); return }   // 有对话框：不做，但也不让浏览器弹「另存为」
  if (e.repeat && (k === 'delete' || k === 'backspace')) { e.preventDefault(); return }   // 按住不放只删一次：删了拐点，连发的下一下不能接着删管道
  if (mod && k === 's') { e.preventDefault(); save() }
  else if (mod && k === 'enter') { e.preventDefault(); publish() }
  else if (mod && k === 'z' && editing.value && !preview.value) { e.preventDefault(); e.shiftKey ? doRedo() : doUndo() }
  else if (mod && k === 'y' && editing.value && !preview.value) { e.preventDefault(); doRedo() }
  else if (mod && k === 'a' && editing.value && !preview.value) { e.preventDefault(); selectAll() }
  else if (mod && k === 'd' && editing.value && !preview.value) { e.preventDefault(); if (sel.value) onDuplicate(sel.value) }
  else if (!mod && !e.altKey && editing.value && !preview.value && k === 'p') { e.preventDefault(); e.shiftKey ? openKeyPipe() : setTool('pipe') }   // F2：P 管道工具，⇧P 用键盘连
  else if (!mod && !e.altKey && !e.shiftKey && editing.value && !preview.value && k === 'v') { e.preventDefault(); setTool('select') }
  else if (!mod && !e.altKey && e.shiftKey && editing.value && !preview.value && k === 'r') { e.preventDefault(); if (!e.repeat) onRotate(group.value.length > 1 ? group.value : sel.value ? [sel.value] : []) }   // F6
  else if (!mod && !e.altKey && !e.shiftKey && editing.value && !preview.value && (k === 't' || k === 'r')) { e.preventDefault(); setTool(k === 't' ? 'note' : 'area') }   // F3b
  else if (!mod && editing.value && !preview.value && markInfo.value && (k === 'delete' || k === 'backspace')) { e.preventDefault(); onMarkDel() }
  else if (!mod && !e.altKey && editing.value && !preview.value && k === 'x' && pipeInfo.value) { e.preventDefault(); onSwap() }
  else if (!mod && editing.value && !preview.value && pipeInfo.value && (k === 'delete' || k === 'backspace')) { e.preventDefault(); onDeletePipe() }
  else if (e.key === 'Escape') {
    if (placing.value) { placing.value = null; return }
    if (selPipe.value) { selPipe.value = null; return }
    if (tool.value !== 'select') { setTool('select'); return }
    if (mark.value) { mark.value = null; return }
    if (narrow.value && panelOpen.value) return togglePanel()
    if (narrowL.value && libOpen.value && document.querySelector('[data-testid=twin-library]')?.contains(document.activeElement)) return toggleLib()
    sel.value = null; group.value = []
    // 焦点还在那台设备上的话交给画布本身：不然焦点再进这台（切窗口回来等）会把它重新选中
    if (document.activeElement?.closest?.('[data-testid=twin-canvas] .tw-node')) document.querySelector('[data-testid=twin-canvas]')?.focus({ preventScroll: true })
  }   // 窄窗口：右栏盖在画布上，Esc 先关它
  else if (e.key === '?' && phase.value === 'ready') { e.preventDefault(); keysOpen.value = true }
  else if (e.key === ']' && editing.value && !preview.value) { e.preventDefault(); togglePanel() }
  else if (e.key === '[' && editing.value && !preview.value) { e.preventDefault(); toggleLib() }
  else if (e.key === '/' && !mod && editing.value && !preview.value) { e.preventDefault(); findInLib() }
  else if (!mod && editing.value && !preview.value && group.value.length > 1 && (k === 'h' || k === 'delete' || k === 'backspace')) { e.preventDefault(); onRemoveMany() }
  else if (!mod && editing.value && !preview.value && sel.value && isEl(sel.value) && (k === 'h' || k === 'delete' || k === 'backspace')) {
    e.preventDefault()
    if (k === 'h') toast('示意图元不用隐藏：不要了就按 Del 删除')
    else { onDelete(sel.value, true); toast(`已删除，${kbd('⌘Z')} 可以撤销`) }
  }
  else if (e.key === 'F6') { e.preventDefault(); hop(e.shiftKey ? -1 : 1) }
  else if (!mod && editing.value && !preview.value && sel.value && (k === 'h' || k === 'delete' || k === 'backspace')) {
    e.preventDefault(); onHide(sel.value)
    if (k !== 'h') toast('已隐藏，可在右栏恢复')
  }
}
const unload = (e) => { if (dirty.value) { e.preventDefault(); e.returnValue = '' } }   // returnValue：Safari 和较老的浏览器只认它
let timer = 0
async function poll() { if (seenBad && st.value) loadSeen(st.value); if (plive.value.ids.length) freshLib(14000); try { live.value = await api.twinLive(sid) } catch (e) { if ([402, 403, 404].includes(e?.status)) clearInterval(timer) } }
onMounted(() => { load(); poll(); timer = setInterval(poll, 5000); addEventListener('keydown', key); addEventListener('beforeunload', unload); document.addEventListener('visibilitychange', vis) })
onBeforeUnmount(() => { alive = false; clearTimeout(sayT); saver.again = false; clearInterval(timer); autos.stop(); document.removeEventListener('visibilitychange', vis); removeEventListener('keydown', key); removeEventListener('beforeunload', unload) })
const G = 'inline-flex h-8 flex-none items-center whitespace-nowrap gap-1.5 rounded-md px-2.5 text-[13px] font-medium text-foreground hover:bg-muted disabled:pointer-events-none disabled:opacity-40'
</script>

<template>
  <div class="ui-scope twin-host flex h-svh flex-col bg-background text-foreground" data-testid="twin-editor">
    <!-- 顶栏 52：返回 | 站名 草稿 基于第 N 版 | 撤销 重做 · 重新自动排布（居中）· 保存状态 预览 保存 发布… -->
    <header class="flex h-[52px] flex-none items-center gap-2 border-b bg-card px-3">
      <button type="button" :class="G" aria-label="返回项目" data-testid="twin-editor-back" @click="router.push(tab)"><ArrowLeft class="size-4" /><span class="max-md:hidden">返回项目</span></button>
      <span class="mx-0.5 h-5 w-px bg-border" />
      <template v-if="phase === 'loading'"><Skeleton class="h-5 w-56" /></template>
      <template v-else>
        <b class="min-w-0 truncate text-[14.5px] font-semibold" :title="title" data-testid="twin-editor-title">{{ title }}</b>
        <span v-if="hasDraft" class="flex-none rounded-md bg-warning/15 px-2 py-0.5 text-xs font-medium text-warning-ink">草稿</span>
        <span v-if="st" class="flex-none whitespace-nowrap text-[12.5px] text-muted-foreground max-lg:hidden" :title="baseHint" data-testid="twin-base">{{ baseLine }}</span>
      </template>
      <template v-if="editing">
        <span class="mx-0.5 h-5 w-px bg-border" />
        <button type="button" :class="G" class="w-8 justify-center px-0" :disabled="preview || !canUndo(h)" :title="UNDO" :aria-label="UNDO" data-testid="twin-undo" @click="doUndo"><Undo2 class="size-4" /></button>
        <button type="button" :class="G" class="w-8 justify-center px-0" :disabled="preview || !canRedo(h)" :title="REDO" :aria-label="REDO" data-testid="twin-redo" @click="doRedo"><Redo2 class="size-4" /></button>
        <span class="mx-0.5 h-5 w-px bg-border" />
        <button type="button" :class="G" :disabled="preview || !Object.keys(pinnedOf(h.present)).length" title="清掉全部手工位置" :aria-label="`${relayoutName}：清掉全部手工位置`" data-testid="twin-relayout" @click="askRelayout"><WandSparkles class="size-4" /><span class="max-2xl:hidden">{{ relayoutName }}</span></button>
        <span v-if="air.show" :title="air.why || '答几个问题，出一张从空压机到车间的整图'"><button type="button" :class="G" :disabled="preview || !air.ok" aria-label="按空压站模板生成" :aria-describedby="air.why ? 'twin-air-why' : undefined" data-testid="twin-air-btn" @click="airOpen = true"><Workflow class="size-4" /><span class="max-xl:hidden">{{ air.again ? '重新生成' : '按空压站模板生成' }}</span></button><span v-if="air.why" id="twin-air-why" class="sr-only">{{ air.why }}</span></span>
        <span v-if="start.show" :title="start.why || '补上分集水器、末端和母管，连好冷冻水、冷却水管道'"><button type="button" :class="G" :disabled="preview || !start.ok" aria-label="按冷站模板生成" :aria-describedby="start.why ? 'twin-starter-why' : undefined" data-testid="twin-starter-btn" @click="startOpen = true"><Workflow class="size-4" /><span class="max-xl:hidden">按冷站模板生成</span></button><span v-if="start.why" id="twin-starter-why" class="sr-only">{{ start.why }}</span></span>
        <span class="mx-0.5 h-5 w-px bg-border" />
        <div class="inline-flex h-8 flex-none items-center gap-0.5 rounded-lg bg-muted p-0.75" role="group" aria-label="工具" data-testid="twin-tools">
          <button v-for="t in [{ k: 'select', label: '选择', key: 'V', icon: MousePointer2 }, { k: 'pipe', label: '管道', key: 'P', icon: Spline }, { k: 'note', label: '文字', key: 'T', icon: Type }, { k: 'area', label: '区域', key: 'R', icon: SquareDashed }]" :key="t.k" type="button" :disabled="preview"
            :class="['inline-flex h-full items-center gap-1.5 whitespace-nowrap rounded-md px-2 text-[13px] font-medium disabled:opacity-40 [&_svg]:size-3.5', tool === t.k && !preview ? 'bg-primary text-primary-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground']"
            :aria-pressed="tool === t.k && !preview" :aria-keyshortcuts="t.key" :title="`${t.label}（${t.key}）`" :data-testid="`twin-tool-${t.k}`" @click="setTool(t.k)">
            <component :is="t.icon" /><span class="max-2xl:sr-only">{{ t.label }}</span><kbd class="rounded border border-current/40 px-1 font-mono text-[10.5px] opacity-80 max-2xl:hidden">{{ t.key }}</kbd></button>
        </div>
        <span class="mx-0.5 h-5 w-px bg-border max-2xl:hidden" />
        <AlignBar class="max-2xl:hidden" :n="preview ? 0 : group.length" :tips="alignTips" @run="onAlign" @hover="(k) => (hoverAlign = k)" />
      </template>
      <div class="ml-auto flex flex-none items-center gap-2">
        <span v-if="editing" class="inline-flex items-center gap-1.5 whitespace-nowrap text-[12.5px] text-muted-foreground" role="status" data-testid="twin-save-state" :data-state="state">
          <template v-if="state === 'saved'"><CloudCheck class="size-4 text-success" /><span class="max-md:sr-only">已保存 {{ shortTime(saver.at).slice(6) }}</span></template>
          <template v-else-if="state === 'dirty'"><span class="size-1.5 rounded-full bg-muted-foreground" /><span class="max-md:sr-only">有改动没保存</span></template>
          <template v-else-if="state === 'saving'"><LoaderCircle class="size-4 animate-spin" /><span class="max-md:sr-only">保存中…</span></template>
          <template v-else-if="state === 'error'"><CircleAlert class="size-4 text-destructive" /><span class="text-destructive-ink">没保存上</span><button type="button" class="font-medium text-primary hover:underline" @click="save">重试</button></template>
          <template v-else-if="state === 'conflict'"><TriangleAlert class="size-4 text-warning" /><button type="button" class="font-medium text-warning-ink hover:underline" @click="cfOpen = true">别人刚改过这张图</button></template>
        </span>
<div v-if="phase === 'ready'" class="inline-flex h-8 flex-none items-center rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="编辑还是预览" data-testid="twin-mode">
          <button v-for="m in modes" :key="m.k" type="button" :class="['inline-flex h-full items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 text-[13px] font-medium transition-colors [&_svg]:size-3.5',
            active === m.k ? 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]' : 'hover:text-foreground']"
            :aria-pressed="active === m.k" :title="m.tip" :aria-label="m.label" :data-testid="`twin-mode-${m.k}`" @click="setMode(m.k)"><component :is="m.icon" /><span class="max-2xl:hidden">{{ m.label }}</span><span class="2xl:hidden">{{ m.short }}</span></button>
        </div>
        <Button v-if="editing" variant="outline" size="sm" class="h-8 flex-none gap-1.5 whitespace-nowrap" :disabled="saver.busy" aria-label="保存" data-testid="twin-save" @click="save"><Save /><span class="max-md:hidden">保存</span><kbd class="ml-0.5 rounded border px-1 font-mono text-[10.5px] text-muted-foreground max-lg:hidden">{{ kbd('⌘S') }}</kbd></Button>
        <Button v-if="editing" size="sm" class="h-8 flex-none gap-1.5 whitespace-nowrap" title="先存草稿，再发布" :aria-keyshortcuts="kbd('⌘↵')" aria-label="发布…" data-testid="twin-editor-publish" @click="publish"><Upload /><span class="max-md:hidden">发布…</span></Button>
        <button v-if="phase === 'ready'" type="button" :class="G" class="w-8 justify-center px-0 max-md:hidden" title="快捷键（?）" aria-label="快捷键" data-testid="twin-keys" @click="keysOpen = true"><Keyboard class="size-4" /></button>
        <button v-if="editing && !preview" type="button" :class="G" class="w-8 justify-center px-0" :aria-expanded="libOpen" :title="`${libOpen ? '收起' : '展开'}左栏设备库（[）`" :aria-label="`${libOpen ? '收起' : '展开'}左栏设备库`" data-testid="twin-lib-toggle" @click="toggleLib"><component :is="libOpen ? PanelLeftClose : PanelLeftOpen" class="size-4" /></button>
        <button v-if="editing && !preview" type="button" :class="G" class="w-8 justify-center px-0" :aria-expanded="panelOpen" :title="`${panelOpen ? '收起' : '展开'}右栏（]）`" :aria-label="`${panelOpen ? '收起' : '展开'}右栏`" data-testid="twin-panel-toggle" @click="togglePanel"><component :is="panelOpen ? PanelRightClose : PanelRightOpen" class="size-4" /></button>
      </div>
    </header>

    <main class="relative flex min-h-0 flex-1">
      <div v-if="phase === 'loading'" class="flex flex-1 items-center justify-center bg-[var(--tw-bg)]"><LoaderCircle class="size-6 animate-spin text-muted-foreground" /></div>
      <div v-else-if="phase !== 'ready'" class="flex flex-1 items-center justify-center bg-[var(--tw-bg)] p-6">
        <div class="w-full max-w-md rounded-2xl border bg-card shadow-sm">
          <Notice v-if="phase === 'denied'" :icon="Lock" title="没有编辑权限" text="这个项目的孪生图你只能看，不能改。调整孪生图请联系服务商。" :to="tab" />
          <Notice v-else-if="phase === 'file'" :icon="FileLock2" title="这个站的图现在由文件管" :to="tab"
            :text="`客户现在看到的是${SOURCES[st?.source]}。转一下就能在这里接着改，图不会变样。`">
            <Button variant="outline" class="h-11" data-testid="twin-convert" @click="askConvert"><Pencil />转成可编辑的图</Button></Notice>
          <Notice v-else-if="phase === 'empty'" :icon="Box" title="还没有设备，所以没有图" text="先在设备配置里录入设备，再回来摆图。" :to="tab" />
          <Notice v-else :icon="CircleAlert" :title="`没打开：${err}`" text="可能是网络或服务器出了问题。" :to="tab">
            <Button variant="outline" class="h-11" data-testid="twin-editor-retry" @click="load"><RotateCw />重试</Button></Notice>
        </div>
      </div>
      <template v-else>
        <p v-if="fb3d && mode !== '3d'" class="absolute inset-x-0 top-0 z-10 flex items-center justify-center gap-2 bg-warning/15 px-4 py-2 text-[13px] text-warning-ink" role="status" data-testid="twin-3d-fallback">
          <TriangleAlert class="size-4" />{{ fb3d }}<button type="button" class="font-medium text-primary hover:underline" data-testid="twin-3d-retry" @click="setMode('3d')">再试一次</button></p>
        <p v-else-if="fullLay && mode !== '3d'" class="absolute inset-x-0 top-0 z-10 flex items-center justify-center gap-2 bg-warning/15 px-4 py-2 text-[13px] text-warning-ink" data-testid="twin-full-banner">
          <TriangleAlert class="size-4" />这张图是整份导入的文件，要先转一下才能改。
          <button type="button" class="font-medium text-primary hover:underline" data-testid="twin-convert" @click="askConvert">转成可编辑的图</button></p>
        <div v-if="mode === '3d'" class="relative flex min-w-0 flex-1 flex-col bg-[var(--tw-bg)]">
          <p class="flex h-9 flex-none items-center justify-center gap-2 border-b px-4 text-[12.5px]" :class="unpublished && !fullLay ? 'bg-warning/15 font-medium text-warning-ink' : 'bg-card text-muted-foreground'"
             :data-state="unpublished && !fullLay ? 'draft' : 'same'" data-testid="twin-3d-banner">
            <Box class="size-3.5" />{{ banner3d }}
            <Button v-if="fromPub && editing" size="sm" class="ml-3 h-7 gap-1.5" data-testid="twin-3d-continue" @click="publish"><Upload />继续发布</Button></p>
          <TwinView3D class="min-h-0 flex-1" :layout="shown" :live="plive.live" :selected="sel" @select="(id) => (sel = sel === id ? null : id)" @fallback="leave3d" @back="leave3d()" />
        </div>
        <Library v-if="mode !== '3d' && editing && !preview && libOpen" ref="lib" :class="narrowL && 'absolute inset-y-0 left-0 z-20 shadow-xl'" :auto="auto" :layout="shown" :unplaced="unplaced" :hidden="hidden" :names="hiddenNames"
          :tiles="tiles" :selected="sel" :group="group" :placing="placing" :cfg-url="router.resolve(`/projects/${sid}?tab=devcfg`).href"
          @select="(id) => pick(id, true)" @grab="(it, e) => canvas?.startLib(it, e)" @arm="(it) => { placing = it; if (it) tool = 'select' }" @drop-key="onDropKey" @restore="onRestore" :tool="tool" @tool="(t) => setTool(tool === t ? 'select' : t)" />
        <Canvas :hand="isHand" v-if="mode !== '3d'" ref="canvas" :layout="shown" :live="plive.live" :unplaced="unplaced" :selected="sel" :hint="canvasHint" :preview="preview || !!fullLay" @move="onMove" @select="(id) => (sel = id)"
          :group="group" :added="added" :placing="placing" :ghosts="ghosts" @group="setPick" @move-many="(m) => onMoveMany(m)" @nudge-many="(dx, dy) => nudgeIds(group, dx, dy)"
          @rotate="onRotate" @place="onPlace" @unplace="placing = null" @delete="onDelete" @duplicate="onDuplicate"
          @rename="renameKey" @nudge="onNudge" @hide="onHide" @reset="onReset"
          :tool="tool" :used="used" :pipe="pipeInfo ? selPipe : null" :medium="medium" :dangling="dangling" :review="review" :review-at="rvCur" @connect="onConnect" @pick-pipe="pickPipe" @bend="onBend"
          :mark="markInfo" @mark-pick="(m) => pickMark(m)" @mark-add="onMarkAdd" @mark-text="onMarkText" @mark-move="onMarkMove" @mark-rect="onMarkRect" @mark-nudge="onMarkNudge" @mark-cancel="setTool('select')" />
        <div v-if="editing && !preview && panelOpen" class="flex min-h-0 flex-none flex-col bg-card" :class="narrow && 'absolute inset-y-0 right-0 z-20 shadow-xl'">
        <ReviewList v-if="review.length" ref="reviewEl" class="w-[316px] border-l" :class="rvOpen ? 'min-h-0 flex-1' : 'flex-none'" :open="rvOpen" @toggle="rvToggle" :rows="review" :points="points" :at="rvCur" :labels="rvLabels" @pick="rvPick" @ok="rvOk" @drop="rvDrop" @change="rvChange" />
        <Panel v-show="!rvOpen || !review.length" ref="panel" :made="!!h.present.starter" class="min-h-0 flex-1!" :layout="shown" :auto="auto" :selected="sel" :unplaced="unplaced" :hidden="hidden" :names="hiddenNames" :title="shown.title ?? ''" :live="plive.live" :templates="tpls" :binds="binds" :points="points" @template="onTemplate" @band="onBand" @bind="onBind" @bind-open="freshLib(5000)"
          :cfg-url="router.resolve(`/projects/${sid}?tab=devcfg`).href" @select="pick" @title="onTitle" @rename="onRename" @draft="(d) => (draft = d)" @move="onMove"
          @hide="onHide" @restore="onRestore" @reset="onReset" @back="backToNode"
          :group="group" :added="added" :tips="alignTips" :boxes="gBoxes" @rotate="onRotate" @align="onAlign" @align-hover="(k) => (hoverAlign = k)" @delete="onDelete" @duplicate="onDuplicate" @remove-many="onRemoveMany"
          :pipe="pipeInfo" :tool="tool" :medium="medium" :manual="manual" :hand="isHand" :pipe-count="live2.length" :broken="broken.length" @drop-broken="onDropBroken" @medium="onMedium" @bypass="onBypass" @swap="onSwap" @delete-pipe="onDeletePipe" @auto-route="onBend(pipeInfo?.id, null)" @give-back="askGiveBack"
          :mark="markInfo" :marks="marks" @mark-pick="(m) => pickMark(m)" @mark-set="onMarkSet" @mark-del="onMarkDel" />
        </div>
      </template>
    </main>
    <IssueBar v-if="editing && !preview" :rows="issueRows" :pos="selPos" @locate="(id) => pick(id, true)" @bind="goBind" @fix="goFix" />
    <p class="sr-only" aria-live="polite" data-testid="twin-said">{{ said }}</p>
    <Shortcuts v-model:open="keysOpen" />
    <PipeKeys v-model:open="keyPipe" :from="keyOpts.from" :to="keyOpts.to" :name="sel ? nameOf(sel) : ''" @connect="onKeyConnect" />

    <StarterAirDialog v-if="air.show" v-model:open="airOpen" :layout="auto" :starter="h.present.starter" :lost="airGone" :ask="aiOn ? askAi : undefined" @run="onAir" />
    <StarterDialog v-if="start.show" v-model:open="startOpen" :layout="applied" @run="onStarter" />
    <ConflictDialog :open="cfOpen" :info="cf" :mine="mine" :pub-seq="baseSeq" :theirs-url="router.resolve(tab).href" :busy="saver.busy"
      @keep="cfOpen = false" @load="cfLoad" @overwrite="cfOverwrite" />
    <TwinPublishDialog v-model:open="pubOpen" :project="{ id: sid }" :status="st" :next-seq="nextSeq" locate @published="onPublished" @conflict="refresh"
      @locate="async (id) => { pubOpen = false; if (preview) { setMode('edit'); await nextTick() } pick(id, true) }"  @bind="(id, k) => { pubOpen = false; goBind(id, k) }" @fix="(id, k) => { pubOpen = false; goFix(id, k) }" :view3d="can3d" @view3d="pubOpen = false; setMode('3d'); fromPub = true" />
    <Dialog :open="!!ask" @update:open="(o) => !o && !busy && !ask?.must && (ask = null)">
      <DialogContent class="sm:max-w-md" :show-close-button="!ask?.must" data-testid="twin-editor-ask">
        <DialogHeader><DialogTitle>{{ ask?.title }}</DialogTitle><DialogDescription>{{ ask?.text }}</DialogDescription></DialogHeader>
        <DialogFooter class="gap-2"><Button v-if="!ask?.must" variant="ghost" :disabled="busy" @click="ask = null">取消</Button>
          <Button v-for="a in ask?.acts || []" :key="a.label" :variant="a.variant || 'default'" :disabled="busy" :data-testid="`twin-ask-${a.label}`" @click="run(a)">{{ a.label }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
</template>
