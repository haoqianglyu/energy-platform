// 出效果图：有头 Chrome（真实显卡，WebGL 走 ANGLE Metal / D3D），固定机位、关动画、固定数据。
// 先在 web/ 里 npm ci && npx playwright install chromium，再（要有图形界面）：
//   node docs/platform-plan/组态孪生图-3D效果图/src/serve.mjs &              # 调样页服务器，默认 5291（LOOK_PORT 可改，两边要一致）；等它打出 look server 再往下
//   node docs/platform-plan/组态孪生图-3D效果图/src/shoot.mjs [输出目录] [只出名字含这个的]
// 输出目录默认是本目录上一级（*.png 已在 .gitignore）。每张图打印显卡名，软件渲染（SwiftShader）会直接报错退出。
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { mkdirSync, readFileSync, existsSync } from 'node:fs'

const HERE = dirname(fileURLToPath(import.meta.url))
const REPO = resolve(HERE, '../../../..')
const { chromium } = await import(pathToFileURL(join(REPO, 'web/node_modules/playwright/index.mjs')).href)
const OUT = resolve(process.argv[2] || join(HERE, '..'))
const ONLY = process.argv[3] || ''
const BASE = `http://127.0.0.1:${process.env.LOOK_PORT || 5291}`
mkdirSync(OUT, { recursive: true })

const DESK = { w: 1280, h: 800, dpr: 2 }, PHONE = { w: 390, h: 844, dpr: 3 }
const JOBS = []
for (const s of ['air', 'chiller']) for (const cam of ['home', 'close']) for (const t of ['warm', 'dark']) JOBS.push({ name: `${s}-1280-${cam}-${t}`, s, t, cam, ...DESK })
for (const s of ['air', 'chiller']) JOBS.push({ name: `${s}-390-phone-warm`, s, t: 'warm', cam: 'phone', ...PHONE })
JOBS.push({ name: 'auto-air-1280-home-warm', s: 'auto-air', t: 'warm', cam: 'home', ...DESK })
// 现状（同数据、同显卡，挂产品里的 Twin3D.vue）：对比图用
JOBS.push({ name: 'now-air-1280-warm', s: 'air', t: 'warm', mode: 'now', ...DESK })
JOBS.push({ name: 'now-chiller-1280-dark', s: 'chiller', t: 'dark', mode: 'now', ...DESK })
JOBS.push({ name: 'now-auto-air-1280-warm', s: 'auto-air', t: 'warm', mode: 'now', ...DESK })

const browser = await chromium.launch({ headless: false, args: ['--ignore-gpu-blocklist', '--enable-gpu-rasterization', '--window-position=0,0'] })
const shot = {}
for (const j of JOBS) {
  if (ONLY && !j.name.includes(ONLY) && !(ONLY === 'compare' && j.mode === 'now')) continue
  const p = await browser.newPage({ viewport: { width: j.w, height: j.h }, deviceScaleFactor: j.dpr, reducedMotion: 'reduce' })
  const errs = []
  p.on('pageerror', (e) => errs.push(String(e.stack || e).slice(0, 400)))
  p.on('console', (m) => { if (m.type() === 'error') errs.push(m.text().slice(0, 300)) })
  await p.goto(`${BASE}/__look/look.html?s=${j.s}&t=${j.t}&cam=${j.cam || 'home'}&mode=${j.mode || 'look'}`)
  await p.waitForFunction(() => window.__look?.ready, null, { timeout: 60000 })
  await p.waitForTimeout(j.mode === 'now' ? 300 : 600)
  const info = await p.evaluate(() => {
    const c = document.createElement('canvas').getContext('webgl2'), e = c?.getExtension('WEBGL_debug_renderer_info')
    return { ...window.__look, gpu: window.__look.gpu || (e ? c.getParameter(e.UNMASKED_RENDERER_WEBGL) : '?') }
  })
  if (/swiftshader|llvmpipe|software/i.test(info.gpu)) throw new Error(`${j.name}: 软件渲染（${info.gpu}），不出图`)
  const file = join(OUT, `${j.name}.png`)
  await p.screenshot({ path: file })
  shot[j.name] = file
  console.log(j.name, JSON.stringify({ gpu: info.gpu, calls: info.calls, tris: info.tris, labels: info.labels, issues: Array.isArray(info.issues) ? info.issues.length : info.issues }), errs.slice(0, 3))
  await p.close()
}

