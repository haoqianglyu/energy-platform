<script setup>
// 项目详情「设备配置」页签（二期第 8 段）：按网关看总线、设备草稿、点表覆盖，提交不可变版本、看两版差异。
// YAML 管理的网关整页只读；客户侧不显示本页签（接口 403）；PROJECT_DEVICE_CONFIG 关时接口 404，页内说明。
// P1-08：跟进阶段的项目顶上一句说明（签合同后才能配置网关和设备）；没有网关时只显示这句，不出空表。前端不知道拦截开关
// PROJECT_STAGE_ENFORCE 开没开（me 里没有），所以已有网关时（开关关着时登记的）照常显示、照常可用，真拦由后端 409 project_lead 说。
// P1-01：在用设备行上「移出」、已移出筛选下「移回」（都要写权限，YAML 设备没有）；设备表在手机上是卡片。另外三张表（配置版本、点表覆盖、两版差异）还是横向滚动。
// P1-14：电表的「配置」对话框里带用电配置（总表 / 大类 / 细分 / 区域 / 计量对象 / max_kw），先存设备、再存用电配置；后一步失败时说清楚设备已存、用电配置没存。
// P2-11c：AI_CHAT 开时（me.features.ai_chat）每台设备（在用、已移出、YAML 管理的都算）多一个「别名」，不看写权限；只读账号只看不改。
// P1-10：「SN」列改成资产编码（点进硬件详情），已移出的行显示移出前那台硬件和它的去向（HardwareCode）。
import { bjMinute } from '@/format.js'
import { ref, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Plus, FileCheck2, GitCompare, Lock, Settings2, CircleMinus, Undo2, X, Tags, Replace, RefreshCw } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Checkbox } from '@/components/ui/checkbox'
import { useServerList } from '@/lib/useServerList.js'
import { patchQuery, queryBusy } from '@/lib/queryChain.js'
import ListPager from '@/components/list/ListPager.vue'
import AddDeviceDialog from './AddDeviceDialog.vue'
import DeviceRemoveDialog from './DeviceRemoveDialog.vue'
import Uc100Slot from './Uc100Slot.vue'
import DeviceRestoreDialog from './DeviceRestoreDialog.vue'
import DeviceReplaceDialog from './DeviceReplaceDialog.vue'
import DeviceSpecSyncDialog from './DeviceSpecSyncDialog.vue'
import HardwareCode from './HardwareCode.vue'
import DeviceAliasDialog from './DeviceAliasDialog.vue'
import { canSeeAlias, canEditAlias } from '../alias.js'
import EnergyFields from './EnergyFields.vue'
import { canSeeEnergy, useEnergyRefs, formOf, meterBody, energyErr, kwError, withMultiTotal } from '../energy.js'
import { api, errText } from '../api.js'
import { me } from '../me.js'
import { specOn } from '../models.js'
import { LEAD_DEVCFG_NOTE } from '../stage.js'
import { DRIVER, canEditDevcfg, diffConfigs, buildOverrides, ovCount, latestOnly, STALE, hasCt, CT_NOTE, connFields, connErrors,  buildConn, devText, addrText, restoreOutcome, removeOutcome, readEvery, tooFast } from '../devcfg.js'

const props = defineProps({ project: { type: Object, required: true } })
// 选的网关、在用 / 已移出、搜索词、页码记在地址栏（?gw= &dst=retired &q= &page=，P1-10）：从资产编码进硬件详情再「返回」时回到同一张列表。
// 写走全页共用的写入链（lib/queryChain.js）；浏览器前进 / 后退改了地址栏时页面跟着改
const route = useRoute(), router = useRouter()
const qPage = () => { const n = Number(route.query.page); return Number.isInteger(n) && n > 1 ? n : 1 }
let wantPage = qPage()   // 要恢复的页码：等这个网关的列表第一次回来（知道总页数）再翻过去
// 网关是按地址栏选的（打开时、前进 / 后退）：这次换网关要保留 wantPage；别的换网关（用户自己切）一律回第 1 页，不把旧页码套到新网关上
let gidFromUrl = false
const setGidFromUrl = (g) => { if (g !== gid.value) { gidFromUrl = true; gid.value = g } }
const gws = ref(null), gid = ref(''), cfg = ref(null), off = ref(false), err = ref('')
const yaml = computed(() => cfg.value?.config_source === 'yaml')
const lead = computed(() => props.project.stage === 'lead')
const editable = computed(() => canEditDevcfg(me.value) && cfg.value && !yaml.value)
const dirty = computed(() => cfg.value && cfg.value.draft.cfg_version !== cfg.value.latest?.cfg_version)
const empty = () => Promise.resolve({ items: [], page: 1, page_size: 10, total: 0 })
const devs = useServerList({ mode: 'page', pageSize: 10, filters: { gateway_id: '', status: route.query.dst === 'retired' ? 'retired' : 'active', q: typeof route.query.q === 'string' ? route.query.q : '' }, debounce: { q: 300 },
  fetch: (q) => (q.gateway_id ? api.configDevices(props.project.id, q) : empty()) })
const vers = useServerList({ mode: 'page', pageSize: 5, filters: { gw: '' }, fetch: ({ gw, ...q }) => (gw ? api.gatewayConfigs(gw, q) : empty()) })

