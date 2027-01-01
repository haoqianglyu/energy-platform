<script setup>
// 添加设备（二期第 8 段，P1-10 去 SN）：类别 → 品牌 → 型号 → 位号、名称、总线、地址。不用先在设备库入库：
// 主路径直接选型号（POST /api/admin/projects/{id}/config-devices 的 model: {model_id, ownership, sn?}），后端一步建台账、自动生成资产编码。
// 硬件归属：平台供货 / 客户自有。直营项目（项目的服务商是直营，agent.is_direct）默认客户自有，其他默认平台供货（产品决策 P1-09 第 7 条末尾）。
// 铭牌序列号选填。次要入口「从闲置硬件选」：把移出后闲置、已分配给本项目服务商的同型号硬件装回去（asset_id），直营项目没有这条路。
// 后端 422 / 409 就地显示。
// P1-14：选的类别是电表（legacy_kind = meter）且用电分类开着时，带用电配置字段；配入成功后再存用电配置，
// 这一步失败时设备已经配进草稿（列表照常刷新），对话框留着说清楚只差用电配置，可以重试或去「用电分类」页签补配。
// P2-02：开关 MODEL_SPEC 开时型号下面多一级「规格」（GET /api/admin/models/{id}/specs，服务商只拿到启用的）。只有一条（默认规格）时自动选上、
// 不显示；选了非默认规格才在 model 里带 spec_id（默认规格不带，请求和以前一样）。从闲置硬件装回不选规格（后端沿用台账上的）。开关关时没有这一级。
// P2-04a：公共部分（类别到地址）的模板抽到 DeviceBaseFields，状态和级联请求仍在这里。开关 CATEGORY_FORMS 开时按类别的表单族多一块：
// 电表 = 接线方式、互感器变比 + 用电配置（MeterFormFields），带协议设备 = 区域 + 电表提示（DeviceFormFields），多填的放进请求体的 form；
// P2-04b：温控器 = 房间（ThermostatFormFields），「一次加一层楼」按房号范围逐台调配入接口（runBatch，最多 50 台，能停、每间的结果都列出来，
// 没配上的可以重试）；传感器 = 接入方式 + 测的设备 / 区域（SensorFormFields），接在采集模块通道上的不带网关（gw = ''）。
// 开关关时（features 里没有 category_forms）和以前逐字相同，请求体不带 form。
import { ref, computed, watch, toRef, onBeforeUnmount } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { toast } from 'vue-sonner'
import { api, errText } from '../api.js'
import { latestOnly, STALE, connFields, connErrors, buildConn, isSplit, uc100On, DIALOG_TOUCH } from '../devcfg.js'
import EnergyFields from './EnergyFields.vue'
import DeviceBaseFields from './DeviceBaseFields.vue'
import MeterFormFields from './MeterFormFields.vue'
import DeviceFormFields from './DeviceFormFields.vue'
import ThermostatFormFields from './ThermostatFormFields.vue'
import SensorFormFields from './SensorFormFields.vue'
import { me } from '../me.js'
import { specOn } from '../models.js'
import { formsOn, blankFormFields, wiringOptions, formMissing, formBody, floorPlan, NO_GATEWAY } from '../categoryForms.js'
import { canSeeEnergy, useEnergyRefs, blankForm, meterBody, energyErr, kwError, withMultiTotal, DEV_CAP } from '../energy.js'

const open = defineModel('open', { type: Boolean, default: false })
const props = defineProps({ project: { type: Object, required: true }, gateway: { type: String, default: '' }, buses: { type: Array, default: () => [] } })
const emit = defineEmits(['saved', 'batch-saved'])

