<script setup>
// 规则搭建页（自动化 A 期 R6b、R6c、R7；设计图 3、4、5、8、9）：「当 / 并且 / 就」三段，改了自动存草稿。只有能改规则的人能编辑，别人打开只看一句人话。
// - 一句人话、问题清单用服务端存完回的，前端不另算一套；存着的这一小会儿显示「更新中」。
// - 发布过的规则多两页：版本、触发记录（地址栏 ?view=）。只是把设置那一页藏起来，草稿照样接着存。
// - 保存器和节奏同孪生图编辑器（saver.js / autosave.js），停手 0.8 秒存；别人也改了（409）让人选用谁的；离开页面前先存完。
import { computed, h, onBeforeUnmount, onMounted, onUnmounted, provide, ref, shallowRef, toRaw, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import { ArrowLeft, BellRing, Check, CircleCheck, CircleX, Info, ListPlus, Pencil, Plus, Quote, Send, Trash2, TriangleAlert, Undo2, Upload } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import AnyAll from '../components/automation/AnyAll.vue'
import Duration from '../components/automation/Duration.vue'
import FieldMsg from '../components/automation/FieldMsg.vue'
import NumField from '../components/automation/NumField.vue'
import PeriodFields from '../components/automation/PeriodFields.vue'
import Pick from '../components/automation/Pick.vue'
import PickMany from '../components/automation/PickMany.vue'
import TimeField from '../components/automation/TimeField.vue'
import RuleLeaf from '../components/automation/RuleLeaf.vue'
import RuleChanges from '../components/automation/RuleChanges.vue'
import RulePublishDialog from '../components/automation/RulePublishDialog.vue'
import RuleRollbackDialog from '../components/automation/RuleRollbackDialog.vue'
import RuleRuns from '../components/automation/RuleRuns.vue'
import RuleVersions from '../components/automation/RuleVersions.vue'
import { api, draftConflict } from '../api.js'
import { INK, SEV, STATUS, oneLine, ruleErr, when } from '../automation.js'
import { crumb } from '../crumb.js'
import { OPS, TYPES, devOpts, hasPoints, keyOpts, newLeaf, normalize, pathLabel, plain, retype, stateOpts, unitOf, withCurrent } from '../rule-draft.js'
import { CLOSE_BIG, SHEET } from '../twin.js'
import { makeAutosave, retryAfterMs, retryable } from '../twin-editor/autosave.js'
import { makeSaver } from '../twin-editor/saver.js'

const route = useRoute(), router = useRouter()
const rule = shallowRef(null), lib = shallowRef([]), error = shallowRef(null), content = ref(null)
const said = ref(null), issues = ref([]), hasDraft = ref(false), changes = ref(null)   // 服务端最近一次回的：一句人话、问题清单、有没有草稿、和现行版本比改了什么
let cur = {}   // 正在改的是哪个项目的哪条；地址换了、请求还没回时，晚到的不认
provide('ruleIssues', issues)

// 每打开一次换一个新的保存器：上一条规则晚到的结果只写它自己那个，碰不到现在这条（排着的下一次也取消：它取的是「现在」的内容）
const newSaver = (at) => makeSaver(async (rev, body) => {
  const d = await api.saveRuleDraft(at.sid, at.rid, rev, body)
  if (at === cur) take(d)
  return { draft_rev: d.rev, at: d.at }
}, () => JSON.parse(JSON.stringify(content.value)))
const saver = shallowRef(newSaver(cur))
const newAutos = () => makeAutosave(() => (saver.value.status === 'conflict' ? 'conflict' : save()), 800)
let autos = newAutos()   // 计时器和保存器一样，每打开一次换一个：上一条等完了再停，停的是它自己的
const dirty = ref(false), cfBusy = ref(false)
const back = shallowRef(null), backBusy = ref(false)   // back：{ sid, rid, seq, cur } 正要退回哪一版，cur = 哪一次打开的规则
const pubOpen = ref(false), pubBusy = ref(false), pubAt = shallowRef(null), ask = ref(null)   // pubAt：发布弹窗是给哪一次打开的规则（cur）开的；ask：{ del（删除，从没发布过的）, busy, err }
function take(d) { said.value = d.sentence; issues.value = d.issues; hasDraft.value = d.content !== null; changes.value = d.changes }
async function save(overwrite) {
  if (ask.value?.busy) return 'same'   // 正在丢弃 / 删除：没存的不要了，别又写回去
  const at = cur, r = await (overwrite ? saver.value.overwrite() : saver.value.save())
  if (at !== cur) return r
  dirty.value = saver.value.dirty()
  if (r === 'error') { if (retryable(saver.value.error)) autos.failed(retryAfterMs(saver.value.error)) } else autos.reset()
  if (r === 'ok' && dirty.value) autos.touch()   // 存的这会儿又改了，哪怕是改回原样（那一刻和上次存的一样，没排上）
  return r
}
/** 换成这一份（打开、发布完、丢了草稿） */
function show(r) {
  autos.stop(); dirty.value = false
  if (r.draft) {
    const c = normalize(r.draft.content ?? r.content)
    take(r.draft); if (!r.draft.content) said.value = r.parts
    saver.value.open(r.draft.rev, c, r.draft.at); content.value = JSON.parse(JSON.stringify(c))
  }
  rule.value = r
}
async function load() {
  const at = cur = { sid: +route.params.id, rid: +route.params.rid }
  autos.stop(); autos = newAutos(); saver.value.again = false; saver.value = newSaver(at); cfBusy.value = false; error.value = null; content.value = rule.value = ren.value = ask.value = null; pubOpen.value = pubBusy.value = backBusy.value = false; back.value = null; dirty.value = false
  try {
    const [r, p] = await Promise.all([api.rule(at.sid, at.rid), api.project(at.sid).catch(() => null)])
    const l = r.can_edit ? (await api.ruleLibrary(at.sid)).devices : []
    if (at !== cur) return
    crumb.value = p?.name || ''; lib.value = l
    show(r)
  } catch (e) { if (at === cur) error.value = e }
}
watch(content, (n, o) => { if (!n || n !== o) return; dirty.value = saver.value.dirty(); if (dirty.value && saver.value.status !== 'conflict') autos.touch() }, { deep: true })
const pending = computed(() => dirty.value || saver.value.busy)

/** 离开前存完；存不上才问 */
async function flush() {
  if (ask.value?.busy) return true   // 正在丢弃 / 删除：没有要留的
  const at = cur, sv = saver.value
  autos.stop()
  if (content.value && sv.status !== 'conflict') {
    await sv.settled(); if (at === cur && sv.dirty()) await save(); await sv.settled()
    if (at !== cur) return true   // 等的时候已经换了规则：没有要留的，也别动新那条的
    autos.stop()
  }
  return !content.value || !saver.value.dirty()
}
/** 没走成、没发布成：flush 停掉的自动保存接着来（权限之类重试也没用的不来） */
const rearm = () => { const { status, error: e } = saver.value; if (content.value && saver.value.dirty() && status !== 'conflict' && (status !== 'error' || retryable(e))) autos.touch() }
const leave = async () => { const at = cur, ok = (await flush()) || window.confirm('有改动没存上，离开就丢了。确定离开？'); if (!ok && at === cur) rearm(); return ok }
onBeforeRouteLeave(leave); onBeforeRouteUpdate(async (to, from) => (to.params.id === from.params.id && to.params.rid === from.params.rid) || leave())
watch(() => [route.params.id, route.params.rid], ([a, b], [c, d]) => { if (route.name === 'rule' && (a !== c || b !== d)) load() })
const unload = (e) => { if (pending.value) { autos.now(); e.preventDefault() } }
const hide = () => { if (document.hidden && dirty.value && saver.value.status !== 'conflict') autos.now() }
onMounted(() => { load(); addEventListener('beforeunload', unload); document.addEventListener('visibilitychange', hide) })
onBeforeUnmount(() => { cur = {}; autos.stop(); removeEventListener('beforeunload', unload); document.removeEventListener('visibilitychange', hide) })
onUnmounted(() => { crumb.value = '' })

// ---------- 表单 ----------
const t = computed(() => content.value.trigger), targets = computed(() => t.value.targets || []), targeted = computed(() => 'targets' in t.value)
const conds = computed(() => content.value.conditions?.items || []), alarm = computed(() => content.value.actions.find((a) => a.type === 'alarm'))
const bad = (path) => issues.value.some((i) => i.level === 'error' && i.code !== 'missing' && i.path === path) || undefined
const low = computed(() => String(t.value.op)[0] === '<'), unit = computed(() => unitOf(lib.value, targets.value, t.value.key))
const keys = computed(() => keyOpts(lib.value, targets.value, t.value.key)), keyName = computed(() => keys.value.find(([k]) => k === t.value.key)?.[1] || '读数')
const devs = computed(() => withCurrent(devOpts(lib.value, t.value.type === 'state_change' ? (d) => d.states.length > 0 : hasPoints), targets.value))
const alarmPath = computed(() => `actions.${content.value.actions.indexOf(alarm.value)}`)
const pickType = (k) => { if (k !== t.value.type) retype(content.value, k) }
function atMode(on) { const d = t.value; if (on) { d.at = d.during?.[0] || '20:00'; delete d.during } else { d.during = [d.at || '20:00', '08:00']; delete d.at } }
const leaf = (type) => newLeaf(type, targeted.value)
function add(item) { (content.value.conditions ??= { op: 'and', items: [] }).items.push(item) }
function remove(items, i, parent) {
  items.splice(i, 1)
  if (parent !== undefined && !items.length) conds.value.splice(parent, 1)   // 组里删空了，组也去掉
  if (!conds.value.length) delete content.value.conditions
}
const ids = new WeakMap(); let seq = 0
const keyOf = (x) => { const o = toRaw(x); if (!ids.has(o)) ids.set(o, ++seq); return ids.get(o) }   // 删中间一条时，别的条不串输入框
const pathOf = (i, j) => `conditions.items.${i}${j === undefined ? '' : `.items.${j}`}`

// ---------- 发布前检查 ----------
const errors = computed(() => issues.value.filter((i) => i.level === 'error')), warns = computed(() => issues.value.filter((i) => i.level === 'warn'))
const line = (i) => { const l = pathLabel(i.path); return l ? `${l}：${i.msg}` : i.msg }
/** 去那一栏：找不到正好那一格就往上一级找，最上面是「开始 / 条件 / 多久 / 动作」这几块；不在这几块里的（格式版本之类）页面上改不了，不给「去改」 */
const reach = (path) => /^(trigger|conditions|hold|actions)\b/.test(path)
function goTo(path) {
  for (let p = path; p; p = p.includes('.') ? p.slice(0, p.lastIndexOf('.')) : '') {
    const el = document.querySelector(`[data-path="${CSS.escape(p)}"]`)
    if (el) { el.scrollIntoView({ block: 'center' }); el.focus({ preventScroll: true }); return }
  }
}
const state = computed(() => (saver.value.status === 'conflict' ? 'conflict' : saver.value.busy ? 'saving' : saver.value.status === 'error' && dirty.value ? 'error' : dirty.value ? 'dirty' : hasDraft.value ? 'saved' : 'clean'))
const savedAt = computed(() => when(saver.value.at).replace(/^今天 /, ''))

// ---------- 冲突、改名 ----------
const cfOpen = ref(false)
watch(() => saver.value.conflict, (c) => { cfOpen.value = !!c })
async function mine() { const at = cur; cfBusy.value = true; await save(true); if (at === cur) cfBusy.value = false }
const ren = ref(null)   // { name, busy, err }
async function rename() {
  const n = ren.value, name = oneLine(n.name), at = cur
  if (n.busy || !name || [...name].length > 60) return
  Object.assign(n, { busy: true, err: '' })
  try { const r = await api.renameRule(at.sid, at.rid, name); if (at === cur) { rule.value = { ...rule.value, name: r.name }; ren.value = null } } catch (e) { if (ren.value === n) Object.assign(n, { busy: false, err: e.code === 'already_exists' ? '本项目已经有同名的规则，换一个名字。' : ruleErr(e, '改名') }) }
}
// ---------- 发布、丢弃 / 删除草稿 ----------
const noNews = computed(() => !!rule.value?.seq && (!hasDraft.value || changes.value?.length === 0) && !dirty.value)   // 和现行版本一样，没有要发布的
const canPublish = computed(() => !errors.value.length && !noNews.value && state.value !== 'conflict' && !pubBusy.value)
/** 先存完，再重新读一遍这条规则才弹：打开页面以后别人可能停用了它、发布了别的版本，弹窗要照现在的情况说；弹窗开着的那会儿再变，由接口按看到的状态、版本拦 */
async function publish() {
  const at = cur
  if (pubBusy.value) return
  pubBusy.value = true
  try {
    const ok = await flush()
    if (at !== cur) return
    if (!ok) { rearm(); return void (saver.value.status !== 'conflict' && toast.error('改动还没存上，先别发布')) }
    if (errors.value.length) return goTo(errors.value[0].path)
    if (noNews.value) return
    const was = saver.value.rev, r = await api.rule(at.sid, at.rid), d = r.draft
    if (at !== cur) return
    if (!d) return void toast.error(ruleErr({ status: 403 }))
    if (saver.value.dirty() || saver.value.busy || saver.value.rev !== was) return void toast.warning('刚才又改了，存好后再点发布')
    if (d.rev !== saver.value.rev) return void Object.assign(saver.value, { status: 'conflict', conflict: { draft_rev: d.rev, by: d.by, at: d.at } })
    rule.value = r; take(d)
    if (errors.value.length) goTo(errors.value[0].path); else if (!noNews.value) { pubAt.value = at; pubOpen.value = true }
  } catch (e) { if (at === cur) toast.error(`没有打开发布：${ruleErr(e, '读取')}`) } finally { if (at === cur) pubBusy.value = false }
}
const conflicted = (e) => { const c = draftConflict(e); if (c) Object.assign(saver.value, { status: 'conflict', conflict: c }); return !!c }
// 结果晚到、页面已经换成别的规则：只提示那一条怎么样了，不动现在这一页
function published(r, at) {
  if (at !== cur) return void toast.success(`「${r.rule.name}」已发布第 ${r.seq} 版`)
  pubOpen.value = false; show(r.rule); toast.success(`已发布第 ${r.seq} 版，从现在开始按它判断`)
}
/** 打开弹窗后规则被停用、回滚了：换成现在的样子。没读到不要紧，再点发布时还会重新读；确认框已经又开了就不动，免得字在眼前变 */
async function reread(at) {
  const r = await api.rule(at.sid, at.rid).catch(() => null)
  if (at === cur && !pubOpen.value && r?.draft && r.draft.rev === saver.value.rev && !saver.value.dirty()) { rule.value = r; take(r.draft) }
}
/** 返回 true = 这边处理了，弹窗关掉 */
function notPublished(e, at, name) {
  if (at !== cur) { toast.error(`「${name}」没有发布：${draftConflict(e) ? '别人刚改过草稿。' : ruleErr(e, '发布')}`); return true }
  if (e?.code === 'state_changed') { toast.error(`没有发布：${ruleErr(e, '发布')}`); reread(at) } else if (e?.code === 'rule_invalid') { issues.value = e.items || []; toast.error('设备或读数刚变了，有地方要改，没有发布') } else if (!conflicted(e)) return false
  pubOpen.value = false; return true
}
async function drop() {
  const a = ask.value, at = cur, sv = saver.value, au = autos, name = rule.value.name, what = a.del ? '删除' : '丢弃'
  if (a.busy) return
  Object.assign(a, { busy: true, err: '' }); au.stop(); await sv.settled(); au.stop()
  try {   // 等的时候人走了也照做：他已经点了确定。用的是这条规则自己的保存器，和新打开的无关
    const r = await (a.del ? api.deleteRule : api.discardRuleDraft)(at.sid, at.rid, sv.rev)
    if (at !== cur) return void toast.success(`「${name}」的草稿已${what}`)
    if (a.del) { content.value = null; toast.success('草稿已删除'); router.push(`/projects/${at.sid}?tab=automation`) } else { show(r); toast.success(`已回到第 ${r.seq} 版`) }
    ask.value = null
  } catch (e) {
    if (at !== cur) return void toast.error(`「${name}」的草稿没有${what}：${draftConflict(e) ? '别人刚改过。' : ruleErr(e, what)}`)
    if (conflicted(e)) ask.value = null; else { Object.assign(a, { busy: false, err: ruleErr(e, what) }); rearm() }   // 没丢成：没存的改动还在，接着存
  }
}
// ---------- 版本、触发记录、退回 ----------
const view = computed(() => (rule.value?.seq && ['versions', 'runs'].includes(route.query.view) ? route.query.view : 'edit'))
const VIEWS = computed(() => [['edit', rule.value.can_edit ? '设置' : '内容'], ['versions', '版本'], ['runs', '触发记录']])
const go = (k) => router.replace({ query: { ...route.query, view: k === 'edit' ? undefined : k } })
/** 先把没存的草稿存完（退回后整页换成服务端的样子，没存的会丢），再弹确认 */
async function rollback(seq) {
  const at = cur
  if (backBusy.value) return
  backBusy.value = true
  try {
    const ok = await flush()
    if (at !== cur) return
    if (ok) back.value = { ...at, seq, cur: at }
    else { rearm(); if (saver.value.status === 'conflict') cfOpen.value = true; else toast.error('草稿还没存上，先别退回') }
  } finally { if (at === cur) backBusy.value = false }
}
function wentBack(r, at) {
  const say = `第 ${at.seq} 版的内容，现在是第 ${r.seq} 版`
  if (at.cur !== cur) return void toast.success(`「${r.rule.name}」已退回到${say}`)
  back.value = null; show(r.rule); toast.success(`已退回到${say}`)
}
/** 返回 true = 页面已经换成别的规则，这边提示过了。别人刚改过：弹窗自己重新读，后面这一页也换成现在的（草稿都存过了，没有要丢的） */
function notBack(e, at) {
  if (at.cur !== cur) { toast.error(`没有退回到第 ${at.seq} 版：${ruleErr(e, '退回')}`); return true }
  if (e?.code === 'state_changed') api.rule(at.sid, at.rid).then((r) => { if (at.cur === cur && !pending.value && saver.value.status !== 'conflict') show(r) }, () => {})
  return false
}
const Step = (p) => h('span', { class: 'flex h-8 min-w-8 shrink-0 items-center justify-center rounded-lg bg-primary px-2 font-serif text-base font-semibold text-primary-foreground' }, p.t)
Step.props = ['t']
const SEVBG = { critical: 'bg-destructive/12 font-medium text-destructive', warning: 'bg-warning/15 font-medium text-warning-ink', info: 'bg-secondary font-medium text-foreground' }
const FIELD = 'flex min-w-0 flex-col gap-1.5 text-sm', HEAD = 'flex flex-wrap items-center gap-3 border-b px-4 py-3 md:px-5'
</script>

<template>
  <div class="flex flex-col gap-5" :class="view !== 'edit' ? '' : content && state === 'error' ? 'max-md:pb-36' : 'max-md:pb-20'" data-testid="rule-builder">
    <router-link :to="`/projects/${route.params.id}?tab=automation`" class="flex w-fit items-center gap-1 text-sm text-muted-foreground max-md:min-h-10"><ArrowLeft class="size-4" />自动化</router-link>

    <div v-if="error" class="flex flex-wrap items-center gap-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="rule-error"><span>加载失败：{{ ruleErr(error, '加载') }}</span><Button size="sm" variant="outline" @click="load">重试</Button></div>
    <template v-else-if="!rule"><Skeleton class="h-10 w-72 max-w-full" /><Skeleton class="h-24 w-full" /><Skeleton class="h-64 w-full" /></template>

    <template v-else>
      <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <h1 class="min-w-0 font-serif text-2xl font-semibold tracking-tight break-words" data-testid="rule-name">{{ rule.name }}</h1>
            <button v-if="rule.can_edit" type="button" aria-label="改名字" data-testid="rule-rename" class="flex size-8 items-center justify-center text-muted-foreground hover:text-foreground max-md:size-10" @click="ren = { name: rule.name, busy: false, err: '' }"><Pencil class="size-4" /></button>
            <span class="ac-badge" :data-ac="STATUS[rule.status][1]">{{ STATUS[rule.status][0] }}</span>
            <span v-if="rule.seq && hasDraft" class="ac-badge" data-ac="warning" data-testid="rule-has-draft">有未发布的改动</span>
          </div>
          <p class="mt-1 text-sm text-muted-foreground" data-testid="rule-about">{{ !rule.seq ? '这条规则还没发布过，发布后才开始判断。' : rule.status === 'disabled' ? `停用中，不判断。停用前是第 ${rule.seq} 版。` : `现在生效的是第 ${rule.seq} 版。${!rule.can_edit || view !== 'edit' ? '' : hasDraft ? `下面是草稿${changes?.length ? `，改了 ${changes.length} 处` : ''}，发布后才生效。` : '改动先存成草稿，发布后才生效。'}` }}</p>
        </div>
        <div v-if="content && view === 'edit'" class="flex items-center gap-2 text-sm max-md:fixed max-md:inset-x-0 max-md:bottom-0 max-md:z-20 max-md:border-t max-md:bg-background max-md:px-4 max-md:py-2 max-md:[&>button]:h-11 max-md:[&>button]:px-3" :class="state === 'error' && 'max-md:flex-wrap max-md:justify-end'" data-testid="rule-bar">
          <div class="mr-auto min-w-0 md:mr-2" :class="state === 'error' && 'max-md:basis-full'" role="status" data-testid="rule-state">
          <span v-if="state === 'saved'" class="flex items-center gap-1 text-muted-foreground"><Check class="size-4 text-success-ink" />草稿已保存 {{ savedAt }}</span>
          <span v-else-if="state === 'error'" class="flex items-center gap-2 text-destructive"><span>没存上：{{ ruleErr(saver.error, '保存') }}</span><Button size="sm" variant="outline" class="max-md:h-10" @click="save()">重试</Button></span>
          <button v-else-if="state === 'conflict'" type="button" class="font-medium text-warning-ink underline underline-offset-4 max-md:min-h-10" @click="cfOpen = true">别人刚改过这份草稿</button>
          <span v-else class="text-muted-foreground">{{ state === 'clean' ? '没有改动' : '保存中…' }}</span>
          </div>
          <Button v-if="!rule.seq" variant="ghost" class="text-destructive" data-testid="rule-delete" @click="ask = { del: true, busy: false, err: '' }"><Trash2 class="max-md:hidden" />删除草稿</Button>
          <Button v-else-if="hasDraft" variant="ghost" data-testid="rule-discard" @click="ask = { del: false, busy: false, err: '' }"><Undo2 class="max-md:hidden" />丢弃草稿</Button>
          <Button :disabled="!canPublish" data-testid="rule-publish" @click="publish"><Upload />发布…</Button>
        </div>
      </div>

      <div v-if="rule.seq" class="inline-flex h-9 w-fit max-w-full items-center rounded-md border p-0.5 max-md:h-12 max-md:w-full" role="group" aria-label="看什么" data-testid="rule-views">
        <button v-for="[k, t] in VIEWS" :key="k" type="button" :aria-pressed="view === k" :data-testid="`view-${k}`" class="h-full shrink-0 rounded-[5px] px-4 text-sm whitespace-nowrap max-md:flex-1 max-md:px-1" :class="view === k ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground'" @click="go(k)">{{ t }}</button>
      </div>
      <div v-if="content && view !== 'edit' && ['error', 'conflict'].includes(state)" class="flex flex-wrap items-center gap-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert" data-testid="rule-unsaved">
        <template v-if="state === 'error'"><span>草稿没存上：{{ ruleErr(saver.error, '保存') }}</span><Button size="sm" variant="outline" class="max-md:h-10" @click="save()">重试</Button></template>
        <template v-else><span>草稿没存上：别人刚改过这份草稿。</span><Button size="sm" variant="outline" class="max-md:h-10" @click="cfOpen = true">看看怎么办</Button></template>
      </div>
      <RuleVersions v-if="view === 'versions'" :key="`v${rule.id}-${rule.seq}`" :sid="+route.params.id" :rid="rule.id" :can-edit="rule.can_edit" :busy="backBusy" @back="rollback" />
      <RuleRuns v-else-if="view === 'runs'" :key="`r${rule.id}`" :sid="+route.params.id" :rid="rule.id" />

      <section v-show="view === 'edit'" class="flex gap-3 rounded-xl border bg-card px-4 py-4 md:px-5">
        <Quote class="mt-1 size-5 shrink-0 text-muted-foreground" />
        <div class="min-w-0"><div class="text-[13px] text-muted-foreground">这条规则的意思{{ content ? (pending ? '（更新中…）' : '（跟着下面的设置自动变）') : '' }}</div>
          <p v-if="content ? said : rule.parts" class="mt-1 text-base leading-7 break-words md:text-lg md:leading-8" :class="pending && 'opacity-60'" data-testid="rule-sentence"><span v-for="([x, s], i) in content ? said : rule.parts" :key="i" :class="INK[s]">{{ x }}</span></p>
          <p v-else class="mt-1 text-base leading-7 text-muted-foreground" data-testid="rule-sentence-none">填完下面的设置，这里会用一句话说清楚。</p></div>
      </section>

      <div v-if="content" v-show="view === 'edit'" class="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div class="flex min-w-0 flex-col gap-4">
          <section class="rounded-xl border bg-card">
            <div :class="HEAD"><Step t="当" /><h2 class="text-base font-semibold">出现什么情况</h2></div>
            <div class="flex flex-col gap-4 p-4 md:p-5" data-path="trigger" tabindex="-1">
              <div class="grid grid-cols-2 gap-2 md:grid-cols-4" role="group" aria-label="出现什么情况">
                <button v-for="([k, ic, name, x], i) in TYPES" :key="k" type="button" :aria-pressed="t.type === k" :data-testid="`type-${k}`" :data-path="i ? undefined : 'trigger.type'" class="flex flex-col gap-1 rounded-md border px-3 py-2.5 text-left text-sm" :class="t.type === k && 'border-primary bg-primary/5 ring-1 ring-primary'" @click="pickType(k)">
                  <span class="flex items-center gap-1.5 font-medium" :class="t.type === k && 'text-primary'"><component :is="ic" class="size-4" />{{ name }}</span><span class="text-[13px] text-muted-foreground">{{ x }}</span></button>
              </div>
              <FieldMsg path="trigger.type" />
              <div v-if="t.type === 'schedule'" class="flex flex-col gap-2 text-sm md:flex-row md:flex-wrap md:items-center">
                <Pick :model-value="t.at != null" :options="[[true, '到几点'], [false, '一段时间里']]" aria-label="几点还是一段时间" @update:model-value="atMode" />
                <PeriodFields :value="t" path="trigger" :bad="bad" :time="t.at == null" />
                <TimeField v-if="t.at != null" v-model="t.at" aria-label="几点" data-path="trigger.at" :aria-invalid="bad('trigger.at')" class="max-md:w-full" />
              </div>
              <div v-else-if="t.type" class="grid gap-x-3 gap-y-4 md:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_auto]">
                <div :class="FIELD"><span class="text-muted-foreground">哪台设备</span><PickMany :model-value="targets" :options="devs" label="哪台设备" path="trigger.targets" :bad="bad('trigger.targets')" data-testid="rule-targets" @update:model-value="(v) => (t.targets = v)" /><span class="text-[13px] text-muted-foreground">可以选多台，每台分开判断</span><FieldMsg path="trigger.targets" /></div>
                <template v-if="t.type === 'threshold'">
                  <div :class="FIELD"><span class="text-muted-foreground">哪个读数</span><Pick v-model="t.key" :options="keys" :hint="targets.length ? '请选择' : '先选设备'" aria-label="哪个读数" :aria-invalid="bad('trigger.key')" data-path="trigger.key" /><FieldMsg path="trigger.key" /></div>
                  <div :class="FIELD"><span class="text-muted-foreground">到什么程度</span><div class="flex items-center gap-2"><Pick v-model="t.op" class="w-24 max-md:flex-1" :options="OPS" aria-label="比较" :aria-invalid="bad('trigger.op')" data-path="trigger.op" /><NumField v-model="t.value" aria-label="数值" :aria-invalid="bad('trigger.value')" data-path="trigger.value" /><span class="text-muted-foreground">{{ unit }}</span></div>
                    <span v-if="t.agg === 'avg'" class="text-[13px] text-muted-foreground" data-testid="trigger-avg">按最近 {{ t.window_s / 60 }} 分钟的平均值判断，<button type="button" class="font-medium text-primary underline underline-offset-4 max-md:min-h-10" data-path="trigger.window_s" @click="plain(t)">改成按当前读数</button></span><FieldMsg path="trigger.value" /><FieldMsg path="trigger.window_s" /></div>
                </template>
                <div v-else-if="t.type === 'state_change'" :class="FIELD"><span class="text-muted-foreground">变成什么状态</span><Pick v-model="t.to" :options="stateOpts(lib, targets, t.to)" aria-label="变成什么状态" :aria-invalid="bad('trigger.to')" data-path="trigger.to" /><FieldMsg path="trigger.to" /></div>
                <div v-else-if="t.type === 'data_gap'" :class="FIELD"><span class="text-muted-foreground">多久没有数据</span><Duration v-model="t.gap_s" label="多久没有数据" path="trigger.gap_s" :bad="bad('trigger.gap_s')" /><span v-if="t.keys?.length" class="text-[13px] text-muted-foreground" data-testid="trigger-keys">只看 {{ t.keys.length }} 个指定的读数，其中一个断了就算，<button type="button" class="font-medium text-primary underline underline-offset-4 max-md:min-h-10" data-path="trigger.keys" @click="delete t.keys">改成看整台设备</button></span><FieldMsg path="trigger.gap_s" /><FieldMsg path="trigger.keys" deep /></div>
              </div>
              <template v-if="t.type === 'schedule'"><FieldMsg v-for="k in ['at', 'during', 'days']" :key="k" :path="`trigger.${k}`" /></template>
            </div>
          </section>

          <section class="rounded-xl border bg-card">
            <div :class="HEAD"><Step t="并且" /><h2 class="text-base font-semibold">还要满足</h2><AnyAll v-if="conds.length > 1" v-model="content.conditions.op" label="这些条件" class="ml-auto max-md:w-full" data-testid="conds-op" /></div>
            <div class="flex flex-col gap-3 p-4 md:p-5" data-path="conditions" tabindex="-1">
              <p v-if="!conds.length" class="text-sm text-muted-foreground" data-testid="conds-none">没有别的条件。需要的话可以加，比如只在工作时间才算。</p>
              <template v-for="(x, i) in conds" :key="keyOf(x)">
                <div v-if="x.items" class="rounded-lg border bg-muted/40 p-3" data-testid="cond-group" :data-path="pathOf(i)" tabindex="-1">
                  <div class="flex items-center gap-2"><span class="text-sm font-medium max-md:hidden">一组条件</span><AnyAll v-model="x.op" label="这一组" /><Button variant="ghost" size="sm" class="ml-auto shrink-0 text-muted-foreground max-md:h-11 max-md:px-1" @click="remove(conds, i)">删掉这组</Button></div>
                  <div class="mt-3 flex flex-col">
                    <template v-for="(y, j) in x.items" :key="keyOf(y)"><div v-if="j" class="py-1 pl-4 text-[13px] text-muted-foreground">{{ x.op === 'or' ? '或者' : '并且' }}</div>
                      <RuleLeaf :leaf="y" :path="pathOf(i, j)" :lib="lib" :targets="targeted ? targets : null" :bad="bad" data-testid="cond" @retype="(k) => (x.items[j] = leaf(k))" @remove="remove(x.items, j, i)" /></template>
                  </div>
                  <Button variant="ghost" size="sm" class="mt-2 max-md:h-11" data-testid="group-add" @click="x.items.push(leaf('compare'))"><Plus />在这组里加一条</Button>
                </div>
                <RuleLeaf v-else :leaf="x" :path="pathOf(i)" :lib="lib" :targets="targeted ? targets : null" :bad="bad" data-testid="cond" @retype="(k) => (conds[i] = leaf(k))" @remove="remove(conds, i)" />
              </template>
              <FieldMsg path="conditions" />
              <div class="flex flex-wrap gap-2"><Button variant="outline" size="sm" class="max-md:h-11 max-md:flex-1" data-testid="cond-add" @click="add(leaf('compare'))"><Plus />加一条</Button><Button variant="outline" size="sm" class="max-md:h-11 max-md:flex-1" data-testid="cond-add-group" @click="add({ op: 'or', items: [leaf('compare')] })"><ListPlus />加一组</Button></div>
            </div>
            <div class="grid gap-x-6 gap-y-4 border-t px-4 py-4 text-sm md:grid-cols-2 md:px-5" data-path="hold" tabindex="-1">
              <div><div class="font-medium">连续多久才算</div><Duration :model-value="content.hold.for_s" :fallback="0" class="mt-2" label="连续多久" path="hold.for_s" :bad="bad('hold.for_s')" @update:model-value="(v) => (content.hold.for_s = v)" /><p class="mt-1.5 text-[13px] text-muted-foreground">上面的情况一直没断，才产生告警。填 0 就是一出现就算。</p><FieldMsg path="hold.for_s" /></div>
              <div><div class="font-medium">怎样算恢复</div>
                <div v-if="t.type === 'threshold'" class="mt-2 flex flex-wrap items-center gap-2"><span>{{ keyName }}回到</span><NumField v-model="t.clear" aria-label="恢复值" :aria-invalid="bad('trigger.clear')" data-path="trigger.clear" :placeholder="String(t.value ?? '')" /><span>{{ unit }} {{ low ? '以上' : '以下' }}{{ conds.length ? '，或者别的条件不满足了' : '' }}</span></div>
                <div v-else class="mt-2">上面说的情况没有了</div><FieldMsg path="trigger.clear" />
                <div class="mt-2 flex flex-wrap items-center gap-2"><span>这样持续</span><Duration :model-value="content.hold.clear_after_s" :fallback="120" label="恢复要持续" path="hold.clear_after_s" :bad="bad('hold.clear_after_s')" @update:model-value="(v) => (content.hold.clear_after_s = v)" /><span>就算恢复</span></div><FieldMsg path="hold.clear_after_s" />
                <p v-if="t.type === 'threshold'" class="mt-1.5 text-[13px] text-muted-foreground">恢复值比{{ typeof t.value === 'number' ? ` ${t.value} ` : '上面的值' }}{{ low ? '高' : '低' }}一点，免得读数来回跳、告警反复响。不填就按同一个值算。</p></div>
            </div>
          </section>

          <section class="rounded-xl border bg-card">
            <div :class="HEAD"><Step t="就" /><h2 class="text-base font-semibold">要做什么</h2></div>
            <div class="flex flex-col gap-3 p-4 md:p-5" data-path="actions" tabindex="-1">
              <div class="rounded-lg border p-4">
                <div class="flex items-center gap-2 text-sm font-medium"><BellRing class="size-4" />产生一条告警</div>
                <div class="mt-3 grid gap-x-3 gap-y-4 md:grid-cols-[auto_minmax(0,1fr)]">
                  <div :class="FIELD"><span class="text-muted-foreground">级别</span><div class="inline-flex h-9 items-center rounded-md border p-0.5 max-md:h-12" role="group" aria-label="级别"><button v-for="([name], k, i) in SEV" :key="k" type="button" :aria-pressed="alarm.severity === k" :data-testid="`sev-${k}`" :data-path="i ? undefined : `${alarmPath}.severity`" class="h-full rounded-[5px] px-4 text-sm max-md:flex-1" :class="alarm.severity === k ? SEVBG[k] : 'text-muted-foreground'" @click="alarm.severity = k">{{ name }}</button></div></div>
                  <label :class="FIELD"><span class="text-muted-foreground">告警标题</span><Input :model-value="alarm.title ?? ''" :placeholder="`不填就用规则名：${rule.name}`" class="max-md:h-11" :data-path="`${alarmPath}.title`" :aria-invalid="bad(`${alarmPath}.title`)" @update:model-value="(v) => { if (v) alarm.title = v; else delete alarm.title }" /><FieldMsg :path="`${alarmPath}.title`" /></label>
                </div>
                <p v-if="alarm.severity === 'info'" class="mt-3 flex items-start gap-1.5 text-sm text-muted-foreground" data-testid="sev-info-tip"><Info class="mt-0.5 size-4 shrink-0" />提示级不会即时通知，只在告警中心显示。</p>
              </div>
              <div class="rounded-lg border border-dashed p-4">
                <div class="flex items-center gap-2 text-sm font-medium"><Send class="size-4" />发通知<span class="ac-badge" data-ac="none">待定</span></div>
                <div class="mt-3 flex flex-col gap-1.5 text-sm"><span class="text-muted-foreground">发到哪</span><div class="flex min-h-11 items-center rounded-md border border-dashed bg-muted/50 px-3 py-2 text-muted-foreground" data-testid="notify-tbd">待定：通知方式还没确定</div></div>
              </div>
            </div>
          </section>
        </div>

        <aside class="flex flex-col gap-4 lg:sticky lg:top-4">
          <section v-if="rule.seq && hasDraft && changes" class="rounded-xl border bg-card text-sm" data-testid="rule-changes">
            <div class="border-b px-4 py-3 font-semibold">草稿改了什么</div>
            <RuleChanges v-if="changes.length" :changes="changes" class="px-4 py-3" /><p v-else class="px-4 py-3 text-muted-foreground">没有变化，和第 {{ rule.seq }} 版一样。</p>
            <p v-if="changes.length" class="border-t px-4 py-3 text-[13px] text-muted-foreground">和第 {{ rule.seq }} 版比。</p>
          </section>
          <section class="rounded-xl border bg-card text-sm" data-testid="rule-checks">
            <div class="border-b px-4 py-3 font-semibold">发布前检查</div>
            <ul class="flex flex-col gap-3 px-4 py-3">
              <li v-for="i in errors" :key="i.path + i.msg" class="flex gap-2" data-testid="check-error"><CircleX class="mt-0.5 size-4 shrink-0 text-destructive" /><span class="min-w-0">{{ line(i) }} <button v-if="reach(i.path)" type="button" class="font-medium text-primary underline underline-offset-4 max-md:min-h-10 max-md:px-1.5" @click="goTo(i.path)">去{{ i.code === 'missing' ? '填' : '改' }}</button></span></li>
              <li v-if="!errors.length" class="flex gap-2" data-testid="check-ok"><CircleCheck class="mt-0.5 size-4 shrink-0 text-success-ink" />设备和读数都能用</li>
              <li v-for="i in warns" :key="i.path + i.msg" class="flex gap-2" data-testid="check-warn"><TriangleAlert class="mt-0.5 size-4 shrink-0 text-warning-ink" /><span class="min-w-0">{{ line(i) }}</span></li>
              <li class="flex gap-2"><TriangleAlert class="mt-0.5 size-4 shrink-0 text-warning-ink" /><span>通知方式待定，告警先只显示在告警中心</span></li>
            </ul>
          </section>
        </aside>
      </div>
    </template>

    <RulePublishDialog v-model:open="pubOpen" :rule="rule" :at="pubAt" :rev="saver.rev" :said="said" :changes="changes" :warns="warns.map(line)" :on-done="published" :on-fail="notPublished" />
    <RuleRollbackDialog :at="back" :on-done="wentBack" :on-fail="notBack" @close="back = null" />
    <Dialog :open="!!ask" @update:open="(v) => { if (!v && !ask?.busy) ask = null }">
      <DialogContent v-if="ask" :class="['sm:max-w-md', SHEET, CLOSE_BIG]" data-testid="rule-drop">
        <DialogHeader><DialogTitle>{{ ask.del ? `删除草稿「${rule.name}」？` : '丢弃草稿？' }}</DialogTitle><DialogDescription>{{ ask.del ? '这条规则还没发布过，删了就没有了，不能恢复。' : `回到第 ${rule.seq} 版，还没发布的改动都不要了，不能恢复。现在生效的不受影响。` }}</DialogDescription></DialogHeader>
        <p v-if="ask.err" class="text-sm text-destructive" role="alert" data-testid="drop-err">{{ ask.err }}</p>
        <DialogFooter><Button variant="outline" class="max-md:h-11" :disabled="ask.busy" @click="ask = null">取消</Button><Button variant="destructive" class="max-md:h-11" data-testid="drop-ok" :disabled="ask.busy" @click="drop">{{ ask.del ? '删除草稿' : '丢弃草稿' }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
    <Dialog v-model:open="cfOpen">
      <DialogContent :class="['sm:max-w-md', SHEET, CLOSE_BIG]" data-testid="rule-conflict">
        <DialogHeader><DialogTitle>别人刚改过这份草稿</DialogTitle><DialogDescription>{{ saver.conflict?.by || '有人' }}{{ saver.conflict?.at ? ` ${when(saver.conflict.at)} ` : '' }}改过、或者发布了这条规则。你刚才的改动还没存进去，选一份留下。</DialogDescription></DialogHeader>
        <DialogFooter><Button variant="outline" class="max-md:h-11" data-testid="conflict-theirs" :disabled="cfBusy" @click="load()">用对方的，丢掉我的</Button><Button class="max-md:h-11" data-testid="conflict-mine" :disabled="cfBusy" @click="mine">用我的覆盖</Button></DialogFooter>
      </DialogContent>
    </Dialog>
    <Dialog :open="!!ren" @update:open="(v) => { if (!v && !ren?.busy) ren = null }">
      <DialogContent v-if="ren" :class="['sm:max-w-md', SHEET, CLOSE_BIG]" data-testid="rename-dialog">
        <DialogHeader><DialogTitle>改名字</DialogTitle><DialogDescription>改了马上生效，不用重新发布；以前的告警也显示新名字。</DialogDescription></DialogHeader>
        <form class="flex flex-col gap-4" @submit.prevent="rename">
          <Input v-model="ren.name" aria-label="规则名" class="max-md:h-11" data-testid="rename-input" /><p v-if="ren.err || [...ren.name.trim()].length > 60" class="text-sm text-destructive" role="alert" data-testid="rename-err">{{ ren.err || '名字最多 60 个字' }}</p>
          <DialogFooter><Button type="button" variant="outline" class="max-md:h-11" :disabled="ren.busy" @click="ren = null">取消</Button><Button type="submit" class="max-md:h-11" data-testid="rename-ok" :disabled="ren.busy || !ren.name.trim()">改名</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  </div>
</template>
