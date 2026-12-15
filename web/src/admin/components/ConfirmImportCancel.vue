<script setup>
// 取消一次 AI 导入前的确认：取消后不能恢复，已花的费用不退
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { DIALOG_TOUCH } from '../devcfg.js'

const open = defineModel('open', { type: Boolean, default: false })
defineProps({ busy: Boolean, error: { type: String, default: '' }, review: Boolean })
defineEmits(['confirm'])
</script>

<template>
  <Dialog :open="open" :modal="false" @update:open="(o) => !busy && (open = o)">
    <DialogContent :class="['sm:max-w-md', DIALOG_TOUCH]" data-testid="import-cancel-dialog">
      <DialogHeader><DialogTitle>取消这次导入？</DialogTitle>
        <DialogDescription>{{ review ? 'AI 整理好的结果和你已经核对的格子都不能再用，' : '' }}取消后不能恢复，要用得重新上传。</DialogDescription></DialogHeader>
      <p v-if="error" class="text-sm text-destructive" role="alert">{{ error }}</p>
      <DialogFooter><Button variant="outline" class="max-md:h-10" :disabled="busy" @click="open = false">先不取消</Button>
        <Button variant="destructive" class="max-md:h-10" :disabled="busy" data-testid="import-cancel-ok" @click="$emit('confirm')">{{ busy ? '正在取消…' : '取消导入' }}</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