const MODEL_N = 100, ASSET_N = 50, SENSOR_DEV_N = 100
// idle = 从闲置硬件选（次要入口）；否则按型号新建
const idle = ref(false), cats = ref([]), models = ref([]), modelsTotal = ref(0), assets = ref([]), assetsTotal = ref(0), assetsLoaded = ref(false)
const cat = ref(''), brand = ref(''), model = ref(''), asset = ref(''), modelQ = ref(''), assetQ = ref('')
const specs = ref(null), spec = ref(''), specErr = ref('')   // specs = null：没在用规格（开关关、没选型号、从闲置硬件选）或还在取
const ownership = ref('platform'), sn = ref('')
const code = ref(''), name = ref(''), bus = ref(''), conn = ref({}), autoName = ref('')
const busy = ref(false), err = ref('')
const agentId = computed(() => props.project.agent?.id)
// 直营项目：后端每个项目都给 agent（没归属服务商的落在「刻度云直营」），按 is_direct 判，不按有没有 agent
const direct = computed(() => props.project.agent?.is_direct === true)
const defaultOwnership = () => (direct.value ? 'customer' : 'platform')
// 地址字段跟着总线驱动走：Modbus 要 unit_id、LoRaWAN 要 dev_eui、米家插座要 host（照 siteconf.check_conn）
// gw = 这台设备接的网关：接在采集模块通道上、挂在 LoRa 节点下的传感器不接网关（P2-04b），其余同对话框的网关
const gw = computed(() => (formKind.value === 'sensor' && NO_GATEWAY.includes(fm.value.access) ? '' : props.gateway))
const busDrv = computed(() => (gw.value ? props.buses.find((b) => b.code === bus.value)?.driver : null))
// 一个 UC100 接几块表（开关 UC100_SPLIT）：选的是 LoRa 总线、型号又有分表点表时多一项「接法」。分表点表后端不会自动配上，要带 profile_id。
// '' = 还没选；'plain' = 普通 LoRa 点表（照旧由后端取最新发布的）；其余 = 分表点表的版本 id
const profOpts = ref([]), prof = ref(''), profErr = ref('')
const split = computed(() => !!prof.value && prof.value !== 'plain')
const cFields = computed(() => connFields(busDrv.value, split.value))
const cErrs = computed(() => connErrors(busDrv.value, conn.value, split.value))
watch(bus, () => { conn.value = {} })

