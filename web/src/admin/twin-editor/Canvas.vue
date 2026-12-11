<script setup>
// 孪生图编辑器 E2a：画布（编辑器设计 §3.2，视觉稿 m1-main）。图用看板同一个坐标式渲染器 TwinSchematic2D 画，
// viewBox 由这里管（view.js）：打开时适应窗口，左下浮条 − % + / 适应窗口。未摆放框画在它的 overlay 插槽里，和图同一套坐标。
// 未摆放的设备不算在图上：画在未摆放框里、不画它们的管道（看板照旧画）。拖动、吸附、平移、滚轮缩放是 E2b。
// 框贴着图元本体画（视觉稿 m1）：本体（卡片 / 罐身，不含名称行）的大小从渲染出来的 DOM 量（每台设备 > g 的第一个 g），量不到（测试环境）退回占位。
import { ref, shallowRef, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { Minus, Plus, Hand } from '@lucide/vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import { boxH, frame2D } from '@/twin/state.js'
import { zoomAt, fitView, dropPipes } from './view.js'

const props = defineProps({ layout: Object, live: Object, unplaced: { type: Array, default: () => [] }, hint: String, preview: Boolean })
const emit = defineEmits(['move', 'select'])
const el = ref(null), size = ref({ w: 0, h: 0 }), v = ref({ x: 0, y: 0, z: 1 })
const vb = computed(() => [v.value.x, v.value.y, size.value.w / v.value.z, size.value.h / v.value.z])
const SVG_STYLE = { width: '100%', height: '100%' }

// 设备占位（中心 + 宽高，同自动排布图的 boxH）：未摆放框按它
const boxes = computed(() => { const V = props.layout?.view2d || {}
  return (props.layout?.devices || []).filter((d) => V.nodes?.[d.id] && !V.bars?.[d.id]).map((d) => ({ id: d.id, name: d.name, x: +V.nodes[d.id][0], y: +V.nodes[d.id][1], ...boxH(d) })) })
const shown = computed(() => dropPipes(props.layout, new Set(props.unplaced)))
// 图元本体相对设备中心的框 { x, y, w, h }（不含名称行）：DOM 量，和类型、读数行数有关，和位置无关
const bodies = shallowRef(new Map())
function measure() {
  const m = new Map()
  el.value?.querySelectorAll('.tw-node[data-id]').forEach((g) => { const r = g.querySelector(':scope > g')?.getBBox?.(); if (r?.width) m.set(g.dataset.id, { x: r.x, y: r.y, w: r.width, h: r.height }) })
  bodies.value = m
}
watch(() => [props.layout, size.value.w], measure, { flush: 'post' })
const top = (b) => b.y + (bodies.value.get(b.id)?.y ?? -b.h / 2)
const tray = computed(() => {
  const bs = props.preview ? [] : boxes.value.filter((b) => props.unplaced.includes(b.id))
  if (!bs.length) return null
  const x = Math.min(...bs.map((b) => b.x - b.w / 2)) - 16, y = Math.min(...bs.map(top)) - 30   // 上沿贴着本体，留出「未摆放 · N」一行
  return { x, y, w: Math.max(...bs.map((b) => b.x + b.w / 2)) + 16 - x, h: Math.max(...bs.map((b) => b.y + b.h / 2)) + 10 - y, n: bs.length }
})

const zoomBy = (k) => { v.value = zoomAt(v.value, v.value.z * k, size.value.w / 2, size.value.h / 2) }
const fit = () => { if (props.layout && size.value.w) v.value = fitView(frame2D(props.layout), size.value.w, size.value.h - 44) }   // 底下 44 留给缩放条
defineExpose({ fit })
let ro = null, fitted = false
onMounted(() => { ro = new ResizeObserver(([x]) => { size.value = { w: x.contentRect.width, h: x.contentRect.height } }); ro.observe(el.value) })
watch(() => [size.value.w, !!props.layout], () => { if (!fitted && size.value.w && props.layout) { fitted = true; fit() } })
onBeforeUnmount(() => ro?.disconnect())
// 点阵间距 = 吸附步长 10 px（snap.js GRID）× 缩放；缩到 75% 以下点太密，隔一个画一个（仍落在格点上）
const dots = computed(() => { if (props.preview) return { backgroundImage: 'none' }
  const s = 10 * (v.value.z < 0.75 ? 2 : 1) * v.value.z
  return { backgroundSize: `${s}px ${s}px`, backgroundPosition: `${-v.value.x * v.value.z}px ${-v.value.y * v.value.z}px` } })
const BTN = 'inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-[12.5px] font-medium hover:bg-muted'
</script>

<template>
  <div ref="el" class="ted-stage" :class="{ 'ted-preview': preview }" :style="dots" role="application" aria-label="孪生图画布" data-testid="twin-canvas">
    <TwinSchematic2D v-if="layout && size.w" :layout="shown" :live="live" :view-box="vb" :svg-style="SVG_STYLE" @select="(id) => emit('select', id)">
      <template #overlay>
        <g class="ted-ov" pointer-events="none" :style="{ fontSize: `${11 / v.z}px` }">
          <g v-if="tray" data-testid="twin-tray"><rect class="ted-tray" :x="tray.x" :y="tray.y" :width="tray.w" :height="tray.h" :rx="12" />
            <text class="ted-tray-t" :x="tray.x + 12" :y="tray.y + 18">未摆放 · {{ tray.n }}</text></g>
        </g>
      </template>
    </TwinSchematic2D>
    <Transition name="ted-fade"><div v-if="hint" class="ted-hint" data-testid="twin-hint"><Hand class="size-4" />{{ hint }}</div></Transition>
    <div class="ted-float">
      <button type="button" :class="BTN" class="w-7 justify-center px-0 text-muted-foreground" aria-label="缩小" @click="zoomBy(0.8)"><Minus class="size-3.5" /></button>
      <span class="min-w-11 text-center font-mono text-xs" data-testid="twin-zoom">{{ Math.round(v.z * 100) }}%</span>
      <button type="button" :class="BTN" class="w-7 justify-center px-0 text-muted-foreground" aria-label="放大" @click="zoomBy(1.25)"><Plus class="size-3.5" /></button>
      <span class="ted-sep" /><button type="button" :class="BTN" @click="fit">适应窗口</button>
    </div>
  </div>
</template>

<style>
.ted-stage{position:relative;flex:1;min-width:0;overflow:hidden;touch-action:none;user-select:none;background-color:var(--tw-bg);background-image:radial-gradient(var(--tw-dot) 1px,transparent 1.2px)}
.ted-stage .tsc-root,.ted-stage .tsc-wrap{height:100%}
.ted-ov text{font-family:var(--font-mono);font-weight:600}
.ted-tray{fill:none;stroke:var(--ui-warning);stroke-width:1.25;stroke-dasharray:5 4;vector-effect:non-scaling-stroke}
.ted-tray-t{fill:var(--ui-warning-ink);font-family:var(--font-sans)!important;font-weight:500!important}
.ted-hint{position:absolute;left:50%;top:14px;transform:translateX(-50%);display:flex;align-items:center;gap:8px;padding:6px 14px;border-radius:999px;background:var(--ui-foreground);color:var(--ui-background);font-size:12.5px;font-weight:500;box-shadow:0 4px 14px rgb(0 0 0/.18);white-space:nowrap;pointer-events:none;z-index:2}
.ted-float{position:absolute;left:14px;bottom:14px;display:flex;align-items:center;gap:2px;padding:3px;border-radius:10px;background:var(--ui-card);border:1px solid var(--ui-border);box-shadow:0 2px 8px rgb(0 0 0/.08);z-index:2}
.ted-sep{width:1px;height:16px;background:var(--ui-border);margin:0 3px}
.ted-fade-enter-active,.ted-fade-leave-active{transition:opacity .15s}.ted-fade-enter-from,.ted-fade-leave-to{opacity:0}
@media (prefers-reduced-motion:reduce){.ted-fade-enter-active,.ted-fade-leave-active{transition:none}}
</style>
