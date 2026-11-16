<script setup>
// 报备项目（右侧抽屉）。代理商管理员以自己的代理商提交；平台管理员要选代理商（可选直营）。
// POST /api/admin/applications；地址解析得出市时后端以解析为准，解析不出才用这里选的市。
// 提交后抽屉里直接显示「已提交，等待审核」和后端算出的标记（代理商只看到「与已有项目疑似重复」，不知道是哪个）。
import { ref, reactive, computed, watch } from 'vue'
import { Info, CircleCheck } from '@lucide/vue'
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import ProjectFlags from './ProjectFlags.vue'
import Combobox from '@/components/form/Combobox.vue'
import { api, errText } from '../api.js'
import { useAgentOptions } from '../agentOptions.js'
import { me } from '../me.js'
import { PROVINCES, cityLabel } from '../regions.js'
import { refreshPending } from '../pending.js'

const props = defineProps({ open: Boolean })
const emit = defineEmits(['update:open', 'submitted', 'view'])
const CREDIT_RE = /^[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}$/
const platform = computed(() => me.value?.caps?.projects?.scope === 'platform')
const blank = () => ({ agent_id: '', customer_name: '', credit_code: '', address: '', prov: '', city_code: '', project_name: '', station_type: '', contact_name: '', contact_phone: '', note: '' })
const f = reactive(blank()), touched = reactive({}), busy = ref(false), formErr = ref(''), submitted = ref(false), done = ref(null)
const ag = useAgentOptions({ status: 'active' })   // 代理商下拉远程搜索（列表分页规范第 7 项）
// 平台管理员拿到的是全部类型（含停用），报备只能选启用的
const activeOnly = (xs) => (xs || []).filter((t) => !t.status || t.status === 'active')
const agentOpts = ag.options(computed(() => f.agent_id), (a) => ({ value: a.id, label: a.name }))
watch(() => props.open, async (o) => {
  if (!o) return
  Object.assign(f, blank()); for (const k of Object.keys(touched)) delete touched[k]
  formErr.value = ''; submitted.value = false; done.value = null
  if (platform.value) ag.search('')
  typesErr.value = ''
  try { types.value = activeOnly(await api.stationTypes()); if (!f.station_type) f.station_type = types.value[0]?.code || '' }
  catch (e) { types.value ||= []; typesErr.value = `站房类型加载失败（${errText(e)}）` }
})
const cities = computed(() => PROVINCES.find((p) => p.code === f.prov)?.cities || [])
const errors = computed(() => {
  const e = {}, credit = f.credit_code.trim().toUpperCase(), phone = f.contact_phone.replace(/\s/g, '')
  if (!f.station_type) e.station_type = '请选择站房类型'
  if (platform.value && !f.agent_id) e.agent_id = '请选择代理商'
  if (!f.customer_name.trim()) e.customer_name = '请填写客户名称'
  if (credit && credit.length !== 18) e.credit_code = `应为 18 位，当前 ${credit.length} 位`
  else if (credit && !CREDIT_RE.test(credit)) e.credit_code = '只能是数字和大写字母（不含 I、O、Z、S、V）'
  if (!f.address.trim()) e.address = '请填写项目地址'
  if (!f.project_name.trim()) e.project_name = '请填写项目名称'
  if (phone && !/^1\d{10}$/.test(phone)) e.contact_phone = '手机号应为 11 位，以 1 开头'
  return e
})
const show = (k) => (touched[k] || submitted.value ? errors.value[k] : '')
const blur = (k) => { touched[k] = true }
async function submit() {
  submitted.value = true; formErr.value = ''
  if (Object.keys(errors.value).length) return
  busy.value = true
  try {
    const b = { customer_name: f.customer_name.trim(), credit_code: f.credit_code.trim().toUpperCase() || null, address: f.address.trim(), city_code: f.city_code || null,
      project_name: f.project_name.trim(), station_type: f.station_type, contact_name: f.contact_name.trim() || null, contact_phone: f.contact_phone.replace(/\s/g, '') || null, note: f.note.trim() || null }
    if (platform.value) b.agent_id = +f.agent_id
    done.value = await api.submitApplication(b); emit('submitted', done.value); refreshPending()
  } catch (e) {
    formErr.value = /city_code/.test(e?.detail || '') ? '地址里认不出所在市，请在「所在省市」里选一下' : errText(e)
    if (e?.code === 'station_type_disabled') {   // 类型刚被停用：重取可选类型、改选，其余字段保留
      try { types.value = activeOnly(await api.stationTypes()) } catch { /* 保留旧列表 */ }
      if (!types.value?.some((t) => t.code === f.station_type)) f.station_type = types.value?.[0]?.code || ''
      formErr.value = '所选站房类型已停用，可选类型已刷新，请重选后再提交'
    }
    if (/city_code/.test(e?.detail || '')) touched.city = true
  } finally { busy.value = false }
}
const field = 'flex flex-col gap-1.5', lab = 'text-sm font-medium', req = 'text-destructive'
const sel = 'h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-invalid:border-destructive dark:bg-input/[0.13]'
// 站房类型从字典读（P7）：只列启用的，按排序；默认选第一个
const types = ref(null), typesErr = ref('')
const TYPES = computed(() => (types.value || []).map((t) => [t.code, t.name]))
</script>

