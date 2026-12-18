<script setup>
// 能源全景：农机厂夜景 3D + 实时统计（全模拟、只读，不连后端）。两种进法：
//   /pano       看板项目下的「全景」页（菜单只在有 3D 厂区的项目下出，pano/sites.js），套看板页头
//   /pano/show  全屏演示（隐藏看板菜单，像独立产品；给老板演示用）
// 参数：?shot=yard（直接到某机位）?fly=1（连续飞行）?hud=0（只看画面）?fps=1 ?q=low ?rec=1（挂 window.__pano 给截图 / 录屏脚本）
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount, shallowRef } from 'vue'
import { useRoute } from 'vue-router'
import { qualityOf, envNow } from '../twin/quality.js'
import { SHOTS, SHOT_ORDER } from '../pano/shots.js'
import { SHOP_PLAN } from '../pano/layout/shops-demo.js'
import { snapshot, day } from '../pano/stats.js'
import { SITE } from '../pano/layout/yanmar.js'
import { stations, stationId, features, pauseOverview, resumeOverview } from '../store.js'

const route = useRoute()
const show = route.name === 'pano-show'
const root = ref(null)
const cv = ref(null)
const stage = shallowRef(null)
const err = ref('')
const SIM = SHOP_PLAN.demo ? '模拟数据 · 示意布局' : '模拟数据'
const shot = ref(route.query.shot && SHOTS[route.query.shot] ? route.query.shot : 'overview')
const hud = route.query.hud !== '0'
const showFps = route.query.fps === '1'
const env = typeof window !== 'undefined' ? envNow() : {}
const q = qualityOf(env)   // null = 这台手机不给 3D（没有 WebGL2、内存或核数不够），只看统计
const no3d = !q && route.query.q !== 'low'
const tier = route.query.q === 'low' || !q ? 'low' : q.tier
const phone = !!env.phone
// 窄版排版：手机，或者画面不到 1000 宽（竖屏平板、半屏窗口，放不下 380 宽的右栏）。只管排版，画质还是按设备定
const width = ref(typeof window !== 'undefined' ? window.innerWidth : 1920)
const compact = computed(() => phone || width.value < 1000)
// 统计面板：宽版在右侧，开合记在本机；窄版是底部抽屉，每次默认收起（一拉出来就盖住半个画面）；不给 3D 时直接展开
const PANEL_KEY = 'newco.pano.panel', PANEL_W = 380
const saved = () => { try { return localStorage.getItem(PANEL_KEY) !== '0' } catch { return true } }
const side = ref(no3d || saved()), drawer = ref(no3d)
const panel = computed(() => (compact.value ? drawer.value : side.value))
const searchBox = ref(null), statBtn = ref(null)
function setPanel(on) {
  if (compact.value) { drawer.value = on; return }
  side.value = on
  try { localStorage.setItem(PANEL_KEY, on ? '1' : '0') } catch { /* 隐私模式存不了：只管这一次 */ }
}
const toggle = () => setPanel(!panel.value)
/** 点把手。窄版收起后把手就没了，焦点交给顶栏「统计」，键盘用户不用从头找 */
function onGrip() { toggle(); if (compact.value) statBtn.value?.focus({ preventScroll: true }) }
/** 收起时点搜索图标：展开并把光标放到搜索框 */
async function openSearch() { setPanel(true); await nextTick(); searchBox.value?.focus({ preventScroll: true }) }
/** 快捷键 S：开合统计面板。正在打字、按着组合键、在弹窗或菜单里时不管 */
function onKey(e) {
  if (e.code !== 'KeyS' || e.repeat || e.isComposing || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || !hud || none.value) return
  if (e.target?.closest?.('input, textarea, select, [contenteditable], [role=dialog], [role=alertdialog], [role=menu], [role=listbox]')) return
  e.preventDefault(); toggle()
}
// 告诉 3D 右边被盖住多宽：开合时平滑移构图；换版式（窗口拉窄拉宽）时立即到位
const inset = computed(() => (hud && panel.value && !compact.value ? PANEL_W : 0))
const calm = () => !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
watch([inset, compact], ([px, c], [, was]) => stage.value?.setInset(px, { instant: c !== was || calm() }), { flush: 'post' })
watch(compact, () => { drawer.value = no3d })
const tab = ref('全厂')
const view = ref('实景')
const VIEWS = ['实景', '用能', '运行状态', '产线', '数据健康']
const TABS = ['全厂', '所选位置', '合计', '现场']
const station = computed(() => (stations.value?.stations || []).find((x) => x.id === stationId.value))
const ok = computed(() => features.value.pano)
const none = computed(() => stations.value != null && !ok.value)   // 项目列表到了、当前项目没有 3D 厂区
const title = computed(() => station.value?.name || SITE.name)

