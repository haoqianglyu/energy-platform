<script setup>
// 项目详情 →「孪生图」页签（组态孪生图 PR-6；界面设计 docs/platform-plan/组态孪生图-界面设计.md 第 1 节）。从上到下：状态条、预览、问题清单 + 版本记录。
// 有草稿时能编辑的人默认看草稿（带黄条），只读角色默认看已发布（D3）。只读角色：没有写按钮，状态条右侧一枚「只读」（1.8）。
// 手机（< 768）：发布 / 回滚两个大按钮，「编辑」换成一句提示；导入 / 导出不出现（1.9）。「编辑孪生图」和草稿行的「继续编辑」进编辑器 /projects/:id/twin（编辑器设计 §3.1）。
// 预览右上「2D / 3D」（强哥 12-12）：3D 用看板同一个 Twin3D（TwinView3D），看的是上面选的那一份；设备不够不出，出错退回 2D 并写原因。
// 预览用看板同一套 2D 组件（components/twin，只引用不改）；看板 token 由 twin-host.css 在 .twin-host 里补上。实时读数取看板接口，取不到只画结构。
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { useMediaQuery } from '@vueuse/core'
import { toast } from 'vue-sonner'
import { Upload, Download, Pencil, Eye, History, TriangleAlert, Smartphone, ExternalLink, Monitor, RotateCcw, CircleCheck, Layers, Box } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import TwinView3D from './TwinView3D.vue'
import { twin3dOk } from '../twin3d.js'
import TwinLegend from '@/components/twin/TwinLegend.vue'
import { waterLegend } from '@/twin/state.js'
import ConfirmDanger from './ConfirmDanger.vue'
import TwinIssues from './TwinIssues.vue'
import TwinPublishDialog from './TwinPublishDialog.vue'
import TwinImportDialog from './TwinImportDialog.vue'
import { api, errText } from '../api.js'
import { dashboardUrl } from '../links.js'
import { canEditTwin, SOURCES, CHAIN, issueRow, versionBadges, twinErr, shortTime, downloadJson, SHEET } from '../twin.js'
import '../twin-host.css'

