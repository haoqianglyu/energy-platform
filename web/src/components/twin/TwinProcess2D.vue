<script setup>
// 2D 实时工艺图（SVG）：按 layout 的工艺连接自动排布，图纸风格沿用登录页 C 版（web/src/views/Login.vue）。
// 版式规则（fable-review-impl-v1 第 5、8、9、10 条）：
// - 储气罐：左侧只放上下限，右侧只放加载 / 卸载设定线（标「人工录入」）；读数行「0.592 MPa(G)」，徽标另起一行
// - 压力条：加载–卸载之间铺浅蓝带；读数在带内用压力蓝，带外才用状态色（低于下限红、超上限黄）
// - 告警框：告警色 + 图标 + 级别文字（不再是含义不明的蓝虚线框）；选中：白 / 墨色描边（不占蓝）
// - 联控柜一期不接入：不画信号线（以前的蓝虚线会被理解成已联控）
// - 处理段上方：「处理段压降 xx MPa（两端实测相减）」，超过阈值提示滤芯可能堵塞
// - 手机纵向：机组标题只留位号、功率另起一行；连续的无测点处理设备压成一行小图标
// orient: 'auto'（容器宽 < 640 用纵向；非桌面（minScale=0）< 900 也用纵向：768 平板横排会缩成缩略图，Fable 关口 A ③）| 'h' | 'v'
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import TwinSchematic2D from './TwinSchematic2D.vue'
import TwinNode from './nodes/TwinNode.vue'
import { layout2D, linkFlows, view, primaryValue, isCard, only3d } from '../../twin/state.js'

const props = defineProps({
  layout: Object, live: Object, selected: String,
  orient: { type: String, default: 'auto' },
  fit: { type: Boolean, default: false }, // true：撑满容器（展示模式 / 横屏），viewBox 等比缩放
  minScale: { type: Number, default: 0 }, // 横向图缩放低于它时不再缩小，改为可横向拖动
  maxH: { type: Number, default: 0 }, // 非滚动时 SVG 最高多少 px（宽屏别放太大）；不会压到 minScale 以下
})
const emit = defineEmits(['select'])

const root = ref(null)
const width = ref(1000)
let ro = null
onMounted(() => {
  ro = new ResizeObserver(([e]) => { width.value = e.contentRect.width })
  if (root.value) ro.observe(root.value)
})
onBeforeUnmount(() => ro?.disconnect())

const o = computed(() => (props.orient === 'auto' ? (width.value < 640 || (!props.minScale && width.value < 900) ? 'v' : 'h') : props.orient))
const lay2 = computed(() => only3d(props.layout))   // 货架等只在 3D 里画
const g = computed(() => (lay2.value ? layout2D(lay2.value, o.value) : null))
const minS = computed(() => (o.value === 'v' && !props.fit ? 1 : props.minScale))
const scroll = computed(() => !!g.value && minS.value > 0 && width.value / g.value.w < minS.value)
const svgStyle = computed(() => {
  if (scroll.value) return { width: g.value.w * minS.value + 'px', maxWidth: 'none', height: 'auto', maxHeight: 'none' }
  const st = props.maxH && g.value ? { maxHeight: Math.max(props.maxH, g.value.h * minS.value) + 'px' } : {}
  // 竖排在较宽容器（768 平板）里限宽 480 居中，不拉成整屏大图
  if (o.value === 'v' && !props.fit && width.value > 560) Object.assign(st, { maxWidth: '480px', marginInline: 'auto' })
  return Object.keys(st).length ? st : null
})
const flows = computed(() => linkFlows(lay2.value, props.live))
const D = computed(() => props.live?.devices || {})
const devs = computed(() => (lay2.value?.devices || []).map((dev) => {
  const n = g.value.nodes.get(dev.id)
  const d = D.value[dev.id]
  return { dev, n, d, v: view(d), pv: primaryValue(dev, d), alarm: d?.alarm, card: isCard(dev) }
}).filter((x) => x.n))
const sel = (id) => emit('select', id)

// 处理段压降：两端实测相减（罐 → 总管之间的过滤器 / 冷干机）
const drop = computed(() => {
  const t = props.live?.summary?.treatment_drop
  if (!t || !g.value) return null
  const A = g.value.nodes.get(t.from), B = g.value.nodes.get(t.to)
  if (!A || !B) return null
  const text = t.value == null ? '处理段压降 —（两端读数不全）' : `处理段压降 ${t.value.toFixed(3)} MPa（两端实测相减）`
  const warnText = t.warn ? `超过 ${t.threshold} MPa，滤芯可能堵塞` : ''
  if (o.value === 'h') {
    const mid = [...g.value.nodes.values()].filter((n) => n.depth > A.depth && n.depth < B.depth)
    if (!mid.length) return null
    const x1 = Math.min(...mid.map((n) => n.x - n.w / 2)) + 4, x2 = Math.max(...mid.map((n) => n.x + n.w / 2)) - 4
    const y = A.y - 104
    return { h: true, x1, x2, y, text, warnText, warn: t.warn, cx: (x1 + x2) / 2 }
  }
  const row = g.value.rows.find((r) => r.ids.some((id) => { const n = g.value.nodes.get(id); return n.depth > A.depth && n.depth < B.depth }))
  return row ? { h: false, row, text: t.value == null ? '压降 —' : `压降 ${t.value.toFixed(3)} MPa（两端实测差）`, warnText: t.warn ? '滤芯可能堵塞' : '', warn: t.warn } : null
})
const firstMini = computed(() => (g.value?.rows || []).map((r) => g.value.nodes.get(r.ids[0])))
</script>