// 模拟时钟：从 12 月 17 日 18:30:00 起走
const sec = ref(0)
const s = computed(() => snapshot(sec.value))
const clock = computed(() => { const t = 18 * 3600 + 30 * 60 + sec.value, h = Math.floor(t / 3600) % 24, m = Math.floor(t / 60) % 60, ss = t % 60; return `12月17日 ${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}` })
const fmt = (n) => n.toLocaleString('en-US')
const maxShop = computed(() => Math.max(...s.value.shops.map((x) => x.kw)))
const curve = computed(() => {
  const d = day(), W = 340, H = 92, max = 3000, x = (h) => (h / 23) * W, y = (v) => H - (v / max) * H
  const line = (k) => d.map((p, i) => `${i ? 'L' : 'M'}${x(p.h).toFixed(1)},${y(p[k]).toFixed(1)}`).join('')
  return { W, H, load: line('load'), grid: line('grid'), pv: line('pv'), now: x(18.5) }
})
const fps = ref(0)
const height = ref(0)   // 套页头时：画面高 = 视口减去页头和手机底栏
let timer = 0, off = null, dead = false, started = false, gen = 0

function fit() {
  width.value = root.value?.clientWidth || window.innerWidth
  if (show || !root.value) return
  const bar = document.querySelector('.tabbar'), tb = bar && getComputedStyle(bar).display !== 'none' ? bar.offsetHeight : 0
  height.value = Math.max(420, window.innerHeight - root.value.getBoundingClientRect().top - window.scrollY - tb)
}

// 拆掉 3D：离开页面、切到没有厂区的项目、换项目时（画布会被 v-if 换掉，旧舞台必须放掉）
function stop() {
  gen++; started = false
  off?.(); off = null; stage.value?.dispose(); stage.value = null
  if (window.__pano) delete window.__pano
}
async function start() {
  if (started || no3d || dead) return
  started = true
  const my = ++gen
  try {
    const { createStage } = await import('../pano/stage.js')
    if (dead || my !== gen) return   // 加载 3D 代码期间已经离开或换了项目（stop 已经把 started 复位）
    if (!cv.value) { started = false; return }
    const st = createStage(cv.value, { model: route.query.model || null, tier, pixelRatio: tier === 'low' ? Math.min(window.devicePixelRatio, 1.25) : Math.min(window.devicePixelRatio, 1.5) })
    stage.value = st; st.setInset(inset.value, { instant: true })
    if (route.query.model) st.setShot(route.query.view || 'q')
    else if (shot.value !== 'overview') st.setShot(shot.value, { instant: true })
    const el = cv.value, ro = new ResizeObserver(() => st.resize()); ro.observe(el)
    const lost = (e) => { e.preventDefault(); err.value = '3D 画面中断了（显卡被系统回收），刷新页面可以恢复' }
    el.addEventListener('webglcontextlost', lost)
    off = () => { ro.disconnect(); el.removeEventListener('webglcontextlost', lost) }
    let n = 0
    const rec = route.query.rec === '1' || import.meta.env.DEV
    st.onFrame(() => { if (++n === 30 && rec) window.__pano.ready = true; if (n % 20 === 0) fps.value = Math.round(st.fps()) })
    if (rec) window.__pano = { ready: false, setShot: (id, o) => { shot.value = id; st.setShot(id, o) }, view: (p, t, f) => st.view?.(p, t, f), fly: () => new Promise((res) => st.fly(res)), fps: () => st.fps(), info: () => st.info(), manual: (on) => st.manual?.(on), advance: (dt) => st.advance?.(dt) }
    if (route.query.fly === '1') setTimeout(() => st.fly(), 600)
  } catch (e) {
    console.error('[pano]', e); err.value = '这台设备打不开 3D 画面（' + (e?.message || e) + '）'
  }
}