// 切网关时旧网关的在途响应不能盖掉新网关（只认最新一次请求）
const fetchCfg = latestOnly((g) => api.gatewayConfig(g).then((r) => ({ r }), (e) => ({ e })))
async function loadCfg() {
  const g = gid.value, x = await fetchCfg(g)
  if (x === STALE || g !== gid.value) return false
  if (x.e) { if (x.e.status === 404) off.value = true; else err.value = errText(x.e); return false }
  cfg.value = x.r; err.value = ''; return true
}
async function loadGws(sid = props.project.id) {
  gws.value = null; off.value = false; err.value = ''
  try { gws.value = (await api.gateways({ station_id: sid, page_size: 100 })).items } catch (e) { err.value = errText(e); gws.value = []; return }
  if (!gws.value.some((g) => g.id === gid.value)) setGidFromUrl((gws.value.find((g) => g.id === route.query.gw) || gws.value[0])?.id || '')
  else if (!cfg.value) loadCfg().then((ok) => { if (ok) { devs.filters.gateway_id = gid.value; vers.filters.gw = gid.value } })
}
watch(() => props.project.id, (sid) => loadGws(sid), { immediate: true })
// 加载失败可重试：网关列表没拿到就重拉列表，拿到了就只重拉当前网关的配置
// 配置读过一次之后再失败（比如移出后刷新没成功），网关没变，loadGws 不会再读配置，这里补读一次，不然页面上留的是失败前的旧草稿状态。
// 网关列表这次没拉到（err 有值）就不补读：读成功会把报错清掉，页面变成「还没有网关」而且没有重试入口
const retry = async () => { const g0 = gid.value, had = !!cfg.value; await loadGws(); if (had && g0 && gid.value === g0 && !err.value) refresh() }
const pick = ref([]), diff = ref(null), dBusy = ref(false)   // 两版差异的勾选；切网关要清掉
// 切网关：旧网关的设备列表、版本勾选、编辑 / 提交 / 添加弹窗立即清掉，不能在 B 的页面上改 A 的设备
watch(gid, async (g) => { if (gidFromUrl) gidFromUrl = false; else { wantPage = 1; if (devs.page === 1) patchQuery(router, { page: '' }) }   // 已在第 1 页（要恢复的页还没翻过去）时 page 不会变、page 的 watcher 不写，地址栏里留着的 ?page= 在这里清；不在第 1 页的由 page 的 watcher 清
  cfg.value = null; pick.value = []; diff.value = null; cSeq++; dBusy.value = false; err.value = ''; edit.value = null; submitting.value = false; adding.value = false; eSeq++; eBusy.value = false
  removing.value = null; restoring.value = null; notice.value = null; aliasing.value = null; replacing.value = null; syncing.value = null
  devs.filters.gateway_id = ''; vers.filters.gw = ''; if (!g) return; if (await loadCfg()) { devs.filters.gateway_id = g; vers.filters.gw = g } })
const gwOf = (g) => (g && g !== gws.value?.[0]?.id ? g : '')
watch(gid, (g) => patchQuery(router, { gw: gwOf(g) }))
watch(() => devs.filters.status, (st) => patchQuery(router, { dst: st === 'retired' ? st : '' }))
watch(() => devs.filters.q, (q) => patchQuery(router, { q }))
watch(() => devs.page, (n) => patchQuery(router, { page: n > 1 ? n : '' }))
// 列表回来后补翻到要恢复的页（翻页时 goto 按总页数夹住）
watch(() => devs.loaded && !devs.loading && devs.filters.gateway_id, (ok) => { if (ok && wantPage > 1) { const n = wantPage; wantPage = 1; devs.goto(n) } })
// 地址栏 → 页面（前进 / 后退）。自己的写入还没落地时不回读，不然会被旧地址拉回去
watch(() => [route.query.gw, route.query.dst, route.query.q, route.query.page], () => {
  if (queryBusy(router) || !gws.value) return
  const g = (gws.value.find((x) => x.id === route.query.gw) || gws.value[0])?.id || ''
  const st = route.query.dst === 'retired' ? 'retired' : 'active', q = typeof route.query.q === 'string' ? route.query.q : '', n = qPage()
  // 筛选和页码一次设好（devs.restore 不走「筛选变 → 回第一页」和搜索防抖），不然 300ms 后搜索防抖到期会把恢复的页码重置成 1（第 3 轮 Codex 必须修）
  if (g !== gid.value) { wantPage = n; if (devs.filters.status !== st || devs.filters.q !== q) devs.restore({ filters: { status: st, q }, page: 1 }); setGidFromUrl(g); return }
  if (devs.filters.status === st && devs.filters.q === q && devs.page === n) return
  if (!devs.filters.gateway_id) wantPage = n
  devs.restore({ filters: { status: st, q }, page: devs.filters.gateway_id ? n : 1 })
})
const refresh = async () => { const ok = await loadCfg(); devs.reload(); vers.reload(); return ok }
// 已移出的设备总线清空了，地址还留着：显示成「原地址 #4」
const conn = (d) => (d.bus ? `${d.bus} · ${addrText(d.conn)}` : d.status === 'retired' && addrText(d.conn) ? `原地址 ${addrText(d.conn)}` : '—')

