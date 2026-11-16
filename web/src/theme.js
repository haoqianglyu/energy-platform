// 主题偏好：'light'（浅色，冷白）| 'warm'（暖色，暖纸）| 'dark'（深色）| 'auto'（跟随系统，默认）。手动选择存 localStorage。
// 跟随系统：系统深色 → 深色；系统浅色 → 「浅色变体」（暖色 / 浅色，默认暖色，单独存一个键）。
// index.html / admin.html 的首帧脚本按同样的规则先写好 data-theme，避免闪烁；两处规则改了要一起改。
import { ref, computed, watch } from 'vue'

const KEY = 'newco.theme'
const LIGHT_KEY = 'newco.theme.light'
const mq = window.matchMedia('(prefers-color-scheme: dark)')
const get = (k) => { try { return localStorage.getItem(k) } catch { return null } }
const set = (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v) } catch { /* 隐私模式 */ } }

// 四档选项（顶栏菜单、登录页分段按钮共用）；已存的浅色 / 深色照旧生效
export const THEME_OPTIONS = [{ value: 'light', label: '浅色' }, { value: 'warm', label: '暖色' }, { value: 'dark', label: '深色' }, { value: 'auto', label: '跟随系统' }]
// 跟随系统且系统为浅色时用哪一套浅色
export const LIGHT_VARIANTS = [{ value: 'warm', label: '暖色' }, { value: 'light', label: '浅色' }]

const readPref = () => { const v = get(KEY); return v === 'light' || v === 'warm' || v === 'dark' ? v : 'auto' }
const readLight = () => (get(LIGHT_KEY) === 'light' ? 'light' : 'warm')

export const themePref = ref(readPref())
export const lightVariant = ref(readLight())
const systemDark = ref(mq.matches)
// 跟随系统时实时切换：systemDark 变 → theme 变 → 所有 watch(theme) 的图表 / 3D 重绘
mq.addEventListener('change', (e) => { systemDark.value = e.matches })

// 展示模式锁定深色：forced 优先于用户偏好，但不改写偏好（退出展示模式后恢复）
const forced = ref(null)
// 跟随系统时实际会用的主题（菜单「跟随系统」右侧的提示用它，不能用当前主题：手动选了浅色时系统可能是深色）
export const autoTheme = computed(() => (systemDark.value ? 'dark' : lightVariant.value))
export const theme = computed(() => forced.value || (themePref.value === 'auto' ? autoTheme.value : themePref.value))
export function forceTheme(v) { forced.value = v || null }
watch(theme, () => apply())

function apply() {
  document.documentElement.dataset.theme = theme.value
}

export function setThemePref(v) {
  if (!THEME_OPTIONS.some((o) => o.value === v)) return
  themePref.value = v
  set(KEY, v === 'auto' ? null : v)
  apply()
}

export function setLightVariant(v) {
  if (!LIGHT_VARIANTS.some((o) => o.value === v)) return
  lightVariant.value = v
  set(LIGHT_KEY, v === 'warm' ? null : v)
  apply()
}

apply()
