<script setup>
// 修改项目名称（PATCH /api/admin/projects/{id}/name）：权限、开关和修改地址（AddressDialog）相同。只影响显示，站码和登记单不变。
import { ref, computed, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api, errText } from '../api.js'
import { DIALOG_TOUCH } from '../devcfg.js'

const props = defineProps({ open: Boolean, project: { type: Object, default: null } })
const emit = defineEmits(['update:open', 'saved'])
const name = ref(''), busy = ref(false), err = ref(''), tried = ref(false)
let gen = 0   // 第几次打开（旧的保存回来不碰新开的对话框）
watch(() => props.open, (o) => { if (o) { name.value = props.project?.name || ''; gen++; err.value = ''; tried.value = false; busy.value = false } })
const value = computed(() => name.value.trim())
const changed = computed(() => value.value !== (props.project?.name || ''))
async function save() {
  tried.value = true; err.value = ''
  if (busy.value || !value.value || !changed.value) return
  busy.value = true
  const my = gen
  try {
    const p = await api.setProjectName(props.project.id, value.value)
    if (my !== gen) return
    toast.success('项目名称已修改'); emit('saved', p); emit('update:open', false)
  } catch (e) { if (my === gen) err.value = errText(e) } finally { if (my === gen) busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="(o) => { if (o || !busy) emit('update:open', o) }">
    <DialogContent v-if="project" :class="['sm:max-w-lg', DIALOG_TOUCH]" data-testid="rename-dialog">
      <DialogHeader>
        <DialogTitle>修改项目名称</DialogTitle>
        <DialogDescription>管理平台和看板都会显示新名称；站码不变，登记单保留原来的名称。修改会记一条操作日志。</DialogDescription>
      </DialogHeader>
      <form id="rename-form" class="flex min-w-0 flex-col gap-1.5" novalidate @submit.prevent="save">
        <label for="rename-input" class="text-sm font-medium">项目名称 <span class="text-destructive">*</span></label>
        <Input id="rename-input" v-model="name" maxlength="100" autocomplete="off" class="max-sm:h-10" data-testid="rename-input" :readonly="busy" :aria-invalid="(tried && !value) || undefined" />
        <p v-if="!value" class="text-sm text-destructive" data-testid="rename-empty">请填写项目名称</p>
        <p v-if="err" class="mt-2 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert" data-testid="rename-error">{{ err }}</p>
      </form>
      <DialogFooter>
        <Button variant="outline" type="button" class="max-sm:h-10" :disabled="busy" data-testid="rename-cancel" @click="emit('update:open', false)">取消</Button>
        <Button type="submit" form="rename-form" class="max-sm:h-10" :disabled="busy || !changed || !value" data-testid="rename-save">{{ busy ? '保存中…' : '保存名称' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
