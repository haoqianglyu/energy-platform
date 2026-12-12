<script setup>
// 登记项目（右侧抽屉）。服务商管理员以自己的服务商提交；平台管理员要选服务商（可选直营）。
// POST /api/admin/applications。所在省市必填（P1-04）：输完地址（失焦）后调后端解析，把解析出的省市预先选上，用户可以改；
// 提交以所选为准，和地址不一致时后端记「所选与地址不一致」给审核人看（问题 21 建议 A）。解析逻辑只在后端，这里不复制。
// 提交后抽屉里直接显示「已提交，等待审核」和后端算出的标记（服务商只看到「与已有项目疑似重复」，不知道是哪个）。
import { ref, reactive, computed, watch, onBeforeUnmount } from 'vue'
import { toast } from 'vue-sonner'
import { Info, CircleCheck } from '@lucide/vue'
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import ProjectFlags from './ProjectFlags.vue'
import Combobox from '@/components/form/Combobox.vue'
import { api, errText } from '../api.js'
import { useAgentOptions } from '../agentOptions.js'
import { me } from '../me.js'
import { PROVINCES, cityLabel, provinceOf } from '../regions.js'
import { refreshPending } from '../pending.js'

const props = defineProps({ open: Boolean })
const emit = defineEmits(['update:open', 'submitted', 'view'])
const CREDIT_RE = /^[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}$/
const platform = computed(() => me.value?.caps?.projects?.scope === 'platform')
const blank = () => ({ agent_id: '', customer_name: '', credit_code: '', address: '', prov: '', city_code: '', project_name: '', station_type: '', contact_name: '', contact_phone: '', note: '' })
const f = reactive(blank()), touched = reactive({}), busy = ref(false), formErr = ref(''), submitted = ref(false), done = ref(null)
// 地址解析出的市：parsed = 当前地址的解析结果；picked = 用户自己动过省市（之后不再自动改，只提示不一致）；auto = 省市是按地址自动选上的
const city = reactive({ parsed: null, picked: false, auto: false }); let seq = 0, last = null   // last = { addr, p }：最近一次解析（进行中或已完成）
// 解析请求最多等这么久（不改全局 req）：超时按请求失败处理，提交不会一直「提交中」
const RESOLVE_TIMEOUT_MS = 5000
const RESOLVE_FAILED = '没能按地址自动识别省市，请手动选择后再提交'
const withTimeout = (p, ms) => new Promise((ok, no) => {
  const t = setTimeout(() => no(new Error('timeout')), ms)
  p.then((v) => { clearTimeout(t); ok(v) }, (e) => { clearTimeout(t); no(e) })
})
// 失焦和提交都调：同一地址只解析一次（返回同一个 promise，提交时就是等它完）；解析不出或请求失败 / 超时时，没手选过的话把自动选上的省市清掉让用户自己选。
// 返回 'ok' | 'none'（解析不出）| 'fail'（失败或超时）| 'stale'（期间地址变了或抽屉重开，结果丢掉）
function resolveAddr() {
  const addr = f.address.trim()
  if (last?.addr === addr) return last.p
  const my = ++seq
  const p = (async () => {
    let code = null, failed = false
    if (addr.length >= 4) try { code = await withTimeout(api.resolveCity(addr), RESOLVE_TIMEOUT_MS) } catch { failed = true; if (my === seq) last = null }   // 失败的下次（如提交时）再试
    if (my !== seq || addr !== f.address.trim()) { if (my === seq) last = null; return 'stale' }   // 期间又改了地址：丢掉旧结果；缓存是自己的也清掉，地址改回原样时重新解析
    city.parsed = code
    if (city.picked) return failed ? 'fail' : code ? 'ok' : 'none'
    if (code) { f.prov = provinceOf(code); f.city_code = code; city.auto = true }
    else { f.prov = ''; f.city_code = ''; city.auto = false }
    return failed ? 'fail' : code ? 'ok' : 'none'
  })()
  last = { addr, p }
  return p
}
const pickProv = () => { f.city_code = ''; city.picked = true; city.auto = false }
const pickCity = () => { city.picked = true; city.auto = false }
// epoch：抽屉重开 / 再登记一个时 +1，等待中的旧提交作废、busy 复位
let epoch = 0
// 提交中（等解析 + 提交请求）不让关抽屉，免得结果没人看到。等解析最多 5 秒×2；提交请求没有超时，最多锁 15 秒，
// 之后放开关闭（防请求卡住时关不掉），关掉后请求才返回的，结果用 toast 告诉用户
const CLOSE_LOCK_MS = 15000
const closeLocked = ref(false); let lockTimer
const unlock = () => { clearTimeout(lockTimer); closeLocked.value = false }
const onOpenChange = (v) => { if (v || !closeLocked.value) emit('update:open', v) }
const holdOpen = (e) => { if (closeLocked.value) e.preventDefault() }
// 提交中抽屉被卸载（如后退离开页面）：props.open 仍是 true、epoch 没变，靠这个标记让结果走 toast
let unmounted = false
onBeforeUnmount(() => { clearTimeout(lockTimer); unmounted = true })
const resetForm = () => { Object.assign(f, blank()); Object.assign(city, { parsed: null, picked: false, auto: false }); seq++; last = null; epoch++; busy.value = false; unlock() }
const cityMismatch = computed(() => !!(city.parsed && f.city_code && city.parsed !== f.city_code))
const ag = useAgentOptions({ status: 'active' })   // 服务商下拉远程搜索（列表分页规范第 7 项）
// 平台管理员拿到的是全部类型（含停用），登记只能选启用的
const activeOnly = (xs) => (xs || []).filter((t) => !t.status || t.status === 'active')
const agentOpts = ag.options(computed(() => f.agent_id), (a) => ({ value: a.id, label: a.name }))
watch(() => props.open, async (o) => {
  if (!o) return
  resetForm(); for (const k of Object.keys(touched)) delete touched[k]
  formErr.value = ''; submitted.value = false; done.value = null
  if (platform.value) ag.search('')
  typesErr.value = ''
  const my = epoch   // 加载期间抽屉又关了再开：旧的这次结果不写（以新一次为准）
  try { const ts = activeOnly(await api.stationTypes()); if (my !== epoch) return; types.value = ts; if (!f.station_type) f.station_type = ts[0]?.code || '' }
  catch (e) { if (my !== epoch) return; types.value ||= []; typesErr.value = `站房类型加载失败（${errText(e)}）` }
})
const cities = computed(() => PROVINCES.find((p) => p.code === f.prov)?.cities || [])
const errors = computed(() => {
  const e = {}, credit = f.credit_code.trim().toUpperCase(), phone = f.contact_phone.replace(/\s/g, '')
  if (!f.station_type) e.station_type = '请选择站房类型'
  if (platform.value && !f.agent_id) e.agent_id = '请选择服务商'
  if (!f.customer_name.trim()) e.customer_name = '请填写客户名称'
  if (credit && credit.length !== 18) e.credit_code = `应为 18 位，当前 ${credit.length} 位`
  else if (credit && !CREDIT_RE.test(credit)) e.credit_code = '只能是数字和大写字母（不含 I、O、Z、S、V）'
  if (!f.address.trim()) e.address = '请填写项目地址'
  if (!f.city_code) e.city_code = f.prov ? '请选择市' : '请选择项目所在省市'
  if (!f.project_name.trim()) e.project_name = '请填写项目名称'
  if (phone && !/^1\d{10}$/.test(phone)) e.contact_phone = '手机号应为 11 位，以 1 开头'
  return e
})
// 提交成功后的说明：按有哪些标记拼「A、B和C」
const doneChecks = computed(() => {
  const g = done.value?.flags || {}
  const xs = [g.cross_region && '负责区域', g.city_mismatch && '所选省市和地址是否一致', (g.duplicate_hint || g.duplicates?.length) && '是否已有同一客户的项目'].filter(Boolean)
  return xs.length > 1 ? `${xs.slice(0, -1).join('、')}和${xs.at(-1)}` : xs[0] || ''
})
const show = (k) => (touched[k] || submitted.value ? errors.value[k] : '')
const blur = (k) => { touched[k] = true }
async function submit() {
  if (busy.value) return
  submitted.value = true; formErr.value = ''
  busy.value = true; closeLocked.value = true
  const my = epoch
  const gone = () => my !== epoch || !props.open || unmounted   // 抽屉已关 / 重开 / 卸载：提交结果用 toast 说（全局 3.5 秒太短，单独加长）
  try {
    // 省市是自动选上的：按当前地址的市提交（失焦刚发出的解析等它完；没解析过的现在解析）。
    // 等待期间地址框只读、省市下拉禁用；兜底：等完地址变了就按新地址再解析一次，还变就不提交
    if (!city.picked) {
      let r, addr
      for (let i = 0; i < 2; i++) {
        addr = f.address.trim(); r = await resolveAddr()
        if (my !== epoch) return
        if (city.picked || (r !== 'stale' && addr === f.address.trim())) break
      }
      if (!city.picked && (r === 'stale' || addr !== f.address.trim())) { formErr.value = '地址在识别省市时改过了，请确认省市后再提交'; return }
      if (!city.picked && r === 'fail') { formErr.value = RESOLVE_FAILED; touched.city_code = true; return }
    }
    if (Object.keys(errors.value).length) return
    const b = { customer_name: f.customer_name.trim(), credit_code: f.credit_code.trim().toUpperCase() || null, address: f.address.trim(), city_code: f.city_code,
      project_name: f.project_name.trim(), station_type: f.station_type, contact_name: f.contact_name.trim() || null, contact_phone: f.contact_phone.replace(/\s/g, '') || null, note: f.note.trim() || null }
    if (platform.value) b.agent_id = +f.agent_id
    clearTimeout(lockTimer); lockTimer = setTimeout(() => { if (my === epoch) closeLocked.value = false }, CLOSE_LOCK_MS)
    const res = await api.submitApplication(b); emit('submitted', res); refreshPending()
    // 等待期间抽屉重开过：已提交成功（列表照常刷新），但不把结果盖到新表单上。
    // 只是关着（epoch 没变）时照样写 done / 下面的 formErr，用户看不到，下次打开时 watch 里 resetForm 复位
    if (my === epoch) done.value = res
    if (gone()) toast.success(`登记已提交，等待审核：${res.customer_name} / ${res.project_name}`, { duration: 8000 })
  } catch (e) {
    if (gone()) toast.error(`登记没有提交成功（${errText(e)}），请重新登记`, { duration: Infinity, closeButton: true })   // 失败的不自动消失
    if (my !== epoch) return
    formErr.value = /city_code/.test(e?.detail || '') ? '请在「所在省市」里重新选择项目所在市' : errText(e)
    if (e?.code === 'station_type_disabled') {   // 类型刚被停用：重取可选类型、改选，其余字段保留
      let ts = types.value
      try { ts = activeOnly(await api.stationTypes()) } catch { /* 保留旧列表 */ }
      if (my !== epoch) return   // 刷新期间抽屉重开（15 秒后已能关）：不改新表单的类型和错误
      types.value = ts
      if (!types.value?.some((t) => t.code === f.station_type)) f.station_type = types.value?.[0]?.code || ''
      formErr.value = '所选站房类型已停用，可选类型已刷新，请重选后再提交'
    }
    if (/city_code/.test(e?.detail || '')) touched.city_code = true
  } finally { if (my === epoch) { busy.value = false; unlock() } }
}
const field = 'flex flex-col gap-1.5', lab = 'text-sm font-medium', req = 'text-destructive'
const sel = 'h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-invalid:border-destructive dark:bg-input/[0.13]'
// 站房类型从字典读（P7）：只列启用的，按排序；默认选第一个
const types = ref(null), typesErr = ref('')
const TYPES = computed(() => (types.value || []).map((t) => [t.code, t.name]))
</script>

