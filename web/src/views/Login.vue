<script setup>
// 登录页 v3（设计稿 design/mocks/login3.html）：顶部算式条「基线功率 − 实际功率 = 节电功率」+ 今日累计节电，
// 左侧 3D 站房（复用 twin/models3d.js）+ 窄面积图，右侧登录表单。
// - 所有数字都是前端本地生成的演示数据（登录前不请求任何需鉴权的接口），界面上标「演示数据」
// - 首屏只有 HTML + CSS + 本页小 JS + 海报（webp，按 DPR 选 1x / 2x，index.html 里提前 preload）；面积图是 canvas 自绘，不用 echarts。
// - 3D：表单可用后空闲时（requestIdleCallback）才动态 import（three 单独分包）；只在桌面宽度（≥900 × >500）、WebGL 可用、
//   且网络不是 saveData / 2g 时加载；8 s 内没出首帧就放弃，保留海报。先显示 public/ 里的静态海报，首帧后淡入；
//   路由离开 dispose，页面隐藏停渲染；加载失败 / WebGL 丢失退回海报 + 按海报锚点放标签。手机不加载 3D 和海报。
// - 登录逻辑沿用 auth.js 的 login()；「记住我」= 这台设备 30 天免登录（不勾 12 小时），并在本机记住用户名（不存密码）；
//   默认跟上次的选择走。错误 / 限流提示文字来自 login()。
import { ref, computed, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { login } from '../auth.js'
import { theme, themePref, setThemePref, THEME_OPTIONS } from '../theme.js'
import POSTER from './login-poster.json'
import BrandLogo from '../components/BrandLogo.vue'
import { PLATFORM as brand } from '../brand.js'   // 登录页不换牌（登录前不知道是谁的客户，规划 3.7 第二期）
import IcpLink from '@/components/icp/IcpLink.vue'

const route = useRoute()
const router = useRouter()

// ---------- 表单（逻辑同旧版） ----------
const REMEMBER_KEY = 'newco.login.username'
const readRemembered = () => { try { return localStorage.getItem(REMEMBER_KEY) || '' } catch { return '' } }
const remembered = readRemembered()
const username = ref(remembered)
const password = ref('')
const KEEP_KEY = 'newco.login.keep'   // 上次勾没勾；以前的「记住我」只记用户名，所以不拿「有没有存用户名」来推断，第一次默认不勾
const remember = ref((() => { try { return localStorage.getItem(KEEP_KEY) === '1' } catch { return false } })())
const showPass = ref(false)
const error = ref('')
const expired = computed(() => route.query.expired === '1') // 会话失效被踢回（main.js 401 处理）
const errField = ref('') // 'user' | 'pass' | 'both' | ''
const busy = ref(false)
const userInput = ref(null)
const passInput = ref(null)

function target() { // 只接受站内路径，防止 ?redirect= 被用来跳到别的站
  const r = typeof route.query.redirect === 'string' ? route.query.redirect : ''
  return r.startsWith('/') && !r.startsWith('//') && !r.startsWith('/login') ? r : '/'
}
function saveRemember(name) {
  try {
    remember.value ? localStorage.setItem(REMEMBER_KEY, name) : localStorage.removeItem(REMEMBER_KEY)
    localStorage.setItem(KEEP_KEY, remember.value ? '1' : '0')
  } catch { /* 隐私模式 */ }
}
async function submit() {
  if (busy.value) return
  error.value = ''
  errField.value = ''
  const u = username.value.trim()
  if (!u || !password.value) {
    errField.value = !u && !password.value ? 'both' : !u ? 'user' : 'pass'
    error.value = !u && !password.value ? '请输入用户名和密码' : !u ? '请输入用户名' : '请输入密码'
    ;(!u ? userInput : passInput).value?.focus()
    return
  }
  busy.value = true
  const err = await login(u, password.value, remember.value)
  busy.value = false
  if (err) {
    error.value = err
    errField.value = err === '用户名或密码错误' ? 'pass' : ''
    password.value = ''
    passInput.value?.focus()
    return
  }
  saveRemember(u)
  router.replace(target())
}
function clearErr(field) {
  if (errField.value === field || errField.value === 'both') errField.value = errField.value === 'both' ? (field === 'user' ? 'pass' : 'user') : ''
  if (!errField.value) error.value = ''
}
const badUser = computed(() => errField.value === 'user' || errField.value === 'both')
const badPass = computed(() => errField.value === 'pass' || errField.value === 'both')
const isDark = computed(() => theme.value === 'dark')

// ---------- 演示数据 + 演示状态机（本地生成，1 s 一步，保留 4 分钟） ----------
// 3 台螺杆机：C3 停机；C1 / C2 每 20–40 s 随机切换一台加载 / 卸载（始终至少一台加载），压力越出加卸载带时提前切换。
// 功率（单机加载 72 kW、卸载 20 kW、冷干机 4.2 kW）、产气（加载 12 m³/min）、总管压力、比功率、算式、面积图、
// 3D 灯带 / 流光 / 刻度条都由这一个状态推出来，保证一致。
const RM = window.matchMedia('(prefers-reduced-motion: reduce)').matches
const N = 240
const KW = { load: 72, unload: 20, off: 0 }, QL = 12, DRYER = 4.2
let seed = 20261111, k = 0
const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647
const sim = { st: { C1: 'load', C2: 'unload', C3: 'off' }, kw: { C1: 72, C2: 20, C3: 0 }, q: 12, p: 0.62, next: 30 }
const states = ref({ ...sim.st })
function toggle(force) {
  const run = ['C1', 'C2'], loaded = run.filter((id) => sim.st[id] === 'load')
  let id
  if (force === 'unload') id = loaded[Math.floor(rnd() * loaded.length)]
  else if (force === 'load') id = run.find((x) => sim.st[x] !== 'load')
  else { id = run[Math.floor(rnd() * 2)]; if (sim.st[id] === 'load' && loaded.length === 1) id = run.find((x) => x !== id) }
  if (!id) return
  sim.st[id] = sim.st[id] === 'load' ? 'unload' : 'load'
  sim.next = 20 + rnd() * 20
}
function gen() {
  k++
  const nL = Object.values(sim.st).filter((x) => x === 'load').length
  if (--sim.next <= 0) toggle()
  else if (sim.p >= 0.648 && nL > 1) toggle('unload')
  else if (sim.p <= 0.602 && nL < 2) toggle('load')
  let kw = DRYER
  for (const id in sim.st) {
    const s = sim.st[id]
    sim.kw[id] += (KW[s] + (s === 'load' ? (rnd() - 0.5) * 2.4 : s === 'unload' ? (rnd() - 0.5) * 0.6 : 0) - sim.kw[id]) * 0.45
    kw += sim.kw[id]
  }
  const q = QL * Object.values(sim.st).filter((x) => x === 'load').length
  sim.q += (q - sim.q) * 0.45
  const demand = 18 + 1.2 * Math.sin(k / 41) + (rnd() - 0.5) * 0.4
  sim.p = Math.min(0.66, Math.max(0.59, sim.p + (sim.q - demand) * 0.00025))
  const base = 172 + 6 * Math.sin(k / 53) + 2 * Math.sin(k / 17) + (rnd() - 0.5) * 1.2
  return [base, kw + (rnd() - 0.5) * 0.8]
}
const B = [], A = []
for (let i = 0; i <= N; i++) { const [b, a] = gen(); B.push(b); A.push(a) }
sim.next = 7 // 进页面后第一次切换来得早一点，之后每 20–40 s
// 干罐上方压力刻度条（HTML）：量程 0.56–0.70，浅色带 = 加载 0.60 – 卸载 0.65
const G_LO = 0.56, G_HI = 0.70, gPct = (v) => `${(Math.min(1, Math.max(0, (v - G_LO) / (G_HI - G_LO))) * 100).toFixed(2)}%`
const base = ref(B[N]), act = ref(A[N]), total = ref(1284.62), press = ref(sim.p), spec = ref(A[N] / sim.q)
const f1 = (v) => v.toFixed(1)
const fTotal = computed(() => total.value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }))
function tick() {
  const [b, a] = gen()
  B.push(b); A.push(a); B.shift(); A.shift()
  base.value = b; act.value = a
  total.value += (b - a) / 3600
  press.value = sim.p
  spec.value = a / Math.max(sim.q, 1)
  states.value = { ...sim.st }
  scene3d?.setDemo({ states: states.value })
  drawTrend()
}

