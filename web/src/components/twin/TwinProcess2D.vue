<script setup>
const UNIT_W = 30   // 单位列宽（kWh / kPa / dBm / s 前，12px）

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
import StateIcon from './StateIcon.vue'
import TwinSchematic2D from './TwinSchematic2D.vue'
import { layout2D, linkFlows, view, primaryValue, fmtVal, bandScale, SEV_NAME, isCard, only3d, tw, RUN_ROW } from '../../twin/state.js'
import { kindShort, simStation } from '../../twin/sim.js'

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
const K = (kind) => kindShort(kind, simStation.value)
const kw = (dev) => (dev.rated_kw ? `${dev.rated_kw} kW` : '')
// 机组标签：位号；没有位号（自动底图、老的默认图）用名称，不显示设备编码
const devLabel = (dev) => dev.tag || short(dev.name, 8) || dev.id
// 组态格式里没配压力带的储气罐（自动底图）：状态就是「实测」，和左边的「实测」徽标重复，不再写一遍
const dupSt = (x) => !!x.dev.template && x.d?.state === 'MEASURED'

// 储气罐压力条（局部坐标，条高 H，中心 0）
function tankBar(dev, d, H) {
  const s = bandScale(dev.band)
  if (!s) return null
  const y = (p) => (p == null ? null : H / 2 - s.f(p) * H)
  const pv = d?.values?.find((x) => x.key === 'p')
  const p = pv?.quality === 'GOOD' ? pv.value : null
  const b = dev.band
  const st = d?.state
  return {
    yLow: y(b.low_mpa), yHigh: y(b.high_mpa), yLoad: y(b.load_mpa), yUnload: y(b.unload_mpa), yP: y(p), p, b,
    fill: st === 'LOW' ? 'crit' : st === 'HIGH' ? 'warn' : 'q',
    loadLabel: b.load_label || '加载', unloadLabel: b.unload_label || '卸载',
  }
}
const TANK = { h: { w: 44, h: 160 }, v: { w: 40, h: 124 } }
const sel = (id) => emit('select', id)
const onKey = (e, id) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sel(id) } }
const label = (x) => `${x.dev.name}${x.dev.tag ? ' ' + x.dev.tag : ''}：${stLabel(x.v.label)}${x.pv ? '，' + fmtVal(x.pv) + ' ' + (x.pv.unit || '') : ''}${x.alarm ? '，告警：' + x.alarm.title : ''}`
// 按像素宽度截断 / 换行（tw() 估算文字宽度）
// 模拟站：设备状态「实测」显示为「模拟」，与「模拟信号」徽标一致
const stLabel = (l) => (l === '实测' && simStation.value ? '模拟' : l)
const fitText = (s, px) => { if (!s) return s; if (tw(s) <= px) return s; let t = s; while (t.length > 1 && tw(t + '…') > px) t = t.slice(0, -1); return t + '…' }
const wrapName = (s, px) => { if (!s || tw(s) <= px) return [s]; let a = s; while (a.length > 1 && tw(a) > px) a = a.slice(0, -1); const b = s.slice(a.length); return [a, fitText(b, px)] }
// 居中文字贴图边时往里挪，左右各留 ≥ 24px（Fable 10：CP-01 首字被左缘裁掉）
const EDGE = 28
const edgeDx = (x, s, px = 12) => {
  const hw = tw(s, px) / 2, L = x.n.x - hw - EDGE, R = g.value.w - EDGE - (x.n.x + hw)
  return L < 0 ? -L : R < 0 ? R : 0
}
const ctlNote = (x) => `${x.dev.tag} · 一期未接入（不读设定值）`
const short = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + '…' : s)
// 告警框标签按框宽截断（12 px：汉字 12、其他约 7）；连两个字的标题都放不下就只写级别
const tw12 = (s) => [...s].reduce((a, c) => a + (c.charCodeAt(0) > 0x2e80 ? 12 : 7), 0)
const haloText = (x) => {
  const sev = SEV_NAME[x.alarm.severity]
  if (o.value === 'v' && x.dev.type === 'compressor') return sev
  const avail = x.n.w - 6 - 9 - 10 - 8, head = sev + ' · '
  let t = short(x.alarm.title || '', o.value === 'h' ? 11 : x.dev.type === 'tank' ? 6 : 8)
  while (t && tw12(head + t) > avail) t = t.length > 2 ? t.slice(0, -2) + '…' : ''
  return t && t !== '…' ? head + t : sev
}
// 通用卡片（配电箱 / 模块 / 网关 / 插座 / 多读数传感器）：最多 4 行读数
const QSHORT = { BAD_OPEN: '断线', BAD_OVER: '超量程', STALE: '超时', PENDING: '未接入', BAD_COMM: '通讯失败', BAD_CONFIG: '配置错' }
// 水泵（RUN_ROW）：后端按 run 测点判运行 / 停机（不进 values），卡里单列一行「运行状态」，读数取前 3 行
const cardRows = (x) => (x.d?.values || []).slice(0, RUN_ROW.has(x.dev.type) ? 3 : 4).map((v) => ({
  k: v.key, label: v.label, unit: v.unit === 's 前' ? 's 前' : v.unit || '',
  text: v.value == null ? (QSHORT[v.quality] || '—') : typeof v.value === 'string' ? v.value : fmtVal(v, v.unit === 'kW' ? 3 : undefined),
  bad: v.value == null || ['BAD_OPEN', 'BAD_OVER'].includes(v.quality),
})).concat(RUN_ROW.has(x.dev.type) ? [{ k: '_run', label: '运行状态', unit: '', text: stLabel(x.v.label) || '—', bad: !['RUN', 'STOP'].includes(x.d?.state) }] : [])
const ICON = { panel: 'AP', module: 'AI', pump: 'P', gateway: 'GW', lora_gw: 'LG', plug: 'XS', sensor: 'TE', chiller: 'CH', tower: 'CT', water_header: 'WH', zone: 'AHU' }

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

      <g v-for="x in devs" :key="x.dev.id" class="tw-node" :class="[`tw-t-${x.dev.type}`, { 'tw-sel': selected === x.dev.id, 'tw-has-alarm': x.alarm, 'tw-mini': x.n.mini }]"
         :transform="`translate(${x.n.x},${x.n.y})`" role="button" tabindex="0" :aria-label="label(x)" :aria-pressed="selected === x.dev.id"
         @click="sel(x.dev.id)" @keydown="onKey($event, x.dev.id)">
        <rect class="tw-hit" :x="-x.n.w / 2 + 3" :y="-x.n.h / 2 + 2" :width="x.n.w - 6" :height="x.n.h - 4" rx="4" />
        <rect v-if="selected === x.dev.id" class="tw-glow" :style="{ stroke: ({ good: 'var(--st-good)', warn: 'var(--st-warn)', crit: 'var(--st-crit)' })[x.v.cls] || 'var(--st-off)' }" :x="-x.n.w / 2 + 0.75" :y="-x.n.h / 2 - 0.25" :width="x.n.w - 1.5" :height="x.n.h + 0.5" rx="6.25" />
        <!-- 告警框：告警色 + 图标 + 级别（框扩到包住全部标签） -->
        <g v-if="x.alarm" class="tw-halo" :class="`tw-sev-${x.alarm.severity}`">
          <rect :x="-x.n.w / 2 + 3" :y="-x.n.h / 2 + 2" :width="x.n.w - 6" :height="x.n.h - 4" rx="4" />
          <g :transform="`translate(${-x.n.w / 2 + 12},${o === 'v' && x.dev.type === 'tank' ? x.n.h / 2 - 14 : o === 'h' && x.dev.type === 'header' ? -x.n.h / 2 - 8 : -x.n.h / 2 + 13})`">
            <path v-if="x.alarm.severity === 'warning'" class="tw-halo-ic" d="M0,-6 L6,5 L-6,5 Z" />
            <rect v-else-if="x.alarm.severity === 'critical'" class="tw-halo-ic" x="-5" y="-5" width="10" height="10" />
            <circle v-else class="tw-halo-ic tw-halo-ring" r="5" />
            <text class="tw-halo-t" x="10" y="4"><title>{{ SEV_NAME[x.alarm.severity] }} · {{ x.alarm.title }}</title>{{ haloText(x) }}</text>
          </g>
        </g>

        <!-- 通用卡片：配电箱 / 采集模块 / 树莓派 / LoRa 网关 / 插座 / 多读数传感器，以及没有专门图元的类型（冷机、冷却塔…） -->
        <template v-if="x.card">
          <rect class="tw-card" :class="`tw-eqc-${x.v.cls}`" :x="-x.n.w / 2 + 6" :y="-x.n.h / 2 + 5" :width="x.n.w - 12" :height="x.n.h - 10" rx="8" />
          <text class="tw-tag" :x="-x.n.w / 2 + 14" :y="-x.n.h / 2 + 22">{{ x.dev.tag || ICON[x.dev.type] || '' }}</text>
          <StateIcon :icon="x.v.icon" :cls="x.v.cls" :x="x.n.w / 2 - 22 - tw(short(stLabel(x.v.label), 8))" :y="-x.n.h / 2 + 18" />
          <text class="tw-st" :class="`tw-c-${x.v.cls}`" :x="x.n.w / 2 - 14" text-anchor="end" :y="-x.n.h / 2 + 22">{{ short(stLabel(x.v.label), 8) }}</text>
          <text v-for="(ln, li) in wrapName(x.dev.name, x.n.w - 28)" :key="li" class="tw-lbl tw-card-name" :x="-x.n.w / 2 + 14" :y="-x.n.h / 2 + 41 + li * 15"><title>{{ x.dev.name }}</title>{{ ln }}</text>
          <g v-for="(r, i) in cardRows(x)" :key="r.k" :transform="`translate(0,${-x.n.h / 2 + 64 + (wrapName(x.dev.name, x.n.w - 28).length - 1) * 15 + i * 16})`">
            <!-- 数值右对齐到固定位置、单位放固定宽度列左对齐（11-12）：卡内各行数字右边缘对齐 -->
            <text class="tw-lbl" :x="-x.n.w / 2 + 14"><title>{{ r.label }}</title>{{ fitText(r.label, x.n.w - 40 - UNIT_W - tw(r.text || '')) }}</text>
            <text class="tw-val-s" :class="{ 'tw-bad': r.bad }" :x="x.n.w / 2 - 14 - UNIT_W" text-anchor="end">{{ r.text }}</text>
            <text v-if="!r.bad && r.unit" class="tw-unit" :x="x.n.w / 2 - 14 - UNIT_W + 4">{{ r.unit }}</text>
          </g>
        </template>

        <!-- 调压过滤器（带机械压力表，无测点） -->
        <template v-else-if="x.dev.type === 'regulator'">
          <path class="tw-eq" d="M-16,0 L0,-16 L16,0 L0,16 Z" />
          <path class="tw-eq-l" d="M-10,6 L10,-6" />
          <path class="tw-pipe-thin" d="M0,-16 V-24" /><circle class="tw-bub" cx="0" cy="-32" r="9" /><path class="tw-eq-l" d="M0,-32 L4,-37" />
          <template v-if="o === 'h'">
            <text class="tw-tag" y="32" text-anchor="middle">{{ x.dev.tag }}</text>
            <text class="tw-lbl" y="46" text-anchor="middle">{{ x.dev.name }}</text>
            <text class="tw-nopt" y="60" text-anchor="middle">机械表 · 无测点</text>
          </template>
          <template v-else><text class="tw-lbl" x="26" y="-3">{{ x.dev.tag }} {{ x.dev.name }}</text><text class="tw-nopt" x="26" y="13">机械表 · 无测点</text></template>
        </template>

        <!-- 球阀 + 消音器（放气 = 模拟用气） -->
        <template v-else-if="x.dev.type === 'vent'">
          <template v-if="o === 'h'">
            <path class="tw-eq" d="M-44,-9 L-28,0 L-44,9 Z M-12,-9 L-28,0 L-12,9 Z" />
            <path class="tw-eq-l" d="M-28,0 V-14 M-34,-14 H-22" />
            <rect class="tw-eq" x="-10" y="-6" width="20" height="12" rx="6" />
            <path class="tw-eq-l" d="M14,-6 l8,-4 M14,0 h9 M14,6 l8,4" />
            <text class="tw-tag" x="-44" y="64">{{ x.dev.tag }} · 球阀 + 消音器</text>
            <text class="tw-lbl" x="-44" y="79">放气（模拟用气）</text>
          </template>
          <template v-else>
            <path class="tw-eq" d="M-9,-16 L0,0 L9,-16 Z M-9,16 L0,0 L9,16 Z" />
            <text class="tw-lbl" x="18" y="-2">{{ x.dev.tag }} 球阀 + 消音器</text><text class="tw-lbl" x="18" y="13">放气（模拟用气）</text>
          </template>
        </template>

        <!-- 空压机 -->
        <template v-else-if="x.dev.type === 'compressor'">
          <template v-if="o === 'h'">
            <!-- 电表框离告警框左边线 ≥ 10 px（Fable 4c：黄框边线切「EM-02」） -->
            <rect class="tw-eq" x="-64" y="-11" width="30" height="22" />
            <text class="tw-bub-t" x="-49" y="3">kWh</text>
            <text class="tw-tag-s" x="-49" y="-16" text-anchor="middle">{{ x.dev.meter_tag || 'EM' }}</text>
            <path class="tw-pipe-thin" d="M-34,0 H-29" />
            <circle class="tw-eq" :class="`tw-eqc-${x.v.cls}`" r="28" />
            <path class="tw-eq-l" d="M-24,-14 L26,-7 M-24,14 L26,7" />
            <text class="tw-tag" y="45" text-anchor="middle">{{ devLabel(x.dev) }} · {{ kw(x.dev) }} {{ x.dev.drive_name }}</text>
            <StateIcon :icon="x.v.icon" :cls="x.v.cls" :x="-64" :y="58" />
            <text class="tw-st" :class="`tw-c-${x.v.cls}`" x="-56" y="62">{{ short(stLabel(x.v.label), 7) }}</text>
            <text class="tw-val-s" x="70" y="62" text-anchor="end">{{ fmtVal(x.pv) }}<tspan class="tw-unit"> kW</tspan></text>
          </template>
          <template v-else>
            <!-- 纵向（手机）：位号一行、功率一行，状态、读数，下面是机器 -->
            <text class="tw-tag" y="-60" text-anchor="middle">{{ devLabel(x.dev) }}</text>
            <text class="tw-tag-s" y="-46" text-anchor="middle">{{ kw(x.dev) }}{{ x.dev.drive === 'vsd' ? ' 变频' : '' }}</text>
            <StateIcon :icon="x.v.icon" :cls="x.v.cls" :x="-tw(short(stLabel(x.v.label), 5)) / 2 - 4" :y="-31" />
            <text class="tw-st" :class="`tw-c-${x.v.cls}`" :x="-tw(short(stLabel(x.v.label), 5)) / 2 + 4" y="-27">{{ short(stLabel(x.v.label), 5) }}</text>
            <text class="tw-val-s" y="-11" text-anchor="middle">{{ fmtVal(x.pv) }}<tspan class="tw-unit"> kW</tspan></text>
            <circle class="tw-eq" :class="`tw-eqc-${x.v.cls}`" cy="22" r="22" />
            <path class="tw-eq-l" d="M-19,12 L20,17 M-19,32 L20,27" />
          </template>
        </template>

        <!-- 储气罐（合并行里的小图标） -->
        <template v-else-if="x.dev.type === 'tank' && x.n.mini">
          <rect class="tw-eq" x="-9" y="-16" width="18" height="32" rx="9" />
          <text class="tw-tag-s" y="30" text-anchor="middle">{{ x.dev.tag }}</text>
        </template>

        <!-- 储气罐 -->
        <template v-else-if="x.dev.type === 'tank'">
          <rect class="tw-eq" :x="-TANK[o].w / 2" :y="-TANK[o].h / 2" :width="TANK[o].w" :height="TANK[o].h" :rx="TANK[o].w / 2" />
          <template v-for="tb in [tankBar(x.dev, x.d, TANK[o].h - 36)]" :key="'tb'">
            <g v-if="tb" class="tw-bar">
              <rect class="tw-bar-track" x="-5" :y="-(TANK[o].h - 36) / 2" width="10" :height="TANK[o].h - 36" />
              <rect class="tw-bar-zone-low" x="-5" :y="tb.yLow" width="10" :height="(TANK[o].h - 36) / 2 - tb.yLow" />
              <rect class="tw-bar-zone-high" x="-5" :y="-(TANK[o].h - 36) / 2" width="10" :height="tb.yHigh + (TANK[o].h - 36) / 2" />
              <rect class="tw-bar-band" x="-5" :y="tb.yUnload" width="10" :height="tb.yLoad - tb.yUnload" />
              <rect v-if="tb.yP != null" class="tw-bar-fill" :class="`tw-fill-${tb.fill}`" x="-3" :y="tb.yP" width="6" :height="(TANK[o].h - 36) / 2 - tb.yP" />
              <!-- 当前值指针：罐体内、压力条左侧（不压右侧设定线文字） -->
              <path v-if="tb.yP != null" class="tw-ptr" :d="`M-7,${tb.yP} l-7,-4 v8 z`" />
              <!-- 右侧：加载 / 卸载设定线（正常循环，不是告警），人工录入 -->
              <path class="tw-set" :d="`M${-TANK[o].w / 2},${tb.yLoad} h${TANK[o].w + 4}`" />
              <path class="tw-set" :d="`M${-TANK[o].w / 2},${tb.yUnload} h${TANK[o].w + 4}`" />
              <text class="tw-set-t" :x="TANK[o].w / 2 + 7" :y="tb.yUnload + 4">{{ tb.unloadLabel }} {{ tb.b.unload_mpa.toFixed(2) }}</text>
              <text class="tw-set-t" :x="TANK[o].w / 2 + 7" :y="tb.yLoad + 4">{{ tb.loadLabel }} {{ tb.b.load_mpa.toFixed(2) }}</text>
              <text class="tw-src-t" :x="TANK[o].w / 2 + 7" :y="tb.yLoad + 19">人工录入</text>
              <!-- 左侧：上下限（横向写数；纵向空间不够，只画刻度，数值在底部一行） -->
              <path class="tw-lim-low" :d="`M${-TANK[o].w / 2 - 7},${tb.yLow} h9`" />
              <path class="tw-lim-high" :d="`M${-TANK[o].w / 2 - 7},${tb.yHigh} h9`" />
              <template v-if="o === 'h'">
                <text class="tw-lim-t" :x="-TANK[o].w / 2 - 10" :y="tb.yLow + 4" text-anchor="end">下限 {{ tb.b.low_mpa.toFixed(2) }}</text>
                <text class="tw-lim-t" :x="-TANK[o].w / 2 - 10" :y="tb.yHigh + 4" text-anchor="end">上限 {{ tb.b.high_mpa.toFixed(2) }}</text>
              </template>
              <text v-else class="tw-src-t" :x="TANK[o].w / 2 + 7" :y="TANK.v.h / 2 + 4">上下限 {{ tb.b.low_mpa.toFixed(2) }} / {{ tb.b.high_mpa.toFixed(2) }}</text>
            </g>
          </template>
          <template v-if="o === 'h'">
            <text class="tw-tag" :y="TANK.h.h / 2 + 18" text-anchor="middle">{{ x.dev.tag }} · {{ x.dev.name }}<tspan v-if="x.dev.volume_m3 >= 0.1" class="tw-tag-s"> · {{ x.dev.volume_m3 }} m³</tspan></text>
            <template v-if="x.pv">
              <text class="tw-val" :y="TANK.h.h / 2 + 40" text-anchor="middle">{{ fmtVal(x.pv) }}<tspan class="tw-unit" dx="4">MPa(G)</tspan></text>
              <g :transform="`translate(${-(tw(K('measured')) + 10 + (dupSt(x) ? 0 : 22 + tw(stLabel(x.v.label)))) / 2},${TANK.h.h / 2 + 58})`">
                <rect class="tw-k" :class="{ 'tw-k-sim': simStation }" x="0" y="-9" :width="tw(K('measured')) + 10" height="17" rx="2" />
                <text class="tw-k-t" :x="(tw(K('measured')) + 10) / 2" y="4">{{ K('measured') }}</text>
                <template v-if="!dupSt(x)">
                  <StateIcon :icon="x.v.icon" :cls="x.v.cls" :x="tw(K('measured')) + 22" :y="0" />
                  <text class="tw-st" :class="`tw-c-${x.v.cls}`" :x="tw(K('measured')) + 30" y="4">{{ stLabel(x.v.label) }}</text>
                </template>
              </g>
            </template>
            <text v-else class="tw-nopt" :y="TANK.h.h / 2 + 38" text-anchor="middle">无测点</text>
          </template>
          <template v-else>
            <text class="tw-tag" :x="-TANK.v.w / 2 - 12" y="-40" text-anchor="end">{{ x.dev.tag }}</text>
            <text class="tw-lbl" :x="-TANK.v.w / 2 - 12" y="-25" text-anchor="end">{{ x.dev.name }}{{ x.dev.volume_m3 >= 0.1 ? ` · ${x.dev.volume_m3} m³` : '' }}</text>
            <template v-if="x.pv">
              <text class="tw-val" :x="-TANK.v.w / 2 - 12" y="0" text-anchor="end">{{ fmtVal(x.pv) }}</text>
              <text class="tw-unit" :x="-TANK.v.w / 2 - 12" y="15" text-anchor="end">MPa(G)</text>
              <text class="tw-lbl" :x="-TANK.v.w / 2 - 12" y="30" text-anchor="end">{{ K('measured') }}</text>
              <text v-if="!dupSt(x)" class="tw-st" :class="`tw-c-${x.v.cls}`" :x="-TANK.v.w / 2 - 12" y="46" text-anchor="end">{{ stLabel(x.v.label) }}</text>
            </template>
            <text v-else class="tw-nopt" :x="-TANK.v.w / 2 - 12" y="6" text-anchor="end">无测点</text>
          </template>
        </template>

        <!-- 过滤器 -->
        <template v-else-if="x.dev.type === 'filter'">
          <template v-if="x.n.mini">
            <path class="tw-eq" d="M-13,0 L0,-13 L13,0 L0,13 Z" /><path class="tw-eq-l" d="M0,-11 V11" stroke-dasharray="3 3" />
            <text class="tw-tag-s" y="30" text-anchor="middle">{{ x.dev.tag }}</text>
          </template>
          <template v-else>
            <path class="tw-eq" d="M-20,0 L0,-20 L20,0 L0,20 Z" />
            <path class="tw-eq-l" d="M0,-17 V17" stroke-dasharray="3 3" />
            <template v-if="o === 'h'">
              <text class="tw-tag" y="36" text-anchor="middle">{{ x.dev.tag }}</text>
              <text class="tw-lbl" y="51" text-anchor="middle">{{ x.dev.name }}</text>
              <text class="tw-nopt" y="66" text-anchor="middle">无测点</text>
            </template>
            <template v-else><text class="tw-lbl" x="30" y="-3">{{ x.dev.tag }} {{ x.dev.name }}</text><text class="tw-nopt" x="30" y="13">无测点</text></template>
          </template>
        </template>

        <!-- 冷干机 -->
        <template v-else-if="x.dev.type === 'dryer'">
          <template v-if="x.n.mini">
            <rect class="tw-eq" x="-16" y="-12" width="32" height="24" /><path class="tw-eq-l" d="M-16,12 L16,-12" />
            <text class="tw-tag-s" y="30" text-anchor="middle">{{ x.dev.tag }}</text>
          </template>
          <template v-else>
            <rect class="tw-eq" :x="o === 'h' ? -35 : -30" y="-24" :width="o === 'h' ? 70 : 60" height="48" />
            <path class="tw-eq-l" :d="o === 'h' ? 'M-35,24 L35,-24' : 'M-30,24 L30,-24'" />
            <template v-if="o === 'h'">
              <text class="tw-tag" y="40" text-anchor="middle">{{ x.dev.tag }}</text>
              <text class="tw-lbl" y="55" text-anchor="middle">{{ x.dev.name }}</text>
              <text class="tw-nopt" y="70" text-anchor="middle">无测点</text>
            </template>
            <template v-else><text class="tw-lbl" x="40" y="-3">{{ x.dev.tag }} {{ x.dev.name }}</text><text class="tw-nopt" x="40" y="13">无测点</text></template>
          </template>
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
              <text class="tw-val" x="24" y="30">{{ fmtVal(x.pv) }}<tspan class="tw-unit" dx="4">MPa(G)</tspan></text>
              <g transform="translate(24,48)"><rect class="tw-k" :class="{ 'tw-k-sim': simStation }" x="0" y="-9" :width="tw(K('measured')) + 10" height="17" rx="2" /><text class="tw-k-t" :x="(tw(K('measured')) + 10) / 2" y="4">{{ K('measured') }}</text></g>
            </template>
            <text v-else class="tw-nopt" x="24" y="34">无测点</text>
          </template>
          <template v-else>
            <path class="tw-pipe-thin" d="M0,0 H14" />
            <circle class="tw-bub" cx="30" cy="0" r="15" />
            <text class="tw-bub-t" x="30" y="-2">PT</text><text class="tw-bub-t" x="30" y="9">{{ (x.dev.tag || '').replace(/^PT-?/, '') }}</text>
            <text class="tw-lbl" x="52" y="-12">{{ x.dev.name }}压力</text>
            <text v-if="x.pv" class="tw-val" x="52" y="8">{{ fmtVal(x.pv) }}<tspan class="tw-unit" dx="4">MPa(G)</tspan></text>
            <text class="tw-lbl" x="52" y="25">{{ K('measured') }}</text>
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

        <!-- 联控柜：一期不接入，不画信号线 -->
        <template v-else-if="x.dev.type === 'controller'">
          <rect class="tw-eq tw-ctl" x="-45" :y="o === 'h' ? -15 : -26" width="90" height="30" />
          <text class="tw-ctl-t" :y="o === 'h' ? 4 : -7" text-anchor="middle">{{ x.dev.name }}</text>
          <text class="tw-nopt" :x="edgeDx(x, ctlNote(x))" :y="o === 'h' ? 30 : 22" text-anchor="middle">{{ ctlNote(x) }}</text>
        </template>

        <!-- 传感器 -->
        <template v-else-if="x.dev.type === 'sensor'">
          <circle class="tw-bub" :cx="o === 'h' ? -44 : -x.n.w / 2 + 24" cy="0" r="15" />
          <text class="tw-bub-t" :x="o === 'h' ? -44 : -x.n.w / 2 + 24" y="3">{{ (x.dev.tag || 'TE').split('-')[0] }}</text>
          <text class="tw-lbl" :x="o === 'h' ? -24 : -x.n.w / 2 + 46" y="-6">{{ x.dev.name }}</text>
          <text class="tw-val-s" :x="o === 'h' ? -24 : -x.n.w / 2 + 46" y="9">
            <tspan v-for="(v, i) in x.d?.values || []" :key="v.key">{{ i ? ' · ' : '' }}{{ fmtVal(v) }} {{ v.unit }}</tspan>
            <tspan v-if="!(x.d?.values || []).some((v) => v.value != null)" class="tw-nopt"> {{ stLabel(x.v.label) }}</tspan>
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
[data-theme="dark"]{--tw-pipe:#56616c;--tw-eq:#8a939b;--tw-sheet:var(--panel)}
:is([data-theme="light"],[data-theme="warm"]){--tw-pipe:#9a9993;--tw-eq:#6e6d68;--tw-sheet:var(--panel)}
.tw2d text{font-family:var(--font-mono)}
.tw2d .tw-pipe{fill:none;stroke:var(--tw-pipe);stroke-width:2}
.tw2d .tw-pipe-off{opacity:.55}
.tw2d .tw-pipe-hdr{stroke-width:4}
.tw2d .tw-pipe-thin{fill:none;stroke:var(--tw-pipe);stroke-width:1}
.tw2d .tw-fillpipe{fill:var(--tw-pipe)}
.tw2d .tw-arrow{fill:var(--tw-pipe)}
.tw2d .tw-flow{fill:none;stroke:var(--q-flow);stroke-width:2;stroke-dasharray:2 14;stroke-linecap:round;animation:tw-flow 1.4s linear infinite}
@keyframes tw-flow{to{stroke-dashoffset:-16}}
.tw2d .tw-eq{fill:var(--tw-sheet);stroke:var(--tw-eq);stroke-width:1.5}
.tw2d .tw-eqc-good{stroke:var(--st-good)}
.tw2d .tw-eqc-warn{stroke:var(--st-warn)}
.tw2d .tw-eqc-crit{stroke:var(--st-crit)}
.tw2d .tw-eqc-off,.tw2d .tw-eqc-unknown{stroke:var(--st-off)}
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
.tw2d .tw-ctl{stroke:var(--tw-eq);stroke-dasharray:4 3}
.tw2d .tw-card{fill:var(--ui-card);stroke:var(--ui-border);stroke-width:1}
.tw2d .tw-card.tw-eqc-crit{stroke:var(--st-crit)}
.tw2d .tw-card.tw-eqc-good{stroke:var(--st-good)}
.tw2d .tw-bad{fill:var(--st-crit)}
.tw2d .tw-ctl-t{font-family:var(--font-sans);font-size:12px;fill:var(--ink-1)}
.tw2d .tw-k{fill:none;stroke:var(--axisline);stroke-width:1}
.tw2d .tw-k-sim{stroke:var(--unload);stroke-dasharray:3 2}
.tw2d .tw-k-t{font-family:var(--font-sans);font-size:12px;fill:var(--ink-2);text-anchor:middle}
.tw2d .tw-row-bg{fill:none;stroke:var(--ui-border);stroke-dasharray:4 3}
.tw2d .tw-drop path{fill:none;stroke:var(--ink-2);stroke-width:1}
.tw2d .tw-drop-t{font-family:var(--font-sans);font-size:12px;fill:var(--ink-1)}
.tw2d .tw-drop-warn path{stroke:var(--st-warn)}
.tw2d text.tw-drop-warn,.tw2d .tw-drop-t.tw-drop-warn,.tw2d .tw-drop-t tspan{fill:var(--ink-1);font-weight:600}
/* 状态色（只用于状态：绿 / 黄 / 红 / 灰） */
.tw-c-good{fill:var(--st-good);stroke:var(--st-good)}
.tw-c-warn{fill:var(--st-warn);stroke:var(--st-warn)}
.tw-c-crit{fill:var(--st-crit);stroke:var(--st-crit)}
.tw-c-off,.tw-c-unknown,.tw-c-none{fill:var(--st-off);stroke:var(--st-off)}
.tw-c-neutral{fill:var(--ink-2);stroke:var(--ink-2)}
.tw2d text.tw-st{stroke:none}
.tw-ic .tw-stroke{fill:none}
.tw-ic.tw-c-off .tw-stroke,.tw-ic.tw-c-unknown .tw-stroke{stroke:var(--st-off)}
.tw-ic-t{font-family:var(--font-sans);font-size:7px;font-weight:700;stroke:none}
/* 储气罐压力条：压力蓝；加载–卸载带浅蓝；带外才用状态色 */
.tw2d .tw-bar-track{fill:var(--track)}
.tw2d .tw-bar-band{fill:var(--q-pressure-band)}
.tw2d .tw-bar-zone-low{fill:var(--st-crit);opacity:.22}
.tw2d .tw-bar-zone-high{fill:var(--st-warn);opacity:.22}
.tw2d .tw-fill-q{fill:var(--q-pressure)}.tw2d .tw-fill-warn{fill:var(--st-warn)}.tw2d .tw-fill-crit{fill:var(--st-crit)}
.tw2d .tw-set{stroke:var(--q-pressure);stroke-width:1.2;stroke-dasharray:4 3}
.tw2d .tw-set-t{font-family:var(--font-sans);font-size:12px;fill:var(--ink-2)}
.tw2d .tw-src-t{font-family:var(--font-sans);font-size:12px;fill:var(--muted)}
.tw2d .tw-lim-low{stroke:var(--st-crit);stroke-width:1.5}
.tw2d .tw-lim-high{stroke:var(--st-warn);stroke-width:1.5}
.tw2d .tw-lim-t{font-family:var(--font-sans);font-size:12px;fill:var(--muted)}
.tw2d .tw-ptr{fill:var(--ink-1)}
/* 交互：选中 = 白 / 墨色描边，不占蓝 */
.tw2d .tw-node{cursor:pointer;outline:none}
.tw2d .tw-hit{fill:transparent;stroke:none}
.tw2d .tw-node:hover .tw-hit{fill:var(--track);opacity:.5}
.tw2d .tw-glow{fill:none;stroke-width:3;stroke-opacity:.25;pointer-events:none}
.tw2d .tw-node:focus-visible .tw-hit,.tw2d .tw-sel .tw-hit{stroke:var(--sel);stroke-width:1.5;fill:none}
.tw2d .tw-halo rect{fill:none;stroke-width:1.5}
.tw2d .tw-halo>rect{animation:tw-pulse 1.6s ease-in-out infinite}
.tw2d .tw-halo-t{font-family:var(--font-sans);font-size:12px;font-weight:600;fill:var(--ink-1)}
.tw2d .tw-sev-critical>rect{stroke:var(--st-crit)}.tw2d .tw-sev-critical .tw-halo-ic{fill:var(--st-crit)}
.tw2d .tw-sev-warning>rect{stroke:var(--st-warn)}.tw2d .tw-sev-warning .tw-halo-ic{fill:var(--st-warn)}
.tw2d .tw-sev-info>rect{stroke:var(--st-info);stroke-dasharray:5 3}.tw2d .tw-sev-info .tw-halo-ring{fill:none;stroke:var(--st-info);stroke-width:2}
@keyframes tw-pulse{50%{opacity:.4}}

@media (prefers-reduced-motion:reduce){.tw2d .tw-flow,.tw2d .tw-halo>rect{animation:none}}
</style>
