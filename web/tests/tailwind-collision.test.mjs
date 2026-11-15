// 守护测试：老样式（全局、不在 CSS 层里）的 class 名不能和 shadcn 组件 / /dev/ui 用到的 Tailwind 工具类同名。
// 原因：老样式优先级高于 Tailwind（见 src/styles/tailwind.css），同名时会把组件样式盖掉
// （例：base.css 的 .grid 曾把 CardHeader / DialogContent 的 `grid` 变成两栏，已改名 .ov-grid）。
// 只看非 scoped 的样式（styles/*.css 和没有 scoped 的 <style>），scoped 样式带 data-v 属性，不会撞。
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { compile } from '@tailwindcss/node'
import { Scanner } from '@tailwindcss/oxide'

const SRC = new URL('../src/', import.meta.url).pathname
const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]))
const files = walk(SRC)
const isTw = (f) => f.includes('/components/ui/') || f.includes('/views/dev/')

// Tailwind 侧：用 Tailwind 自己的编译器 + 扫描器（同 @tailwindcss/vite 的流程）拿到 tailwind.css 的 @source 里出现的候选词
async function twCandidates() {
  const base = join(SRC, 'styles')
  const compiled = await compile(readFileSync(join(base, 'tailwind.css'), 'utf8'), { base, onDependency() {} })
  return { compiled, candidates: new Set(new Scanner({ sources: compiled.sources }).scan()) }
}

// 老样式侧：全局 class 选择器
function legacyClasses() {
  const out = new Map()
  const add = (css, f) => {
    css = css.replace(/\/\*[\s\S]*?\*\//g, '').replace(/url\([^)]*\)/g, '').replace(/\{[^{}]*\}/g, '{}')
    for (const m of css.matchAll(/\.(-?[a-zA-Z_][a-zA-Z0-9_-]*)/g)) out.set(m[1], f)
  }
  for (const f of files) {
    if (isTw(f) || f.endsWith('tailwind.css')) continue
    if (f.endsWith('.css')) add(readFileSync(f, 'utf8'), f)
    if (f.endsWith('.vue')) for (const m of readFileSync(f, 'utf8').matchAll(/<style(?![^>]*\bscoped)[^>]*>([\s\S]*?)<\/style>/g)) add(m[1], f)
  }
  return out
}

test('legacy global class names do not shadow Tailwind utilities used by shadcn components', async () => {
  const { compiled, candidates } = await twCandidates()
  assert.ok(candidates.has('inline-flex'), 'scanner should see components/ui')
  // 元素上的 class 必须和老选择器完全同名才会撞（md:grid 生成的是 .md\:grid，不撞），所以只看不带变体的候选词
  const same = [...legacyClasses()].filter(([c]) => candidates.has(c))
  const css = compiled.build(same.map(([c]) => c))
  const hits = same.filter(([c]) => new RegExp(`\\.${c.replace(/[-]/g, '\\-')}(?![\\w-])`).test(css)).map(([c, f]) => `.${c} (${f.replace(SRC, 'src/')})`)
  assert.deepEqual(hits, [])
})
