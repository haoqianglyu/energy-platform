<script setup>
// 建账号抽屉：项目、角色、可选到期日、登录名 / 显示名 / 手机、初始密码（POST /api/admin/users）。
// 同租户已有登录名 → 后端只追加授权（200），这里如实提示。
import { ref, computed, watch } from 'vue'
import { RefreshCw } from '@lucide/vue'
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import GrantFields from './GrantFields.vue'
import { api, errText } from '../api.js'

const props = defineProps({ open: Boolean, stations: Array, roleNames: Object })
const emit = defineEmits(['update:open', 'saved'])
const LOGIN = /^[A-Za-z0-9][A-Za-z0-9_.-]{2,39}$/
const g = ref({}), f = ref({}), busy = ref(false), err = ref('')
const genPw = () => { const a = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'; return Array.from(crypto.getRandomValues(new Uint32Array(12)), (n) => a[n % a.length]).join('') }
watch(() => props.open, (o) => { if (o) { g.value = { station_id: null, role: null, expires: '' }; f.value = { login: '', display_name: '', phone: '', password: genPw() }; err.value = '' } }, { immediate: true })
const loginErr = computed(() => f.value.login && !LOGIN.test(f.value.login) ? '3–40 位字母、数字、点、下划线或连字符，字母或数字开头' : '')
const phoneErr = computed(() => f.value.phone && !/^1\d{10}$/.test(f.value.phone) ? '手机号应为 11 位' : '')
const ready = computed(() => g.value.station_id && g.value.role && LOGIN.test(f.value.login) && f.value.display_name.trim() && f.value.password.length >= 8 && !phoneErr.value)
const expiresIso = (d) => (d ? `${d}T00:00:00+08:00` : null)

async function save() {
  if (!ready.value || busy.value) return
  busy.value = true; err.value = ''
  try {
    const r = await api.createUser({ station_id: g.value.station_id, role: g.value.role, expires_at: expiresIso(g.value.expires),
      login: f.value.login.trim(), display_name: f.value.display_name.trim(), phone: f.value.phone || null, password: f.value.password })
    emit('saved', { ...r, login: f.value.login.trim(), password: r?.created === false ? null : f.value.password }); emit('update:open', false)
  } catch (e) { err.value = e.status === 409 ? '这个登录名已被其他单位使用，请换一个' : errText(e) } finally { busy.value = false }
}
</script>

<template>
  <Sheet :open="open" @update:open="emit('update:open', $event)">
    <SheetContent side="right" class="flex w-full flex-col gap-0 p-0 sm:max-w-md" data-testid="user-drawer">
      <SheetHeader class="border-b p-6"><SheetTitle>新建账号</SheetTitle><SheetDescription>账号建好后即可用初始密码登录看板和管理平台。</SheetDescription></SheetHeader>
      <form class="flex flex-1 flex-col gap-5 overflow-y-auto p-6 text-sm" @submit.prevent="save">
        <GrantFields v-model="g" :stations="stations" :role-names="roleNames" />
        <div class="h-px bg-border" />
        <label class="flex flex-col gap-1.5">登录名<Input v-model="f.login" autocomplete="off" placeholder="如 zhang.wei" data-testid="f-login" /><span v-if="loginErr" class="text-xs text-destructive">{{ loginErr }}</span></label>
        <label class="flex flex-col gap-1.5">姓名<Input v-model="f.display_name" autocomplete="off" placeholder="显示在看板右上角" data-testid="f-name" /></label>
        <label class="flex flex-col gap-1.5">手机<span class="text-xs text-muted-foreground">可选</span><Input v-model="f.phone" inputmode="numeric" autocomplete="off" data-testid="f-phone" /><span v-if="phoneErr" class="text-xs text-destructive">{{ phoneErr }}</span></label>
        <label class="flex flex-col gap-1.5">初始密码<span class="text-xs text-muted-foreground">至少 8 位，请通过安全渠道交给本人，登录后可在「修改密码」里改掉</span>
          <div class="flex gap-2"><Input v-model="f.password" class="font-mono" autocomplete="off" data-testid="f-password" /><Button type="button" variant="outline" size="icon" aria-label="重新生成" @click="f.password = genPw()"><RefreshCw /></Button></div>
        </label>
        <p v-if="err" class="text-destructive" role="alert">{{ err }}</p>
        <button type="submit" class="hidden" />
      </form>
      <SheetFooter class="flex-row justify-end gap-2 border-t p-4">
        <Button variant="outline" @click="emit('update:open', false)">取消</Button>
        <Button :disabled="!ready || busy" data-testid="user-save" @click="save">{{ busy ? '创建中…' : '创建账号' }}</Button>
      </SheetFooter>
    </SheetContent>
  </Sheet>
</template>
