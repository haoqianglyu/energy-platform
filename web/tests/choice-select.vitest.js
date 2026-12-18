// ChoiceSelect：空串、数字、分组、占位、不在选项里的值；只认按下标对应，不把 '1' 和 1 当成一样
import { describe, it, expect, afterEach } from 'vitest'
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
    expect(el.textContent).toContain('选版本'); expect(choiceValue(el)).toBe('2')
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
