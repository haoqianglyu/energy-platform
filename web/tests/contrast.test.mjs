// 三套主题（浅色 / 暖色 / 深色）的 token 对比度不得低于 WCAG AA（规则见 scripts/contrast.mjs）
import test from 'node:test'
import assert from 'node:assert/strict'
import { check, THEMES } from '../scripts/contrast.mjs'

test('三套主题都解析到了 token', () => {
  for (const t of Object.values(THEMES)) assert.ok(t.background && t.foreground && t.primary)
  assert.equal(THEMES.warm.background, '#f4f0e8')
})

test('前景 / 背景对比度全部达到 AA', () => {
  const bad = check().filter((x) => x.fail).map((x) => `${x.theme} ${x.fg}/${x.bg} ${Number.isNaN(x.r) ? x.why : x.r.toFixed(2)} < ${x.min}`)
  assert.deepEqual(bad, [])
})
