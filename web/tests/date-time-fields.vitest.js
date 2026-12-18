// 自研日期 / 时间输入（强哥 12/18「可以」：日期时间也换成自己的，键盘也能输入）
import { it, expect, afterEach, describe } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, h, ref } from 'vue'
import DatePicker from '../src/components/form/DatePicker.vue'
import TimeField from '../src/components/form/TimeField.vue'
import { parseTypedDate, parseTypedTime } from '../src/components/form/dates.js'

let w
afterEach(() => w?.unmount())
const wait = async (sel) => { for (let i = 0; i < 60 && !document.querySelector(sel); i++) await new Promise((r) => setTimeout(r, 10)) }

describe('手输解析', () => {
  it('日期：几种写法都认，不是真日期返回 null', () => {
    expect(['2026-12-18', '2026/1/5', '2026.01.05', '20261218', '2026年12月8日'].map(parseTypedDate)).toEqual(['2026-12-18', '2026-01-05', '2026-01-05', '2026-12-18', '2026-12-08'])
    expect(['2026-02-30', '2026-13-01', '12-18', 'abc', ''].map(parseTypedDate)).toEqual([null, null, null, null, null])
    expect(['0099-01-01', '2024-02-29', '2023-02-29', '0000-01-01'].map(parseTypedDate)).toEqual(['0099-01-01', '2024-02-29', null, null])
  })
  it('时间：9 / 930 / 9:30 / 9点30 → HH:mm；越界返回 null', () => {
    expect(['9', '930', '0930', '9:30', '9点30', '9点半', '１０：３０', '23:59', '7:'].map(parseTypedTime)).toEqual(['09:00', '09:30', '09:30', '09:30', '09:30', '09:30', '10:30', '23:59', '07:00'])
    expect(['24:00', '12:60', 'ab', '12345'].map(parseTypedTime)).toEqual([null, null, null, null])
  })
})

describe('DatePicker 键盘输入', () => {
  it('弹层顶上输入框：回车填入；超过 max 提示不改值', async () => {
    const v = ref('')
    w = mount({ render: () => h(DatePicker, { modelValue: v.value, 'onUpdate:modelValue': (x) => (v.value = x), max: '2026-12-18', 'data-testid': 'd' }) }, { attachTo: document.body })
    await w.find('[data-testid=d]').trigger('click'); await wait('[data-testid=date-type]')
    const inp = document.querySelector('[data-testid=date-type]')
    inp.value = '2026-12-19'; inp.dispatchEvent(new Event('input')); await nextTick()
    inp.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })); await nextTick()
    expect(document.querySelector('[data-testid=date-type-err]').textContent).toContain('不能晚于 2026-12-18')
    expect(v.value).toBe('')
    inp.value = '20261201'; inp.dispatchEvent(new Event('input')); await nextTick()
    document.querySelector('[data-testid=date-type-ok]').click(); await nextTick()   // 手机数字键盘没回车：点「确定」
    expect(v.value).toBe('2026-12-01')
  })
})

describe('TimeField', () => {
  it('手打 930 失焦规整成 09:30；打错退回原值；清空得 ""', async () => {
    const v = ref('08:00')
    w = mount({ render: () => h(TimeField, { modelValue: v.value, 'onUpdate:modelValue': (x) => (v.value = x), 'data-testid': 't' }) }, { attachTo: document.body })
    const el = w.find('[data-testid=t]').element
    expect(el.tagName).toBe('INPUT'); expect(el.getAttribute('type')).toBe(null)
    el.value = '930'; el.dispatchEvent(new Event('input')); el.dispatchEvent(new Event('change')); await nextTick()
    expect(v.value).toBe('09:30'); expect(el.value).toBe('09:30')
    el.value = '25'; el.dispatchEvent(new Event('input')); el.dispatchEvent(new Event('change')); await nextTick()
    expect(v.value).toBe('09:30'); expect(el.value).toBe('09:30')
    el.value = ''; el.dispatchEvent(new Event('input')); el.dispatchEvent(new Event('change')); await nextTick()
    expect(v.value).toBe('')
  })
})
