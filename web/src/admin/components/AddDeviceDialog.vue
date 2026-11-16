<script setup>
// 添加设备（二期第 8 段）：设备库里已分配给本项目代理商的设备，类别 → 品牌 → 型号 → 具体设备四级级联，或输 SN 反查；
// 也可一步登记客户原有设备（只选到型号，SN 选填）。提交 POST /api/admin/projects/{id}/config-devices，后端 422 / 409 就地显示。
import { ref, computed, watch } from 'vue'
import { Search } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api, errText } from '../api.js'
import { DRIVER, latestOnly, STALE, matchSn, connFields, connErrors, buildConn } from '../devcfg.js'

const open = defineModel('open', { type: Boolean, default: false })
const props = defineProps({ project: { type: Object, required: true }, gateway: { type: String, default: '' }, buses: { type: Array, default: () => [] } })
const emit = defineEmits(['saved'])

const MODEL_N = 100, ASSET_N = 50
const mode = ref('library'), cats = ref([]), models = ref([]), modelsTotal = ref(0), assets = ref([]), assetsTotal = ref(0)
const cat = ref(''), brand = ref(''), model = ref(''), asset = ref(''), modelQ = ref(''), assetQ = ref('')
const sn = ref(''), snMsg = ref(''), snBusy = ref(false), filling = ref(false), cands = ref([])
const code = ref(''), name = ref(''), bus = ref(''), conn = ref({}), custSn = ref(''), autoName = ref('')
const busy = ref(false), err = ref('')
const agentId = computed(() => props.project.agent?.id)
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
const modelsMore = computed(() => modelsTotal.value > models.value.length)
const assetsMore = computed(() => assetsTotal.value > assets.value.length)
// 还缺什么就地列出来，按钮灰着时不让人猜
const missing = computed(() => {
  const m = []
  if (mode.value === 'library' ? !asset.value : !model.value) m.push(mode.value === 'library' ? '具体设备' : '型号')
  if (!code.value.trim()) m.push('位号'); if (!name.value.trim()) m.push('名称')
  if (props.gateway && !bus.value) m.push('总线')
  for (const f of cFields.value) if (cErrs.value[f.key]) m.push(f.key === 'unit_id' ? '从站地址（1–247）' : f.key === 'dev_eui' ? 'DevEUI（16 位十六进制）' : f.label)
  return m
})
const ready = computed(() => !missing.value.length)

// 名称自动带出：用户没手改过（空，或还是上次自动填的）就跟着型号 / SN 反查走
function autoFill(n) { if (!n) return; if (!name.value.trim() || name.value === autoName.value) name.value = n; autoName.value = n }

// 级联请求只认最新一次：换类别 / 型号 / 搜索词时旧响应丢弃
const fetchModels = latestOnly((category, q) => api.models({ category, ...(q ? { q } : {}), page_size: MODEL_N }))
const fetchAssets = latestOnly((model_id, q) => api.assets({ model_id, status: 'allocated', agent_id: agentId.value, ...(q ? { q } : {}), page_size: ASSET_N }))
async function loadModels() {
  const c = cat.value; if (!c) { models.value = []; modelsTotal.value = 0; return }
  // 新请求在途时旧选项先清掉，不然能选到上一个类别的型号（只认最新回包管不到这段空窗）
  if (!filling.value) { models.value = []; modelsTotal.value = 0 }
  const r = await fetchModels(c, modelQ.value.trim()); if (r === STALE) return
  models.value = r.items; modelsTotal.value = r.total ?? r.items.length
}
async function loadAssets() {
  const m = model.value; if (!m || mode.value !== 'library') { assets.value = []; assetsTotal.value = 0; return }
  if (!filling.value) { assets.value = []; assetsTotal.value = 0; asset.value = '' }   // 换型号期间不能选到旧型号的实物
  const r = await fetchAssets(+m, assetQ.value.trim()); if (r === STALE) return
  assets.value = r.items; assetsTotal.value = r.total ?? r.items.length
}
let tq = 0
const debounced = (fn) => () => { clearTimeout(tq); tq = setTimeout(fn, 300) }

watch(open, async (o) => {
  if (!o) return
  [cat, brand, model, asset, sn, snMsg, code, name, custSn, err, modelQ, assetQ, autoName].forEach((r) => (r.value = '')); cands.value = []
  bus.value = props.buses[0]?.code || ''; conn.value = {}
  if (!cats.value.length) cats.value = (await api.modelCategories().catch(() => [])).filter((c) => c.status !== 'disabled')
})
watch(cat, () => { if (filling.value) return; brand.value = ''; modelQ.value = ''; loadModels() })
watch(modelQ, debounced(() => { if (!filling.value) loadModels() }))
watch(brand, () => { if (!filling.value) model.value = '' })
watch([model, mode], async () => {
  if (filling.value) return
  asset.value = ''; assetQ.value = ''
  if (chosen.value) autoFill(chosen.value.name)
  await loadAssets()
})
watch(assetQ, debounced(() => { if (!filling.value) loadAssets() }))

