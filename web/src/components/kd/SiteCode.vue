<script setup>
// 站点编码（站码，st-xxxxxxxx）：页头不再直接显示（现场的人看不懂，规划条目 22），运维对账要看时：
// - 电脑：鼠标悬停在图标上就出；悬停着点一下 = 固定住（好去选中复制），再点一下或点别处收起；键盘聚焦后回车 / 空格开。
//   不管怎么开的，按一下 Esc 就收（悬停出来的内容要能用键盘直接收掉）。
// - 手机没有悬停：点一下图标弹出同一个小浮层，点别处收起。可点区域在窄屏（≤ 600px）和触屏设备上是 40px（看得见的图标仍是
//   16px），两种情况都用负外边距抵掉多出来的高度，标题行不被撑高。
import { ref } from 'vue'
import { Info } from '@lucide/vue'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'

defineProps({ code: { type: String, default: '' } })
const open = ref(false)
let hovering = false, pinned = false
function hover(e, on) {
  if (e.pointerType !== 'mouse') return   // 触屏点一下也会先来一次 pointerenter：不当悬停，交给点击
  hovering = on
  if (!pinned) open.value = on
}
function onOpen(v) {
  if (!v && hovering && !pinned) { pinned = true; return }   // 悬停时已经开着，这一下点击是「固定」，不是关
  pinned = v
  open.value = v
}
function onEsc() {   // Esc 永远是收：不走上面「悬停时关 = 固定」那条；鼠标还停在图标上也不再弹，移开再移回来才弹
  hovering = false
  pinned = false
  open.value = false
}
</script>

<template>
  <Popover v-if="code" :open="open" :modal="false" @update:open="onOpen">
    <PopoverTrigger as-child>
      <button type="button" data-testid="site-code" :aria-label="`站点编码 ${code}`"
              class="inline-flex size-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none max-[600px]:-my-2 max-[600px]:-ml-1.5 max-[600px]:size-10 pointer-coarse:-my-2 pointer-coarse:-ml-1.5 pointer-coarse:size-10"
              @pointerenter="hover($event, true)" @pointerleave="hover($event, false)">
        <Info class="size-4" aria-hidden="true" />
      </button>
    </PopoverTrigger>
    <PopoverContent side="bottom" align="start" data-testid="site-code-pop" class="flex w-auto items-center gap-2 px-3 py-2 font-sans text-xs font-normal tracking-normal" @open-auto-focus.prevent @escape-key-down="onEsc">
      <span class="text-muted-foreground">站点编码</span><span class="font-mono font-medium select-all">{{ code }}</span>
    </PopoverContent>
  </Popover>
</template>
