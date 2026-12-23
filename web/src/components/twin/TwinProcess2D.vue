<script setup>
// 2D 实时工艺图（SVG）：按 layout 的工艺连接自动排布，图纸风格沿用登录页 C 版（web/src/views/Login.vue）。
// 版式规则（fable-review-impl-v1 第 5、8、9、10 条）：
// - 储气罐：左侧只放上下限，右侧只放加载 / 卸载设定线（标「人工录入」）；读数行「0.592 MPa(G)」，徽标另起一行
// - 压力条：加载–卸载之间铺浅蓝带；读数在带内用压力蓝，带外才用状态色（低于下限红、超上限黄）
// - 告警框：告警色 + 图标 + 级别文字（不再是含义不明的蓝虚线框）；选中：白 / 墨色描边（不占蓝）
// - 联控柜一期不接入：不画信号线（以前的蓝虚线会被理解成已联控）
// - 总管下面写「比湿罐低 0.03」，超过阈值换成琥珀色两行、提示滤芯可能堵
// - 手机纵向：机组标题只留位号、功率另起一行；连续的无测点处理设备压成一行小图标
// orient: 'auto'（容器宽 < 640 用纵向；有手工坐标的简单图在非桌面（minScale=0）< 900 也用纵向，不然缩成缩略图）| 'h' | 'v'
// 没有手工坐标的横图按容器宽度排（twin/fit.js layoutFit）：不缩放、不横滑，一行放不下折到下一行
// PR-5b：图元 / 管道按《组态孪生图-界面设计》第 3 节精修，画布底色跟主题（.tw-canvas）。
// 有坐标（views.2d）的图走 TwinSchematic2D；但没有母管 / 环路的简单图在手机上忽略手工坐标、照样竖排（计划 Q5）
import { computed, ref, watch, onMounted, onBeforeUnmount } from 'vue'
import TwinSchematic2D from './TwinSchematic2D.vue'
import TwinList from './TwinList.vue'
import { canList } from '../../twin/list.js'
import HatchDef from './HatchDef.vue'
import FlowArrows from './FlowArrows.vue'
import TwinNode from './nodes/TwinNode.vue'
import { fitText, noteW } from './nodes/common.js'
import { layoutFit, layoutBest } from '../../twin/fit.js'
import { byLabel, mergeJoints, layout2D, vspanOf, tw, linkStates, flowArrows, mapView, primaryValue, isCard, only3d, medium, autoLook, frame2D, dropNote } from '../../twin/state.js'

const props = defineProps({
  layout: Object, live: Object, selected: String,
  orient: { type: String, default: 'auto' },
  fit: { type: Boolean, default: false }, // true：撑满容器（展示模式 / 横屏），viewBox 等比缩放
  minScale: { type: Number, default: 0 }, // 横向图缩放低于它时不再缩小，改为可横向拖动
  maxH: { type: Number, default: 0 }, // 非滚动时 SVG 最高多少 px（宽屏别放太大）；不会压到 minScale 以下
})
const emit = defineEmits(['select', 'list'])   // list：现在画的是不是清单（外面据此不出图例）

const root = ref(null)
const width = ref(1000), height = ref(0)
const outer = ref(1016)   // 连内边距的宽：清单没有内边距、图有 16，只看内容宽会在 640 附近来回切停不下来
let ro = null
onMounted(() => {
  ro = new ResizeObserver(([e]) => { width.value = e.contentRect.width; const s = getComputedStyle(root.value); outer.value = e.contentRect.width + (parseFloat(s.paddingLeft) || 0) + (parseFloat(s.paddingRight) || 0); height.value = e.contentRect.height || 0 })
  if (root.value) ro.observe(root.value)
})
onBeforeUnmount(() => ro?.disconnect())

