<script setup>
// 2D 实时工艺图（SVG）：按 layout 的工艺连接自动排布，图纸风格沿用登录页 C 版（web/src/views/Login.vue）。
// - 设备状态：颜色 + 形状图标 + 文字；储气罐：压力条 + 加载 / 卸载设定线 + 上下限；总管压力：实测数值
// - 管道：只表达通 / 断 + 方向（固定速度虚线动画），不随估算流量变速
// - 无测点设备（冷干机、过滤器、联控柜）静态并标「无测点」；告警设备加高亮框
// orient: 'auto'（容器宽 < 640 用纵向）| 'h' | 'v'
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import StateIcon from './StateIcon.vue'
import { layout2D, linkFlows, view, primaryValue, fmtVal, bandScale } from '../../twin/state.js'

const props = defineProps({
  layout: Object, live: Object, selected: String,
  orient: { type: String, default: 'auto' },
  fit: { type: Boolean, default: false }, // true：撑满容器高度（展示模式）
  minScale: { type: Number, default: 0 }, // 横向图缩放低于它时不再缩小，改为可横向拖动（手机横屏：文字 ≥ 12px）
})
const emit = defineEmits(['select'])

const root = ref(null)
const width = ref(1000)
let ro = null
onMounted(() => {
  ro = new ResizeObserver(([e]) => { width.value = e.contentRect.width })
  ro.observe(root.value)
})
onBeforeUnmount(() => ro?.disconnect())

const o = computed(() => (props.orient === 'auto' ? (width.value < 640 ? 'v' : 'h') : props.orient))
const g = computed(() => (props.layout ? layout2D(props.layout, o.value) : null))
// 纵向（手机）至少 1:1，保证文字 ≥ 12px；放不下时容器横向拖动，页面本身不横向滚动
const minS = computed(() => (o.value === 'v' ? 1 : props.minScale))
const scroll = computed(() => !!g.value && minS.value > 0 && width.value / g.value.w < minS.value)
const svgStyle = computed(() => (scroll.value ? { width: g.value.w * minS.value + 'px', maxWidth: 'none', height: 'auto', maxHeight: 'none' } : null))
const flows = computed(() => linkFlows(props.layout, props.live))
const D = computed(() => props.live?.devices || {})
const devs = computed(() => (props.layout?.devices || []).map((dev) => {
  const n = g.value.nodes.get(dev.id)
  const d = D.value[dev.id]
  const v = view(d)
  const pv = primaryValue(dev, d)
  return { dev, n, d, v, pv, alarm: d?.alarm }
}))

// 储气罐压力条（局部坐标，罐身高 H）
function tankBar(dev, d, H) {
  const s = bandScale(dev.band)
  if (!s) return null
  const y = (p) => (p == null ? null : H / 2 - s.f(p) * H)
  const pv = d?.values?.find((x) => x.key === 'p')
  const p = pv?.quality === 'GOOD' ? pv.value : null
  const b = dev.band
  return {
    yLow: y(b.low_mpa), yHigh: y(b.high_mpa), yLoad: y(b.load_mpa), yUnload: y(b.unload_mpa), yTarget: y(b.target_mpa),
    yP: y(p), p, b,
    loadLabel: b.load_label || '加载', unloadLabel: b.unload_label || '卸载',
  }
}
const TANK = { h: { w: 44, h: 160 }, v: { w: 40, h: 124 } }
const kw = (dev) => (dev.rated_kw ? `${dev.rated_kw} kW` : '')
const sel = (id) => emit('select', id)
const onKey = (e, id) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sel(id) } }
const label = (x) => `${x.dev.name}${x.dev.tag ? ' ' + x.dev.tag : ''}：${x.v.label}${x.pv ? '，' + fmtVal(x.pv) + ' ' + (x.pv.unit || '') : ''}`
const ctrl = computed(() => {
  // 联控柜到空压机的信号线（虚线，一期只读）
  if (!g.value || o.value !== 'h') return []
  const out = []
  for (const [a, b] of props.layout.signals || []) {
    const A = g.value.nodes.get(a), B = g.value.nodes.get(b)
    if (A && B) out.push({ k: a + b, d: `M${A.x - A.w / 2},${A.y} H${B.x - 86} V${B.y} H${B.x - 74}` })
  }
  return out
})
</script>