onMounted(() => {
  timer = setInterval(() => { sec.value++; fit() }, 1000)   // 顺带重量高度：页头、提示条是异步出来的
  fit(); window.addEventListener('resize', fit); window.addEventListener('keydown', onKey)
  if (show) pauseOverview()   // 全屏演示没有页头，不用每 5 秒拉总览（同展示模式）
  // 等项目列表到了、确认有 3D 厂区再建；换项目先拆再建（没有厂区的项目只拆）
  watch(() => (ok.value ? station.value?.code : null), (code) => { stop(); if (code) requestAnimationFrame(() => { fit(); start() }) }, { immediate: true })
})
onBeforeUnmount(() => {
  dead = true; clearInterval(timer); window.removeEventListener('resize', fit); window.removeEventListener('keydown', onKey); stop()
  if (show) resumeOverview()
})

// 手机机位条是横滑的：换机位后把当前那个按钮滚到看得见的地方
const shotsBar = ref(null)
watch([shot, shotsBar], () => { const bar = shotsBar.value, on = bar?.querySelector('.on'); if (on) bar.scrollTo({ left: on.offsetLeft - (bar.clientWidth - on.offsetWidth) / 2, behavior: 'smooth' }) }, { flush: 'post' })
function go(id) { shot.value = id; stage.value?.setShot(id) }
</script>