const o = computed(() => (props.orient === 'auto' ? (width.value < 640 || (!!props.layout?.view2d?.nodes && !props.minScale && width.value < 900) ? 'v' : 'h') : props.orient))
const lay2 = computed(() => mergeJoints(only3d(props.layout)))   // 货架等只在 3D 里画
// 简单图：没有母管（bars）、没有环路、管道都是压缩空气（或没写介质）
// 手机（宽 < 640）上的空压站：换成一行一台的清单（TwinList）。横屏、展示模式（给了 orient / fit）和冷站照旧画图
const list = computed(() => props.orient === 'auto' && !props.fit && outer.value - 16 < 640 && canList(props.layout))
watch(list, (v) => emit('list', v), { immediate: true })
const simple = computed(() => { const v = props.layout?.view2d; return !!v && !Object.keys(v.bars || {}).length && !(v.loops || []).length && (props.layout.topology?.pipes || []).every((p) => medium(p.medium) === 'air') })
const coord = computed(() => !!props.layout?.view2d?.nodes && !(simple.value && o.value === 'v'))
// 竖排按容器宽度给可用宽度（计划 §9.3 第 2 条）：内容宽 − 16（图四周留白），夹在 270–300；≥ 316 宽时就是 300，和以前一样
const vspan = computed(() => (o.value === 'v' ? vspanOf(width.value) : undefined))
const g = computed(() => {
  if (!lay2.value || coord.value) return null
  if (o.value === 'v') return layout2D(lay2.value, 'v', vspan.value)
  return props.fit && height.value > 0 ? layoutBest(lay2.value, width.value, height.value) : layoutFit(lay2.value, width.value)
})
// 固化过的空压站（有坐标、没有冷站类型，编辑器设计 §2.2）：坐标式图按自动排布的样子画，横向时尺寸规则（横滑、限高）也和自动排布图一样，按整幅算。
// 竖排（有水管等、不算简单图的空压站在手机上）照旧由坐标式图自己横滑
const air = computed(() => coord.value && o.value === 'h' && autoLook(lay2.value))
const fr = computed(() => g.value || (air.value ? frame2D(lay2.value) : null))
const minS = computed(() => (o.value === 'v' && !props.fit ? 1 : props.minScale))
const scroll = computed(() => !!fr.value && !fr.value.fit && minS.value > 0 && width.value / fr.value.w < minS.value)
const svgStyle = computed(() => {
  if (scroll.value) return { width: fr.value.w * minS.value + 'px', maxWidth: 'none', height: 'auto', maxHeight: 'none' }
  if (fr.value?.fit) return props.fit ? null : { height: `${fr.value.h}px` }
  const st = props.maxH && fr.value ? { maxHeight: Math.max(props.maxH, fr.value.h * minS.value) + 'px' } : {}
  // 竖排在较宽容器（768 平板）里限宽 480 居中，不拉成整屏大图
  if (o.value === 'v' && !props.fit && width.value > 560) Object.assign(st, { maxWidth: '480px', marginInline: 'auto' })
  return Object.keys(st).length ? st : null
})
const states = computed(() => linkStates(lay2.value, props.live)), stateOf = (l) => (l.bypass ? 'bypass' : states.value.get(`${l.a}>${l.b}`) || 'off')
// 支管会共用一段（竖排：母线落进下一段的进口、折行后共用一条竖缝；横排：几台设备共用竖着的那段和进下一台的那段）：
// 有气流的后画、压在上面，共用的那段只要有一台在供气就显示流动，不会被后画的停机支管盖成灰管。同样有 / 没有气流的保持原来的先后
const RANK = { bypass: 0, off: 1, unknown: 2, on: 3 }
const links = computed(() => g.value.links.map((l) => ({ ...l, st: stateOf(l) })).sort((a, b) => RANK[a.st] - RANK[b.st]))
// 横图的短管（16 起）也画一个箭头：折行后反着走的那行最靠它认方向
const arrows = computed(() => flowArrows(links.value.filter((l) => l.st === 'on').map((l) => l.pts), 46, o.value === 'h' ? 16 : 24))
const D = computed(() => props.live?.devices || {})
const drops = computed(() => { const t = props.live?.summary?.treatment_drop, n = dropNote(lay2.value, t, props.live); return n ? { [t.to]: n } : {} })
const devs = computed(() => (lay2.value?.devices || []).map((dev) => {
  const n = g.value.nodes.get(dev.id)
  const d = D.value[dev.id]
  return { dev, n, d, v: mapView(dev, d), pv: primaryValue(dev, d), alarm: d?.alarm, card: isCard(dev), drop: o.value === 'h' ? drops.value[dev.id] : undefined }
}).filter((x) => x.n))
// 分区小标题（只有按宽度排的横图）：空压机 · 运行 3 / 4 台 · 132.2 kW | 后处理 | 供气。放不下先缩短，再去掉功率、台数
const titles = computed(() => (g.value?.titles || []).map((t) => {
  if (t.zone !== 'src') return { ...t, text: t.zone === 'out' ? '供气' : '后处理' }
  const cs = lay2.value.devices.filter((d) => d.type === 'compressor'), st = (d) => D.value[d.id]?.state, kw = props.live?.summary?.total_kw?.value
  // 有断数的：台数后面注明，免得把看不到的当成停机；全都没数只写「空压机」
  const none = cs.filter((d) => ['OFFLINE', 'UNKNOWN', undefined].includes(st(d))), lost = none.length, pend = none.filter((d) => mapView(d, D.value[d.id]).st === 'nopoint').length, cut = [lost > pend && `${lost - pend} 台断数`, pend && `${pend} 台未接`].filter(Boolean).join(' · '), run = lost < cs.length ? ` · 运行 ${cs.filter((d) => D.value[d.id]?.running).length} / ${cs.length} 台` : ''
  const all = !run ? [] : lost ? [`空压机${run} · ${cut}`, `空压机${run.replace(' 台', '')} · ${cut.replace(/(\d+) 台(..)/g, '$2 $1')}`, `空压机 · ${cut}`, `空压机${run}`] : [...(kw != null ? [`空压机${run} · ${Number(kw).toFixed(1)} kW`, `空压机${run.replace('运行 ', '')} · ${Math.round(kw)} kW`] : []), `空压机${run}`]
  return { ...t, text: all.find((s) => noteW(s) <= t.room) || '空压机' }
}))
const sel = (id) => emit('select', id)

