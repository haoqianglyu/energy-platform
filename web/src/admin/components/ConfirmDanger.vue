<script setup>
// 危险操作确认框：输入 expect（如服务商编码）才能点确认；确认时 emit('confirm', 输入值)，由调用方带进请求的 confirm 字段。
import { ref, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import CopyCode from './CopyCode.vue'

const props = defineProps({ open: Boolean, title: String, description: String, expect: { type: String, required: true },
  expectLabel: { type: String, default: '编码' }, confirmText: { type: String, default: '确认' }, busy: Boolean, error: String, blocked: Boolean,
  contentClass: { type: [String, Array], default: '' } })   // 追加到弹窗上的样式（孪生图页签手机上改成底部面板）
const emit = defineEmits(['update:open', 'confirm'])
const typed = ref('')
watch(() => props.open, (o) => { if (o) typed.value = '' })
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent :class="['sm:max-w-md', contentClass]" data-testid="confirm-danger">
      <DialogHeader>
        <DialogTitle>{{ title }}</DialogTitle>
        <DialogDescription>{{ description }}</DialogDescription>
      </DialogHeader>
      <div class="flex flex-col gap-2 text-sm">
        <slot />
        <div class="flex flex-wrap items-center gap-x-1 gap-y-1"><label for="confirm-input">请输入{{ expectLabel }}</label><span class="inline-flex items-center gap-0.5 rounded bg-muted py-0.5 pl-1.5 pr-0.5"><code class="font-mono text-foreground" data-testid="confirm-expect">{{ expect }}</code><CopyCode :value="expect" :label="expectLabel" /></span><span>以确认</span></div>
        <Input id="confirm-input" v-model="typed" autocomplete="off" :placeholder="expect" @keydown.enter="typed === expect && !busy && !blocked && emit('confirm', typed)" />
        <p v-if="error" role="alert" class="text-destructive">{{ error }}</p>
      </div>
      <DialogFooter>
        <Button variant="outline" data-testid="confirm-cancel" @click="emit('update:open', false)">取消</Button>
        <Button variant="destructive" :disabled="typed !== expect || busy || blocked" data-testid="confirm-ok" @click="emit('confirm', typed)">{{ busy ? '处理中…' : confirmText }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
