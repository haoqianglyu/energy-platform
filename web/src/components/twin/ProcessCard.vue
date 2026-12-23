<script setup>
// 总览页「工艺流程 · 实时」卡片（shadcn 外观）：2D 工艺图 / 3D 孪生切换（机组的加载率 / 加卸载次数等在点选侧边栏里）
// 3D：桌面（≥ 1024 宽）高档；手机 / 平板默认 2D，多一个「3D」按钮，点开是低档（组态孪生图-3D方案 §2.7，强哥定 P2 = A）。
// 设备不够（没有 WebGL2、内存 < 4 GB、核数 < 6）不出按钮；three.js 单独分包，切到 3D 才加载；3D 出错或太卡（连续 4 s 平均 > 45 ms / 帧）自动退回 2D 并提示
import { ref, computed, watch, onBeforeUnmount, defineAsyncComponent } from 'vue'
import { Layers, Box, ArrowUpRight } from '@lucide/vue'
import { useTwin, webglAvailable } from '../../twin/useTwin.js'
import { stationId } from '../../store.js'
import { theme } from '../../theme.js'
import { qualityOf, envNow } from '../../twin/quality.js'
import TwinProcess2D from './TwinProcess2D.vue'
import TwinSidebar from './TwinSidebar.vue'
import TwinLegend from './TwinLegend.vue'
import OutageBar from './OutageBar.vue'
import Fresh from '../kd/Fresh.vue'
import { adminUrl } from '../../admin/links.js'
import { autoLook, waterLegend } from '../../twin/state.js'

// 3D 分包加载失败（手机网络抖动、发版后旧页面引用的分包已删）：组件没加载出来就发不出 error，要在这里接住，退回 2D 并提示
const Twin3D = defineAsyncComponent({
  loader: () => import('./Twin3D.vue'),
  onError(e, retry, fail) { console.warn('[twin3d] 3D 分包加载失败', e?.message || e); loadFailed.value = true; view.value = '2d'; fail() },
})
const { layout, live, held, outage, error, dataAt, retry } = useTwin()
const sel = ref(null)
const selDev = computed(() => layout.value?.devices.find((d) => d.id === sel.value))
const bleed = computed(() => desktop.value && !use3D.value && !!layout.value && (!layout.value.view2d?.nodes || !autoLook(layout.value)))
const asList = ref(false)
const pending = computed(() => live.value?.status === 'pending')
const pick = (id) => { sel.value = sel.value === id ? null : id }
// 能编辑这个站孪生图的人（后端 can_edit）：跳到管理平台「项目详情 → 孪生图」页签（新标签页；计划 §3.2，PR-9a）。
// 手机（≤ 600）不出：编辑页在手机上本来就提示「请用电脑打开」，省下的位置让「2D / 3D」和「展示模式」排在一行
const editUrl = computed(() => (layout.value?.can_edit ? adminUrl(`/projects/${layout.value.station_id}?tab=twin`) : null))
// 侧栏是视口内 fixed 的右侧抽屉（手机 ≤600 是底部 Sheet，见 TwinSidebar 样式）：页面滚到哪都完整可见；
// 滚动时跟随视口不关闭（边看曲线边对照工艺图是常见操作），换设备只换内容不跳位。
// 非模态：不锁滚动；Esc / 点卡片外关闭（点工艺图里的其他设备 = 切换，不算外部）。
const cardEl = ref(null)
const onDocDown = (e) => { if (!e.target.closest?.('.tws') && !cardEl.value?.contains(e.target)) sel.value = null }
const onDocKey = (e) => { if (e.key === 'Escape') sel.value = null }
watch(sel, (v, o) => {
  if (v && !o) { document.addEventListener('pointerdown', onDocDown, true); document.addEventListener('keydown', onDocKey) }
  if (!v && o) { document.removeEventListener('pointerdown', onDocDown, true); document.removeEventListener('keydown', onDocKey) }
})
onBeforeUnmount(() => { document.removeEventListener('pointerdown', onDocDown, true); document.removeEventListener('keydown', onDocKey) })
// 桌面（≥1024 宽）：工艺图不再缩小到 1:1 以下（12px 字就是屏幕 12px），站点设备多、放不下时卡片内横向滚动；
// 手机 / 平板保持原来的行为（纵向图或等比缩放）
const mq = window.matchMedia('(min-width:1024px)')
const desktop = ref(mq.matches)
const onMq = (e) => { desktop.value = e.matches }
mq.addEventListener('change', onMq)
onBeforeUnmount(() => mq.removeEventListener('change', onMq))

const gl = webglAvailable()
const env = gl ? envNow() : null
const quality = computed(() => (env ? qualityOf({ ...env, phone: env.phone || !desktop.value }) : null))
const view = ref('2d')
const glFailed = ref(false), slowMs = ref(0), loadFailed = ref(false)
const can3D = computed(() => !!quality.value && !glFailed.value && !slowMs.value && !loadFailed.value)
const use3D = computed(() => view.value === '3d' && can3D.value)
function on3DError() { glFailed.value = true; view.value = '2d' }
function on3DSlow(ms) { slowMs.value = ms; view.value = '2d' }
const seg = (on) => ['inline-flex h-full items-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium transition-colors [&_svg]:size-3.5',
  'max-[600px]:px-3.5',
  on ? 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]' : 'hover:text-foreground']
</script>

