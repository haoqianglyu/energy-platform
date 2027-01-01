<script setup>
// 移回项目的对话框（P1-01）：POST /api/admin/config-devices/{id}/restore。接口没有 confirm 字段，二次确认放在这里
// （confirm_multi_total 是另一回事：移回总表、本项目已有在用总表时的多路进线确认，见 energy.js 的 withMultiTotal）。
// 移出时总线已清空，接网关的设备要重新选总线；地址预填移出前留着的，被占用时可改。
// 硬件（P1-10 对齐 P1-09 后端）：原硬件还能用就装回；报修、报废、项目换过服务商时后端按型号自动新建台账，不用选。
// 只有后端回 409 asset_unavailable（原硬件被收回入库或装到了别的设备上、找不到移出前的硬件记录）时才露出「换一台硬件」，
// 从本项目服务商名下已分配的同型号里选。客户自有设备不用选硬件，后端新建一条台账记录。
import { ref, computed, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '../api.js'
import { GW_STATUS } from '../ledger.js'
import { DRIVER, devText, addrText, connFields, connErrors, buildConn, restoreError, latestOnly, STALE, DIALOG_TOUCH } from '../devcfg.js'
import { withMultiTotal, multiAsk } from '../energy.js'
import { me } from '../me.js'
import { specOn } from '../models.js'
import SpecPick from './SpecPick.vue'
import Uc100Slot from './Uc100Slot.vue'

const props = defineProps({ device: { type: Object, default: null }, project: { type: Object, required: true },
  gateway: { type: Object, default: null }, buses: { type: Array, default: () => [] } })
const emit = defineEmits(['close', 'done', 'stale'])

const ASSET_N = 50
const spec = ref('')   // 换上的那台是哪个规格（开关 MODEL_SPEC）：不预选，按铭牌选
const needSpec = computed(() => specOn(me.value) && pick.value && !!asset.value)
const bus = ref(''), conn = ref({}), reason = ref(''), busy = ref(false), err = ref(''), addrBad = ref(false), gone = ref(false)
const pick = ref(false), asset = ref(''), assets = ref([]), assetsTotal = ref(0), assetQ = ref(''), assetErr = ref(''), assetsLoaded = ref(false)
// cur = 对话框里显示的那台设备：关的时候（props.device 变回 null）不清，退场动画那一下表单不会变空；下次打开再整个重置
const cur = ref(null)
const hasGw = computed(() => !!cur.value?.gateway_id)
const drv = computed(() => (hasGw.value ? props.buses.find((b) => b.code === bus.value)?.driver : null))
const split = computed(() => cur.value?.conn?.channel_start != null)   // 一个 UC100 接几块表里的一块
const fields = computed(() => connFields(drv.value, split.value))
const cErrs = computed(() => connErrors(drv.value, conn.value, split.value))
const oldAddr = computed(() => addrText(cur.value?.conn))
// 地址没动就不带 conn（后端沿用移出前留着的）；动了才整体替换
const newConn = computed(() => buildConn(drv.value, conn.value, split.value))
const connChanged = computed(() => {
  const a = cur.value?.conn || {}, b = newConn.value
  return [...new Set([...Object.keys(a), ...Object.keys(b)])].some((k) => String(a[k] ?? '') !== String(b[k] ?? ''))
})
let seq = 0
watch(() => props.device, (d) => {
  seq++                       // 关掉或换设备后，还在路上的回包不再写状态
  if (!d) return
  cur.value = d
  reason.value = ''; err.value = ''; busy.value = false; addrBad.value = false; gone.value = false
  pick.value = false; asset.value = ''; assets.value = []; assetsTotal.value = 0; assetQ.value = ''; assetErr.value = ''; assetsLoaded.value = false
  bus.value = d?.gateway_id && props.buses.length === 1 ? props.buses[0].code : ''
  prefill()
}, { immediate: true })
// 选了总线，地址按这条总线的驱动给字段，预填移出前留着的值
function prefill() { conn.value = Object.fromEntries(fields.value.map((f) => [f.key, cur.value?.conn?.[f.key] ?? ''])); addrBad.value = false }
watch(bus, prefill)

const fetchAssets = latestOnly((q) => api.assets({ model_id: cur.value.model_id, status: 'allocated', agent_id: props.project.agent?.id, ...(q ? { q } : {}), page_size: ASSET_N }))
async function loadAssets() {
  if (!cur.value?.model_id) { assetErr.value = '这台设备没有型号，选不了同型号的硬件，请联系平台处理。'; return }
  const my = seq
  assetErr.value = ''
  try {
    const r = await fetchAssets(assetQ.value.trim()); if (r === STALE || my !== seq) return
    assets.value = r.items; assetsTotal.value = r.total ?? r.items.length; assetsLoaded.value = true
    if (!r.items.some((a) => String(a.id) === asset.value)) asset.value = ''
  } catch { if (my === seq) assetErr.value = '硬件列表没加载出来，稍后再试。' }
}
let tq = 0
watch(assetQ, () => { clearTimeout(tq); tq = setTimeout(() => { if (pick.value) loadAssets() }, 300) })

const missing = computed(() => {
  const m = []
  if (hasGw.value && !bus.value) m.push('总线')
  for (const f of fields.value) if (cErrs.value[f.key]) m.push(cErrs.value[f.key])
  if (needSpec.value && !spec.value) m.push('规格')
  return m
})
const ready = computed(() => !!props.device && !missing.value.length && !busy.value && !gone.value)

async function submit() {
  if (!ready.value) return
  const d = props.device, my = seq
  const body = { ...(hasGw.value ? { bus: bus.value } : {}), ...(hasGw.value && fields.value.length && connChanged.value ? { conn: newConn.value } : {}),
    ...(pick.value && asset.value ? { asset_id: +asset.value, ...(needSpec.value && spec.value !== 'asset' ? { spec_id: +spec.value } : {}) } : {}), ...(reason.value.trim() ? { reason: reason.value.trim() } : {}) }
  busy.value = true; err.value = ''; addrBad.value = false
  try {
    // 移回的是总表、本项目已有在用总表时，后端 409 multi_total_confirm：弹确认框列出现有总表，确认后带 confirm_multi_total 重发
    const r = await withMultiTotal((c) => api.restoreConfigDevice(d.id, c ? { ...body, confirm_multi_total: true } : body))
    emit('done', { device: d, result: r })
  } catch (e) {
    const x = restoreError(e, 'asset_id' in body)
    if (x.refresh) emit('stale')
    if (my !== seq) return           // 等回包时对话框已经关了或换了设备
    err.value = x.text; addrBad.value = !!x.addr
    if (x.refresh) gone.value = true
    if (x.pickAsset) { pick.value = true; asset.value = ''; loadAssets() }
  } finally { if (my === seq) busy.value = false }
}
const label = 'text-sm'
const field = 'flex flex-col gap-1.5'
</script>

<template>
  <!-- 多路进线确认框（模态）打开时焦点移过去，这里会收到一次「点到外面」：问着的时候不关 -->
  <Dialog :open="!!device" :modal="false" @update:open="(o) => !o && !multiAsk.resolve && emit('close')">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-xl', DIALOG_TOUCH]" data-testid="restore-dialog">
      <DialogHeader>
        <DialogTitle class="pr-8 [overflow-wrap:anywhere]">把 {{ devText(cur) }} 移回项目</DialogTitle>
        <DialogDescription>移回后重新计入看板和告警评估。只改草稿，不提交版本、不下发。</DialogDescription>
      </DialogHeader>

      <dl v-if="hasGw" class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 rounded-md border bg-muted/40 px-3 py-2 text-sm" data-testid="restore-info">
        <dt class="text-muted-foreground">网关</dt>
        <dd class="[overflow-wrap:anywhere]">{{ gateway?.name }}<span class="ml-1 font-mono text-xs text-muted-foreground">{{ cur?.gateway_id }}</span><span v-if="GW_STATUS[gateway?.status]" class="ml-1 text-xs text-muted-foreground" data-testid="restore-gw-status">· {{ GW_STATUS[gateway.status] }}</span></dd>
        <template v-if="oldAddr"><dt class="text-muted-foreground">原地址</dt><dd class="break-all font-mono text-xs leading-5">{{ oldAddr }}</dd></template>
      </dl>

      <p v-if="cur?.spec_name" class="text-sm" data-testid="restore-spec"><span class="text-muted-foreground">规格</span> <span class="break-all font-mono text-xs">{{ cur.spec_name }}</span><span class="text-xs text-muted-foreground">　装回原硬件、自动新建台账都按它，额定值不变</span></p>
      <div class="grid gap-3 sm:grid-cols-2">
        <template v-if="hasGw">
          <div :class="field"><span :class="label">总线<span class="ml-1 text-xs text-muted-foreground">移出时已清空，要重新选</span></span>
            <Select v-model="bus"><SelectTrigger class="w-full max-md:h-10!" aria-label="总线" data-testid="restore-bus"><SelectValue placeholder="选总线" /></SelectTrigger>
              <SelectContent><SelectItem v-for="b in buses" :key="b.code" :value="b.code" class="max-md:min-h-10">{{ b.code }} · {{ DRIVER[b.driver] || b.driver }}</SelectItem></SelectContent></Select></div>
          <div v-for="f in fields" :key="f.key" :class="field"><label :class="label" :for="`restore-conn-${f.key}`">{{ f.label }}<span v-if="f.key === fields[0].key" class="ml-1 text-xs text-muted-foreground">被占用时改一个</span></label>
            <Uc100Slot v-if="f.slot" v-model="conn[f.key]" @update:model-value="addrBad = false" />
            <Input v-else :id="`restore-conn-${f.key}`" v-model="conn[f.key]" :type="f.type || 'text'" :class="['max-md:h-10', f.type === 'number' ? 'tabular-nums' : 'font-mono']" :placeholder="f.placeholder"
              :aria-invalid="!!cErrs[f.key] || (addrBad && f.required)" :data-testid="`restore-conn-${f.key}`" @update:model-value="addrBad = false" />
            <span v-if="cErrs[f.key]" class="text-xs text-destructive" :data-testid="`restore-conn-error-${f.key}`">{{ cErrs[f.key] }}</span></div>
        </template>
        <div v-if="pick" class="sm:col-span-2" :class="field" data-testid="restore-asset">
          <span :class="label">换一台硬件<span class="ml-1 text-xs text-muted-foreground">已分配给本项目服务商的同型号硬件</span></span>
          <Select v-model="asset" :disabled="!assets.length"><SelectTrigger class="w-full max-md:h-10!" aria-label="换一台硬件" data-testid="restore-pick-asset"><SelectValue :placeholder="assetsLoaded && !assets.length ? '没有可用的同型号硬件' : '选硬件'" /></SelectTrigger>
            <SelectContent><SelectItem v-for="a in assets" :key="a.id" :value="String(a.id)" class="max-md:min-h-10"><span class="font-mono">{{ a.sn }}</span><span class="text-muted-foreground"> · {{ a.asset_code }}</span></SelectItem></SelectContent></Select>
          <Input v-if="assetsTotal > assets.length || assetQ" v-model="assetQ" class="font-mono max-md:h-10" placeholder="搜 SN 或资产编码" aria-label="搜索硬件" data-testid="restore-asset-q" />
          <p v-if="assetErr" class="text-xs text-destructive" data-testid="restore-asset-error">{{ assetErr }}</p>
          <p v-else-if="assetsLoaded && !assets.length" class="text-xs text-muted-foreground" data-testid="restore-asset-empty">本项目服务商名下没有已分配的同型号硬件，请联系平台处理。</p>
          <p v-else class="text-xs text-muted-foreground">客户自有设备不用选硬件：不选，直接点「移回」。</p>
        </div>
        <SpecPick v-if="needSpec" v-model="spec" class="sm:col-span-2" :key="asset" :model-id="cur?.model_id ?? null" idle />
        <div class="sm:col-span-2" :class="field"><label :class="label" for="restore-reason">原因<span class="ml-1 text-xs text-muted-foreground">选填，记进操作日志和硬件履历</span></label>
          <Input id="restore-reason" v-model="reason" maxlength="200" placeholder="如：误移出" class="max-md:h-10" data-testid="restore-reason" /></div>
      </div>

      <ul class="flex list-disc flex-col gap-1.5 pl-5 text-sm text-muted-foreground" data-testid="restore-notes">
        <li>设备没在上数的话，下一轮告警评估（约 10 秒）就会报「测点无数据」并发通知，数据恢复后自己恢复。</li>
        <li>移出时关闭的告警不会重新打开；条件仍成立会新开一条。</li>
        <li v-if="hasGw">网关不会马上采这台设备：移回成功后会提示要不要「提交版本」并下发；要的话，下发前会一直报「测点无数据」。</li>
        <li>如果移出之后本站换过新模块（配入了有同名测点的新设备）：旧设备移回后，站级告警和诊断量按测点名取数，会指回这台旧设备；旧设备没接线的话，站级量就没有新数据。是这种情况就不要移回。</li>
        <li data-testid="restore-hw-note">硬件一般不用管：原硬件闲置就自动装回；原硬件报修、报废或项目换过服务商，会按型号自动新建一条台账记录。只有原硬件被收回入库或装到了别的设备上，才会让你选一台同型号的。客户自有设备原台账已报废，会新建一条台账记录。</li>
      </ul>

      <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive [overflow-wrap:anywhere]" data-testid="restore-error">{{ err }}</p>
      <p v-else-if="missing.length" class="text-xs text-muted-foreground" data-testid="restore-missing">还差：{{ missing.join('、') }}</p>
      <DialogFooter>
        <Button variant="outline" class="max-md:h-10" data-testid="restore-cancel" @click="emit('close')">{{ gone ? '关闭' : '取消' }}</Button>
        <Button class="max-md:h-10" :disabled="!ready" data-testid="restore-ok" @click="submit">{{ busy ? '处理中…' : '移回' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
