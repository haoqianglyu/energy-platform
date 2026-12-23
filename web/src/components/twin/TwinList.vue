<script setup>
// 手机清单（规划 T4、图 02）：一行一台，全名、状态、一个数；左边一根管从上往下就是气走的路，没出气的支管是灰的。点一行出详情。
// 排什么、管子什么样在 twin/list.js；状态和读数的写法和 2D 图元同一套（nodes/common.js）。
import { computed, nextTick, ref } from 'vue'
import StateIcon from './StateIcon.vue'
import { twinList } from '../../twin/list.js'
import { dropNote, SEV_NAME, mapView } from '../../twin/state.js'
import { nameOf, cardState, lostNote, estMark, unitOf, mapVal } from './nodes/common.js'

const props = defineProps({ layout: Object, live: Object, selected: String })
const emit = defineEmits(['select'])
const L = computed(() => twinList(props.layout, props.live))
const drop = computed(() => { const t = props.live?.summary?.treatment_drop, n = dropNote(props.layout, t, props.live); return n && { ...n, to: t.to } })
const titles = computed(() => {
  const cs = props.layout.devices.filter((d) => d.type === 'compressor'), D = props.live?.devices || {}, none = cs.filter((d) => ['OFFLINE', 'UNKNOWN', undefined].includes(D[d.id]?.state)), lost = none.length, pend = none.filter((d) => mapView(d, D[d.id]).st === 'nopoint').length
  const cut = [lost > pend && `${lost - pend} 台断数`, pend && `${pend} 台未接`].filter(Boolean).join(' · ')
  return { src: `空压机${lost < cs.length ? ` · 运行 ${cs.filter((d) => D[d.id]?.running).length} / ${cs.length} 台` : ''}${lost && lost < cs.length ? ` · ${cut}` : ''}`, post: '后处理', out: '供气' }
})
/** 一行写什么：{ name, st: 状态图标, sev, state: 状态字, val, unit, est, right: 右边不是读数时写的字, big } */
function cell(x) {
  const s = cardState(x), name = nameOf(x.dev), lost = s.lost || (s.sev && x.v.st === 'offline'), ls = lost ? lostNote(x) : null, has = x.pv?.value != null && !s.only
  const calm = !s.sev && x.d?.state === 'NORMAL'   // 压力正常：只写数
  const words = calm ? '' : [s.sev ? `${s.text}${s.note ? ` · ${s.note}` : ''}` : s.lost ? `断数${ls.dur ? ` ${ls.dur}` : ''}` : s.text + (s.pct ? ` ${s.pct}` : ''), !s.sev && !s.lost && !s.only && s.note].filter(Boolean).join(' · ')
  return { name, st: s.icon, sev: s.sev, info: s.info, state: words, val: has ? mapVal(x.pv, typeof x.pv.value === 'number' && Math.abs(x.pv.value) >= 1000 ? 0 : undefined) : '', unit: has ? unitOf(x.pv) : '', est: has && estMark(x.pv), right: lost ? ls.last : s.only ? s.note : x.v.st === 'nopoint' && !has ? '未接数据' : '', lost, big: x.dev.type === 'header', two: !!words && (!!s.sev || (!lost && ['warn', 'alarm'].includes(x.v.st))) }
}
/** 并成一行的：两台写全名，多了写「前置过滤器等 4 台」 */
const idleName = (ds) => (ds.length > 2 ? `${nameOf(ds[0])}等 ${ds.length} 台` : ds.map((d) => nameOf(d)).join('、'))
// 不在气路上的（网关、模块、环境传感器）：多了先收成一行，点开再看；里面有告警的、选中的先展开
const root = ref(null), open = ref(false), few = 2
const spread = ref({})   // 点开了的合并行：{ 第一台的 id: true }
const focus = (id) => nextTick(() => [...(root.value?.querySelectorAll('button[data-id]') || [])].find((e) => e.dataset.id === id)?.focus())
const showMore = () => { const id = L.value.extra[0].dev.id; open.value = true; focus(id) }   // 按钮点完就没了：焦点移到展开的第一台
const onIdle = (ds) => { if (ds.length === 1) emit('select', ds[0].id); else { spread.value = { ...spread.value, [ds[0].id]: true }; focus(ds[0].id) } }
const showExtra = computed(() => open.value || L.value.extra.length <= few || L.value.extra.some((x) => cardState(x).sev || x.dev.id === props.selected))
const label = (x) => { const c = cell(x); return `${props.live?.stale ? '最后读数，' : ''}${c.name}${c.state ? `：${c.state}` : ''}${c.val ? `，${c.val} ${c.unit}` : c.right ? `，${c.right}` : ''}${x.alarm ? `，${SEV_NAME[x.alarm.severity] || ''}告警：${x.alarm.title}` : ''}` }
const cls = (x) => { const c = cell(x); return { sel: props.selected === x.dev.id, idle: x.v.st === 'nopoint' && x.pv?.value == null, lost: c.lost, big: c.big, 'al-critical': c.sev === 'critical', 'al-warning': c.sev === 'warning' } }
const tone = (x) => (x.alarm?.severity === 'critical' ? 'alarm' : x.alarm?.severity === 'warning' ? 'warn' : x.v.st || 'none')
</script>

