// ChoiceSelect：空串、数字、分组、占位、不在选项里的值；只认按下标对应，不把 '1' 和 1 当成一样
import { describe, it, expect, afterEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import ChoiceSelect from '../src/components/form/ChoiceSelect.vue'
import { choiceLabels, choiceValue, setChoice } from './choice-helper.js'

let w
afterEach(() => w?.unmount())
const make = (props) => { w = mount(ChoiceSelect, { attachTo: document.body, props: { 'onUpdate:modelValue': (v) => w.setProps({ modelValue: v }), ...props }, attrs: { 'data-testid': 'x', 'aria-label': '测试' } }); return w.find('[data-testid=x]').element }

describe('ChoiceSelect', () => {
  it('空串是正常的一项；触发按钮带 aria-label、data-value，显示选中的文字', async () => {
    const el = make({ modelValue: '', options: [['', '不填'], ['1', '一层']] })
    expect(el.tagName).toBe('BUTTON'); expect(el.getAttribute('aria-label')).toBe('测试'); expect(el.textContent).toContain('不填'); expect(el.dataset.value).toBe('')
    setChoice(el, '1'); await nextTick(); await nextTick()
    expect(w.props('modelValue')).toBe('1'); expect(el.textContent).toContain('一层'); expect(w.emitted('change')[0]).toEqual(['1'])
  })
  it('值不在选项里显示占位；数字值原样回传；严格相等', async () => {
    const el = make({ modelValue: '2', options: [[1, 'v1'], [2, 'v2']], placeholder: '选版本' })
    expect(el.textContent).toContain('选版本'); expect(choiceValue(el)).toBe('')   // '2'（字符串）不等于 2：不当成选中
    setChoice(el, 2); await nextTick()
    expect(w.props('modelValue')).toBe(2); expect(el.textContent).toContain('v2')
  })
  it('分组和对象写法、禁用项', () => {
    const el = make({ modelValue: null, options: [['cur', '现在的'], { group: '罐', items: [['t1', '立式罐'], { value: 't2', label: '卧式罐', disabled: true }] }] })
    expect(choiceLabels(el)).toEqual(['现在的', '立式罐', '卧式罐'])
  })
  it('受控：父组件不改值时，显示还是原来的', async () => {
    w = mount(ChoiceSelect, { attachTo: document.body, props: { modelValue: 'a', options: [['a', 'A'], ['b', 'B']], 'onUpdate:modelValue': () => {} }, attrs: { 'data-testid': 'x' } })
    const el = w.find('[data-testid=x]').element
    setChoice(el, 'b'); await nextTick()
    expect(el.textContent).toContain('A')
  })
})

describe('ChoiceSelect 在 <fieldset disabled> 里', () => {
  it('按下触发按钮不打开（原生 select 会跟着 fieldset 禁用）', async () => {
    const { defineComponent, h, ref } = await import('vue')
    const off = ref(true)
    const Host = defineComponent({ setup: () => () => h('fieldset', { disabled: off.value }, [h(ChoiceSelect, { modelValue: 'a', options: [['a', 'A'], ['b', 'B']], 'data-testid': 'x' })]) })
    w = mount(Host, { attachTo: document.body })
    const el = w.find('[data-testid=x]').element
    const down = () => el.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerType: 'mouse' }))
    expect(down()).toBe(false)   // 被拦下（preventDefault）
    await nextTick(); expect(el.getAttribute('data-state')).toBe('closed')
    off.value = false; await nextTick()
    expect(down()).toBe(true)
  })
})

describe('ChoiceSelect 真点开选', () => {
  it('键盘打开，↵ 选上；禁用项标出来', async () => {
    const el = make({ modelValue: '', options: [['', '不填'], ['1', '一层'], ['2', '二层', { disabled: true }]] })
    el.focus(); el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))   // 键盘打开（↵ / 空格 / ↓）
    for (let i = 0; i < 5; i++) await nextTick()
    await new Promise((r) => setTimeout(r, 30))
    const opts = [...document.querySelectorAll('[role=option]')]
    expect(opts.map((o) => o.textContent.trim())).toEqual(['不填', '一层', '二层'])
    expect(opts[2].hasAttribute('data-disabled')).toBe(true)
    opts[1].focus(); opts[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
    for (let i = 0; i < 5; i++) await nextTick()
    expect(w.props('modelValue')).toBe('1'); expect(el.dataset.value).toBe('1')
  })
})

describe('KeyList 打字跳项', () => {
  it('打字跳到以它开头的项；同一个字连按轮转；找不到不动', async () => {
    const KeyList = (await import('../src/admin/twin-editor/KeyList.vue')).default
    w = mount(KeyList, { attachTo: document.body, props: { modelValue: 'a', options: [{ value: 'a', label: '干罐' }, { value: 'b', label: '湿罐' }, { value: 'c', label: '湿罐二' }, { value: 'd', label: 'Shop' }], 'onUpdate:modelValue': (v) => w.setProps({ modelValue: v }) } })
    const box = w.find('[role=listbox]').element, k = async (key) => { box.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })); await nextTick() }
    await k('湿'); expect(w.props('modelValue')).toBe('b')
    await k('湿'); expect(w.props('modelValue')).toBe('c')   // 同一个字再按：下一项
    vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 5000)   // 停顿过 0.8 秒：重新算一个词
    await k('s'); expect(w.props('modelValue')).toBe('d')    // 不分大小写
    vi.restoreAllMocks()
    await k('z'); expect(w.props('modelValue')).toBe('d')    // 找不到不动
    await k('End'); await k('Home'); expect(w.props('modelValue')).toBe('a')
    await k('PageDown'); expect(w.props('modelValue')).toBe('d')
  })
})
