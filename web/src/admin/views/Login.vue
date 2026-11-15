<script setup>
// 管理平台登录页 · 设计稿 C「站房静帧」（docs/design/admin-login/c-scene.html）
// 左侧复用看板登录页的站房海报（public/login-poster-*.webp，同一个文件，不另打包），压成深青双色调、静止；
// 不引 three.js，首屏只有这一张图。右侧是共用表单。
import { ref, computed, nextTick, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Eye, EyeOff, ArrowUpRight, CircleAlert, ClockAlert, Sun, Moon } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import logo from '@/assets/brand/v2-small.svg?url'
import logoRev from '@/assets/brand/v2-small-rev.svg?url'
import { DASHBOARD_URL } from '../links.js'
import { login } from '../../auth.js'
import { theme, setThemePref } from '../../theme.js'
import { markLogin, clearMark } from '../session.js'

const route = useRoute(), router = useRouter()
const username = ref(''), password = ref(''), keep = ref(false)
const err = ref(''), busy = ref(false), showPw = ref(false)
const expired = ref(!!route.query.expired)
const pwInput = ref(null), userInput = ref(null)
const isDark = computed(() => theme.value === 'dark')
const year = new Date().getFullYear()

onMounted(() => {
  clearMark()   // 回到登录页 = 本机不再算「登录着」，之后未登录不再提示过期
  // 只在桌面（精确指针 + 宽屏）自动聚焦用户名；手机上自动聚焦会立刻弹键盘、挡住半屏
  if (matchMedia('(pointer:fine) and (min-width:768px)').matches) {
    const el = userInput.value?.$el ?? userInput.value
    el?.focus?.()
  }
})

async function submit() {
  if (busy.value) return
  if (!username.value.trim() || !password.value) { err.value = '请输入用户名和密码。'; return }
  busy.value = true; err.value = ''
  const e = await login(username.value.trim(), password.value)
  busy.value = false
  if (e) {
    err.value = e === '用户名或密码错误' ? '用户名或密码不正确，请检查后重试。' : e
    expired.value = false
    await nextTick()
    const el = pwInput.value?.$el ?? pwInput.value
    el?.focus?.()
    return
  }
  markLogin(keep.value)
  const r = typeof route.query.redirect === 'string' && route.query.redirect.startsWith('/') ? route.query.redirect : '/'   // 守卫按 /api/admin/me 改写成落地页
  router.replace(r)
}
</script>

