<script setup>
// 项目阶段的两个对话框（P1-08，只有平台管理员能打开）：
//   sign    标记已签合同：合同编号、签约日期、年费许可起止日期、产品模块（P1-12，缺省两个都勾、至少一个）→ POST /api/admin/projects/{id}/sign，同一事务建付费许可
//   deliver 标记已交付：交付日期 → POST /api/admin/projects/{id}/deliver；没有网关在线后端照样标记，响应带 warning，这里原话提示，不拦
// 两个都要输入站码确认（请求体 confirm = 站码，同后端）。手机上输入框 16px、按钮 ≥ 40px（DIALOG_TOUCH 放大右上角关闭）。
import { ref, computed, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import DatePicker from '@/components/form/DatePicker.vue'
import CopyCode from './CopyCode.vue'
import ProductChecks from './ProductChecks.vue'
import { api, errText } from '../api.js'
import { DIALOG_TOUCH } from '../devcfg.js'
import { todayYmd, plusYear } from '../../license.js'
import { PRODUCTS } from '../../products.js'

const props = defineProps({ mode: { type: String, default: null }, project: { type: Object, required: true } })   // mode: 'sign' | 'deliver' | null（关）
const emit = defineEmits(['close', 'done', 'stale'])   // stale：409 state_changed（别人已经标记过），框不关、显示原话，让父组件重取项目
const sign = computed(() => props.mode === 'sign')
const products = ref([...PRODUCTS])
const contract = ref(''), signedOn = ref(''), starts = ref(''), ends = ref(''), deliveredOn = ref(''), typed = ref(''), busy = ref(false), err = ref('')
watch(() => props.mode, (m) => {
  if (!m) return
  const t = todayYmd()
  products.value = [...PRODUCTS]
  contract.value = ''; signedOn.value = t; starts.value = t; ends.value = plusYear(t); deliveredOn.value = t; typed.value = ''; err.value = ''; busy.value = false
}, { immediate: true })
// 改签约日期时，许可起始日没手动改过就跟着走；改起始日时，到期日没手动改过就顺延一年（同报备审核）
watch(signedOn, (v, old) => { if (v && old && starts.value === old) starts.value = v })
watch(starts, (v, old) => { if (v && old && ends.value === plusYear(old)) ends.value = plusYear(v) })
const missing = computed(() => {
  if (!props.mode) return []
  const m = []
  if (sign.value) {
    if (!contract.value.trim()) m.push('合同编号')
    if (!signedOn.value) m.push('签约日期')
    if (!starts.value || !ends.value) m.push('许可起止日期')
    if (!products.value.length) m.push('产品模块')
  } else if (!deliveredOn.value) m.push('交付日期')
  if (typed.value !== props.project.code) m.push('站码确认')
  return m
})
const dateErr = computed(() => {
  if (sign.value) return starts.value && ends.value && ends.value < starts.value ? '许可到期日不能早于起始日' : ''
  const s = props.project.signed_on
  return s && deliveredOn.value && deliveredOn.value < s ? `交付日期不能早于签约日期 ${s}` : ''
})
const ready = computed(() => !missing.value.length && !dateErr.value && !busy.value)
async function submit() {
  if (!ready.value) return
  const id = props.project.id, mode = props.mode
  busy.value = true; err.value = ''
  try {
    const r = mode === 'sign'
      ? await api.signProject(id, { contract_no: contract.value.trim(), signed_on: signedOn.value, license_starts_on: starts.value, license_ends_on: ends.value, products: products.value, confirm: typed.value })
      : await api.deliverProject(id, { delivered_on: deliveredOn.value, confirm: typed.value })
    if (r.warning) toast.warning(`已标记已交付。${r.warning}，网关接通、数据正常后请再核对。`)
    else toast.success(mode === 'sign' ? `已标记已签合同，年费许可已开通（到 ${ends.value}）` : '已标记已交付')
    emit('done', r)
  } catch (e) { err.value = errText(e); if (e?.status === 409 && e?.code === 'state_changed') emit('stale') } finally { busy.value = false }
}
function onEnter(e) { if (e.isComposing || e.keyCode === 229) return; submit() }
const lab = 'flex flex-col gap-1.5', sub = 'text-muted-foreground'
</script>

<template>
  <Dialog :open="!!mode" @update:open="(o) => !o && emit('close')">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-md', DIALOG_TOUCH]" :data-testid="sign ? 'sign-dialog' : 'deliver-dialog'">
      <DialogHeader>
        <DialogTitle class="pr-8 [overflow-wrap:anywhere]">{{ sign ? `「${project.name}」标记已签合同` : `「${project.name}」标记已交付` }}</DialogTitle>
        <DialogDescription>{{ sign ? '阶段从「跟进」变为「已签合同」，同时开通一条付费年费许可。之后才能登记网关、配置设备。' : '阶段从「已签合同」变为「已交付」。一般在网关上线、数据正常后标记。' }}</DialogDescription>
      </DialogHeader>
      <form class="flex flex-col gap-3 text-sm" novalidate @submit.prevent="submit">
        <template v-if="sign">
          <label :class="lab"><span>合同编号</span><Input v-model="contract" maxlength="100" placeholder="如：HT-2026-0012" class="max-md:h-10" data-testid="sign-contract" @keydown.enter.prevent="onEnter" /></label>
          <label :class="lab"><span>签约日期</span><DatePicker v-model="signedOn" class="max-md:h-10" aria-label="签约日期" data-testid="sign-date" /></label>
          <fieldset class="grid grid-cols-1 gap-3 rounded-lg border p-3 sm:grid-cols-2" data-testid="sign-license">
            <legend class="px-1 font-medium">年费许可</legend>
            <label :class="lab"><span :class="sub">起始日</span><DatePicker v-model="starts" class="max-md:h-10" aria-label="许可起始日" data-testid="sign-lic-start" /></label>
            <label :class="lab"><span :class="sub">到期日</span><DatePicker v-model="ends" :min="starts" :invalid="!!dateErr" class="max-md:h-10" aria-label="许可到期日" data-testid="sign-lic-end" /></label>
            <p class="text-xs sm:col-span-2" :class="dateErr ? 'text-destructive' : sub">{{ dateErr || '到期前 30 天、7 天在站内提醒，过期后 15 天宽限期。' }}</p>
          </fieldset>
          <ProductChecks v-model="products" testid="sign-products" hint="许可里开通的模块，看板菜单按这个显示。以后可以在许可卡片上加购 / 减购。" />
        </template>
        <template v-else>
          <label :class="lab"><span>交付日期</span><DatePicker v-model="deliveredOn" :min="project.signed_on || undefined" :invalid="!!dateErr" class="max-md:h-10" aria-label="交付日期" data-testid="deliver-date" /></label>
          <p class="text-xs" :class="dateErr ? 'text-destructive' : sub">{{ dateErr || '还没有网关在线也可以标记，提交后会提示。' }}</p>
        </template>
        <div :class="lab">
          <div class="flex flex-wrap items-center gap-x-1 gap-y-1"><label for="stage-confirm">请输入站码</label>
            <span class="inline-flex min-w-0 items-center gap-0.5 rounded bg-muted py-0.5 pl-1.5 pr-0.5"><code class="break-all font-mono text-foreground">{{ project.code }}</code><CopyCode :value="project.code" label="站码" class="max-md:size-10" /></span><span>以确认</span></div>
          <Input id="stage-confirm" v-model="typed" autocomplete="off" autocapitalize="off" spellcheck="false" :placeholder="project.code" class="font-mono max-md:h-10" data-testid="stage-confirm" @keydown.enter.prevent="onEnter" />
        </div>
        <p v-if="err" role="alert" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-destructive [overflow-wrap:anywhere]" data-testid="stage-error">{{ err }}</p>
        <p v-else-if="missing.length" class="text-xs text-muted-foreground" data-testid="stage-missing">还差：{{ missing.join('、') }}</p>
      </form>
      <DialogFooter>
        <Button variant="outline" class="max-md:h-10" data-testid="stage-cancel" @click="emit('close')">取消</Button>
        <Button class="max-md:h-10" :disabled="!ready" data-testid="stage-ok" @click="submit">{{ busy ? '处理中…' : sign ? '标记已签合同' : '标记已交付' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