const props = defineProps({ project: Object, devcfg: Boolean })
const emit = defineEmits(['count', 'goto'])
const sid = () => props.project.id
const phone = useMediaQuery('(max-width: 767.98px)')
const st = ref(null), err = ref(''), vers = ref(null), verPages = ref(0), view = ref(null), pv = ref(null), pErr = ref(''), live = ref(null), liveAt = ref(0), now = ref(Date.now())
const editor = computed(() => canEditTwin(st.value))
const dim = ref('2d'), fb3d = ref(''), can3d = computed(() => twin3dOk(phone.value))
function set3d(on) { dim.value = on ? '3d' : '2d'; fb3d.value = '' }
const nextSeq = computed(() => Math.max(0, ...(vers.value?.items || []).map((v) => v.seq)) + 1)
// 版本记录：先给最近 5 版；点「更早的 N 个版本」按每页 100 版往前翻，翻过的页重新载入时一起取（后端 page_size 最多 100）
async function versions() {
  if (!verPages.value) return api.twinVersions(sid(), { page_size: 5 })
  const ps = await Promise.all(Array.from({ length: verPages.value }, (_, i) => api.twinVersions(sid(), { page: i + 1, page_size: 100 })))
  const seen = new Set()
  return { ...ps.at(-1), items: ps.flatMap((p) => p.items || []).filter((v) => !seen.has(v.id) && seen.add(v.id)) }
}
async function more() {
  verPages.value++
  try { vers.value = await versions() } catch (e) { verPages.value--; toast.error(errText(e)) }
}
async function load(keepView = false) {
  err.value = ''
  try {
    const [s, v] = await Promise.all([api.twin(sid()), versions()])
    st.value = s; vers.value = v; emit('count', { error: s.issues.error, warn: s.issues.warn })
    const keep = keepView && options.value.some((o) => o.key === view.value)
    const next = keep ? view.value : canEditTwin(s) && s.draft ? 'draft' : s.published ? 'published' : 'current'
    if (next === view.value) preview(); else view.value = next
  } catch (e) { err.value = errText(e) }
}
// 预览选项：草稿 / 已发布·第 N 版 / 客户现在看到的（不是平台发布时）/ 自动图；「查看」某一版时多一个临时的「第 N 版」
const options = computed(() => {
  const s = st.value; if (!s) return []
  const o = [...(s.draft ? [{ key: 'draft', label: '草稿' }] : []), ...(s.published ? [{ key: 'published', label: `已发布 · 第 ${s.published.seq} 版` }] : []),
    ...(!['db', 'auto'].includes(s.source) ? [{ key: 'current', label: SOURCES[s.source] }] : []), { key: s.source === 'auto' ? 'current' : 'auto', label: '自动图' }]
  if (/^v\d+$/.test(view.value || '') && +view.value.slice(1) !== s.published?.seq) o.push({ key: view.value, label: `第 ${view.value.slice(1)} 版` })
  return o
})
const srcOf = (k) => (/^v\d+$/.test(k) ? { seq: +k.slice(1) } : { source: k })
async function preview() {
  const k = view.value; pErr.value = ''
  try { const r = await api.twinPreview(sid(), srcOf(k)); if (k === view.value) pv.value = r } catch (e) { if (k === view.value) { pv.value = null; pErr.value = twinErr(e) } }
}
watch(view, (k) => { if (k) { pv.value = null; preview() } })
watch(() => props.project?.id, () => { st.value = null; load() }, { immediate: true })
const look = (seq) => { view.value = seq === st.value?.published?.seq ? 'published' : `v${seq}` }
// 实时读数：看板接口每 5 秒取一次，按的是客户现在看到的那份布局的节点 id。草稿、旧版本、自动图里同一个 id 可能是另一台设备，
// 所以只在预览的正是客户现在看到的那一份时叠加，其余只画结构（自审建议 4）。没有读数的设备由组件自己显示「无测点 / 状态未知」。
// 403（没开通设备运维 / 客户侧看不到）、402（许可到期）、404 这类不会自己好，停掉不再取
const overlay = computed(() => view.value === 'current' || (view.value === 'published' && st.value?.source === 'db'))
let stopped = false
async function poll() {
  if (!overlay.value || stopped) { live.value = null; return }
  try { live.value = await api.twinLive(sid()); liveAt.value = Date.now() } catch (e) { live.value = null; if ([402, 403, 404].includes(e?.status)) stopped = true }
  now.value = Date.now()
}
const timer = setInterval(poll, 5000); onBeforeUnmount(() => clearInterval(timer))   // stopped 时 poll 直接返回
watch(overlay, () => poll())
watch(() => props.project?.id, () => { stopped = false; live.value = null })   // 同一实例换项目时重新取（402 / 403 / 404 只对原项目成立）
// 不叠加时把有测点的设备都按「不显示状态」画（中性，不画「状态未知」问号，免得像坏了）；本来没测点的照样「无测点」
const quiet = computed(() => ({ devices: Object.fromEntries((pv.value?.layout?.devices || []).filter((d) => d.has_points).map((d) => [d.id, { state: 'NONE' }])) }))
const shownLive = computed(() => (overlay.value ? live.value : quiet.value))
const fresh = computed(() => (!overlay.value ? '实时读数只叠加在客户现在看到的那一版上' : live.value ? `实时数据 · ${Math.max(1, Math.round((now.value - liveAt.value) / 1000))} 秒前` : '没有实时数据，只画结构'))
const rows = computed(() => (pv.value?.issues || []).map((i) => issueRow(i, pv.value.layout?.devices)))
const counts = computed(() => pv.value?.counts || { error: 0, warn: 0, info: 0 })
const sel = ref(null); let selT = null
const locate = (id) => { sel.value = id; clearTimeout(selT); selT = setTimeout(() => { sel.value = null }, 2000) }
const viewName = computed(() => options.value.find((o) => o.key === view.value)?.label || '')
const twinUrl = computed(() => dashboardUrl(`/?station=${sid()}`))

