<script setup>
// 多选：选中的一个个列出来，点开勾选。options：[[值, 文字]]
import { Check, ChevronDown, X } from '@lucide/vue'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
const props = defineProps({ modelValue: { type: Array, required: true }, options: { type: Array, required: true }, label: { type: String, required: true }, path: { type: String, required: true }, bad: Boolean })
const emit = defineEmits(['update:modelValue'])
const name = (v) => props.options.find(([x]) => x === v)?.[1] ?? v
const toggle = (v) => emit('update:modelValue', props.modelValue.includes(v) ? props.modelValue.filter((x) => x !== v) : [...props.modelValue, v])
</script>
<template>
  <div class="flex min-h-9 min-w-0 items-center gap-1 rounded-md border border-input bg-card py-1 pl-1.5 text-sm shadow-xs max-md:min-h-11 max-md:text-base" :class="bad && 'border-destructive'">
    <div class="flex min-w-0 flex-1 flex-wrap items-center gap-1">
      <span v-for="v in modelValue" :key="v" class="flex max-w-full min-w-0 items-center rounded bg-secondary pl-2"><span class="min-w-0 truncate">{{ name(v) }}</span>
        <button type="button" :aria-label="`去掉${name(v)}`" class="flex size-6 shrink-0 items-center justify-center text-muted-foreground hover:text-foreground max-md:size-10" @click="toggle(v)"><X class="size-3.5" /></button></span>
      <span v-if="!modelValue.length" class="px-1.5 text-muted-foreground">请选择</span>
    </div>
    <Popover :modal="false">
      <PopoverTrigger as-child><button type="button" :aria-label="`选${label}`" :data-path="path" class="flex h-7 w-9 shrink-0 items-center justify-center rounded outline-none focus-visible:ring-3 focus-visible:ring-ring/50 max-md:size-10"><ChevronDown class="size-4 opacity-50" /></button></PopoverTrigger>
      <PopoverContent align="end" class="max-h-80 w-72 overflow-y-auto p-1">
        <button v-for="[v, t] in options" :key="v" type="button" role="checkbox" :aria-checked="modelValue.includes(v)" class="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-accent max-md:min-h-11 max-md:text-base" @click="toggle(v)">
          <span class="flex size-4 shrink-0 items-center justify-center rounded-[4px] border" :class="modelValue.includes(v) ? 'border-primary bg-primary text-primary-foreground' : 'border-input'"><Check v-if="modelValue.includes(v)" class="size-3" /></span><span class="min-w-0 break-words">{{ t }}</span></button>
        <p v-if="!options.length" class="px-2 py-1.5 text-sm text-muted-foreground">本项目没有能用的设备</p>
      </PopoverContent>
    </Popover>
  </div>
</template>
