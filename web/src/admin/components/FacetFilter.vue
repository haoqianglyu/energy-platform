<script setup>
// 列表上方的分面筛选（多选 Popover），样式同项目 / 代理商页。opts: [{ v, t, n }]；set 是调用方的 reactive(Set)。
import { CirclePlus, Check } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
defineProps({ label: String, fkey: String, set: Object, opts: Array })
const toggle = (set, v) => (set.has(v) ? set.delete(v) : set.add(v))
</script>

<template>
  <Popover :modal="false">
    <PopoverTrigger as-child>
      <Button variant="outline" size="sm" class="h-9 border-dashed" :data-testid="`facet-${fkey}`">
        <CirclePlus />{{ label }}
        <template v-if="set.size"><span class="mx-1 h-4 w-px bg-border" /><Badge variant="secondary" class="rounded-sm px-1 font-normal">{{ set.size > 2 ? `已选 ${set.size}` : opts.filter((o) => set.has(o.v)).map((o) => o.t).join('、') }}</Badge></template>
      </Button>
    </PopoverTrigger>
    <PopoverContent align="start" class="max-h-80 w-64 overflow-y-auto p-1">
      <button v-for="o in opts" :key="o.v" type="button" role="checkbox" :aria-checked="set.has(o.v)" :data-testid="`opt-${fkey}-${o.v}`" class="flex w-full items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-accent" @click="toggle(set, o.v)">
        <span class="flex size-4 shrink-0 items-center justify-center rounded-[4px] border" :class="set.has(o.v) ? 'border-primary bg-primary text-primary-foreground' : 'border-input'"><Check v-if="set.has(o.v)" class="size-3" /></span>
        <span class="flex-1 truncate text-left">{{ o.t }}</span><span class="text-xs tabular-nums text-muted-foreground">{{ o.n }}</span>
      </button>
      <button v-if="set.size" type="button" class="mt-1 w-full border-t px-2 pt-1.5 pb-1 text-center text-sm hover:bg-accent" @click="set.clear()">清除筛选</button>
    </PopoverContent>
  </Popover>
</template>
