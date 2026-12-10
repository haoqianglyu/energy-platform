<script setup>
// 问题清单的行（界面设计 1.4）：错误红色圆叉 / 提醒琥珀三角 / 提示灰色圆 i；对象名粗体 + 一句话；导入时带「文档里的位置」。
// 页签、发布弹窗、导入弹窗共用。locate：点整行在预览图上定位（有对应设备时）；PR-6 没有编辑器，不显示右侧动作。
import { CircleX, TriangleAlert, Info } from '@lucide/vue'
import { LEVEL } from '../twin.js'
defineProps({ rows: Array, locate: Boolean, showPath: Boolean })
const emit = defineEmits(['locate'])
const ICON = { error: [CircleX, 'text-destructive'], warn: [TriangleAlert, 'text-warning-ink'], info: [Info, 'text-muted-foreground'] }
</script>

<template>
  <ul class="divide-y" data-testid="twin-issue-list">
    <li v-for="(i, k) in rows" :key="k" :data-level="i.level" data-testid="twin-issue" :role="locate && i.dev ? 'button' : undefined" :tabindex="locate && i.dev ? 0 : undefined"
        class="flex gap-3 px-4 py-3 outline-none focus-visible:bg-muted/60" :class="locate && i.dev && 'cursor-pointer hover:bg-muted/50'"
        @click="locate && i.dev && emit('locate', i.dev)" @keydown.enter.space.prevent="locate && i.dev && emit('locate', i.dev)">
      <component :is="ICON[i.level]?.[0] || Info" class="mt-0.5 size-4 shrink-0" :class="ICON[i.level]?.[1]" role="img" :aria-label="LEVEL[i.level] || '提示'" />
      <div class="min-w-0 text-sm">
        <div class="font-medium">{{ i.title }}<span v-if="showPath && i.path" class="ml-2 font-mono text-xs font-normal text-muted-foreground">{{ i.path }}</span></div>
        <p class="mt-0.5 break-words text-muted-foreground">{{ i.msg }}</p>
      </div>
    </li>
  </ul>
</template>
