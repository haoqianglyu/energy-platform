// 品牌标（2026-12-08 定稿 logo）：仓库里的矢量必须是干净的小文件，颜色是定稿的两个色值，旧标不能再被引用。
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'

const root = new URL('..', import.meta.url).pathname
const read = (p) => readFileSync(join(root, p), 'utf8')
const BLUE = '#082756', TEAL = '#41a99a'

test('assets/brand 里只有定稿的 K 图形（正常 + 反白），旧的 v2-* 已删', () => {
  assert.deepEqual(readdirSync(join(root, 'src/assets/brand')).sort(), ['kedu-mark-rev.svg', 'kedu-mark.svg'])
})

for (const f of ['src/assets/brand/kedu-mark.svg', 'src/assets/brand/kedu-mark-rev.svg', 'public/favicon.svg']) {
  test(`${f}：纯图形、小体积，没有位图 / 脚本 / 外链`, () => {
    const s = read(f)
    assert.ok(s.length < 2048, `${s.length} 字节`)
    assert.doesNotMatch(s, /<image|<script|<foreignObject|href=|data:|<text|<use|url\(|@import|\son\w+=/i)
    assert.match(s, /^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg" viewBox="[\d. -]+">/)
    const [, , , w, h] = /viewBox="([\d.-]+) ([\d.-]+) ([\d.]+) ([\d.]+)"/.exec(s)
    assert.equal(w, h, '正方形画板（BrandLogo 按正方形摆）')
  })
}

test('颜色：正常版深蓝 + 青绿；反白版（深色底）整个 K 都是青绿（VI 使用规范「底色块版示例」②：K 青绿、文字白）', () => {
  const colors = (s) => [...new Set(s.match(/#[0-9a-f]{3,6}/gi).map((c) => c.toLowerCase()))].sort()
  assert.deepEqual(colors(read('src/assets/brand/kedu-mark.svg')), [BLUE, TEAL].sort())
  assert.deepEqual(colors(read('src/assets/brand/kedu-mark-rev.svg')), [TEAL])
  // 反白版和正常版只差颜色，图形完全相同
  assert.equal(read('src/assets/brand/kedu-mark-rev.svg'), read('src/assets/brand/kedu-mark.svg').replaceAll(BLUE, TEAL))
})

test('标签页图标跟随系统深浅色：深色下深蓝部分变青绿（整个 K 青绿，和反白版一致）', () => {
  const s = read('public/favicon.svg')
  assert.match(s, /\.k\{fill:#082756\}@media \(prefers-color-scheme:dark\)\{\.k\{fill:#41a99a\}\}/)
  assert.ok(s.includes(`fill="${TEAL}"`))
})

test('标签页图标和页面上的 K 是同一个图形（只是深蓝改成跟随深浅色的 class）', () => {
  const fav = read('public/favicon.svg').replace(/<style>.*?<\/style>/, '').replaceAll('class="k"', `fill="${BLUE}"`)
  assert.equal(fav, read('src/assets/brand/kedu-mark.svg'))
})

test('源码里没有再引用旧标 v2-*', () => {
  const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]))
  for (const f of [...walk(join(root, 'src')), join(root, 'index.html'), join(root, 'admin.html')]) {
    if (!/\.(vue|js|css|html)$/.test(f)) continue
    assert.doesNotMatch(readFileSync(f, 'utf8'), /brand\/v2-|v2-(mark|small)/, f)
  }
})

test('PNG 图标都在，尺寸对（favicon 32、apple-touch 180、192、512、maskable 512）', () => {
  const size = (p) => { const b = readFileSync(join(root, 'public', p)); assert.equal(b.toString('latin1', 1, 4), 'PNG'); return [b.readUInt32BE(16), b.readUInt32BE(20)] }
  assert.deepEqual(size('favicon-32.png'), [32, 32])
  assert.deepEqual(size('apple-touch-icon.png'), [180, 180])
  assert.deepEqual(size('icon-192.png'), [192, 192])
  assert.deepEqual(size('icon-512.png'), [512, 512])
  assert.deepEqual(size('icon-maskable-512.png'), [512, 512])
})

test('对用户可见的英文名和 logo 一致：KE DU CLOUD（不再写 KEDU）', async () => {
  const { brand } = await import('../src/brand.js')
  assert.equal(brand.en, 'KE DU CLOUD')
  assert.match(read('index.html'), /<meta name="description" content="刻度云 KE DU CLOUD：/)
  assert.match(JSON.parse(read('public/manifest.webmanifest')).description, /^刻度云 KE DU CLOUD · /)
  for (const f of ['index.html', 'admin.html', 'public/manifest.webmanifest']) assert.doesNotMatch(read(f), /KEDU(?!YUN)/, f)
})