<template>
  <section ref="cardEl" class="rounded-xl border bg-card text-card-foreground shadow-xs">
    <div class="flex flex-wrap items-start gap-x-4 gap-y-2 px-5 pt-4 max-[600px]:px-4">
      <div class="min-w-0">
        <h2 class="flex flex-wrap items-center gap-2 text-[15px] font-semibold leading-snug">工艺流程
          <span v-if="layout?.simulated" class="inline-flex h-[22px] items-center rounded-md border border-dashed border-warning/70 px-2 text-xs font-normal text-warning-ink" title="本站数据来自模拟器（经真实采集链路上报），不是现场实测">模拟数据</span></h2>
        <p class="mt-0.5 text-[13px] text-muted-foreground">{{ pending ? '等待接入 · 设备显示离线（未接入）' : `${outage ? '' : '实时 · 2 s 刷新 · '}点设备看详情` }}<template v-if="live && !pending"> · <Fresh :at="dataAt" missing empty="超过 1 小时没更新" /></template></p>
      </div>
      <div class="ml-auto flex flex-wrap items-center gap-2 whitespace-nowrap">
        <div v-if="can3D" class="inline-flex h-8 items-center rounded-lg bg-muted p-0.75 text-muted-foreground max-[600px]:h-10" role="group" aria-label="视图" data-testid="twin-view-switch">
          <button type="button" :class="seg(view === '2d')" :aria-pressed="view === '2d'" @click="view = '2d'"><Layers />{{ desktop ? '流程图' : '2D' }}</button>
          <button type="button" :class="seg(view === '3d')" :aria-pressed="view === '3d'" @click="view = '3d'"><Box />{{ desktop ? '3D 孪生' : '3D' }}</button>
        </div>
        <a v-if="editUrl" :href="editUrl" target="_blank" rel="noopener" title="在管理平台编辑本站孪生图" data-testid="twin-edit-link"
           class="inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium hover:bg-accent max-[600px]:hidden [&_svg]:size-3.5">编辑孪生图<ArrowUpRight /></a>
        <router-link :to="{ name: 'display', query: { station: stationId } }" title="全屏 3D 孪生（大屏 / 展厅）"
                     class="inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium hover:bg-accent [&_svg]:size-3.5">展示模式<ArrowUpRight /></router-link>
      </div>
    </div>
    <div class="relative flex flex-col gap-2 px-5 pb-4 pt-3 max-[600px]:px-4">
      <OutageBar v-if="outage" :outage="outage" :cleared="use3D" @retry="retry" />
      <div v-if="layout?.layout_warning" class="twin-banner">{{ layout.layout_warning }}</div>
      <p v-if="loadFailed" class="text-xs text-muted-foreground max-[600px]:text-[13px]" role="status" data-testid="twin-load-failed">3D 没加载出来（网络中断或版本已更新），已切换为 2D 工艺图；刷新页面可再试</p>
      <p v-else-if="glFailed" class="text-xs text-muted-foreground max-[600px]:text-[13px]">3D 不可用（WebGL 出错或上下文丢失），已切换为 2D 工艺图</p>
      <p v-else-if="slowMs" class="text-xs text-muted-foreground max-[600px]:text-[13px]" data-testid="twin-slow">这台设备显示 3D 太卡（平均 {{ slowMs }} ms / 帧），已切回 2D 工艺图</p>
      <!-- 自动排布的横图一行要放下整座站：图框贴近卡片边（每侧留 5），冷站图同样；手工摆过的空压站图照旧 -->
      <div class="relative" :class="bleed && 'tw2d-bleed -mx-[15px]'">
        <div v-if="use3D && layout" class="h-[460px] overflow-hidden rounded-lg border max-[1023px]:h-[min(72vh,560px)] max-[1023px]:min-h-[420px]">
          <Twin3D :key="quality.tier" :layout="layout" :live="live" :selected="sel" :theme="theme" :quality="quality" views @select="pick" @error="on3DError" @slow="on3DSlow" />
        </div>
        <TwinProcess2D v-else-if="layout" :layout="layout" :live="held" :selected="sel" :min-scale="desktop ? 1 : 0" :max-h="desktop ? 540 : 0" @select="pick" @list="(v) => (asList = v)" />
        <div v-else-if="error" class="awaiting proc-err" role="alert">工艺图加载失败（{{ error }}），自动重试中<button type="button" @click="retry">立即重试</button></div>
        <div v-else class="awaiting"><i aria-hidden="true"></i>加载中</div>
      </div>
      <!-- 手机清单里状态都写了字，不再出图例 -->
      <TwinLegend v-if="use3D || !asList" class="border-t pt-2" compact :water="waterLegend(layout)" :layout="layout" :live="use3D ? live : held" :is3d="use3D" />
      <TwinSidebar v-if="selDev" class="proc-side" :dev="selDev" :d="live?.devices?.[sel]" :station-id="stationId" @close="sel = null" />
    </div>
  </section>
</template>

<style>
.proc-err{flex-wrap:wrap}
.proc-err button{padding:3px 10px;border:1px solid var(--axisline);border-radius:4px;font-size:12px;min-height:32px}
.proc-side{position:fixed;top:56px;right:0;bottom:0;z-index:60;height:calc(100vh - 56px);height:calc(100dvh - 56px);max-height:none;overscroll-behavior:contain}
</style>
