<script setup>
// 可搜索的下拉（Popover + Command）。options: [{ value, label, group?, hint? }]；有 group 时分组显示，触发器显示「group / label」。
// 非模态（:modal="false"），弹层 portal 到 body、z-[80]，放在 Dialog / Sheet 里不会被裁切或压在遮罩下。
import { ref, computed, nextTick, useId } from 'vue'
import { Check, ChevronsUpDown } from '@lucide/vue'
import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/popover'
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from '@/components/ui/command'
import { cn } from '@/lib/utils'

defineOptions({ inheritAttrs: false })
const model = defineModel({ type: null })
const props = defineProps({
  options: { type: Array, default: () => [] }, placeholder: { type: String, default: '请选择…' },
  searchPlaceholder: { type: String, default: '输入搜索…' }, empty: { type: String, default: '没有匹配项' },
  clearText: String, remote: Boolean, groupInTrigger: { type: Boolean, default: true }, disabled: Boolean, invalid: Boolean, id: String, class: null, contentClass: null,
})
const emit = defineEmits(['blur', 'change', 'search'])   // search：搜索框输入（远程搜索用）；remote = 选项由服务端按搜索词筛，本地不再按显示名过滤
const open = ref(false)
// 无障碍：用 PopoverAnchor + 手动开关（PopoverTrigger 默认 aria-haspopup=dialog、aria-controls 指向弹层 dialog），ARIA 与回焦都自己管。
// 触发按钮 role=combobox + aria-haspopup=listbox + aria-expanded + aria-controls → 列表；搜索框同样 aria-controls → 列表（aria-activedescendant 由 reka 维护）。
const uid = useId()
const listId = `${uid}-listbox`
const triggerEl = ref(null)
// 点触发按钮本身不算「点外面」，交给 toggle 处理，避免关了又开。
let outside = false
function onOutside(e) { if (triggerEl.value?.contains(e.target)) e.preventDefault(); else outside = true }
// PopoverAnchor 不登记 triggerElement，reka 关闭时不会还焦点：Escape / 选中后自己还给触发按钮（点外面别的控件时不抢）
function onCloseFocus(e) { e.preventDefault(); if (!outside) triggerEl.value?.focus(); outside = false }
const selected = computed(() => props.options.find((o) => o.value === model.value))
const groups = computed(() => {
  const m = new Map()
  for (const o of props.options) { const g = o.group ?? ''; if (!m.has(g)) m.set(g, []); m.get(g).push(o) }
  return [...m]
})
function choose(o) { const changed = o.value !== model.value; model.value = o.value; open.value = false; outside = false; nextTick(() => triggerEl.value?.focus()); if (changed) emit('change', o.value) }
function onOpen(v) { open.value = v; if (!v) nextTick(() => { emit('search', ''); emit('blur') }) }
</script>

<template>
  <Popover :open="open" :modal="false" @update:open="onOpen">
    <PopoverAnchor as-child>
      <button ref="triggerEl" :id="id" type="button" role="combobox" :aria-expanded="open" aria-haspopup="listbox" :aria-controls="listId" :disabled="disabled" :aria-invalid="invalid || undefined" v-bind="$attrs"
        :class="cn('flex h-9 w-full min-w-0 items-center gap-2 rounded-md border border-input bg-transparent px-3 text-left text-sm shadow-xs outline-none transition-[color,box-shadow] focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:bg-input/[0.13] dark:hover:bg-input/[0.21]', props.class)"
        @click="onOpen(!open)" @keydown.down.prevent="onOpen(true)">
        <span v-if="selected" class="min-w-0 flex-1 truncate"><span v-if="selected.group && groupInTrigger" class="text-muted-foreground">{{ selected.group }} / </span>{{ selected.label }}</span>
        <span v-else class="flex-1 truncate text-muted-foreground">{{ placeholder }}</span>
        <ChevronsUpDown class="size-4 shrink-0 opacity-50" />
      </button>
    </PopoverAnchor>
    <PopoverContent align="start" :collision-padding="12" data-slot="combobox-content" role="presentation" :aria-label="searchPlaceholder" @interact-outside="onOutside" @close-auto-focus="onCloseFocus"
      :class="cn('z-[80] w-(--reka-popover-trigger-width) min-w-[15rem] max-w-[calc(100vw-24px)] p-0', contentClass)">
      <Command :model-value="model" :should-filter="!remote">
        <CommandInput :placeholder="searchPlaceholder" role="combobox" aria-autocomplete="list" aria-expanded="true" :aria-controls="listId" :aria-label="searchPlaceholder" @input="(e) => emit('search', e.target.value)" />
        <CommandList :id="listId" :aria-labelledby="id || undefined" class="max-h-[min(18rem,calc(var(--reka-popover-content-available-height)-3rem))]">
          <CommandEmpty>{{ empty }}</CommandEmpty>
          <CommandGroup v-if="clearText && model !== '' && model != null"><CommandItem value="__clear" class="text-muted-foreground" @select="choose({ value: '' })">{{ clearText }}</CommandItem></CommandGroup>
          <CommandGroup v-for="[g, items] in groups" :key="g" :heading="g || undefined">
            <CommandItem v-for="o in items" :key="o.value" :value="o.value" :data-testid="`opt-${o.value}`" @select="choose(o)">
              <span class="min-w-0 flex-1 truncate">{{ o.label }}<span v-if="o.group" class="sr-only"> {{ o.group }}</span></span>
              <span v-if="o.hint" class="shrink-0 text-xs text-muted-foreground">{{ o.hint }}</span>
              <Check :class="cn('size-4 shrink-0', o.value === model ? 'opacity-100' : 'opacity-0')" />
            </CommandItem>
          </CommandGroup>
        </CommandList>
      </Command>
    </PopoverContent>
  </Popover>
</template>
