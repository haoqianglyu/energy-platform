<script setup>
// 添加设备（二期第 8 段，P1-10 去 SN）：类别 → 品牌 → 型号 → 位号、名称、总线、地址。不用先在设备库入库：
// 主路径直接选型号（POST /api/admin/projects/{id}/config-devices 的 model: {model_id, ownership, sn?}），后端一步建台账、自动生成资产编码。
// 硬件归属：平台供货 / 客户自有。直营项目（项目的代理商是直营，agent.is_direct）默认客户自有，其他默认平台供货（产品决策 P1-09 第 7 条末尾）。
// 铭牌序列号选填。次要入口「从闲置硬件选」：把移出后闲置、已分配给本项目代理商的同型号硬件装回去（asset_id），直营项目没有这条路。
// 后端 422 / 409 就地显示。
// P1-14：选的类别是电表（legacy_kind = meter）且用电分类开着时，带用电配置字段；配入成功后再存用电配置，
// 这一步失败时设备已经配进草稿（列表照常刷新），对话框留着说清楚只差用电配置，可以重试或去「用电分类」页签补配。
// P2-02：开关 MODEL_SPEC 开时型号下面多一级「规格」（GET /api/admin/models/{id}/specs，代理商只拿到启用的）。只有一条（默认规格）时自动选上、
// 不显示；选了非默认规格才在 model 里带 spec_id（默认规格不带，请求和以前一样）。从闲置硬件装回不选规格（后端沿用台账上的）。开关关时没有这一级。
import { ref, computed, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { toast } from 'vue-sonner'
import { api, errText } from '../api.js'
import { OWNERSHIP } from '../assets.js'
import { DRIVER, latestOnly, STALE, connFields, connErrors, buildConn, DIALOG_TOUCH } from '../devcfg.js'
import EnergyFields from './EnergyFields.vue'
import { me } from '../me.js'
import { specOn, ratedText } from '../models.js'
import { canSeeEnergy, useEnergyRefs, blankForm, meterBody, energyErr, kwError, withMultiTotal } from '../energy.js'

const open = defineModel('open', { type: Boolean, default: false })
const props = defineProps({ project: { type: Object, required: true }, gateway: { type: String, default: '' }, buses: { type: Array, default: () => [] } })
const emit = defineEmits(['saved'])

const MODEL_N = 100, ASSET_N = 50
// idle = 从闲置硬件选（次要入口）；否则按型号新建
const idle = ref(false), cats = ref([]), models = ref([]), modelsTotal = ref(0), assets = ref([]), assetsTotal = ref(0), assetsLoaded = ref(false)
const cat = ref(''), brand = ref(''), model = ref(''), asset = ref(''), modelQ = ref(''), assetQ = ref('')
const specs = ref(null), spec = ref(''), specErr = ref('')   // specs = null：没在用规格（开关关、没选型号、从闲置硬件选）或还在取
const ownership = ref('platform'), sn = ref('')
const code = ref(''), name = ref(''), bus = ref(''), conn = ref({}), autoName = ref('')
const busy = ref(false), err = ref('')
const agentId = computed(() => props.project.agent?.id)
// 直营项目：后端每个项目都给 agent（没归属代理商的落在「刻度云直营」），按 is_direct 判，不按有没有 agent
const direct = computed(() => props.project.agent?.is_direct === true)
const defaultOwnership = () => (direct.value ? 'customer' : 'platform')
// 地址字段跟着总线驱动走：Modbus 要 unit_id、LoRaWAN 要 dev_eui、米家插座要 host（照 siteconf.check_conn）
const busDrv = computed(() => (props.gateway ? props.buses.find((b) => b.code === bus.value)?.driver : null))
const cFields = computed(() => connFields(busDrv.value))
const cErrs = computed(() => connErrors(busDrv.value, conn.value))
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
  if (props.gateway && !bus.value) m.push('总线')
  for (const f of cFields.value) if (cErrs.value[f.key]) m.push(f.key === 'unit_id' ? '从站地址（1–247）' : f.key === 'dev_eui' ? 'DevEUI（16 位十六进制）' : f.label)
  return m
})
const eRefs = useEnergyRefs(), eForm = ref(blankForm()), created = ref(null)   // created = 设备已配入、用电配置没存上
const isMeter = computed(() => canSeeEnergy(me.value) && cats.value.find((c) => c.code === cat.value)?.legacy_kind === 'meter')
watch(isMeter, (m) => { if (m && eRefs.sid !== props.project.id) eRefs.load(props.project.id) })
const ready = computed(() => (!!created.value || !missing.value.length) && !(isMeter.value && kwError(eForm.value.max_kw)))