// ---- 移出 / 移回 ----
// 按钮只给有写权限的人（editable）；YAML 管理的设备只读。notice = 成功后留在页面上的提示（要不要提交版本、草稿有什么问题）
const removing = ref(null), restoring = ref(null), notice = ref(null)
const canAct = (d) => !!editable.value && d.managed_by !== 'yaml'
const aliasOn = computed(() => canSeeAlias(me.value)), aliasEdit = computed(() => canEditAlias(me.value)), aliasing = ref(null)   // aliasing = 别名对话框里的设备
const curGw = computed(() => gws.value?.find((g) => g.id === gid.value) || null)
const PUSH_HINT = '下发在「网关状态」里这台网关的「配置下发」操作。'
// 回包可能晚到：这时确认框也许已经换成了别的设备（不能把别人的框关掉），页面也许已经切到别的网关
// （不能按别的网关的草稿去说「不用提交」，也不能把「提交版本」按钮挂到别的网关上）。发起时的网关就是设备自己的 gateway_id。
async function onRemoved({ device: d }) {
  if (removing.value === d) removing.value = null
  toast.success(`${devText(d)} 已移出`)
  if (d.gateway_id !== gid.value) return
  const ok = await refresh(); if (d.gateway_id !== gid.value) return
  // 配置没读到（ok = false）时页面是「加载失败 · 重试」，这条提示在重试成功后才看得到，所以不替它猜要不要提交
  const o = removeOutcome(ok ? cfg.value : null)
  notice.value = { title: `${devText(d)} 已移出项目`, submit: o.submit, errors: o.errors, lines: o.submit || o.errors.length ? [o.lines[0], PUSH_HINT, ...o.lines.slice(1)] : o.lines }
}
async function onRestored({ device: d, result: r }) {
  if (restoring.value === d) restoring.value = null
  const o = restoreOutcome(r)
  toast.success(`${devText(d)} 已移回`)
  if (d.gateway_id !== gid.value) return
  await refresh(); if (d.gateway_id !== gid.value) return
  notice.value = { title: `${devText(d)} 已移回项目${r.asset_code ? `，台账 ${r.asset_code}` : ''}`, submit: o.submit, errors: o.errors, lines: r.config_pending ? [...o.lines.slice(0, 1), PUSH_HINT, ...o.lines.slice(1)] : o.lines }
}
// 更换硬件、同步型号参数（开关 MODEL_SPEC）。换了点表才要提交版本；额定值只在平台上用，同步不用提交
const sOn = computed(() => specOn(me.value)), replacing = ref(null), syncing = ref(null)
async function onReplaced({ device: d, result: r }) {
  if (replacing.value === d) replacing.value = null
  toast.success(`${devText(d)} 已更换硬件`)
  if (d.gateway_id !== gid.value) return
  await refresh(); if (d.gateway_id !== gid.value) return
  const need = r.profile_id !== d.profile_id
  notice.value = { title: `${devText(d)} 已更换硬件，规格 ${r.spec_name || '—'}${r.asset_code ? `，台账 ${r.asset_code}` : ''}`, submit: need, errors: [], lines: need ? ['点表换了，还要「提交版本」并下发，网关才会按新点表采。', PUSH_HINT] : ['点表没变，不用提交版本。'] }
}
function onSynced(d) { if (syncing.value === d) syncing.value = null; toast.success(`${devText(d)} 的额定值已同步`); devs.reload() }
function openSubmit() { submitGw.value = gid.value; submitting.value = true }
const day = (t) => bjMinute(t)   // 配置版本时间：北京时间（接口是 UTC）

