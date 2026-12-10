// 组态孪生图 PR-6（计划 §6.4 末段「待核实」）：管理平台里画看板的孪生组件，看板 token 由 src/admin/twin-host.css 在 .twin-host 里补。
// ① 孪生组件（components/twin、twin/）用到的每个 CSS 变量，在管理平台都有定义（twin-host.css / chart-tokens.css / nodes.css / tailwind.css 的 --ui-*）；
// ② 物理量色、卸载色、选中色和看板 themes.css 三套主题同值（改一边漏另一边会失败）。
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'

const SRC = new URL('../src/', import.meta.url).pathname
const read = (p) => readFileSync(join(SRC, p), 'utf8')
const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]))
const host = read('admin/twin-host.css'), themes = read('styles/themes.css')
const defined = (css) => new Set([...css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]))
// 选择器块（不嵌套）里的变量：{ 选择器: { 变量: 值 } }
const blocks = (css) => [...css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, sel, body]) => [sel.trim(),
  Object.fromEntries([...body.matchAll(/(--[\w-]+)\s*:\s*([^;]+)/g)].map(([, k, v]) => [k, v.trim()]))])
const themeVars = (css, theme) => Object.assign({}, ...blocks(css).filter(([s]) => s.startsWith(':root') && s.includes(theme) && !s.includes(' ')).map(([, v]) => v))

test('孪生组件用到的 CSS 变量在管理平台都有定义', () => {
  const have = new Set([...defined(host), ...defined(read('styles/chart-tokens.css')), ...defined(read('components/twin/nodes/nodes.css')), ...defined(read('styles/tailwind.css'))])
  const used = new Set()
  for (const f of [...walk(join(SRC, 'components/twin')), ...walk(join(SRC, 'twin'))]) {
    for (const m of readFileSync(f, 'utf8').matchAll(/var\((--[\w-]+)(\s*,)?/g)) if (!m[2]) used.add(m[1])   // 带缺省值的 var(--x, …) 不算
  }
  const local = new Set(['--glow'])   // 组件在元素上自己设的（:style）
  const missing = [...used].filter((v) => !have.has(v) && !local.has(v))
  assert.deepEqual(missing, [], `管理平台缺这些变量（加进 src/admin/twin-host.css）：${missing.join(' ')}`)
})

test('物理量色 / 卸载色 / 选中色和看板 themes.css 同值', () => {
  for (const t of ['dark', 'light', 'warm']) {
    const board = themeVars(themes, `[data-theme="${t}"]`)   // 暖色 = 浅色那块 + 暖色自己那块（文件里在后，覆盖前面）
    const mine = Object.fromEntries(blocks(host).filter(([s]) => s === `:root[data-theme="${t}"] .twin-host`).flatMap(([, v]) => Object.entries(v)))
    assert.ok(Object.keys(mine).length >= 6, `${t} 主题在 twin-host.css 里没有块`)
    for (const [k, v] of Object.entries(mine)) assert.equal(v.replace(/\s/g, ''), (board[k] || '').replace(/\s/g, ''), `${t} ${k}`)
  }
})