// 竖图的处理段压降：写在后处理那一行里（横图写在总管下面，见 dropNote）
const drop = computed(() => {
  const t = props.live?.summary?.treatment_drop
  if (!t || !g.value || o.value === 'h') return null
  const A = g.value.nodes.get(t.from), B = g.value.nodes.get(t.to)
  if (!A || !B) return null
  const row = g.value.rows.find((r) => r.ids.some((id) => { const n = g.value.nodes.get(id); return n.depth > A.depth && n.depth < B.depth }))
  if (!row) return null
  // 整行（「压降 … MPa（两端实测差） · ⚠ 滤芯可能堵塞」）放不下时：先去掉「（两端实测差）」（侧栏里有），还放不下再按宽度截断；字号不变（12）。
  // 放得下（不带警示时 390 宽都放得下）就和以前一样
  const avail = row.x + row.w - (firstMini.value[g.value.rows.indexOf(row)].x + 12) - 4, sep = tw(' · ⚠ ')
  const full = t.value == null ? '压降 —' : `压降 ${t.value.toFixed(3)} MPa（两端实测差）`, vw = t.warn ? '滤芯可能堵塞' : ''
  if (tw(full) + (vw ? sep + tw(vw) : 0) <= avail) return { row, text: full, warnText: vw, warn: t.warn }
  const ft = fitText(t.value == null ? full : `压降 ${t.value.toFixed(3)} MPa`, avail), rest = avail - tw(ft) - sep
  return { row, text: ft, warnText: vw && rest >= tw('滤芯…') ? fitText(vw, rest) : '', warn: t.warn }
})
const firstMini = computed(() => (g.value?.rows || []).map((r) => g.value.nodes.get(r.ids[0])))
</script>

