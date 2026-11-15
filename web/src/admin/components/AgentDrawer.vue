<script setup>
// 新建 / 编辑代理商（右侧抽屉）。一期按计划删减：没有短信邀请、配额、合作到期、AI 开关；新建时直接给初始管理员账号（登录名 + 初始密码）。
// 新建 = POST /api/admin/agents，再 POST /api/admin/agents/{id}/users；编辑 = PATCH（只发改过的字段，编码不能改）。
import { ref, reactive, computed, watch } from 'vue'
import { Info } from '@lucide/vue'
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import RegionPicker from './RegionPicker.vue'
import { api, errText } from '../api.js'

const props = defineProps({ open: Boolean, agent: { type: Object, default: null } })   // agent 为空 = 新建
const emit = defineEmits(['update:open', 'saved'])
const editing = computed(() => !!props.agent)
const CREDIT_RE = /^[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}$/
const blank = () => ({ name: '', code: '', region_codes: [], credit_code: '', contact_name: '', contact_phone: '', login: '', password: '', note: '' })
const f = reactive(blank()), touched = reactive({}), busy = ref(false), formErr = ref('')
let submitted = false

watch(() => props.open, (o) => {
  if (!o) return
  Object.assign(f, blank(), props.agent ? { ...props.agent, region_codes: [...props.agent.region_codes], credit_code: props.agent.credit_code || '',
    contact_name: props.agent.contact_name || '', contact_phone: props.agent.contact_phone || '', note: props.agent.note || '' } : {})
  for (const k of Object.keys(touched)) delete touched[k]
  formErr.value = ''; submitted = false
})

const errors = computed(() => {
  const e = {}, credit = f.credit_code.trim().toUpperCase(), phone = f.contact_phone.replace(/\s/g, '')
  if (!f.name.trim()) e.name = '请填写代理商名称'
  if (!editing.value && !/^[a-z0-9][a-z0-9-]{1,39}$/.test(f.code.trim())) e.code = f.code.trim() ? '只能用小写字母、数字、连字符，2–40 位' : '请填写编码'
  if (!f.region_codes.length) e.region_codes = '至少选一个负责的市'
  if (credit && credit.length !== 18) e.credit_code = `应为 18 位，当前 ${credit.length} 位`
  else if (credit && !CREDIT_RE.test(credit)) e.credit_code = '格式不对：只能是数字和大写字母（不含 I、O、Z、S、V）'
  if (!f.contact_name.trim()) e.contact_name = '请填写联系人姓名'
  if (!/^1\d{10}$/.test(phone)) e.contact_phone = phone ? '手机号应为 11 位，以 1 开头' : '请填写手机号'
  if (!editing.value) {
    if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{2,39}$/.test(f.login.trim())) e.login = f.login.trim() ? '字母、数字、_ . -，3–40 位' : '请填写登录名'
    if (f.password.length < 8) e.password = f.password ? `至少 8 位，当前 ${f.password.length} 位` : '请设置初始密码'
  }
  return e
})
const show = (k) => (submitted || touched[k]) && errors.value[k]
const blur = (k) => { touched[k] = true }
// 名称自动给编码建议（拼音不做，只在空时给个 agt- 前缀占位）

async function submit() {
  submitted = true; formErr.value = ''
  if (Object.keys(errors.value).length) return
  const body = { name: f.name.trim(), region_codes: f.region_codes, credit_code: f.credit_code.trim().toUpperCase() || null,
    contact_name: f.contact_name.trim(), contact_phone: f.contact_phone.replace(/\s/g, ''), note: f.note.trim() || null }
  busy.value = true
  try {
    let saved
    if (editing.value) {
      const a = props.agent, diff = Object.fromEntries(Object.entries(body).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(a[k] ?? null)))
      saved = Object.keys(diff).length ? await api.updateAgent(a.id, diff) : a
    } else {
      saved = await api.createAgent({ ...body, code: f.code.trim() })
      try { await api.createAgentUser(saved.id, { login: f.login.trim(), display_name: body.contact_name, password: f.password }) }
      catch (e) { formErr.value = `代理商已创建，但管理员账号没建成：${errText(e)}。可在详情页「账号」里补建。`; emit('saved', saved); return }
    }
    emit('saved', saved); emit('update:open', false)
  } catch (e) { formErr.value = errText(e) } finally { busy.value = false }
}
const field = 'flex flex-col gap-1.5', lab = 'text-sm font-medium', req = 'text-destructive'
</script>

