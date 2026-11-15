<script setup>
// 总览页「工艺流程 · 实时」卡片：2D 工艺图（机组的加载率 / 加卸载次数等在点选侧边栏里）
import { ref, computed, onBeforeUnmount } from 'vue'
import { useTwin } from '../../twin/useTwin.js'
import { stationId } from '../../store.js'
import TwinProcess2D from './TwinProcess2D.vue'
import TwinSidebar from './TwinSidebar.vue'
import TwinLegend from './TwinLegend.vue'

const { layout, live, error, stale, retry } = useTwin()
const sel = ref(null)
const selDev = computed(() => layout.value?.devices.find((d) => d.id === sel.value))
const pending = computed(() => live.value?.status === 'pending')
const pick = (id) => { sel.value = sel.value === id ? null : id }
// 桌面（≥1024 宽）：工艺图不再缩小到 1:1 以下（12px 字就是屏幕 12px），站点设备多、放不下时卡片内横向滚动；
// 手机 / 平板保持原来的行为（纵向图或等比缩放）
const mq = window.matchMedia('(min-width:1024px)')
const desktop = ref(mq.matches)
const onMq = (e) => { desktop.value = e.matches }
mq.addEventListener('change', onMq)
onBeforeUnmount(() => mq.removeEventListener('change', onMq))
</script>

<template>
  <section class="panel p-proc">
    <div class="ph"><h2>工艺流程</h2><span class="ph-sub">{{ pending ? '等待接入 · 设备显示离线（未接入）' : '实时 · 1 s 刷新 · 点设备看详情' }}</span>
      <router-link class="mode-btn mode-btn-sm" :to="{ name: 'display', query: { station: stationId } }" title="全屏 3D 孪生（大屏 / 展厅）"><svg class="mode-ic" viewBox="0 0 20 20" aria-hidden="true"><path d="M10 2.2 17 6v8L10 17.8 3 14V6z" /><path d="M3 6l7 3.8L17 6M10 9.8v8" /></svg>展示模式</router-link></div>
    <div class="proc-body">
      <div v-if="stale" class="twin-banner" role="alert">数据中断 {{ live?.stale_s }} s：读数已置空，设备显示离线，自动重连中<button type="button" @click="retry">立即重试</button></div>
      <div v-if="layout?.layout_warning" class="twin-banner">{{ layout.layout_warning }}</div>
      <div class="proc-stage">
        <span v-if="layout?.simulated" class="sim-mark proc-sim" title="本站数据来自模拟器（经真实采集链路上报），不是现场实测"><i></i>模拟数据</span>
        <TwinProcess2D v-if="layout" :layout="layout" :live="live" :selected="sel" :min-scale="desktop ? 1 : 0" :max-h="desktop ? 540 : 0" @select="pick" />
        <div v-else-if="error" class="awaiting proc-err" role="alert">工艺图加载失败（{{ error }}），自动重试中<button type="button" @click="retry">立即重试</button></div>
        <div v-else class="awaiting"><i aria-hidden="true"></i>加载中</div>
      </div>
      <TwinLegend class="proc-legend" compact :water="!!layout?.view2d" />
      <TwinSidebar v-if="selDev" class="proc-side" :dev="selDev" :d="live?.devices?.[sel]" :station-id="stationId" @close="sel = null" />
    </div>
  </section>
</template>

<style>
.p-proc{flex-shrink:0}
.ov-grid>.p-proc{grid-column:1/-1}

.proc-body{position:relative;display:flex;flex-direction:column;gap:8px}
.proc-stage{position:relative}
.proc-sim{top:0;right:0}
.proc-err{flex-wrap:wrap}
.proc-err button{padding:3px 10px;border:1px solid var(--axisline);border-radius:4px;font-size:12px;min-height:32px}
.proc-legend{padding-top:6px;border-top:1px solid var(--line)}
.proc-side{position:absolute;top:0;right:0;max-height:min(600px,calc(100vh - 140px))}
@media (max-width:600px){.proc-stage .proc-sim{position:static;margin-bottom:6px}}
</style>