<template>
  <div ref="root" class="tw2d-wrap" :class="{ 'tw-canvas': !list, 'tw2d-fit': fit, 'tw2d-scroll': scroll, 'tw2d-held': live?.stale }">
    <TwinList v-if="list" :layout="layout" :live="live" :selected="selected" @select="sel" />
    <TwinSchematic2D v-else-if="coord" :layout="layout" :live="live" :selected="selected" :fit="fit" :svg-style="air ? svgStyle || {} : null" @select="sel" />
    <svg v-else-if="g" class="tw2d" :class="`tw2d-${o}`" :style="svgStyle" :viewBox="`0 0 ${g.w} ${g.h}`" preserveAspectRatio="xMidYMid meet"
         role="group" :aria-label="`${layout.station_name || ''} 工艺流程图`">
      <defs><HatchDef /></defs>

      <!-- 手机：无测点处理设备合并行的底框 + 说明 -->
      <g v-for="(r, i) in g.rows" :key="'row' + i" class="tw-row">
        <rect class="tw-row-bg" :x="r.x" :y="r.y" :width="r.w" :height="r.h" rx="10" />
        <text class="tw-lbl" :x="firstMini[i].x + 12" :y="r.y + 14">后处理</text>
        <!-- 压降行基线 +32（以前 +29）：字号 11 → 12 后行框高了一点，和上面「后处理」的行框会叠 2 px；离下面的小图标（顶在 +40）还有空 -->
        <text v-if="drop && drop.row === r" class="tw-drop-t" :class="{ 'tw-drop-warn': drop.warn }" :x="firstMini[i].x + 12" :y="r.y + 32">{{ drop.text }}<tspan v-if="drop.warnText"> · ⚠ {{ drop.warnText }}</tspan></text>
      </g>

      <!-- 管道（界面设计 3.5）：外沿 + 内芯的压缩空气色；有气流时管内短划线流动、每隔约 46 一个白色小箭头（不动也看得出方向）；没气流是灰管，不知道有没有气（断数）是灰点线，旁通是细虚线 -->
      <g v-for="l in links" :key="l.a + '>' + l.b + (l.bypass ? '~' : '')">
        <path v-if="l.st !== 'unknown'" class="tsc-case tsc-air" :class="{ 'tsc-off': l.st !== 'on', 'tsc-bp': l.bypass }" :d="l.d" />
        <path class="tsc-pipe tsc-air" :class="{ 'tsc-off': l.st !== 'on', 'tsc-unk': l.st === 'unknown', 'tsc-bp': l.bypass }" :d="l.d" />
        <path v-if="l.st === 'on'" class="tsc-flow" :d="l.d" />
        <text v-if="l.bypass" class="tw-zone" :x="byLabel(l.pts).x" :y="byLabel(l.pts).y" text-anchor="middle">旁通 · 常闭</text>
      </g>
      <FlowArrows :list="arrows" m="air" />

      <text v-for="(t, i) in titles" :key="'z' + i" class="tw-zone" :x="t.x" :y="t.y" :text-anchor="t.end ? 'end' : null">{{ t.text }}</text>

      <TwinNode v-for="x in devs" :held="live?.stale" :key="x.dev.id" :x="x" :o="o" :selected="selected === x.dev.id" @select="sel" />
    </svg>
  </div>
</template>

<style>
.tw2d-wrap{position:relative;width:100%;min-height:0}
.tw2d-wrap .tw2d{display:block;width:100%;height:auto;max-height:100%}
.tw2d-fit{height:100%}
.tw2d-bleed>.tw2d-wrap{padding-inline:0}
/* 展示模式（fit）里的坐标式图：信息卡一排在上，工艺图占满剩下的高度并等比缩放（不再按 1:1 撑出容器、被图例盖住） */
.tw2d-fit>.tsc-root{height:100%;display:flex;flex-direction:column}
.tw2d-fit>.tsc-root>.tsc-wrap{flex:1;min-height:0}
.tw2d-fit>.tsc-root>.tsc-wrap>.tsc{width:100%;height:100%;min-width:0!important}
/* 手机横屏（矮）：信息卡让位给图 */
@media (max-height:500px){.tw2d-fit>.tsc-root>.tsc-info{display:none}}
.tw2d-scroll{overflow:auto;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain}
.tw2d-fit .tw2d{height:100%}
</style>
