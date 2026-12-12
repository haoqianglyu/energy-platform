<script setup>
// 问题清单的行（界面设计 1.4）：错误红色圆叉 / 提醒琥珀三角 / 提示灰色圆 i；对象名粗体 + 一句话；导入时带「文档里的位置」。
// 页签、发布弹窗、导入弹窗共用。locate：点整行在预览图上定位（有对应设备时）。
// place：给了编辑器地址（能编辑、电脑宽度），「新设备没摆到图上」的行右侧出「去摆放」，进编辑器并选中这台（?select=）。
import { CircleX, TriangleAlert, Info } from '@lucide/vue'
import { RouterLink } from 'vue-router'
import { LEVEL } from '../twin.js'
const props = defineProps({ rows: Array, locate: Boolean, showPath: Boolean, place: String })
const emit = defineEmits(['locate'])
// 整行的回车 / 空格 = 定位；焦点在行里的「去摆放」链接上时不拦，让链接照常跳转
function rowKey(e, i) { if (e.target !== e.currentTarget || !(props.locate && i.dev)) return; e.preventDefault(); emit('locate', i.dev) }
const ICON = { error: [CircleX, 'text-destructive'], warn: [TriangleAlert, 'text-warning-ink'], info: [Info, 'text-muted-foreground'] }
</script>

<template>
  <ul class="divide-y" data-testid="twin-issue-list">
    <li v-for="(i, k) in rows" :key="k" :data-level="i.level" data-testid="twin-issue" :role="locate && i.dev ? 'button' : undefined" :tabindex="locate && i.dev ? 0 : undefined"
        class="flex gap-3 px-4 py-3 outline-none focus-visible:bg-muted/60" :class="locate && i.dev && 'cursor-pointer hover:bg-muted/50'"
        @click="locate && i.dev && emit('locate', i.dev)" @keydown.enter.space="(e) => rowKey(e, i)">
      <component :is="ICON[i.level]?.[0] || Info" class="mt-0.5 size-4 shrink-0" :class="ICON[i.level]?.[1]" role="img" :aria-label="LEVEL[i.level] || '提示'" />
      <div class="min-w-0 text-sm">
        <div class="font-medium">{{ i.title }}<span v-if="(showPath && i.path) || i.where" class="ml-2 font-mono text-xs font-normal text-muted-foreground" data-testid="twin-issue-where">{{ i.path || i.where }}</span></div>
        <p class="mt-0.5 break-words text-muted-foreground">{{ i.msg }}</p>
      </div>
      <RouterLink v-if="place && i.code === 'new_device' && i.dev" :to="`${place}?select=${encodeURIComponent(i.dev)}`" class="ml-auto shrink-0 self-center text-sm font-medium text-primary hover:underline"
                  data-testid="twin-issue-place" @click.stop>去摆放</RouterLink>
    </li>
  </ul>
</template>
