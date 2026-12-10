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
// PR-5b：图元 / 管道按《组态孪生图-界面设计》第 3 节精修，画布底色跟主题（.tw-canvas）。
// 有坐标（views.2d）的图走 TwinSchematic2D；但没有母管 / 环路的简单图在手机上忽略手工坐标、照样竖排（计划 Q5）
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import TwinSchematic2D from './TwinSchematic2D.vue'
import TwinNode from './nodes/TwinNode.vue'
import { fitText } from './nodes/common.js'
import { layout2D, vspanOf, tw, linkFlows, devView, primaryValue, isCard, only3d, medium } from '../../twin/state.js'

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
// 简单图：没有母管（bars）、没有环路、管道都是压缩空气（或没写介质）
const simple = computed(() => { const v = props.layout?.view2d; return !!v && !Object.keys(v.bars || {}).length && !(v.loops || []).length && (props.layout.topology?.pipes || []).every((p) => medium(p.medium) === 'air') })
const coord = computed(() => !!props.layout?.view2d?.nodes && !(simple.value && o.value === 'v'))
// 竖排按容器宽度给可用宽度（计划 §9.3 第 2 条）：内容宽 − 16（图四周留白），夹在 270–300；≥ 316 宽时就是 300，和以前一样
const vspan = computed(() => (o.value === 'v' ? vspanOf(width.value) : undefined))
const g = computed(() => (lay2.value && !coord.value ? layout2D(lay2.value, o.value, vspan.value) : null))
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
// 竖排的支管会共用一段（母线落进下一段的进口；同一段折行后，上面一行的几台共用一条竖缝）：有气流的后画、压在上面，
// 共用的那段只要有一台在供气就显示流动，不会被后画的停机支管盖成灰管。横排不动（版式和快照不变）
const links = computed(() => (o.value === 'v' ? [...g.value.links].sort((a, b) => !!flows.value.get(`${a.a}>${a.b}`) - !!flows.value.get(`${b.a}>${b.b}`)) : g.value.links))
const D = computed(() => props.live?.devices || {})
const devs = computed(() => (lay2.value?.devices || []).map((dev) => {
  const n = g.value.nodes.get(dev.id)
  const d = D.value[dev.id]
  return { dev, n, d, v: devView(dev, d), pv: primaryValue(dev, d), alarm: d?.alarm, card: isCard(dev) }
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
  if (!row) return null
  // 整行（「压降 … MPa（两端实测差） · ⚠ 滤芯可能堵塞」）放不下时：先去掉「（两端实测差）」（侧栏里有），还放不下再按宽度截断；字号不变（12）。
  // 放得下（不带警示时 390 宽都放得下）就和以前一样
  const avail = row.x + row.w - (firstMini.value[g.value.rows.indexOf(row)].x + 12) - 4, sep = tw(' · ⚠ ')
  const full = t.value == null ? '压降 —' : `压降 ${t.value.toFixed(3)} MPa（两端实测差）`, vw = t.warn ? '滤芯可能堵塞' : ''
  if (tw(full) + (vw ? sep + tw(vw) : 0) <= avail) return { h: false, row, text: full, warnText: vw, warn: t.warn }
  const ft = fitText(t.value == null ? full : `压降 ${t.value.toFixed(3)} MPa`, avail), rest = avail - tw(ft) - sep
  return { h: false, row, text: ft, warnText: vw && rest >= tw('滤芯…') ? fitText(vw, rest) : '', warn: t.warn }
})
const firstMini = computed(() => (g.value?.rows || []).map((r) => g.value.nodes.get(r.ids[0])))
</script>

<template>
  <div ref="root" class="tw2d-wrap tw-canvas" :class="{ 'tw2d-fit': fit, 'tw2d-scroll': scroll }">
    <TwinSchematic2D v-if="coord" :layout="layout" :live="live" :selected="selected" :fit="fit" @select="sel" />
    <svg v-else-if="g" class="tw2d" :class="`tw2d-${o}`" :style="svgStyle" :viewBox="`0 0 ${g.w} ${g.h}`" preserveAspectRatio="xMidYMid meet"
         role="group" :aria-label="`${layout.station_name || ''} 工艺流程图`">
      <defs>
        <marker id="tw-arr" class="tsc-air" viewBox="0 0 8 8" refX="6" refY="4" markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" orient="auto-start-reverse">
          <path class="tsc-arrow" d="M0,0 L8,4 L0,8 Z" />
        </marker>
      </defs>

      <!-- 手机：无测点处理设备合并行的底框 + 说明 -->
      <g v-for="(r, i) in g.rows" :key="'row' + i" class="tw-row">
        <rect class="tw-row-bg" :x="r.x" :y="r.y" :width="r.w" :height="r.h" rx="10" />
        <text class="tw-lbl" :x="firstMini[i].x + 12" :y="r.y + 14">处理段 · 无测点</text>
        <!-- 压降行基线 +32（以前 +29）：字号 11 → 12 后行框高了一点，和上面「处理段 · 无测点」的行框会叠 2 px；离下面的小图标（顶在 +40）还有空 -->
        <text v-if="drop && !drop.h && drop.row === r" class="tw-drop-t" :class="{ 'tw-drop-warn': drop.warn }" :x="firstMini[i].x + 12" :y="r.y + 32">{{ drop.text }}<tspan v-if="drop.warnText"> · ⚠ {{ drop.warnText }}</tspan></text>
      </g>

      <!-- 管道（界面设计 3.5）：外沿 + 内芯的压缩空气色；有气流时管内白色短划线流动（只表示通 / 断和方向，速度固定）；没气流是灰管 -->
      <g v-for="l in links" :key="l.a + '>' + l.b">
        <path class="tsc-case tsc-air" :class="{ 'tsc-off': !flows.get(l.a + '>' + l.b) }" :d="l.d" />
        <path class="tsc-pipe tsc-air" :class="{ 'tsc-off': !flows.get(l.a + '>' + l.b) }" :d="l.d" marker-end="url(#tw-arr)" />
        <path v-if="flows.get(l.a + '>' + l.b)" class="tsc-flow" :d="l.d" />
      </g>

      <!-- 处理段压降（横向：处理段上方的括线） -->
      <g v-if="drop && drop.h" class="tw-drop" :class="{ 'tw-drop-warn': drop.warn }">
        <path :d="`M${drop.x1},${drop.y + 8} V${drop.y} H${drop.x2} V${drop.y + 8}`" />
        <text class="tw-drop-t" :x="drop.cx" :y="drop.y - 8" text-anchor="middle">{{ drop.text }}</text>
        <text v-if="drop.warnText" class="tw-drop-t tw-drop-warn" :x="drop.cx" :y="drop.y - 24" text-anchor="middle">⚠ {{ drop.warnText }}</text>
      </g>

      <TwinNode v-for="x in devs" :key="x.dev.id" :x="x" :o="o" :selected="selected === x.dev.id" @select="sel" />
    </svg>
  </div>
</template>

<style>
.tw2d-wrap{position:relative;width:100%;min-height:0}
.tw2d-wrap .tw2d{display:block;width:100%;height:auto;max-height:100%}
.tw2d-fit{height:100%}
/* 展示模式（fit）里的坐标式图：信息卡一排在上，工艺图占满剩下的高度并等比缩放（不再按 1:1 撑出容器、被图例盖住） */
.tw2d-fit>.tsc-root{height:100%;display:flex;flex-direction:column}
.tw2d-fit>.tsc-root>.tsc-wrap{flex:1;min-height:0}
.tw2d-fit>.tsc-root>.tsc-wrap>.tsc{width:100%;height:100%;min-width:0!important}
/* 手机横屏（矮）：信息卡让位给图 */
@media (max-height:500px){.tw2d-fit>.tsc-root>.tsc-info{display:none}}
.tw2d-scroll{overflow:auto;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain}
.tw2d-fit .tw2d{height:100%}
.tw2d .tw-drop path{fill:none;stroke:var(--tw-line);stroke-width:1}
/* 12：手机上字不小于 12px（计划 §9.3 第 2 条；以前 11） */
.tw2d .tw-drop-t{font-size:12px;fill:var(--tw-ink2)}
.tw2d .tw-drop-warn path{stroke:var(--st-warn)}
.tw2d text.tw-drop-warn,.tw2d .tw-drop-t.tw-drop-warn,.tw2d .tw-drop-t tspan{fill:var(--tw-ink);font-weight:600}
</style>
