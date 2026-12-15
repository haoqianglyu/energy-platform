<script setup>
// 孪生图编辑器 F1：对齐 / 等距按钮组（编辑器设计 §4.5，视觉稿 f4-multi）。顶栏和右栏共用：选中 ≥ 2 个才亮（等距要 ≥ 3 个）。
// 悬停 / 聚焦抛 hover(键)，画布上预告结果；离开抛 hover(null)。点了抛 run(键)。
import { AlignStartVertical, AlignCenterVertical, AlignEndVertical, AlignStartHorizontal, AlignCenterHorizontal, AlignEndHorizontal,
  AlignHorizontalDistributeCenter, AlignVerticalDistributeCenter } from '@lucide/vue'
import { ALIGNS, DISTS } from './align.js'
import { kbd } from './keys.js'

const props = defineProps({ n: { type: Number, default: 0 }, big: Boolean, tips: { type: Object, default: () => ({}) } })
const emit = defineEmits(['run', 'hover'])
const ICON = { left: AlignStartVertical, hcenter: AlignCenterVertical, right: AlignEndVertical, top: AlignStartHorizontal, vcenter: AlignCenterHorizontal, bottom: AlignEndHorizontal,
  x: AlignHorizontalDistributeCenter, y: AlignVerticalDistributeCenter }
const off = (k) => props.n < (k === 'x' || k === 'y' ? 3 : 2)
const why = (k) => (props.n < 2 ? kbd('选中 2 个以上才能对齐（框选或按住 ⇧ 点选）') : k === 'x' || k === 'y' ? '等距要选中 3 个以上' : '')
</script>

<template>
  <div v-if="!big" class="inline-flex flex-none items-center rounded-lg bg-muted/60 p-0.5" role="group" aria-label="对齐和等距" data-testid="twin-align-top">
    <button v-for="a in [...ALIGNS, ...DISTS]" :key="a.k" type="button" :disabled="off(a.k)" :aria-label="a.label" :title="off(a.k) ? `${a.label}：${why(a.k)}` : tips[a.k] || a.label"
            class="inline-flex size-7 items-center justify-center rounded-md text-foreground hover:bg-background disabled:pointer-events-none disabled:opacity-35" :data-testid="`twin-align-${a.k}`"
            @click="emit('run', a.k)" @pointerenter="emit('hover', a.k)" @pointerleave="emit('hover', null)" @focus="emit('hover', a.k)" @blur="emit('hover', null)">
      <component :is="ICON[a.k]" class="size-4" /></button>
  </div>
  <div v-else data-testid="twin-align-panel">
    <h4 class="mb-2 flex items-center text-xs font-medium text-muted-foreground">对齐<span class="ml-auto font-normal">以最靠边的那个为准</span></h4>
    <div class="grid grid-cols-6 gap-1.5" role="group" aria-label="对齐">
      <button v-for="a in ALIGNS" :key="a.k" type="button" :disabled="off(a.k)" :aria-label="a.label" :title="tips[a.k] || a.label"
              class="inline-flex h-9 items-center justify-center rounded-md border bg-card hover:bg-muted disabled:opacity-40" :data-testid="`twin-palign-${a.k}`"
              @click="emit('run', a.k)" @pointerenter="emit('hover', a.k)" @pointerleave="emit('hover', null)" @focus="emit('hover', a.k)" @blur="emit('hover', null)">
        <component :is="ICON[a.k]" class="size-4" /></button>
    </div>
    <h4 class="mt-4 mb-2 text-xs font-medium text-muted-foreground">等距</h4>
    <div class="grid grid-cols-2 gap-1.5" role="group" aria-label="等距">
      <button v-for="a in DISTS" :key="a.k" type="button" :disabled="off(a.k)" :title="off(a.k) ? why(a.k) : tips[a.k] || a.label"
              class="inline-flex h-9 items-center justify-center gap-1.5 rounded-md border bg-card text-[13px] font-medium hover:bg-muted disabled:opacity-40" :data-testid="`twin-palign-${a.k}`"
              @click="emit('run', a.k)" @pointerenter="emit('hover', a.k)" @pointerleave="emit('hover', null)" @focus="emit('hover', a.k)" @blur="emit('hover', null)">
        <component :is="ICON[a.k]" class="size-4" />{{ a.label }}</button>
    </div>
  </div>
</template>