<template>
  <div ref="root" class="pano" :class="{ compact, nohud: !hud, embed: !show, open: panel }" :data-ready="stage ? '1' : null" :style="!show && height ? { height: height + 'px' } : null" data-testid="pano">
    <div v-if="none" class="err" data-testid="pano-none">
      <p>「{{ station?.name || '当前项目' }}」还没有 3D 厂区。<br>有厂区模型的项目才有全景，可以切换到其他项目。</p>
      <router-link v-if="show" to="/" class="present">回到看板</router-link>
    </div>
    <canvas v-else-if="!no3d" :key="station?.code" ref="cv" class="cv" />
    <div v-if="err" class="err">{{ err }}</div>
    <div v-if="no3d && !none" class="err">这台手机不开 3D 画面（省电），下面只看统计</div>

    <template v-if="hud && !none">
      <header class="pn-top">
        <div class="pn-brand"><span class="mark" /><span class="name">{{ show ? title : '能源全景' }}</span><span class="sub">{{ show ? '刻度云 · 能源全景' : SIM }}</span></div>
        <nav class="views"><button v-for="v in VIEWS" :key="v" :class="{ on: view === v }" @click="view = v">{{ v }}</button></nav>
        <div class="right">
          <button class="ghost">摄像头</button>
          <button class="ghost">{{ tier === 'high' ? '高画质' : '省电' }}</button>
          <button ref="statBtn" class="ghost keep" :class="{ lit: panel }" :aria-expanded="panel" title="统计面板（S）" @click="toggle">统计</button>
          <button v-if="stage" class="ghost keep" @click="stage.fly()">飞行</button>
          <router-link :to="show ? '/pano' : '/pano/show'" class="present" data-testid="pano-mode">{{ show ? '退出演示' : '全屏演示' }}</router-link>
        </div>
      </header>

      <section class="hero">
        <div class="big">{{ fmt(s.total) }}<small>kW</small></div>
        <div class="cap">全厂用电功率<span v-if="compact" class="sim">{{ SIM }}</span></div>
        <div class="line">电网购入 {{ fmt(s.grid) }} kW · 储能放电 {{ s.battery }} kW · 光伏 0</div>
        <div class="line dim">今日已用电 {{ (s.todayKwh / 10000).toFixed(1) }} 万度 · 天然气 {{ fmt(s.todayGas) }} 标方</div>
      </section>

      <div class="chips">
        <span class="chip"><i class="dot pn-live" />人和叉车 · 1 秒前</span>
        <span class="chip">用能热力</span>
        <span class="chip warn">告警 {{ s.alarms }}</span>
        <span class="chip">普通日</span>
        <span class="chip">演示：实时</span>
      </div>

      <!-- 面板边上的把手：展开时贴在面板左边（窄版在抽屉上沿），收起后留在画面右边缘。窄版收起后用顶栏「统计」 -->
      <div v-if="panel || !compact" class="edge">
        <button class="grip" :title="panel ? '收起统计（S）' : '展开统计（S）'" :aria-label="panel ? '收起统计' : '展开统计'" :aria-expanded="panel" data-testid="pano-grip" @click="onGrip"><svg viewBox="0 0 10 16" aria-hidden="true"><path d="M2.5 3l5 5-5 5" /></svg></button>
        <button v-if="!panel" class="find" title="搜索" aria-label="搜索" data-testid="pano-find" @click="openSearch"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="7" cy="7" r="4.5" /><path d="M10.5 10.5L14 14" /></svg></button>
      </div>

      <Transition name="side"><aside v-if="panel" class="side">
        <div ref="searchBox" class="search" tabindex="-1">⌕ <span>车间、设备、表号、告警</span></div>
        <div class="pn-tabs"><button v-for="t in TABS" :key="t" :class="{ on: tab === t }" @click="tab = t">{{ t }}</button></div>

        <h3>各车间用能 <em>kW · 实时</em></h3>
        <div v-for="x in s.shops" :key="x.id" class="pn-bar">
          <span class="n">{{ x.name }}</span>
          <span class="track"><span class="fill" :style="{ width: (x.kw / maxShop) * 100 + '%' }" /><span v-if="x.gas" class="gas" :style="{ width: Math.min(100, x.gas / 2.6) + '%' }" /></span>
          <span class="v">{{ fmt(x.kw) }}</span>
        </div>
        <div class="pn-legend"><i class="sw e" />电 <i class="sw g" />气（标方/时）</div>

        <h3>用能分项</h3>
        <div class="mix"><span v-for="p in s.split" :key="p.name" :style="{ width: p.pct + '%', background: p.color }" /></div>
        <div class="mixk"><span v-for="p in s.split" :key="p.name"><i :style="{ background: p.color }" />{{ p.name }} {{ p.pct }}%</span></div>

        <h3>设备运行状态 <em>241 台</em></h3>
        <div class="states">
          <div><b class="run">{{ s.devices.run }}</b>运行</div><div><b class="idle">{{ s.devices.idle }}</b>待机</div>
          <div><b class="stop">{{ s.devices.stop }}</b>停机</div><div><b class="off">{{ s.devices.offline }}</b>离线</div>
        </div>
        <div v-for="d in s.idleDist" :key="d.name" class="row"><span>待机 {{ d.name }}</span><span>{{ d.n }} 台</span></div>

        <h3>产线 <em>今日</em></h3>
        <div class="pn-kpis">
          <div><b>{{ s.output.today }}</b>今日下线（台）</div><div><b>{{ s.output.painted }}</b>涂装过件</div><div><b>{{ s.output.yard }}</b>成品场在场</div>
        </div>
        <div v-for="k in s.output.byKind" :key="k.name" class="row"><span>{{ k.name }}</span><span>{{ k.n }} 台</span></div>

        <h3>24 小时负荷 <em>kW</em></h3>
        <svg :viewBox="`0 0 ${curve.W} ${curve.H + 14}`" class="curve">
          <path :d="curve.pv" class="pv" /><path :d="curve.grid" class="grid" /><path :d="curve.load" class="load" />
          <line :x1="curve.now" :x2="curve.now" y1="0" :y2="curve.H" class="now" />
          <text v-for="h in [0, 6, 12, 18, 24]" :key="h" :x="(Math.min(h, 23) / 23) * curve.W" :y="curve.H + 12">{{ h }}</text>
        </svg>
        <div class="pn-legend"><i class="sw e" />全厂负荷 <i class="sw b" />电网购入 <i class="sw y" />光伏</div>

        <h3>光伏和储能</h3>
        <div class="row"><span>今日光伏发电</span><span>{{ fmt(s.pvToday) }} 度</span></div>
        <div class="row"><span>储能电量</span><span>{{ s.storage.soc }}% · {{ s.storage.state }}</span></div>
        <p class="pn-note">本页全部为模拟数据（按农机厂常见工艺设定），不代表工厂实际运行情况。<template v-if="SHOP_PLAN.demo">车间内部是示意布局，不是工厂的实际布置。</template></p>
      </aside></Transition>

      <footer class="bottom">
        <div class="lg"><span><i class="st run" />运行</span><span><i class="st idle" />待机</span><span><i class="st stop" />停机</span><span><i class="st off" />离线</span><span class="sim">{{ SIM }}</span></div>
        <nav ref="shotsBar" class="shots"><button v-for="k in SHOT_ORDER" :key="k" :class="{ on: shot === k }" @click="go(k)">{{ SHOTS[k].name }}</button></nav>
        <div class="upd">电表 2 秒前 · 燃气 4 秒前 · 摄像头 1 秒前<br>{{ clock }}</div>
      </footer>
    </template>
    <div v-if="showFps" class="fps">{{ fps }} fps</div>
  </div>
