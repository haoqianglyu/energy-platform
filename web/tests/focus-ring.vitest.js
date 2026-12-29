// 聚焦只画一圈框（强哥 12/29）：全站默认的 :focus-visible 必须待在 CSS 层里。
// 放在层外，它压过工具类 outline-none，自己画了聚焦样式的控件（问 AI 输入框、各弹窗的备注框）就叠成两圈。
import { test, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const css = readFileSync(resolve(__dirname, '../src/styles/base.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')

test('默认聚焦框还在，而且在 legacy 层里', () => {
  const at = css.indexOf(':focus-visible:where(')
  expect(at).toBeGreaterThan(-1)
  const open = css.lastIndexOf('@layer legacy{', at)
  expect(open).toBeGreaterThan(-1)
  let depth = 0
  for (const c of css.slice(open, at)) depth += c === '{' ? 1 : c === '}' ? -1 : 0
  expect(depth).toBe(1)
})

test('系统高对比度下，默认框留在层外，谁也压不掉', () => {
  const at = css.indexOf('@media (forced-colors:active){:focus-visible:where(')
  expect(at).toBeGreaterThan(-1)
  const before = css.slice(0, at)
  expect(before.split('{').length).toBe(before.split('}').length)
})