// 写操作：发布 / 回滚 / 撤回 / 丢弃 / 导入。成功后整页重取；409 冲突也重取（弹窗里已说明）
const pubOpen = ref(false), impOpen = ref(false), phoneOpen = ref(false), pickRb = ref(false)
// stale：确认框里遇到 409（别人刚改了草稿 / 已经发布或撤回），页签已重新载入，确认按钮锁住，要关掉重开（看过最新状态）才能再点
const rb = ref(null), wd = ref(false), dc = ref(false), busy = ref(false), actErr = ref(''), stale = ref(false)
const reopen = () => { actErr.value = ''; busy.value = false; stale.value = false }
function published(v) {
  toast.success(`第 ${v.seq} 版已发布，看板已更新`, { action: { label: '去看板看看', onClick: () => window.open(twinUrl.value, '_blank', 'noopener') } })
  load()
}
async function act(fn, ok, close) {
  busy.value = true; actErr.value = ''
  try { await fn(); close(); toast.success(ok); load() } catch (e) { actErr.value = twinErr(e); if (e.code === 'draft_conflict' || e.code === 'state_changed') { stale.value = true; load(true) } } finally { busy.value = false }
}
const doRollback = (c) => act(() => api.twinRollback(sid(), rb.value.seq, c), `已回滚：用第 ${rb.value.seq} 版的内容发了第 ${nextSeq.value} 版`, () => { rb.value = null })
const doWithdraw = (c) => act(() => api.twinWithdraw(sid(), c), '已撤回，看板回到仓库文件 / 主机文件 / 自动图', () => { wd.value = false })
const doDiscard = () => act(() => api.twinDiscard(sid(), st.value.draft_rev), '草稿已丢弃', () => { dc.value = false })
async function exportJson(key) {
  const src = /^v\d+$/.test(key) ? { seq: +key.slice(1) } : { source: ['draft', 'published'].includes(key) ? key : 'auto' }
  try { downloadJson(await api.twinExport(sid(), src), `twin-${props.project.code}-${src.seq ? `v${src.seq}` : src.source}.json`) } catch (e) { toast.error(`导出失败：${twinErr(e)}`) }
}
const seg = (on) => ['inline-flex h-full items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 text-[13px] font-medium transition-colors', on ? 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]' : 'hover:text-foreground']
const LINK = 'text-sm font-medium text-primary hover:underline disabled:opacity-50'
</script>

