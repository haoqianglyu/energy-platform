<script setup>
// 孪生图编辑器 E3a：底栏问题条（编辑器设计 §3.2，视觉稿 m3-props 底部 36 px）。左：错误 / 提醒数；中：当前这一条（对象 + 一句话）· 定位 · k / N ‹ ›；
// 右：选中设备的坐标、网格步长。计数分错误 / 提醒 / 提示三种，加起来就是翻页的总数（N）。E3c：计数变了用 aria-live 念一句（只念数目，不念每一条，免得拖一下念一串）。问题来自服务端预览，「新设备没摆到图上」按本地的未摆放即时算（摆上去就消失）。
import { ref, computed, watch } from 'vue'
import { bindKey, fixKey } from './bind.js'
import { CircleX, TriangleAlert, Info, ChevronLeft, ChevronRight, CircleCheck } from '@lucide/vue'

const props = defineProps({ rows: { type: Array, default: () => [] }, pos: Array })
const emit = defineEmits(['locate', 'bind', 'fix'])
const n = (lv) => props.rows.filter((r) => r.level === lv).length
const k = ref(0)
watch(() => props.rows.length, (len) => { if (k.value >= len) k.value = Math.max(0, len - 1) })
const cur = computed(() => props.rows[k.value])
// 计数一句话：数目没变就不改，读屏不会重复念
const summary = computed(() => (props.rows.length ? `${n('error')} 个错误，${n('warn')} 个提醒${n('info') ? `，${n('info')} 个提示` : ''}` : '没有问题'))
const B = 'inline-flex size-6 items-center justify-center rounded text-muted-foreground hover:bg-muted disabled:opacity-40'
</script>

<template>
  <footer class="flex h-9 outline-offset-[-2px] flex-none items-center gap-3 border-t bg-card px-3 text-[12.5px]" tabindex="-1" aria-label="问题条" data-testid="twin-issue-bar">
    <span class="inline-flex items-center gap-1" :class="n('error') ? 'text-destructive-ink' : 'text-muted-foreground'"><CircleX class="size-3.5" />{{ n('error') }} 错误</span>
    <span class="inline-flex items-center gap-1" :class="n('warn') ? 'text-warning-ink' : 'text-muted-foreground'"><TriangleAlert class="size-3.5" />{{ n('warn') }} 提醒</span>
    <span v-if="n('info')" class="inline-flex items-center gap-1 text-muted-foreground" data-testid="twin-issue-info"><Info class="size-3.5" />{{ n('info') }} 提示</span>
    <span class="h-4 w-px bg-border" />
    <div v-if="cur" class="flex min-w-0 flex-1 items-center gap-2" data-testid="twin-issue-cur">
      <b class="flex-none font-medium">{{ cur.title }}</b><span v-if="cur.where" class="flex-none font-mono text-xs text-muted-foreground">{{ cur.where }}</span><span class="truncate text-muted-foreground">{{ cur.msg }}</span>
      <button v-if="cur.dev" type="button" class="flex-none font-medium text-primary hover:underline" data-testid="twin-issue-locate" @click="emit('locate', cur.dev)">定位</button>
      <button v-if="cur.dev && bindKey(cur)" type="button" class="flex-none font-medium text-primary hover:underline" data-testid="twin-issue-bind" @click="emit('bind', cur.dev, bindKey(cur))">去绑定</button>
      <button v-if="fixKey(cur) && (cur.dev || fixKey(cur) === 'broken')" type="button" class="flex-none font-medium text-primary hover:underline" data-testid="twin-issue-fix" @click="emit('fix', cur.dev, fixKey(cur))">去解决</button>
      <span class="flex-none font-mono text-muted-foreground">{{ k + 1 }} / {{ rows.length }}</span>
      <button type="button" :class="B" aria-label="上一条" :disabled="rows.length < 2" @click="k = (k + rows.length - 1) % rows.length"><ChevronLeft class="size-4" /></button>
      <button type="button" :class="B" aria-label="下一条" :disabled="rows.length < 2" @click="k = (k + 1) % rows.length"><ChevronRight class="size-4" /></button>
    </div>
    <span v-else class="inline-flex flex-1 items-center gap-1.5 text-success-ink"><CircleCheck class="size-3.5" />没有问题，图是完整的</span>
    <span class="ml-auto flex-none font-mono text-muted-foreground max-md:hidden"><template v-if="pos">X {{ pos[0] }} Y {{ pos[1] }} · 已选 1 个 · </template>网格 10 px</span>
    <span class="sr-only" aria-live="polite" data-testid="twin-issue-live">{{ summary }}</span>
  </footer>
</template>
