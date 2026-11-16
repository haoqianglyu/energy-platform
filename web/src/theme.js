// 主题：'auto'（跟随系统，默认）| 'light' | 'dark'。手动选择存 localStorage。
import { ref, computed, watch } from 'vue'

const KEY = 'newco.theme'
const mq = window.matchMedia('(prefers-color-scheme: dark)')
const read = () => { try { const v = localStorage.getItem(KEY); return v === 'light' || v === 'dark' ? v : 'auto' } catch { return 'auto' } }

// 三档选项（顶栏菜单、登录页分段按钮共用）；默认跟随系统，已存的浅色 / 深色照旧生效
export const THEME_OPTIONS = [{ value: 'light', label: '浅色' }, { value: 'dark', label: '深色' }, { value: 'auto', label: '跟随系统' }]

export const themePref = ref(read())
const systemDark = ref(mq.matches)
// 跟随系统时实时切换：systemDark 变 → theme 变 → 所有 watch(theme) 的图表 / 3D 重绘
mq.addEventListener('change', (e) => { systemDark.value = e.matches })

// 展示模式锁定深色：forced 优先于用户偏好，但不改写偏好（退出展示模式后恢复）
const forced = ref(null)
export const theme = computed(() => forced.value || (themePref.value === 'auto' ? (systemDark.value ? 'dark' : 'light') : themePref.value))
export function forceTheme(v) { forced.value = v || null }
watch(theme, () => apply())

function apply() {
  document.documentElement.dataset.theme = theme.value
}

export function setThemePref(v) {
  if (!THEME_OPTIONS.some((o) => o.value === v)) return
  themePref.value = v
  try { v === 'auto' ? localStorage.removeItem(KEY) : localStorage.setItem(KEY, v) } catch { /* 隐私模式 */ }
  apply()
}

apply()
