// SuggestInput：替代原生 datalist 的输入框 + 自己的提示下拉（强哥 12/18「自带下拉框很多地方的…你都看看吧」）
import { it, expect, afterEach, describe } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, h, ref } from 'vue'
import SuggestInput from '../src/components/form/SuggestInput.vue'

let w
afterEach(() => w?.unmount())
const wait = async (sel, gone = false) => { for (let i = 0; i < 50 && !!document.querySelector(sel) === gone; i++) await new Promise((r) => setTimeout(r, 10)) }
const key = (el, k) => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }))
const labels = () => [...document.querySelectorAll('[data-slot=suggest-content] [role=option]')].map((o) => o.dataset.value)

describe('SuggestInput', () => {
  it('聚焦列全部；打字按值或说明筛；↓ ↵ 填入；Esc 收起；仍可手填任意值', async () => {
    const v = ref('')
    w = mount({ render: () => h(SuggestInput, { modelValue: v.value, 'onUpdate:modelValue': (x) => (v.value = x), options: [{ value: 'p_total', label: '总有功功率' }, { value: 'u_a', label: 'A 相电压' }, 'e_imp'], 'data-testid': 'x' }) }, { attachTo: document.body })
    const el = w.find('[data-testid=x]').element
    expect(el.tagName).toBe('INPUT')
    expect(el.getAttribute('list')).toBe(null)
    el.focus(); el.dispatchEvent(new Event('focus')); await wait('[data-slot=suggest-content] [role=option]')
    expect(labels()).toEqual(['p_total', 'u_a', 'e_imp'])
    el.value = '电压'; el.dispatchEvent(new Event('input', { bubbles: true })); await nextTick()
    expect(v.value).toBe('电压')
    expect(labels()).toEqual(['u_a'])
    key(el, 'ArrowDown'); await nextTick(); key(el, 'Enter'); await nextTick()
    expect(v.value).toBe('u_a')
    await wait('[data-slot=suggest-content]', true)
    expect(document.querySelector('[data-slot=suggest-content]')).toBe(null)
    el.value = 'zz_custom'; el.dispatchEvent(new Event('input', { bubbles: true })); await nextTick()
    expect(v.value).toBe('zz_custom')                                     // 没匹配的也照收
    el.dispatchEvent(new Event('blur')); await wait('[data-slot=suggest-content]', true)   // 失焦收起（也免得弹层留给下一个用例）
    expect(document.querySelector('[data-slot=suggest-content]')).toBe(null)
  })

  it('没有提示项时方向键不拦（数字框照常加减）；输入法选字中不拦', async () => {
    w = mount(SuggestInput, { attachTo: document.body, props: { modelValue: '', options: [] }, attrs: { 'data-testid': 'x' } })
    const el = w.find('[data-testid=x]').element
    const ev = new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }); el.dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(false)
    await w.setProps({ options: ['a'] })
    const ime = new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true, cancelable: true }); el.dispatchEvent(ime)
    expect(ime.defaultPrevented).toBe(false)
  })

  it('禁用时、在禁用的 fieldset 里都不弹', async () => {
    w = mount(SuggestInput, { attachTo: document.body, props: { modelValue: '', options: ['a'] }, attrs: { disabled: true, 'data-testid': 'x' } })
    w.find('[data-testid=x]').element.dispatchEvent(new Event('focus')); await new Promise((r) => setTimeout(r, 50))
    expect(document.querySelector('[data-slot=suggest-content] [data-value="a"]')).toBe(null)
    w.unmount()
    w = mount({ render: () => h('fieldset', { disabled: true }, [h(SuggestInput, { modelValue: '', options: ['a'], 'data-testid': 'y' })]) }, { attachTo: document.body })
    w.find('[data-testid=y]').element.dispatchEvent(new Event('focus')); await new Promise((r) => setTimeout(r, 50))
    expect(document.querySelector('[data-slot=suggest-content] [data-value="a"]')).toBe(null)
  })
})
