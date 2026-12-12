<script setup>
// 列表上方的分面筛选（多选 Popover），样式同项目 / 服务商页。opts: [{ v, t, n }]。
// 两种用法：set = 调用方的 reactive(Set)；或 v-model:sel = 数组（服务端列表 useServerList 的多值筛选）。
import { computed } from 'vue'
import { CirclePlus, Check } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
const props = defineProps({ label: String, fkey: String, set: Object, sel: Array, opts: Array })
const emit = defineEmits(['update:sel'])
const has = (v) => (props.sel ? props.sel.includes(v) : props.set.has(v))
const size = computed(() => (props.sel ? props.sel.length : props.set.size))
function toggle(v) {
  if (props.sel) emit('update:sel', props.sel.includes(v) ? props.sel.filter((x) => x !== v) : [...props.sel, v])
  else if (props.set.has(v)) props.set.delete(v)
  else props.set.add(v)
}
function clear() { if (props.sel) emit('update:sel', []); else props.set.clear() }
</script>

<template>
  <Popover :modal="false">
    <PopoverTrigger as-child>
      <Button variant="outline" size="sm" class="h-9 border-dashed" :data-testid="`facet-${fkey}`">
        <CirclePlus />{{ label }}
        <template v-if="size"><span class="mx-1 h-4 w-px bg-border" /><Badge variant="secondary" class="max-w-40 truncate rounded-sm px-1 font-normal">{{ size > 2 ? `已选 ${size}` : opts.filter((o) => has(o.v)).map((o) => o.t).join('、') }}</Badge></template>
      </Button>
    </PopoverTrigger>
    <PopoverContent align="start" class="max-h-80 w-64 overflow-y-auto p-1">
      <button v-for="o in opts" :key="o.v" type="button" role="checkbox" :aria-checked="has(o.v)" :data-testid="`opt-${fkey}-${o.v}`" class="flex w-full items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-accent" @click="toggle(o.v)">
        <span class="flex size-4 shrink-0 items-center justify-center rounded-[4px] border" :class="has(o.v) ? 'border-primary bg-primary text-primary-foreground' : 'border-input'"><Check v-if="has(o.v)" class="size-3" /></span>
        <span class="flex-1 truncate text-left">{{ o.t }}</span><span class="text-xs tabular-nums text-muted-foreground">{{ o.n }}</span>
      </button>
      <p v-if="!opts.length" class="px-2 py-1.5 text-sm text-muted-foreground">无</p>
      <button v-if="size" type="button" class="mt-1 w-full border-t px-2 pt-1.5 pb-1 text-center text-sm hover:bg-accent" @click="clear">清除筛选</button>
    </PopoverContent>
  </Popover>
</template>
