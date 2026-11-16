// 首帧脚本（index.html / admin.html 里的内联脚本）按 theme.js 的规则写 data-theme：
// 手动选择优先；跟随系统时系统深色 → dark，系统浅色 → 浅色变体（默认 warm）。规则对了首帧就不会闪。
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const inline = (f) => /<script>([\s\S]*?)<\/script>/.exec(readFileSync(new URL(`../${f}`, import.meta.url), 'utf8'))[1]
function run(f, { pref, light, dark }) {
  const store = { 'newco.theme': pref ?? null, 'newco.theme.light': light ?? null }
  const head = { links: [], appendChild(l) { this.links.push(l) } }
  const document = { documentElement: { dataset: {} }, head, createElement: () => ({ setAttribute() {} }) }
  const env = { localStorage: { getItem: (k) => store[k] }, matchMedia: (q) => ({ matches: q.includes('dark') ? dark : false }), document, location: { hash: '#/x' }, window: {}, fetch: () => Promise.resolve() }
  new Function(...Object.keys(env), inline(f))(...Object.values(env))
  return { theme: document.documentElement.dataset.theme, fontPreload: head.links.some((l) => l.as === 'font') }
}

for (const f of ['index.html', 'admin.html']) {
  test(`${f}：四档 + 浅色变体`, () => {
    const cases = [
      [{ dark: false }, 'warm'], [{ dark: true }, 'dark'],
      [{ dark: false, light: 'light' }, 'light'], [{ dark: true, light: 'light' }, 'dark'],
      [{ pref: 'light', dark: true }, 'light'], [{ pref: 'warm', dark: true }, 'warm'], [{ pref: 'dark', dark: false }, 'dark'],
      [{ pref: 'junk', dark: false }, 'warm'],
    ]
    for (const [c, want] of cases) assert.equal(run(f, c).theme, want, JSON.stringify(c))
    assert.equal(run(f, { pref: 'warm' }).fontPreload, true)
    assert.equal(run(f, { pref: 'light' }).fontPreload, false)
  })
}
