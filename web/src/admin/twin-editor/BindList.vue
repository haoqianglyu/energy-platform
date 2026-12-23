<script setup>
// 孪生图编辑器 F4b：右栏「绑点位」（编辑器设计 §4.4，视觉稿 f3-bind）。每个标准测点一行：中文名 + key、绑到哪、当前值。
// 自动绑上的绿色「自动」；选填没绑虚线框；必绑没绑琥珀框、栏头写「必绑没绑」。点一行在它下面展开下拉：
// 搜索框（设备名、测点名、key）→「解除绑定」→（改过的）「恢复自动绑定」→ 按设备分组的本站测点，右边是当前值。↑ ↓ 选、↵ 确定、Esc 关。
// 改动抛给编辑器：bind(key, "设备:key" | null 解除 | undefined 恢复自动)。openRow(key)：「去绑定」用，滚到那一行并打开。
import { ref, computed, watch, nextTick } from 'vue'
import { ChevronDown, Search, CircleX, Check, RotateCcw, TriangleAlert } from '@lucide/vue'
import { fmtVal } from '@/twin/state.js'
import { agoText } from '@/lib/fresh.js'
import { pointGroups, unitOff } from './bind.js'

const props = defineProps({ dev: Object, rows: Array, points: Array })   // points：null = 还没读到
const emit = defineEmits(['bind', 'open'])
const open = ref(null), q = ref(''), at = ref(0), root = ref(null)
const row = computed(() => props.rows.find((r) => r.key === open.value))
const got = computed(() => (open.value ? pointGroups(props.points, props.dev, q.value) : { groups: [], total: 0, shown: 0 }))
// 下拉的全部选项（上下键按这个顺序走）：解除、恢复自动、各组测点
const opts = computed(() => { const r = row.value; if (!r) return []
  const acts = q.value.trim() ? [] : [{ k: 'off', ref: null }, ...(r.changed ? [{ k: 'auto', ref: undefined }] : [])]
  return [...acts, ...got.value.groups.flatMap((g) => g.items.map((p) => ({ k: p.ref, ref: p.ref })))] })
const idx = computed(() => new Map(opts.value.map((o, i) => [o.k, i])))
const bound = computed(() => props.rows.filter((r) => r.ref).length), miss = computed(() => props.rows.some((r) => r.required && !r.ref))
const val = (p) => (!p ? '' : p.status === 'pending' ? '未接入' : p.quality === 'BAD_OPEN' ? '断线' : p.quality === 'BAD_OVER' ? '超量程' : p.value == null ? '没有读数' : `${fmtVal(p)} ${p.unit || ''}`.trim())
const age = (p) => (p?.value != null && p.age_s > 60 ? agoText(p.age_s) : '')
const nameOf = (p) => p.name || p.key
const oid = (i) => `twin-bind-opt-${i}`

watch(() => props.dev?.id, () => { open.value = null })
// 没在搜时高亮停在哪：绑着的停在现在这个；没绑的停在「量这台设备的」第一个；
// 绑着、但没列出来（排在前 100 个以外、已不在本站）的哪都不停（-1），直接回车不做事，不能落到「解除绑定」上
function start() { const g = got.value.groups[0], ref = row.value?.ref; return ref ? idx.value.get(ref) ?? -1 : g?.mine ? idx.value.get(g.items[0].ref) : 0 }
async function openRow(key) {
  if (!props.rows.some((r) => r.key === key)) return
  open.value = key; q.value = ''; emit('open')
  at.value = start()
  await nextTick()
  const el = root.value?.querySelector('[data-testid=twin-bind-pop]')
  el?.querySelector('input')?.focus({ preventScroll: true }); el?.closest('[data-key]')?.scrollIntoView?.({ block: 'nearest' }); seen()
}
const seen = () => root.value?.querySelector(`#${oid(at.value)}`)?.scrollIntoView?.({ block: 'nearest' })
async function close() { const k = open.value; open.value = null; await nextTick(); root.value?.querySelector(`[data-key="${CSS.escape(k)}"] [data-testid=twin-bind-btn]`)?.focus() }
// 搜索词变了停在第一个结果；清空了回到没搜时的位置，不停在「解除绑定」上。同步执行：openRow 清掉上次的词以后才定位，晚一步会把它冲掉
watch(q, (v) => { at.value = v.trim() ? 0 : start() }, { flush: 'sync' })
function pick(o) { if (!o) return; const k = open.value; close(); emit('bind', k, o.ref) }
function key(e) {
  if (e.isComposing) return
  const n = opts.value.length, go = (i) => { e.preventDefault(); if (n) { at.value = (i + n) % n; nextTick(seen) } }
  if (e.key === 'ArrowDown') go(at.value + 1)
  else if (e.key === 'ArrowUp') go(Math.max(at.value, 0) - 1)
  else if (e.key === 'Enter') { e.preventDefault(); pick(opts.value[at.value]) }
  else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close() }
  else if (e.key === 'Tab') open.value = null
}
defineExpose({ openRow })
const OPT = 'flex w-full cursor-pointer items-center gap-2 px-2.5 py-1.5 text-left'
</script>

