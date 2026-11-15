<script setup>
// 危险操作确认框：输入 expect（如代理商编码）才能点确认；确认时 emit('confirm', 输入值)，由调用方带进请求的 confirm 字段。
import { ref, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

const props = defineProps({ open: Boolean, title: String, description: String, expect: { type: String, required: true },
  expectLabel: { type: String, default: '编码' }, confirmText: { type: String, default: '确认' }, busy: Boolean, error: String, blocked: Boolean })
const emit = defineEmits(['update:open', 'confirm'])
const typed = ref('')
watch(() => props.open, (o) => { if (o) typed.value = '' })
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="sm:max-w-md" data-testid="confirm-danger">
      <DialogHeader>
        <DialogTitle>{{ title }}</DialogTitle>
        <DialogDescription>{{ description }}</DialogDescription>
      </DialogHeader>
      <div class="flex flex-col gap-2 text-sm">
        <slot />
        <label for="confirm-input">请输入{{ expectLabel }} <code class="rounded bg-muted px-1.5 py-0.5 font-mono text-foreground">{{ expect }}</code> 以确认</label>
        <Input id="confirm-input" v-model="typed" autocomplete="off" :placeholder="expect" @keydown.enter="typed === expect && !busy && emit('confirm', typed)" />
        <p v-if="error" class="text-destructive">{{ error }}</p>
      </div>
      <DialogFooter>
        <Button variant="outline" data-testid="confirm-cancel" @click="emit('update:open', false)">取消</Button>
        <Button variant="destructive" :disabled="typed !== expect || busy || blocked" data-testid="confirm-ok" @click="emit('confirm', typed)">{{ busy ? '处理中…' : confirmText }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