// ---------- 窄面积图：基线 vs 实际（canvas，每秒重画一次） ----------
const trendCv = ref(null)
let trendRO = null
function css(n) { return getComputedStyle(rootEl.value || document.documentElement).getPropertyValue('--' + n).trim() }
function drawTrend() {
  const cv = trendCv.value
  if (!cv || !cv.offsetParent || document.hidden) return // 页面隐藏不画，恢复可见时 onVis 补画
  const W = cv.clientWidth, H = cv.clientHeight, d = Math.min(window.devicePixelRatio || 1, 2)
  if (!W || !H) return
  if (cv.width !== Math.round(W * d) || cv.height !== Math.round(H * d)) { cv.width = Math.round(W * d); cv.height = Math.round(H * d) }
  const g = cv.getContext('2d')
  g.setTransform(d, 0, 0, d, 0, 0); g.clearRect(0, 0, W, H)
  g.font = `12px ${css('font-mono') || 'monospace'}`
  const L = 34, R = W - 6, top = 6, bot = H - 4, lo = 80, hi = 200
  const X = (i) => L + (i * (R - L)) / N, Y = (v) => bot - ((v - lo) / (hi - lo)) * (bot - top)
  g.textBaseline = 'middle'; g.textAlign = 'right'; g.lineWidth = 1
  for (const v of [100, 150, 200]) {
    const y = Math.round(Y(v)) + 0.5
    g.strokeStyle = css('gridline'); g.beginPath(); g.moveTo(L, y); g.lineTo(R, y); g.stroke()
    g.fillStyle = css('muted'); g.fillText(v, L - 6, Math.max(y, top + 5))
  }
  g.beginPath()
  for (let i = 0; i <= N; i++) g.lineTo(X(i), Y(B[i]))
  for (let i = N; i >= 0; i--) g.lineTo(X(i), Y(A[i]))
  g.closePath(); g.fillStyle = css('fill'); g.fill()
  g.setLineDash([4, 4]); g.strokeStyle = css('muted'); g.lineWidth = 1.25
  g.beginPath(); for (let i = 0; i <= N; i++) g.lineTo(X(i), Y(B[i])); g.stroke(); g.setLineDash([])
  g.strokeStyle = css('trace'); g.lineWidth = 1.5; g.lineJoin = 'round'
  g.beginPath(); for (let i = 0; i <= N; i++) g.lineTo(X(i), Y(A[i])); g.stroke()
  g.strokeStyle = css('accent'); g.lineWidth = 2; g.beginPath(); g.moveTo(R, Y(B[N])); g.lineTo(R, Y(A[N])); g.stroke()
  g.fillStyle = css('trace'); g.beginPath(); g.arc(R, Y(A[N]), 3, 0, 7); g.fill()
}