const brands = computed(() => {
  const m = new Map(); for (const x of models.value) m.set(String(x.brand_id), x.brand_name); return [...m].map(([id, n]) => ({ id, name: n }))
})
const modelOpts = computed(() => models.value.filter((x) => String(x.brand_id) === brand.value))
const chosen = computed(() => models.value.find((x) => String(x.id) === model.value))
const useSpec = computed(() => specOn(me.value) && !idle.value && !!model.value)
const chosenSpec = computed(() => specs.value?.find((x) => String(x.id) === spec.value) || null)
const showSpec = computed(() => useSpec.value && (!!specErr.value || (specs.value?.length || 0) > 1))
const modelsMore = computed(() => modelsTotal.value > models.value.length)
const assetsMore = computed(() => assetsTotal.value > assets.value.length)
// 还缺什么就地列出来，按钮灰着时不让人猜
const missing = computed(() => {
  const m = []
  if (!model.value) m.push('型号'); else if (idle.value && !asset.value) m.push('闲置硬件')
  else if (useSpec.value && !chosenSpec.value && (specErr.value || specs.value === null || specs.value.length)) m.push('规格')
  if (!code.value.trim()) m.push('位号'); if (!name.value.trim()) m.push('名称')
  if (gw.value && !bus.value) m.push('总线')
  if (profErr.value) m.push('点表'); else if (profOpts.value.length && !prof.value) m.push('接法')
  for (const f of cFields.value) if (cErrs.value[f.key]) m.push(f.key === 'unit_id' ? '从站地址（1–247）' : f.key === 'dev_eui' ? 'DevEUI（16 位十六进制）' : f.label)
  if (!batchOn.value) return [...m, ...formMissing(formKind.value, fm.value, rated.value)]
  // 每台的硬件不一样：一次加一层不从闲置硬件选、不填铭牌序列号（同一个值第二台起就重了）
  if (idle.value) m.push('按型号新建（一次加一层不能从闲置硬件选）'); else if (sn.value.trim()) m.push('铭牌序列号留空（一次加一层每台不同）')
  return [...m, ...(cFields.value.some((f) => f.key !== 'unit_id') ? ['这条总线的地址不能逐间顺延（一次加一层只支持 Modbus 总线）'] : plan.value.errs)]
})
const eRefs = useEnergyRefs(), eForm = ref(blankForm()), created = ref(null)   // created = 设备已配入、用电配置没存上
const isMeter = computed(() => canSeeEnergy(me.value) && cats.value.find((c) => c.code === cat.value)?.legacy_kind === 'meter')
// P2-04a：开关关时 formKind = null，下面这些都不起作用
const formKind = computed(() => (formsOn(me.value) && cats.value.find((c) => c.code === cat.value)?.form_kind) || null)
const fm = ref(blankFormFields()), rated = computed(() => chosen.value?.rated || {})
const showArea = computed(() => ['device', 'thermostat', 'sensor'].includes(formKind.value) && canSeeEnergy(me.value))   // 区域接口在用电分类开关后面
watch(() => isMeter.value || showArea.value, (m) => { if (m && eRefs.sid !== props.project.id) eRefs.load(props.project.id) })
// 传感器选测的设备：用电分类关着时区域那些接口拉不到，只拉本项目在用的设备（前 100 台；多了标 devCapped，下拉下面给按位号搜）
watch(() => formKind.value === 'sensor' && !showArea.value, async (s) => {
  if (!s || eRefs.sid === props.project.id) return
  const sid = (eRefs.sid = props.project.id), r = await api.configDevices(sid, { status: 'active', page: 1, page_size: SENSOR_DEV_N }).catch(() => ({ items: [] }))
  if (eRefs.sid === sid) { eRefs.devices = r.items; eRefs.devCapped = (r.total ?? 0) > r.items.length }
})
// 温控器「一次加一层楼」：batch = 输入，plan = 逐间的位号 / 名称 / 房间 / 地址和问题，run = 开始后每间的结果（有了就锁住上面的字段）
const blankBatch = () => ({ on: false, floor: '', from: '', to: '' })
const batch = ref(blankBatch()), run = ref(null), stopping = ref(false)
const batchOn = computed(() => formKind.value === 'thermostat' && batch.value.on)
const unitOk = computed(() => cFields.value.some((f) => f.key === 'unit_id') && !cErrs.value.unit_id)
const plan = computed(() => (batchOn.value ? floorPlan({ ...batch.value, areas: eRefs.areas, code: code.value.trim(), name: name.value.trim(), unit: unitOk.value ? conn.value.unit_id : null }) : { rows: [], errs: [] }))
const runLeft = computed(() => run.value?.filter((r) => r.st !== 'ok').length || 0)
// 没配上的全是位号 / 地址冲突这类（409 / 422）：重试结果不会变，「重试」降成次要按钮，主按钮是「关闭」（Opus r1 建议 1）
const runStuck = computed(() => !!runLeft.value && run.value.every((r) => r.st === 'ok' || (r.st === 'fail' && r.hard)))
watch(cat, () => { fm.value = blankFormFields(); batch.value = blankBatch() })
// 换型号：接线方式对不上新型号的相数就清掉，只有一种（单相）直接选上
watch(rated, (r) => { const o = wiringOptions(r); if (!o.includes(fm.value.wiring)) fm.value.wiring = o.length === 1 ? o[0] : '' })
const ready = computed(() => (!!run.value || !!created.value || !missing.value.length) && !(isMeter.value && kwError(eForm.value.max_kw)))

// 名称自动带出：用户没手改过（空，或还是上次自动填的）就跟着型号走
function autoFill(n) { if (!n) return; if (!name.value.trim() || name.value === autoName.value) name.value = n; autoName.value = n }

// 级联请求只认最新一次：换类别 / 型号 / 搜索词时旧响应丢弃
// 按型号新建只能用启用的；移出后闲置的硬件，型号停产了也能装回去
const fetchModels = latestOnly((category, q) => api.models({ category, status: idle.value ? 'active,retired' : 'active', ...(q ? { q } : {}), page_size: MODEL_N }))
let specSeq = 0   // 只认最新一次（失败也只认最新的，换了型号旧请求的报错不落到新型号上）
async function loadSpecs() {
  const my = ++specSeq
  specs.value = null; spec.value = ''; specErr.value = ''
  if (!useSpec.value) return
  try {
    const r = await api.specs(+model.value); if (my !== specSeq) return
    specs.value = r.filter((x) => x.status === 'active')   // 平台管理员拿到的含停用的：停用的不能配入，不列
    if (specs.value.length === 1) spec.value = String(specs.value[0].id)   // 只有一条（默认规格）：自动选上，不显示这一级
  } catch (e) { if (my === specSeq) specErr.value = errText(e) }
}
const fetchAssets = latestOnly((model_id, q) => api.assets({ model_id, status: 'allocated', agent_id: agentId.value, ...(q ? { q } : {}), page_size: ASSET_N }))
async function loadModels() {
  const c = cat.value; if (!c) { models.value = []; modelsTotal.value = 0; return }
  // 新请求在途时旧选项先清掉，不然能选到上一个类别的型号（只认最新回包管不到这段空窗）
  models.value = []; modelsTotal.value = 0
  const r = await fetchModels(c, modelQ.value.trim()); if (r === STALE) return
  models.value = r.items; modelsTotal.value = r.total ?? r.items.length
}
async function loadAssets() {
  const m = model.value; assets.value = []; assetsTotal.value = 0; assetsLoaded.value = false
  if (!m || !idle.value) return
  const r = await fetchAssets(+m, assetQ.value.trim()); if (r === STALE) return
  assets.value = r.items; assetsTotal.value = r.total ?? r.items.length; assetsLoaded.value = true
  if (!r.items.some((a) => String(a.id) === asset.value)) asset.value = ''   // 搜索后已选的不在结果里就清掉
}
let tq = 0
const debounced = (fn) => () => { clearTimeout(tq); tq = setTimeout(fn, 300) }

