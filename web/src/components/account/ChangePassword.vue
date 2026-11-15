<script setup>
// 修改本人密码（POST /api/auth/password，计划第 8 段）。看板用户菜单和管理平台「我的账号」共用。
// 决定 4：首次登录强制改密暂不做，这里只是自助改密；成功后后端清掉本人其他会话，当前会话保留。
import { ref, computed, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

const props = defineProps({ open: Boolean })
const emit = defineEmits(['update:open', 'done'])
const BASE = import.meta.env.VITE_API_BASE || '/api'
const f = ref({ old: '', next: '', again: '' }), busy = ref(false), err = ref(''), ok = ref(false)
watch(() => props.open, (o) => { if (o) { f.value = { old: '', next: '', again: '' }; err.value = ''; ok.value = false } })
const hint = computed(() => {
  const { old, next, again } = f.value
  if (next && next.length < 8) return '新密码至少 8 位'
  if (next && old && next === old) return '新密码不能和当前密码相同'
  if (again && again !== next) return '两次输入的新密码不一致'
  return ''
})
const ready = computed(() => f.value.old && f.value.next.length >= 8 && f.value.again === f.value.next && f.value.next !== f.value.old)

async function submit() {
  if (!ready.value || busy.value) return
  busy.value = true; err.value = ''
  try {
    const res = await fetch(`${BASE}/auth/password`, { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ old_password: f.value.old, new_password: f.value.next }) })
    if (!res.ok) {
      err.value = res.status === 401 || res.status === 400 ? '当前密码不正确' : res.status === 403 ? '这个账号不能修改密码（演示账号）'
        : res.status === 429 ? '尝试次数过多，请稍后再试' : `修改失败（HTTP ${res.status}）`
      return
    }
    ok.value = true; emit('done')
  } catch (e) { err.value = `网络错误：${e.message}` } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="ui-scope sm:max-w-sm" data-testid="change-password">
      <DialogHeader>
        <DialogTitle>修改密码</DialogTitle>
        <DialogDescription>{{ ok ? '密码已修改。其他设备上的登录已退出，当前页面不受影响。' : '新密码至少 8 位。修改后，其他设备上的登录会退出。' }}</DialogDescription>
      </DialogHeader>
      <form v-if="!ok" class="flex flex-col gap-3 text-sm" @submit.prevent="submit">
        <label class="flex flex-col gap-1.5">当前密码<Input v-model="f.old" type="password" autocomplete="current-password" data-testid="pw-old" /></label>
        <label class="flex flex-col gap-1.5">新密码<Input v-model="f.next" type="password" autocomplete="new-password" data-testid="pw-new" /></label>
        <label class="flex flex-col gap-1.5">再输一次新密码<Input v-model="f.again" type="password" autocomplete="new-password" data-testid="pw-again" /></label>
        <p v-if="hint || err" class="text-destructive" role="alert">{{ err || hint }}</p>
        <button type="submit" class="hidden" />
      </form>
      <DialogFooter>
        <Button v-if="ok" data-testid="pw-close" @click="emit('update:open', false)">完成</Button>
        <template v-else>
          <Button variant="outline" @click="emit('update:open', false)">取消</Button>
          <Button :disabled="!ready || busy" data-testid="pw-submit" @click="submit">{{ busy ? '提交中…' : '修改密码' }}</Button>
        </template>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
