// 总览页头的站点编码（规划条目 22）：平时不显示，鼠标悬停 / 点一下才出；手机没有悬停，点一下出、点别处收。
import { test, expect, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import SiteCode from '../src/components/kd/SiteCode.vue'

const CODE = 'st-7k2m9q4d'
const settle = async () => { for (let i = 0; i < 4; i++) { await flushPromises(); await nextTick() } }
const pop = () => document.querySelector('[data-testid=site-code-pop]')
const btn = () => document.querySelector('[data-testid=site-code]')
const ptr = async (type, pointerType) => { const e = new Event(type, { bubbles: type !== 'pointerenter' && type !== 'pointerleave' }); e.pointerType = pointerType; btn().dispatchEvent(e); await settle() }
const esc = async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); await settle() }
const click = async (el = btn()) => { el.dispatchEvent(new MouseEvent('click', { bubbles: true, button: 0 })); await settle() }
let w
const setup = async (code = CODE) => { w = mount(SiteCode, { props: { code }, attachTo: document.body }); await settle() }
afterEach(() => { w?.unmount(); document.body.innerHTML = '' })

// 钉：页头平时不出现站码这几个字（只在按钮的无障碍名称里）。把徽标改回直接显示 → 红。
test('平时不显示站码，读屏能读到', async () => {
  await setup()
  expect(document.body.textContent).not.toContain(CODE)
  expect(pop()).toBeNull()
  expect(btn().getAttribute('aria-label')).toBe(`站点编码 ${CODE}`)
})

// 钉：手机上的等价做法 = 点一下弹出、再点一下收起（触屏的 pointerenter 不算悬停）。去掉点击开合 → 手机上看不到站码。
test('触屏：点一下显示，再点一下收起', async () => {
  await setup()
  await ptr('pointerenter', 'touch')
  expect(pop()).toBeNull()
  await click()
  expect(pop().textContent).toContain(CODE)
  await click()
  expect(pop()).toBeNull()
})

// 钉：电脑上悬停就显示、移开就收起。去掉 pointerenter / pointerleave → 红。
test('鼠标：悬停显示，移开收起', async () => {
  await setup()
  await ptr('pointerenter', 'mouse')
  expect(pop().textContent).toContain(CODE)
  await ptr('pointerleave', 'mouse')
  expect(pop()).toBeNull()
})

// 钉：悬停着点一下是固定（移开不收，好去选中复制），再点一下才收。去掉 pinned → 悬停时点击会把浮层关掉。
test('鼠标：悬停时点一下固定，再点一下收起', async () => {
  await setup()
  await ptr('pointerenter', 'mouse')
  await click()
  await ptr('pointerleave', 'mouse')
  expect(pop().textContent).toContain(CODE)
  await ptr('pointerenter', 'mouse')
  await click()
  expect(pop()).toBeNull()
})

// 钉：悬停弹出后按一下 Esc 就收，之后移开 / 再点也不会把它当成「已固定」。去掉 onEsc → 第一下 Esc 被当成固定，浮层不收。
test('鼠标：悬停后按 Esc 一下就收', async () => {
  await setup()
  await ptr('pointerenter', 'mouse')
  expect(pop().textContent).toContain(CODE)
  await esc()
  expect(pop()).toBeNull()
  await ptr('pointerleave', 'mouse')
  expect(pop()).toBeNull()
  await ptr('pointerenter', 'mouse')   // 移开再移回来照常弹，没有卡在「固定」状态
  expect(pop().textContent).toContain(CODE)
  await ptr('pointerleave', 'mouse')
  expect(pop()).toBeNull()
})

// 钉：键盘能用——它是原生 button（回车 / 空格由浏览器变成 click，这里直接发 click），开着时焦点留在按钮上，Esc 收起。
// 把触发器换成不是 button 的元素、或去掉 open-auto-focus.prevent → 红。
test('键盘：聚焦后回车 / 空格打开，Esc 关闭', async () => {
  await setup()
  expect(btn().tagName).toBe('BUTTON')
  expect(btn().getAttribute('type')).toBe('button')
  btn().focus()
  await click()
  expect(pop().textContent).toContain(CODE)
  expect(document.activeElement).toBe(btn())
  await esc()
  expect(pop()).toBeNull()
})

// 钉：点别处收起（手机上唯一的收起办法之一）。把 Popover 换成不认外部点击的写法 → 红。
test('触屏：点别处收起', async () => {
  await setup()
  const other = document.createElement('p'); other.textContent = '别处'; document.body.appendChild(other)
  await click()
  expect(pop().textContent).toContain(CODE)
  await new Promise((r) => setTimeout(r, 20))   // 外部点击的监听是打开后下一拍才挂上的
  other.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, button: 0 })); await settle()
  expect(pop()).toBeNull()
})

// 钉：没有站码（数据还没到）时什么都不画，不留一个点了没反应的图标。
test('没有站码时不渲染', async () => {
  await setup('')
  expect(btn()).toBeNull()
})