// 每打开一次一个序号：保存中不让关，万一关了（父组件改 open）晚到的结果也不落到下一次打开的表单上（评审 r1 必须修 2）
let openSeq = 0
let profSeq = 0   // 只认最新一次
watch(() => [open.value, uc100On(me.value) && busDrv.value === 'lorawan_ug65' && model.value], async ([o, mid]) => {
  const my = ++profSeq
  profOpts.value = []; prof.value = ''; profErr.value = ''
  if (!o || !mid) return
  try {
    const r = await api.model(+mid); if (my !== profSeq) return
    const live = (r.variants || []).map((v) => ({ v, p: (v.profiles || []).find((p) => p.status === 'published' && p.transport === 'lorawan') })).filter((x) => x.p)   // 每种用法最新的一版
    const sp = live.filter((x) => isSplit(x.p.content)); if (!sp.length) return
    profOpts.value = [...(sp.length < live.length ? [{ value: 'plain', label: '这台设备自己占一个 LoRa 节点' }] : []), ...sp.map((x) => ({ value: String(x.p.id), label: `一个 UC100 接多块表：${x.v.name}` }))]
    if (profOpts.value.length === 1) prof.value = profOpts.value[0].value
  } catch (e) { if (my === profSeq) profErr.value = errText(e) }
})
// 对话框整个被卸载（切网关、离开项目页）时 open 的 watch 来不及跑：也让序号失效，一次加一层的循环就停在当前这间（Opus r1 建议 2）
onBeforeUnmount(() => { openSeq++ })
watch(open, async (o) => {
  openSeq++
  // 关掉时一次加一层还有没配上的：对话框里的列表要没了，把位号留在提示里（Opus r1 建议 1）
  if (!o && run.value && runLeft.value) { const left = run.value.filter((r) => r.st !== 'ok').map((r) => r.code); toast.warning(`${left.length} 台温控器没配上：${left.slice(0, 8).join('、')}${left.length > 8 ? ` 等 ${left.length} 台` : ''}，请逐台改好后单独添加`) }
  if (!o) return
  busy.value = false;
  [cat, brand, model, asset, sn, code, name, err, modelQ, assetQ, autoName, spec, specErr].forEach((r) => (r.value = '')); specs.value = null
  idle.value = false; eForm.value = blankForm(); fm.value = blankFormFields(); batch.value = blankBatch(); run.value = null; created.value = null; eRefs.sid = null; ownership.value = defaultOwnership(); assets.value = []; assetsTotal.value = 0; assetsLoaded.value = false
  bus.value = props.buses[0]?.code || ''; conn.value = {}
  if (!cats.value.length) cats.value = (await api.modelCategories().catch(() => [])).filter((c) => c.status !== 'disabled')
})
watch(cat, () => { brand.value = ''; modelQ.value = ''; loadModels() })
watch(modelQ, debounced(loadModels))
// 两种选法能选的型号不一样：切换后重新拉，原来选的不在里面就清掉
watch(idle, async (v) => {
  if (!cat.value) return
  const my = openSeq; await loadModels(); if (my !== openSeq || v !== idle.value) return
  if (model.value && !chosen.value) model.value = ''
  if (brand.value && !modelOpts.value.length) brand.value = ''
})
watch(brand, () => { model.value = '' })
watch(model, () => { if (chosen.value) autoFill(chosen.value.name) })
watch([model, idle], () => { asset.value = ''; assetQ.value = ''; loadAssets() })
watch(() => [useSpec.value, model.value], () => loadSpecs())
watch(assetQ, debounced(loadAssets))

