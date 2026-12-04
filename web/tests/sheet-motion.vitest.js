// 抽屉（Sheet）只能有一套入场动画：motion-v（@animate-ui）用 WAAPI 驱动 transform / opacity。
// 内容层上再挂 Tailwind 的 duration-* / transition-* / animate-*，transition-property 默认是 all，
// Safari（WebKit）在 motion 动画结束提交样式时会用 CSS 过渡从屏外再滑一遍，看起来「弹两次」（12-04 彩排发现）。
import { test, expect, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { Sheet, SheetContent, SheetTitle, SheetDescription } from '@/components/ui/sheet'

let w, animate
// happy-dom 的 Animation.cancel 会抛未处理的 AbortError，同 alarm-actions / p6：让 motion 走 JS 动画
beforeEach(() => { animate = Element.prototype.animate; Element.prototype.animate = undefined })
afterEach(() => { w?.unmount(); w = null; document.body.innerHTML = ''; Element.prototype.animate = animate })
const CSS_MOTION = /(^|:)(duration|transition|animate|ease|delay)(-|$)/

test.each(['right', 'left', 'top', 'bottom'])('Sheet 内容层（side=%s）没有 CSS 过渡 / 动画类，只靠 motion 入场一次', async (side) => {
  w = mount({ render: () => h(Sheet, { open: true }, () => h(SheetContent, { side, 'data-testid': 'sc' }, () => [h(SheetTitle, () => '标题'), h(SheetDescription, () => '说明')])) }, { attachTo: document.body })
  for (let i = 0; i < 3; i++) { await flushPromises(); await nextTick() }
  const el = document.querySelector('[data-slot=sheet-content]')
  expect(el).toBeTruthy()
  const bad = [...el.classList].filter((c) => CSS_MOTION.test(c))
  expect(bad).toEqual([])
})
