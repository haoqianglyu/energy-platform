<script setup>
// 系统状态（平台自检）：运营概览顶部，只有平台管理员看得到。服务器上每 5 分钟查一次，这里读最后一次的结果。
// 正常时收成一行，点开看六项；有问题时自动展开。读接口失败只在这一块说，不影响概览其余部分。
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { ChevronDown } from '@lucide/vue'
import { api, errText } from '../api.js'
import { ago, opsHead, opsHints, opsText, OPS_LEVEL, OPS_NAME } from '../ops.js'

const d = ref(null), err = ref(''), picked = ref(null)   // picked：人点过展开 / 收起就听人的
let seq = 0
async function load() {
  const my = ++seq
  try { const r = await api.systemStatus(); if (my === seq) { d.value = r; err.value = '' } } catch (e) { if (my === seq) err.value = `系统状态没读到（${errText(e)}）` }
}
// 页面开着时每 2 分钟重取：不然「几分钟前查的」不走字，出了事也看不出来
let timer = null
onMounted(() => { load(); timer = setInterval(() => { if (!document.hidden) load() }, 120e3) })
onBeforeUnmount(() => { seq++; clearInterval(timer) })
defineExpose({ load })
const checks = computed(() => d.value?.checks || [])
const tone = computed(() => ({ ok: 'ok', warn: 'warn', absent: 'none' })[d.value?.state] || 'crit')
const open = computed(() => picked.value ?? ['warn', 'crit'].includes(tone.value))
const DOT = { ok: 'bg-[var(--ui-success)]', warn: 'bg-[var(--ui-warning)]', unknown: 'bg-[var(--ui-warning)]', crit: 'bg-destructive', none: 'bg-muted-foreground' }
const INK = { warn: 'text-[var(--ui-warning-ink)]', unknown: 'text-[var(--ui-warning-ink)]', crit: 'text-destructive' }
</script>

<template>
  <p v-if="err" class="text-sm text-destructive" role="alert" data-testid="ops-err">{{ err }}{{ d ? '，下面是上次读到的' : '' }}</p>
  <section v-if="d" class="rounded-lg border" :class="tone === 'crit' && 'border-destructive/50'" data-testid="ops" :data-state="d.state">
    <component :is="checks.length ? 'button' : 'div'" v-bind="checks.length ? { type: 'button', 'aria-expanded': open, 'aria-controls': 'ops-items' } : {}"
      class="flex min-h-12 w-full flex-wrap items-center gap-x-3 gap-y-1 rounded-lg px-5 py-3 text-left text-[15px] focus-visible:outline-2" data-testid="ops-toggle" @click="checks.length && (picked = !open)">
      <span class="size-2 shrink-0 rounded-full" :class="DOT[tone]" aria-hidden="true" />
      <span class="font-semibold">系统状态</span>
      <span class="min-w-0" :class="INK[tone]" data-testid="ops-head">{{ opsHead(d) }}</span>
      <span class="ml-auto flex items-center gap-2 text-xs text-muted-foreground">
        <span v-if="d.age_s != null && d.state !== 'stale'" class="tabular-nums">{{ ago(Math.floor(d.age_s / 60)) }}查的</span>
        <ChevronDown v-if="checks.length" class="size-4 transition-transform" :class="open && 'rotate-180'" aria-hidden="true" /></span>
    </component>
    <dl v-if="open && checks.length" id="ops-items" class="grid grid-cols-2 gap-x-6 gap-y-4 border-t px-5 py-4 md:grid-cols-3 lg:grid-cols-6" data-testid="ops-items">
      <div v-for="c in checks" :key="c.id" class="min-w-0" :data-testid="`ops-${c.id}`" :data-level="c.level">
        <dt class="flex items-center gap-1.5 text-xs text-muted-foreground"><span class="size-1.5 shrink-0 rounded-full" :class="DOT[c.level]" aria-hidden="true" />{{ OPS_NAME[c.id] }}
          <span v-if="c.level !== 'ok'" :class="INK[c.level]">{{ OPS_LEVEL[c.level] }}</span></dt>
        <dd class="mt-1 text-sm font-medium tabular-nums [overflow-wrap:anywhere]">{{ opsText(c).value }}</dd>
        <dd v-if="opsText(c).note" class="mt-0.5 text-xs tabular-nums text-muted-foreground [overflow-wrap:anywhere]">{{ opsText(c).note }}</dd>
      </div>
    </dl>
    <ul v-if="open && opsHints(d).length" class="flex flex-col gap-1 border-t px-5 py-3 text-xs text-muted-foreground" data-testid="ops-hints"><li v-for="x in opsHints(d)" :key="x">{{ x }}</li></ul>
  </section>
</template>