<template>
  <Sheet :open="open" @update:open="emit('update:open', $event)">
    <SheetContent class="flex w-full flex-col gap-0 p-0 sm:max-w-lg" data-testid="application-drawer">
      <SheetHeader class="border-b px-6 py-4">
        <SheetTitle>报备项目</SheetTitle>
        <SheetDescription>提交后由平台审核；通过后系统建好客户和项目，再给客户开账号。</SheetDescription>
      </SheetHeader>

      <div v-if="done" class="flex flex-1 flex-col gap-5 overflow-y-auto px-6 py-8" data-testid="application-done">
        <div class="flex items-start gap-3">
          <CircleCheck class="mt-0.5 size-6 shrink-0 text-[var(--ui-success)]" />
          <div>
            <div class="text-lg font-semibold">已提交，等待审核</div>
            <p class="mt-1 text-sm text-muted-foreground">{{ done.customer_name }} / {{ done.project_name }}，所在 {{ cityLabel(done.city_code) }}。审核结果会出现在「我的报备」里。</p>
          </div>
        </div>
        <div v-if="done.flags.cross_region || done.flags.duplicate_hint || done.flags.duplicates?.length" class="rounded-lg border border-[var(--ui-warning)]/40 bg-[var(--ui-warning)]/8 px-4 py-3 text-sm">
          <ProjectFlags :flags="done.flags" />
          <p class="mt-2 text-muted-foreground">只是提示，不影响提交。平台审核时会核对{{ done.flags.cross_region ? '负责区域' : '' }}{{ done.flags.cross_region && (done.flags.duplicate_hint || done.flags.duplicates?.length) ? '和' : '' }}{{ done.flags.duplicate_hint || done.flags.duplicates?.length ? '是否已有同一客户的项目' : '' }}。</p>
        </div>
      </div>

      <form v-else id="application-form" class="flex flex-1 flex-col gap-5 overflow-y-auto px-6 py-5" novalidate @submit.prevent="submit">
        <div v-if="platform" :class="field">
          <label for="ap-agent" :class="lab">代理商 <span :class="req">*</span></label>
          <Combobox id="ap-agent" v-model="f.agent_id" :options="agentOpts" placeholder="选择代理商…" search-placeholder="搜索代理商…" empty="没有匹配的代理商" :invalid="!!show('agent_id')" remote data-testid="ap-agent" @search="ag.search" @blur="blur('agent_id')" />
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
          <Input id="ap-address" v-model="f.address" placeholder="如：江苏省无锡市惠山区堰新路 311 号" data-testid="ap-address" :aria-invalid="!!show('address') || undefined" @blur="blur('address')" />
          <p v-if="show('address')" class="text-sm text-destructive">{{ show('address') }}</p>
        </div>
        <div :class="field">
          <span :class="lab">所在省市</span>
          <div class="grid grid-cols-2 gap-2">
            <Combobox v-model="f.prov" :options="PROVINCES.map((p) => ({ value: p.code, label: p.name }))" placeholder="省…" clear-text="不选省" search-placeholder="搜索省份…" aria-label="省" data-testid="ap-prov" @change="f.city_code = ''" />
            <Combobox v-model="f.city_code" :options="cities.map((c) => ({ value: c.code, label: c.name }))" placeholder="市…" clear-text="不选市" search-placeholder="搜索城市…" aria-label="市" :disabled="!f.prov" :invalid="touched.city && !f.city_code" data-testid="ap-city" />
          </div>
          <p class="text-xs text-muted-foreground">地址里写明了市可以不选；以地址为准。</p>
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
          <Button variant="ghost" type="button" data-testid="ap-again" @click="done = null; Object.assign(f, blank()); submitted = false">再报一个</Button>
          <Button type="button" data-testid="ap-view" @click="emit('view', done); emit('update:open', false)">查看报备</Button>
        </template>
        <template v-else>
          <span class="flex items-center gap-1 text-xs text-muted-foreground"><Info class="size-3.5" />带 <span class="text-destructive">*</span> 为必填</span>
          <div class="flex gap-2">
            <Button variant="outline" type="button" @click="emit('update:open', false)">取消</Button>
            <Button type="submit" form="application-form" :disabled="busy" data-testid="ap-submit">{{ busy ? '提交中…' : '提交报备' }}</Button>
          </div>
        </template>
      </SheetFooter>
    </SheetContent>
  </Sheet>
</template>