// ---------- 3D 站房 / 静态海报 ----------
const rootEl = ref(null)
const stage = ref(null)
const lblEls = ref([])
const wideMq = window.matchMedia('(min-width:900px) and (min-height:501px)')
const wide = ref(wideMq.matches)
const ready = ref(false)    // 3D 首帧已出
const fallback = ref(false) // WebGL 不可用 / 加载失败：只用海报
// 1x = 1280 宽，2x = 1930 宽；URL 与 index.html 里的 preload 保持一致（改这里要一起改）
const posterBase = computed(() => `${import.meta.env.BASE_URL}login-poster-${isDark.value ? 'dark' : 'light'}`)
const posterSrc = computed(() => `${posterBase.value}.webp`)
const posterSet = computed(() => `${posterBase.value}.webp 1x, ${posterBase.value}@2x.webp 2x`)
const posterImg = ref(null)
let scene3d = null, loading = false, unmounted = false, posterRO = null, idleId = 0, giveUp = 0
const LOAD_TIMEOUT = 8000 // 3D 从开始加载到首帧超过 8 s 就放弃（高延迟丢包线路），保留海报
// 省流量 / 2g 不加载 3D
function slowNet() {
  const c = navigator.connection
  return !!c && (c.saveData || /(^|-)2g$/.test(c.effectiveType || ''))
}
// 表单先可用：3D 等浏览器空闲再开始加载（没有 requestIdleCallback 的浏览器用 setTimeout 兜底）
function bootWhenIdle() {
  if (idleId) return
  const run = () => { idleId = 0; boot() }
  idleId = window.requestIdleCallback ? -requestIdleCallback(run, { timeout: 2000 }) : setTimeout(run, 300)
}
function cancelIdle() {
  if (idleId < 0) cancelIdleCallback(-idleId)
  else if (idleId) clearTimeout(idleId)
  idleId = 0
}

// 探测完立刻释放探测用的上下文（codex 3）
function webglOK() {
  try {
    if (!window.WebGL2RenderingContext) return false
    const gl = document.createElement('canvas').getContext('webgl2')
    gl?.getExtension('WEBGL_lose_context')?.loseContext()
    return !!gl
  } catch { return false }
}
const sceneColors = () => ({ good: css('good'), warn: css('warn'), off: css('off'), accent: css('accent') })
async function boot() {
  if (fallback.value && wide.value) return useFallback() // 降级后从窄屏切回：标签观察器重新绑到新舞台
  if (scene3d || loading || !wide.value) return
  if (route.query.nogl === '1' || slowNet() || !webglOK()) return useFallback()
  loading = true
  let timedOut = false
  clearTimeout(giveUp)
  giveUp = setTimeout(() => { // 下载太慢 / 首帧太慢：放弃 3D，保留海报（已挂上的场景也释放掉）
    if (ready.value || unmounted) return
    timedOut = true
    console.warn('[login] 3D 加载超时，保留静态图')
    disposeScene(); useFallback()
  }, LOAD_TIMEOUT)
  try {
    const { mountLoginScene } = await import('./loginScene.js')
    loading = false
    if (timedOut || unmounted || !wide.value || !stage.value) return
    scene3d = mountLoginScene(stage.value, {
      dark: isDark.value, colors: sceneColors(), demo: { states: states.value }, onAnchors: placeLabels,
      onReady: () => { clearTimeout(giveUp); if (!timedOut) ready.value = true },
      onError: () => { clearTimeout(giveUp); scene3d = null; ready.value = false; useFallback() },
    })
    if (import.meta.env.DEV) window.__loginPoster = () => scene3d?.capture()
  } catch (e) {
    loading = false
    clearTimeout(giveUp)
    if (timedOut) return
    console.warn('[login] 3D 不可用，保留静态图', e)
    useFallback()
  }
}
// 海报模式：按海报里记录的锚点比例放标签（object-fit:contain 换算）
function placePosterLabels() {
  const img = posterImg.value, st = stage.value, p = POSTER[isDark.value ? 'dark' : 'light']
  if (!img || !st || !p?.labels || !img.naturalWidth) return
  const W = st.clientWidth, H = st.clientHeight, iw = img.naturalWidth, ih = img.naturalHeight
  const s = Math.min(W / iw, H / ih), ox = (W - iw * s) / 2, oy = (H - ih * s) / 2
  placeLabels(p.labels.map((f) => [ox + f[0] * iw * s, oy + f[1] * ih * s]))
}
// 标签：从锚点拉一根引线错开摆放（不压管道 / 罐体），超出舞台时收回到安全边内。3D 每帧调用、海报模式按锚点比例调用。
// 偏移按舞台宽度缩放，dy < 0 标签在引线上方，否则在下方。
const LBL_OFS = [[0.05, 0.1], [-0.07, -0.1], [-0.07, 0.11]] // 总管压力（右下）、机组总功率（左上）、比功率（下方）
const leadEls = ref([])
const gaugeEl = ref(null)
function placeLabels(pts) {
  const st = stage.value
  if (!st) return
  if (gaugeEl.value && pts[3]) gaugeEl.value.style.transform = `translate(${pts[3][0].toFixed(1)}px,${pts[3][1].toFixed(1)}px) translate(-50%,-100%)`
  const W = st.clientWidth, H = st.clientHeight, sc = Math.min(W, H * 1.8)
  const sz = lblEls.value.map((el) => (el ? [el.offsetWidth, el.offsetHeight] : [0, 0]))
  pts.forEach(([ax, ay], i) => {
    const el = lblEls.value[i], ln = leadEls.value[i]
    if (!el || !LBL_OFS[i]) return
    const [w, h] = sz[i], up = LBL_OFS[i][1] < 0
    const x = Math.min(W - w / 2 - 8, Math.max(w / 2 + 8, ax + LBL_OFS[i][0] * sc))
    const y = up ? Math.min(H - 8, Math.max(h + 8, ay + LBL_OFS[i][1] * sc)) : Math.min(H - h - 8, Math.max(8, ay + LBL_OFS[i][1] * sc))
    el.style.transform = `translate(${x.toFixed(1)}px,${y.toFixed(1)}px) translate(-50%,${up ? '-100%' : '0'})`
    if (ln) { ln.setAttribute('d', `M${ax.toFixed(1)} ${ay.toFixed(1)}L${x.toFixed(1)} ${y.toFixed(1)}`); ln.nextElementSibling?.setAttribute('transform', `translate(${ax.toFixed(1)} ${ay.toFixed(1)})`) }
  })
}
function useFallback() {
  fallback.value = true
  nextTick(() => {
    placePosterLabels()
    posterRO?.disconnect(); posterRO = null
    if (stage.value) { posterRO = new ResizeObserver(placePosterLabels); posterRO.observe(stage.value) }
  })
}
function disposeScene() { scene3d?.dispose(); scene3d = null; ready.value = false }
const onWide = (e) => {
  wide.value = e.matches
  if (e.matches) nextTick(bootWhenIdle)
  else { cancelIdle(); clearTimeout(giveUp); disposeScene() } // 窄屏不留 WebGL 上下文
  nextTick(() => { trendRO?.disconnect(); trendRO = null; if (trendCv.value) { trendRO = new ResizeObserver(drawTrend); trendRO.observe(trendCv.value) } drawTrend() })
}