<template>
  <div ref="root" class="tw2d-wrap" :class="{ 'tw2d-fit': fit, 'tw2d-scroll': scroll }">
    <svg v-if="g" class="tw2d" :class="`tw2d-${o}`" :style="svgStyle" :viewBox="`0 0 ${g.w} ${g.h}`" preserveAspectRatio="xMidYMid meet"
         role="group" :aria-label="`${layout.station_name || ''} 工艺流程图`">
      <defs>
        <marker id="tw-arr" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path class="tw-arrow" d="M0,0 L8,4 L0,8 Z" />
        </marker>
      </defs>

      <!-- 联控柜信号线 -->
      <path v-for="s in ctrl" :key="s.k" class="tw-cmd" :d="s.d" />

      <!-- 管道：底色 + 有气流时叠一层固定速度的虚线动画（只表示通 / 断和方向） -->
      <g v-for="l in g.links" :key="l.a + '>' + l.b">
        <path class="tw-pipe" :class="{ 'tw-pipe-off': !flows.get(l.a + '>' + l.b) }" :d="l.d" marker-end="url(#tw-arr)" />
        <path v-if="flows.get(l.a + '>' + l.b)" class="tw-flow" :d="l.d" />
      </g>

      <g v-for="x in devs" :key="x.dev.id" class="tw-node" :class="[`tw-t-${x.dev.type}`, { 'tw-sel': selected === x.dev.id, 'tw-has-alarm': x.alarm }]"
         :transform="`translate(${x.n.x},${x.n.y})`" role="button" tabindex="0" :aria-label="label(x)" :aria-pressed="selected === x.dev.id"
         @click="sel(x.dev.id)" @keydown="onKey($event, x.dev.id)">
        <rect class="tw-hit" :x="-x.n.w / 2 + 4" :y="-x.n.h / 2 + 2" :width="x.n.w - 8" :height="x.n.h - 4" rx="3" />
        <rect v-if="x.alarm" class="tw-halo" :class="`tw-sev-${x.alarm.severity}`" :x="-x.n.w / 2 + 4" :y="-x.n.h / 2 + 2" :width="x.n.w - 8" :height="x.n.h - 4" rx="3" />

        <!-- 空压机 -->
        <template v-if="x.dev.type === 'compressor'">
          <template v-if="o === 'h'">
            <rect class="tw-eq" x="-72" y="-11" width="30" height="22" />
            <text class="tw-bub-t" x="-57" y="3">kWh</text>
            <text class="tw-tag-s" x="-57" y="-16" text-anchor="middle">{{ x.dev.meter_tag || 'EM' }}</text>
            <path class="tw-pipe-thin" d="M-42,0 H-30" />
          </template>
          <template v-if="o === 'h'">
            <circle class="tw-eq" :class="`tw-eqc-${x.v.cls}`" r="28" />
            <path class="tw-eq-l" d="M-24,-14 L26,-7 M-24,14 L26,7" />
            <text class="tw-tag" y="45" text-anchor="middle">{{ x.dev.tag || x.dev.id }} · {{ kw(x.dev) }} {{ x.dev.drive_name }}</text>
            <StateIcon :icon="x.v.icon" :cls="x.v.cls" x="-64" y="58" />
            <text class="tw-st" :class="`tw-c-${x.v.cls}`" x="-56" y="62">{{ x.v.label }}</text>
            <text class="tw-val-s" x="70" y="62" text-anchor="end">{{ fmtVal(x.pv) }}<tspan class="tw-unit"> kW</tspan></text>
          </template>
          <template v-else>
            <!-- 纵向（手机）：文字在上，空压机在下，出口向下 -->
            <text class="tw-tag" y="-58" text-anchor="middle">{{ x.dev.tag || x.dev.id }} · {{ kw(x.dev) }}</text>
            <StateIcon :icon="x.v.icon" :cls="x.v.cls" :x="-6 - x.v.label.length * 6" y="-41" />
            <text class="tw-st" :class="`tw-c-${x.v.cls}`" :x="2 - x.v.label.length * 6" y="-37">{{ x.v.label }}</text>
            <text class="tw-val-s" y="-20" text-anchor="middle">{{ fmtVal(x.pv) }}<tspan class="tw-unit"> kW</tspan></text>
            <circle class="tw-eq" :class="`tw-eqc-${x.v.cls}`" cy="20" r="26" />
            <path class="tw-eq-l" d="M-22,8 L24,14 M-22,32 L24,26" />
          </template>
        </template>

        <!-- 储气罐 -->
        <template v-else-if="x.dev.type === 'tank'">
          <rect class="tw-eq" :x="-TANK[o].w / 2" :y="-TANK[o].h / 2" :width="TANK[o].w" :height="TANK[o].h" :rx="TANK[o].w / 2" />
          <template v-for="tb in [tankBar(x.dev, x.d, TANK[o].h - 36)]" :key="'tb'">
            <g v-if="tb" class="tw-bar">
              <rect class="tw-bar-track" x="-5" :y="-(TANK[o].h - 36) / 2" width="10" :height="TANK[o].h - 36" />
              <rect class="tw-bar-zone-low" x="-5" :y="tb.yLow" width="10" :height="(TANK[o].h - 36) / 2 - tb.yLow" />
              <rect class="tw-bar-zone-high" x="-5" :y="-(TANK[o].h - 36) / 2" width="10" :height="tb.yHigh + (TANK[o].h - 36) / 2" />
              <rect v-if="tb.yP != null" class="tw-bar-fill" :class="`tw-fill-${x.v.cls}`" x="-3" :y="tb.yP" width="6" :height="(TANK[o].h - 36) / 2 - tb.yP" />
              <!-- 设定线：加载 / 卸载（正常循环，不是告警） -->
              <path class="tw-set" :d="`M${-TANK[o].w / 2},${tb.yLoad} h${TANK[o].w}`" />
              <path class="tw-set" :d="`M${-TANK[o].w / 2},${tb.yUnload} h${TANK[o].w}`" />
              <text class="tw-set-t" :x="TANK[o].w / 2 + 4" :y="tb.yUnload + 3">{{ tb.unloadLabel }} {{ tb.b.unload_mpa.toFixed(2) }}</text>
              <text class="tw-set-t" :x="TANK[o].w / 2 + 4" :y="tb.yLoad + 3">{{ tb.loadLabel }} {{ tb.b.load_mpa.toFixed(2) }}</text>
              <template v-if="o === 'h'">
                <path class="tw-lim-low" :d="`M${-TANK[o].w / 2 - 7},${tb.yLow} h7`" />
                <path class="tw-lim-high" :d="`M${-TANK[o].w / 2 - 7},${tb.yHigh} h7`" />
                <text class="tw-lim-t" :x="-TANK[o].w / 2 - 9" :y="tb.yLow + 3" text-anchor="end">下限 {{ tb.b.low_mpa.toFixed(2) }}</text>
                <text class="tw-lim-t" :x="-TANK[o].w / 2 - 9" :y="tb.yHigh + 3" text-anchor="end">上限 {{ tb.b.high_mpa.toFixed(2) }}</text>
              </template>
              <path v-if="tb.yP != null" class="tw-ptr" :d="`M${TANK[o].w / 2 + 1},${tb.yP} l6,-4 v8 z`" />
            </g>
          </template>
          <template v-if="o === 'h'">
            <text class="tw-tag" :y="TANK.h.h / 2 + 16" text-anchor="middle">{{ x.dev.tag }} · {{ x.dev.name }}<tspan v-if="x.dev.volume_m3 >= 0.1" class="tw-tag-s"> {{ x.dev.volume_m3 }} m³</tspan></text>
            <template v-if="x.pv">
              <text class="tw-val" x="-4" :y="TANK.h.h / 2 + 36" text-anchor="end">{{ fmtVal(x.pv) }}</text>
              <text class="tw-unit" x="0" :y="TANK.h.h / 2 + 36">MPa(G)</text>
              <g :transform="`translate(64,${TANK.h.h / 2 + 32})`"><rect class="tw-k tw-k-measured" x="-17" y="-9" width="34" height="17" rx="2" /><text class="tw-k-t" y="4">实测</text></g>
              <StateIcon :icon="x.v.icon" :cls="x.v.cls" x="-26" :y="TANK.h.h / 2 + 50" />
              <text class="tw-st" :class="`tw-c-${x.v.cls}`" x="-18" :y="TANK.h.h / 2 + 54">{{ x.v.label }}</text>
            </template>
            <text v-else class="tw-nopt" :y="TANK.h.h / 2 + 34" text-anchor="middle">无测点</text>
          </template>
          <template v-else>
            <text class="tw-tag" :x="-TANK.v.w / 2 - 10" y="-30" text-anchor="end">{{ x.dev.tag }}</text>
            <text class="tw-lbl" :x="-TANK.v.w / 2 - 10" y="-16" text-anchor="end">{{ x.dev.name }}</text>
            <template v-if="x.pv">
              <text class="tw-val" :x="-TANK.v.w / 2 - 10" y="8" text-anchor="end">{{ fmtVal(x.pv) }}</text>
              <text class="tw-unit" :x="-TANK.v.w / 2 - 10" y="21" text-anchor="end">MPa(G) · 实测</text>
              <text class="tw-st" :class="`tw-c-${x.v.cls}`" :x="-TANK.v.w / 2 - 10" y="36" text-anchor="end">{{ x.v.label }}</text>
            </template>
            <text v-else class="tw-nopt" :x="-TANK.v.w / 2 - 10" y="6" text-anchor="end">无测点</text>
          </template>
        </template>

        <!-- 过滤器 -->
        <template v-else-if="x.dev.type === 'filter'">
          <path class="tw-eq" d="M-20,0 L0,-20 L20,0 L0,20 Z" />
          <path class="tw-eq-l" d="M0,-17 V17" stroke-dasharray="3 3" />
          <template v-if="o === 'h'">
            <text class="tw-tag" y="36" text-anchor="middle">{{ x.dev.tag }}</text>
            <text class="tw-lbl" y="50" text-anchor="middle">{{ x.dev.name }}</text>
            <text class="tw-nopt" y="64" text-anchor="middle">无测点</text>
          </template>
          <template v-else><text class="tw-lbl" x="30" y="-3">{{ x.dev.tag }} {{ x.dev.name }}</text><text class="tw-nopt" x="30" y="13">无测点</text></template>
        </template>

        <!-- 冷干机 -->
        <template v-else-if="x.dev.type === 'dryer'">
          <rect class="tw-eq" :x="o === 'h' ? -35 : -30" :y="o === 'h' ? -24 : -24" :width="o === 'h' ? 70 : 60" height="48" />
          <path class="tw-eq-l" :d="o === 'h' ? 'M-35,24 L35,-24' : 'M-30,24 L30,-24'" />
          <template v-if="o === 'h'">
            <text class="tw-tag" y="40" text-anchor="middle">{{ x.dev.tag }}</text>
            <text class="tw-lbl" y="54" text-anchor="middle">{{ x.dev.name }}</text>
            <text class="tw-nopt" y="68" text-anchor="middle">无测点</text>
          </template>
          <template v-else><text class="tw-lbl" x="40" y="-3">{{ x.dev.tag }} {{ x.dev.name }}</text><text class="tw-nopt" x="40" y="13">无测点</text></template>
        </template>

        <!-- 总管 + 压力变送器 -->
        <template v-else-if="x.dev.type === 'header'">
          <path class="tw-pipe tw-pipe-hdr" :d="o === 'h' ? 'M-62,0 H62' : 'M0,-22 V22'" />
          <template v-if="o === 'h'">
            <text class="tw-lbl" x="-60" y="-12">{{ x.dev.name }}</text>
            <path class="tw-pipe-thin" d="M0,0 V14" />
            <circle class="tw-bub" cx="0" cy="32" r="18" />
            <text class="tw-bub-t" x="0" y="29">PT</text><text class="tw-bub-t" x="0" y="42">{{ (x.dev.tag || '').replace(/^PT-?/, '') }}</text>
            <template v-if="x.pv">
              <text class="tw-val" x="22" y="28">{{ fmtVal(x.pv) }}</text>
              <text class="tw-unit" x="22" y="42">MPa(G)</text>
              <g transform="translate(94,24)"><rect class="tw-k tw-k-measured" x="-17" y="-9" width="34" height="17" rx="2" /><text class="tw-k-t" y="4">实测</text></g>
            </template>
            <text v-else class="tw-nopt" x="22" y="34">无测点</text>
          </template>
          <template v-else>
            <path class="tw-pipe-thin" d="M0,0 H14" />
            <circle class="tw-bub" cx="30" cy="0" r="15" />
            <text class="tw-bub-t" x="30" y="-2">PT</text><text class="tw-bub-t" x="30" y="9">{{ (x.dev.tag || '').replace(/^PT-?/, '') }}</text>
            <text class="tw-lbl" x="52" y="-8">{{ x.dev.name }}压力 · 实测</text>
            <text v-if="x.pv" class="tw-val" x="52" y="10">{{ fmtVal(x.pv) }}<tspan class="tw-unit"> MPa(G)</tspan></text>
          </template>
        </template>

        <!-- 用气车间 -->
        <template v-else-if="x.dev.type === 'workshop'">
          <template v-if="o === 'h'">
            <path class="tw-fillpipe" d="M-40,-8 L-24,0 L-40,8 Z" />
            <text class="tw-lbl" x="-20" y="4">至{{ x.dev.name }}</text>
          </template>
          <template v-else>
            <path class="tw-fillpipe" d="M-8,-14 L0,2 L8,-14 Z" />
            <text class="tw-lbl" x="14" y="-2">至{{ x.dev.name }}</text>
          </template>
        </template>

        <!-- 联控柜 -->
        <template v-else-if="x.dev.type === 'controller'">
          <rect class="tw-eq tw-ctl" x="-45" :y="o === 'h' ? -15 : -26" width="90" height="30" />
          <text class="tw-ctl-t" :y="o === 'h' ? 4 : -7" text-anchor="middle">{{ x.dev.name }}</text>
          <text class="tw-nopt" :y="o === 'h' ? 30 : 22" text-anchor="middle">{{ x.dev.tag }} · 无测点（一期只读）</text>
        </template>

        <!-- 传感器 -->
        <template v-else-if="x.dev.type === 'sensor'">
          <circle class="tw-bub" :cx="o === 'h' ? -44 : -x.n.w / 2 + 24" cy="0" r="15" />
          <text class="tw-bub-t" :x="o === 'h' ? -44 : -x.n.w / 2 + 24" y="3">{{ (x.dev.tag || 'TE').split('-')[0] }}</text>
          <text class="tw-lbl" :x="o === 'h' ? -24 : -x.n.w / 2 + 46" y="-6">{{ x.dev.name }}</text>
          <text class="tw-val-s" :x="o === 'h' ? -24 : -x.n.w / 2 + 46" y="9">
            <tspan v-for="(v, i) in x.d?.values || []" :key="v.key">{{ i ? ' · ' : '' }}{{ fmtVal(v) }} {{ v.unit }}</tspan>
            <tspan v-if="!(x.d?.values || []).some((v) => v.value != null)" class="tw-nopt"> {{ x.v.label }}</tspan>
          </text>
        </template>
      </g>
    </svg>
  </div>
