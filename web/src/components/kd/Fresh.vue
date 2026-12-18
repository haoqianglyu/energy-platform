<script setup>
// 「多久前更新」角标：全站统一。正常灰字；迟了黄点黄字；很久没更新红点红字并写明「没更新」（手机没有悬停，不能只靠颜色）。
// 时间用数据时间（不是响应时间），这样网关断了、页面请求卡住都会变色。阈值见 lib/fresh.js 的 TIERS。
import { computed } from 'vue'
import { RotateCw } from '@lucide/vue'
import { cn } from '@/lib/utils'
import { agoText, freshState, serverNow, useTick } from '@/lib/fresh.js'
import { ymdhms } from '@/format.js'

const props = defineProps({
  at: [Number, String],                            // 数据时间：毫秒或 ISO
  tier: { type: [String, Array], default: 'live' },
  state: String,                                   // 直接给状态（ok / late / dead）：颜色跟后端判定走，不另算阈值
  empty: { type: String, default: '—' },           // 没有时间时的文案
  missing: Boolean,                                // 没有时间本身就是异常（例：接口只回 1 小时内的时间）：按「没更新」显示
  refreshable: Boolean,                            // 能点一下重取（不自动刷新的块）
  busy: Boolean,
  label: String,                                   // 单独放着时前面加的字（「更新于」）
  noDot: Boolean,                                  // 旁边已经有状态点（总览页头）
})
defineEmits(['refresh'])
const tick = useTick()
const ms = computed(() => { const t = typeof props.at === 'string' ? Date.parse(props.at) : props.at; return Number.isFinite(t) ? t : null })
const age = computed(() => { tick.value; return ms.value == null ? null : Math.max(0, (serverNow() - ms.value) / 1000) })
const st = computed(() => props.state || (age.value == null ? (props.missing ? 'dead' : 'ok') : freshState(age.value, props.tier)))
const text = computed(() => (age.value == null ? props.empty : `${agoText(age.value)}${st.value === 'dead' ? ' · 没更新' : ''}`))
const title = computed(() => {
  if (ms.value == null) return undefined
  const base = `更新于 ${ymdhms(ms.value)}`
  if (props.refreshable) return `${base}，点一下重新取`
  if (props.tier === 'loaded') return `${base}，这页不自动刷新`
  return st.value === 'ok' || props.state ? base : `${base}，比平时久，可能卡住了`
})
</script>

<template>
  <!-- 正在取时用 aria-disabled 不用 disabled：禁用的按钮在浏览器里会丢焦点，键盘用户得从头按 Tab -->
  <component :is="refreshable ? 'button' : 'span'" :type="refreshable ? 'button' : undefined" data-testid="fresh" :data-state="st" :title="title" :aria-disabled="refreshable && busy ? true : undefined"
             :class="cn('inline-flex items-center gap-1 text-xs font-normal whitespace-nowrap tabular-nums', st === 'ok' ? 'text-muted-foreground' : st === 'late' ? 'text-warning-ink' : 'text-destructive-ink',
                        refreshable && 'rounded-md px-1.5 py-0.5 hover:bg-accent max-[600px]:min-h-10 max-[600px]:px-2')" @click="refreshable && !busy && $emit('refresh')">
    <i v-if="st !== 'ok' && !noDot" :class="cn('size-1.5 shrink-0 rounded-full', st === 'late' ? 'bg-warning' : 'bg-destructive')" aria-hidden="true" />{{ label && age != null ? `${label} ${text}` : text }}<RotateCw v-if="refreshable" :class="cn('size-3', busy && 'animate-spin motion-reduce:animate-none')" aria-hidden="true" />
  </component>
</template>
