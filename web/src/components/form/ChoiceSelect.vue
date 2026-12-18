<script setup>
// 单选下拉（我们自己的，不用浏览器原生的下拉；原生的在各浏览器、手机上样子都不一样）。要搜索的长列表用 Combobox.vue。
// options：[值, 文字, { disabled }?] 或 { value, label, disabled }；分组写 { group: '组名', items: [...] }。
// 值可以是 ''、数字或任意对象（内部按下标对应，reka 的 SelectItem 不接受空串）；当前值不在选项里时显示 placeholder。
// class 给触发按钮（宽度等），其余属性（id、aria-label、data-testid、aria-invalid…）也给触发按钮。
import { computed } from 'vue'
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from '@/components/ui/select'
import { cn } from '@/lib/utils'

defineOptions({ inheritAttrs: false })
const model = defineModel({ type: null })
const props = defineProps({ options: { type: Array, default: () => [] }, placeholder: { type: String, default: '请选择' }, disabled: Boolean, class: null, contentClass: null })
const emit = defineEmits(['change'])

const norm = (o) => (Array.isArray(o) ? { value: o[0], label: o[1], disabled: !!o[2]?.disabled } : { value: o.value, label: o.label, disabled: !!o.disabled })
const groups = computed(() => {
  const out = []; let i = 0
  const take = (list) => list.map((o) => ({ ...norm(o), key: String(i++) }))
  for (const o of props.options) {
    if (o && !Array.isArray(o) && Array.isArray(o.items)) out.push({ label: o.group, items: take(o.items) })
    else if (out.length && out.at(-1).label == null) out.at(-1).items.push(...take([o]))
    else out.push({ label: null, items: take([o]) })
  }
  return out
})
const flat = computed(() => groups.value.flatMap((g) => g.items))
const at = computed(() => flat.value.find((o) => o.value === model.value))
const key = computed({
  get: () => at.value?.key ?? '',   // 没选中时给 ''（reka 当没选、显示占位），不给 undefined：那样 reka 会自己记值，勾选标记和外面对不上
  set: (k) => { const o = flat.value.find((x) => x.key === k); if (o && o.value !== model.value) { model.value = o.value; emit('change', o.value) } },
})
// 原生 select 放在 <fieldset disabled> 里会跟着禁用；reka 的触发按钮在 pointerdown 就打开、只看自己的 disabled，这里补上
// 鼠标在 pointerdown 打开、触屏在 pointerup 打开、键盘 ↵ / 空格 / ↑ ↓ 打开：三处都拦
function lockedByFieldset(e) { if (e.currentTarget?.closest?.('fieldset[disabled]')) { e.stopImmediatePropagation(); e.preventDefault() } }
function lockedKey(e) { if (['Enter', ' ', 'ArrowDown', 'ArrowUp'].includes(e.key)) lockedByFieldset(e) }
// 值按 === 比（原生 select 是按字符串比）：选项的值和 v-model 的类型要一致
// 测试和调试用：当前选项文字、全部选项
// pick(i)：按第 i 项走一遍和点选一样的路（禁用项不选），测试用
defineExpose({ labels: () => flat.value.map((o) => o.label), values: () => flat.value.map((o) => o.value), label: () => at.value?.label ?? '',
  pick: (i) => { const o = flat.value[i]; if (o && !o.disabled && !props.disabled) key.value = o.key; return !!o && !o.disabled && !props.disabled } })
</script>

<template>
  <Select v-model="key" :disabled="disabled">
    <SelectTrigger v-bind="$attrs" @pointerdown.capture="lockedByFieldset" @pointerup.capture="lockedByFieldset" @keydown.capture="lockedKey" :class="cn('w-full min-w-0 max-md:h-10! max-md:text-base dark:bg-input/[0.13]', props.class)" :data-value="at ? String(at.value) : ''">
      <SelectValue :placeholder="placeholder" class="min-w-0 truncate">{{ at ? at.label : placeholder }}</SelectValue>
    </SelectTrigger>
    <SelectContent :class="cn('max-h-[min(22rem,var(--reka-select-content-available-height))]', contentClass)">
      <template v-for="(g, gi) in groups" :key="gi">
        <SelectGroup v-if="g.label != null"><SelectLabel>{{ g.label }}</SelectLabel>
          <SelectItem v-for="o in g.items" :key="o.key" :value="o.key" :disabled="o.disabled" class="max-md:min-h-10">{{ o.label }}</SelectItem></SelectGroup>
        <template v-else><SelectItem v-for="o in g.items" :key="o.key" :value="o.key" :disabled="o.disabled" class="max-md:min-h-10">{{ o.label }}</SelectItem></template>
      </template>
    </SelectContent>
  </Select>
</template>
