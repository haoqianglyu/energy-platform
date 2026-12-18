// ChoiceSelect 真打开、真选（单独一个文件：同一文件里前面的用例会留下 reka 的全局状态，打开变得时有时无）
import { it, expect, afterEach, describe } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import ChoiceSelect from '../src/components/form/ChoiceSelect.vue'

let w
afterEach(() => w?.unmount())
const make = (props) => { w = mount(ChoiceSelect, { attachTo: document.body, props: { 'onUpdate:modelValue': (v) => w.setProps({ modelValue: v }), ...props }, attrs: { 'data-testid': 'x', 'aria-label': '测试' } }); return w.find('[data-testid=x]').element }

describe('ChoiceSelect 真点开选', () => {
  it('键盘打开，↵ 选上；禁用项标出来', async () => {
    const el = make({ modelValue: '', options: [['', '不填'], ['1', '一层'], ['2', '二层', { disabled: true }]] })
    el.focus(); el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))   // 键盘打开（↵ / 空格 / ↓）
    for (let i = 0; i < 50 && !document.querySelector('[role=option]'); i++) await new Promise((r) => setTimeout(r, 10))   // reka 打开是异步的
    const opts = [...document.querySelectorAll('[role=option]')]
    expect(opts.map((o) => o.textContent.trim())).toEqual(['不填', '一层', '二层'])
    expect(opts[2].hasAttribute('data-disabled')).toBe(true)
    opts[1].focus(); opts[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
    for (let i = 0; i < 5; i++) await nextTick()
    expect(w.props('modelValue')).toBe('1'); expect(el.dataset.value).toBe('1')
  })
})
