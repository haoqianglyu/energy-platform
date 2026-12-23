<script setup>
// 右栏上半：「待核对 N」（规划 G3）。一条条过：建议、理由、这个点现在的读数，按钮「对 / 换一个 / 先不绑」；回车 = 对，↑ ↓ 换一条。
import { ref, computed, watch, nextTick } from 'vue'
import { Button } from '@/components/ui/button'
import { fmtVal } from '@/twin/state.js'
import { CONF } from './review.js'

const props = defineProps({ rows: { type: Array, default: () => [] }, points: Array, at: String, labels: { type: Object, default: () => ({}) }, open: { type: Boolean, default: true } })   // labels：{ 'bind:v1.p': '压力' }，标准测点的中文名
const emit = defineEmits(['pick', 'ok', 'drop', 'change', 'toggle'])
const root = ref(null), by = computed(() => new Map((props.points || []).map((p) => [p.ref, p])))
const cur = computed(() => props.rows.find((r) => r.k === props.at) || props.rows[0])
const val = (p) => (!p ? '清单里没有这个点' : p.status === 'pending' ? '还没接入' : p.value == null ? '没有读数' : `${fmtVal(p)} ${p.unit || ''}`.trim())
const title = (r) => (r.kind === 'bind' ? `${r.dev.name}${props.labels[r.k] || r.key} ← ${by.value.get(r.ref)?.device_name || r.ref?.split(':')[0]} ${by.value.get(r.ref)?.name || r.ref?.split(':')[1] || ''}`.trim()
  : r.kind === 'asset' ? `${r.dev.name} → ${r.dev.template === 'dryer.adsorption' ? '吸附式' : r.dev.template === 'dryer.refrigerated' ? '冷冻式' : ''}图元` : r.pipe.bypass ? '旁通接在干燥机两头' : '这根管道的接法')
function step(d) { const i = props.rows.findIndex((r) => r.k === cur.value?.k), n = props.rows[i + d]; if (n) emit('pick', n.k) }
function key(e) {
  if (!props.open) return   // 收着的时候看不到是哪一条，不能一按回车就确认
  if (e.repeat && e.key === 'Enter') return e.preventDefault()   // 按住回车不会一口气全确认掉
  if (e.isComposing || e.target.closest?.('button') && e.key === 'Enter') return   // 焦点在按钮上：回车就是按那个按钮
  if (e.key === 'ArrowDown' || e.key === 'ArrowRight') step(1); else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') step(-1); else if (e.key === 'Enter' && cur.value) emit('ok', cur.value.k); else return
  e.preventDefault(); e.stopPropagation()
}
watch(() => cur.value?.k, async (k) => { await nextTick(); if (k) root.value?.querySelector(`[data-k="${CSS.escape(k)}"]`)?.scrollIntoView?.({ block: 'nearest' }) })
defineExpose({ focus: () => root.value?.focus({ preventScroll: true }) })
</script>

<template>
  <section ref="root" tabindex="0" class="flex flex-col border-b outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/40" aria-label="待核对" data-testid="twin-review" @keydown="key">
    <h3 class="flex items-baseline gap-2 px-4 pb-1.5 pt-3 text-sm font-semibold">待核对 {{ rows.length }}<span v-if="open" class="text-xs font-normal text-muted-foreground">↵ 对 · ↑↓ 换一条</span><button type="button" class="ml-auto text-xs font-medium text-primary hover:underline" :aria-expanded="open" data-testid="twin-review-toggle" @click="emit('toggle')">{{ open ? '看属性' : '接着核对' }}</button></h3>
    <span class="sr-only" role="status" data-testid="twin-review-say">{{ cur ? `第 ${cur.n} 条，${title(cur)}${cur.kind === 'bind' ? `，现在读数 ${val(by.get(cur.ref))}` : ''}` : '' }}</span>
    <ul v-if="open" class="min-h-0 flex-1 overflow-y-auto px-3 pb-3 text-[13px]">
      <li v-for="r in rows" :key="r.k" :data-k="r.k" class="mt-1.5 cursor-pointer rounded-lg border px-2.5 py-2" :class="cur?.k === r.k && '[border-color:var(--ui-review)] [background:var(--ui-review-soft)]'" :aria-current="cur?.k === r.k" @click="emit('pick', r.k)">
        <div class="flex items-start gap-2"><span class="mt-px grid size-[18px] flex-none place-items-center rounded-full text-[11px] font-semibold text-white [background:var(--ui-review)] dark:text-black">{{ r.n }}</span>
          <span class="min-w-0 flex-1 font-medium [overflow-wrap:anywhere]">{{ title(r) }}</span><span class="flex-none rounded px-1.5 text-[11px] leading-[18px]" :class="{ low: 'border border-warning text-warning-ink', mid: 'bg-warning/15 text-warning-ink' }[r.conf] || 'bg-muted text-muted-foreground'">{{ CONF[r.conf] || '' }}</span></div>
        <template v-if="cur?.k === r.k">
          <p v-if="r.why" class="mt-1 pl-[26px] text-xs text-muted-foreground [overflow-wrap:anywhere]">{{ r.why }}<template v-if="r.src === 'ai'">（AI 建议）</template></p>
          <p v-if="r.kind === 'bind'" class="ml-[26px] mt-1.5 inline-block rounded bg-muted px-2 py-1 text-xs" data-testid="twin-review-value">这个点现在读数 {{ val(by.get(r.ref)) }}</p>
          <div class="mt-2 flex flex-wrap gap-1.5 pl-[26px]">
            <Button size="sm" class="h-7 px-3" :data-testid="`twin-review-ok`" @click.stop="emit('ok', r.k)">对</Button>
            <Button size="sm" variant="outline" class="h-7 px-2.5" data-testid="twin-review-change" @click.stop="emit('change', r)">{{ r.kind === 'bind' ? '换一个点' : '去改' }}</Button>
            <Button v-if="r.kind === 'bind'" size="sm" variant="outline" class="h-7 px-2.5" data-testid="twin-review-drop" @click.stop="emit('drop', r.k)">先不绑</Button>
          </div>
        </template>
      </li>
    </ul>
  </section>
</template>
