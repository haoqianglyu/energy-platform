// SuggestInput 点选数字项（单独一个文件：同一文件里前面的用例会留下 reka 的全局状态，打开变得时有时无）。替代原生 datalist 的输入框 + 自己的提示下拉（强哥 12/18「自带下拉框很多地方的…你都看看吧」）
import { it, expect, afterEach, describe } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, h, ref } from 'vue'
import SuggestInput from '../src/components/form/SuggestInput.vue'

let w
afterEach(() => w?.unmount())
const wait = async (sel, gone = false) => { for (let i = 0; i < 50 && !!document.querySelector(sel) === gone; i++) await new Promise((r) => setTimeout(r, 10)) }
const key = (el, k) => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }))
const labels = () => [...document.querySelectorAll('[data-slot=suggest-content] [role=option]')].map((o) => o.dataset.value)

describe('SuggestInput 数字', () => {
  it('点选数字项；v-model.number 照常转数', async () => {
    const v = ref(null)
    w = mount({ render: () => h(SuggestInput, { modelValue: v.value, modelModifiers: { number: true }, 'onUpdate:modelValue': (x) => (v.value = x), options: [2, 5], type: 'number', 'data-testid': 'x' }) }, { attachTo: document.body })
    const el = w.find('[data-testid=x]').element
    el.focus(); el.dispatchEvent(new Event('focus')); await wait('[data-slot=suggest-content] [data-value="5"]')
    document.querySelector('[data-slot=suggest-content] [data-value="5"]').click(); await nextTick()
    expect(v.value).toBe(5)
    el.value = '7'; el.dispatchEvent(new Event('input', { bubbles: true })); await nextTick()
    expect(v.value).toBe(7)
  })
})
