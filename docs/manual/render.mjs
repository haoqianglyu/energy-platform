// 使用说明 md → PDF。用法（在仓库根目录）：
//   npm i --no-save --prefix /tmp/kd-manual marked@15      # 只装一次
//   MARKED=/tmp/kd-manual/node_modules/marked node docs/manual/render.mjs desktop 刻度云使用说明.pdf
//   ...render.mjs mobile 刻度云使用说明-手机版.pdf
//   ...render.mjs internal 刻度云-设备与告警设计决定.pdf <附册 md 路径>   # 附册是内部材料，不在仓库里
// Playwright 用 web/node_modules 里的（先在 web/ 下 npm ci）。
// 约定：图片单独成段，alt 是图注；文件名以 -m.jpg 结尾的是手机截图，紧跟在电脑截图后面时两张并排，手机版只留手机那张。
// 手机版收 00、01、02、03、07，05 和 06 只收到 <!-- mobile-end --> 为止；internal 只渲染命令行给的那一个 md（内部附册，不进公开仓库）。
import { createRequire } from 'node:module'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const dir = import.meta.dirname, root = path.resolve(dir, '../..')
const require = createRequire(path.join(root, 'web/package.json'))
const { chromium } = require('playwright')
const { marked } = await import(pathToFileURL(path.join(process.env.MARKED || 'marked', 'lib/marked.esm.js')).href)
const [mode = 'desktop', out = `manual-${mode}.pdf`, extra] = process.argv.slice(2)

const FILES = {
  desktop: ['00', '01', '02', '03', '04', '05', '06', '07'],
  mobile: ['00', '01', '02', '03', '05', '06', '07'],
  internal: [],
}[mode]
const PART = mode === 'mobile' ? ['05', '06'] : []
const all = fs.readdirSync(dir).filter((f) => f.endsWith('.md'))
if (mode === 'internal' && !extra) throw new Error('internal 要给附册 md 的路径')
const src = mode === 'internal' ? [fs.readFileSync(extra, 'utf8')] : FILES.map((n) => {
  const f = all.find((x) => x.startsWith(n + '-'))
  if (!f) throw new Error(`缺第 ${n} 章（docs/manual/${n}-*.md）`)
  let s = fs.readFileSync(path.join(dir, f), 'utf8')
  if (PART.includes(n)) s = s.split('<!-- mobile-end -->')[0] + '\n> 本章其余内容见电脑版。\n'
  return s
})
const html = src.map((s) => `<section class="chap">${marked.parse(s)}</section>`).join('\n')
const date = process.env.MANUAL_DATE || '2026-12-18'   // 改版时改这里或设 MANUAL_DATE
const title = mode === 'internal' ? '设备与告警设计决定' : '刻度云使用说明'
const cover = `<section class="cover"><img class="mark" src="../../web/src/assets/brand/kedu-mark.svg"><div class="brand">刻度云</div>
<h1 class="ct">${title}</h1><div class="sub">${mode === 'internal' ? '内部讨论用 · 不对外' : mode === 'mobile' ? '手机版 · 客户常用部分' : '看板 · 管理平台 · 典型流程 · 权限'}</div><div class="date">${date}</div></section>`