<template>
  <div :class="{ 'al-dark': isDark }" class="ui-scope al-shell min-h-dvh bg-background text-foreground" :style="{ colorScheme: isDark ? 'dark' : 'light' }">
    <svg width="0" height="0" class="absolute" aria-hidden="true">
      <filter id="al-duo-light" color-interpolation-filters="sRGB"><feColorMatrix type="saturate" values="0" />
        <feComponentTransfer><feFuncR type="table" tableValues="0.063 1" /><feFuncG type="table" tableValues="0.333 1" /><feFuncB type="table" tableValues="0.416 1" /></feComponentTransfer></filter>
      <filter id="al-duo-dark" color-interpolation-filters="sRGB"><feColorMatrix type="saturate" values="0" />
        <feComponentTransfer><feFuncR type="table" tableValues="0.05 0.5" /><feFuncG type="table" tableValues="0.075 0.76" /><feFuncB type="table" tableValues="0.085 0.82" /></feComponentTransfer></filter>
    </svg>

    <section class="al-stage bg-sidebar">
      <div class="al-bar">
        <div class="flex items-center gap-2.5">
          <img v-if="!isDark" :src="logo" alt="" class="size-7">
          <img v-else :src="logoRev" alt="" class="size-7">
          <span class="text-[17px] font-semibold tracking-[.02em]">刻度云</span>
          <span class="border-l border-border pl-2.5 text-sm leading-none text-muted-foreground">管理平台</span>
        </div>
        <div class="al-m-only"><ThemeSeg /></div>
      </div>
      <p class="al-line text-[15px] text-muted-foreground"><b class="text-primary">让每一度电都算得清</b><span>项目、账号与设备在这里管理。</span></p>
      <div class="al-scene" aria-hidden="true">
        <img v-if="!isDark" class="al-p-light" src="/login-poster-light.webp" srcset="/login-poster-light.webp 1x, /login-poster-light@2x.webp 2x" width="1280" height="737" alt="" decoding="async" fetchpriority="high">
        <img v-else class="al-p-dark" src="/login-poster-dark.webp" srcset="/login-poster-dark.webp 1x, /login-poster-dark@2x.webp 2x" width="1280" height="737" alt="" decoding="async">
      </div>
    </section>

    <section class="al-panel border-border bg-card text-card-foreground">
      <div class="al-top"><ThemeSeg /></div>
      <main class="al-main">
        <form class="w-full" novalidate @submit.prevent="submit">
          <h1 class="text-[22px] font-semibold leading-[1.3] tracking-[.01em]">登录管理平台</h1>
          <p class="mt-1.5 text-sm text-muted-foreground">与看板同一账号，登录后按角色显示功能。</p>

          <div v-if="expired" class="mt-[18px] flex items-start gap-2.5 rounded-lg border border-warning/30 bg-warning/[.07] px-3 py-2.5 text-[13.5px] leading-normal text-warning-ink" role="status">
            <ClockAlert class="mt-0.5 size-4 shrink-0" />
            <div><b class="block font-semibold">登录已过期，请重新登录</b><span class="text-muted-foreground">为保护账号安全，长时间未操作会自动退出。</span></div>
          </div>

          <div class="mt-[22px] flex flex-col gap-1.5">
            <label for="u" class="text-[13.5px] font-medium">用户名</label>
            <Input id="u" ref="userInput" v-model="username" class="al-input" autocomplete="username" spellcheck="false" autocapitalize="off"
                   :disabled="busy" :aria-invalid="!!err || undefined" aria-describedby="al-err" />
          </div>
          <div class="mt-[18px] flex flex-col gap-1.5">
            <label for="p" class="text-[13.5px] font-medium">密码</label>
            <div class="relative">
              <Input id="p" ref="pwInput" v-model="password" class="al-input pr-[46px]" :class="{ 'al-pw': !showPw }" :type="showPw ? 'text' : 'password'" autocomplete="current-password"
                     :disabled="busy" :aria-invalid="!!err || undefined" aria-describedby="al-err" />
              <button type="button" class="absolute right-0.5 top-0.5 flex size-10 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
                      :aria-label="showPw ? '隐藏密码' : '显示密码'" :aria-pressed="showPw" @click="showPw = !showPw">
                <EyeOff v-if="showPw" class="size-4" /><Eye v-else class="size-4" />
              </button>
            </div>
            <p v-if="err" id="al-err" class="flex items-center gap-1.5 text-[13px] leading-snug text-destructive" role="alert"><CircleAlert class="size-3.5 shrink-0" />{{ err }}</p>
          </div>

          <label class="mt-3.5 inline-flex cursor-pointer items-center gap-2 text-[13.5px]">
            <input v-model="keep" type="checkbox" class="al-check m-0 size-4"> 在此设备上保持登录
          </label>

          <Button type="submit" class="al-submit mt-[22px] h-11 w-full rounded-lg text-[15px] font-semibold" :aria-busy="busy">
            <span v-if="busy" class="al-ticks" aria-hidden="true"><i /><i /><i /><i /><i /></span>{{ busy ? '登录中…' : '登录' }}
          </Button>
          <p class="mt-3 text-[13px] text-muted-foreground">忘记密码？请联系为你开通账号的管理员。</p>
        </form>
      </main>
      <footer class="al-foot text-[13.5px] text-muted-foreground">
        <span>只看现场数据？<a :href="DASHBOARD_URL" class="al-link inline-flex items-center gap-1 rounded font-medium text-primary underline-offset-[3px] hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring">打开看板<ArrowUpRight class="size-3.5" /></a></span>
        <span class="text-xs">© {{ year }} 刻度云</span>
      </footer>
    </section>
  </div>
</template>

<script>
import { h } from 'vue'
// 深浅色分段切换（与看板同款）：写同一个 newco.theme 偏好
const ThemeSeg = {
  setup() {
    return () => h('div', { class: 'al-seg inline-flex rounded-lg border border-border bg-background p-0.5', role: 'group', 'aria-label': '主题' },
      [['light', Sun, '浅色'], ['dark', Moon, '深色']].map(([v, I, t]) => h('button', {
        type: 'button', 'aria-pressed': theme.value === v, onClick: () => setThemePref(v),
        class: 'inline-flex items-center gap-[5px] rounded-md px-[9px] text-xs text-muted-foreground aria-pressed:bg-muted aria-pressed:font-medium aria-pressed:text-foreground focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring',
      }, [h(I, { class: 'size-[13px]' }), t])))
  },
}
</script>

