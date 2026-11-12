// 主题：'auto'（跟随系统，默认）| 'light' | 'dark'。手动选择存 localStorage。
import { ref, computed, watch } from 'vue'

const KEY = 'newco.theme'
const mq = window.matchMedia('(prefers-color-scheme: dark)')
const read = () => { try { const v = localStorage.getItem(KEY); return v === 'light' || v === 'dark' ? v : 'auto' } catch { return 'auto' } }

export const themePref = ref(read())
const systemDark = ref(mq.matches)
mq.addEventListener('change', (e) => { systemDark.value = e.matches; apply() })

// 展示模式锁定深色：forced 优先于用户偏好，但不改写偏好（退出展示模式后恢复）
const forced = ref(null)
export const theme = computed(() => forced.value || (themePref.value === 'auto' ? (systemDark.value ? 'dark' : 'light') : themePref.value))
export function forceTheme(v) { forced.value = v || null }
watch(theme, () => apply())

function apply() {
  document.documentElement.dataset.theme = theme.value
}

export function setThemePref(v) {
  themePref.value = v
  try { v === 'auto' ? localStorage.removeItem(KEY) : localStorage.setItem(KEY, v) } catch { /* 隐私模式 */ }
  apply()
}

// 按钮：跟随系统 → 浅色 → 深色 → 跟随系统
export function cycleTheme() {
  setThemePref({ auto: 'light', light: 'dark', dark: 'auto' }[themePref.value])
}

apply()