const M = mode === 'mobile'
const css = `
@page { size: ${M ? '105mm 186mm' : 'A4'}; margin: ${M ? '9mm 7mm 11mm' : '16mm 16mm 18mm'}; }
* { box-sizing: border-box; }
body { font-family: "PingFang SC", "Hiragino Sans GB", "Heiti SC", sans-serif; color: #1d2530; font-size: ${M ? '10.5pt' : '10.5pt'}; line-height: 1.65; margin: 0; }
.cover { height: ${M ? '160mm' : '255mm'}; display: flex; flex-direction: column; justify-content: center; padding-left: ${M ? '4mm' : '12mm'}; border-left: 6px solid #41a99a; break-after: page; }
.cover .mark { width: ${M ? '16mm' : '22mm'}; } .cover .brand { font-size: 13pt; color: #082756; font-weight: 600; margin-top: 4mm; letter-spacing: 2px; }
.cover .ct { font-size: ${M ? '24pt' : '32pt'}; color: #082756; margin: 8mm 0 3mm; border: 0; padding: 0; } .cover .sub { font-size: 12pt; color: #4a5568; } .cover .date { margin-top: 14mm; color: #6b7280; }
.toc { break-after: page; } .toc h1 { border: 0; } .toc ol { padding-left: 0; list-style: none; } .toc li { margin: ${M ? '2.2mm' : '1.6mm'} 0; font-size: ${M ? '11pt' : '11.5pt'}; } .toc li.h2 { padding-left: 6mm; font-size: ${M ? '9.5pt' : '10pt'}; color: #4a5568; margin: .6mm 0; }
.chap { break-before: page; }
h1 { font-size: ${M ? '17pt' : '20pt'}; color: #082756; border-bottom: 2px solid #41a99a; padding-bottom: 2mm; margin: 0 0 5mm; line-height: 1.3; }
h2 { font-size: ${M ? '13pt' : '14pt'}; color: #082756; margin: 7mm 0 2.5mm; break-after: avoid; line-height: 1.35; }
h3 { font-size: 11.5pt; color: #082756; margin: 5mm 0 2mm; break-after: avoid; }
p { margin: 1.8mm 0; } ul, ol { margin: 1.5mm 0; padding-left: 6mm; } li { margin: .8mm 0; } li > p { margin: .5mm 0; }
strong { color: #082756; }
code { font-family: Menlo, monospace; font-size: .88em; background: #eef1f6; padding: .2mm 1mm; border-radius: 1mm; word-break: break-all; }
pre { background: #f3f5f8; border: 1px solid #e2e6ec; border-radius: 2mm; padding: 3mm; font-size: ${M ? '8pt' : '9pt'}; line-height: 1.45; white-space: pre-wrap; break-inside: avoid; }
pre code { background: none; padding: 0; }
blockquote { margin: 3mm 0; padding: 2mm 4mm; background: #eef6f4; border-left: 3px solid #41a99a; color: #2d3748; }
table { border-collapse: collapse; width: 100%; margin: 2.5mm 0 3.5mm; font-size: ${M ? '8.6pt' : '9.4pt'}; line-height: 1.45; break-inside: auto; }
tr { break-inside: avoid; } th { background: #082756; color: #fff; font-weight: 600; text-align: left; }
th, td { border: 1px solid #d5dbe3; padding: ${M ? '1.2mm 1.5mm' : '1.4mm 2.2mm'}; vertical-align: top; word-break: break-word; } tbody tr:nth-child(even) td { background: #f6f8fa; }
figure { margin: 3mm 0 4mm; break-inside: avoid; text-align: center; }
figure img { max-width: 100%; max-height: ${M ? '112mm' : '100mm'}; border: 1px solid #d5dbe3; border-radius: 1.5mm; object-fit: contain; }
figure.m img { max-height: ${M ? '120mm' : '100mm'}; }
figcaption { font-size: ${M ? '8.5pt' : '9pt'}; color: #6b7280; margin-top: 1.2mm; }
.pair { display: flex; gap: 5mm; align-items: flex-start; justify-content: center; break-inside: avoid; margin: 3mm 0 4mm; }
.pair figure { margin: 0; } .pair figure:first-child { flex: 3 1 0; } .pair figure.m { flex: 0 0 auto; width: 46mm; }
.pair figure:first-child img { max-height: 95mm; }
li figure img { max-height: 95mm; }
`
const page = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><base href="${pathToFileURL(dir + '/').href}"><style>${css}</style></head>
<body>${cover}<section class="toc"><h1>目录</h1><ol id="toc"></ol></section>${html}
<script>
// 单独成段的图片 → figure（alt 作图注）；电脑图后面紧跟手机图 → 并排（手机版只留手机图）
for (const p of [...document.querySelectorAll('p')]) {
  const kids = [...p.childNodes].filter((n) => !(n.nodeType === 3 && !n.textContent.trim()))
  if (kids.length !== 1 || kids[0].tagName !== 'IMG') continue
  const img = kids[0], f = document.createElement('figure'); if (/-m\\.jpg$/.test(img.getAttribute('src'))) f.className = 'm'
  const c = document.createElement('figcaption'); c.textContent = img.alt; f.append(img, c); p.replaceWith(f)
}
for (const f of [...document.querySelectorAll('figure.m')]) {
  const prev = f.previousElementSibling
  if (!prev || prev.tagName !== 'FIGURE' || prev.classList.contains('m')) continue
  if (${M}) { prev.remove(); continue }
  const w = document.createElement('div'); w.className = 'pair'; prev.before(w); w.append(prev, f)
}
const toc = document.getElementById('toc')
for (const h of document.querySelectorAll('.chap h1, .chap h2')) {
  const li = document.createElement('li'); li.textContent = h.textContent; if (h.tagName === 'H2') li.className = 'h2'
  if (h.tagName === 'H2' && ${M}) continue
  toc.append(li)
}
</script></body></html>`
const tmp = path.join(os.tmpdir(), `kd-manual-${mode}-${process.pid}.html`)   // 不写进仓库；图片靠 <base> 找回 docs/manual/
fs.writeFileSync(tmp, page)
let problems = 0, b
try {
b = await chromium.launch(); const p = await b.newPage()
await p.goto(pathToFileURL(tmp).href, { waitUntil: 'load' })
await p.evaluate(() => Promise.all([...document.images].map((i) => i.complete ? 0 : new Promise((r) => { i.onload = i.onerror = r }))))
const bad = await p.evaluate(() => [...document.images].filter((i) => !i.naturalWidth).map((i) => i.getAttribute('src')))
if (bad.length) { problems++; console.error('图片缺失：', bad.join(', ')) }
// 溢出检查：按版心宽度排一遍，任何元素右边超出版心就报出来
await p.emulateMedia({ media: 'print' }); await p.setViewportSize({ width: Math.round((M ? 91 : 178) / 25.4 * 96), height: 1000 })
const over = await p.evaluate(() => { const W = document.body.clientWidth + 1
  return [...document.querySelectorAll('.chap *')].filter((e) => e.getBoundingClientRect().right > W || e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflow !== 'visible')
    .map((e) => `${e.tagName} ${e.textContent.slice(0, 30)}`).slice(0, 20) })
if (over.length) { problems++; console.error('超出版心：\n' + over.join('\n')) }
await p.pdf({ path: out, preferCSSPageSize: true, printBackground: true, displayHeaderFooter: true, headerTemplate: '<span></span>',
  footerTemplate: `<div style="width:100%;font-size:${M ? 7 : 8}px;color:#8a94a3;font-family:'PingFang SC',sans-serif;padding:0 ${M ? '7mm' : '16mm'};display:flex;justify-content:space-between"><span>${title} · ${date}</span><span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>` })
} finally { await b?.close(); fs.rmSync(tmp, { force: true }) }
if (problems) { console.error('有问题，PDF 已出但请先修：', out); process.exit(1) }
console.log('ok', out)