// ---------- 1280 展示模式 2D 修复前后（方案 §4）：真实 /display 页面，冷站数据，叠 display-fix.css ----------
async function display(fix) {
  const d = JSON.parse(readFileSync(join(HERE, 'data/chiller.json'), 'utf8'))
  const p = await browser.newPage({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2, reducedMotion: 'reduce' })
  await p.addInitScript(([l, v]) => { window.__TL = l; window.__TV = v; try { localStorage.setItem('theme', 'dark') } catch {} }, [d.layout, d.live])
  // 开发服务器没有后端时看板走内置模拟数据：把模拟的孪生布局 / 实时值换成冷站快照（同 PR-5b 的截图做法）
  await p.route('**/src/api/mock.js*', async (r) => {
    const res = await r.fetch(); let body = await res.text()
    body = body.replace('export function mockTwinLayout() {', 'export function mockTwinLayout() { if (window.__TL) return structuredClone(window.__TL);')
    body = body.replace('export function mockTwinLive() {', 'export function mockTwinLive() { if (window.__TV) return structuredClone(window.__TV);')
    await r.fulfill({ response: res, body })
  })
  await p.goto(`${BASE}/display?view=2d`)
  await p.waitForTimeout(4000)
  if (fix) { await p.addStyleTag({ content: readFileSync(join(HERE, 'display-fix.css'), 'utf8') }); await p.waitForTimeout(1500) }
  const m = await p.evaluate(() => { const b = document.querySelector('svg.tsc')?.getBoundingClientRect(); return { h: Math.round(b?.height || 0), top: Math.round(b?.top || 0) } })
  const name = `display-1280x800-${fix ? 'after' : 'before'}`
  await p.screenshot({ path: join(OUT, `${name}.png`) })
  shot[name] = join(OUT, `${name}.png`)
  console.log(name, JSON.stringify(m), `工艺图占画面 ${Math.round((m.h / 800) * 100)}%`)
  await p.close()
  return m
}
let dispM = null
if (!ONLY || ONLY.includes('display')) dispM = [await display(false), await display(true)]

// ---------- 拼图 ----------
const img = (f) => 'data:image/png;base64,' + readFileSync(f).toString('base64')
async function compose(name, cells, cols, cw, ch, title) {
  const p = await browser.newPage({ viewport: { width: cols * cw + (cols + 1) * 16, height: 10 }, deviceScaleFactor: 1 })
  const html = `<html><body style="margin:0;padding:16px;background:#ece7dc;font:14px 'PingFang SC',system-ui;color:#2b2620">
    <div style="font-size:20px;font-weight:600;margin:0 0 12px 2px">${title}</div>
    <div style="display:grid;grid-template-columns:repeat(${cols},${cw}px);gap:16px">
    ${cells.map((c) => `<figure style="margin:0"><div style="font-weight:600;margin:0 0 6px 2px">${c.cap}</div><img src="${img(c.f)}" style="width:${cw}px;height:${ch}px;object-fit:cover;display:block;border-radius:10px;box-shadow:0 1px 3px rgb(0 0 0/.15)">${c.note ? `<div style="color:#645d50;font-size:13px;margin:6px 2px 0">${c.note}</div>` : ''}</figure>`).join('')}
    </div></body></html>`
  await p.setContent(html)
  await p.waitForTimeout(300)
  await p.screenshot({ path: join(OUT, `${name}.png`), fullPage: true })
  await p.close()
  console.log(name)
}
// 拼图用输出目录里已有的图（只重出了一部分时也能拼）
for (const j of JOBS) if (!shot[j.name] && existsSync(join(OUT, `${j.name}.png`))) shot[j.name] = join(OUT, `${j.name}.png`)
const has = (...n) => n.every((x) => shot[x])
if (has('now-auto-air-1280-warm', 'auto-air-1280-home-warm')) {
  await compose('auto-air-before-after', [
    { f: shot['now-auto-air-1280-warm'], cap: '现在：自动图空压站', note: '设备沿一条斜线排开，没有管道（储气罐没有 in1…in3 接口）' },
    { f: shot['auto-air-1280-home-warm'], cap: '目标：按 2D 推出摆位（derivePlace）', note: '3 台空压机成列、各一根支路进储气罐；总管、车间按 2D 顺序排开' },
  ], 2, 960, 600, '自动生成的空压站 · 前后对比（1280×800 暖色）')
}
if (has('now-air-1280-warm', 'air-1280-home-warm', 'now-chiller-1280-dark', 'chiller-1280-home-dark')) {
  await compose('now-vs-target', [
    { f: shot['now-air-1280-warm'], cap: '现在 · 空压站 st-demo-01（旧套件路径）' },
    { f: shot['air-1280-home-warm'], cap: '目标 · 同一站走模型库，摆位从 2D 推' },
    { f: shot['now-chiller-1280-dark'], cap: '现在 · 冷站 st-chiller-01（深色）' },
    { f: shot['chiller-1280-home-dark'], cap: '目标 · 同一站、同一手写摆位' },
  ], 2, 960, 600, '现在 vs 目标（同数据、同显卡、同分辨率）')
}
if (dispM) {
  const pct = (m) => `${m.h} px（${Math.round((m.h / 800) * 100)}%）`
  await compose('display-1280-before-after', [
    { f: shot['display-1280x800-before'], cap: '现在：展示模式 1280×800（冷站，2D）', note: `工艺图高 ${pct(dispM[0])}：标题和指标分两行、信息卡每张 5–6 行` },
    { f: shot['display-1280x800-after'], cap: '修复后：只改样式（display-fix.css）', note: `工艺图高 ${pct(dispM[1])}：标题指标一行、信息卡一行、图例一行；验收线 ≥ 65%` },
  ], 2, 960, 600, '1280 展示模式 · 2D 修复前后（方案 §4）')
}
await browser.close()