watch(isDark, () => nextTick(() => {
  scene3d?.setTheme(isDark.value, sceneColors())
  drawTrend()
  if (fallback.value) setTimeout(placePosterLabels, 60)
}))

let timer = 0
const onVis = () => { if (!document.hidden) drawTrend() }
onMounted(() => {
  ;(remembered ? passInput : userInput).value?.focus()
  if (!RM) timer = setInterval(tick, 1000)
  wideMq.addEventListener('change', onWide)
  document.addEventListener('visibilitychange', onVis)
  if (trendCv.value) { trendRO = new ResizeObserver(drawTrend); trendRO.observe(trendCv.value) }
  drawTrend()
  bootWhenIdle()
})
onBeforeUnmount(() => {
  unmounted = true
  clearInterval(timer)
  cancelIdle(); clearTimeout(giveUp)
  wideMq.removeEventListener('change', onWide)
  document.removeEventListener('visibilitychange', onVis)
  trendRO?.disconnect(); posterRO?.disconnect()
  disposeScene()
  if (import.meta.env.DEV) delete window.__loginPoster
})
</script>

<template>
  <div ref="rootEl" class="lp3">
    <header class="lp3-head">
      <div class="lp3-brand"><BrandLogo :size="28" platform /><span class="lp3-name"><b>{{ brand.name }}</b><small>{{ brand.tagline }}</small></span></div>
      <div class="lp3-hr"><span class="lp3-live"><i></i>演示站点 · 本地模拟</span>
        <div class="lp3-theme ui-scope" role="group" aria-label="主题">
          <button v-for="o in THEME_OPTIONS" :key="o.value" type="button" class="lp3-tb" :aria-pressed="themePref === o.value" :data-testid="`theme-${o.value}`" @click="setThemePref(o.value)"><span :class="['lp3-ic', `lp3-ic-${o.value}`]"></span>{{ o.label }}</button>
        </div>
      </div>
    </header>

    <section class="lp3-eqbar" aria-label="节电算式（演示数据）" title="演示数据：前端本地生成">
      <div class="lp3-eq">
        <div class="lp3-term"><label><span class="sw dash"></span>基线功率<span class="mu">kW</span></label><div class="v"><span class="num">{{ f1(base) }}</span><span class="u">kW</span></div></div>
        <span class="lp3-op" aria-hidden="true">−</span>
        <div class="lp3-term"><label><span class="sw"></span>实际功率<span class="mu">kW</span></label><div class="v"><span class="num">{{ f1(act) }}</span><span class="u">kW</span></div></div>
        <span class="lp3-op" aria-hidden="true">=</span>
        <div class="lp3-term res"><label><span class="sw blk"></span>节电功率<span class="mu">kW</span></label><div class="v"><span class="num">{{ f1(base - act) }}</span><span class="u">kW</span></div></div>
        <div class="lp3-term total"><label>今日累计节电估算<span class="lp3-tag">演示数据</span></label><div class="v"><span class="num">{{ fTotal }}</span><span class="u">kWh</span></div></div>
      </div>
    </section>

    <main class="lp3-main">
      <section v-if="wide" class="lp3-scene" aria-label="空压站模型（演示数据）">
        <div class="lp3-cap"><span class="ttl">空压站 · 演示站点 · 3 台螺杆机</span><span class="lp3-tag">演示数据</span>
          <span class="lp3-legend" aria-label="状态图例"><span><i></i>加载</span><span><i class="u"></i>卸载</span><span><i class="o"></i>停机</span></span></div>
        <div ref="stage" class="lp3-stage" :class="{ ready, fallback }">
          <img ref="posterImg" class="lp3-poster" :src="posterSrc" :srcset="posterSet" alt="" aria-hidden="true" fetchpriority="high" @load="fallback && placePosterLabels()" />
          <svg class="lp3-leads" aria-hidden="true"><g v-for="i in 3" :key="i"><path :ref="(el) => (leadEls[i - 1] = el)" /><circle r="2.5" /></g></svg>
          <div ref="gaugeEl" class="lp3-gauge" aria-hidden="true">
            <b>储气罐压力</b><div><span class="num">{{ press.toFixed(3) }}</span><small>MPa</small></div>
            <div class="trk"><i class="band" :style="{ bottom: gPct(0.60), height: `calc(${gPct(0.65)} - ${gPct(0.60)})` }"></i><i class="fill" :style="{ height: gPct(press) }"></i>
              <span class="tk" :style="{ bottom: gPct(0.65) }">卸 0.65</span><span class="tk" :style="{ bottom: gPct(0.60) }">加 0.60</span></div>
          </div>
          <div :ref="(el) => (lblEls[0] = el)" class="lp3-lbl"><b>总管压力</b><span class="num">{{ press.toFixed(3) }}</span><small>MPa</small></div>
          <div :ref="(el) => (lblEls[1] = el)" class="lp3-lbl"><b>机组总功率</b><span class="num">{{ f1(act) }}</span><small>kW</small></div>
          <div :ref="(el) => (lblEls[2] = el)" class="lp3-lbl"><b>比功率</b><span class="num">{{ spec.toFixed(2) }}</span><small>kW/(m³/min)</small></div>
        </div>
        <div class="lp3-trend"><canvas ref="trendCv" aria-hidden="true"></canvas></div>
        <div class="lp3-tmeta"><span class="k"><span class="sw dash"></span>基线</span><span class="k"><span class="sw"></span>实际</span><span class="k"><span class="sw blk"></span>节电</span><span>近 4 分钟</span><span class="lp3-tag">演示数据</span><span class="r">基线 = 上线前同期运行估算，仅供参考</span></div>
      </section>

      <aside class="lp3-aside">
        <div class="lp3-login">
          <p class="lp3-slogan">{{ brand.slogan }}</p>
          <h1>登录</h1>
          <p class="sub">使用平台账号登录，查看本站实时能耗与节电。</p>
          <!-- 表单区换 shadcn 外观（第 10 段）：不引入 ui/button、ui/input 组件（会把 reka-ui / tailwind-merge / vueuse 拉进登录首屏），
               同一套 Tailwind 类（抄自 components/ui/button default、input、checkbox、alert destructive）放在文件末尾 <style> 里 @apply，
               不写进模板（长类名会进渲染函数，首屏 JS 涨 7%） -->
          <form class="lp3-form ui-scope" :class="{ 'has-error': error }" novalidate @submit.prevent="submit">
            <div v-if="expired && !error" data-testid="login-expired" class="lp3-info" role="status">
              <svg viewBox="0 0 24 24" width="16" height="16" class="shrink-0" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10" /><path d="M12 6v6l4 2" /></svg>登录已过期，请重新登录</div>
            <div v-show="error" data-testid="login-error" class="lp3-al" role="alert" aria-live="assertive">
              <svg viewBox="0 0 24 24" width="16" height="16" class="shrink-0" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10" /><path d="M12 8v4M12 16h.01" /></svg>{{ error }}</div>
            <div class="fld"><label for="lp-u" class="lp3-lb">用户名</label>
              <div class="lp3-input"><input id="lp-u" ref="userInput" v-model="username" class="lp3-fi px-3" name="username" autocomplete="username" autocapitalize="off" spellcheck="false" placeholder="请输入用户名" :disabled="busy" :aria-invalid="badUser" @input="clearErr('user')" /></div></div>
            <div class="fld"><label for="lp-p" class="lp3-lb">密码</label>
              <div class="lp3-input"><input id="lp-p" ref="passInput" v-model="password" class="lp3-fi pr-12 pl-3" name="password" :type="showPass ? 'text' : 'password'" autocomplete="current-password" placeholder="请输入密码" :disabled="busy" :aria-invalid="badPass" @input="clearErr('pass')" />
                <button type="button" class="lp3-pk" :aria-pressed="showPass" :aria-label="showPass ? '隐藏密码' : '显示密码'" @click="showPass = !showPass">
                  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" /><circle cx="12" cy="12" r="3" />
                    <path v-if="!showPass" d="M4 4l16 16" />
                  </svg></button></div></div>
            <div class="lp3-opts"><label class="lp3-check">
              <input v-model="remember" type="checkbox" class="lp3-cb" />记住我<span class="opacity-75">（30 天内免登录）</span></label></div>
            <button class="lp3-btn" type="submit" :disabled="busy">
              <svg v-if="busy" viewBox="0 0 24 24" width="16" height="16" class="animate-spin motion-reduce:animate-none" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12a9 9 0 1 1-6.2-8.56" /></svg>{{ busy ? '登录中…' : '登录' }}</button>
          </form>
        </div>
        <span class="lp3-foot"><span class="lp3-nw">{{ brand.name }} {{ brand.en }} · v0.1</span><IcpLink prefix=" · " /></span>
      </aside>
    </main>
  </div>
