<script setup>
// 复制编码的小按钮（确认框、详情页页头用）：点一下写入剪贴板，弹「已复制」提示。
import { ref, onBeforeUnmount } from 'vue'
import { Copy, Check } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'

const props = defineProps({ value: { type: String, required: true }, label: { type: String, default: '编码' } })
const done = ref(false)
let timer
onBeforeUnmount(() => clearTimeout(timer))
async function copy() {
  try {
    await navigator.clipboard.writeText(props.value)
    toast.success('已复制', { description: props.value })
    done.value = true; clearTimeout(timer); timer = setTimeout(() => (done.value = false), 1500)
  } catch { toast.error(`没能复制，请手动选中${props.label}`) }
}
</script>

<template>
  <Button type="button" variant="ghost" size="icon-xs" class="text-muted-foreground hover:text-foreground" :aria-label="`复制${label} ${value}`" :title="`复制${label}`" data-testid="copy-code" @click.stop="copy">
    <Check v-if="done" /><Copy v-else />
  </Button>
</template>