<style scoped>
.al-shell{display:grid;grid-template-columns:1fr 480px;font-variant-numeric:tabular-nums}
.al-stage{position:relative;display:flex;flex-direction:column;padding:28px 40px 32px;overflow:hidden}
.al-bar,.al-line{position:relative;z-index:1}
/* 标语跟看板一致：品牌深青、字距放开；左上，和右下的站房形成一条对角线 */
.al-line{margin-top:12vh}
.al-line b{display:block;font-size:30px;line-height:1.3;font-weight:600;letter-spacing:.08em;margin-bottom:8px}
.al-scene{position:absolute;right:-3%;bottom:-2%;width:min(80%,960px);pointer-events:none}
.al-scene img{display:block;width:100%;height:auto}
.al-p-light{filter:url(#al-duo-light);mix-blend-mode:multiply;opacity:.9}
.al-p-dark{filter:url(#al-duo-dark)}

.al-panel{display:grid;grid-template-rows:auto 1fr auto;padding:24px 48px 28px;border-left-width:1px}
.al-top{display:flex;justify-content:flex-end}
/* 表单顶端固定，不随报错 / 过期提示出现而上下跳 */
.al-main{display:flex;align-items:flex-start;padding-top:max(48px,calc(50dvh - 300px))}
.al-foot{display:flex;justify-content:space-between;align-items:center;gap:12px}
.al-m-only{display:none}
.al-seg :deep(button){height:26px}

/* 输入框：比通用 Input 高、边框更实（登录页是唯一的主操作） */
.al-input{height:44px;padding-left:12px;font-size:15px;border-color:color-mix(in srgb,var(--ui-muted-foreground) 70%,transparent);background:var(--ui-background);box-shadow:none}
/* 深色下边框再亮一点（Fable 建议）：低对比屏上也能看清框 */
.al-dark .al-input:not([aria-invalid="true"]):not(:focus-visible){border-color:color-mix(in srgb,var(--ui-muted-foreground) 88%,transparent)}
.al-input:focus-visible{border-color:var(--ui-ring);box-shadow:0 0 0 3px color-mix(in srgb,var(--ui-ring) 22%,transparent)}
.al-input[aria-invalid="true"]{border-color:var(--ui-destructive)}
.al-input[aria-invalid="true"]:focus-visible{box-shadow:0 0 0 3px color-mix(in srgb,var(--ui-destructive) 18%,transparent)}
.al-input:disabled{opacity:.6;background:var(--ui-muted)}
/* 密码圆点：PingFang 的圆点字形太宽，换系统西文字体 */
.al-pw{font-family:-apple-system,"Segoe UI",system-ui,sans-serif;letter-spacing:.12em}
.al-link{color:var(--ui-primary)}   /* admin.css 的 a{color:inherit} 不在层里，会压过 text-primary */
.al-check{appearance:auto;-webkit-appearance:checkbox;accent-color:var(--ui-primary)}
.al-submit{letter-spacing:.08em;gap:10px}
.al-submit[aria-busy="true"]{cursor:progress;letter-spacing:.02em}

/* 登录中：五根刻度依次点亮（品牌的「刻度」，不用通用转圈） */
.al-ticks{display:inline-flex;align-items:flex-end;gap:3px;height:14px}
.al-ticks i{display:block;width:2px;height:11px;border-radius:1px;background:currentColor;opacity:.3}
@media (prefers-reduced-motion:no-preference){
  .al-ticks i{animation:al-tick 1s steps(1) infinite}
  .al-ticks i:nth-child(2){animation-delay:.2s}
  .al-ticks i:nth-child(3){animation-delay:.4s}
  .al-ticks i:nth-child(4){animation-delay:.6s}
  .al-ticks i:nth-child(5){animation-delay:.8s}
}
@keyframes al-tick{0%{opacity:1}20%{opacity:.35}}

@media (max-width:1023px){.al-shell{grid-template-columns:1fr 420px}.al-panel{padding:24px 32px}}
@media (max-width:767px){
  .al-shell{grid-template-columns:1fr;grid-template-rows:auto 1fr}
  .al-stage{height:150px;padding:12px 20px 14px;justify-content:space-between}
  .al-bar{display:flex;align-items:center;justify-content:space-between;background:var(--ui-sidebar);margin:-12px -20px 0;padding:12px 20px 8px}
  .al-m-only{display:block}
  .al-top{display:none}
  .al-seg :deep(button){height:34px;padding:0 11px;font-size:13px}
  .al-scene{width:330px;right:-70px;bottom:-26px;-webkit-mask-image:linear-gradient(90deg,transparent,#000 40%);mask-image:linear-gradient(90deg,transparent,#000 40%)}
  .al-line{margin-top:0}
  .al-line b{font-size:20px;margin:0;letter-spacing:.06em}
  .al-line span{display:none}
  .al-panel{border-left-width:0;border-top-width:1px;padding:24px 20px 20px}
  .al-main{padding-top:0}
  .al-foot{flex-direction:column;align-items:flex-start;margin-top:28px}
}
@media (max-width:767px) and (max-height:640px){.al-stage{height:auto}.al-scene,.al-line{display:none}}
</style>