// ef = 点保存那一刻的用电字段（保存中字段只读；配入要等，不在回来后再读表单）（Codex r1 建议 1）
async function saveEnergy(d, my, ef) {
  const b = isMeter.value ? meterBody(ef, null) : {}
  if (!Object.keys(b).length) { open.value = false; return }
  try { await withMultiTotal((c) => api.updateEnergyMeter(props.project.id, d.id, c ? { ...b, confirm_multi_total: true } : b)); if (my === openSeq) open.value = false }
  catch (e) { if (my === openSeq) { created.value = d; err.value = `设备 ${d.code} 已配入草稿，设备部分不能再在这里改；用电配置没有保存：${energyErr(e)}。改好用电配置后点「只重试用电配置」，或关掉后到「用电分类」页签补配。` } }
}
// 配入请求体；o = 一次加一层时这一间的位号、名称、从站地址、房间
function bodyOf(o = null) {
  const cn = buildConn(busDrv.value, conn.value, split.value)
  const body = { code: o?.code ?? code.value.trim(), name: o?.name ?? name.value.trim(), ...(gw.value ? { gateway_id: gw.value, bus: bus.value, ...(cFields.value.length ? { conn: o?.unit_id != null ? { ...cn, unit_id: o.unit_id } : cn } : {}) } : {}),
    ...(idle.value ? { asset_id: +asset.value } : { model: { model_id: +model.value, ownership: ownership.value, ...(sn.value.trim() ? { sn: sn.value.trim() } : {}),
      ...(useSpec.value && chosenSpec.value && !chosenSpec.value.is_default ? { spec_id: chosenSpec.value.id } : {}) } }) }
  if (split.value) body.profile_id = +prof.value
  const fb = formBody(formKind.value, o ? { ...fm.value, area_id: o.area_id } : fm.value, rated.value); if (fb) body.form = fb
  return body
}
// 一次加一层：逐间调配入接口，一间失败照样往下配、原因记在这一间上；点「停止」后正在配的那间配完就停，后面的记「没配」。再点保存只配没配上的
// hard = 409 / 422（位号、地址冲突这类），重试结果不会变。重试时报「位号已存在」的可能是上次请求其实成功了、只是响应丢了，提示去列表里核对（Opus r1 细节 1）
async function runBatch(my) {
  const retry = !!run.value
  if (!run.value) run.value = plan.value.rows.map((r) => ({ ...r, st: 'wait', err: '', hard: false }))
  const todo = run.value.filter((r) => r.st !== 'ok'); todo.forEach((r) => { r.st = 'wait'; r.err = ''; r.hard = false })
  stopping.value = false; let n = 0
  for (const r of todo) {
    if (stopping.value || my !== openSeq) { r.st = 'stop'; continue }
    r.st = 'run'
    try { await api.assignDevice(props.project.id, bodyOf(r)); r.st = 'ok'; n++ } catch (e) {
      r.st = 'fail'; r.hard = [409, 422].includes(e?.status); r.err = errText(e) + (retry && e?.code === 'already_exists' ? '（上次可能其实已配入，请在设备列表里核对）' : '')
    }
  }
  if (n) emit('batch-saved', n)
  if (my !== openSeq) return
  busy.value = false
  const bad = run.value.filter((r) => r.st === 'fail').length, left = runLeft.value
  if (!left) open.value = false
  else err.value = `已配入 ${run.value.length - left} 台，${bad ? `${bad} 台失败` : ''}${bad && left > bad ? '，' : ''}${left > bad ? `${left - bad} 台停止后没配` : ''}（见上面的列表）。` + (runStuck.value
    ? '失败的都是位号或地址冲突，重试结果不会变：记下上面失败的房间，关掉对话框后逐台改好位号或地址再单独添加。'
    : '临时问题（如网络）可以点「重试没配上的」；位号、地址冲突这类，关掉对话框后单独添加这几台。')
}
async function save() {
  if (busy.value) return   // 配入中再点（按钮已灰；回车等别的入口）不再起第二个请求 / 第二轮批量
  const my = openSeq, ef = { ...eForm.value }
  busy.value = true; err.value = ''
  if (created.value) { await saveEnergy(created.value, my, ef); if (my === openSeq) busy.value = false; return }
  if (batchOn.value) return runBatch(my)
  const body = bodyOf()
  let d
  try { d = await api.assignDevice(props.project.id, body); emit('saved', d) } catch (e) { if (my === openSeq) { err.value = errText(e); busy.value = false } return }
  if (my !== openSeq) { if (isMeter.value && Object.keys(meterBody(ef, null)).length) toast.warning(`设备 ${d.code} 已配入草稿；用电配置没有保存（对话框被关掉了），请到「用电分类」页签补配`); return }   // 评审 r2 建议 2
  await saveEnergy(d, my, ef); if (my === openSeq) busy.value = false
}
// 公共部分的模板（DeviceBaseFields）读写的状态
const base = { cat, cats, brand, brands, model, modelOpts, modelQ, models, modelsMore, modelsTotal, showSpec, spec, specs, specErr, chosenSpec, loadSpecs, idle, ownership,
  direct, sn, asset, assets, assetsLoaded, assetsMore, assetsTotal, assetQ, code, name, gateway: gw, buses: toRef(props, 'buses'), bus, cFields, conn, cErrs, profOpts, prof, profErr }