</template>

<style>
/* 登录页专用，类名 lp3- 前缀。根字号随视口缩放（只在登录页生效） */
html:has(.lp3){font-size:clamp(13px,calc(9px + .556vmin),18px)}
[data-theme=dark] .lp3{color-scheme:dark;
  --page:#0a0d10;--panel:#11161b;--inset:#0d1115;--soft:#1d242b;--line:#222a32;--field:#0d1115;--field-line:#2c353e;
  --ink-1:#e8eaec;--ink-2:#a3abb3;--muted:#8a939b;--gridline:#161c22;--axisline:#36404a;
  --accent:#3987e5;--accent-hover:#4b95ec;--focus:rgba(57,135,229,.30);--trace:#3987e5;--fill:rgba(57,135,229,.12);
  --crit:#e25555;--crit-line:#d03b3b;--crit-bg:rgba(208,59,59,.08);--good:#0ca30c;--warn:#fab219;--off:#5b636b;--r:2px;--lbl-bg:rgba(17,22,27,.86)}
:is([data-theme="light"],[data-theme="warm"]) .lp3{color-scheme:light;
  --page:#ffffff;--panel:#ffffff;--inset:#f6f6f5;--soft:#efeeea;--line:#ebebe9;--field:#ffffff;--field-line:#d6d5ce;
  --ink-1:#0b0b0b;--ink-2:#52514e;--muted:#6f6e69;--gridline:#f1f0ec;--axisline:#d6d5ce;
  --accent:#2a78d6;--accent-hover:#1f6bc6;--focus:rgba(42,120,214,.22);--trace:#2a78d6;--fill:rgba(42,120,214,.09);
  --crit:#c62f2f;--crit-line:#d03b3b;--crit-bg:#fdf2f2;--good:#0ca30c;--warn:#d9940a;--off:#9c9b94;--r:6px;--lbl-bg:rgba(255,255,255,.9)}
[data-theme="warm"] .lp3{
  --page:#f4f0e8;--panel:#fbf9f4;--inset:#efeae0;--soft:#ece6da;--line:#e3dccd;--field:#fbf9f4;--field-line:#857a64;
  --ink-1:#2b2620;--ink-2:#4a453c;--muted:#6b6456;--gridline:#e9e3d7;--axisline:#cfc6b3;
  --accent:#10556a;--accent-hover:#0c4757;--focus:rgba(16,85,106,.22);--trace:#1e94ae;--fill:rgba(30,148,174,.09);
  --crit:#a82c24;--crit-line:#b8322a;--crit-bg:#f5e1dc;--good:#1f8f63;--warn:#c9631c;--off:#8c8579;--lbl-bg:rgba(251,249,244,.9)}
.lp3{height:100vh;height:100dvh;display:grid;grid-template-rows:auto auto minmax(0,1fr);background:var(--page);color:var(--ink-1);font-size:1rem;line-height:1.5;overflow:hidden}
.lp3 button,.lp3 input{font:inherit}
.lp3 input,.lp3 button:not(.lp3-btn):not(.lp3-pk):not(.lp3-tb){color:inherit}
.lp3 .num{font-family:var(--font-mono);font-variant-numeric:tabular-nums;letter-spacing:-.01em}
.lp3-tag{display:inline-block;font-size:.75rem;line-height:1.5;padding:0 .4em;border:1px solid var(--axisline);color:var(--ink-2);border-radius:var(--r);white-space:nowrap;vertical-align:middle;margin-left:.5em}
.lp3-live{display:inline-flex;align-items:center;gap:.5em;font-size:.8rem;color:var(--ink-2);white-space:nowrap}
.lp3-live i{width:6px;height:6px;border-radius:50%;background:var(--good)}
.lp3-ic{width:.7rem;height:.7rem;border-radius:50%;border:1.5px solid currentColor}
.lp3-ic-dark{background:currentColor}
.lp3-ic-auto{background:linear-gradient(90deg,currentColor 50%,transparent 50%)}
.lp3-head{display:flex;justify-content:space-between;align-items:center;gap:1rem;padding:clamp(12px,2.2vh,26px) clamp(20px,3vw,56px) 0}
.lp3-brand{display:flex;align-items:center;gap:.65rem;white-space:nowrap}
.lp3-brand b{font-weight:600;letter-spacing:.04em;font-size:1.05rem}
.lp3-name{display:flex;align-items:baseline;gap:.6rem;min-width:0}
.lp3-name small{color:var(--ink-2);font-size:.8rem;letter-spacing:.02em;overflow:hidden;text-overflow:ellipsis}
.lp3-hr{display:flex;align-items:center;gap:1.4rem}
/* 算式条 */
.lp3-eqbar{padding:clamp(10px,2.4vh,30px) clamp(20px,3vw,56px) clamp(10px,2.2vh,26px);border-bottom:1px solid var(--line)}
.lp3-eq{display:flex;align-items:flex-end;gap:clamp(12px,2vw,32px)}
.lp3-term label{display:flex;align-items:center;gap:.5em;font-size:.85rem;color:var(--ink-2);white-space:nowrap;margin-bottom:.15rem}
.lp3 .sw{width:14px;height:0;border-top:1.5px solid var(--trace);display:inline-block}
.lp3 .sw.dash{border-top:1.5px dashed var(--muted)}
.lp3 .sw.blk{height:9px;border:0;background:var(--fill);outline:1px solid var(--trace);outline-offset:-1px}
.lp3-term .v{white-space:nowrap}
.lp3-term .v .num{font-size:clamp(1.6rem,4.6vh,3.1rem);font-weight:300;line-height:1.05;letter-spacing:-.03em}
.lp3-term .v .u{font-size:.85rem;color:var(--muted);margin-left:.3em}
.lp3-op{font-family:var(--font-mono);font-size:clamp(1.2rem,3.2vh,2.1rem);color:var(--muted);font-weight:300;line-height:1.3}
.lp3-term.res .v .num{color:var(--accent);font-weight:400}
.lp3-term.total{margin-left:auto;text-align:right}
.lp3-term.total label{justify-content:flex-end}
.lp3 .mu{display:none;color:var(--muted)}
/* 主体 */
.lp3-main{display:grid;grid-template-columns:minmax(0,1fr) clamp(340px,27vw,480px);min-height:0}
.lp3-scene{display:flex;flex-direction:column;min-height:0;padding:clamp(10px,2vh,22px) clamp(20px,3vw,56px)}
.lp3-cap{display:flex;align-items:center;gap:.6rem;font-size:.8rem;color:var(--muted);white-space:nowrap}
.lp3-cap .ttl{color:var(--ink-2)}
.lp3-legend{display:flex;gap:1rem;margin-left:auto}
.lp3-legend span{display:inline-flex;align-items:center;gap:.4em}
.lp3-legend i{width:8px;height:8px;border-radius:50%;background:var(--good)}
.lp3-legend i.u{background:transparent;border:2px solid var(--warn)}
.lp3-legend i.o{border-radius:1px;background:var(--off)}
.lp3-stage{position:relative;flex:1;min-height:0;margin-top:clamp(4px,1vh,10px);overflow:hidden}
.lp3-stage canvas.lp3-gl{position:absolute;inset:0;width:100%;height:100%;opacity:0;transition:opacity .6s ease}
.lp3-stage.ready canvas.lp3-gl{opacity:1}
.lp3-poster{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;transition:opacity .6s ease}
.lp3-stage.ready .lp3-poster{opacity:0}
.lp3-lbl{position:absolute;left:0;top:0;pointer-events:none;white-space:nowrap;font-size:.8rem;line-height:1.35;color:var(--ink-2);background:var(--lbl-bg);border:1px solid var(--line);border-radius:var(--r);padding:.3em .6em;opacity:0;transition:opacity .4s}
.lp3-lbl b{display:block;font-weight:400;color:var(--muted);font-size:.75rem}
.lp3-lbl .num{color:var(--ink-1);font-size:1.05rem}
.lp3-lbl small{color:var(--muted);margin-left:.25em;font-size:.75rem}
.lp3-leads{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;overflow:visible;opacity:0;transition:opacity .4s}
.lp3-leads path{stroke:var(--muted);stroke-width:1;fill:none}
.lp3-leads circle{fill:var(--ink-2)}
.lp3-stage.ready .lp3-lbl,.lp3-stage.fallback .lp3-lbl,.lp3-stage.ready .lp3-leads,.lp3-stage.fallback .lp3-leads,.lp3-stage.ready .lp3-gauge,.lp3-stage.fallback .lp3-gauge{opacity:1}
/* 干罐压力刻度条：液柱 1 s 线性过渡（与演示数据 1 Hz 同步），读数与「总管压力」标签同一个值 */
.lp3-gauge{position:absolute;left:0;top:0;pointer-events:none;white-space:nowrap;font-size:.75rem;line-height:1.3;color:var(--muted);background:var(--lbl-bg);border:1px solid var(--line);border-radius:var(--r);padding:.35em .6em .5em;opacity:0;transition:opacity .4s}
.lp3-gauge b{display:block;font-weight:400}
.lp3-gauge .num{color:var(--ink-1);font-size:1rem}
.lp3-gauge small{margin-left:.25em}
.lp3-gauge .trk{position:relative;width:8px;height:clamp(56px,9vh,96px);margin:.45em 0 .1em .2em;background:var(--soft);border-radius:1px}
.lp3-gauge .band{position:absolute;left:-4px;right:-4px;background:var(--fill);border-top:1px solid var(--trace);border-bottom:1px solid var(--trace)}
.lp3-gauge .fill{position:absolute;left:2px;right:2px;bottom:0;background:var(--trace);transition:height 1s linear}
.lp3-gauge .tk{position:absolute;left:16px;transform:translateY(50%);font-family:var(--font-mono);font-size:.7rem}
.lp3-trend{height:clamp(64px,11vh,132px);position:relative;margin-top:clamp(4px,1vh,10px)}
.lp3-trend canvas{position:absolute;inset:0;width:100%;height:100%}
.lp3-tmeta{display:flex;gap:1.4rem;font-size:.75rem;color:var(--muted);padding-top:4px;white-space:nowrap}
.lp3-tmeta .k{display:inline-flex;align-items:center;gap:.45em}
.lp3-tmeta .r{margin-left:auto}
/* 表单 */
.lp3-aside{border-left:1px solid var(--line);background:var(--inset);display:flex;flex-direction:column;padding:clamp(18px,4vh,48px) clamp(24px,2.6vw,48px) clamp(12px,2.4vh,24px);min-height:0}
.lp3-login{margin:auto 0;width:100%}
.lp3-slogan{font-size:clamp(1.05rem,2.3vh,1.35rem);font-weight:600;color:var(--accent);letter-spacing:.08em;margin-bottom:clamp(10px,2.4vh,28px)}
.lp3-login h1{font-family:var(--ui-font-serif)}
.lp3-login h1{font-size:clamp(1.25rem,2.8vh,1.7rem);font-weight:600;letter-spacing:.03em;line-height:1.3}
.lp3-login .sub{color:var(--ink-2);font-size:.88rem;margin:.35rem 0 clamp(14px,3vh,30px)}
.lp3-form{display:flex;flex-direction:column;gap:clamp(.7rem,1.8vh,1.15rem)}
/* 浏览器自动填充会给 input 单独涂一层底色，和右边眼睛按钮出现色差 → 用内阴影盖回字段底色（11/13 他的反馈） */
.lp3-input input:-webkit-autofill,.lp3-input input:-webkit-autofill:hover,.lp3-input input:-webkit-autofill:focus{-webkit-box-shadow:0 0 0 100px var(--field) inset;box-shadow:0 0 0 100px var(--field) inset;-webkit-text-fill-color:var(--ink-1);caret-color:var(--ink-1);transition:background-color 9999s 0s}
.lp3-input input:autofill{box-shadow:0 0 0 100px var(--field) inset}
.lp3-opts{display:flex;justify-content:flex-start;align-items:center;font-size:.85rem;gap:1rem}
.lp3-cb{appearance:none;display:grid;place-content:center;margin:0;cursor:pointer}
.lp3-cb:checked::after{content:"";width:7px;height:4px;border-left:1.5px solid var(--ui-primary-foreground);border-bottom:1.5px solid var(--ui-primary-foreground);transform:translateY(-1px) rotate(-45deg)}
/* 备案号可以折到下一行（窄屏不横向溢出），品牌和版本号本身不拆开 */
.lp3-foot{font-size:.75rem;color:var(--muted);margin-top:clamp(10px,2vh,20px)}
@media (prefers-reduced-motion:reduce){.lp3 *{transition:none!important}}

/* 手机 / 横屏手机：不显示 3D；字号 ≥14px，输入框 16px，可点 ≥44px */
@media (max-width:899px),(max-height:500px){
  .lp3-main{grid-template-columns:1fr}
  .lp3-aside{border-left:0}
}
/* <900 全部按手机规则（codex 1：601–899 也要 16px 输入 / 44px 点击区） */
@media (max-width:899px),(max-height:500px){
  html:has(.lp3){font-size:15px}
  .lp3-tag,.lp3-foot,.lp3-live,.lp3-opts,.lp3-check,.lp3-form .fld label,.lp3-theme button{font-size:14px}
  .lp3-input{height:46px}
  .lp3-btn{height:46px;font-size:16px}
  .lp3-input input{font-size:16px}
  .lp3-check{min-height:44px;padding-right:8px}
  .lp3-theme button{min-height:32px;padding:0 12px;position:relative}
  .lp3-theme button::after{content:"";position:absolute;left:0;right:0;top:-8px;bottom:-8px}
}
@media (max-width:600px){
  .lp3-head{padding:8px 16px 0;min-height:56px}
  .lp3-live{display:none}
  .lp3-brand b{font-size:16px}
  .lp3-name small{display:none}
  .lp3-eqbar{padding:10px 16px 12px}
  .lp3-eq{gap:6px;justify-content:space-between;flex-wrap:wrap;row-gap:8px}
  .lp3-term label .sw,.lp3-term .v .u{display:none}.lp3 .mu{display:inline}
  .lp3-term label{font-size:14px;gap:4px}
  .lp3-term .v .num{font-size:clamp(24px,7.4vw,30px);font-weight:400}
  .lp3-op{font-size:20px;align-self:flex-end;padding-bottom:2px}
  .lp3-term.total{flex-basis:100%;margin:0;display:flex;align-items:baseline;justify-content:space-between;border-top:1px dashed var(--line);padding-top:8px}
  .lp3-term.total label{margin:0;font-size:14px}
  .lp3-term.total .v .num{font-size:18px}.lp3-term.total .v .u{display:inline;font-size:14px}
  .lp3-aside{padding:18px 16px max(10px,env(safe-area-inset-bottom));background:var(--page)}
  .lp3-aside{padding-top:12px}
  .lp3-login{margin:0 0 auto}   /* 表单贴着指标条，不再在剩余高度里垂直居中（手机上指标条下方留白过多） */
  .lp3-login h1{font-size:20px}.lp3-login .sub{font-size:14px;margin:4px 0 16px}
  .lp3-form{gap:12px}
  .lp3-foot{margin-top:16px;padding-top:0}
}
/* 横屏手机：左算式（竖排）+ 右表单 */
@media (max-height:500px) and (orientation:landscape){
  .lp3{grid-template-columns:minmax(0,.9fr) minmax(0,1.1fr);grid-template-rows:auto minmax(0,1fr)}
  .lp3-head{grid-column:1/-1;padding:4px max(20px,env(safe-area-inset-right)) 0 max(20px,env(safe-area-inset-left));min-height:48px}
  .lp3-live{display:none}
  .lp3-eqbar{border-bottom:0;padding:6px 16px 8px max(20px,env(safe-area-inset-left));display:flex;flex-direction:column;justify-content:center}
  .lp3-eq{display:grid;grid-template-columns:1.3em minmax(0,1fr);align-items:baseline;gap:0}
  .lp3-op{grid-column:1;display:block;align-self:center;font-size:20px;line-height:1;color:var(--muted)}
  .lp3-term{grid-column:2;display:flex;justify-content:space-between;align-items:baseline;border-bottom:1px solid var(--line);padding:5px 0}
  .lp3-term.total{grid-column:1/-1}
  .lp3-term label{margin:0;font-size:14px}
  .lp3-term .v .num{font-size:22px;font-weight:400}.lp3-term .v .u{font-size:14px}
  .lp3-term.total{margin:0;text-align:left;border-bottom:0}
  .lp3-term.total .v .num{font-size:18px}
  .lp3-aside{border-left:1px solid var(--line);padding:6px max(20px,env(safe-area-inset-right)) 6px 20px;justify-content:center}
  .lp3-login{margin:0}
  .lp3-login h1,.lp3-login .sub,.lp3-slogan{display:none}
  .lp3-form{gap:6px}
  .lp3-form .fld{display:grid;grid-template-columns:4.2em 1fr;align-items:center;column-gap:10px}
  .lp3-form .fld label{margin:0}
  .lp3-input{height:44px}.lp3-btn{height:44px}
  .lp3-opts{min-height:44px}
  .lp3-foot{margin-top:12px}
}
</style>

<style>
/* 表单区 shadcn 外观（第 10 段）：类抄自 components/ui，@apply 生成，不占 JS */
@reference "../styles/tailwind.css";
/* 主题切换：和站内分段控件同款（模型库「状态」组：muted 底 + 选中项 background 浮起），配色走 --ui-* token */
.lp3-theme{@apply inline-flex items-center gap-0.5 rounded-md border border-border bg-muted p-0.5}
.lp3 .lp3-tb{@apply inline-flex h-7 items-center gap-1.5 rounded-[5px] px-2.5 text-[13px] text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50}
.lp3-tb[aria-pressed=true]{@apply bg-background font-medium text-foreground shadow-xs}
.lp3-slogan{color:var(--ui-primary)}
@media (min-width:601px){.lp3-aside{background:color-mix(in oklab,var(--ui-muted) 55%,var(--ui-background))}}
.lp3-form .fld{@apply grid gap-2}
.lp3-lb{@apply text-sm leading-none font-medium text-foreground}
.lp3-input{@apply relative h-10}
.lp3-fi{@apply h-full w-full min-w-0 rounded-md border border-input bg-transparent text-base shadow-xs outline-none transition-[color,box-shadow] placeholder:text-muted-foreground selection:bg-primary selection:text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50 dark:bg-input/[0.13] focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40}
.lp3-pk{@apply absolute inset-y-0 right-0 inline-flex min-w-11 items-center justify-center rounded-md text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50}
.lp3-info{@apply flex items-center gap-2 rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-[13px] text-warning-ink}
.lp3-al{@apply flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/7 px-3 py-2 text-[13px] text-destructive}
.lp3-check{@apply inline-flex cursor-pointer items-center gap-2 text-sm text-muted-foreground select-none}
.lp3-cb{@apply size-4 shrink-0 rounded-[4px] border border-input bg-background shadow-xs outline-none checked:border-primary checked:bg-primary focus-visible:ring-3 focus-visible:ring-ring/50 dark:bg-input/[0.13]}
.lp3-btn{@apply inline-flex h-10 items-center justify-center gap-2 rounded-md bg-primary px-6 text-sm font-medium tracking-[.3em] indent-[.3em] whitespace-nowrap text-primary-foreground shadow-xs outline-none transition-all hover:bg-primary/90 focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-progress disabled:opacity-70}
</style>
