<script setup>
// 发出去的附件：在提问气泡上面、靠右。过期 / 没权限的变灰，点不动
import { FileText, ImageOff } from '@lucide/vue'
import { midName, sizeText } from './chat.js'
const props = defineProps({ files: { type: Array, required: true } })
defineEmits(['view'])
const gone = (f) => ({ expired: '已过期', forbidden: '无权查看' })[f.state] || ''
const one = () => props.files.length === 1
</script>
<template>
  <ul data-testid="ai-files" class="ml-auto flex w-fit max-w-[85%] flex-wrap justify-end gap-1.5">
    <li v-for="(f, i) in files" :key="i">
      <button v-if="f.kind === 'image'" type="button" :disabled="!!gone(f)" :aria-label="gone(f) ? `${f.name}，${gone(f)}` : `看大图 ${f.name}`"
        class="flex flex-col items-center justify-center gap-1 overflow-hidden rounded-md border text-[11px] max-[600px]:text-xs text-muted-foreground" :class="[gone(f) && 'bg-muted', one() ? (gone(f) ? 'h-[110px] w-[150px]' : 'max-h-[150px] max-w-[200px]') : 'size-[72px]']" @click="$emit('view', f)">
        <template v-if="gone(f)"><ImageOff aria-hidden="true" class="size-5" />{{ gone(f) }}</template>
        <img v-else :src="f.thumb_url || f.url" alt="" :class="one() ? 'max-h-[150px] max-w-[200px]' : 'size-full object-cover'" @error="f.state = 'expired'">
      </button>
      <button v-else type="button" :disabled="!!gone(f)" class="flex h-14 max-w-[220px] items-center gap-2 rounded-md border bg-muted/40 px-2.5 text-left disabled:opacity-60" @click="$emit('view', f)">
        <FileText aria-hidden="true" class="size-5 shrink-0 text-muted-foreground" />
        <span class="min-w-0"><span class="block truncate text-[13px] leading-5" :title="f.name">{{ midName(f.name) }}</span><span class="block text-[11px] max-[600px]:text-xs leading-4 text-muted-foreground">{{ gone(f) ? `${gone(f)}，无法打开` : sizeText(f.size) }}</span></span>
      </button>
    </li>
  </ul>
</template>