</template>

<style scoped>
.pano { --panel: 380px; --slide: 320ms cubic-bezier(0.215, 0.61, 0.355, 1); container: pano / inline-size; position: fixed; inset: 0; z-index: 0; background: #0b0e13; color: #e9edf1; font-family: "PingFang SC", "Inter", system-ui, sans-serif; overflow: hidden; -webkit-font-smoothing: antialiased; }
.cv { position: absolute; left: 0; top: 44px; width: 100%; height: calc(100% - 44px); display: block; outline: none; touch-action: none; }
.nohud .cv { top: 0; height: 100%; }
.err { position: absolute; inset: 44px 0 0; display: grid; place-items: center; align-content: center; gap: 14px; color: #9aa3ab; text-align: center; line-height: 1.8; z-index: 1; }
.embed { position: relative; inset: auto; height: calc(100dvh - 64px); min-height: 420px; }
.present { text-decoration: none; }
.pn-top { position: absolute; top: 0; left: 0; right: 0; height: 44px; display: flex; align-items: center; justify-content: space-between; gap: 20px; padding: 0 14px; background: #17191c; border-bottom: 1px solid #23262a; z-index: 3; }
.pn-brand { display: flex; align-items: center; gap: 10px; font-weight: 600; font-size: 15px; min-width: 0; white-space: nowrap; }
.pn-brand .mark { flex: none; }
.pn-brand .name { overflow: hidden; text-overflow: ellipsis; }
.pn-brand .mark { width: 14px; height: 14px; border-radius: 3px; background: linear-gradient(135deg, #e23a3a, #8f1111); }
.pn-brand .sub { font-weight: 400; color: #8b939b; font-size: 13px; margin-left: 4px; }
.views { display: flex; gap: 26px; flex: none; }
.views button, .pn-tabs button { background: none; border: 0; color: #9aa3ab; font: inherit; font-size: 14px; line-height: 20px; padding: 11px 0; white-space: nowrap; cursor: pointer; border-bottom: 2px solid transparent; }
.views button.on, .pn-tabs button.on { color: #fff; border-bottom-color: #fff; }
.right { display: flex; flex: none; gap: 14px; align-items: center; }
.ghost { white-space: nowrap; background: none; border: 0; color: #b8c0c7; font: inherit; font-size: 13px; cursor: pointer; }
.ghost.lit { color: #fff; }
.present { white-space: nowrap; background: #f3f4f5; color: #111; border: 0; border-radius: 14px; padding: 5px 14px; font: inherit; font-size: 13px; font-weight: 600; cursor: pointer; }
.hero { position: absolute; left: 0; top: 44px; padding: 18px 120px 70px 22px; background: radial-gradient(ellipse 100% 100% at 0 0, rgba(8, 10, 14, 0.6) 0, rgba(8, 10, 14, 0.42) 45%, rgba(8, 10, 14, 0) 100%); z-index: 2; text-shadow: 0 2px 18px rgba(0, 0, 0, 0.55); pointer-events: none; }
.big { font-size: 76px; font-weight: 500; letter-spacing: -2px; line-height: 1; font-variant-numeric: tabular-nums; }
.big small { font-size: 30px; font-weight: 500; margin-left: 6px; letter-spacing: 0; }
.cap { font-size: 24px; font-weight: 600; margin: 8px 0 6px; }
.cap .sim { margin-left: 8px; font-size: 12px; font-weight: 400; color: #a6aeb5; }
.line { white-space: nowrap; font-size: 14px; color: #d4dadf; margin-top: 3px; }
.line.dim { color: #a6aeb5; }
.chips { transition: right var(--slide); position: absolute; right: 16px; top: 60px; display: flex; flex-direction: column; align-items: flex-end; gap: 8px; z-index: 2; }
.open:not(.compact) .chips { right: calc(var(--panel) + 16px); }
.chip { white-space: nowrap; background: rgba(28, 30, 33, 0.88); border: 1px solid rgba(255, 255, 255, 0.06); padding: 7px 12px; border-radius: 8px; font-size: 13px; color: #e6e9ec; backdrop-filter: blur(6px); }
.chip.warn { color: #f6c35b; }
.dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 7px; vertical-align: 1px; }
.dot.pn-live { background: #4fd1a5; box-shadow: 0 0 8px #4fd1a5; }
.side { position: absolute; right: 0; top: 44px; bottom: 0; width: var(--panel); background: #17191c; border-left: 1px solid #23262a; padding: 14px 20px 30px; overflow-y: auto; z-index: 3; scrollbar-width: thin; }
.side-enter-active, .side-leave-active { transition: transform var(--slide); }
.side-enter-from, .side-leave-to { transform: translateX(100%); }
.edge { position: absolute; right: 0; top: max(50%, 290px); z-index: 3; display: flex; flex-direction: column; gap: 6px; transition: right var(--slide); }
.open .edge { right: var(--panel); }
.edge button { position: relative; display: grid; place-items: center; width: 34px; height: 44px; padding: 0; border: 1px solid rgba(255, 255, 255, 0.16); border-right: 0; border-radius: 9px 0 0 9px; background: rgba(23, 25, 28, 0.94); color: #e6e9ec; cursor: pointer; }
.edge button:hover { color: #fff; background: #262a2e; }
.edge button:focus-visible, .search:focus { outline: 2px solid #63b3ed; outline-offset: -2px; }
.edge svg { width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.edge .grip svg { width: 10px; transform: rotate(180deg); }
.open .edge .grip { width: 20px; height: 64px; }
.open .edge .grip::before { content: ''; position: absolute; inset: -6px 0 -6px -12px; }   /* 看着细，点起来不费劲 */
.open .edge .grip svg { transform: none; }
.search { background: #222529; border-radius: 8px; padding: 9px 12px; color: #7f878f; font-size: 13px; }
.pn-tabs { display: flex; gap: 22px; border-bottom: 1px solid #26292d; margin: 8px 0 4px; }
h3 { font-size: 15px; font-weight: 600; margin: 18px 0 10px; display: flex; justify-content: space-between; align-items: baseline; }
h3 em { font-style: normal; font-weight: 400; font-size: 12px; color: #858d95; }
.pn-bar { display: grid; grid-template-columns: 84px 1fr 48px; align-items: center; gap: 8px; font-size: 12.5px; margin: 5px 0; }
.pn-bar .n { color: #c3c9ce; }
.pn-bar .v { text-align: right; font-variant-numeric: tabular-nums; }
.track { position: relative; height: 12px; background: #202327; border-radius: 2px; overflow: hidden; }
.fill { position: absolute; left: 0; top: 0; bottom: 4px; background: #c9ced3; border-radius: 2px; transition: width 0.6s; }
.gas { position: absolute; left: 0; bottom: 0; height: 3px; background: #f6ad55; }
.pn-legend { font-size: 11.5px; color: #8b939b; margin-top: 6px; display: flex; gap: 6px; align-items: center; }
.sw { display: inline-block; width: 10px; height: 3px; margin-left: 6px; }
.sw.e { background: #c9ced3; } .sw.g { background: #f6ad55; } .sw.b { background: #63b3ed; } .sw.y { background: #ecc94b; }
.mix span { display: block; }
.mix { display: flex; height: 10px; border-radius: 3px; overflow: hidden; gap: 1px; }
.mixk { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 11.5px; color: #aab2b9; margin-top: 8px; }
.mixk i { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 4px; }
.states, .pn-kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; font-size: 12px; color: #9aa3ab; }
.pn-kpis { grid-template-columns: repeat(3, 1fr); }
.states b, .pn-kpis b { display: block; font-size: 22px; font-weight: 500; color: #fff; font-variant-numeric: tabular-nums; }
.states b.run { color: #4fd1a5; } .states b.idle { color: #f6c35b; } .states b.stop { color: #e8eaec; } .states b.off { color: #6b737a; }
.row { display: flex; justify-content: space-between; font-size: 12.5px; color: #c3c9ce; padding: 5px 0; border-bottom: 1px solid #202327; }
.curve { width: 100%; height: auto; }
.curve path { fill: none; stroke-width: 1.6; }
.curve .load { stroke: #e6e9ec; } .curve .grid { stroke: #63b3ed; stroke-dasharray: 3 2; } .curve .pv { stroke: #ecc94b; }
.curve .now { stroke: #fff; stroke-opacity: 0.4; }
.curve text { fill: #7f878f; font-size: 9px; }
.pn-note { font-size: 11.5px; color: #6f777f; margin-top: 18px; line-height: 1.6; }
.bottom { transition: right var(--slide); position: absolute; left: 0; right: 0; bottom: 0; display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; padding: 0 16px 12px; z-index: 2; pointer-events: none; }
.open:not(.compact) .bottom { right: var(--panel); }
.bottom > * { pointer-events: auto; }
.lg { white-space: nowrap; display: flex; gap: 12px; font-size: 12px; color: #c3c9ce; background: rgba(23, 25, 28, 0.85); padding: 7px 12px; border-radius: 8px; }
.st { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 5px; }
.st.run { background: #4fd1a5; } .st.idle { background: #f6c35b; } .st.stop { background: #e8eaec; } .st.off { border: 1px solid #8b939b; }
.lg .sim { color: #8b939b; }
.shots { position: relative; display: flex; background: rgba(23, 25, 28, 0.9); border-radius: 10px; padding: 3px; }
.shots button { white-space: nowrap; flex: none; background: none; border: 0; color: #b8c0c7; font: inherit; font-size: 13px; padding: 7px 13px; border-radius: 8px; cursor: pointer; }
.shots button.on { background: #f3f4f5; color: #111; }
.upd { white-space: nowrap; font-size: 12px; color: #b8c0c7; text-align: right; background: rgba(23, 25, 28, 0.85); padding: 7px 12px; border-radius: 8px; line-height: 1.5; font-variant-numeric: tabular-nums; }
.fps { position: absolute; left: 8px; bottom: 60px; font: 12px monospace; color: #8f8; background: rgba(0, 0, 0, 0.5); padding: 2px 6px; z-index: 9; }
/* 一行放不下图例 + 机位条 + 更新时间（右栏占掉 380）：图例和更新时间挪到上面一行，机位条单独在下面居中 */
@container pano (max-width: 1499px) {
  .bottom { display: grid; grid-template-columns: auto auto; gap: 8px 12px; }
  .upd { justify-self: end; }
  .shots { grid-column: 1 / -1; grid-row: 2; justify-self: center; }
}
/* 窄版（手机、竖屏平板、半屏窗口）：大数字缩小，右栏变成底部抽屉，视角条横向滚动 */
.compact .big { font-size: 44px; }
.compact .cap { font-size: 16px; }
.compact .line { font-size: 12px; }
.compact .views { display: none; }
.compact .chips { display: none; }
.compact .side { top: auto; height: 55%; width: auto; left: 0; border-left: 0; border-top: 1px solid #23262a; border-radius: 14px 14px 0 0; }
.compact .edge { animation: edge-in 0.16s 0.2s both; top: auto; bottom: 55%; right: 50%; transform: translateX(50%); }
.compact .edge .grip { width: 64px; height: 20px; border: 1px solid rgba(255, 255, 255, 0.16); border-bottom: 0; border-radius: 10px 10px 0 0; }
.compact .edge .grip::before { inset: -24px -14px 0; }
.compact .edge .grip svg { transform: rotate(90deg); }
.compact .side-enter-from, .compact .side-leave-to { transform: translateY(100%); }
.compact .lg, .compact .upd { display: none; }
.compact .bottom { display: flex; justify-content: center; }
.compact .shots { overflow-x: auto; max-width: 100%; }
.compact .pn-brand .sub { display: none; }
.compact .pn-brand { font-size: 13px; }
.compact .right .ghost:not(.keep) { display: none; }
.compact .hero { right: 0; padding: 12px 14px 34px; background: linear-gradient(rgba(8, 10, 14, 0.72), rgba(8, 10, 14, 0.55) 70%, rgba(8, 10, 14, 0)); }
.compact .line.dim { color: #c3c9ce; }
@keyframes edge-in { from { opacity: 0; } }
/* 画面很矮（不到 570 高的窗口）：把手下面紧挨着更新时间，收起时更新时间往左让开 */
@media (max-height: 570px) { .pano:not(.open):not(.compact) .bottom { padding-right: 46px; } }
/* 右下角有「问 AI」按钮时（只有开了的账号），收起后更新时间抬到它上面 */
:global(body.has-ai-fab .pano.embed:not(.open):not(.compact) .upd) { margin-bottom: 66px; }
@container pano (max-width: 1499px) { :global(body.has-ai-fab .pano.embed:not(.open):not(.compact) .upd) { margin-bottom: 20px; } }
@media (prefers-reduced-motion: reduce) { .pano { --slide: 0s; } .compact .edge { animation: none; } }
</style>