let fSeq = 0
async function fill(a) {
  const my = ++fSeq   // 回填整程隔离：后一次回填开始后，前一次的回包不再写状态、也不解除 filling
  filling.value = true; cands.value = []; asset.value = ''; assets.value = []; assetsTotal.value = 0   // 回填期间不能提交旧实物
  try {
    cat.value = a.category.code; modelQ.value = ''; assetQ.value = ''
    const ms = await fetchModels(a.category.code, ''); if (ms === STALE || my !== fSeq) return
    models.value = ms.items; modelsTotal.value = ms.total ?? ms.items.length
    if (!ms.items.some((x) => x.id === a.model.id)) models.value = [...ms.items, { id: a.model.id, brand_id: a.brand.id, brand_name: a.brand.name, model_no: a.model.model_no, name: a.model.name }]
    brand.value = String(a.brand.id); model.value = String(a.model.id)
    const as = await fetchAssets(a.model.id, ''); if (as === STALE || my !== fSeq) return
    assets.value = as.items.some((x) => x.id === a.id) ? as.items : [a, ...as.items]; assetsTotal.value = as.total ?? as.items.length
    asset.value = String(a.id); autoFill(a.model.name)
    snMsg.value = `已定位：${a.category.name} · ${a.brand.name} · ${a.model.model_no}`
  } finally { setTimeout(() => { if (my === fSeq) filling.value = false }) }
}

// SN 反查：只认已分配给本项目代理商的；SN / 资产编码精确匹配才自动填，否则列候选让人挑
async function lookup() {
  const k = sn.value.trim(); if (!k) return
  snBusy.value = true; snMsg.value = ''; cands.value = []
  try {
    const r = (await api.assets({ q: k, agent_id: agentId.value, page_size: 20 })).items
    const { hit, candidates } = matchSn(r, k)
    if (hit) { if (hit.status !== 'allocated') snMsg.value = `找到 ${hit.sn}，但状态不是「已分配」，不能配入`; else await fill(hit); return }
    if (!candidates.length) { snMsg.value = '本代理商名下没有这个 SN'; return }
    cands.value = candidates; snMsg.value = `没有完全一致的 SN，找到 ${candidates.length} 个相近的，点一个选用`
  } catch (e) { snMsg.value = errText(e) } finally { snBusy.value = false }
}

async function save() {
  busy.value = true; err.value = ''
  const body = { code: code.value.trim(), name: name.value.trim(), ...(props.gateway ? { gateway_id: props.gateway, bus: bus.value, ...(cFields.value.length ? { conn: buildConn(busDrv.value, conn.value) } : {}) } : {}),
    ...(mode.value === 'library' ? { asset_id: +asset.value } : { customer: { model_id: +model.value, sn: custSn.value.trim() || null } }) }
  try { const d = await api.assignDevice(props.project.id, body); emit('saved', d); open.value = false } catch (e) { err.value = errText(e) } finally { busy.value = false }
}
const label = 'mb-1.5 block text-xs text-muted-foreground'
</script>

