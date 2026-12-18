<script setup>
// 输入框 + 自己的提示下拉（替代原生 datalist，不弹系统菜单）：照样手填，也能从列表点选 / 方向键选、回车填入。
// options：字符串 / 数字，或 { value, label }（label 灰色显示在值后面，也参与筛选）。打开时先列全部，打字后按包含筛。
// class 和其余属性（id、type、placeholder、maxlength、aria-*、data-testid…）给输入框；v-model 的 .number / .trim 照常生效。
import { ref, computed, useId } from 'vue'
import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/popover'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'

defineOptions({ inheritAttrs: false })
const model = defineModel({ type: null })
const props = defineProps({ options: { type: Array, default: () => [] }, class: null, mono: Boolean, limit: { type: Number, default: 60 } })
const open = ref(false), typed = ref(false), active = ref(-1)
const listId = `${useId()}-suggest`
const wrap = ref(null)
const all = computed(() => props.options.map((o) => (o != null && typeof o === 'object'
  ? { raw: o.value, value: String(o.value), label: o.label ? String(o.label) : '' } : { raw: o, value: String(o), label: '' })))
const shown = computed(() => {
  const q = typed.value ? String(model.value ?? '').trim().toLowerCase() : ''
  const l = q ? all.value.filter((o) => o.value.toLowerCase().includes(q) || o.label.toLowerCase().includes(q)) : all.value
  return l.slice(0, props.limit)
})
const isOpen = computed(() => open.value && shown.value.length > 0)
const inputEl = () => wrap.value?.querySelector('input')
function show() { const el = inputEl(); if (!el || el.disabled || el.readOnly || el.closest('fieldset[disabled]')) return; open.value = true }
function hide() { open.value = false; typed.value = false; active.value = -1 }
function pick(o) { model.value = o.raw; hide() }
function onInput() { typed.value = true; active.value = -1; show() }
function onKey(e) {
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault()
    if (!isOpen.value) { show(); active.value = e.key === 'ArrowDown' ? 0 : shown.value.length - 1; return }
    const n = shown.value.length
    active.value = e.key === 'ArrowDown' ? (active.value + 1) % n : (active.value <= 0 ? n - 1 : active.value - 1)
  } else if (e.key === 'Enter' && isOpen.value && active.value >= 0) {
    e.preventDefault(); pick(shown.value[active.value])
  } else if (e.key === 'Escape' && isOpen.value) {
    e.stopPropagation(); hide()                                   // 只收提示，不关外面的对话框
  } else if (e.key === 'Tab') hide()
}
// 点输入框本身不算「点外面」
const onOutside = (e) => { const t = e.detail?.originalEvent?.target ?? e.target; if (wrap.value?.contains(t)) e.preventDefault(); else hide() }
defineExpose({ values: () => shown.value.map((o) => o.raw), pick: (i) => shown.value[i] && pick(shown.value[i]), open: show })
</script>

<template>
  <div ref="wrap" class="min-w-0"><!-- ref 不放在 as-child 的元素上：reka 合并 ref 后这里会拿到 null -->
  <Popover :open="isOpen" :modal="false">
    <PopoverAnchor as-child>
      <div class="min-w-0">
        <Input v-model="model" v-bind="$attrs" :class="props.class" autocomplete="off" role="combobox" aria-autocomplete="list" :aria-expanded="isOpen" :aria-controls="listId"
          :aria-activedescendant="isOpen && active >= 0 ? `${listId}-${active}` : undefined"
          @focus="show" @click="show" @input="onInput" @keydown="onKey" @blur="hide" />
      </div>
    </PopoverAnchor>
    <PopoverContent align="start" :collision-padding="12" data-slot="suggest-content" class="z-[80] w-(--reka-popover-trigger-width) min-w-[10rem] max-w-[calc(100vw-24px)] p-1"
      @open-auto-focus.prevent @close-auto-focus.prevent @interact-outside="onOutside">
      <ul :id="listId" role="listbox" class="max-h-[min(16rem,var(--reka-popover-content-available-height))] overflow-y-auto">
        <li v-for="(o, i) in shown" :id="`${listId}-${i}`" :key="o.value" role="option" :aria-selected="i === active" :data-value="o.value"
          :class="cn('flex cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-sm max-md:min-h-10', i === active && 'bg-accent text-accent-foreground')"
          @pointerdown.prevent @click="pick(o)" @pointermove="active = i">
          <span :class="cn('min-w-0 truncate', mono && 'font-mono')">{{ o.value }}</span><span v-if="o.label" class="min-w-0 truncate text-xs text-muted-foreground">{{ o.label }}</span>
        </li>
      </ul>
    </PopoverContent>
  </Popover>
  </div>
</template>
