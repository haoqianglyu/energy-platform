<script setup>
// 登录页（设计稿 C「工程图纸」）：整页是一张空压站工艺流程示意图，登录表单是右下角的标题栏。
// 图上的跳动数值是前端生成的演示数据（不请求接口），读数旁直接标「演示数据」。
// 登录逻辑沿用 auth.js 的 login()；「记住我」只在本机记住用户名（会话时长由后端决定）。
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { login } from '../auth.js'
import { theme, setThemePref } from '../theme.js'

const route = useRoute()
const router = useRouter()

const REMEMBER_KEY = 'newco.login.username'
const readRemembered = () => { try { return localStorage.getItem(REMEMBER_KEY) || '' } catch { return '' } }
const remembered = readRemembered()

const username = ref(remembered)
const password = ref('')
const remember = ref(true)
const showPass = ref(false)
const error = ref('')
const errField = ref('') // 'user' | 'pass' | 'both' | ''
const busy = ref(false)
const userInput = ref(null)
const passInput = ref(null)

// 只接受站内路径，防止 ?redirect= 被用来跳到别的站
function target() {
  const r = typeof route.query.redirect === 'string' ? route.query.redirect : ''
  return r.startsWith('/') && !r.startsWith('//') && !r.startsWith('/login') ? r : '/'
}

function saveRemember(name) {
  try { remember.value ? localStorage.setItem(REMEMBER_KEY, name) : localStorage.removeItem(REMEMBER_KEY) } catch { /* 隐私模式 */ }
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
  const err = await login(u, password.value)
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
}