// 名称自动带出：用户没手改过（空，或还是上次自动填的）就跟着型号走
function autoFill(n) { if (!n) return; if (!name.value.trim() || name.value === autoName.value) name.value = n; autoName.value = n }

// 级联请求只认最新一次：换类别 / 型号 / 搜索词时旧响应丢弃
const fetchModels = latestOnly((category, q) => api.models({ category, ...(q ? { q } : {}), page_size: MODEL_N }))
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
watch(open, async (o) => {
  openSeq++
  if (!o) return
  busy.value = false;
  [cat, brand, model, asset, sn, code, name, err, modelQ, assetQ, autoName, spec, specErr].forEach((r) => (r.value = '')); specs.value = null
  idle.value = false; eForm.value = blankForm(); created.value = null; eRefs.sid = null; ownership.value = defaultOwnership(); assets.value = []; assetsTotal.value = 0; assetsLoaded.value = false
  bus.value = props.buses[0]?.code || ''; conn.value = {}
  if (!cats.value.length) cats.value = (await api.modelCategories().catch(() => [])).filter((c) => c.status !== 'disabled')
})
watch(cat, () => { brand.value = ''; modelQ.value = ''; loadModels() })
watch(modelQ, debounced(loadModels))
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
async function save() {
  const my = openSeq, ef = { ...eForm.value }
  busy.value = true; err.value = ''
  if (created.value) { await saveEnergy(created.value, my, ef); if (my === openSeq) busy.value = false; return }
  const body = { code: code.value.trim(), name: name.value.trim(), ...(props.gateway ? { gateway_id: props.gateway, bus: bus.value, ...(cFields.value.length ? { conn: buildConn(busDrv.value, conn.value) } : {}) } : {}),
    ...(idle.value ? { asset_id: +asset.value } : { model: { model_id: +model.value, ownership: ownership.value, ...(sn.value.trim() ? { sn: sn.value.trim() } : {}),
      ...(useSpec.value && chosenSpec.value && !chosenSpec.value.is_default ? { spec_id: chosenSpec.value.id } : {}) } }) }
  let d
  try { d = await api.assignDevice(props.project.id, body); emit('saved', d) } catch (e) { if (my === openSeq) { err.value = errText(e); busy.value = false } return }
  if (my !== openSeq) { if (isMeter.value && Object.keys(meterBody(ef, null)).length) toast.warning(`设备 ${d.code} 已配入草稿；用电配置没有保存（对话框被关掉了），请到「用电分类」页签补配`); return }   // 评审 r2 建议 2
  await saveEnergy(d, my, ef); if (my === openSeq) busy.value = false
}
const label = 'mb-1.5 block text-xs text-muted-foreground'
const OWN_HINT = { platform: '平台发的硬件，移出后回到闲置，可以再装回去', customer: '客户原有的硬件，移出即报废' }
</script>