<template>
  <section ref="root" data-testid="twin-binds">
    <h4 class="mb-2 flex items-center text-xs font-medium text-muted-foreground">绑点位
      <span class="ml-auto font-normal" :class="miss && 'font-medium text-warning-ink'" data-testid="twin-bind-count">{{ bound }} / {{ rows.length }} 已绑{{ miss ? ' · 必绑没绑' : '' }}</span></h4>
    <p v-if="!rows.length" class="text-xs leading-relaxed text-muted-foreground">这种设备没有要绑的测点。</p>
    <div v-for="r in rows" :key="r.key" class="mb-2.5" :data-key="r.key" :data-state="r.ref ? (r.auto ? 'auto' : 'hand') : r.required ? 'missing' : 'empty'">
      <div class="mb-1 flex items-baseline gap-1.5"><span>{{ r.label }}</span><small class="font-mono text-[11px] text-muted-foreground">{{ r.key }}{{ r.required ? ' · 必绑' : '' }}</small>
        <span v-if="r.auto" class="ml-auto rounded bg-success/15 px-1.5 py-px text-[11px] font-medium text-success-ink" title="按设备清单自动绑上的">自动</span></div>
      <button type="button" class="flex min-h-8 w-full items-center gap-2 rounded-md border px-2.5 py-1 text-left outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30"
        :class="[r.ref ? 'border-input bg-background' : r.required ? 'border-warning bg-warning/10' : 'border-dashed border-input bg-transparent', open === r.key && 'border-ring']"
        :aria-label="`${r.label}：${r.ref ? `绑到 ${r.point ? `${r.point.device_name} ${nameOf(r.point)}` : r.ref}` : r.required ? '必绑，没绑' : '没绑'}`" aria-haspopup="listbox" :aria-expanded="open === r.key" data-testid="twin-bind-btn" @click="open === r.key ? close() : openRow(r.key)">
        <span class="min-w-0 flex-1"><template v-if="r.ref"><span class="block truncate" :title="r.ref">{{ r.point ? nameOf(r.point) : r.ref }}</span><small v-if="r.point" class="block truncate text-[11px] text-muted-foreground">{{ r.point.device_name }} · {{ r.point.key }}</small></template>
          <span v-else :class="r.required ? 'text-warning-ink' : 'text-muted-foreground'">{{ r.required ? '选择测点' : '没绑 · 选填' }}</span></span>
        <span v-if="r.point" class="flex-none font-mono text-xs" :class="(r.point.value == null || r.point.quality !== 'GOOD') && 'text-muted-foreground'">{{ val(r.point) }}</span><ChevronDown class="size-3.5 flex-none text-muted-foreground" /></button>
      <p v-if="r.gone" class="mt-1 text-xs text-warning-ink">这个测点已经不在本站，看板不显示。</p>
      <p v-else-if="unitOff(r.unit, r.point)" class="mt-1 flex gap-1 text-xs leading-relaxed text-warning-ink" data-testid="twin-bind-unit"><TriangleAlert class="mt-0.5 size-3.5 flex-none" />测点的单位是 {{ r.point.unit }}，看板会写成 {{ r.unit }}，数值不换算。先确认是不是这个测点。</p>

      <!-- 焦点移到别的行的按钮上时先不关：一关下面的行就上移，这一下点击会落空；由那个按钮自己切换 -->
      <div v-if="open === r.key" class="mt-1 overflow-hidden rounded-lg border bg-popover shadow-md" data-testid="twin-bind-pop" @focusout="(e) => e.relatedTarget && !root.contains(e.relatedTarget) && (open = null)">
        <label class="flex items-center gap-2 border-b px-2.5"><Search class="size-3.5 flex-none text-muted-foreground" />
          <input v-model="q" class="h-9 w-full bg-transparent outline-none" placeholder="搜设备名、测点名、key" role="combobox" aria-expanded="true" aria-controls="twin-bind-list" :aria-activedescendant="opts[at] ? oid(at) : undefined" :aria-label="`给「${r.label}」选测点`" data-testid="twin-bind-q" @keydown="key" /></label>
        <div id="twin-bind-list" class="max-h-72 overflow-y-auto py-1" role="listbox" :aria-label="`${r.label} 的测点`" @mousedown.prevent>
          <template v-if="!q.trim()">
            <div :id="oid(idx.get('off'))" role="option" :aria-selected="!r.ref" :class="[OPT, at === idx.get('off') && 'bg-muted']" class="text-muted-foreground" data-testid="twin-bind-off" @click="pick(opts[idx.get('off')])"><CircleX class="size-3.5 flex-none" />解除绑定{{ r.ref ? '' : '（现在没有绑）' }}</div>
            <div v-if="idx.has('auto')" :id="oid(idx.get('auto'))" role="option" aria-selected="false" :class="[OPT, at === idx.get('auto') && 'bg-muted']" data-testid="twin-bind-auto" @click="pick(opts[idx.get('auto')])"><RotateCcw class="size-3.5 flex-none text-muted-foreground" /><span class="truncate">恢复自动绑定 <small class="text-muted-foreground" :class="r.base && 'font-mono'">{{ r.base || '（自动没有绑）' }}</small></span></div>
          </template>
          <div v-for="(g, n) in got.groups" :key="n" role="group" :aria-label="g.label">
            <div class="flex justify-between px-2.5 pb-1 pt-2 text-[11px] text-muted-foreground"><span class="truncate">{{ g.label }}</span><span v-if="!n" class="flex-none">当前值</span></div>
            <div v-for="p in g.items" :id="oid(idx.get(p.ref))" :key="p.ref" role="option" :aria-selected="p.ref === r.ref" :class="[OPT, at === idx.get(p.ref) && 'bg-muted']" :data-ref="p.ref" data-testid="twin-bind-opt" @click="pick({ ref: p.ref })">
              <Check class="size-3.5 flex-none" :class="p.ref === r.ref ? 'text-primary' : 'invisible'" />
              <span class="min-w-0 flex-1"><span class="block truncate" :title="p.ref">{{ nameOf(p) }} <small class="font-mono text-[11px] text-muted-foreground">{{ p.key }}</small></span><small v-if="g.mine && p.device_name" class="block truncate text-[11px] text-muted-foreground">{{ p.device_name }}</small></span>
              <span class="flex-none text-right font-mono text-xs" :class="(p.value == null || p.quality !== 'GOOD') && 'text-muted-foreground'">{{ val(p) }}<small v-if="age(p)" class="block text-[10.5px] text-muted-foreground">{{ age(p) }}</small></span></div>
          </div>
          <p v-if="!got.total" class="px-2.5 py-3 text-xs leading-relaxed text-muted-foreground" data-testid="twin-bind-none">{{ points === null ? '测点清单还没读到' : q.trim() ? `没有含「${q.trim()}」的测点` : '本站还没有测点：先在设备配置里录入' }}</p>
        </div>
        <p class="border-t px-2.5 py-1.5 text-[11px] text-muted-foreground" aria-live="polite">只列本站测点，共 {{ got.total }} 个{{ q.trim() ? `含「${q.trim()}」` : '' }}{{ got.total > got.shown ? `，先列 ${got.shown} 个，打字缩小范围` : '' }} · ↑ ↓ 选 · ↵ 确定</p>
      </div>
    </div>
    <p v-if="miss" class="text-xs leading-relaxed text-muted-foreground">绑上以后图上马上显示读数；不绑，图上按没接数据画（虚线框）。</p>
  </section>
</template>