<template>
  <Sheet :open="open" @update:open="onOpenChange">
    <SheetContent class="flex w-full flex-col gap-0 p-0 sm:max-w-lg" data-testid="application-drawer" :close-disabled="closeLocked"
      close-class="max-sm:top-2 max-sm:right-2 max-sm:flex max-sm:size-10 max-sm:items-center max-sm:justify-center" @escape-key-down="holdOpen" @interact-outside="holdOpen">
      <SheetHeader class="border-b px-6 py-4 max-sm:pr-14">
        <SheetTitle>登记项目</SheetTitle>
        <SheetDescription>提交后由平台审核；通过后系统建好客户和项目，再给客户开账号。</SheetDescription>
      </SheetHeader>

      <div v-if="done" class="flex flex-1 flex-col gap-5 overflow-y-auto px-6 py-8" data-testid="application-done">
        <div class="flex items-start gap-3">
          <CircleCheck class="mt-0.5 size-6 shrink-0 text-[var(--ui-success)]" />
          <div>
            <div class="text-lg font-semibold">已提交，等待审核</div>
            <p class="mt-1 text-sm text-muted-foreground">{{ done.customer_name }} / {{ done.project_name }}，所在 {{ cityLabel(done.city_code) }}。审核结果会出现在「我的登记」里。</p>
          </div>
        </div>
        <div v-if="done.flags.cross_region || done.flags.city_mismatch || done.flags.duplicate_hint || done.flags.duplicates?.length" class="rounded-lg border border-[var(--ui-warning)]/40 bg-[var(--ui-warning)]/8 px-4 py-3 text-sm">
          <ProjectFlags :flags="done.flags" />
          <p class="mt-2 text-muted-foreground" data-testid="application-done-note">只是提示，不影响提交。平台审核时会核对{{ doneChecks }}。</p>
        </div>
      </div>

      <form v-else id="application-form" class="flex flex-1 flex-col gap-5 overflow-y-auto px-6 py-5" novalidate @submit.prevent="submit">
        <div v-if="platform" :class="field">
          <label for="ap-agent" :class="lab">服务商 <span :class="req">*</span></label>
          <Combobox id="ap-agent" v-model="f.agent_id" :options="agentOpts" placeholder="选择服务商…" search-placeholder="搜索服务商…" empty="没有匹配的服务商" :invalid="!!show('agent_id')" remote data-testid="ap-agent" @search="ag.search" @blur="blur('agent_id')" />
          <p v-if="show('agent_id')" class="text-sm text-destructive">{{ show('agent_id') }}</p>
        </div>
        <div class="flex items-center gap-3 text-sm font-medium">客户<span class="h-px flex-1 bg-border" /></div>
        <div :class="field">
          <label for="ap-customer" :class="lab">客户名称 <span :class="req">*</span></label>
          <Input id="ap-customer" v-model="f.customer_name" placeholder="营业执照上的全称" data-testid="ap-customer" :aria-invalid="!!show('customer_name') || undefined" @blur="blur('customer_name')" />
          <p v-if="show('customer_name')" class="text-sm text-destructive">{{ show('customer_name') }}</p>
        </div>
        <div :class="field">
          <label for="ap-credit" :class="lab">统一社会信用代码</label>
          <Input id="ap-credit" v-model="f.credit_code" class="font-mono uppercase" maxlength="18" data-testid="ap-credit" :aria-invalid="!!show('credit_code') || undefined" @blur="blur('credit_code')" />
          <p v-if="show('credit_code')" class="text-sm text-destructive">{{ show('credit_code') }}</p>
          <p v-else class="text-xs text-muted-foreground">填了能更准地判断是不是已有客户。</p>
        </div>
        <div :class="field">
          <label for="ap-address" :class="lab">项目地址 <span :class="req">*</span></label>
          <Input id="ap-address" v-model="f.address" placeholder="如：江苏省无锡市惠山区堰新路 311 号" data-testid="ap-address" :readonly="busy" :aria-invalid="!!show('address') || undefined" @blur="blur('address'); resolveAddr()" />
          <p v-if="show('address')" class="text-sm text-destructive">{{ show('address') }}</p>
        </div>
        <div :class="field" data-testid="ap-city-field">
          <span :class="lab">所在省市 <span :class="req">*</span></span>
          <div class="grid grid-cols-2 gap-2">
            <Combobox v-model="f.prov" :options="PROVINCES.map((p) => ({ value: p.code, label: p.name }))" placeholder="省…" search-placeholder="搜索省份…" aria-label="省" class="max-sm:h-10" :disabled="busy" :invalid="!!show('city_code') && !f.prov" data-testid="ap-prov" @change="pickProv" />
            <Combobox v-model="f.city_code" :options="cities.map((c) => ({ value: c.code, label: c.name }))" placeholder="市…" search-placeholder="搜索城市…" aria-label="市" class="max-sm:h-10" :disabled="busy || !f.prov" :invalid="!!show('city_code')" data-testid="ap-city" @change="pickCity" @blur="blur('city_code')" />
          </div>
          <p v-if="show('city_code')" class="text-sm text-destructive">{{ show('city_code') }}</p>
          <p v-else-if="cityMismatch" class="text-sm text-[var(--ui-warning-ink)]" data-testid="ap-city-mismatch">地址里看是{{ cityLabel(city.parsed) }}，和所选不一致。提交以所选为准，审核时会标出来。</p>
          <p v-else-if="city.auto" class="text-xs text-muted-foreground" data-testid="ap-city-auto">已按地址选上，不对可以改。</p>
          <p v-else class="text-xs text-muted-foreground">输完地址会自动选上；以这里选的为准。</p>
        </div>

        <div class="mt-1 flex items-center gap-3 text-sm font-medium">项目<span class="h-px flex-1 bg-border" /></div>
        <div :class="field">
          <label for="ap-project" :class="lab">项目名称 <span :class="req">*</span></label>
          <Input id="ap-project" v-model="f.project_name" placeholder="如：二期空压站" data-testid="ap-project" :aria-invalid="!!show('project_name') || undefined" @blur="blur('project_name')" />
          <p v-if="show('project_name')" class="text-sm text-destructive">{{ show('project_name') }}</p>
        </div>
        <div :class="field">
          <span :class="lab">站房类型 <span :class="req">*</span></span>
          <div class="grid grid-cols-2 gap-2" role="radiogroup" aria-label="站房类型">
            <button v-for="[v, t] in TYPES" :key="v" type="button" role="radio" :aria-checked="f.station_type === v" :data-testid="`ap-type-${v}`"
              class="h-9 rounded-md border text-sm transition-colors" :class="f.station_type === v ? 'border-primary bg-primary/8 warm:bg-accent font-medium text-foreground' : 'border-input text-foreground hover:bg-accent'" @click="f.station_type = v">{{ t }}</button>
          </div>
          <p v-if="typesErr" class="text-sm text-destructive" role="alert">{{ typesErr }}</p>
          <p v-else-if="types && !TYPES.length" class="text-sm text-muted-foreground">没有启用的站房类型，请联系平台管理员。</p>
        </div>
        <div class="grid gap-4 sm:grid-cols-2">
          <div :class="field">
            <label for="ap-contact" :class="lab">客户联系人</label>
            <Input id="ap-contact" v-model="f.contact_name" data-testid="ap-contact" />
          </div>
          <div :class="field">
            <label for="ap-phone" :class="lab">联系电话</label>
            <Input id="ap-phone" v-model="f.contact_phone" inputmode="tel" data-testid="ap-phone" :aria-invalid="!!show('contact_phone') || undefined" @blur="blur('contact_phone')" />
            <p v-if="show('contact_phone')" class="text-sm text-destructive">{{ show('contact_phone') }}</p>
          </div>
        </div>
        <div :class="field">
          <label for="ap-note" :class="lab">备注</label>
          <textarea id="ap-note" v-model="f.note" rows="3" maxlength="500" placeholder="设备规模、预计接入时间等，给审核人看"
            class="min-h-16 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/[0.13]" />
        </div>
        <p v-if="formErr" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="form-error">{{ formErr }}</p>
      </form>

      <SheetFooter class="flex-row items-center justify-between border-t px-6 py-3">
        <template v-if="done">
          <Button variant="ghost" type="button" data-testid="ap-again" @click="done = null; resetForm(); submitted = false">再登记一个</Button>
          <Button type="button" data-testid="ap-view" @click="emit('view', done); emit('update:open', false)">查看登记</Button>
        </template>
        <template v-else>
          <span class="flex items-center gap-1 text-xs text-muted-foreground"><Info class="size-3.5" />带 <span class="text-destructive">*</span> 为必填</span>
          <div class="flex gap-2">
            <Button variant="outline" type="button" :disabled="closeLocked" data-testid="ap-cancel" @click="onOpenChange(false)">取消</Button>
            <Button type="submit" form="application-form" :disabled="busy" data-testid="ap-submit">{{ busy ? '提交中…' : '提交登记' }}</Button>
          </div>
        </template>
      </SheetFooter>
    </SheetContent>
  </Sheet>
</template>
