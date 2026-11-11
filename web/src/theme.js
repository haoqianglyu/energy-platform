// 主题：'auto'（跟随系统，默认）| 'light' | 'dark'。手动选择存 localStorage。
import { ref, computed } from 'vue'

const KEY = 'newco.theme'
const mq = window.matchMedia('(prefers-color-scheme: dark)')
const read = () => { try { const v = localStorage.getItem(KEY); return v === 'light' || v === 'dark' ? v : 'auto' } catch { return 'auto' } }

export const themePref = ref(read())
const systemDark = ref(mq.matches)
mq.addEventListener('change', (e) => { systemDark.value = e.matches; apply() })

export const theme = computed(() => (themePref.value === 'auto' ? (systemDark.value ? 'dark' : 'light') : themePref.value))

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
