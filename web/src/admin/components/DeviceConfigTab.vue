<script setup>
// 项目详情「设备配置」页签（二期第 8 段）：按网关看总线、设备草稿、点表覆盖，提交不可变版本、看两版差异。
// YAML 管理的网关整页只读；客户侧不显示本页签（接口 403）；PROJECT_DEVICE_CONFIG 关时接口 404，页内说明。
import { bjMinute } from '@/format.js'
import { ref, computed, watch } from 'vue'
import { Plus, FileCheck2, GitCompare, Lock, Settings2 } from '@lucide/vue'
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
import ListPager from '@/components/list/ListPager.vue'
import AddDeviceDialog from './AddDeviceDialog.vue'
import { api, errText } from '../api.js'
import { me } from '../me.js'
import { DRIVER, canEditDevcfg, diffConfigs, buildOverrides, ovCount, latestOnly, STALE, hasCt, CT_NOTE, connFields, connErrors, buildConn, devText } from '../devcfg.js'

const props = defineProps({ project: { type: Object, required: true } })
const gws = ref(null), gid = ref(''), cfg = ref(null), off = ref(false), err = ref('')
const yaml = computed(() => cfg.value?.config_source === 'yaml')
const editable = computed(() => canEditDevcfg(me.value) && cfg.value && !yaml.value)
const dirty = computed(() => cfg.value && cfg.value.draft.cfg_version !== cfg.value.latest?.cfg_version)
const empty = () => Promise.resolve({ items: [], page: 1, page_size: 10, total: 0 })
const devs = useServerList({ mode: 'page', pageSize: 10, filters: { gateway_id: '', status: 'active', q: '' }, debounce: { q: 300 },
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
  if (!gws.value.some((g) => g.id === gid.value)) gid.value = gws.value[0]?.id || ''
  else if (!cfg.value) loadCfg().then((ok) => { if (ok) { devs.filters.gateway_id = gid.value; vers.filters.gw = gid.value } })
}
watch(() => props.project.id, (sid) => loadGws(sid), { immediate: true })
// 加载失败可重试：网关列表没拿到就重拉列表，拿到了就只重拉当前网关的配置
const retry = () => loadGws()
const pick = ref([]), diff = ref(null), dBusy = ref(false)   // 两版差异的勾选；切网关要清掉
// 切网关：旧网关的设备列表、版本勾选、编辑 / 提交 / 添加弹窗立即清掉，不能在 B 的页面上改 A 的设备
watch(gid, async (g) => { cfg.value = null; pick.value = []; diff.value = null; cSeq++; dBusy.value = false; err.value = ''; edit.value = null; submitting.value = false; adding.value = false; eSeq++
  devs.filters.gateway_id = ''; vers.filters.gw = ''; if (!g) return; if (await loadCfg()) { devs.filters.gateway_id = g; vers.filters.gw = g } })
const refresh = async () => { await loadCfg(); devs.reload(); vers.reload() }
const conn = (d) => (d.bus ? `${d.bus} · ${d.conn?.unit_id != null ? `#${d.conn.unit_id}` : Object.values(d.conn || {}).join(' ')}` : '—')
const day = (t) => bjMinute(t)   // 配置版本时间：北京时间（接口是 UTC）

// ---- 添加 ----
const adding = ref(false)
// ---- 点表覆盖 ----
const edit = ref(null), points = ref([]), form = ref({}), eBusy = ref(false), eErr = ref(''), eLoading = ref(false), eContent = ref(null)
const busDriver = (d) => cfg.value?.buses?.find((b) => b.code === d?.bus)?.driver
// 地址字段按总线驱动给（Modbus unit_id / LoRaWAN dev_eui / 米家 host…），编辑侧和添加侧同一套校验，空值不让存
const eFields = computed(() => (edit.value?.bus ? connFields(busDriver(edit.value)) : []))
const eConnErrs = computed(() => (edit.value?.bus ? connErrors(busDriver(edit.value), form.value.conn) : {}))
const eConnBad = computed(() => Object.keys(eConnErrs.value).length > 0)
const eCt = computed(() => !!edit.value && hasCt(edit.value))
const fetchModel = latestOnly((id) => api.model(id))
let eSeq = 0   // 连开两台设备时，前一台的点表晚到不能填进后一台的表单
async function openEdit(d) {
  const my = ++eSeq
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
async function saveEdit() {
  if (eLoading.value || eConnBad.value) return
  eBusy.value = true; eErr.value = ''
  const d = edit.value, body = { overrides: buildOverrides(form.value, points.value, d.overrides, { ct: eCt.value }), ...(eFields.value.length ? { conn: buildConn(busDriver(d), form.value.conn) } : {}) }
  try { await api.updateConfigDevice(d.id, body); edit.value = null; toast.success(`${devText(d)} 已改，记得提交版本`); refresh() } catch (e) { eErr.value = errText(e) } finally { eBusy.value = false }
}
// ---- 提交 ----
const submitGw = ref('')
const submitting = ref(false), note = ref(''), sBusy = ref(false), sErr = ref('')
async function submit() {
  sBusy.value = true; sErr.value = ''
  try {
    const g = gid.value; if (submitGw.value && submitGw.value !== g) { sErr.value = '网关已切换，请重新打开提交'; return }
    const r = await api.submitGatewayConfig(g, note.value.trim())
    submitting.value = false; note.value = ''
    toast.success(r.created ? `已提交第 ${r.seq} 版` : '内容和最新版本相同，没有新建版本'); refresh()
  } catch (e) { sErr.value = Array.isArray(e.detail) ? e.detail.join('；') : errText(e) } finally { sBusy.value = false }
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
    <p v-if="off" class="rounded-lg border border-dashed p-6 text-sm text-muted-foreground" data-testid="devcfg-off">项目设备配置功能还没在这个环境开启（PROJECT_DEVICE_CONFIG）。</p>
    <div v-else-if="err" class="flex flex-wrap items-center gap-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="devcfg-error">
      <span class="min-w-0 flex-1">加载失败：{{ err }}</span><Button size="sm" variant="outline" data-testid="devcfg-retry" @click="retry">重试</Button></div>
    <Skeleton v-else-if="!gws" class="h-40 w-full" />
    <p v-else-if="!gws.length" class="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">这个项目还没有网关。先在「网关」里登记网关，再来配设备。</p>
    <template v-else>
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
          <Button :disabled="!dirty || !cfg.draft.ok" data-testid="submit-version" @click="submitGw = gid; submitting = true"><FileCheck2 />提交版本</Button>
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

      <section class="flex flex-col gap-2">
        <div class="flex flex-wrap items-center gap-2">
          <h3 class="text-sm font-medium">设备</h3>
          <Input v-model="devs.filters.q" placeholder="位号或名称" class="ml-auto h-8 w-48 max-w-full" aria-label="搜索设备" />
          <Select v-model="devs.filters.status"><SelectTrigger class="h-8 w-28"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="active">在用</SelectItem><SelectItem value="retired">已移出</SelectItem></SelectContent></Select>
        </div>
        <div class="overflow-x-auto rounded-lg border">
          <Table data-testid="devcfg-devices">
            <TableHeader><TableRow><TableHead>位号</TableHead><TableHead>名称</TableHead><TableHead>SN</TableHead><TableHead>总线 · 地址</TableHead><TableHead>覆盖</TableHead><TableHead class="w-px" /></TableRow></TableHeader>
            <TableBody>
              <TableRow v-for="d in devs.items" :key="d.id" :data-code="d.code">
                <TableCell class="font-mono">{{ d.code }}</TableCell>
                <TableCell class="max-w-48 truncate">{{ d.name }}</TableCell>
                <TableCell class="max-w-40 truncate font-mono text-xs text-muted-foreground">{{ d.sn || d.asset_code || '—' }}</TableCell>
                <TableCell class="whitespace-nowrap font-mono text-xs">{{ conn(d) }}</TableCell>
                <TableCell><span v-if="ovCount(d.overrides)" class="text-xs tabular-nums" data-testid="ov-count">{{ ovCount(d.overrides) }} 项{{ d.overrides?.params?.ct_ratio != null ? ` · CT ${d.overrides.params.ct_ratio}（${CT_NOTE}）` : '' }}</span><span v-else class="text-xs text-muted-foreground">—</span></TableCell>
                <TableCell><Button v-if="editable && d.status === 'active' && d.managed_by !== 'yaml'" size="sm" variant="ghost" data-testid="edit-device" @click="openEdit(d)"><Settings2 />配置</Button></TableCell>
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
          <span class="text-xs text-muted-foreground">下发在后续版本上线</span>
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

    <AddDeviceDialog v-if="cfg" v-model:open="adding" :project="project" :gateway="gid" :buses="cfg.buses" @saved="(d) => { toast.success(`${devText(d)} 已配入草稿`); refresh() }" />

    <Dialog :open="!!edit" :modal="false" @update:open="(o) => !o && (edit = null)">
      <DialogContent class="max-h-[92vh] overflow-y-auto sm:max-w-2xl" data-testid="override-dialog">
        <DialogHeader><DialogTitle>配置 {{ edit?.code }}</DialogTitle><DialogDescription>只存和点表不同的部分；改完要提交版本才生效。</DialogDescription></DialogHeader>
        <div class="grid gap-3 sm:grid-cols-3">
          <label v-for="f in eFields" :key="f.key" class="text-xs text-muted-foreground">{{ f.label }}<Input v-model="form.conn[f.key]" :type="f.type || 'text'" :class="['mt-1.5', f.type === 'number' ? 'tabular-nums' : 'font-mono']" :placeholder="f.placeholder"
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
            <TableHeader><TableRow><TableHead>测点</TableHead><TableHead>单位</TableHead><TableHead>点表倍率</TableHead><TableHead>覆盖倍率</TableHead><TableHead>周期 s</TableHead><TableHead>停采</TableHead></TableRow></TableHeader>
            <TableBody>
              <TableRow v-for="p in points" :key="p.key">
                <TableCell class="font-mono text-xs">{{ p.key }}</TableCell><TableCell class="text-xs">{{ p.unit || '—' }}</TableCell>
                <TableCell class="tabular-nums text-xs text-muted-foreground">{{ p.scale ?? 1 }}</TableCell>
                <TableCell><Input v-model="form.points[p.key].scale" type="number" step="any" class="h-7 w-24 tabular-nums" /></TableCell>
                <TableCell><Input v-model="form.points[p.key].interval_s" type="number" min="1" class="h-7 w-20 tabular-nums" /></TableCell>
                <TableCell><input v-model="form.points[p.key].disabled" type="checkbox" class="size-4 accent-primary" :aria-label="`停采 ${p.key}`" /></TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </div>
        <p v-if="eErr" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="override-error">{{ eErr }}</p>
        <DialogFooter><Button variant="ghost" @click="edit = null">取消</Button><Button :disabled="eBusy || eLoading || eConnBad" data-testid="override-save" @click="saveEdit">保存到草稿</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <Dialog v-model:open="submitting" :modal="false">
      <DialogContent class="sm:max-w-md" data-testid="submit-dialog">
        <DialogHeader><DialogTitle>提交第 {{ (cfg?.latest?.seq || 0) + 1 }} 版</DialogTitle><DialogDescription>把 {{ gid }} 当前草稿落成不可变版本。本期只提交，不下发到网关。</DialogDescription></DialogHeader>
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
