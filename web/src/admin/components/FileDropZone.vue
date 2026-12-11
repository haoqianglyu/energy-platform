<script>
// 页面级拦截：有拖放区挂着时，文件拖到区外不让浏览器直接打开（dragover 标成「不能放」，drop 吞掉）。
// 区内的 dragover 已经 preventDefault，这里看 defaultPrevented 放过；只管拖文件，拖文字不动。几个拖放区共用一对监听，最后一个卸掉时移除。
let guards = 0
const isFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files')
function guard(e) {
  if (e.defaultPrevented || !isFiles(e)) return
  e.preventDefault()
  if (e.dataTransfer) e.dataTransfer.dropEffect = 'none'
}
// accept 跟 <input type=file accept> 同写法：.xlsx 按扩展名；image/png 按文件类型，类型为空时（有的系统拖进来不带）退回扩展名 .png
export function accepts(accept, f) {
  const name = (f.name || '').toLowerCase()
  return accept.split(',').map((t) => t.trim().toLowerCase()).filter(Boolean).some((t) =>
    t.startsWith('.') ? name.endsWith(t) : t.endsWith('/*') ? (f.type || '').startsWith(t.slice(0, -1)) : (f.type ? f.type === t : name.endsWith(`.${t.split('/')[1]}`)))
}
export const acceptText = (accept) => [...new Set(accept.split(',').map((t) => t.trim().replace(/^\./, '').split('/').pop()).filter(Boolean))].join(' / ')
</script>

<script setup>
// 文件拖放区（强哥 12/11：上传处给拖拽，不一定要去点选择）：虚线框包住原来的选择文件区域，拖进来高亮、显示「松开上传」。
// 只收一个文件、类型按 accept；合格的发 file 事件（父组件交给原来的选择文件流程），不合格的发 reject 并在框里提示（hideError 时父组件自己显示）。
// 框里的提示在下一次拖放、或用按钮选了文件（里面的 input change 冒泡上来）时清掉。
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { cn } from '@/lib/utils'

const props = defineProps({ accept: { type: String, required: true }, disabled: Boolean, as: { type: String, default: 'div' }, hint: { type: String, default: '' }, hideError: Boolean, class: { type: [String, Array, Object], default: '' } })
const emit = defineEmits(['file', 'reject'])
const depth = ref(0), err = ref('')
const over = computed(() => depth.value > 0 && !props.disabled)
const enter = (e) => { if (isFiles(e) && !props.disabled) { e.preventDefault(); depth.value++ } }
const leave = (e) => { if (isFiles(e)) depth.value = Math.max(0, depth.value - 1) }
function overHere(e) {
  if (!isFiles(e) || props.disabled) return
  e.preventDefault(); e.dataTransfer.dropEffect = 'copy'
}
function drop(e) {
  if (!isFiles(e)) return
  e.preventDefault(); depth.value = 0
  if (props.disabled) return
  const fs = [...(e.dataTransfer.files || [])]
  const bad = fs.length > 1 ? `一次只能放一个文件，刚才拖进来 ${fs.length} 个，请只拖一个。`
    : !fs.length ? '没读到文件，请再拖一次，或点按钮选择文件。'
      : !accepts(props.accept, fs[0]) ? `「${fs[0].name}」不是 ${acceptText(props.accept)} 文件，只能上传 ${acceptText(props.accept)}。` : ''
  err.value = bad
  if (bad) emit('reject', bad); else emit('file', fs[0])
}
onMounted(() => { if (!guards++) { window.addEventListener('dragover', guard); window.addEventListener('drop', guard) } })
onBeforeUnmount(() => { if (!--guards) { window.removeEventListener('dragover', guard); window.removeEventListener('drop', guard) } })
</script>

<template>
  <component :is="as" :class="cn('relative rounded-lg border border-dashed border-muted-foreground/40 p-3 transition-colors', over && 'border-primary bg-primary/5', props.class)" data-testid="dropzone" :data-over="over || undefined"
             @dragenter="enter" @dragleave="leave" @dragover="overHere" @drop="drop" @change="err = ''">
    <slot />
    <p v-if="hint" class="mt-2 text-xs text-muted-foreground max-md:hidden" data-testid="dropzone-hint">{{ hint }}</p>
    <p v-if="err && !hideError" class="mt-2 text-sm text-destructive" role="alert" data-testid="dropzone-error">{{ err }}</p>
    <div v-if="over" class="pointer-events-none absolute inset-0 grid place-items-center rounded-lg bg-background/80 text-sm font-medium text-primary" data-testid="dropzone-over">松开上传</div>
  </component>
</template>