<template>
  <div ref="root" class="twg tw-canvas" :class="{ 'twg-held': live?.stale }" role="group" :aria-label="`${layout.station_name || ''} 工艺流程`" data-testid="twin-list">
    <div v-for="(r, i) in L.rows" :key="i" class="twg-r" :class="`twg-${r.kind}`">
      <span class="twg-p tsc-air" aria-hidden="true"><i v-if="r.up" class="u" :data-s="r.up" /><i v-if="r.down" class="d" :data-s="r.down" /><i v-if="r.stub" class="s" :data-s="r.stub" />
        <svg v-if="r.down === 'on' && r.kind !== 'title'" class="a" viewBox="0 0 10 8"><path d="M1.5,2L5,5.5L8.5,2" /></svg></span>
      <h3 v-if="r.kind === 'title'">{{ titles[r.zone] }}</h3>
      <div v-else-if="r.kind === 'idle' && r.devs.length > 1 && spread[r.devs[0].id]" class="twg-w">
        <button v-for="d in r.devs" :key="d.id" type="button" class="twg-c idle" :class="{ sel: selected === d.id }" :data-id="d.id" :aria-label="`${nameOf(d)}，未接数据`" @click="emit('select', d.id)"><span class="n">{{ nameOf(d) }}</span><span class="rt">未接数据</span></button></div>
      <button v-else-if="r.kind === 'idle'" type="button" class="twg-c idle" :class="{ sel: selected === r.devs[0].id }" :data-id="r.devs.length === 1 ? r.devs[0].id : null" :aria-expanded="r.devs.length > 1 ? 'false' : null" :aria-label="`${r.devs.map((d) => nameOf(d)).join('、')}，未接数据`" @click="onIdle(r.devs)"><span class="n">{{ idleName(r.devs) }}</span><span class="rt">未接数据</span></button>
      <div v-else class="twg-w" :class="{ box: r.kind === 'group' }">
        <p v-if="r.kind === 'group'" class="twg-g"><span>{{ r.label }}</span><span v-if="r.bypass">旁通：{{ r.bypass }}</span></p>
        <button v-for="x in r.kind === 'group' ? r.xs : [r.x]" :key="x.dev.id" type="button" class="twg-c" :class="cls(x)" :data-id="x.dev.id" :aria-label="label(x)" :aria-pressed="selected === x.dev.id" @click="emit('select', x.dev.id)">
          <template v-for="c in [cell(x)]" :key="'c'">
            <i class="bar" :class="`st-${tone(x)}`" />
            <span v-if="drop?.to === x.dev.id && !c.sev" class="nt"><span class="n">{{ c.name }}</span><span class="dp" :class="drop.warnText && 'warn'">{{ [drop.text, drop.warnText].filter(Boolean).join('，') }}</span></span>
            <span v-else-if="c.two" class="nt"><span class="n">{{ c.name }}</span><span class="t" :class="c.sev ? `sev-${c.sev}` : `sev-${x.v.st === 'warn' ? 'warning' : 'critical'}`"><svg viewBox="-6 -6 12 12" aria-hidden="true"><StateIcon :st="c.st" :sev="c.sev" /></svg><span>{{ c.state }}</span></span></span>
            <span v-else class="n" :class="{ fix: c.name.length <= 9 }">{{ c.name }}</span>
            <span v-if="c.state && !c.two" class="t" :class="c.sev ? `sev-${c.sev}` : `st-${x.v.st}`"><svg viewBox="-6 -6 12 12" aria-hidden="true"><StateIcon :st="c.st" :sev="c.sev" /></svg><span>{{ c.state }}</span></span>
            <svg v-if="c.info" class="i" viewBox="-6 -6 12 12" aria-hidden="true"><StateIcon sev="info" /></svg>
            <span v-if="c.val" class="v"><em v-if="c.est">≈</em>{{ c.val }}<small>{{ c.unit }}</small></span><span v-else-if="c.right" class="rt">{{ c.right }}</span>
          </template>
        </button>
      </div>
    </div>
    <template v-if="L.extra.length">
      <div class="twg-r twg-title"><span class="twg-p" aria-hidden="true" /><h3>其他设备</h3></div>
      <div v-if="!showExtra" class="twg-r"><span class="twg-p" aria-hidden="true" /><button type="button" class="twg-c more" data-testid="twg-more" aria-expanded="false" @click="showMore"><span class="n">{{ L.extra.length }} 台不在气路上</span><span class="rt">展开</span></button></div>
      <div v-for="x in showExtra ? L.extra : []" :key="x.dev.id" class="twg-r"><span class="twg-p" aria-hidden="true" />
        <div class="twg-w"><button type="button" class="twg-c" :class="cls(x)" :data-id="x.dev.id" :aria-label="label(x)" :aria-pressed="selected === x.dev.id" @click="emit('select', x.dev.id)">
          <template v-for="c in [cell(x)]" :key="'c'"><i class="bar" :class="`st-${tone(x)}`" /><span v-if="c.two" class="nt"><span class="n">{{ c.name }}</span><span class="t" :class="c.sev ? `sev-${c.sev}` : `sev-${x.v.st === 'warn' ? 'warning' : 'critical'}`"><svg viewBox="-6 -6 12 12" aria-hidden="true"><StateIcon :st="c.st" :sev="c.sev" /></svg><span>{{ c.state }}</span></span></span><span v-else class="n">{{ c.name }}</span>
            <span v-if="c.state && !c.two" class="t" :class="c.sev ? `sev-${c.sev}` : `st-${x.v.st}`"><svg viewBox="-6 -6 12 12" aria-hidden="true"><StateIcon :st="c.st" :sev="c.sev" /></svg><span>{{ c.state }}</span></span>
            <span v-if="c.val" class="v"><em v-if="c.est">≈</em>{{ c.val }}<small>{{ c.unit }}</small></span><span v-else-if="c.right" class="rt">{{ c.right }}</span></template>
        </button></div></div>
    </template>
  </div>
