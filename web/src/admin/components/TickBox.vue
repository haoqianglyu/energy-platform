<script setup>
// 手机上也好点的勾选框（P1-14）：原生 checkbox 藏起来（键盘、读屏照常），点的是整块标签，md 以下 40px 见方。
// 属性（data-testid、aria-label、@change）落在原生 input 上；class 给外层标签。
import { Check } from '@lucide/vue'

defineOptions({ inheritAttrs: false })
defineProps({ checked: Boolean, disabled: Boolean, class: { type: [String, Array, Object], default: '' } })
</script>

<template>
  <label :class="['inline-flex min-h-10 min-w-10 cursor-pointer items-center gap-2 md:min-h-6 md:min-w-6', disabled && 'cursor-not-allowed opacity-50', $props.class]">
    <input type="checkbox" class="peer sr-only" :checked="checked" :disabled="disabled" v-bind="$attrs" />
    <span aria-hidden="true" class="grid size-4 shrink-0 place-items-center rounded-[4px] border border-primary/70 bg-background text-primary-foreground peer-checked:bg-primary peer-focus-visible:ring-[3px] peer-focus-visible:ring-ring/50 [&>svg]:opacity-0 peer-checked:[&>svg]:opacity-100"><Check class="size-3.5" /></span>
    <slot />
  </label>
</template>
