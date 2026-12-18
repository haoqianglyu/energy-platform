// 页面里不许再出现浏览器原生的下拉（<select> / <option> / <optgroup>；输入框的 <datalist> 候选词除外）：强哥 12/17「下拉框不要用原生的」。
// 单选用 src/components/form/ChoiceSelect.vue，要搜索的用 Combobox.vue，键盘列表用 admin/twin-editor/KeyList.vue。
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'

const SRC = new URL('../src/', import.meta.url).pathname
const walk = (d) => readdirSync(d).flatMap((n) => { const p = join(d, n); return statSync(p).isDirectory() ? walk(p) : /\.(vue|js|ts|html)$/.test(n) ? [p] : [] })
// 去掉注释再查，注释里提到 select 不算；输入框的候选词 <datalist> 不算下拉框（能随便打字），暂时放过
const strip = (s) => s.replace(/<!--[\s\S]*?-->/g, '').replace(/<datalist[\s\S]*?<\/datalist>/g, '').replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:'"`])\/\/.*$/gm, '$1')

test('src 里没有原生 select / option / optgroup', () => {
  const bad = []
  for (const f of walk(SRC)) {
    strip(readFileSync(f, 'utf8')).split('\n').forEach((l, i) => { if (/<(select|option|optgroup)[\s>/]|createElement\(\s*['"](select|option)['"]/.test(l)) bad.push(`${relative(SRC, f)}:${i + 1}`) })
  }
  assert.deepEqual(bad, [], `换成 ChoiceSelect：\n${bad.join('\n')}`)
})

test('数字框不显示浏览器的上下小箭头', () => {
  const css = readFileSync(join(SRC, 'styles/tailwind.css'), 'utf8')
  assert.match(css, /input\[type="number"\]::-webkit-inner-spin-button/)
  assert.match(css, /appearance: textfield/)
})