<template>
  <Dialog :open="open" :modal="false" @update:open="(o) => !busy && (open = o)">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-xl', DIALOG_TOUCH]" data-testid="add-device-dialog">
      <DialogHeader>
        <DialogTitle>添加设备</DialogTitle>
        <DialogDescription>选到型号就能配入，平台自动建台账、生成资产编码。配入后进入草稿，提交版本才会生成新配置。</DialogDescription>
      </DialogHeader>

      <!-- 设备已配入、只差用电配置时设备部分整块置灰：再点只重试用电配置（评审 r1 必须修 1） -->
      <fieldset :disabled="!!created || busy" class="flex min-w-0 flex-col gap-4 disabled:opacity-60" data-testid="add-device-fields">
      <div class="grid gap-3 sm:grid-cols-2">
        <div><span :class="label">类别</span>
          <Select v-model="cat"><SelectTrigger class="w-full max-md:h-10!" aria-label="类别" data-testid="pick-cat"><SelectValue placeholder="选类别" /></SelectTrigger>
            <SelectContent><SelectItem v-for="c in cats" :key="c.code" :value="c.code" class="max-md:min-h-10">{{ c.name }}</SelectItem></SelectContent></Select></div>
        <div><span :class="label">品牌</span>
          <Select v-model="brand" :disabled="!cat"><SelectTrigger class="w-full max-md:h-10!" aria-label="品牌" data-testid="pick-brand"><SelectValue :placeholder="cat && !brands.length ? '这个类别还没有型号' : '选品牌'" /></SelectTrigger>
            <SelectContent><SelectItem v-for="b in brands" :key="b.id" :value="b.id" class="max-md:min-h-10">{{ b.name }}</SelectItem></SelectContent></Select></div>
        <div class="sm:col-span-2"><span :class="label">型号</span>
          <Select v-model="model" :disabled="!brand"><SelectTrigger class="w-full max-md:h-10!" aria-label="型号" data-testid="pick-model"><SelectValue placeholder="选型号" /></SelectTrigger>
            <SelectContent><SelectItem v-for="m in modelOpts" :key="m.id" :value="String(m.id)" class="max-md:min-h-10">{{ m.model_no }} · {{ m.name }}</SelectItem></SelectContent></Select>
          <Input v-if="cat && (modelsMore || modelQ)" v-model="modelQ" class="mt-1.5 h-8 text-xs max-md:h-10 max-md:text-base" placeholder="搜型号、名称、品牌" aria-label="搜索型号" data-testid="model-q" />
          <p v-if="modelsMore" class="mt-1 text-xs text-amber-700 dark:text-amber-400" data-testid="models-more">型号太多（共 {{ modelsTotal }} 个，只列前 {{ models.length }} 个），输入关键词缩小范围</p></div>
        <div v-if="showSpec" class="sm:col-span-2" data-testid="spec-pick"><span :class="label">规格</span>
          <Select v-model="spec" :disabled="!specs?.length"><SelectTrigger class="w-full max-md:h-10!" aria-label="规格" data-testid="pick-spec"><SelectValue :placeholder="specErr ? '规格没取到' : '选规格'" /></SelectTrigger>
            <SelectContent><SelectItem v-for="s in specs || []" :key="s.id" :value="String(s.id)" class="max-md:min-h-10"><span class="font-mono">{{ s.model_no }}</span><span v-if="s.is_default" class="text-muted-foreground">（默认）</span><span v-if="ratedText(s.rated)" class="text-muted-foreground"> · {{ ratedText(s.rated) }}</span></SelectItem></SelectContent></Select>
          <p v-if="specErr" class="mt-1 flex flex-wrap items-center gap-x-1 text-xs text-destructive" role="alert" data-testid="spec-err">规格没取到（{{ specErr }}）<Button type="button" variant="link" class="h-10 px-1 text-xs md:h-auto" data-testid="spec-retry" @click="loadSpecs()">重试</Button></p>
          <p v-else-if="chosenSpec && !chosenSpec.is_default && ratedText(chosenSpec.rated)" class="mt-1 text-xs text-muted-foreground [overflow-wrap:anywhere]" data-testid="spec-hint">额定参数会抄到这台设备：{{ ratedText(chosenSpec.rated) }}</p></div>

        <template v-if="!idle">
          <fieldset class="sm:col-span-2" data-testid="ownership"><legend :class="label">硬件归属</legend>
            <div class="flex flex-wrap gap-x-5">
              <!-- 原生单选藏起来（键盘、读屏照常），点的是整个标签：手机上 40px 高 -->
              <label v-for="k in ['platform', 'customer']" :key="k" class="flex min-h-10 cursor-pointer items-center gap-2 text-sm md:min-h-8">
                <input v-model="ownership" type="radio" name="add-ownership" :value="k" class="peer sr-only" :data-testid="`own-${k}`" />
                <span class="grid size-4 place-items-center rounded-full border border-input peer-checked:border-primary peer-focus-visible:ring-2 peer-focus-visible:ring-ring/50 after:size-2 after:rounded-full after:bg-primary after:opacity-0 peer-checked:after:opacity-100" aria-hidden="true" />{{ OWNERSHIP[k] }}</label>
            </div>
            <p class="mt-0.5 text-xs text-muted-foreground" data-testid="own-hint">{{ OWN_HINT[ownership] }}{{ direct && ownership === 'customer' ? '。直营项目默认客户自有' : '' }}</p>
          </fieldset>
          <div class="sm:col-span-2"><label :class="label" for="add-sn">铭牌序列号（选填）</label>
            <Input id="add-sn" v-model="sn" maxlength="100" class="font-mono max-md:h-10 max-md:text-base" placeholder="铭牌上的序列号，不填用资产编码" data-testid="dev-sn" /></div>
        </template>
        <div v-else class="sm:col-span-2" data-testid="idle-pick"><span :class="label">闲置硬件（本项目代理商名下、已分配的同型号）</span>
          <Select v-model="asset" :disabled="!model || !assets.length"><SelectTrigger class="w-full max-md:h-10!" aria-label="闲置硬件" data-testid="pick-asset"><SelectValue :placeholder="!model ? '先选型号' : assetsLoaded && !assets.length ? '没有闲置的同型号硬件' : '选硬件'" /></SelectTrigger>
            <SelectContent><SelectItem v-for="a in assets" :key="a.id" :value="String(a.id)" class="max-md:min-h-10"><span class="font-mono">{{ a.asset_code }}</span><span v-if="a.sn && a.sn !== a.asset_code" class="text-muted-foreground"> · {{ a.sn }}</span></SelectItem></SelectContent></Select>
          <Input v-if="model && (assetsMore || assetQ)" v-model="assetQ" class="mt-1.5 h-8 font-mono text-xs max-md:h-10 max-md:text-base" placeholder="搜资产编码或铭牌序列号" aria-label="搜索硬件" data-testid="asset-q" />
          <p v-if="assetsMore" class="mt-1 text-xs text-amber-700 dark:text-amber-400" data-testid="assets-more">硬件太多（共 {{ assetsTotal }} 台，只列前 {{ assets.length }} 台），输入资产编码缩小范围</p></div>
        <div v-if="!direct" class="sm:col-span-2 -mt-1">
          <Button type="button" variant="link" class="h-10 px-0 text-xs md:h-auto" data-testid="toggle-idle" @click="idle = !idle">{{ idle ? '不用闲置硬件，按型号新建' : '从闲置硬件选（把移出后闲置的硬件装回去）' }}</Button></div>
      </div>

      <div class="grid gap-3 border-t pt-4 sm:grid-cols-2">
        <div><span :class="label">位号</span><Input v-model="code" class="font-mono max-md:h-10 max-md:text-base" placeholder="如 meter-c2" aria-label="位号" data-testid="dev-code" /></div>
        <div><span :class="label">名称</span><Input v-model="name" class="max-md:h-10 max-md:text-base" placeholder="如 2 号机电表" aria-label="名称" data-testid="dev-name" /></div>
        <template v-if="gateway">
          <div><span :class="label">总线（{{ gateway }}）</span>
            <Select v-model="bus"><SelectTrigger class="w-full max-md:h-10!" aria-label="总线" data-testid="pick-bus"><SelectValue placeholder="选总线" /></SelectTrigger>
              <SelectContent><SelectItem v-for="b in buses" :key="b.code" :value="b.code" class="max-md:min-h-10">{{ b.code }} · {{ DRIVER[b.driver] || b.driver }}</SelectItem></SelectContent></Select></div>
          <div v-for="f in cFields" :key="f.key"><span :class="label">{{ f.label }}</span>
            <Input v-model="conn[f.key]" :type="f.type || 'text'" :class="['max-md:h-10 max-md:text-base', f.type === 'number' ? 'tabular-nums' : 'font-mono']" :placeholder="f.placeholder" :aria-label="f.label" :data-testid="f.key === 'unit_id' ? 'dev-unit' : `dev-conn-${f.key}`"
              :aria-invalid="conn[f.key] != null && conn[f.key] !== '' && !!cErrs[f.key]" />
            <span v-if="conn[f.key] != null && conn[f.key] !== '' && cErrs[f.key]" class="mt-1 block text-xs text-destructive">{{ cErrs[f.key] }}</span></div>
        </template>
      </div>
      </fieldset>
      <section v-if="isMeter" class="flex flex-col gap-2 border-t pt-4" data-testid="add-energy">
        <h4 class="text-sm font-medium">用电配置 <span class="text-xs font-normal text-muted-foreground">选填，配入后立即生效</span></h4>
        <EnergyFields v-model:form="eForm" :refs="eRefs" :disabled="busy" /></section>
      <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive [overflow-wrap:anywhere]" data-testid="add-error">{{ err }}</p>
      <p v-if="!err && missing.length" class="text-xs text-muted-foreground" data-testid="add-missing">还差：{{ missing.join('、') }}</p>
      <DialogFooter>
        <Button variant="ghost" class="max-md:h-10" :disabled="busy" data-testid="add-cancel" @click="open = false">取消</Button>
        <Button class="max-md:h-10" :disabled="!ready || busy" data-testid="add-save" @click="save">{{ created ? '只重试用电配置' : '配入草稿' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