</script>

<template>
  <Dialog :open="open" :modal="false" @update:open="(o) => !busy && (open = o)">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-xl', DIALOG_TOUCH]" data-testid="add-device-dialog">
      <DialogHeader>
        <DialogTitle>添加设备</DialogTitle>
        <DialogDescription>选到型号就能配入，平台自动建台账、生成资产编码。配入后进入草稿，提交版本才会生成新配置。</DialogDescription>
      </DialogHeader>

      <!-- 设备已配入、只差用电配置时设备部分整块置灰：再点只重试用电配置（评审 r1 必须修 1） -->
      <fieldset :disabled="!!created || busy || !!run" class="flex min-w-0 flex-col gap-4 disabled:opacity-60" data-testid="add-device-fields">
      <DeviceBaseFields :s="base" />
      <DeviceFormFields v-if="formKind === 'device'" v-model:area="fm.area_id" :refs="eRefs" :show-area="showArea" />
      <SensorFormFields v-else-if="formKind === 'sensor'" v-model:form="fm" :refs="eRefs" :show-area="showArea" :cap="showArea ? DEV_CAP : SENSOR_DEV_N" />
      </fieldset>
      <ThermostatFormFields v-if="formKind === 'thermostat'" v-model:form="fm" v-model:batch="batch" :refs="eRefs" :show-area="showArea" :rows="plan.rows" :run="run" :has-unit="unitOk" :disabled="busy || !!run" />
      <MeterFormFields v-else-if="formKind === 'meter'" v-model:form="fm" v-model:energy="eForm" :rated="rated" :refs="eRefs" :show-energy="isMeter" :disabled="!!created || busy" :busy="busy" />
      <section v-else-if="isMeter" class="flex flex-col gap-2 border-t pt-4" data-testid="add-energy">
        <h4 class="text-sm font-medium">用电配置 <span class="text-xs font-normal text-muted-foreground">选填，配入后立即生效</span></h4>
        <EnergyFields v-model:form="eForm" :refs="eRefs" :disabled="busy" /></section>
      <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive [overflow-wrap:anywhere]" data-testid="add-error">{{ err }}</p>
      <p v-if="!err && missing.length" class="text-xs text-muted-foreground" data-testid="add-missing">还差：{{ missing.join('、') }}</p>
      <DialogFooter>
        <Button :variant="runStuck ? 'default' : 'ghost'" class="max-md:h-10" :disabled="busy" data-testid="add-cancel" @click="open = false">{{ runStuck ? '关闭' : '取消' }}</Button>
        <Button v-if="run && busy" variant="outline" class="max-md:h-10" :disabled="stopping" data-testid="add-stop" @click="stopping = true">{{ stopping ? '停止中…' : '停止' }}</Button>
        <Button :variant="runStuck ? 'outline' : undefined" class="max-md:h-10" :disabled="!ready || busy" data-testid="add-save" @click="save">{{ created ? '只重试用电配置' : run ? (busy ? `配入中 ${run.length - runLeft}/${run.length}` : `重试没配上的 ${runLeft} 台`) : batchOn ? `配入 ${plan.rows.length} 台` : '配入草稿' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
