// 看板和管理平台（都在 src/）以及 public/、index.html、admin.html 里不许再出现浏览器原生的下拉：<select> / <option> / <optgroup> / <datalist>、
// 输入框的 list= 属性（强哥 12/17「下拉框不要用原生的」、12/18「自带下拉框很多地方的…你都看看吧」）。
// 单选用 src/components/form/ChoiceSelect.vue，要搜索的用 Combobox.vue，能手填又要提示的用 SuggestInput.vue，键盘列表用 admin/twin-editor/KeyList.vue。
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'

const SRC = new URL('../src/', import.meta.url).pathname
const WEB = new URL('../', import.meta.url).pathname
const walk = (d) => readdirSync(d).flatMap((n) => { const p = join(d, n); return statSync(p).isDirectory() ? walk(p) : /\.(vue|js|ts|html)$/.test(n) ? [p] : [] })
// 去掉注释再查，注释里提到 select 不算
const strip = (s) => s.replace(/<!--[\s\S]*?-->/g, '').replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:'"`])\/\/.*$/gm, '$1')

const FILES = [...walk(SRC), ...walk(join(WEB, 'public')), join(WEB, 'index.html'), join(WEB, 'admin.html')]
// 输入框的 list= 属性（静态、:list、v-bind:list）也算；ListPager / SortHead 的 :list="…" 是组件自己的属性，按标签名放过
// 标签名区分大小写：<Select> / <SelectItem> 是 reka 组件（ChoiceSelect 里用），只拦小写或全大写的原生标签
const TAGS = /<(select|option|optgroup|datalist|SELECT|OPTION|OPTGROUP|DATALIST)[\s>/]|(createElement|\bh)\(\s*['"](select|option|optgroup|datalist)['"]/
// 整个文件上查（属性可能换行写在标签后几行）
const LIST_ATTR = /<input\b(?:[^>"']|"[^"]*"|'[^']*')*?\s(?::|v-bind:)?list\s*=/gi   // 引号里的 > 不算标签结束
// 会弹系统日期 / 时间选择器的输入框（强哥 12/18「可以」：日期时间也换成自己的）。文件选择框（type=file）不算
// 只认属性写法（type="date"、:type="'time'"）；ECharts 的 xAxis: { type: 'time' } 不是输入框
const DATE_TYPE = /\btype\s*=\s*["']{0,2}(date|time|datetime-local|month|week)\b/i
const NATIVE = { test: (l) => TAGS.test(l) || DATE_TYPE.test(l) }
const lineOf = (s, i) => s.slice(0, i).split('\n').length

test('两个前端里没有原生 select / option / optgroup / datalist、日期时间输入框', () => {
  assert.ok(FILES.some((f) => f.endsWith('verify.html')) && FILES.some((f) => f.includes('/admin/')) && FILES.some((f) => f.includes('/views/')))
  const bad = []
  for (const f of FILES) {
    const s = strip(readFileSync(f, 'utf8'))
    s.split('\n').forEach((l, i) => { if (NATIVE.test(l)) bad.push(`${relative(WEB, f)}:${i + 1}`) })
    for (const m of s.matchAll(LIST_ATTR)) bad.push(`${relative(WEB, f)}:${lineOf(s, m.index)}`)
  }
  assert.deepEqual(bad, [], `换成 ChoiceSelect / SuggestInput / DatePicker / TimeField：\n${bad.join('\n')}`)
})

test('数字框不显示浏览器的上下小箭头', () => {
  const css = readFileSync(join(SRC, 'styles/tailwind.css'), 'utf8')
  assert.match(css, /input\[type="number"\]::-webkit-inner-spin-button/)
  assert.match(css, /appearance: textfield/)
})