<template>
  <div class="flex flex-col gap-4" data-testid="twin-tab">
    <p v-if="err" class="flex items-center gap-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">加载失败：{{ err }}<Button size="sm" variant="outline" @click="load()">重试</Button></p>
    <template v-else-if="!st"><Skeleton class="h-28 w-full" /><Skeleton class="h-96 w-full" /><div class="grid gap-4 lg:grid-cols-12"><Skeleton class="h-40 lg:col-span-5" /><Skeleton class="h-40 lg:col-span-7" /></div></template>
    <template v-else>
      <!-- 手机（界面设计 1.9）：版本 + 草稿一行，下面三小格（问题 / 已上图 / 未摆放），图留在第一屏 -->
      <section v-if="phone" class="rounded-xl border bg-card" data-testid="twin-status">
        <div class="flex items-center justify-between gap-3 border-b px-4 py-3">
          <div class="min-w-0"><div class="text-xs text-muted-foreground">客户现在看到的</div>
            <b class="text-base" data-testid="twin-source">{{ st.source === 'db' ? `第 ${st.published.seq} 版` : SOURCES[st.source] }}</b></div>
          <Badge v-if="st.draft" variant="outline" class="shrink-0 border-warning/50 bg-warning/10 text-warning-ink" data-testid="twin-draft"><span class="size-1.5 rounded-full bg-warning" />草稿 {{ st.draft.changes }} 处改动</Badge>
          <Badge v-else variant="outline" class="shrink-0 text-muted-foreground" data-testid="twin-draft">没有草稿</Badge>
        </div>
        <div class="grid grid-cols-3 divide-x text-center [&>div]:px-2 [&>div]:py-2.5">
          <div><b class="text-lg" :class="st.issues.error ? 'text-destructive' : st.issues.warn ? 'text-warning-ink' : 'text-success-ink'" data-testid="twin-issue-count">{{ st.issues.error || st.issues.warn }}</b>
            <div class="text-xs text-muted-foreground">{{ st.issues.error ? '个错误' : '个提醒' }}<span class="block text-[11px]">{{ st.issues.of === 'draft' ? '草稿' : '客户看到的' }}</span></div></div>
          <div><b class="text-lg">{{ st.devices.on_map }}</b><div class="text-xs text-muted-foreground">台已上图<span class="block text-[11px]">客户看到的</span></div></div>
          <div><b class="text-lg">{{ st.devices.unplaced }}</b><div class="text-xs text-muted-foreground">台未摆放<span class="block text-[11px]">客户看到的</span></div></div>
        </div>
      </section>
      <!-- 状态条 -->
      <section v-else class="grid grid-cols-2 rounded-xl border bg-card md:grid-cols-[minmax(0,1.8fr)_minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1fr)_auto] [&>div]:px-5 [&>div]:py-4" data-testid="twin-status">
        <div class="col-span-2 border-b md:col-span-1 md:border-b-0 md:border-r">
          <div class="text-xs text-muted-foreground">客户现在看到的</div>
          <div class="mt-1 flex flex-wrap items-center gap-2"><b class="text-lg" data-testid="twin-source">{{ st.source === 'db' ? `第 ${st.published.seq} 版` : SOURCES[st.source] }}</b>
            <Badge v-if="st.source === 'db'" variant="outline" class="border-success/40 bg-success/10 text-success-ink"><span class="size-1.5 rounded-full bg-success" />平台已发布</Badge></div>
          <p class="mt-0.5 text-xs text-muted-foreground">{{ st.published ? `${st.published.created_by || '—'} 发布于 ${shortTime(st.published.created_at)}`
            : st.source === 'local' ? '重建容器会丢，建议导入后发布' : st.source === 'default' ? '自动图还没对这个站开启' : '按设备清单自动生成' }}</p>
          <p v-if="st.fallback" class="mt-1 text-xs text-warning-ink">{{ st.fallback }}</p>
          <div class="mt-2 flex flex-wrap items-center gap-1 text-[11px] max-md:hidden" title="按这个顺序取第一份有的。在平台上发布过就以平台为准；撤回发布才回到后面的来源。">
            <template v-for="(k, i) in CHAIN" :key="k"><span v-if="i" class="text-muted-foreground">›</span>
              <span class="whitespace-nowrap rounded px-1 py-0.5" :class="k === st.source || (k === 'auto' && st.source === 'default') ? 'bg-primary text-primary-foreground' : 'border border-dashed text-muted-foreground'" :data-testid="`twin-chain-${k}`">{{ k === 'db' ? '平台发布' : k === 'auto' && st.source === 'default' ? SOURCES.default : SOURCES[k] }}</span></template>
          </div>
        </div>
        <div class="col-span-2 border-b md:col-span-1 md:border-b-0 md:border-r" data-testid="twin-draft">
          <div class="text-xs text-muted-foreground">草稿</div>
          <Badge v-if="st.draft" variant="outline" class="mt-1.5 border-warning/50 bg-warning/10 text-warning-ink"><span class="size-1.5 rounded-full bg-warning" />有未发布的改动</Badge>
          <Badge v-else variant="outline" class="mt-1.5 text-muted-foreground">没有草稿</Badge>
          <p v-if="st.draft" class="mt-1.5 text-xs text-muted-foreground">{{ st.draft.changes }} 处改动 · {{ st.draft.by || '—' }}<br>{{ shortTime(st.draft.at) }} 保存</p>
        </div>
        <div class="border-r">
          <div class="text-xs text-muted-foreground">问题{{ st.issues.of === 'draft' ? '（草稿）' : '' }}</div>
          <b class="mt-1 flex items-center gap-1 text-lg" :class="st.issues.error ? 'text-destructive' : st.issues.warn ? 'text-warning-ink' : 'text-success-ink'" data-testid="twin-issue-count">
            <TriangleAlert v-if="st.issues.error || st.issues.warn" class="size-4" /><CircleCheck v-else class="size-4" />
            {{ st.issues.error ? `${st.issues.error} 个错误` : st.issues.warn ? `${st.issues.warn} 个提醒` : '没有问题' }}</b>
          <p class="mt-0.5 text-xs text-muted-foreground">{{ st.issues.error ? '要先解决才能发布' : st.draft ? '没有错误，可以发布' : '图是完整的' }}</p>
        </div>
        <div class="md:border-r">
          <div class="text-xs text-muted-foreground">设备（客户看到的）</div>
          <b class="mt-1 block text-lg">{{ st.devices.on_map }} 台已上图</b>
          <p class="mt-0.5 text-xs text-muted-foreground">{{ st.devices.unplaced }} 台未摆放 · {{ st.devices.hidden }} 台隐藏</p>
        </div>
        <div v-if="!phone" class="flex flex-col justify-center gap-2 [&>*]:w-full">
          <template v-if="editor">
            <Button variant="outline" :disabled="!st.draft" :title="st.draft ? '' : '先编辑，才有东西可发布'" data-testid="twin-publish" @click="pubOpen = true"><Upload />发布草稿…</Button>
            <Button as-child data-testid="twin-edit"><RouterLink :to="`/projects/${sid()}/twin`" class="text-primary-foreground!"><Pencil />编辑孪生图</RouterLink></Button>   <!-- ! ：admin.css 的 a { color: inherit } 不在层里，压过 Button 的 text-primary-foreground（同 Notice.vue） -->
          </template>
          <Badge v-else variant="outline" class="gap-1 text-muted-foreground" title="调整孪生图请联系服务商" data-testid="twin-readonly"><Eye class="size-3" />只读</Badge>
        </div>
      </section>

      <!-- 手机：两个大按钮 + 「编辑请用电脑打开」 -->
      <template v-if="phone">
        <div v-if="editor" class="grid grid-cols-2 gap-3">
          <Button class="h-11" :disabled="!st.draft" data-testid="twin-publish" @click="pubOpen = true"><Upload />发布草稿…</Button>
          <Button class="h-11" variant="outline" :disabled="!vers?.items?.some((v) => !v.current)" data-testid="twin-rollback-pick" @click="pickRb = true"><RotateCcw />回滚…</Button>
        </div>
        <div class="flex gap-3 rounded-lg bg-muted/70 px-4 py-3 text-sm" data-testid="twin-edit-hint"><Monitor class="mt-0.5 size-4 shrink-0" />
          <div><div class="font-medium">编辑请用电脑打开</div><p class="text-muted-foreground">手机上可以看图{{ editor ? '、发布和回滚' : '' }}。拖设备、连管道要用电脑。</p></div></div>
      </template>

      <!-- 预览 -->
      <section class="twin-host overflow-hidden rounded-xl border bg-card" data-testid="twin-preview">
        <div class="flex flex-wrap items-center gap-x-4 gap-y-2 border-b px-4 py-3">
          <div class="inline-flex h-8 max-w-full items-center overflow-x-auto rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="看哪一份">
            <button v-for="o in options" :key="o.key" type="button" :class="seg(view === o.key)" :aria-pressed="view === o.key" :data-testid="`twin-view-${o.key}`" @click="view = o.key">{{ o.label }}</button>
          </div>
          <div v-if="can3d" class="inline-flex h-8 items-center rounded-lg bg-muted p-0.75 text-muted-foreground max-md:order-3 max-md:h-10" role="group" aria-label="2D 还是 3D" data-testid="twin-dim">
            <button type="button" :class="seg(dim === '2d')" :aria-pressed="dim === '2d'" data-testid="twin-dim-2d" @click="set3d(false)"><Layers class="size-3.5" />2D</button>
            <button type="button" :class="seg(dim === '3d')" :aria-pressed="dim === '3d'" data-testid="twin-dim-3d" @click="set3d(true)"><Box class="size-3.5" />3D</button>
          </div>
          <div class="ml-auto flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] max-md:order-2">
            <span class="flex items-center gap-1.5 text-muted-foreground max-md:hidden"><span class="size-1.5 rounded-full" :class="live ? 'bg-success' : 'bg-muted-foreground/50'" />{{ fresh }}</span>
            <button v-if="!phone" type="button" class="flex items-center gap-1 font-medium hover:text-primary" data-testid="twin-phone-preview" @click="phoneOpen = true"><Smartphone class="size-3.5" />手机效果</button>
            <a :href="twinUrl" target="_blank" rel="noopener" class="flex items-center gap-1 font-medium hover:text-primary" data-testid="twin-open-board" :aria-label="phone ? '在看板打开' : undefined" :title="phone ? '在看板打开' : undefined"><ExternalLink class="size-3.5 max-md:size-4" /><span class="max-md:hidden">在看板打开</span></a>
          </div>
        </div>
        <div class="relative min-h-72 px-0 py-3 md:p-4">
          <div v-if="view === 'draft' && st.published" class="mx-3 mb-3 inline-flex md:mx-0 items-center gap-1.5 rounded-md bg-warning/15 px-2.5 py-1 text-xs font-medium text-warning-ink" data-testid="twin-draft-banner">
            <Eye class="size-3.5" />正在看草稿 · 客户看到的仍是第 {{ st.published.seq }} 版 · 草稿不显示实时读数</div>
          <div v-else-if="view === 'draft'" class="mb-3 inline-flex items-center gap-1.5 rounded-md bg-warning/15 px-2.5 py-1 text-xs font-medium text-warning-ink" data-testid="twin-draft-banner">
            <Eye class="size-3.5" />正在看草稿 · 客户看到的仍是{{ SOURCES[st.source] }} · 草稿不显示实时读数</div>
          <p v-if="pv?.fallback && pv.used !== 'pick' && view !== 'current'" class="mb-3 rounded-md bg-warning/10 px-3 py-2 text-xs text-warning-ink">这一份画不出来，下面是退回的{{ SOURCES[pv.used] }}：{{ pv.fallback }}</p>
          <div v-if="pErr" class="flex flex-col items-center gap-3 py-16 text-sm text-muted-foreground" data-testid="twin-preview-error">
            这一版画不出来：{{ pErr }}<Button size="sm" variant="outline" @click="view = st.source === 'auto' ? 'current' : 'auto'">看自动图</Button></div>
          <div v-else-if="!pv" class="h-80 animate-pulse rounded-lg bg-muted/60" />
          <div v-else-if="!pv.layout?.devices?.length" class="flex flex-col items-center gap-3 py-16 text-sm text-muted-foreground" data-testid="twin-empty">
            还没有设备，所以没有图<Button v-if="devcfg && editor" size="sm" variant="outline" @click="emit('goto', 'devcfg')">去设备配置</Button></div>
          <TwinView3D v-else-if="dim === '3d'" class="h-[520px] rounded-lg border max-md:mx-3 max-md:h-[min(56vh,440px)]" :layout="pv.layout" :live="shownLive" :selected="sel" :phone="phone"
            @select="(id) => { clearTimeout(selT); sel = sel === id ? null : id }" @fallback="(why) => { set3d(false); fb3d = why }" @back="set3d(false)" />
          <template v-else>
            <p v-if="fb3d" class="mb-3 flex flex-wrap items-center gap-x-2 rounded-md bg-warning/10 px-3 py-2 text-xs text-warning-ink max-md:mx-3" role="status" data-testid="twin-3d-fallback">{{ fb3d }}
              <button type="button" class="font-medium text-primary hover:underline" data-testid="twin-3d-retry" @click="set3d(true)">再试一次</button></p>
            <TwinProcess2D :layout="pv.layout" :live="shownLive" :selected="sel" :min-scale="phone ? 0 : 0.7" :max-h="phone ? 0 : 620" @select="locate" />
            <p v-if="phone" class="mt-2 text-center text-xs text-muted-foreground">图比屏幕宽时，左右滑动看全图</p>
          </template>
        </div>
        <TwinLegend class="border-t px-4 py-2.5" compact :layout="pv?.layout" :water="waterLegend(pv?.layout)" :is3d="dim === '3d'" />
      </section>

      <div class="grid items-start gap-4 lg:grid-cols-12">
        <!-- 问题清单 -->
        <section class="overflow-hidden rounded-xl border bg-card lg:col-span-5" data-testid="twin-issues">
          <div class="flex flex-wrap items-center gap-2 border-b px-4 py-3">
            <TriangleAlert class="size-4" /><h3 class="font-semibold">问题清单</h3>
            <Badge v-if="counts.error" variant="outline" class="border-destructive/40 bg-destructive/10 text-destructive">{{ counts.error }} 错误</Badge>
            <Badge v-if="counts.warn" variant="outline" class="border-warning/50 bg-warning/10 text-warning-ink">{{ counts.warn }} 提醒</Badge>
            <Badge v-if="counts.info" variant="secondary">{{ counts.info }} 提示</Badge>
            <span class="ml-auto text-xs text-muted-foreground">{{ viewName }}{{ rows.some((r) => r.dev) && !phone ? ' · 点一条，在图上定位' : '' }}</span>
          </div>
          <p v-if="pv && !rows.length" class="flex items-center gap-2 px-4 py-4 text-sm text-success-ink"><CircleCheck class="size-4" />没有问题，图是完整的</p>
          <TwinIssues v-else :rows="rows" locate :place="editor && !phone ? `/projects/${sid()}/twin` : undefined" @locate="locate" />
        </section>

        <!-- 版本记录 -->
        <section class="overflow-hidden rounded-xl border bg-card lg:col-span-7" data-testid="twin-versions">
          <div class="flex flex-wrap items-center gap-2 border-b px-4 py-3">
            <History class="size-4" /><h3 class="font-semibold">版本记录</h3>
            <div v-if="editor && !phone" class="ml-auto flex flex-wrap gap-2">
              <Button size="sm" variant="outline" data-testid="twin-import" @click="impOpen = true"><Upload />导入 JSON</Button>
              <Button size="sm" variant="outline" :disabled="view === 'current' && st.source !== 'auto'" :title="view === 'current' && st.source !== 'auto' ? '仓库文件 / 主机文件在仓库和主机上，不从这里导出' : '导出正在看的这一份'" data-testid="twin-export" @click="exportJson(view)"><Download />导出 JSON</Button>
              <Button v-if="st.published" size="sm" variant="outline" class="border-destructive/50 text-destructive hover:bg-destructive/10" data-testid="twin-withdraw" @click="reopen(); wd = true">撤回发布…</Button>
            </div>
          </div>
          <div class="divide-y text-sm">
            <div v-if="st.draft" class="grid gap-x-4 gap-y-1 bg-warning/10 px-4 py-3 md:grid-cols-[11rem_1fr_auto]" data-testid="twin-version-draft">
              <div><b>草稿</b><Badge variant="outline" class="ml-2 border-warning/50 text-warning-ink">未发布</Badge>
                <div class="mt-0.5 text-xs text-muted-foreground">{{ st.draft.by || '—' }} · {{ shortTime(st.draft.at) }} 保存</div></div>
              <p class="text-muted-foreground">{{ st.draft.summary }}</p>
              <div class="flex gap-3">
                <button type="button" :class="LINK" @click="view = 'draft'">查看</button>
                <RouterLink v-if="editor && !phone" :to="`/projects/${sid()}/twin`" :class="LINK" data-testid="twin-continue">继续编辑</RouterLink>
                <button v-if="editor && phone" type="button" :class="LINK" data-testid="twin-publish-row" @click="pubOpen = true">发布…</button>
                <button v-if="editor" type="button" :class="[LINK, 'text-destructive']" data-testid="twin-discard" @click="reopen(); dc = true">丢弃草稿</button>
              </div>
            </div>
            <div v-for="v in vers?.items || []" :key="v.id" class="grid gap-x-4 gap-y-1 px-4 py-3 md:grid-cols-[11rem_1fr_auto]" :data-testid="`twin-version-${v.seq}`">
              <div><b>第 {{ v.seq }} 版</b>
                <Badge v-for="b in versionBadges(v)" :key="b.text" variant="outline" class="ml-2" :class="b.tone === 'ok' ? 'border-success/40 bg-success/10 text-success-ink' : 'text-muted-foreground'">{{ b.text }}</Badge>
                <div class="mt-0.5 text-xs text-muted-foreground">{{ v.created_by || '—' }} · {{ shortTime(v.created_at) }}</div></div>
              <p class="text-muted-foreground">{{ v.note }}</p>
              <div class="flex gap-3">
                <button type="button" :class="LINK" :data-testid="`twin-look-${v.seq}`" @click="look(v.seq)">查看</button>
                <button v-if="editor && !phone && v.current" type="button" :class="LINK" :data-testid="`twin-export-${v.seq}`" @click="exportJson(`v${v.seq}`)">导出</button>
                <button v-if="editor && !v.current" type="button" :class="LINK" :data-testid="`twin-rollback-${v.seq}`" @click="reopen(); rb = v">回滚到这一版</button>
              </div>
            </div>
            <p v-if="!vers?.items?.length" class="px-4 py-6 text-muted-foreground" data-testid="twin-versions-empty">还没有发布过。现在客户看到的是{{ SOURCES[st.source] }}。{{ editor ? '不满意可以点「编辑孪生图」调整。' : '' }}</p>
          </div>
          <div class="flex flex-wrap items-center gap-2 border-t px-4 py-2.5 text-xs text-muted-foreground">
            <span>{{ phone ? '导入 / 导出 JSON 请用电脑' : '回滚 = 用旧内容发一个新版本，中间的版本都还在' }}</span>
            <button v-if="vers && vers.total > vers.items.length" type="button" class="ml-auto font-medium text-primary" data-testid="twin-more" @click="more">更早的 {{ vers.total - vers.items.length }} 个版本</button>
          </div>
        </section>
      </div>

      <TwinPublishDialog v-model:open="pubOpen" :project="project" :status="st" :next-seq="nextSeq" @published="published" @conflict="load(true)" />
      <TwinImportDialog v-model:open="impOpen" :project="project" :status="st" @imported="toast.success('已导入为草稿，发布后生效'); load()" @conflict="load(true)" />
      <ConfirmDanger :open="!!rb" :title="`回滚到第 ${rb?.seq} 版？`" expect-label="站码" :expect="project.code" :confirm-text="`回滚到第 ${rb?.seq} 版`" :busy="busy" :blocked="stale" :error="actErr" :content-class="SHEET"
        :description="`会用第 ${rb?.seq} 版的内容发一个新的第 ${nextSeq} 版，看板马上显示。中间的版本都还在记录里，可以再回滚回来。${st.draft ? '你的草稿不受影响。' : ''}`"
        @update:open="(o) => !o && (rb = null)" @confirm="doRollback" />
      <ConfirmDanger v-model:open="wd" title="撤回平台上发布的图？" expect-label="站码" :expect="project.code" confirm-text="撤回发布" :busy="busy" :blocked="stale" :error="actErr" :content-class="SHEET"
        description="撤回后，看板按顺序改为显示仓库文件、主机文件或自动图。版本记录都保留，之后可以回滚到任何一版重新发布。" @confirm="doWithdraw" />
      <Dialog v-model:open="dc">
        <DialogContent :class="['sm:max-w-md', SHEET]" data-testid="twin-discard-dialog">
          <DialogHeader><DialogTitle>丢弃草稿？</DialogTitle>
            <DialogDescription>没发布的 {{ st.draft?.changes }} 处改动会全部丢掉，找不回来。{{ st.published ? `已发布的第 ${st.published.seq} 版不受影响。` : '' }}</DialogDescription></DialogHeader>
          <p v-if="actErr" class="text-sm text-destructive" role="alert" data-testid="twin-discard-error">{{ actErr }}</p>
          <DialogFooter class="gap-2"><Button variant="outline" @click="dc = false">取消</Button>
            <Button variant="destructive" :disabled="busy || stale" data-testid="twin-discard-ok" @click="doDiscard">丢弃草稿</Button></DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog v-model:open="pickRb">
        <DialogContent :class="['sm:max-w-md', SHEET]" data-testid="twin-rollback-picker">
          <DialogHeader><DialogTitle>回滚到哪一版？</DialogTitle><DialogDescription>选一版，下一步输入站码确认。</DialogDescription></DialogHeader>
          <div class="flex max-h-[50vh] flex-col divide-y overflow-y-auto rounded-lg border">
            <button v-for="v in (vers?.items || []).filter((x) => !x.current)" :key="v.id" type="button" class="flex min-h-12 flex-col px-4 py-2 text-left hover:bg-muted/60"
              @click="pickRb = false; reopen(); rb = v"><b class="text-sm">第 {{ v.seq }} 版</b><span class="text-xs text-muted-foreground">{{ v.note }} · {{ shortTime(v.created_at) }}</span></button>
          </div>
        </DialogContent>
      </Dialog>
      <Dialog v-model:open="phoneOpen">
        <DialogContent class="max-h-[92vh] w-auto max-w-none overflow-y-auto sm:max-w-none" data-testid="twin-phone-dialog">
          <DialogHeader><DialogTitle>手机效果</DialogTitle><DialogDescription>{{ viewName }} · 390 宽，和看板手机端一样（简单的图竖排）。只看排布，不叠加实时读数</DialogDescription></DialogHeader>
          <div class="twin-host w-[390px] max-w-full rounded-[28px] border-8 border-foreground/80 bg-card p-3">
            <TwinProcess2D v-if="pv?.layout" :layout="pv.layout" :live="quiet" />
          </div>
        </DialogContent>
      </Dialog>
    </template>
  </div>
</template>
