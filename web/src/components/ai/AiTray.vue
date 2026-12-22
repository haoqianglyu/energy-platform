<script setup>
// 输入框里的附件托盘：缩略图 / 文件条，上传进度、失败重试、移除
import { FileText, RotateCw, X } from '@lucide/vue'
import { FILES, midName, sizeText } from './chat.js'
defineProps({ items: { type: Array, required: true }, over: { type: Number, default: 0 } })
defineEmits(['remove', 'retry', 'view'])
</script>
<template>
  <div data-testid="ai-tray" class="px-3 pt-3">
    <ul class="flex flex-wrap gap-2">
      <li v-for="x in items" :key="x.key" :data-state="x.state" class="relative" :class="x.kind === 'image' && x.error ? 'mb-4' : ''">
        <div class="relative flex h-14 items-center overflow-hidden rounded-md border" :class="[x.kind === 'image' ? 'w-14' : 'max-w-[220px] gap-2 bg-muted/40 pr-7 pl-2.5', x.state === 'bad' && 'border-destructive']">
          <button v-if="x.kind === 'image'" type="button" class="size-full" :aria-label="`看大图 ${x.name}`" @click="$emit('view', x)"><img :src="x.url" alt="" class="size-full object-cover" :class="x.state === 'up' && 'opacity-60'"></button>
          <template v-else>
            <FileText aria-hidden="true" class="size-5 shrink-0 text-muted-foreground" />
            <div class="min-w-0" :class="x.state === 'up' && 'opacity-60'">
              <div class="truncate text-[13px] leading-5" :title="x.name">{{ midName(x.name) }}</div>
              <div class="flex items-center gap-1 text-[11px] max-[600px]:text-xs leading-4 text-muted-foreground tabular-nums">
                <span v-if="x.error" class="text-[var(--ui-destructive-ink)]">{{ x.error }}</span><template v-else>{{ sizeText(x.size) }}<template v-if="x.state === 'up'"> · {{ x.pct == null ? '上传中' : `${x.pct}%` }}</template></template>
              </div>
            </div>
          </template>
          <button v-if="x.retry" type="button" :aria-label="`重试 ${x.name}`" class="flex items-center justify-center rounded-full bg-background/90 text-foreground max-[600px]:size-10" :class="x.kind === 'image' ? 'absolute inset-0 m-auto size-7' : 'size-7 shrink-0'" @click="$emit('retry', x)"><RotateCw class="size-3.5" /></button>
          <span v-if="x.state === 'up'" class="absolute bottom-0 left-0 h-0.5 bg-primary transition-[width]" :class="x.pct == null && 'w-full animate-pulse'" :style="x.pct == null ? null : { width: `${x.pct}%` }" />
        </div>
        <span v-if="x.kind === 'image' && x.error" class="absolute top-full left-0 text-[11px] max-[600px]:text-xs whitespace-nowrap text-[var(--ui-destructive-ink)]">{{ x.error }}</span>
        <button type="button" :aria-label="`移除 ${x.name}`" class="absolute -top-1.5 -right-1.5 flex size-5 items-center justify-center rounded-full border bg-background text-muted-foreground shadow-xs before:absolute before:-inset-3 hover:text-foreground" @click="$emit('remove', x)"><X class="size-3" /></button>
      </li>
    </ul>
    <p v-if="over" class="mt-2 text-xs text-[var(--ui-destructive-ink)]">最多 {{ FILES.max }} 个，有 {{ over }} 个没有添加</p>
  </div>
</template>
