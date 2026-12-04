// 抽屉（Sheet）等 @animate-ui 动画层只能有一套动画：motion-v 用 WAAPI 驱动 transform / opacity。
// 同一个元素上再挂 Tailwind 的 duration-* / transition-* / animate-*（transition-property 默认是 all），
// Safari（WebKit）在 motion 动画结束提交样式时会用 CSS 过渡从屏外再滑一遍，看起来「弹两次」（12-04 彩排发现）。
import { test, expect, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { Sheet, SheetContent, SheetTitle, SheetDescription } from '@/components/ui/sheet'
import { Dialog, DialogContent, DialogTitle, DialogDescription } from '@/components/ui/dialog'

let w, animate
// happy-dom 的 Animation.cancel 会抛未处理的 AbortError，同 alarm-actions / p6：让 motion 走 JS 动画
beforeEach(() => { animate = Element.prototype.animate; Element.prototype.animate = undefined })
afterEach(() => { w?.unmount(); w = null; document.body.innerHTML = ''; Element.prototype.animate = animate })
const CSS_MOTION = /(^|:)(duration|transition|animate|ease|delay|fade|zoom|slide|spin)(-|$)/
const bad = (el) => [...el.classList].filter((c) => CSS_MOTION.test(c))
const settle = async () => { for (let i = 0; i < 3; i++) { await flushPromises(); await nextTick() } }

test.each(['right', 'left', 'top', 'bottom'])('Sheet 内容层和遮罩（side=%s）没有 CSS 过渡 / 动画类，只靠 motion 入场一次', async (side) => {
  w = mount({ render: () => h(Sheet, { open: true }, () => h(SheetContent, { side }, () => [h(SheetTitle, () => '标题'), h(SheetDescription, () => '说明')])) }, { attachTo: document.body })
  await settle()
  for (const s of ['[data-slot=sheet-content]', '[data-slot=sheet-overlay]']) {
    const el = document.querySelector(s)
    expect(el, s).toBeTruthy()
    expect(bad(el), s).toEqual([])
  }
})

test('Dialog 内容层和遮罩没有 CSS 过渡 / 动画类', async () => {
  w = mount({ render: () => h(Dialog, { open: true }, () => h(DialogContent, null, () => [h(DialogTitle, () => '标题'), h(DialogDescription, () => '说明')])) }, { attachTo: document.body })
  await settle()
  const content = document.querySelector('[role=dialog]')
  expect(content).toBeTruthy()
  expect(bad(content)).toEqual([])
  const overlay = content.previousElementSibling
  if (overlay) expect(bad(overlay)).toEqual([])
})

// 调用方传给 motion 层的 class 也会合到同一个元素上：静态扫一遍所有 .vue 里这些组件标签上的 class
const SRC = resolve(process.cwd(), 'src') + '/'   // vitest 从 web/ 跑（happy-dom 下 import.meta.url 不是文件路径）
const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]))
const MOTION_TAGS = ['SheetContent', 'SheetOverlay', 'DialogContent', 'DialogScrollContent', 'DialogOverlay', 'CollapsibleContent', 'TabsContent', 'TooltipContent']
// 取标签文本：从 <Tag 到引号外的第一个 >（class 里的 [&>button] 不截断）
function tagText(s, i) {
  let q = null
  for (let j = i; j < s.length; j++) { const c = s[j]; if (q) { if (c === q) q = null } else if (c === '"' || c === "'" || c === '`') q = c; else if (c === '>') return s.slice(i, j) }
  return s.slice(i)
}
// 包装层自己（ui/sheet、ui/dialog 等）由上面的挂载用例管；ui/ 下其它调用方（如 ui/sidebar）也要扫
const WRAPPERS = ['/components/ui/sheet/', '/components/ui/dialog/', '/components/ui/collapsible/', '/components/ui/tabs/', '/components/ui/tooltip/']
test('调用方没有往 @animate-ui 动画层上加 CSS 过渡 / 动画类', () => {
  const hits = []
  for (const f of walk(SRC).filter((f) => f.endsWith('.vue') && !WRAPPERS.some((d) => f.includes(d)))) {
    const s = readFileSync(f, 'utf8')
    for (const m of s.matchAll(new RegExp(`<(${MOTION_TAGS.join('|')})\\b`, 'g'))) {
      for (const tok of tagText(s, m.index).split(/[\s'"`,()]+/)) if (CSS_MOTION.test(tok)) hits.push(`${f.slice(SRC.length)} <${m[1]}> ${tok}`)
    }
  }
  expect(hits).toEqual([])
})

test('静态扫描本身：class 里带 > 也扫得到后面的类', () => {
  const s = '<SheetContent class="[&>button]:hidden data-[state=open]:duration-500">'
  expect(tagText(s, 0).split(/[\s'"`,()]+/).filter((t) => CSS_MOTION.test(t))).toEqual(['data-[state=open]:duration-500'])
})