<template>
  <Sheet :open="open" @update:open="emit('update:open', $event)">
    <SheetContent side="right" class="flex w-full flex-col gap-0 p-0 sm:max-w-xl" data-testid="agent-drawer">
      <SheetHeader class="border-b px-6 py-4">
        <SheetTitle>{{ editing ? '编辑代理商' : '新建代理商' }}</SheetTitle>
        <SheetDescription>{{ editing ? `编码 ${agent.code} 不能修改。` : '创建后即可用初始管理员账号登录管理平台，只能看到分配给本代理商的项目。' }}</SheetDescription>
      </SheetHeader>
      <form id="agent-form" class="flex flex-1 flex-col gap-5 overflow-y-auto px-6 py-5" novalidate @submit.prevent="submit">
        <div class="flex items-center gap-3 text-sm font-medium">基本信息<span class="h-px flex-1 bg-border" /></div>
        <div :class="field">
          <label for="ag-name" :class="lab">代理商名称 <span :class="req">*</span></label>
          <Input id="ag-name" v-model="f.name" placeholder="如：冀中节能服务（石家庄）" :aria-invalid="!!show('name') || undefined" @blur="blur('name')" />
          <p v-if="show('name')" class="text-sm text-destructive">{{ show('name') }}</p>
          <p v-else class="text-xs text-muted-foreground">建议「简称（城市）」，显示在项目和报告抬头；信用代码会查重。</p>
        </div>
        <div class="grid gap-4 sm:grid-cols-2">
          <div :class="field">
            <label for="ag-code" :class="lab">编码 <span v-if="!editing" :class="req">*</span></label>
            <Input id="ag-code" v-model="f.code" :disabled="editing" placeholder="如 agt-shijiazhuang" class="font-mono" :aria-invalid="!!show('code') || undefined" @blur="blur('code')" />
            <p v-if="show('code')" class="text-sm text-destructive">{{ show('code') }}</p>
          </div>
          <div :class="field">
            <label for="ag-credit" :class="lab">统一社会信用代码</label>
            <Input id="ag-credit" v-model="f.credit_code" maxlength="18" placeholder="18 位" class="font-mono uppercase" :aria-invalid="!!show('credit_code') || undefined" data-testid="credit" @blur="blur('credit_code')" />
            <p v-if="show('credit_code')" class="text-sm text-destructive" data-testid="credit-error">{{ show('credit_code') }}</p>
          </div>
        </div>
        <div :class="field">
          <label for="ag-region" :class="lab">负责区域 <span :class="req">*</span></label>
          <RegionPicker id="ag-region" v-model="f.region_codes" :invalid="!!show('region_codes')" />
          <p v-if="show('region_codes')" class="text-sm text-destructive">{{ show('region_codes') }}</p>
          <p v-else class="text-xs text-muted-foreground">按市选，可多个；项目所在市不在这里时会标「跨区」（只提示不拦）。</p>
        </div>

        <div class="mt-1 flex items-center gap-3 text-sm font-medium">联系人{{ editing ? '' : '与管理员账号' }}<span class="h-px flex-1 bg-border" /></div>
        <div class="grid gap-4 sm:grid-cols-2">
          <div :class="field">
            <label for="ag-contact" :class="lab">姓名 <span :class="req">*</span></label>
            <Input id="ag-contact" v-model="f.contact_name" :aria-invalid="!!show('contact_name') || undefined" @blur="blur('contact_name')" />
            <p v-if="show('contact_name')" class="text-sm text-destructive">{{ show('contact_name') }}</p>
          </div>
          <div :class="field">
            <label for="ag-phone" :class="lab">手机号 <span :class="req">*</span></label>
            <Input id="ag-phone" v-model="f.contact_phone" inputmode="tel" :aria-invalid="!!show('contact_phone') || undefined" @blur="blur('contact_phone')" />
            <p v-if="show('contact_phone')" class="text-sm text-destructive">{{ show('contact_phone') }}</p>
          </div>
        </div>
        <div v-if="!editing" class="grid gap-4 sm:grid-cols-2">
          <div :class="field">
            <label for="ag-login" :class="lab">管理员登录名 <span :class="req">*</span></label>
            <Input id="ag-login" v-model="f.login" autocomplete="off" class="font-mono" :aria-invalid="!!show('login') || undefined" @blur="blur('login')" />
            <p v-if="show('login')" class="text-sm text-destructive">{{ show('login') }}</p>
          </div>
          <div :class="field">
            <label for="ag-pw" :class="lab">初始密码 <span :class="req">*</span></label>
            <Input id="ag-pw" v-model="f.password" type="password" autocomplete="new-password" :aria-invalid="!!show('password') || undefined" @blur="blur('password')" />
            <p v-if="show('password')" class="text-sm text-destructive">{{ show('password') }}</p>
            <p v-else class="text-xs text-muted-foreground">至少 8 位，线下告知联系人。</p>
          </div>
        </div>

        <div :class="field">
          <label for="ag-note" :class="lab">备注</label>
          <textarea id="ag-note" v-model="f.note" rows="3" maxlength="500" placeholder="平台对接人、合同编号等，仅平台管理员可见"
            class="min-h-16 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/30" />
        </div>
        <p v-if="formErr" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="form-error">{{ formErr }}</p>
      </form>
      <SheetFooter class="flex-row items-center justify-between border-t px-6 py-3">
        <span class="flex items-center gap-1 text-xs text-muted-foreground"><Info class="size-3.5" />带 <span class="text-destructive">*</span> 为必填</span>
        <div class="flex gap-2">
          <Button variant="outline" type="button" @click="emit('update:open', false)">取消</Button>
          <Button type="submit" form="agent-form" :disabled="busy" data-testid="drawer-submit">{{ busy ? '保存中…' : editing ? '保存' : '创建' }}</Button>
        </div>
      </SheetFooter>
    </SheetContent>
  </Sheet>
</template>
