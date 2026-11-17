// 列表抽屉点外面收起（fable）：点空白处关闭并去掉 ?open=、点另一行直接换、点同一行保持、点弹层不关、拖选文字不关、Esc 关闭。
import { test, expect, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, ref, nextTick, defineComponent } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { useListDrawer } from '../src/admin/drawer.js'
import ListDrawer from '../src/admin/components/drawer/ListDrawer.vue'

const Page = defineComponent({
  setup() {
    const rows = ref([{ id: 1, name: '设备一' }, { id: 2, name: '设备二' }])
    const { current, close, rowAttrs, narrow } = useListDrawer(rows)
    return () => h('div', [
      h('div', { 'data-testid': 'blank', style: 'height:200px' }, '空白'),
      h('button', { 'data-testid': 'outside-btn' }, '筛选'),
      ...rows.value.map((r) => h('div', { ...rowAttrs(r), 'data-testid': `row-${r.id}` }, [h('span', { 'data-testid': `cell-${r.id}` }, r.name)])),
      h(ListDrawer, { open: !!current.value, kind: '设备', title: current.value?.name, narrow: narrow.value, onClose: close }, () => h('p', { 'data-testid': 'inside' }, '内容')),
    ])
  },
})
const settle = async () => { for (let i = 0; i < 4; i++) { await flushPromises(); await nextTick() } }
let w, router
async function setup(path = '/devices?open=1') {
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/devices', component: Page }] })
  router.push(path); await router.isReady()
  w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); await settle()
}
const q = () => router.currentRoute.value.query
const $ = (s) => document.querySelector(s)
async function press(el) {
  el.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, button: 0 }))
  el.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, button: 0 }))
  el.dispatchEvent(new MouseEvent('click', { bubbles: true, button: 0 })); await settle()
}
beforeEach(() => { window.matchMedia = (m) => ({ matches: false, media: m, addEventListener() {}, removeEventListener() {} }) })
afterEach(() => { w?.unmount(); document.body.innerHTML = ''; window.getSelection()?.removeAllRanges() })

test('点抽屉外空白处收起，并去掉 ?open=', async () => {
  await setup()
  expect($('[data-testid=drawer-title]').textContent).toBe('设备一')
  await press($('[data-testid=blank]'))
  expect(q().open).toBeUndefined(); expect($('[data-testid=list-drawer]')).toBeNull()
})
test('点抽屉里面、外面的按钮不收起', async () => {
  await setup()
  await press($('[data-testid=inside]')); await press($('[data-testid=outside-btn]'))
  expect(q().open).toBe('1')
})
test('点另一行直接换内容（抽屉不卸载），点同一行保持', async () => {
  await setup()
  const el = $('[data-testid=list-drawer]')
  await press($('[data-testid=cell-2]'))
  expect(q().open).toBe('2'); expect($('[data-testid=list-drawer]')).toBe(el); expect($('[data-testid=drawer-title]').textContent).toBe('设备二')
  await press($('[data-testid=cell-2]'))
  expect(q().open).toBe('2')
})
test('点弹层（菜单 / 对话框）不收起；弹层开着时点空白处也不收起', async () => {
  await setup()
  const pop = document.createElement('div'); pop.setAttribute('data-reka-popper-content-wrapper', '')
  const menu = document.createElement('div'); menu.setAttribute('role', 'menu'); menu.setAttribute('data-state', 'open'); menu.textContent = '菜单项'
  pop.append(menu); document.body.append(pop)
  await press(menu); expect(q().open).toBe('1')
  await press($('[data-testid=blank]')); expect(q().open).toBe('1')
  pop.remove()
  const dlg = document.createElement('div'); dlg.setAttribute('role', 'alertdialog'); dlg.setAttribute('data-state', 'open'); dlg.innerHTML = '<p>确定？</p>'; document.body.append(dlg)
  await press(dlg.querySelector('p')); expect(q().open).toBe('1')
  dlg.remove()
  await press($('[data-testid=blank]')); expect(q().open).toBeUndefined()
})
test('按下在抽屉里、松开在外面（拖选）不收起；有选中文字不收起', async () => {
  await setup()
  $('[data-testid=inside]').dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }))
  $('[data-testid=blank]').dispatchEvent(new MouseEvent('click', { bubbles: true })); await settle()
  expect(q().open).toBe('1')
  $('[data-testid=blank]').dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }))
  $('[data-testid=inside]').dispatchEvent(new MouseEvent('pointerup', { bubbles: true }))
  document.body.dispatchEvent(new MouseEvent('click', { bubbles: true })); await settle()
  expect(q().open).toBe('1')   // 外→内拖动：click 落在共同祖先 body
  const r = document.createRange(); r.selectNodeContents($('[data-testid=blank]')); window.getSelection().addRange(r)
  await press($('[data-testid=blank]')); expect(q().open).toBe('1')
})
test('抽屉里有请求在提交（aria-busy）时不收起', async () => {
  await setup()
  $('[data-testid=inside]').setAttribute('aria-busy', 'true')
  await press($('[data-testid=blank]')); expect(q().open).toBe('1')
  $('[data-testid=inside]').removeAttribute('aria-busy')
  await press($('[data-testid=blank]')); expect(q().open).toBeUndefined()
})
test('卸载后不再响应（监听已移除）', async () => {
  await setup(); w.unmount(); w = null; await settle()
  await router.replace('/devices?open=1'); await settle()
  await press(document.body); window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })); await settle()
  expect(q().open).toBe('1')
})
test('Esc 收起', async () => {
  await setup()
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); await settle()
  expect(q().open).toBeUndefined()
})
test('窄屏全屏时不按「外面」处理', async () => {
  window.matchMedia = (m) => ({ matches: true, media: m, addEventListener() {}, removeEventListener() {} })
  await setup()
  await press(document.body); expect(q().open).toBe('1')
})