<template>
  <Dialog v-model:open="open" :modal="false">
    <DialogContent class="max-h-[92vh] overflow-y-auto sm:max-w-xl" data-testid="add-device-dialog">
      <DialogHeader>
        <DialogTitle>添加设备</DialogTitle>
        <DialogDescription>配入后进入草稿，提交版本才会生成新配置。</DialogDescription>
      </DialogHeader>
      <Tabs v-model="mode"><TabsList class="w-full"><TabsTrigger value="library" class="flex-1" data-testid="mode-library">设备库</TabsTrigger><TabsTrigger value="customer" class="flex-1" data-testid="mode-customer">客户原有设备</TabsTrigger></TabsList></Tabs>

      <form v-if="mode === 'library'" class="flex gap-2" @submit.prevent="lookup">
        <Input v-model="sn" placeholder="输入 SN 反查" class="font-mono" aria-label="SN" data-testid="sn-input" />
        <Button type="submit" variant="outline" :disabled="snBusy || !sn.trim()" data-testid="sn-lookup"><Search />查找</Button>
      </form>
      <p v-if="snMsg" class="-mt-2 text-xs text-muted-foreground" data-testid="sn-msg">{{ snMsg }}</p>
      <ul v-if="cands.length" class="-mt-1 flex max-h-40 flex-col overflow-y-auto rounded-md border text-sm" data-testid="sn-cands">
        <li v-for="a in cands" :key="a.id"><button type="button" class="grid w-full grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-2 px-3 py-1.5 text-left hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50" :disabled="a.status !== 'allocated'" data-testid="sn-cand" @click="fill(a)">
          <span class="break-all font-mono text-xs">{{ a.sn }}</span><span class="text-xs text-muted-foreground">{{ a.status !== 'allocated' ? '未分配' : '' }}</span><span class="col-span-2 truncate text-xs text-muted-foreground">{{ a.model?.model_no }} · {{ a.asset_code }}</span></button></li>
      </ul>

      <div class="grid gap-3 sm:grid-cols-2">
        <div><span :class="label">类别</span>
          <Select v-model="cat"><SelectTrigger class="w-full" data-testid="pick-cat"><SelectValue placeholder="选类别" /></SelectTrigger>
            <SelectContent><SelectItem v-for="c in cats" :key="c.code" :value="c.code">{{ c.name }}</SelectItem></SelectContent></Select></div>
        <div><span :class="label">品牌</span>
          <Select v-model="brand" :disabled="!cat"><SelectTrigger class="w-full" data-testid="pick-brand"><SelectValue :placeholder="cat && !brands.length ? '这个类别还没有型号' : '选品牌'" /></SelectTrigger>
            <SelectContent><SelectItem v-for="b in brands" :key="b.id" :value="b.id">{{ b.name }}</SelectItem></SelectContent></Select></div>
        <div><span :class="label">型号</span>
          <Select v-model="model" :disabled="!brand"><SelectTrigger class="w-full" data-testid="pick-model"><SelectValue placeholder="选型号" /></SelectTrigger>
            <SelectContent><SelectItem v-for="m in modelOpts" :key="m.id" :value="String(m.id)">{{ m.model_no }} · {{ m.name }}</SelectItem></SelectContent></Select>
          <Input v-if="cat && (modelsMore || modelQ)" v-model="modelQ" class="mt-1.5 h-8 text-xs" placeholder="搜型号、名称、品牌" aria-label="搜索型号" data-testid="model-q" />
          <p v-if="modelsMore" class="mt-1 text-xs text-amber-700 dark:text-amber-400" data-testid="models-more">型号太多（共 {{ modelsTotal }} 个，只列前 {{ models.length }} 个），输入关键词缩小范围</p></div>
        <div v-if="mode === 'library'"><span :class="label">具体设备（本代理商已分配）</span>
          <Select v-model="asset" :disabled="!model"><SelectTrigger class="w-full" data-testid="pick-asset"><SelectValue :placeholder="model && !assets.length ? '没有已分配的设备' : '选设备'" /></SelectTrigger>
            <SelectContent><SelectItem v-for="a in assets" :key="a.id" :value="String(a.id)"><span class="font-mono">{{ a.sn }}</span><span class="text-muted-foreground"> · {{ a.asset_code }}</span></SelectItem></SelectContent></Select>
          <Input v-if="model && (assetsMore || assetQ)" v-model="assetQ" class="mt-1.5 h-8 font-mono text-xs" placeholder="搜 SN 或资产编码" aria-label="搜索设备" data-testid="asset-q" />
          <p v-if="assetsMore" class="mt-1 text-xs text-amber-700 dark:text-amber-400" data-testid="assets-more">设备太多（共 {{ assetsTotal }} 台，只列前 {{ assets.length }} 台），输入 SN 缩小范围</p></div>
        <div v-else><span :class="label">SN（选填）</span><Input v-model="custSn" class="font-mono" placeholder="铭牌上的 SN" /></div>
      </div>

      <div class="grid gap-3 border-t pt-4 sm:grid-cols-2">
        <div><span :class="label">位号</span><Input v-model="code" class="font-mono" placeholder="如 meter-c2" data-testid="dev-code" /></div>
        <div><span :class="label">名称</span><Input v-model="name" placeholder="如 2 号机电表" data-testid="dev-name" /></div>
        <template v-if="gateway">
          <div><span :class="label">总线（{{ gateway }}）</span>
            <Select v-model="bus"><SelectTrigger class="w-full" data-testid="pick-bus"><SelectValue placeholder="选总线" /></SelectTrigger>
              <SelectContent><SelectItem v-for="b in buses" :key="b.code" :value="b.code">{{ b.code }} · {{ DRIVER[b.driver] || b.driver }}</SelectItem></SelectContent></Select></div>
          <div v-for="f in cFields" :key="f.key"><span :class="label">{{ f.label }}</span>
            <Input v-model="conn[f.key]" :type="f.type || 'text'" :class="f.type === 'number' ? 'tabular-nums' : 'font-mono'" :placeholder="f.placeholder" :data-testid="f.key === 'unit_id' ? 'dev-unit' : `dev-conn-${f.key}`"
              :aria-invalid="conn[f.key] != null && conn[f.key] !== '' && !!cErrs[f.key]" />
            <span v-if="conn[f.key] != null && conn[f.key] !== '' && cErrs[f.key]" class="mt-1 block text-xs text-destructive">{{ cErrs[f.key] }}</span></div>
        </template>
      </div>
      <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="add-error">{{ err }}</p>
      <p v-if="!err && missing.length" class="text-xs text-muted-foreground" data-testid="add-missing">还差：{{ missing.join('、') }}</p>
      <DialogFooter>
        <Button variant="ghost" @click="open = false">取消</Button>
        <Button :disabled="!ready || busy || filling" data-testid="add-save" @click="save">配入草稿</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