</template>

<style>
.twg{padding:6px 8px 8px 4px;font-family:var(--font-sans);color:var(--tw-ink)}
.twg-held{opacity:.62;filter:grayscale(1)}
.twg-r{position:relative;display:grid;grid-template-columns:28px minmax(0,1fr);padding-block:3px}
.twg-title{padding-block:0}
.twg-r h3{margin:0;padding:5px 0 1px;font-size:12px;font-weight:400;line-height:18px;color:var(--tw-ink2)}
/* 左边的管：u 上半截、d 下半截、s 接到这一行的短管 */
.twg-p{position:relative}
.twg-p i{position:absolute;box-sizing:border-box;background:var(--m);border:0 solid var(--me)}
.twg-p .u,.twg-p .d{left:11px;width:6px;border-inline-width:1px}
.twg-p .u{top:-3px;height:calc(50% + 3px)}.twg-p .d{top:50%;bottom:-3px}
.twg-title .twg-p .u{top:0;height:50%}.twg-title .twg-p .d{bottom:0}
.twg-p .s{left:14px;right:-1px;top:calc(50% - 3px);height:6px;border-block-width:1px}
.twg-p i[data-s=off]{background:var(--tw-idle);border-color:var(--tw-idle-edge)}
.twg-p i[data-s=unknown]{border:0;background:repeating-linear-gradient(var(--a,180deg),var(--tw-muted) 0 2.5px,transparent 2.5px 6px)}.twg-p .s[data-s=unknown]{--a:90deg}
.twg-p .a{position:absolute;left:9px;bottom:-1px;width:10px;height:8px;fill:none;stroke:#fff;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round;z-index:1}
.twg-w{min-width:0;display:flex;flex-direction:column;gap:5px}
.twg-w.box{border:1px dashed var(--tw-line);border-radius:12px;padding:4px 6px 6px}
.twg-g{display:flex;justify-content:space-between;margin:0;padding:0 4px;font-size:12px;line-height:18px;color:var(--tw-ink2)}
.twg-c{position:relative;display:flex;align-items:center;gap:7px;width:100%;min-height:42px;padding:5px 11px 5px 14px;border:1px solid var(--tw-line);border-radius:10px;background:var(--tw-tile);text-align:left;font-size:13px;color:inherit}
button.twg-c{cursor:pointer}
.twg-c:focus-visible,.twg-c.sel{outline:2px solid var(--tw-sel);outline-offset:1px}
.twg-c.idle{border-style:dashed;background:var(--tw-tile-dim);min-height:40px}
.twg-c.lost{background:repeating-linear-gradient(-45deg,color-mix(in srgb,var(--tw-line) 34%,transparent) 0 3.5px,transparent 3.5px 8px),var(--tw-tile-dim)}
.twg-c.al-critical{border:2px solid var(--st-crit)}.twg-c.al-warning{border:2px solid var(--st-warn)}
.twg-c.big{min-height:52px;border-color:var(--tw-air-edge)}
.twg-c .bar{position:absolute;left:5px;top:9px;bottom:9px;width:3px;border-radius:2px;background:var(--s,var(--tw-line))}
.twg-c .bar.st-meas,.twg-c .bar.st-none{background:var(--tw-line)}
.twg-c .n{flex:0 2 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:15px;font-weight:600}
.twg-c .n.fix{flex-shrink:0}
.twg-c.idle .n{font-weight:500;flex-shrink:1}
.twg-c .nt{display:flex;flex-direction:column;min-width:0;line-height:19px}.twg-c .nt .t{line-height:16px}.twg-c.more .n{font-size:13px;font-weight:500}.twg-c .dp{font-size:12px;line-height:16px;color:var(--tw-ink2)}.twg-c .dp.warn{color:var(--ui-warning-ink);font-weight:600}
.twg-c .t{flex:0 1 auto;display:inline-flex;align-items:center;gap:3px;min-width:0;font-size:12px;color:var(--tw-ink2)}
.twg-c.lost .t{flex-shrink:0}
.twg-c .t>span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.twg-c .t svg,.twg-c .i{flex:none;width:12px;height:12px}
.twg-c .t.sev-critical{color:var(--tw-crit-ink);font-weight:600}.twg-c .t:is(.sev-warning,.st-unload){color:var(--ui-warning-ink)}.twg-c .t.sev-warning{font-weight:600}
.twg-c .v{margin-left:auto;flex:none;font-size:18px;font-weight:600;font-variant-numeric:tabular-nums;white-space:nowrap}
.twg-c.big .v{font-size:24px}
.twg-c .v em{font-style:normal;font-weight:400;color:var(--tw-muted)}.twg-c .v small{margin-left:3px;font-size:12px;font-weight:400;color:var(--tw-muted)}
.twg-c .rt{margin-left:auto;flex:none;font-size:12px;color:var(--tw-ink2);font-variant-numeric:tabular-nums}
</style>