// ---- 添加 ----
const adding = ref(false)
// ---- 点表覆盖 ----
const edit = ref(null), points = ref([]), form = ref({}), eBusy = ref(false), eErr = ref(''), eLoading = ref(false), eContent = ref(null)
const busDriver = (d) => cfg.value?.buses?.find((b) => b.code === d?.bus)?.driver
// 地址字段按总线驱动给（Modbus unit_id / LoRaWAN dev_eui / 米家 host…），编辑侧和添加侧同一套校验，空值不让存
const eSplit = computed(() => edit.value?.conn?.channel_start != null)   // 一个 UC100 接几块表里的一块
const eFields = computed(() => (edit.value?.bus ? connFields(busDriver(edit.value), eSplit.value) : []))
const eConnErrs = computed(() => (edit.value?.bus ? connErrors(busDriver(edit.value), form.value.conn, eSplit.value) : {}))
const eConnBad = computed(() => Object.keys(eConnErrs.value).length > 0)
const eCt = computed(() => !!edit.value && hasCt(edit.value))
const fetchModel = latestOnly((id) => api.model(id))
let eSeq = 0   // 连开两台设备时，前一台的点表晚到不能填进后一台的表单
// 用电配置（电表才有）：devSaved = 设备这一半已经存过，再点保存只重试用电配置
const eRefs = useEnergyRefs(), eMeter = ref(null), eForm = ref(null), eNote = ref(''), devSaved = ref(false)
async function loadEnergy(d, my) {
  eMeter.value = null; eForm.value = null; eNote.value = ''
  if (!canSeeEnergy(me.value) || d.kind !== 'meter') return
  if (eRefs.sid !== props.project.id || !eRefs.cats) eRefs.load(props.project.id)   // 同一项目读过就不再整页拉设备和字典（评审 r1 建议 7）
  try { const r = await api.energyMeters(props.project.id); if (my !== eSeq) return
    const m = r.items.find((x) => x.device_id === d.id); if (m) { eMeter.value = m; eForm.value = formOf(m) } else eNote.value = '用电分类里没有这块表，这次只保存设备配置。'
  } catch (e) { if (my === eSeq) eNote.value = `用电配置没读到（${energyErr(e)}），这次只保存设备配置。` }
}
async function openEdit(d) {
  if (eBusy.value) return   // 保存中不让开别的设备（对话框非模态，背后按钮点得到；按钮也置灰）（评审 r2 必须修 1）
  const my = ++eSeq
  devSaved.value = false; eBusy.value = false; loadEnergy(d, my)
  eErr.value = ''; points.value = []; eContent.value = null; eLoading.value = true
  form.value = { conn: { ...(d.conn || {}) }, ct_ratio: d.overrides?.params?.ct_ratio ?? '', byte_order: d.overrides?.byte_order || '', points: {} }
  edit.value = d
  try {
    const m = d.model_id ? await fetchModel(d.model_id) : null
    if (m === STALE || my !== eSeq) return
    const pf = m?.profiles?.find((x) => x.id === d.profile_id)
    if (d.model_id && !pf) { eErr.value = `钉住的点表版本 #${d.profile_id ?? '—'} 不在可用版本里（可能已停用），先别保存，换个版本再配`; return }
    eContent.value = pf?.content || null
    points.value = pf?.content?.points || []
    for (const p of points.value) { const o = d.overrides?.points?.[p.key] || {}; form.value.points[p.key] = { scale: o.scale ?? '', interval_s: o.interval_s ?? '', disabled: !!o.disabled } }
    eLoading.value = false
  } catch (e) { if (my === eSeq) eErr.value = `点表加载失败，先别保存：${errText(e)}` }
}
// 保存中不能关对话框、不能开别的设备；切网关 / 项目时（eSeq 变了）晚到的结果丢弃，不落到下一台设备上（评审 r1 必须修 2）。
// 设备部分存好时已切走、用电配置还没写：不写了，但弹提示，不静默丢（评审 r2）
async function saveEdit() {
  if (eLoading.value || eConnBad.value || (eForm.value && kwError(eForm.value.max_kw))) return
  eBusy.value = true; eErr.value = ''
  const my = eSeq, stale = () => my !== eSeq
  const d = edit.value, body = { overrides: buildOverrides(form.value, points.value, d.overrides, { ct: eCt.value }), ...(eFields.value.length ? { conn: buildConn(busDriver(d), form.value.conn, eSplit.value) } : {}) }
  // 用电字段和打开时一样就不写：未配置的表只改了设备字段时保持未配置（不顺带建成「分表、未归类」）；改了才写（未配置的表连 is_total 一起带上）
  const touched = eForm.value && eMeter.value && Object.keys(meterBody(eForm.value, { ...eMeter.value, configured: true })).length
  const eb = touched ? meterBody(eForm.value, eMeter.value) : {}
  try {
    if (!devSaved.value) {
      await api.updateConfigDevice(d.id, body)
      if (stale()) { if (Object.keys(eb).length) toast.warning(`${devText(d)} 的设备配置已保存到草稿；用电配置没有保存（保存中切走了），请到「用电分类」页签补配`); return }
      devSaved.value = true; refresh()
    }
  } catch (e) { if (!stale()) { eErr.value = errText(e); eBusy.value = false } return }
  try { if (Object.keys(eb).length) { const x = await withMultiTotal((c) => api.updateEnergyMeter(props.project.id, d.id, c ? { ...eb, confirm_multi_total: true } : eb)); if (stale()) return; eMeter.value = x } }
  catch (e) { if (!stale()) { eErr.value = `设备部分已保存到草稿，不能再在这里改（要改请关掉后重新打开）；用电配置没有保存：${energyErr(e)}。改好用电配置后点「只重试用电配置」。`; eBusy.value = false } return }
  if (stale()) return
  edit.value = null; eBusy.value = false
  toast.success(`${devText(d)} 已改，记得提交版本${Object.keys(eb).length ? '（用电配置已立即生效）' : ''}`)
}
// ---- 提交 ----
const submitGw = ref('')
const submitting = ref(false), note = ref(''), sBusy = ref(false), sErr = ref('')
async function submit() {
  if (sBusy.value) return
  sBusy.value = true; sErr.value = ''
  // 回包可能晚到：记下发起时的网关和当时页面上的那条提示，回来时不是同一个就不动页面
  const g = gid.value, n = notice.value
  try {
    if (submitGw.value && submitGw.value !== g) { sErr.value = '网关已切换，请重新打开提交'; return }
    const r = await api.submitGatewayConfig(g, note.value.trim())
    const here = g === gid.value       // 已经切到别的网关：那边的提交框、草稿和提示都不是这次提交的，只弹一条带网关编号的短提示
    toast.success(`${here ? '' : `${g}：`}${r.created ? `已提交第 ${r.seq} 版` : '内容和最新版本相同，没有新建版本'}`)
    if (!here) return
    submitting.value = false; note.value = ''; refresh()
    // 移出 / 移回后留在页面上的「还要提交版本」已经做完了，只剩下发
    if (n?.submit && notice.value === n) notice.value = { ...n, submit: false, lines: ['版本已提交，还要下发到网关才生效。', PUSH_HINT] }
  } catch (e) { if (g === gid.value) sErr.value = Array.isArray(e.detail) ? e.detail.join('；') : errText(e); else toast.error(`${g} 提交版本失败：${Array.isArray(e.detail) ? e.detail.join('；') : errText(e)}`) } finally { sBusy.value = false }
}
// ---- 两版差异 ----
const togglePick = (s) => { pick.value = pick.value.includes(s) ? pick.value.filter((x) => x !== s) : [...pick.value.slice(-1), s] }
let cSeq = 0
async function compare(a, b) {
  const g = gid.value, my = ++cSeq   // 固定发起时的网关；切网关或再点一次后，旧回包丢掉
  dBusy.value = true
  try {
    const [x, y] = await Promise.all([api.gatewayConfigAt(g, Math.min(a, b)), api.gatewayConfigAt(g, Math.max(a, b))])
    if (g !== gid.value || my !== cSeq) return
    diff.value = { a: x, b: y, rows: diffConfigs(x.content, y.content) }
  } catch (e) { if (g === gid.value && my === cSeq) toast.error(errText(e)) } finally { if (my === cSeq) dBusy.value = false }
}
const KIND = { added: ['新增', 'text-emerald-700 dark:text-emerald-400'], removed: ['删除', 'text-destructive'], changed: ['修改', 'text-amber-700 dark:text-amber-400'] }
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="devcfg">
    <p v-if="lead && !off" class="rounded-lg border border-dashed p-6 text-sm text-muted-foreground" data-testid="devcfg-lead">{{ LEAD_DEVCFG_NOTE }}</p>
    <p v-if="off" class="rounded-lg border border-dashed p-6 text-sm text-muted-foreground" data-testid="devcfg-off">项目设备配置功能还没在这个环境开启（PROJECT_DEVICE_CONFIG）。</p>
    <div v-else-if="err" class="flex flex-wrap items-center gap-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="devcfg-error">
      <span class="min-w-0 flex-1">加载失败：{{ err }}</span><Button size="sm" variant="outline" data-testid="devcfg-retry" @click="retry">重试</Button></div>
    <Skeleton v-else-if="!gws" class="h-40 w-full" />
    <p v-else-if="!gws.length && !lead" class="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">这个项目还没有网关。先在「网关」里登记网关，再来配设备。</p>
    <template v-else-if="gws.length">
      <div class="flex flex-wrap items-center gap-3">
        <Select v-if="gws.length > 1" v-model="gid"><SelectTrigger class="w-80 max-w-full" data-testid="pick-gateway"><SelectValue /></SelectTrigger>
          <SelectContent><SelectItem v-for="g in gws" :key="g.id" :value="g.id">{{ g.name }}<span class="ml-1 font-mono text-xs text-muted-foreground">{{ g.id }}</span></SelectItem></SelectContent></Select>
        <span v-else class="text-sm"><span class="font-medium">{{ gws[0].name }}</span><span class="ml-2 font-mono text-xs text-muted-foreground">{{ gws[0].id }}</span></span>
        <template v-if="cfg">
          <Badge v-if="yaml" variant="outline" class="gap-1 text-muted-foreground" data-testid="yaml-badge"><Lock class="size-3" />YAML 管理 · 只读</Badge>
          <Badge v-else-if="!cfg.draft.ok" variant="outline" class="gap-1.5"><span class="size-1.5 rounded-full bg-destructive" />草稿有 {{ cfg.draft.errors.length }} 个问题</Badge>
          <Badge v-else-if="dirty" variant="outline" class="gap-1.5" data-testid="draft-dirty"><span class="size-1.5 rounded-full bg-amber-500" />有未提交的变更</Badge>
          <Badge v-else variant="outline" class="gap-1.5 text-muted-foreground" data-testid="draft-clean"><span class="size-1.5 rounded-full bg-emerald-500" />与第 {{ cfg.latest?.seq }} 版一致</Badge>
        </template>
        <div v-if="editable" class="ml-auto flex gap-2">
          <Button variant="outline" data-testid="add-device" @click="adding = true"><Plus />添加设备</Button>
          <Button :disabled="!dirty || !cfg.draft.ok" data-testid="submit-version" @click="openSubmit"><FileCheck2 />提交版本</Button>
        </div>
      </div>
      <p v-if="yaml" class="rounded-md border bg-muted/40 px-4 py-3 text-sm text-muted-foreground" data-testid="yaml-note">这个网关的总线和设备由站点 YAML 管理，这里只能查看。要改，改 YAML 后在服务器上跑 <span class="font-mono">import-site</span>。</p>
      <ul v-if="cfg && !cfg.draft.ok" class="list-disc rounded-md border border-destructive/40 bg-destructive/5 py-2 pl-8 pr-4 text-sm text-destructive"><li v-for="e in cfg.draft.errors" :key="e">{{ e }}</li></ul>

      <section v-if="cfg" class="flex flex-wrap gap-2" aria-label="总线">
        <div v-for="b in cfg.buses" :key="b.code" class="min-w-0 rounded-md border px-3 py-2 text-sm">
          <div class="flex items-baseline gap-2"><span class="font-mono font-medium">{{ b.code }}</span><span class="text-xs text-muted-foreground">{{ DRIVER[b.driver] || b.driver }}</span></div>
          <div class="mt-0.5 truncate font-mono text-xs text-muted-foreground">{{ b.params.port || b.params.host }}{{ b.params.baudrate ? ` · ${b.params.baudrate}` : b.params.port && b.params.host ? `:${b.params.port}` : '' }} · {{ b.devices }} 台</div>
        </div>
      </section>

      <div v-if="notice" class="flex flex-col gap-2 rounded-md border bg-muted/40 px-4 py-3 text-sm" role="status" data-testid="devcfg-notice">
        <div class="flex items-start gap-2"><span class="min-w-0 flex-1 font-medium [overflow-wrap:anywhere]" data-testid="notice-title">{{ notice.title }}</span>
          <Button variant="ghost" size="icon" class="-my-1.5 -mr-2 size-10 shrink-0 text-muted-foreground" aria-label="关闭提示" data-testid="notice-close" @click="notice = null"><X /></Button></div>
        <p v-for="l in notice.lines" :key="l" class="text-muted-foreground [overflow-wrap:anywhere]">{{ l }}</p>
        <ul v-if="notice.errors.length" class="list-disc pl-5 text-destructive [overflow-wrap:anywhere]" data-testid="notice-errors"><li v-for="e in notice.errors" :key="e">{{ e }}</li></ul>
        <div v-if="notice.submit && editable && dirty && cfg?.draft.ok"><Button class="max-md:h-10 max-md:w-full" data-testid="notice-submit" @click="openSubmit"><FileCheck2 />提交版本</Button></div>
      </div>

      <section class="flex flex-col gap-2" data-testid="devcfg-device-section">
        <div class="flex flex-wrap items-center gap-2">
          <h3 class="w-full text-sm font-medium md:w-auto">设备</h3>
          <Input v-model="devs.filters.q" placeholder="位号或名称" class="h-10 w-full md:ml-auto md:h-8 md:w-48" aria-label="搜索设备" data-testid="devcfg-q" />
          <Select v-model="devs.filters.status"><SelectTrigger class="h-8 w-full max-md:h-10! md:w-28" aria-label="设备状态" data-testid="devcfg-status"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="active" class="max-md:min-h-10">在用</SelectItem><SelectItem value="retired" class="max-md:min-h-10">已移出</SelectItem></SelectContent></Select>
        </div>
        <!-- 手机：每台设备一张卡片，不用横向滚动 -->
        <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="devcfg-cards">
          <div v-for="d in devs.items" :key="d.id" class="flex flex-col gap-1.5 p-4 text-sm" :data-card="d.code" data-testid="devcfg-card">
            <div class="flex items-start justify-between gap-3"><span class="min-w-0 font-medium [overflow-wrap:anywhere]">{{ d.name }}</span>
              <Badge v-if="d.status === 'retired'" variant="outline" class="text-muted-foreground">已移出</Badge></div>
            <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
              <dt class="text-muted-foreground">位号</dt><dd class="break-all font-mono">{{ d.code }}</dd>
              <dt class="text-muted-foreground">资产编码</dt><dd class="min-w-0"><HardwareCode :device="d" /></dd>
              <dt class="text-muted-foreground">总线 · 地址</dt><dd class="break-all font-mono">{{ conn(d) }}</dd>
              <template v-if="sOn && d.spec_name"><dt class="text-muted-foreground">规格</dt><dd class="break-all font-mono">{{ d.spec_name }}</dd></template>
              <template v-if="ovCount(d.overrides)"><dt class="text-muted-foreground">覆盖</dt><dd class="tabular-nums">{{ ovCount(d.overrides) }} 项{{ d.overrides?.params?.ct_ratio != null ? ` · CT ${d.overrides.params.ct_ratio}（${CT_NOTE}）` : '' }}</dd></template>
            </dl>
            <Button v-if="d.spec_update" variant="outline" class="mt-1 h-10 w-full" data-testid="card-sync" @click="syncing = d"><RefreshCw />型号参数有更新，去核对</Button>
            <div v-if="canAct(d) || aliasOn" class="mt-1.5 flex flex-wrap gap-2">
              <template v-if="canAct(d) && d.status === 'active'">
                <Button variant="outline" class="h-10 flex-1" :disabled="eBusy" data-testid="card-edit" @click="openEdit(d)"><Settings2 />配置</Button>
                <Button v-if="sOn" variant="outline" class="h-10 flex-1" data-testid="card-replace" @click="replacing = d"><Replace />更换</Button>
                <Button variant="outline" class="h-10 flex-1 text-destructive hover:text-destructive" data-testid="card-remove" @click="removing = d"><CircleMinus />移出</Button>
              </template>
              <Button v-else-if="canAct(d)" variant="outline" class="h-10 flex-1" data-testid="card-restore" @click="restoring = d"><Undo2 />移回</Button>
              <Button v-if="aliasOn" variant="outline" class="h-10 min-w-0 flex-1" data-testid="card-alias" @click="aliasing = d"><Tags />别名</Button>
            </div>
          </div>
          <div v-if="devs.loaded && !devs.items.length" class="p-8 text-center text-sm text-muted-foreground">{{ devs.filters.status === 'retired' ? '没有移出的设备' : '这个网关下还没有设备' }}</div>
        </div>
        <div class="hidden overflow-x-auto rounded-lg border md:block">
          <Table data-testid="devcfg-devices">
            <TableHeader><TableRow><TableHead>位号</TableHead><TableHead>名称</TableHead><TableHead>资产编码</TableHead><TableHead>总线 · 地址</TableHead><TableHead>覆盖</TableHead><TableHead class="w-px" /></TableRow></TableHeader>
            <TableBody>
              <TableRow v-for="d in devs.items" :key="d.id" :data-code="d.code">
                <TableCell class="font-mono">{{ d.code }}</TableCell>
                <TableCell class="max-w-48"><div class="truncate">{{ d.name }}</div><div v-if="sOn && d.spec_name" class="truncate font-mono text-xs text-muted-foreground" :title="d.spec_name" data-testid="dev-spec">{{ d.spec_name }}</div>
                  <Button v-if="d.spec_update" size="sm" variant="outline" class="mt-1 h-6 px-2 text-xs" data-testid="sync-device" @click="syncing = d">型号参数有更新</Button></TableCell>
                <TableCell class="max-w-56 text-xs"><HardwareCode :device="d" /></TableCell>
                <TableCell class="whitespace-nowrap font-mono text-xs">{{ conn(d) }}</TableCell>
                <TableCell><span v-if="ovCount(d.overrides)" class="text-xs tabular-nums" data-testid="ov-count">{{ ovCount(d.overrides) }} 项{{ d.overrides?.params?.ct_ratio != null ? ` · CT ${d.overrides.params.ct_ratio}（${CT_NOTE}）` : '' }}</span><span v-else class="text-xs text-muted-foreground">—</span></TableCell>
                <TableCell><div v-if="canAct(d) || aliasOn" class="flex justify-end gap-1">
                  <template v-if="canAct(d) && d.status === 'active'">
                    <Button size="sm" variant="ghost" :disabled="eBusy" data-testid="edit-device" @click="openEdit(d)"><Settings2 />配置</Button>
                    <Button v-if="sOn" size="sm" variant="ghost" data-testid="replace-device" @click="replacing = d"><Replace />更换</Button>
                    <Button size="sm" variant="ghost" class="text-destructive hover:text-destructive" data-testid="remove-device" @click="removing = d"><CircleMinus />移出</Button>
                  </template>
                  <Button v-else-if="canAct(d)" size="sm" variant="ghost" data-testid="restore-device" @click="restoring = d"><Undo2 />移回</Button>
                  <Button v-if="aliasOn" size="sm" variant="ghost" data-testid="alias-device" @click="aliasing = d"><Tags />别名</Button>
                </div></TableCell>
              </TableRow>
              <TableRow v-if="devs.loaded && !devs.items.length"><TableCell colspan="6" class="py-8 text-center text-sm text-muted-foreground">{{ devs.filters.status === 'retired' ? '没有移出的设备' : '这个网关下还没有设备' }}</TableCell></TableRow>
            </TableBody>
          </Table>
        </div>
        <ListPager :list="devs" embedded />
      </section>

      <section class="flex flex-col gap-2" data-testid="versions">
        <div class="flex flex-wrap items-center gap-2">
          <h3 class="text-sm font-medium">配置版本</h3>
          <span class="text-xs text-muted-foreground">提交后到「网关状态」里下发</span>
          <Button size="sm" variant="outline" class="ml-auto" :disabled="pick.length !== 2 || dBusy" data-testid="compare" @click="compare(...pick)"><GitCompare />对比所选</Button>
        </div>
        <div class="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader><TableRow><TableHead class="w-px whitespace-nowrap text-xs" data-testid="pick-hint">勾两版对比</TableHead><TableHead>版本</TableHead><TableHead>哈希</TableHead><TableHead>说明</TableHead><TableHead>提交人</TableHead><TableHead>时间</TableHead></TableRow></TableHeader>
            <TableBody>
              <TableRow v-for="v in vers.items" :key="v.id" :data-seq="v.seq">
                <TableCell class="text-center"><Checkbox :model-value="pick.includes(v.seq)" :aria-label="`选第 ${v.seq} 版`" data-testid="ver-pick" @update:model-value="togglePick(v.seq)" /></TableCell>
                <TableCell class="whitespace-nowrap tabular-nums">第 {{ v.seq }} 版<Badge v-if="v.id === cfg?.latest?.id" class="ml-2" data-testid="ver-latest">最新</Badge></TableCell>
                <TableCell class="font-mono text-xs">{{ v.cfg_version }}</TableCell>
                <TableCell class="max-w-56 truncate">{{ v.note || '—' }}</TableCell>
                <TableCell class="whitespace-nowrap">{{ v.created_by || '—' }}</TableCell>
                <TableCell class="whitespace-nowrap tabular-nums text-muted-foreground">{{ day(v.created_at) }}</TableCell>
              </TableRow>
              <TableRow v-if="vers.loaded && !vers.items.length"><TableCell colspan="6" class="py-8 text-center text-sm text-muted-foreground">还没有提交过版本</TableCell></TableRow>
            </TableBody>
          </Table>
        </div>
        <ListPager :list="vers" embedded />
      </section>
    </template>

    <AddDeviceDialog v-if="cfg" v-model:open="adding" :project="project" :gateway="gid" :buses="cfg.buses" @saved="(d) => { toast.success(`${devText(d)} 已配入草稿`); refresh() }"
      @batch-saved="(n) => { toast.success(`${n} 台温控器已配入草稿`); refresh() }" />
    <DeviceRemoveDialog :device="removing" @close="removing = null" @done="onRemoved" @stale="devs.reload()" />
    <DeviceReplaceDialog v-if="sOn" :device="replacing" :project="project" @close="replacing = null" @done="onReplaced" @stale="refresh()" />
    <DeviceSpecSyncDialog v-if="sOn" :device="syncing" :editable="!!editable" @close="syncing = null" @done="onSynced" @stale="devs.reload()" />
    <DeviceAliasDialog v-if="aliasOn" :device="aliasing" :project-id="project.id" :editable="aliasEdit" @close="aliasing = null" />
    <DeviceRestoreDialog :device="restoring" :project="project" :gateway="curGw" :buses="cfg?.buses || []" @close="restoring = null" @done="onRestored" @stale="refresh()" />

    <Dialog :open="!!edit" :modal="false" @update:open="(o) => !o && !eBusy && (edit = null)">
      <DialogContent class="max-h-[92vh] overflow-y-auto sm:max-w-2xl" data-testid="override-dialog">
        <DialogHeader><DialogTitle>配置 {{ edit?.code }}</DialogTitle><DialogDescription>只存和点表不同的部分；改完要提交版本才生效。</DialogDescription></DialogHeader>
        <!-- 设备部分已保存（只差用电配置）时整块置灰：再点保存只重试用电配置，这里的改动不会被保存（评审 r1 必须修 1） -->
        <fieldset :disabled="devSaved || eBusy" class="flex min-w-0 flex-col gap-4 disabled:opacity-60" data-testid="edit-device-fields">
        <div class="grid gap-3 sm:grid-cols-3">
          <label v-for="f in eFields" :key="f.key" class="text-xs text-muted-foreground">{{ f.label }}<Uc100Slot v-if="f.slot" v-model="form.conn[f.key]" class="mt-1.5" /><Input v-else v-model="form.conn[f.key]" :type="f.type || 'text'" :class="['mt-1.5', f.type === 'number' ? 'tabular-nums' : 'font-mono']" :placeholder="f.placeholder"
            :data-testid="`edit-conn-${f.key}`" :aria-invalid="!!eConnErrs[f.key]" />
            <span v-if="eConnErrs[f.key]" class="mt-1 block text-destructive" :data-testid="`edit-conn-error-${f.key}`">{{ eConnErrs[f.key] }}</span></label>
          <div v-if="eCt" class="text-xs text-muted-foreground" data-testid="ct-readonly">CT 变比
            <div class="mt-1.5 flex h-9 items-center gap-2"><span class="tabular-nums text-foreground" data-testid="ct-value">{{ form.ct_ratio === '' ? '已清除（保存后生效）' : form.ct_ratio }}</span>
              <Button v-if="form.ct_ratio !== ''" variant="ghost" size="sm" data-testid="ct-clear" @click="form.ct_ratio = ''">清除</Button></div>
            <span class="mt-1 block" data-testid="ct-note">{{ CT_NOTE }}，只读</span></div>
          <label class="text-xs text-muted-foreground">字节序
            <Select v-model="form.byte_order"><SelectTrigger class="mt-1.5 w-full"><SelectValue placeholder="按点表" /></SelectTrigger>
              <SelectContent><SelectItem v-for="o in ['ABCD', 'CDAB', 'BADC', 'DCBA']" :key="o" :value="o">{{ o }}</SelectItem></SelectContent></Select></label>
        </div>
        <Skeleton v-if="eLoading && !eErr" class="h-24 w-full" data-testid="points-loading" />
        <div v-if="points.length" class="overflow-x-auto rounded-md border">
          <Table>
            <TableHeader><TableRow><TableHead class="sticky left-0 z-10 bg-background">测点</TableHead><TableHead>单位</TableHead><TableHead>点表倍率</TableHead><TableHead>覆盖倍率</TableHead><TableHead>断数周期 s</TableHead><TableHead>停采</TableHead></TableRow></TableHeader>
            <TableBody>
              <TableRow v-for="p in points" :key="p.key">
                <TableCell class="sticky left-0 z-10 bg-background font-mono text-xs">{{ p.key }}</TableCell><TableCell class="text-xs">{{ p.unit || '—' }}</TableCell>
                <TableCell class="tabular-nums text-xs text-muted-foreground">{{ p.scale ?? 1 }}</TableCell>
                <TableCell><Input v-model="form.points[p.key].scale" type="number" step="any" class="h-7 w-24 tabular-nums" /></TableCell>
                <TableCell><Input v-model="form.points[p.key].interval_s" type="number" min="1" class="h-7 w-20 tabular-nums" :placeholder="String(Math.max(p.expected_interval_s ?? 0, readEvery(eContent, p) ?? 0) || '')" :aria-label="`${p.key} 断数周期，秒`" :data-testid="`iv-${p.key}`" />
                  <span v-if="tooFast(eContent, p, form.points[p.key].interval_s)" class="mt-1 block text-xs text-[var(--ui-warning-ink)]" :data-testid="`iv-fast-${p.key}`">至少按 {{ readEvery(eContent, p) }} 秒算</span></TableCell>
                <TableCell><Checkbox v-model="form.points[p.key].disabled" :aria-label="`停采 ${p.key}`" :data-testid="`off-${p.key}`" /></TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </div>
        <p v-if="points.length" class="-mt-2 text-xs text-muted-foreground" data-testid="iv-note">断数周期：3 个周期没有新值就算断数（看板至少等 15 秒，告警至少等 60 秒），灰字是点表的。多久来一个新值由点表定，这里改不了；填得更小就按点表的算。</p>
        </fieldset>
        <section v-if="eForm" class="flex flex-col gap-2 border-t pt-3" data-testid="edit-energy">
          <h4 class="text-sm font-medium">用电配置 <span class="text-xs font-normal text-muted-foreground">立即生效，不用提交版本</span></h4>
          <EnergyFields v-model:form="eForm" :refs="eRefs" :orig="eMeter" :self-id="edit?.id" :disabled="eBusy" /></section>
        <p v-else-if="eNote" class="text-xs text-muted-foreground" data-testid="edit-energy-note">{{ eNote }}</p>
        <p v-if="eErr" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="override-error">{{ eErr }}</p>
        <DialogFooter><Button variant="ghost" :disabled="eBusy" data-testid="override-cancel" @click="edit = null">取消</Button><Button :disabled="eBusy || eLoading || eConnBad || (!!eForm && !!kwError(eForm.max_kw))" data-testid="override-save" @click="saveEdit">{{ devSaved ? '只重试用电配置' : '保存到草稿' }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <Dialog v-model:open="submitting" :modal="false">
      <DialogContent class="sm:max-w-md" data-testid="submit-dialog">
        <DialogHeader><DialogTitle>提交第 {{ (cfg?.latest?.seq || 0) + 1 }} 版</DialogTitle><DialogDescription>把 {{ gid }} 当前草稿落成不可变版本。这里只提交；提交后还要到「网关状态」里下发，网关才会用上。</DialogDescription></DialogHeader>
        <Input v-model="note" maxlength="200" placeholder="说明（选填），如：新增 2 号机电表" data-testid="submit-note" />
        <p v-if="sErr" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">{{ sErr }}</p>
        <DialogFooter><Button variant="ghost" @click="submitting = false">取消</Button><Button :disabled="sBusy" data-testid="submit-confirm" @click="submit">提交</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <Dialog :open="!!diff" :modal="false" @update:open="(o) => !o && (diff = null)">
      <DialogContent class="max-h-[92vh] overflow-y-auto sm:max-w-3xl" data-testid="diff-dialog">
        <DialogHeader><DialogTitle>第 {{ diff?.a.seq }} 版 → 第 {{ diff?.b.seq }} 版</DialogTitle>
          <DialogDescription><span class="font-mono">{{ diff?.a.cfg_version }}</span> → <span class="font-mono">{{ diff?.b.cfg_version }}</span> · {{ diff?.rows.length ? `${diff.rows.length} 处不同` : '内容相同' }}</DialogDescription></DialogHeader>
        <div v-if="diff?.rows.length" class="overflow-x-auto rounded-md border">
          <Table>
            <TableHeader><TableRow><TableHead>位置</TableHead><TableHead class="w-14" /><TableHead>第 {{ diff.a.seq }} 版</TableHead><TableHead>第 {{ diff.b.seq }} 版</TableHead></TableRow></TableHeader>
            <TableBody>
              <TableRow v-for="r in diff.rows" :key="r.path" data-testid="diff-row">
                <TableCell class="max-w-72 whitespace-normal break-all font-mono text-xs">{{ r.path }}</TableCell>
                <TableCell class="text-xs" :class="KIND[r.kind][1]">{{ KIND[r.kind][0] }}</TableCell>
                <TableCell class="max-w-48 whitespace-normal break-all font-mono text-xs text-muted-foreground">{{ r.from ?? '—' }}</TableCell>
                <TableCell class="max-w-48 whitespace-normal break-all font-mono text-xs">{{ r.to ?? '—' }}</TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </div>
      </DialogContent>
    </Dialog>
  </div>
</template>
