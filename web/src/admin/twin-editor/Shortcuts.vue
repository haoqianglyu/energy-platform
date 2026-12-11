<script setup>
// 孪生图编辑器 E3c：快捷键表（按 ? 弹出，编辑器设计 §3.3）。Windows / Linux 上 ⌘ 写成 Ctrl、⌥ 写成 Alt（keys.js）。
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { SHORTCUTS, kbd } from './keys.js'
defineProps({ open: Boolean })
const emit = defineEmits(['update:open'])
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="sm:max-w-3xl" data-testid="twin-shortcuts">
      <DialogHeader><DialogTitle>快捷键</DialogTitle><DialogDescription>焦点在输入框里时这些键都不起作用。</DialogDescription></DialogHeader>
      <!-- 键列按内容收窄（max-content），说明列占剩下的，说明不折行 -->
      <dl class="grid grid-cols-[max-content_1fr] items-center gap-x-4 gap-y-2 text-[13px] sm:grid-cols-[max-content_1fr_max-content_1fr]">
        <template v-for="[k, t] in SHORTCUTS" :key="k">
          <dt><kbd class="whitespace-nowrap rounded border bg-muted px-1.5 py-0.5 font-mono text-xs">{{ kbd(k) }}</kbd></dt><dd class="text-muted-foreground">{{ t }}</dd>
        </template>
      </dl>
    </DialogContent>
  </Dialog>
</template>
