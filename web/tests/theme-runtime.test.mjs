// theme.js 运行时：菜单「跟随系统」提示用 autoTheme（matchMedia 实时结果 + 浅色变体），不受当前手动选择影响（PR #5 的 bug）
import test from 'node:test'
import assert from 'node:assert/strict'

const store = new Map([['newco.theme', 'light']])
let listener = null
const mq = { matches: true, addEventListener: (_, f) => { listener = f } }
globalThis.window = { matchMedia: () => mq }
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) }
globalThis.document = { documentElement: { dataset: {} }, createElement: () => ({}) }
const T = await import('../src/theme.js')

test('手动浅色 + 系统深色：当前浅色，但「跟随系统」提示是深色', () => {
  assert.equal(T.theme.value, 'light')
  assert.equal(T.autoTheme.value, 'dark')
})
test('系统变浅 → 提示跟着变成浅色变体（默认暖色），并监听变化', () => {
  listener({ matches: false })
  assert.equal(T.autoTheme.value, 'warm')
  T.setLightVariant('light')
  assert.equal(T.autoTheme.value, 'light')
  assert.equal(store.get('newco.theme.light'), 'light')
  T.setLightVariant('warm')
  assert.equal(store.has('newco.theme.light'), false)
})
test('选「跟随系统」后实际主题 = 提示', async () => {
  T.setThemePref('auto')
  assert.equal(T.theme.value, T.autoTheme.value)
  listener({ matches: true })
  assert.equal(T.theme.value, 'dark')
  await new Promise((r) => setTimeout(r))   // watch(theme) 异步写 data-theme
  assert.equal(document.documentElement.dataset.theme, 'dark')
})