</template>

<style>
.tw2d-wrap{position:relative;width:100%;min-height:0}
.tw2d-wrap .tw2d{display:block;width:100%;height:auto;max-height:100%}
.tw2d-fit{height:100%}
.tw2d-scroll{overflow:auto;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain}
.tw2d-fit .tw2d{height:100%}
[data-theme="dark"]{--tw-pipe:#56616c;--tw-eq:#8a939b;--tw-sig:#5b6672;--tw-sheet:var(--panel);--tw-accent:#3987e5;--tw-info:#3987e5}
[data-theme="light"]{--tw-pipe:#9a9993;--tw-eq:#6e6d68;--tw-sig:#b0afa8;--tw-sheet:var(--panel);--tw-accent:#2a78d6;--tw-info:#2a78d6}
.tw2d text{font-family:var(--font-mono)}
.tw2d .tw-pipe{fill:none;stroke:var(--tw-pipe);stroke-width:2}
.tw2d .tw-pipe-off{opacity:.55}
.tw2d .tw-pipe-hdr{stroke-width:4}
.tw2d .tw-pipe-thin{fill:none;stroke:var(--tw-pipe);stroke-width:1}
.tw2d .tw-fillpipe{fill:var(--tw-pipe)}
.tw2d .tw-arrow{fill:var(--tw-pipe)}
.tw2d .tw-flow{fill:none;stroke:var(--tw-accent);stroke-width:2;stroke-dasharray:2 14;stroke-linecap:round;animation:tw-flow 1.4s linear infinite}
@keyframes tw-flow{to{stroke-dashoffset:-16}}
.tw2d .tw-cmd{fill:none;stroke:var(--tw-accent);stroke-width:1.1;stroke-dasharray:5 4;opacity:.6}
.tw2d .tw-eq{fill:var(--tw-sheet);stroke:var(--tw-eq);stroke-width:1.5}
.tw2d .tw-eqc-good{stroke:var(--st-good)}
.tw2d .tw-eqc-warn{stroke:var(--st-warn)}
.tw2d .tw-eqc-crit{stroke:var(--st-crit)}
.tw2d .tw-eqc-off,.tw2d .tw-eqc-unknown{stroke:var(--st-off);stroke-dasharray:none}
.tw2d .tw-eqc-unknown{stroke-dasharray:4 3}
.tw2d .tw-eq-l{fill:none;stroke:var(--tw-eq);stroke-width:1.2}
.tw2d .tw-tag{font-size:12px;fill:var(--ink-2)}
.tw2d .tw-tag-s{font-size:12px;fill:var(--muted)}
.tw2d .tw-lbl{font-family:var(--font-sans);font-size:12px;fill:var(--muted)}
.tw2d .tw-val{font-size:16px;fill:var(--ink-1);font-weight:500}
.tw2d .tw-val-s{font-size:12px;fill:var(--ink-1)}
.tw2d .tw-unit{font-size:12px;fill:var(--muted);font-weight:400}
.tw2d .tw-st{font-family:var(--font-sans);font-size:12px;font-weight:500}
.tw2d .tw-nopt{font-family:var(--font-sans);font-size:12px;fill:var(--muted);font-style:italic}
.tw2d .tw-bub{fill:var(--tw-sheet);stroke:var(--tw-eq);stroke-width:1.2}
.tw2d .tw-bub-t{font-size:12px;fill:var(--ink-2);text-anchor:middle}
.tw2d .tw-ctl{stroke:var(--tw-accent)}
.tw2d .tw-ctl-t{font-family:var(--font-sans);font-size:12px;fill:var(--ink-1)}
.tw2d .tw-k{fill:none;stroke:var(--axisline);stroke-width:1}
.tw2d .tw-k-t{font-family:var(--font-sans);font-size:12px;fill:var(--ink-2);text-anchor:middle}
/* 状态色（和总览卡片、历史曲线状态色带一致） */
.tw-c-good{fill:var(--st-good);stroke:var(--st-good)}
.tw-c-warn{fill:var(--st-warn);stroke:var(--st-warn)}
.tw-c-crit{fill:var(--st-crit);stroke:var(--st-crit)}
.tw-c-off,.tw-c-unknown,.tw-c-none{fill:var(--st-off);stroke:var(--st-off)}
.tw-c-info{fill:var(--tw-info);stroke:var(--tw-info)}
.tw2d text.tw-st{stroke:none}
.tw-ic .tw-stroke{fill:none}
.tw-ic.tw-c-off .tw-stroke,.tw-ic.tw-c-unknown .tw-stroke{stroke:var(--st-off)}
.tw-ic-t{font-family:var(--font-sans);font-size:7px;font-weight:700;stroke:none}
/* 储气罐压力条 */
.tw2d .tw-bar-track{fill:var(--track)}
.tw2d .tw-bar-zone-low{fill:var(--st-crit);opacity:.22}
.tw2d .tw-bar-zone-high{fill:var(--st-warn);opacity:.22}
.tw2d .tw-bar-fill{fill:var(--tw-info)}
.tw2d .tw-fill-good{fill:var(--st-good)}.tw2d .tw-fill-warn{fill:var(--st-warn)}.tw2d .tw-fill-crit{fill:var(--st-crit)}
.tw2d .tw-set{stroke:var(--tw-accent);stroke-width:1.2;stroke-dasharray:4 3}
.tw2d .tw-set-t{font-family:var(--font-sans);font-size:12px;fill:var(--tw-accent)}
.tw2d .tw-lim-low{stroke:var(--st-crit);stroke-width:1.5}
.tw2d .tw-lim-high{stroke:var(--st-warn);stroke-width:1.5}
.tw2d .tw-lim-t{font-family:var(--font-sans);font-size:12px;fill:var(--muted)}
.tw2d .tw-ptr{fill:var(--ink-1)}
/* 交互 */
.tw2d .tw-node{cursor:pointer;outline:none}
.tw2d .tw-hit{fill:transparent;stroke:none}
.tw2d .tw-node:hover .tw-hit{fill:var(--track);opacity:.5}
.tw2d .tw-node:focus-visible .tw-hit,.tw2d .tw-sel .tw-hit{stroke:var(--tw-accent);stroke-width:1.5;fill:none}
.tw2d .tw-halo{fill:none;stroke-width:2;animation:tw-pulse 1.6s ease-in-out infinite}
.tw2d .tw-sev-critical{stroke:var(--st-crit)}
.tw2d .tw-sev-warning{stroke:var(--st-warn)}
.tw2d .tw-sev-info{stroke:var(--tw-info);stroke-dasharray:5 3}
@keyframes tw-pulse{50%{opacity:.35}}

@media (prefers-reduced-motion:reduce){.tw2d .tw-flow,.tw2d .tw-halo{animation:none}}
</style>
