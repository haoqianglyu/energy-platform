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
import { DRIVER } from '../devcfg.js'

const open = defineModel('open', { type: Boolean, default: false })
const props = defineProps({ project: { type: Object, required: true }, gateway: { type: String, default: '' }, buses: { type: Array, default: () => [] } })
const emit = defineEmits(['saved'])

const mode = ref('library'), cats = ref([]), models = ref([]), assets = ref([])
const cat = ref(''), brand = ref(''), model = ref(''), asset = ref('')
const sn = ref(''), snMsg = ref(''), snBusy = ref(false), filling = ref(false)
const code = ref(''), name = ref(''), bus = ref(''), unit = ref(''), custSn = ref('')
const busy = ref(false), err = ref('')
const agentId = computed(() => props.project.agent?.id)

const brands = computed(() => {
  const m = new Map(); for (const x of models.value) m.set(String(x.brand_id), x.brand_name); return [...m].map(([id, n]) => ({ id, name: n }))
})
const modelOpts = computed(() => models.value.filter((x) => String(x.brand_id) === brand.value))
const chosen = computed(() => modelOpts.value.find((x) => String(x.id) === model.value))
const ready = computed(() => code.value.trim() && name.value.trim() && (mode.value === 'library' ? asset.value : model.value) && (!props.gateway || (bus.value && unit.value !== '')))

watch(open, async (o) => {
  if (!o) return
  [cat, brand, model, asset, sn, snMsg, code, name, unit, custSn, err].forEach((r) => (r.value = ''))
  bus.value = props.buses[0]?.code || ''
  if (!cats.value.length) cats.value = (await api.modelCategories().catch(() => [])).filter((c) => c.status !== 'disabled')
})
watch(cat, async (c) => { if (filling.value) return; brand.value = ''; models.value = c ? (await api.models({ category: c, page_size: 100 })).items : [] })
watch(brand, () => { if (!filling.value) model.value = '' })
watch([model, mode], async ([m]) => {
  if (!filling.value) asset.value = ''
  assets.value = m && mode.value === 'library' ? (await api.assets({ model_id: m, status: 'allocated', agent_id: agentId.value, page_size: 50 })).items : []
  if (chosen.value && !name.value) name.value = chosen.value.name
})

// SN 反查：只认已分配给本项目代理商的；查到就把四级都填上
async function lookup() {
  const k = sn.value.trim(); if (!k) return
  snBusy.value = true; snMsg.value = ''
  try {
    const r = (await api.assets({ q: k, agent_id: agentId.value, page_size: 5 })).items
    const a = r.find((x) => x.status === 'allocated')
    if (!a) { snMsg.value = r.length ? `找到 ${r[0].sn}，但状态不是「已分配」，不能配入` : '本代理商名下没有这个 SN'; return }
    filling.value = true
    cat.value = a.category.code
    models.value = (await api.models({ category: a.category.code, page_size: 100 })).items
    brand.value = String(a.brand.id); model.value = String(a.model.id)
    assets.value = (await api.assets({ model_id: a.model.id, status: 'allocated', agent_id: agentId.value, page_size: 50 })).items
    asset.value = String(a.id); name.value = name.value || a.model.name
    snMsg.value = `已定位：${a.category.name} · ${a.brand.name} · ${a.model.model_no}`
  } catch (e) { snMsg.value = errText(e) } finally { snBusy.value = false; setTimeout(() => (filling.value = false)) }
}

async function save() {
  busy.value = true; err.value = ''
  const body = { code: code.value.trim(), name: name.value.trim(), ...(props.gateway ? { gateway_id: props.gateway, bus: bus.value, conn: { unit_id: +unit.value } } : {}),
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

      <div class="grid gap-3 sm:grid-cols-2">
        <div><span :class="label">类别</span>
          <Select v-model="cat"><SelectTrigger class="w-full" data-testid="pick-cat"><SelectValue placeholder="选类别" /></SelectTrigger>
            <SelectContent><SelectItem v-for="c in cats" :key="c.code" :value="c.code">{{ c.name }}</SelectItem></SelectContent></Select></div>
        <div><span :class="label">品牌</span>
          <Select v-model="brand" :disabled="!cat"><SelectTrigger class="w-full" data-testid="pick-brand"><SelectValue :placeholder="cat && !brands.length ? '这个类别还没有型号' : '选品牌'" /></SelectTrigger>
            <SelectContent><SelectItem v-for="b in brands" :key="b.id" :value="b.id">{{ b.name }}</SelectItem></SelectContent></Select></div>
        <div><span :class="label">型号</span>
          <Select v-model="model" :disabled="!brand"><SelectTrigger class="w-full" data-testid="pick-model"><SelectValue placeholder="选型号" /></SelectTrigger>
            <SelectContent><SelectItem v-for="m in modelOpts" :key="m.id" :value="String(m.id)">{{ m.model_no }} · {{ m.name }}</SelectItem></SelectContent></Select></div>
        <div v-if="mode === 'library'"><span :class="label">具体设备（本代理商已分配）</span>
          <Select v-model="asset" :disabled="!model"><SelectTrigger class="w-full" data-testid="pick-asset"><SelectValue :placeholder="model && !assets.length ? '没有已分配的设备' : '选设备'" /></SelectTrigger>
            <SelectContent><SelectItem v-for="a in assets" :key="a.id" :value="String(a.id)"><span class="font-mono">{{ a.sn }}</span><span class="text-muted-foreground"> · {{ a.asset_code }}</span></SelectItem></SelectContent></Select></div>
        <div v-else><span :class="label">SN（选填）</span><Input v-model="custSn" class="font-mono" placeholder="铭牌上的 SN" /></div>
      </div>

      <div class="grid gap-3 border-t pt-4 sm:grid-cols-2">
        <div><span :class="label">位号</span><Input v-model="code" class="font-mono" placeholder="如 meter-c2" data-testid="dev-code" /></div>
        <div><span :class="label">名称</span><Input v-model="name" placeholder="如 2 号机电表" data-testid="dev-name" /></div>
        <template v-if="gateway">
          <div><span :class="label">总线（{{ gateway }}）</span>
            <Select v-model="bus"><SelectTrigger class="w-full" data-testid="pick-bus"><SelectValue placeholder="选总线" /></SelectTrigger>
              <SelectContent><SelectItem v-for="b in buses" :key="b.code" :value="b.code">{{ b.code }} · {{ DRIVER[b.driver] || b.driver }}</SelectItem></SelectContent></Select></div>
          <div><span :class="label">从站地址 unit_id</span><Input v-model="unit" type="number" min="1" max="247" class="tabular-nums" placeholder="1–247" data-testid="dev-unit" /></div>
        </template>
      </div>
      <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="add-error">{{ err }}</p>
      <DialogFooter>
        <Button variant="ghost" @click="open = false">取消</Button>
        <Button :disabled="!ready || busy" data-testid="add-save" @click="save">配入草稿</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