<template>
  <TwinSchematic2D v-if="layout?.view2d?.nodes" :layout="layout" :live="live" :selected="selected" @select="sel" />
  <div v-else ref="root" class="tw2d-wrap" :class="{ 'tw2d-fit': fit, 'tw2d-scroll': scroll }">
    <svg v-if="g" class="tw2d" :class="`tw2d-${o}`" :style="svgStyle" :viewBox="`0 0 ${g.w} ${g.h}`" preserveAspectRatio="xMidYMid meet"
         role="group" :aria-label="`${layout.station_name || ''} 工艺流程图`">
      <defs>
        <marker id="tw-arr" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path class="tw-arrow" d="M0,0 L8,4 L0,8 Z" />
        </marker>
      </defs>

      <!-- 手机：无测点处理设备合并行的底框 + 说明 -->
      <g v-for="(r, i) in g.rows" :key="'row' + i" class="tw-row">
        <rect class="tw-row-bg" :x="r.x" :y="r.y" :width="r.w" :height="r.h" rx="4" />
        <text class="tw-lbl" :x="firstMini[i].x + 12" :y="r.y + 14">处理段 · 无测点</text>
        <text v-if="drop && !drop.h && drop.row === r" class="tw-drop-t" :class="{ 'tw-drop-warn': drop.warn }" :x="firstMini[i].x + 12" :y="r.y + 29">{{ drop.text }}<tspan v-if="drop.warnText"> · ⚠ {{ drop.warnText }}</tspan></text>
      </g>

      <!-- 管道：底色 + 有气流时叠一层固定速度的虚线动画（只表示通 / 断和方向；气量青） -->
      <g v-for="l in g.links" :key="l.a + '>' + l.b">
        <path class="tw-pipe" :class="{ 'tw-pipe-off': !flows.get(l.a + '>' + l.b) }" :d="l.d" marker-end="url(#tw-arr)" />
        <path v-if="flows.get(l.a + '>' + l.b)" class="tw-flow" :d="l.d" />
      </g>

      <!-- 处理段压降（横向：处理段上方的括线） -->
      <g v-if="drop && drop.h" class="tw-drop" :class="{ 'tw-drop-warn': drop.warn }">
        <path :d="`M${drop.x1},${drop.y + 8} V${drop.y} H${drop.x2} V${drop.y + 8}`" />
        <text class="tw-drop-t" :x="drop.cx" :y="drop.y - 8" text-anchor="middle">{{ drop.text }}</text>
        <text v-if="drop.warnText" class="tw-drop-t tw-drop-warn" :x="drop.cx" :y="drop.y - 24" text-anchor="middle">⚠ {{ drop.warnText }}</text>
      </g>

      <TwinNode v-for="x in devs" :key="x.dev.id" :x="x" :o="o" :selected="selected === x.dev.id" :gw="g.w" @select="sel" />
    </svg>
  </div>
</template>

<style>
.tw2d-wrap{position:relative;width:100%;min-height:0}
.tw2d-wrap .tw2d{display:block;width:100%;height:auto;max-height:100%}
.tw2d-fit{height:100%}
.tw2d-scroll{overflow:auto;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain}
.tw2d-fit .tw2d{height:100%}
.tw2d .tw-pipe-off{opacity:.55}
.tw2d .tw-arrow{fill:var(--tw-pipe)}
.tw2d .tw-flow{fill:none;stroke:var(--q-flow);stroke-width:2;stroke-dasharray:2 14;stroke-linecap:round;animation:tw-flow 1.4s linear infinite}
@keyframes tw-flow{to{stroke-dashoffset:-16}}
.tw2d .tw-row-bg{fill:none;stroke:var(--ui-border);stroke-dasharray:4 3}
.tw2d .tw-drop path{fill:none;stroke:var(--ink-2);stroke-width:1}
.tw2d .tw-drop-t{font-family:var(--font-sans);font-size:12px;fill:var(--ink-1)}
.tw2d .tw-drop-warn path{stroke:var(--st-warn)}
.tw2d text.tw-drop-warn,.tw2d .tw-drop-t.tw-drop-warn,.tw2d .tw-drop-t tspan{fill:var(--ink-1);font-weight:600}
@media (prefers-reduced-motion:reduce){.tw2d .tw-flow{animation:none}}
</style>
