<script setup>
// 孪生图编辑器 F2：用键盘连管道（编辑器设计 §6「画管道（完整档）」：选中设备按 ⇧P）。两个列表：先选从这台的哪个接口出，
// 再选接到哪台设备的哪个接口；↑ ↓ 选，↵ 在第一个列表里跳到第二个、在第二个里完成。用原生的列表框（select size），读屏和键盘都现成。
// 只列空着的接口；连不连得上由编辑器再判一次（canConnect）。
import { ref, watch, nextTick } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'

const props = defineProps({ open: Boolean, name: String, from: { type: Array, default: () => [] }, to: { type: Array, default: () => [] } })
const emit = defineEmits(['update:open', 'connect'])
const a = ref(''), b = ref(''), first = ref(null), second = ref(null)
const key = (o) => `${o.id}:${o.port}`
watch(() => props.open, async (o) => {
  if (!o) return
  a.value = props.from[0] ? key(props.from[0]) : ''; b.value = props.to[0] ? key(props.to[0]) : ''
  await nextTick(); first.value?.focus()
})
function done() {
  const f = props.from.find((o) => key(o) === a.value), t = props.to.find((o) => key(o) === b.value)
  if (f && t) emit('connect', { id: f.id, port: f.port }, { id: t.id, port: t.port })
}
const LIST = 'w-full rounded-md border border-input bg-background p-1 text-[13px] outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30'
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="sm:max-w-md" data-testid="twin-pipe-keys">
      <DialogHeader><DialogTitle>用键盘连管道</DialogTitle>
        <DialogDescription>从「{{ name }}」接出。↑ ↓ 选，↵ 下一步；第二个列表里按 ↵ 连上。</DialogDescription></DialogHeader>
      <p v-if="!from.length" class="text-[13px] text-muted-foreground" data-testid="twin-pipe-keys-none">这台设备的接口都已经接了管。要分支，拖一个「分气块」上来。</p>
      <template v-else>
        <label class="block text-xs font-medium text-muted-foreground" for="twin-pk-from">从这个接口出</label>
        <select id="twin-pk-from" ref="first" v-model="a" :size="Math.min(5, Math.max(2, from.length))" :class="LIST" data-testid="twin-pk-from" @keydown.enter.prevent="second?.focus()">
          <option v-for="o in from" :key="key(o)" :value="key(o)">{{ o.label }}</option>
        </select>
        <label class="block text-xs font-medium text-muted-foreground" for="twin-pk-to">接到</label>
        <select id="twin-pk-to" ref="second" v-model="b" :size="Math.min(8, Math.max(2, to.length))" :class="LIST" data-testid="twin-pk-to" @keydown.enter.prevent="done">
          <option v-for="o in to" :key="key(o)" :value="key(o)">{{ o.label }}</option>
        </select>
        <p v-if="!to.length" class="text-[13px] text-muted-foreground">图上别的设备没有空着的接口了。</p>
      </template>
      <DialogFooter class="gap-2"><Button variant="ghost" @click="emit('update:open', false)">取消</Button>
        <Button :disabled="!a || !b" data-testid="twin-pk-ok" @click="done">连上</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
