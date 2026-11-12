<script setup>
// 总览页「工艺流程 · 实时」卡片：2D 工艺图（替换原机组状态卡；机组的加载率 / 加卸载次数等在点选侧边栏里）
import { ref, computed } from 'vue'
import { useTwin } from '../../twin/useTwin.js'
import { stationId } from '../../store.js'
import TwinProcess2D from './TwinProcess2D.vue'
import TwinSidebar from './TwinSidebar.vue'
import TwinLegend from './TwinLegend.vue'

const { layout, live } = useTwin()
const sel = ref(null)
const selDev = computed(() => layout.value?.devices.find((d) => d.id === sel.value))
const pending = computed(() => live.value?.status === 'pending')
const pick = (id) => { sel.value = sel.value === id ? null : id }
</script>

<template>
  <section class="panel p-proc">
    <div class="ph"><h2>工艺流程</h2><span class="ph-sub">{{ pending ? '等待接入 · 设备显示离线（未接入）' : '实时 · 1 s 刷新 · 点设备看详情' }}</span>
      <router-link class="ph-link" :to="{ name: 'display', query: { station: stationId } }">展示模式</router-link></div>
    <div class="proc-body">
      <TwinProcess2D v-if="layout" :layout="layout" :live="live" :selected="sel" @select="pick" />
      <div v-else class="awaiting"><i aria-hidden="true"></i>加载中</div>
      <TwinLegend class="proc-legend" compact />
      <TwinSidebar v-if="selDev" class="proc-side" :dev="selDev" :d="live?.devices?.[sel]" :station-id="stationId" @close="sel = null" />
    </div>
  </section>
</template>

<style>
.p-proc{flex-shrink:0}
.proc-body{position:relative;display:flex;flex-direction:column;gap:8px}
.p-proc .tw2d-h{height:min(300px,32vh);min-height:240px}
.proc-legend{padding-top:6px;border-top:1px solid var(--line)}
.proc-side{position:absolute;top:0;right:0;max-height:min(560px,calc(100vh - 140px))}
@media (max-width:600px){.proc-side{position:fixed;top:auto;max-height:72vh}}
</style>