const today = (() => { const d = new Date(); const p = (n) => String(n).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}` })()

// ---------- 图纸：设备与演示读数 ----------
const CMPS = [
  { y: 130, id: 'C-01', em: 'EM-01', kw: '55 kW', rated: '9.8', st: 'load', tx: '加载' },
  { y: 300, id: 'C-02', em: 'EM-02', kw: '55 kW', rated: '9.8', st: 'unload', tx: '卸载' },
  { y: 470, id: 'C-03', em: 'EM-03', kw: '37 kW', rated: '6.2', st: 'off', tx: '停机' },
]
const pressure = ref(0.612)
const flow = ref(9.6)
const c1kw = ref(57.4)
const cmpKw = (c) => (c.st === 'load' ? c1kw.value.toFixed(1) : c.st === 'unload' ? '17.2' : '0.0')

let seed = 5
const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647
let up = true
function tick() {
  let p = pressure.value
  if (up) { p += 0.0021 + rnd() * 0.0008; if (p > 0.655) up = false } else { p -= 0.0011 + rnd() * 0.0005; if (p < 0.586) up = true }
  pressure.value = p
  flow.value = Math.min(9.9, Math.max(9.2, flow.value + (rnd() - 0.5) * 0.18))
  c1kw.value = 56.2 + rnd() * 2.4
}
let timer = null
onMounted(() => {
  ;(remembered ? passInput : userInput).value?.focus()
  tick()
  if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) timer = setInterval(tick, 1000)
})
onUnmounted(() => clearInterval(timer))

const isDark = computed(() => theme.value === 'dark')
</script>

<template>
  <div class="lp">
    <div class="lp-sheet">
      <div class="lp-zones lp-z-top" aria-hidden="true"><span v-for="n in 8" :key="n">{{ n }}</span></div>
      <div class="lp-zones lp-z-bot" aria-hidden="true"><span v-for="n in 8" :key="n">{{ n }}</span></div>
      <div class="lp-zones lp-z-l" aria-hidden="true"><span v-for="z in 'ABCD'" :key="z">{{ z }}</span></div>
      <div class="lp-zones lp-z-r" aria-hidden="true"><span v-for="z in 'ABCD'" :key="z">{{ z }}</span></div>

      <div class="lp-frame">
        <div class="lp-head">
          <span class="lp-dwgno">KZ-PID-01<b>典型空压站 · 工艺流程示意</b></span>
          <div class="lp-theme" role="group" aria-label="主题">
            <button type="button" :aria-pressed="isDark" @click="setThemePref('dark')"><span class="lp-ic lp-ic-d"></span>深色</button>
            <button type="button" :aria-pressed="!isDark" @click="setThemePref('light')"><span class="lp-ic"></span>浅色</button>
          </div>
        </div>

        <div class="lp-slogan">
          <h2>让每一方压缩空气都算得清</h2>
          <svg class="lp-mini" viewBox="0 0 300 12" preserveAspectRatio="none" aria-hidden="true">
            <path class="lp-pipe" d="M0,6 H300" /><path class="lp-flow" d="M0,6 H300" />
          </svg>
        </div>

        <div class="lp-dwg" aria-hidden="true">
          <svg viewBox="30 70 950 590" preserveAspectRatio="xMidYMid meet">
            <defs>
              <marker id="lp-arr" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path class="lp-arrow" d="M0,0 L8,4 L0,8 Z" />
              </marker>
              <marker id="lp-arr-a" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path class="lp-arrow-a" d="M0,0 L8,4 L0,8 Z" />
              </marker>
            </defs>

            <text class="lp-lbl lp-lbl-h" x="98" y="84">空压机（内置后冷）</text>

            <!-- 电表采集：EM-01/02/03 → EMS-01 -->
            <path class="lp-sig" d="M50,130 H40 V640 H780 V610" marker-end="url(#lp-arr)" />
            <path class="lp-sig" d="M50,300 H40 M50,470 H40" />
            <text class="lp-lbl" x="120" y="634">电量采集 EM-01 ~ EM-03</text>

            <!-- 加卸载指令（建议，一期只读）：EMS-01 → 联控柜 → 空压机 -->
            <path class="lp-cmd" d="M690,583 H474" marker-end="url(#lp-arr-a)" />
            <text class="lp-lbl lp-lbl-a" x="582" y="574" text-anchor="middle">加卸载指令 · 建议（一期只读）</text>
            <path class="lp-cmd" d="M380,583 H245 V154" />
            <path class="lp-cmd" d="M245,154 H156" marker-end="url(#lp-arr-a)" />
            <path class="lp-cmd" d="M245,324 H156" marker-end="url(#lp-arr-a)" />
            <path class="lp-cmd" d="M245,494 H156" marker-end="url(#lp-arr-a)" />

            <!-- 排气管、汇管、主管 -->
            <path class="lp-pipe" d="M162,130 H280 M162,300 H280 M162,470 H280 M280,130 V470" />
            <path class="lp-pipe" d="M280,300 H310 M360,300 H385 M425,300 H450 M520,300 H545 M585,300 H610 M660,300 H845 M875,300 H960" />
            <path class="lp-pipe-thin lp-fillpipe" d="M960,292 L976,300 L960,308 Z" />
            <text class="lp-lbl" x="976" y="284" text-anchor="end">至用气车间</text>
            <path class="lp-flow" d="M162,130 H280 V300 H310 M360,300 H385 M425,300 H450 M520,300 H545 M585,300 H610 M660,300 H845 M875,300 H958" />

            <!-- 空压机 + 电表 -->
            <g v-for="c in CMPS" :key="c.id">
              <rect class="lp-eq" x="50" :y="c.y - 11" width="32" height="22" />
              <text class="lp-bub-t" x="66" :y="c.y + 3">kWh</text>
              <text class="lp-tag-s" x="66" :y="c.y - 17" text-anchor="middle">{{ c.em }}</text>
              <path class="lp-pipe-thin" :d="`M82,${c.y} H98`" />
              <circle class="lp-eq" cx="130" :cy="c.y" r="32" />
              <path class="lp-eq-l" :d="`M${103},${c.y - 17} L${161},${c.y - 8} M${103},${c.y + 17} L${161},${c.y + 8}`" />
              <text class="lp-tag" x="130" :y="c.y + 50" text-anchor="middle">{{ c.id }} · {{ c.kw }}</text>
              <text class="lp-tag-s" x="130" :y="c.y + 64" text-anchor="middle">额定 {{ c.rated }} Nm³/min</text>
              <rect v-if="c.st === 'off'" class="lp-lamp-off" x="94" :y="c.y + 73" width="8" height="8" rx="1" />
              <circle v-else-if="c.st === 'load'" class="lp-lamp-load" cx="98" :cy="c.y + 77" r="4" />
              <circle v-else class="lp-lamp-unload" cx="98" :cy="c.y + 77" r="3" />
              <text class="lp-tag-s" x="108" :y="c.y + 81"><tspan class="lp-sans">{{ c.tx }}</tspan> {{ cmpKw(c) }} kW</text>
              <g v-if="c.st === 'load'"><rect class="lp-est" x="184" :y="c.y + 70" width="48" height="15" rx="2" /><text class="lp-est-t" x="208" :y="c.y + 81">演示数据</text></g>
            </g>

            <!-- V-01 湿罐 -->
            <rect class="lp-eq" x="310" y="210" width="50" height="180" rx="25" />
            <path class="lp-pipe-thin" d="M335,390 V402" />
            <path class="lp-eq" d="M329,402 H341 L335,412 Z" />
            <text class="lp-tag-s" x="346" y="411">自动排水器</text>
            <text class="lp-tag" x="335" y="436" text-anchor="middle">V-01</text>
            <text class="lp-lbl" x="335" y="451" text-anchor="middle">湿罐 2 m³</text>

            <!-- F-01 前置过滤器 -->
            <path class="lp-eq" d="M385,300 L405,280 L425,300 L405,320 Z" />
            <path class="lp-eq-l" d="M405,283 V317" stroke-dasharray="3 3" />
            <text class="lp-tag" x="405" y="348" text-anchor="middle">F-01</text>
            <text class="lp-lbl" x="405" y="363" text-anchor="middle">前置过滤器</text>

            <!-- D-01 冷干机 -->
            <rect class="lp-eq" x="450" y="274" width="70" height="52" />
            <path class="lp-eq-l" d="M450,326 L520,274" />
            <text class="lp-tag" x="485" y="348" text-anchor="middle">D-01</text>
            <text class="lp-lbl" x="485" y="363" text-anchor="middle">冷干机</text>

            <!-- F-02 精密过滤器 -->
            <path class="lp-eq" d="M545,300 L565,280 L585,300 L565,320 Z" />
            <path class="lp-eq-l" d="M565,283 V317" stroke-dasharray="3 3" />
            <text class="lp-tag" x="565" y="348" text-anchor="middle">F-02</text>
            <text class="lp-lbl" x="565" y="363" text-anchor="middle">精密过滤器</text>

            <!-- V-02 干罐 -->
            <rect class="lp-eq" x="610" y="210" width="50" height="180" rx="25" />
            <path class="lp-pipe-thin" d="M635,390 V402" />
            <path class="lp-eq" d="M629,402 H641 L635,412 Z" />
            <text class="lp-tag-s" x="646" y="411">自动排水器</text>
            <text class="lp-tag" x="635" y="436" text-anchor="middle">V-02</text>
            <text class="lp-lbl" x="635" y="451" text-anchor="middle">干罐 3 m³</text>

            <!-- PT-101 总管压力 -->
            <text class="lp-lbl lp-lbl-a" x="690" y="284">AI 建议设定 0.62 MPa(G)</text>
            <path class="lp-pipe-thin" d="M705,300 V353" />
            <circle class="lp-bub" cx="705" cy="370" r="17" />
            <text class="lp-bub-t" x="705" y="367">PT</text><text class="lp-bub-t" x="705" y="379">101</text>
            <text class="lp-val" x="728" y="368">{{ pressure.toFixed(3) }}</text>
            <rect class="lp-est" x="777" y="356" width="48" height="15" rx="2" /><text class="lp-est-t" x="801" y="367">演示数据</text>
            <text class="lp-unit" x="728" y="383">MPa(G) · 总管压力</text>
            <path class="lp-sig" d="M705,387 V556" marker-end="url(#lp-arr)" />

            <!-- FE/FT-101 总管流量（涡街） -->
            <rect class="lp-eq" x="845" y="290" width="30" height="20" />
            <path class="lp-eq-l lp-fill-eq" d="M855,294 L863,300 L855,306 Z" />
            <text class="lp-tag-s" x="860" y="284" text-anchor="middle">涡街</text>
            <path class="lp-pipe-thin" d="M860,310 V353" />
            <circle class="lp-bub" cx="860" cy="370" r="17" />
            <text class="lp-bub-t" x="860" y="367">FT</text><text class="lp-bub-t" x="860" y="379">101</text>
            <text class="lp-val" x="883" y="368">{{ flow.toFixed(1) }}</text>
            <rect class="lp-est" x="916" y="356" width="48" height="15" rx="2" /><text class="lp-est-t" x="940" y="367">演示数据</text>
            <text class="lp-unit" x="883" y="383">Nm³/min · 流量</text>
            <path class="lp-sig" d="M860,387 V556" marker-end="url(#lp-arr)" />

            <!-- 联控柜 -->
            <rect class="lp-eq" x="380" y="566" width="90" height="34" />
            <text class="lp-ai-t" x="425" y="588">联控柜</text>

            <!-- EMS-01 AI 节能控制器 -->
            <rect class="lp-ai-box" x="690" y="560" width="180" height="46" />
            <text class="lp-ai-t" x="780" y="588">AI 节能控制器</text>
            <text class="lp-tag-s" x="870" y="622" text-anchor="end">EMS-01</text>
          </svg>
        </div>

        <div class="lp-notes">
          <h3>技术说明</h3>
          <ol>
            <li>采集各空压机电量、总管压力与流量，秒级刷新。</li>
            <li>AI 识别卸载空耗、管网泄漏与压力冗余，给出节能建议；一期只读，不下发控制。</li>
            <li>节电量按上线前同期基线估算，仅供参考。</li>
          </ol>
        </div>

        <div class="lp-tb">
          <div class="lp-tb-head">
            <span class="lp-logo" aria-hidden="true"></span>
            <div><h1>空压站 AI 节能平台</h1><p>请使用分配的账号登录</p></div>
          </div>
          <form class="lp-form" @submit.prevent="submit" novalidate>
            <div class="lp-row" :class="{ 'lp-bad': errField === 'user' || errField === 'both' }">
              <label class="lp-k" for="lp-u">用户名</label>
              <div class="lp-v">
                <input id="lp-u" ref="userInput" v-model="username" name="username" autocomplete="username" autocapitalize="off" spellcheck="false" placeholder="请输入用户名" :disabled="busy" @input="clearErr('user')" />
              </div>
            </div>
            <div class="lp-row" :class="{ 'lp-bad': errField === 'pass' || errField === 'both' }">
              <label class="lp-k" for="lp-p">密码</label>
              <div class="lp-v">
                <input id="lp-p" ref="passInput" v-model="password" name="password" :type="showPass ? 'text' : 'password'" autocomplete="current-password" placeholder="请输入密码" :disabled="busy" @input="clearErr('pass')" />
                <button type="button" class="lp-peek" :aria-pressed="showPass" :aria-label="showPass ? '隐藏密码' : '显示密码'" @click="showPass = !showPass">{{ showPass ? '隐藏' : '显示' }}</button>
              </div>
            </div>
            <div class="lp-opts">
              <label class="lp-check"><input v-model="remember" type="checkbox" />记住我</label>
              <span class="lp-help">忘记密码请联系管理员</span>
            </div>
            <div class="lp-alert" role="alert" aria-live="assertive" v-show="error"><i></i><div>{{ error }}</div></div>
            <div class="lp-btn-wrap"><button class="lp-btn" type="submit" :disabled="busy">{{ busy ? '登录中…' : '登录' }}</button></div>
          </form>
          <div class="lp-meta">
            <div><small>版本</small><span>v0.1</span></div>
            <div><small>站点</small><span class="lp-sans">演示</span></div>
            <div><small>日期</small><span>{{ today }}</span></div>
          </div>
        </div>
      </div>
    </div>
    <footer class="lp-foot">空压站 AI 节能平台 · v0.1</footer>
  </div>
</template>

<style>
/* 登录页专用样式，类名统一 lp- 前缀，避免和应用内的全局类名（.logo / .meta / .unit …）互相影响 */
[data-theme="dark"] .lp{
  --sheet:#0d1115;--soft:#1d242b;--line:#222a32;--frame:#36404a;--field:#0d1115;
  --muted:#7a838b;--pipe:#56616c;--eq:#7a838b;--sig:#5b6672;
  --accent:#3987e5;--accent-hover:#4b95ec;
  --crit:#e25555;--crit-line:#d03b3b;--crit-bg:rgba(208,59,59,.10);--good:#0ca30c;--warn:#fab219;--off:#6b747c;
  --est-line:#36404a;--slogan:#e8eaec;
  background:#0a0d10;
}
[data-theme="light"] .lp{
  --sheet:#ffffff;--soft:#f3f2ee;--line:#e4e3de;--frame:#b5b4ad;--field:#ffffff;
  --muted:#6f6e69;--pipe:#9a9993;--eq:#6e6d68;--sig:#b0afa8;
  --accent:#2a78d6;--accent-hover:#1f6bc6;
  --crit:#c62f2f;--crit-line:#d03b3b;--crit-bg:#fdf2f2;--good:#0ca30c;--warn:#d9940a;--off:#8f8e87;
  --est-line:#d6d5ce;--slogan:#0b0b0b;
  background:#f6f6f5;
}
.lp{min-height:100vh;display:flex;flex-direction:column;padding:16px 16px 0;color:var(--ink-1)}
.lp .lp-sans{font-family:var(--font-sans)}
.lp-sheet{flex:1;position:relative;background:var(--sheet);border:1px solid var(--frame);min-height:680px}
.lp-zones{position:absolute;display:flex;font-family:var(--font-mono);font-size:10px;color:var(--muted)}
.lp-zones span{flex:1;display:flex;align-items:center;justify-content:center}
.lp-z-top,.lp-z-bot{left:18px;right:18px;height:18px}
.lp-z-top{top:0}.lp-z-bot{bottom:0}
.lp-z-top span+span,.lp-z-bot span+span{border-left:1px solid var(--line)}
.lp-z-l,.lp-z-r{top:18px;bottom:18px;width:18px;flex-direction:column}
.lp-z-l{left:0}.lp-z-r{right:0}
.lp-z-l span+span,.lp-z-r span+span{border-top:1px solid var(--line)}
.lp-frame{position:absolute;inset:18px;border:1.5px solid var(--frame);display:grid;grid-template-columns:minmax(0,1fr) 420px;grid-template-rows:auto auto minmax(0,1fr) auto}

.lp-head{grid-column:1/-1;display:flex;align-items:center;gap:16px;padding:14px 18px 0 22px}
.lp-dwgno{font-family:var(--font-mono);font-size:11px;color:var(--muted);letter-spacing:.04em}
.lp-dwgno b{color:var(--ink-2);font-weight:500;font-family:var(--font-sans);margin-left:10px;letter-spacing:.06em}
.lp-theme{margin-left:auto;display:inline-flex;border:1px solid var(--line);border-radius:2px;padding:2px;gap:2px;background:var(--sheet)}
.lp-theme button{font-size:12px;color:var(--ink-2);padding:3px 10px;border-radius:1px;display:inline-flex;align-items:center;gap:6px}
.lp-theme button[aria-pressed=true]{background:var(--soft);color:var(--ink-1)}
.lp-ic{width:10px;height:10px;border-radius:50%;border:1.5px solid currentColor}
.lp-ic-d{background:linear-gradient(90deg,currentColor 50%,transparent 50%)}

.lp-slogan{grid-column:1;grid-row:2;padding:18px 24px 0 26px}
.lp-slogan h2{font-size:30px;line-height:1.25;font-weight:600;letter-spacing:.06em;color:var(--slogan);white-space:nowrap}
.lp-mini{display:none}

.lp-dwg{grid-column:1;grid-row:3/5;padding:4px 24px 20px;min-height:0;display:flex}
.lp-dwg svg{width:100%;height:100%;min-height:0;display:block}
.lp-dwg text{font-family:var(--font-mono)}
.lp .lp-pipe{fill:none;stroke:var(--pipe);stroke-width:2}
.lp .lp-pipe-thin{fill:none;stroke:var(--pipe);stroke-width:1}
.lp .lp-fillpipe{fill:var(--pipe)}
.lp .lp-eq{fill:var(--sheet);stroke:var(--eq);stroke-width:1.5}
.lp .lp-eq-l{fill:none;stroke:var(--eq);stroke-width:1.25}
.lp .lp-fill-eq{fill:var(--eq)}
.lp .lp-sig{fill:none;stroke:var(--sig);stroke-width:1.25}
.lp .lp-cmd{fill:none;stroke:var(--accent);stroke-width:1.25;stroke-dasharray:5 4;opacity:.75}
.lp .lp-arrow{fill:var(--sig)}
.lp .lp-arrow-a{fill:var(--accent);opacity:.75}
.lp .lp-flow{fill:none;stroke:var(--accent);stroke-width:2;stroke-dasharray:2 16;stroke-linecap:round;animation:lp-flow 1.6s linear infinite;opacity:.9}
@keyframes lp-flow{to{stroke-dashoffset:-18}}
.lp .lp-tag{font-size:11px;fill:var(--ink-2)}
.lp .lp-tag-s{font-size:10px;fill:var(--muted)}
.lp .lp-lbl{font-family:var(--font-sans);font-size:11px;fill:var(--muted)}
.lp .lp-lbl-h{fill:var(--ink-2);font-size:11.5px}
.lp .lp-lbl-a{fill:var(--accent)}
.lp .lp-val{font-size:15px;fill:var(--ink-1);font-weight:500}
.lp .lp-unit{font-size:10px;fill:var(--muted)}
.lp .lp-bub{fill:var(--sheet);stroke:var(--eq);stroke-width:1.25}
.lp .lp-bub-t{font-size:9.5px;fill:var(--ink-2);text-anchor:middle}
.lp .lp-ai-box{fill:var(--sheet);stroke:var(--accent);stroke-width:1.25}
.lp .lp-ai-t{font-family:var(--font-sans);font-size:12px;fill:var(--ink-1);text-anchor:middle}
.lp .lp-est{fill:none;stroke:var(--est-line);stroke-width:1}
.lp .lp-est-t{font-family:var(--font-sans);font-size:9.5px;fill:var(--ink-2);text-anchor:middle}
.lp .lp-lamp-load{fill:var(--good)}
.lp .lp-lamp-unload{fill:none;stroke:var(--warn);stroke-width:2}
.lp .lp-lamp-off{fill:var(--off)}
.lp .lp-sans{font-family:var(--font-sans)}

.lp-notes{grid-column:2;grid-row:2/4;align-self:end;padding:0 28px 18px;font-size:12px;color:var(--muted);line-height:1.7}
.lp-notes h3{font-size:12px;color:var(--ink-2);font-weight:600;letter-spacing:.12em;margin-bottom:4px}
.lp-notes ol{padding-left:18px}

.lp-tb{grid-column:2;grid-row:4;border-top:1.5px solid var(--frame);border-left:1.5px solid var(--frame);background:var(--sheet)}
.lp-tb-head{display:flex;gap:14px;align-items:center;padding:18px 20px 16px;border-bottom:1px solid var(--frame)}
.lp-logo{width:22px;height:22px;border:2px solid var(--ink-1);border-radius:1px;position:relative;flex-shrink:0}
.lp-logo::after{content:"";position:absolute;inset:4px;background:var(--ink-1)}
.lp-tb-head h1{font-size:18px;font-weight:600;letter-spacing:.04em;line-height:1.3;color:var(--ink-1)}
.lp-tb-head p{font-size:12px;color:var(--ink-2);margin-top:2px}
.lp-row{display:grid;grid-template-columns:84px minmax(0,1fr);border-bottom:1px solid var(--line);min-height:46px}
.lp-k{display:flex;align-items:center;padding:0 14px;font-size:12px;color:var(--muted);border-right:1px solid var(--line);background:var(--soft)}
[data-theme="dark"] .lp-k{background:transparent}
.lp-v{display:flex;align-items:center;min-width:0}
.lp-row input{flex:1;min-width:0;height:46px;border:0;background:transparent;padding:0 14px;font:inherit;font-size:14px;color:var(--ink-1);outline:0}
.lp-row input::placeholder{color:var(--muted);opacity:.8}
.lp-row input:disabled{opacity:.6}
.lp-row:focus-within{box-shadow:inset 3px 0 0 var(--accent)}
.lp-row:focus-within .lp-k{color:var(--accent)}
.lp-row.lp-bad{box-shadow:inset 3px 0 0 var(--crit-line)}
.lp-row.lp-bad .lp-k{color:var(--crit)}
.lp-peek{color:var(--muted);font-size:12px;padding:0 14px;height:46px}
.lp-peek:hover{color:var(--ink-1)}
.lp-opts{display:flex;justify-content:space-between;align-items:center;padding:0 14px;height:42px;border-bottom:1px solid var(--line);font-size:12px;color:var(--ink-2)}
.lp-help{color:var(--muted)}
.lp-check{display:inline-flex;align-items:center;gap:8px;cursor:pointer;user-select:none}
.lp-check input{appearance:none;width:14px;height:14px;border:1px solid var(--frame);border-radius:2px;background:var(--field);display:grid;place-content:center;margin:0;cursor:pointer}
.lp-check input:checked{background:var(--accent);border-color:var(--accent)}
.lp-check input:checked::after{content:"";width:7px;height:4px;border-left:1.5px solid #fff;border-bottom:1.5px solid #fff;transform:translateY(-1px) rotate(-45deg)}
.lp-check input:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.lp-alert{display:flex;gap:10px;align-items:flex-start;padding:10px 14px;border-bottom:1px solid var(--line);background:var(--crit-bg);font-size:12px;line-height:1.55;color:var(--ink-1);box-shadow:inset 3px 0 0 var(--crit-line)}
.lp-alert i{flex-shrink:0;width:8px;height:8px;background:var(--crit-line);margin-top:5px}
.lp-btn-wrap{padding:14px}
.lp-btn{width:100%;height:44px;border-radius:2px;background:var(--accent);color:#fff;font-size:14px;font-weight:500;letter-spacing:.3em;text-indent:.3em;transition:background .15s}
.lp-btn:hover:not(:disabled){background:var(--accent-hover)}
.lp-btn:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.lp-btn:disabled{opacity:.7;cursor:progress}
.lp-meta{display:grid;grid-template-columns:1fr 1fr 1.3fr;border-top:1px solid var(--frame)}
.lp-meta div{padding:7px 10px 8px;min-width:0}
.lp-meta div+div{border-left:1px solid var(--line)}
.lp-meta small{display:block;font-size:10px;color:var(--muted);line-height:1.3}
.lp-meta span{font-family:var(--font-mono);font-size:11px;color:var(--ink-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:block}
.lp-meta span.lp-sans{font-family:var(--font-sans)}
.lp-foot{padding:10px 4px 12px;font-size:11px;color:var(--muted)}

@media (max-width:1100px){
  .lp-frame{grid-template-columns:minmax(0,1fr) 380px}
  .lp-notes{display:none}
  .lp-slogan h2{font-size:24px}
}
/* 手机 / 窄屏：图纸字太小，隐藏图纸，只留标语 + 一条简化管线；登录表单占满宽度 */
@media (max-width:760px){
  .lp{padding:8px 8px 0}
  .lp-sheet{min-height:0;flex:none}
  .lp-zones,.lp-dwg,.lp-notes{display:none}
  .lp-frame{position:static;inset:auto;border:0;display:flex;flex-direction:column}
  .lp-head{padding:12px 12px 0 14px}
  .lp-dwgno b{display:none}
  .lp-slogan{padding:22px 14px 18px}
  .lp-slogan h2{font-size:20px;letter-spacing:.04em;white-space:normal}
  .lp-mini{display:block;width:100%;height:12px;margin-top:14px}
  .lp-tb{border-left:0;border-top:1px solid var(--frame)}
  .lp-tb-head{padding:16px 14px 14px}
  .lp-row{grid-template-columns:72px minmax(0,1fr)}
  .lp-k{padding:0 12px}
  .lp-row input{font-size:16px}
  .lp-foot{padding:12px 6px 16px}
}
@media (prefers-reduced-motion:reduce){.lp .lp-flow{animation:none}}
</style>
