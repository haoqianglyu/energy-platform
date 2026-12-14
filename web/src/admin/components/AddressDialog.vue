<script setup>
// 修改项目地址（PATCH /api/admin/projects/{id}/address，开关 ADMIN_STATION_ADDRESS_EDIT）：平台管理员、本项目的服务商管理员。
// 只改这个项目（站）的地址和所在市，不改客户的地址。省市同登记表单（ApplicationDrawer）：输完地址（失焦）调后端解析，
// 没手动选过省市时把解析出的预先选上，用户可以改；解析逻辑只在后端。不用输站码确认，会记一条操作日志。
import { ref, reactive, computed, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import Combobox from '@/components/form/Combobox.vue'
import { api, errText } from '../api.js'
import { PROVINCES, cityLabel, provinceOf } from '../regions.js'

const props = defineProps({ open: Boolean, project: { type: Object, default: null } })
const emit = defineEmits(['update:open', 'saved'])
const f = reactive({ address: '', prov: '', city_code: '' }), city = reactive({ parsed: null, picked: false, auto: false })
const busy = ref(false), err = ref(''), tried = ref(false), held = ref(false)   // held：按地址自动改了市、这次没提交
let seq = 0, last = null, gen = 0   // last = { addr, p }：最近一次解析，提交时等它完；gen = 第几次打开（旧的保存回来不碰新开的对话框）
watch(() => props.open, (o) => {
  if (!o) return
  const c = props.project?.city_code || ''
  Object.assign(f, { address: props.project?.address || '', prov: c ? provinceOf(c) : '', city_code: c })
  Object.assign(city, { parsed: null, picked: false, auto: false }); seq++; gen++; last = null; held.value = false; err.value = ''; tried.value = false; busy.value = false
})
function resolveAddr() {
  const addr = f.address.trim()
  if (last?.addr === addr) return last.p
  const my = ++seq
  const p = (async () => {
    if (addr.length < 4) return
    let code = null
    try { code = await api.resolveCity(addr) } catch { return }   // 解析失败不拦，用户自己选
    if (my !== seq) return
    city.parsed = code
    if (code && !city.picked) { f.prov = provinceOf(code); f.city_code = code; city.auto = true }
  })()
  last = { addr, p }
  return p
}
const cities = computed(() => PROVINCES.find((p) => p.code === f.prov)?.cities || [])
const pickProv = () => { f.city_code = ''; city.picked = true; city.auto = false }
const pickCity = () => { city.picked = true; city.auto = false }
const errors = computed(() => {
  const e = {}, a = f.address.trim()
  if (!a) e.address = '请填写项目地址'
  else if (a.length < 4) e.address = '地址至少 4 个字'
  if (!f.city_code) e.city_code = f.prov ? '请选择市' : '请选择项目所在省市'
  return e
})
const changed = computed(() => f.address.trim() !== (props.project?.address || '') || f.city_code !== (props.project?.city_code || ''))
const mismatch = computed(() => !!(city.parsed && f.city_code && city.parsed !== f.city_code))
async function save() {
  tried.value = true; err.value = ''
  if (busy.value) return
  busy.value = true
  const my = gen
  try {
    const before = f.city_code
    if (!city.picked) await resolveAddr()
    if (my !== gen) return
    // 按地址自动改了所在市：这次先不提交，让用户看到「已按地址选上」再点保存（回车保存不经过失焦，Opus 审 #215）
    if (f.city_code !== before) { held.value = true; return }
    if (Object.keys(errors.value).length) return
    const p = await api.setAddress(props.project.id, f.address.trim(), f.city_code)
    if (my !== gen) return
    toast.success('项目地址已修改'); emit('saved', p); emit('update:open', false)
  } catch (e) { if (my === gen) err.value = /city_code/.test(e?.detail || '') ? '请在「所在省市」里重新选择项目所在市' : errText(e) } finally { if (my === gen) busy.value = false }
}
const lab = 'text-sm font-medium'
</script>

<template>
  <Dialog :open="open" @update:open="(o) => { if (o || !busy) emit('update:open', o) }">
    <DialogContent v-if="project" class="sm:max-w-lg" data-testid="address-dialog">
      <DialogHeader>
        <DialogTitle>修改项目地址</DialogTitle>
        <DialogDescription>只改「{{ project.name }}」这个项目的地址，客户「{{ project.tenant?.name }}」名下其他项目和登记单不受影响。修改会记一条操作日志。</DialogDescription>
      </DialogHeader>
      <form id="address-form" class="flex min-w-0 flex-col gap-4" novalidate @submit.prevent="save">
        <div class="flex min-w-0 flex-col gap-1.5" data-testid="addr-city-field">
          <span :class="lab">所在省市 <span class="text-destructive">*</span></span>
          <div class="grid min-w-0 grid-cols-2 gap-2">
            <Combobox v-model="f.prov" :options="PROVINCES.map((p) => ({ value: p.code, label: p.name }))" placeholder="省…" search-placeholder="搜索省份…" aria-label="省" class="max-sm:h-10" :disabled="busy" :invalid="tried && !!errors.city_code && !f.prov" data-testid="addr-prov" @change="pickProv" />
            <Combobox v-model="f.city_code" :options="cities.map((c) => ({ value: c.code, label: c.name }))" placeholder="市…" search-placeholder="搜索城市…" aria-label="市" class="max-sm:h-10" :disabled="busy || !f.prov" :invalid="tried && !!errors.city_code" data-testid="addr-city" @change="pickCity" />
          </div>
          <p v-if="tried && errors.city_code" class="text-sm text-destructive">{{ errors.city_code }}</p>
          <p v-else-if="mismatch" class="text-sm text-[var(--ui-warning-ink)]" data-testid="addr-city-mismatch">地址里看是{{ cityLabel(city.parsed) }}，和所选不一致。保存以所选为准。</p>
          <p v-else-if="city.auto" class="text-xs text-muted-foreground" data-testid="addr-city-auto">已按地址选上，不对可以改{{ held ? "；确认后再点「保存地址」" : "。" }}</p>
          <p v-else class="text-xs text-muted-foreground">改完地址会按地址自动选上；以这里选的为准。</p>
        </div>
        <div class="flex min-w-0 flex-col gap-1.5">
          <label for="addr-input" :class="lab">详细地址 <span class="text-destructive">*</span></label>
          <Input id="addr-input" v-model="f.address" maxlength="200" placeholder="区/县 + 街道门牌，如：惠山区堰新路 311 号" class="max-sm:h-10" data-testid="addr-input" :readonly="busy"
            :aria-invalid="(tried && !!errors.address) || undefined" @blur="resolveAddr()" />
          <p v-if="tried && errors.address" class="text-sm text-destructive">{{ errors.address }}</p>
        </div>
        <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert" data-testid="addr-error">{{ err }}</p>
      </form>
      <DialogFooter>
        <Button variant="outline" type="button" class="max-sm:h-10" :disabled="busy" data-testid="addr-cancel" @click="emit('update:open', false)">取消</Button>
        <Button type="submit" form="address-form" class="max-sm:h-10" :disabled="busy || !changed" data-testid="addr-save">{{ busy ? '保存中…' : '保存地址' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
