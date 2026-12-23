// 手机端检查（规划 1.4、P1-19）：按 mobile-pages.mjs 的清单，在 390 / 430 / 横屏三个视口下逐页打开，
// 查三件事：① 没有横向溢出（页面不能横向滚动，也没有内容伸出视口或被局部容器裁掉，见 measure）；② 没有白屏（路由内容区里有看得见的字，见 contentSel）；③ 没有未捕获的 JS 错误。
// 数据用开发模式的内置假数据（vite dev，不连后端），所以 CI 里不需要库、不需要账号，也不碰线上。
//
// 在 CI 跑（.github/workflows/ci.yml 的 web-mobile 任务）。本地：
//   cd web && npm run test:mobile            # 自己起 dev server，跑完关掉
//   BASE=http://localhost:5173 node tests/e2e/mobile-overflow.e2e.mjs   # 用已经起着的 dev server
//   SHOTS=/tmp/shots ...                     # 每页存一张截图（PR 里要贴窄屏截图时用）
//   ONLY=设备配置 ...                         # 只跑名字里带这几个字的页面
//   VP=390 ...                               # 只跑这一个视口（名字见 mobile-pages.mjs 的 VIEWPORTS），本地反复试的时候用
//   MOBILE_CONCURRENCY=4 ...                 # 同时开几页（默认 4，CI 也用 4）；1 = 一页一页来，查并发相关的问题时用
// 失败时退出码 1，并把出问题那一页的截图存到 SHOTS（默认 tests/e2e/shots-failed，CI 会当产物上传）。
// 并发：预热、逐页量、自检都按 MOBILE_CONCURRENCY 同时开几页，每一页都在自己新开的浏览器上下文里（不共用 localStorage /
// 假数据状态）。输出顺序和清单不一样，每行都带「视口 页面名」；有失败时最后按清单顺序（视口 → 页 → 自检）把 FAIL 行再打印一遍，
// 最后一行是总用时。预热出错不算失败，每页打一行「预热失败 地址：原因」。
//
// 这里只查「溢出 / 白屏 / 报错」这三样能自动判定的；字号、可点区域、抽屉这些仍然靠评审看截图。
// 例外：清单里带 strict 的页面（P1-01 起），在 390 / 430 两个竖屏视口下另外量 strict 列出的那几块：
// 字号 ≥ 12px、输入框字号 ≥ 16px（小于 16px 时 iOS 聚焦会放大页面）、可点的东西宽高 ≥ 40px、块里没有要横向滚动才看得全的容器，见 strictCheck。
import { createRequire } from 'node:module'
import { mkdir, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { spawn } from 'node:child_process'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { PAGES, VIEWPORTS } from './mobile-pages.mjs'
import { pool, concurrency, inListOrder, runSplit, readyTimeout } from './pool.mjs'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright')
const HERE = dirname(fileURLToPath(import.meta.url))
const SHOTS_ALL = process.env.SHOTS || ''
const SHOTS = SHOTS_ALL || join(HERE, 'shots-failed')
const ONLY = process.env.ONLY || ''
const N = concurrency(process.env.MOBILE_CONCURRENCY)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

let failed = 0, measured = 0   // measured：量了几个「页 × 视口」（清单里有的页只在自己的视口量）
const fails = []   // 失败信息，最后按清单顺序再打印一遍（并发时上面的 FAIL 行是按完成顺序出来的）
const fail = (m) => { failed++; fails.push(m); console.log('FAIL ' + m) }

// 没给 BASE 就自己起一个 dev server（不设 VITE_API_TARGET → /api 不通 → 前端用内置假数据）。
// 端口让系统挑一个空的：固定端口被别的 dev server 占着时，会悄悄测到别人的代码（自审建议 4）
const freePort = () => new Promise((res, rej) => { const s = createServer(); s.once('error', rej); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => res(port)) }) })
async function devServer() {
  if (process.env.BASE) return { base: process.env.BASE.replace(/\/$/, ''), stop: () => {}, restart: async () => {} }
  const env = { ...process.env }; delete env.VITE_API_TARGET
  const port = await freePort(), base = `http://127.0.0.1:${port}`
  let p = null
  const exited = () => new Promise((res) => { if (!p || p.exitCode != null || p.signalCode) res(); else p.once('exit', res) })
  const start = async () => {
    p = spawn('npx', ['vite', '--port', String(port), '--strictPort', '--host', '127.0.0.1'], { cwd: join(HERE, '../..'), env, stdio: ['ignore', 'pipe', 'pipe'] })
    const me = p
    let log = ''; me.stdout.on('data', (d) => { log += d }); me.stderr.on('data', (d) => { log += d })
    for (let i = 0; i < 120; i++) {
      if (me.exitCode != null) throw new Error('dev server 起不来：\n' + log)
      try { if ((await fetch(base + '/')).ok && me.exitCode == null) return } catch {}
      await sleep(500)
    }
    me.kill(); throw new Error('dev server 60 秒没起来：\n' + log)
  }
  const stop = async () => { if (p) { p.kill(); await exited() } }
  await start()
  return { base, stop, restart: async () => { await stop(); await start() } }
}

// 路由内容区：白屏判定和「等页面渲染出来」都只看这一块里**看得见**的字，页头、侧栏、底部导航不算。
// 管理平台登录后的页面是外壳 main[data-slot=sidebar-inset] 里面那层 <main>；看板各页自己的根是 <main>；
// 根不是 <main> 的页面在清单里用 content 指明。找不到这一块 = 0 个字 = 白屏。
const contentSel = (pg) => pg.content || (pg.app === 'admin' && !pg.public ? 'main[data-slot=sidebar-inset] main' : 'main')
// 每个页面加载前注入：数某个容器里看得见的字（display:none / visibility:hidden / opacity:0 的不算，祖先上的也算）
const INIT = (theme) => {
  try { localStorage.setItem('newco.adminMock', '1'); if (theme) localStorage.setItem('newco.theme', theme); sessionStorage.setItem('newco.admin.alive', '1') } catch {}
  window.__visibleText = (sel) => {
    const root = document.querySelector(sel)
    if (!root) return 0
    let n = 0
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    while (w.nextNode()) {
      const t = w.currentNode.nodeValue.trim(), el = w.currentNode.parentElement
      if (t && el && el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) n += t.length
    }
    return n
  }
}
const MIN_TEXT = 20
// 清单里的 storage：这一页加载前写进 localStorage。每一页都是新开的浏览器上下文，量完不用删，带不到别的页
// 清单里的 cores：报给页面的 CPU 核数（手机 3D 要 ≥ 6 核才开，twin/quality.js；CI 机器 4 核，要量 3D 的页按 8 核报）
const withStorage = async (page, pg) => {
  if (pg.cores) await page.addInitScript((n) => Object.defineProperty(Navigator.prototype, 'hardwareConcurrency', { get: () => n }), pg.cores)
  if (pg.storage) await page.addInitScript((kv) => { for (const [k, v] of Object.entries(kv)) localStorage.setItem(k, v) }, pg.storage)
}

// 量横向溢出，三种办法都用：
// ① 文档和 <main> 的 scrollWidth > clientWidth；
// ② 逐个元素看有没有伸出视口。光靠 ① 不够：html / body / .app 上有 overflow-x: clip（base.css、tailwind.css），
//    伸出去的内容直接被裁掉，scrollWidth 不变，页面不能横向滚动，但右边的内容看不到也点不到（实测：把看板一页的
//    <main> 设成 min-width 640px，① 量不出来）。
// ② 的口径：元素有一部分在视口里、另一部分超出视口左边或右边 1px 以上，就算伸出去了；除非它外面有一层
//    「自己没超出视口、也不是铺满视口的外壳」的容器接住，接住只认两种：
//    a 能横向滚动的（overflow-x: auto / scroll，例如表格外面那层）：内容还够得着；
//    b 有意截断文字的（hidden / clip，并且从元素到这层容器之间有 text-overflow: ellipsis 或 line-clamp）。
//    其余的 hidden / clip 不算接住：内容滚不到，就是被裁没了（例如表格外层的滚动被改成了 hidden）。
//    position: fixed 的元素不受祖先裁剪，直接按视口算。清单里 ignore 列出的选择器（纯装饰）整块跳过。
// ③ 局部裁剪容器自己的 scrollWidth > clientWidth：② 只看元素的盒子，块级元素里不换行的长文字被 overflow: hidden 的卡片
//    裁掉时，文字所在的块本身并不宽，② 量不到。有意截断（省略号 / line-clamp）的、铺满视口的外壳、很小的元素（图标、进度条）不算。
const measure = (page, ignore = [], content = 'main') => page.evaluate(({ ignore, content }) => {
  const d = document.documentElement, m = document.querySelector('main[data-slot=sidebar-inset]') || document.querySelector('main')
  const vw = d.clientWidth, vh = window.innerHeight
  const skip = ignore.flatMap((sel) => [...document.querySelectorAll(sel)])
  const truncates = (cs) => cs.textOverflow === 'ellipsis' || (cs.webkitLineClamp && cs.webkitLineClamp !== 'none')
  const out = new Set()
  for (const el of document.body.querySelectorAll('*')) {
    const r = el.getBoundingClientRect()
    if (!r.width || !r.height || r.left >= vw || r.right <= 0) continue          // 整块在视口外（收起的抽屉等）
    if (r.right <= vw + 1 && r.left >= -1) continue
    const cs = getComputedStyle(el)
    if (cs.visibility === 'hidden' || cs.display === 'none' || Number(cs.opacity) === 0) continue
    if (skip.some((s) => s.contains(el))) continue
    let caught = false, trunc = truncates(cs)
    if (cs.position !== 'fixed') for (let p = el.parentElement; p && p !== document.body && p !== d; p = p.parentElement) {
      const pcs = getComputedStyle(p), o = pcs.overflowX
      trunc = trunc || truncates(pcs)
      if (o === 'visible') continue
      const pr = p.getBoundingClientRect()
      if (pr.right > vw + 1 || pr.left < -1) continue                            // 这层容器自己也伸出去了
      if (pr.width >= vw - 1 && pr.height >= vh - 1) continue                    // 铺满视口的外壳：正是把问题藏起来的那一层
      // 第一层在视口内的非 visible 容器说了算：它能滚 / 是有意截断 → 接住；否则内容就是被它裁掉了，再外面的滚动容器也救不回来
      caught = o === 'auto' || o === 'scroll' || trunc; break
    }
    if (!caught) out.add(el)
  }
  // 只报最外层的那几个（子元素跟着父元素一起伸出去，不重复报）
  const tops = [...out].filter((el) => !out.has(el.parentElement))
  const show = tops.slice(0, 3).map((el) => {
    const r = el.getBoundingClientRect()
    return `<${el.tagName.toLowerCase()}${el.dataset?.testid ? ' data-testid=' + el.dataset.testid : ''} class="${String(el.className?.baseVal ?? el.className ?? '').slice(0, 60)}"> ${Math.round(r.left)}–${Math.round(r.right)}px`
  })
  // ③ 被局部 hidden / clip 容器裁掉的内容
  const clipped = []
  for (const el of document.body.querySelectorAll('*')) {
    if (el.clientWidth < 40 || el.scrollWidth <= el.clientWidth + 1) continue
    const cs = getComputedStyle(el)
    if ((cs.overflowX !== 'hidden' && cs.overflowX !== 'clip') || truncates(cs) || cs.visibility === 'hidden') continue
    if (!el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) continue
    const r = el.getBoundingClientRect()
    if (!r.width || !r.height || r.right <= 0 || r.left >= vw) continue
    if (r.width >= vw - 1 && r.height >= vh - 1) continue                        // 外壳
    if (skip.some((s) => s.contains(el) || el.contains(s))) continue
    // 里面的内容如果全是有意截断的（子元素带省略号），不算
    if ([...el.querySelectorAll('*')].some((k) => truncates(getComputedStyle(k)) && k.scrollWidth > k.clientWidth)) continue
    clipped.push(`<${el.tagName.toLowerCase()}${el.dataset?.testid ? ' data-testid=' + el.dataset.testid : ''} class="${String(el.className?.baseVal ?? el.className ?? '').slice(0, 60)}"> 内容宽 ${el.scrollWidth} / 可见 ${el.clientWidth}`)
  }
  return { vw, doc: d.scrollWidth, docClient: d.clientWidth, main: m ? m.scrollWidth : 0, mainClient: m ? m.clientWidth : 0, out: tops.length, tops: show,
    clip: clipped.length, clips: clipped.slice(0, 3), text: window.__visibleText(content) }
}, { ignore, content })
// strict：只量清单里指明的那几块（选择器），不量整页——页面上别的部分还没按这三条改过。
// 口径：① 直接包着字的看得见的元素，字号 ≥ 12px；② input / textarea / select 字号 ≥ 16px；
// ③ 按钮、链接、输入框、下拉、下拉展开后的选项、勾选框的盒子宽高都 ≥ 40px（禁用的也算，启用后就要点）。1px 的无障碍隐藏元素不算。
// 下拉展开后的选项挂在 body 下、不在页面那一块里：要量就在清单里加一项，最后一步点开下拉，strict 写 [role=listbox]。
// ④ 块里（含它自己）没有内容比自己宽的横向滚动容器：整页的溢出检查放过「能横向滚动的表格」，改成卡片的块不许再靠横向滚动。
const TOUCH_MIN = 40, FONT_MIN = 12, INPUT_FONT_MIN = 16
const strictCheck = (page, roots) => page.evaluate(({ roots, TOUCH_MIN, FONT_MIN, INPUT_FONT_MIN }) => {
  const bad = []
  const box = (el) => el.getBoundingClientRect()
  const vis = (el) => el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) && box(el).width > 1 && box(el).height > 1
  const name = (el) => `<${el.tagName.toLowerCase()}${el.dataset?.testid ? ' data-testid=' + el.dataset.testid : ''}>「${(el.getAttribute('aria-label') || el.placeholder || el.textContent || '').trim().slice(0, 14)}」`
  const px = (el) => parseFloat(getComputedStyle(el).fontSize)
  for (const sel of roots) {
    const root = [...document.querySelectorAll(sel)].find(vis)
    if (!root) { bad.push(`找不到看得见的 ${sel}`); continue }
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), seen = new Set()
    while (w.nextNode()) {
      const el = w.currentNode.parentElement
      if (!w.currentNode.nodeValue.trim() || seen.has(el) || !vis(el)) continue
      seen.add(el)
      if (px(el) < FONT_MIN) bad.push(`字号 ${px(el)}px 小于 ${FONT_MIN}px：${name(el)}`)
    }
    for (const el of root.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=hidden]), textarea, select'))
      if (vis(el) && px(el) < INPUT_FONT_MIN) bad.push(`输入框字号 ${px(el)}px 小于 ${INPUT_FONT_MIN}px：${name(el)}`)
    for (const el of root.querySelectorAll('button, a[href], input:not([type=hidden]), textarea, select, [role=button], [role=combobox], [role=checkbox], [role=tab], [role=option]')) {
      if (!vis(el)) continue
      const r = box(el)
      if (r.width < TOUCH_MIN - 0.5 || r.height < TOUCH_MIN - 0.5) bad.push(`可点区域 ${Math.round(r.width)}×${Math.round(r.height)} 小于 ${TOUCH_MIN}px：${name(el)}`)
    }
    for (const el of [root, ...root.querySelectorAll('*')]) {
      const o = getComputedStyle(el).overflowX
      if ((o === 'auto' || o === 'scroll') && vis(el) && el.scrollWidth > el.clientWidth + 1) bad.push(`要横向滚动才看得全（内容宽 ${el.scrollWidth} / 可见 ${el.clientWidth}）：<${el.tagName.toLowerCase()} class="${String(el.className).slice(0, 40)}">`)
    }
  }
  return bad
}, { roots, TOUCH_MIN, FONT_MIN, INPUT_FONT_MIN })
// twin：工艺图（svg.tw2d）里的字（计划 §9.3 第 2 条，窄手机不横滑）：
// ① 按 1:1 或更大画（svg 实际宽 ≥ viewBox 宽），字不会被缩小；② 屏幕上的字号 ≥ 12px（按 SVG 缩放后算），没有例外；
// ③ 每台设备的字都在它自己的占位框（.tw-hit 外扩 3；罐的读数行外扩 5，见下）里，不出卡片；④ 不同设备的字互不重叠；⑤ 字都在图里（不出 svg）；
// ⑥ 处理段小图标行（.tw-row）的两行说明（「后处理」、压降）在行框里、互不重叠，也不压行里的小图标
// twin: 'font' 只查 ②④⑤（冷站坐标图：泵、流量计的字本来就写在占位外面）
const twinCheck = (page, mode) => page.evaluate((mode) => {
  if (mode?.list) {   // 手机清单：字 ≥ 12、可点的行高 ≥ 40、名字和读数不被裁、行不出框；4 台时一屏内看到供气压力，7 台不超过一屏半（mode.list = 几屏）
    const bad = [], L = [...document.querySelectorAll('[data-testid=twin-list]')].find((e) => e.checkVisibility())
    if (!L) return ['找不到手机清单']
    const box = L.getBoundingClientRect()
    for (const e of L.querySelectorAll('h3,span,small,p,em')) { if (!e.textContent.trim() || !e.checkVisibility()) continue
      const fs = parseFloat(getComputedStyle(e).fontSize), r = e.getBoundingClientRect(); if (fs < 11.99) bad.push(`字号 ${fs}：「${e.textContent.trim().slice(0, 12)}」`)
      if (r.left < box.left - 1 || r.right > box.right + 1) bad.push(`字出了清单：「${e.textContent.trim().slice(0, 12)}」`) }
    for (const b of L.querySelectorAll('button.twg-c')) { const r = b.getBoundingClientRect(), n = b.querySelector('.n'), v = b.querySelector('.v,.rt'), t = b.querySelector('.t'); if (r.height < 40) bad.push(`${b.dataset.id} 行高 ${r.height}`)
      if (n.scrollWidth > n.clientWidth + 1 && n.textContent.length < 9) bad.push(`${b.dataset.id} 名字被裁：「${n.textContent}」`)
      if (v && v.getBoundingClientRect().right > r.right) bad.push(`${b.dataset.id} 读数出框`)
      if (v && t && t.getBoundingClientRect().right > v.getBoundingClientRect().left + 0.5) bad.push(`${b.dataset.id} 状态压到读数`) }
    const h = L.querySelector('.twg-c.big')?.getBoundingClientRect(), room = innerHeight - 60 - 56   // 减去顶栏和底栏
    if (!h || !/\d/.test(L.querySelector('.twg-c.big .v, .twg-c.big .rt')?.textContent || '')) { if (mode.list < 9) bad.push('找不到供气总管那一行，或那一行没有压力数') }
    else if (h.bottom - box.top > room * mode.list) bad.push(`供气压力在第 ${((h.bottom - box.top) / room).toFixed(2)} 屏，应 ≤ ${mode.list}`)
    return bad
  }
  const bad = [], svg = [...document.querySelectorAll('svg.tw2d, svg.tsc')].find((s) => s.checkVisibility())
  if (!svg) return ['找不到看得见的工艺图']
  const vb = svg.viewBox.baseVal, sr = svg.getBoundingClientRect(), k = sr.width / vb.width
  if (k < 0.999) bad.push(`工艺图被缩小了：实际宽 ${sr.width.toFixed(1)} / viewBox ${vb.width}`)
  const boxes = []
  for (const t of svg.querySelectorAll('text')) {
    if (!t.textContent.trim() || !t.checkVisibility()) continue
    const fs = parseFloat(getComputedStyle(t).fontSize) * k
    if (fs < 11.99) bad.push(`字号 ${fs.toFixed(1)}px 小于 12px：「${t.textContent.trim().slice(0, 12)}」（${[...t.classList].join(' ')}）`)
    const r = t.getBoundingClientRect(), node = t.closest('.tw-node')
    if (r.left < sr.left - 0.5 || r.right > sr.right + 0.5) bad.push(`字出了图：「${t.textContent.trim().slice(0, 12)}」${Math.round(r.left - sr.left)}–${Math.round(r.right - sr.left)} / 图宽 ${Math.round(sr.width)}`)
    if (node) {
      const h = node.querySelector(':scope > .tw-hit').getBoundingClientRect()
      // 外扩 3 的余量：.tw-hit 四周本来就各缩了 2。罐的读数行外扩 5：字宽是估算的（tw()），390 宽时「0.6xx MPa(G) 实测」
      // 实际比估算宽，左边超出占位框 2 px（老样子，390 的输出按要求不动；不压别的东西，见 ④）
      const m = t.classList.contains('tw-drop-t') ? 26 : t.classList.contains('tw-val') && node.classList.contains('tw-t-tank') ? 5 : 3   // 总管下面的压降往进口那头伸，故意伸出占位（twin/fit.js 给它留了地方；压没压到别的看 ④ 和 twin-fit）
      if (mode !== 'font' && (r.left < h.left - m || r.right > h.right + m || r.top < h.top - m || r.bottom > h.bottom + m)) bad.push(`字出了 ${node.dataset.id} 的占位框：「${t.textContent.trim().slice(0, 12)}」`)
      boxes.push({ id: node.dataset.id, r, s: t.textContent.trim().slice(0, 12) })
    }
  }
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const a = boxes[i], b = boxes[j]
    if (a.id !== b.id && a.r.left < b.r.right - 0.5 && b.r.left < a.r.right - 0.5 && a.r.top < b.r.bottom - 0.5 && b.r.top < a.r.bottom - 0.5) bad.push(`${a.id}「${a.s}」和 ${b.id}「${b.s}」的字重叠`)
  }
  // ⑥ 处理段小图标行
  const hit = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5
  for (const row of svg.querySelectorAll('.tw-row')) {
    const box = row.querySelector('.tw-row-bg').getBoundingClientRect(), ts = [...row.querySelectorAll(':scope > text')].filter((t) => t.textContent.trim())
    const icons = [...svg.querySelectorAll('.tw-node.tw-mini')].filter((n) => { const r = n.getBoundingClientRect(); return r.top < box.bottom && r.bottom > box.top })
      .flatMap((n) => [...n.querySelectorAll('rect.tw-tile, text')].map((e) => ({ id: n.dataset.id, r: e.getBoundingClientRect() })))
    for (const t of ts) {
      const r = t.getBoundingClientRect(), s = t.textContent.trim().slice(0, 14)
      if (r.left < box.left - 0.5 || r.right > box.right + 0.5 || r.top < box.top - 0.5 || r.bottom > box.bottom + 0.5) bad.push(`处理段行的字出了行框：「${s}」`)
      for (const ic of icons) if (hit(r, ic.r)) bad.push(`处理段行的字「${s}」压到了小图标 ${ic.id}`)
    }
    for (let i = 0; i < ts.length; i++) for (let j = i + 1; j < ts.length; j++) if (hit(ts[i].getBoundingClientRect(), ts[j].getBoundingClientRect())) bad.push(`处理段行的两行字重叠：「${ts[i].textContent.trim().slice(0, 8)}」「${ts[j].textContent.trim().slice(0, 8)}」`)
  }
  return bad
}, mode)
// 清单里的一步操作：{ click: 选择器 } 点一下（只认看得见的第一个）；{ fill: 选择器, value } 往输入框里填字；
// { upload: 选择器, file: 相对 web/ 的路径 } 给文件选择框塞一个文件（隐藏的 <input type=file> 也行）；{ select: 选择器, value: { label } } 下拉（ChoiceSelect）选一项：点开再点那一项（只认看得见的第一个）
const doStep = (page, st) => (st.upload ? page.locator(st.upload).first().setInputFiles(join(HERE, '../..', st.file), { timeout: 10000 })
  : st.select ? page.locator(st.select).filter({ visible: true }).first().click({ timeout: 10000 }).then(() => page.getByRole('option', { name: st.value.label ?? st.value, exact: true }).click({ timeout: 10000 }))
  : st.fill ? page.locator(st.fill).filter({ visible: true }).first().fill(st.value, { timeout: 10000 })
  : page.locator(st.click).filter({ visible: true }).first().click({ timeout: 10000 }))
const overflow = (w) => w.doc > w.docClient || w.main > w.mainClient || w.out > 0 || w.clip > 0
const describe = (w) => [w.doc > w.docClient ? `文档 ${w.doc}/${w.docClient}` : '', w.main > w.mainClient ? `main ${w.main}/${w.mainClient}` : '', w.out ? `${w.out} 处伸出视口（宽 ${w.vw}）：${w.tops.join('；')}` : '', w.clip ? `${w.clip} 处内容被裁掉：${w.clips.join('；')}` : ''].filter(Boolean).join('，')
// 等页面渲染出来：路由内容区里有看得见的字了（页头先出来不算），再留一点时间给图表和过渡。等不到不在这里报，
// 交给后面的白屏判定。不等「网络空闲」：管理平台会在后台一个个预取分包，每页要 4 秒多才空闲，而数据是假数据、不走网络
const settle = async (page, content, timeout = 20000) => {
  await page.waitForFunction(({ sel, min }) => window.__visibleText && window.__visibleText(sel) >= min, { sel: content, min: MIN_TEXT }, { timeout }).catch(() => {})
  await page.waitForLoadState('networkidle', { timeout: 1200 }).catch(() => {})
  await sleep(500)
}

async function main() {
  const t0 = Date.now(), secs = () => Math.round((Date.now() - t0) / 1000)
  let order = []
  if (!SHOTS_ALL) await rm(SHOTS, { recursive: true, force: true })   // 默认目录只留这一次失败的截图
  await mkdir(SHOTS, { recursive: true })
  const srv = await devServer()
  let browser
  try { browser = await chromium.launch({ channel: process.env.CH || undefined }) } catch (e) { await srv.stop(); throw e }
  // 清单里带 gl 的页（要量 3D 的）：CI（Linux、没有 GPU）上另起一个带 ANGLE + SwiftShader 软件 WebGL 的浏览器，只给这几页用（#193）。
  // 不给所有页用：软件合成慢，别的页弹窗进场动画会被量在半路（CI 上 39px 高的按钮、伸出视口的表单）。本机有 GPU，同一个浏览器
  let glBrowser = browser
  if (process.platform === 'linux' && PAGES.some((p) => p.gl && (!ONLY || p.name.includes(ONLY)))) {
    glBrowser = await chromium.launch({ channel: process.env.CH || undefined, args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'] })
  }
  // 起着的确实是本项目的 dev server（不是别的东西占着这个地址）
  const home = await (await fetch(srv.base + '/admin.html')).text().catch(() => '')
  if (!home.includes('/src/admin/main.js')) { await browser.close(); await srv.stop(); throw new Error(`${srv.base} 不是本项目的 dev server（/admin.html 里没有 /src/admin/main.js）`) }
  const url = (pg) => srv.base + (pg.app === 'admin' ? '/admin.html#' : '') + pg.path + (pg.query || '')
  const pages = PAGES.filter((p) => !ONLY || p.name.includes(ONLY))
  if (!pages.length) fail(`清单里没有名字带「${ONLY}」的页面`)
  // 每一页（预热、量、自检的每一项）都在自己新开的浏览器上下文里：并发时页面之间不共用 localStorage / sessionStorage / 假数据状态，
  // 也就不需要量完再把清单里的 storage 删掉。手机视口 + 触屏；管理平台的假数据开关和「会话还在」标记（同 list-layout.e2e.mjs）
  const inCtx = async ({ gl, ...opts }, theme, fn) => {
    const ctx = await (gl ? glBrowser : browser).newContext(opts)
    try { await ctx.addInitScript(INIT, theme); return await fn(await ctx.newPage()) } finally { await ctx.close().catch(() => {}) }
  }
  const mobile = (vp) => ({ viewport: { width: vp.width, height: vp.height }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 })
  console.log(`并发 ${N}（MOBILE_CONCURRENCY）`)
  try {
    // 预热：vite dev 第一次打开某一页要现编译它的模块，碰到新依赖还会重新预构建并刷新页面，冷启动时一页可能要十几秒
    // （CI 上第一个管理平台页面就因此被量成了白屏）。先把清单里的页面各开一遍、不量，后面再量就都是热的
    {
      const seen = new Set(), todo = pages.filter((pg) => !seen.has(url(pg)) && seen.add(url(pg)))
      // 预热出错不算失败（后面量的时候还会再开），但每页打一行第一个错误，排查冷启动问题时有线索
      await pool(todo, N, async (pg) => {
        let err = null
        const note = (e) => { err = err || e }
        await inCtx({ viewport: { width: 390, height: 844 }, gl: pg.gl }, null, async (page) => {
          await withStorage(page, pg)
          if (pg.public) await page.route('**/api/auth/me', (r) => r.fulfill({ status: 401, contentType: 'application/json', body: '{"detail":"未登录"}' }))
          await page.goto(url(pg), { waitUntil: 'domcontentloaded', timeout: 90000 }).catch(note)
          await settle(page, contentSel(pg), 60000)
          for (const st of pg.steps || []) { await doStep(page, st).catch(note); await settle(page, contentSel(pg)) }
        }).catch(note)
        if (err) console.log(`预热失败 ${url(pg)}：${String(err.message || err).split('\n')[0]}`)
      })
      // 预热过程中 vite 会陆续发现新依赖、重新预构建。实测冷启动时这之后偶尔出现同一个库的新旧两份同时被加载
      // （运营概览的 ECharts 报 Cannot read properties of undefined (reading '__ec_inner_…')），和被测代码无关。
      // 自己起的 dev server 预热完重启一次：依赖缓存（node_modules/.vite）已经齐了，重启后不再重新预构建
      await srv.restart()
      console.log(`预热完成（${seen.size} 个地址，${secs()} 秒）`)
    }
    const vps = VIEWPORTS.filter((v) => !process.env.VP || v.name === process.env.VP)
    const jobs = [], tags = []   // tags：每一项的「视口 页面名」，按清单顺序（视口 → 页 → 自检），最后排失败汇总用
    // ① 逐页量。每一行输出都带「视口 页面名」，并发时输出顺序和清单不同，但失败信息能对上是哪一页哪个视口
    // 清单里写了 viewports 的页只在它自己的视口量（比如 700 宽的大屏手机横屏），其余每个标准视口都量
    const pairs = [...vps.flatMap((vp) => pages.filter((p) => !p.viewports).map((pg) => [vp, pg])),
      ...pages.filter((p) => p.viewports).flatMap((pg) => pg.viewports.filter((v) => !process.env.VP || v.name === process.env.VP).map((vp) => [vp, pg]))]
    measured = pairs.length
    for (const [vp, pg] of pairs) tags.push({ vp, tag: `${vp.name} ${pg.name}` }), jobs.push({ gl: !!pg.gl, run: () => inCtx({ ...mobile(vp), gl: pg.gl }, 'light', async (page) => {
      const tag = `${vp.name} ${pg.name}`
      await withStorage(page, pg)
      const errors = []
      // 登录页：假数据模式下 /api/auth/me 不通会直接给开发用户、跳走；这里明确回 401 = 未登录
      if (pg.public) await page.route('**/api/auth/me', (r) => r.fulfill({ status: 401, contentType: 'application/json', body: '{"detail":"未登录"}' }))
      page.on('pageerror', (e) => errors.push(String(e.message || e).split('\n')[0]))
      try {
        await page.goto(url(pg), { waitUntil: 'domcontentloaded' })
        await settle(page, contentSel(pg))
        for (const s of pg.steps || []) { await doStep(page, s); await settle(page, contentSel(pg)) }
        if (pg.ready) { await page.locator(pg.ready).filter({ visible: true }).first().waitFor({ state: 'visible', timeout: readyTimeout(pg) }); await sleep(400) }   // 多等一下：对话框的进场动画带缩放，没放完量出来的尺寸偏小
        // 没有被守卫踢到别的页面（踢走了量的就不是这一页）
        const at = pg.app === 'admin' ? new URL(page.url()).hash.slice(1).split('?')[0] : new URL(page.url()).pathname
        if (at !== pg.path) throw new Error(`打开的是 ${pg.path}，停在了 ${at || '/'}`)
        const w = await measure(page, pg.ignore, contentSel(pg))
        const shot = () => page.screenshot({ path: join(SHOTS, `${tag.replace(/[^\w一-龥]+/g, '-')}.png`) }).catch(() => {})
        const problems = []
        if (w.text < MIN_TEXT) problems.push(`内容区（${contentSel(pg)}）里看得见的字只有 ${w.text} 个，白屏或没渲染出来`)
        if (errors.length) problems.push(`JS 报错：${[...new Set(errors)].slice(0, 3).join(' | ')}`)
        const over = overflow(w)
        if (over && !pg.known) problems.push(`横向溢出 ${describe(w)}`)
        if (!over && pg.known && vp === VIEWPORTS[0]) problems.push(`已经不溢出了，请把清单里的 known 去掉（原因写的是：${pg.known}）`)
        if (pg.strict && vp.width < vp.height) for (const m of await strictCheck(page, pg.strict)) problems.push(m)
        for (const s of pg.fullWidth || []) {   // 这几块要贴着左边、和视口一样宽（底部面板）
          const b = await page.locator(s).filter({ visible: true }).first().boundingBox()
          if (!b || Math.abs(b.x) > 1 || Math.abs(b.width - vp.width) > 1) problems.push(`${s} 应该满宽、贴左边：现在 left ${b ? Math.round(b.x) : '—'}、宽 ${b ? Math.round(b.width) : '—'}（视口 ${vp.width}）`)
        }
        for (const s of pg.noScroll || []) {   // 这几块自己不许横滑（工艺图在自己的滚动容器里横滑，页面级检查量不到）
          const r = await page.locator(s).filter({ visible: true }).first().evaluate((el) => ({ sw: el.scrollWidth, cw: el.clientWidth, cls: el.className })).catch(() => null)
          if (!r) problems.push(`找不到看得见的 ${s}`)
          else if (/\btw2d-scroll\b/.test(r.cls) || r.sw > r.cw) problems.push(`${s} 要横向滚动：内容宽 ${r.sw} / 可见 ${r.cw}${/\btw2d-scroll\b/.test(r.cls) ? '，进了横滑模式（tw2d-scroll）' : ''}`)
        }
        if (pg.twin) for (const m of await twinCheck(page, pg.twin)) problems.push(m)
        if (pg.dock) {   // 这块在画框底部通栏（手机 3D 视角条）：贴左右、贴底（≤ 16 px）；画面上的设备标签一个都不压
          const { el, box } = pg.dock
          const r = await page.evaluate(({ el, box }) => {
            const e = document.querySelector(el), b = e?.closest(box)
            if (!e || !b) return null
            const q = e.getBoundingClientRect(), f = b.getBoundingClientRect()
            const hit = [...b.querySelectorAll('.tw3-lbl')].filter((l) => l.offsetParent && getComputedStyle(l).visibility !== 'hidden' && getComputedStyle(l).opacity !== '0').map((l) => [l.textContent.trim(), l.getBoundingClientRect()])
              .filter(([, a]) => a.right > q.left && a.left < q.right && a.bottom > q.top && a.top < q.bottom).map(([t]) => t)
            return { left: q.left - f.left, right: f.right - q.right, bottom: f.bottom - q.bottom, hit }
          }, { el, box })
          if (!r) problems.push(`找不到 ${el}（或它不在 ${box} 里）`)
          else {
            if ([r.left, r.right, r.bottom].some((v) => v < 0 || v > 16)) problems.push(`${el} 应在画框底部通栏：离左 ${Math.round(r.left)}、离右 ${Math.round(r.right)}、离底 ${Math.round(r.bottom)} px`)
            if (r.hit.length) problems.push(`${el} 压住了设备标签：${r.hit.join('、')}`)
          }
        }
        if (pg.minH) {   // 这块的高度下限（1280 展示模式的工艺图，组态孪生图-3D方案 §4）
          const h = await page.locator(pg.minH[0]).first().evaluate((el) => el.getBoundingClientRect().height).catch(() => 0)
          if (h < pg.minH[1]) problems.push(`${pg.minH[0]} 高 ${Math.round(h)} px，应 ≥ ${pg.minH[1]} px`)
        }
        if (problems.length) { await shot(); for (const m of problems) fail(`${tag}：${m}`) }
        else { if (SHOTS_ALL) await shot(); console.log(`${over ? 'known' : 'ok   '} ${tag}${over ? `（已知未适配：${pg.known}）${describe(w)}` : ''}${pg.empty ? `（只查了空状态：${pg.empty}）` : ''}`) }
      } catch (e) {
        await page.screenshot({ path: join(SHOTS, `${tag.replace(/[^\w一-龥]+/g, '-')}.png`) }).catch(() => {})
        fail(`${tag}：${String(e.message || e).split('\n')[0]}`)
      }
    }) })
    // ② 自检：故意造出问题，检查必须都能量出来；量不出来说明这个检查本身失效了，前面的「ok」都不可信。每个视口都做，每一项单独一页。
    // 溢出 6 种：A 往内容区塞一个 2000px 宽的块；B 把内容区自己撑到 900px（外层 overflow-x: clip 会把它裁掉，scrollWidth 不变）；
    //   C overflow: hidden 的卡片里放 900px 宽的表（表格外层丢了滚动）；D 滚动容器里再套一层 hidden 卡片；
    //   E 右对齐、比视口宽的浮层（左半边被裁）；F hidden 卡片里不换行的长文字（块本身不宽，只有文字被裁）。
    // 白屏 2 种：G 内容区清空；H 内容区 opacity: 0（字还在 DOM 里，但看不见）。
    // 反过来 I：能横向滚动的容器里放宽表、带省略号的长文字，不能报溢出也不能报白屏
    const CASES = [
      ['塞宽块', 'overflow', (sel) => { const el = document.createElement('div'); el.style.cssText = 'width:2000px;height:10px'; document.querySelector(sel).appendChild(el) }],
      ['撑宽内容区', 'overflow', (sel) => { document.querySelector(sel).style.minWidth = '900px' }],
      ['hidden 卡片里的宽表', 'overflow', (sel) => { const c = document.createElement('div'); c.style.cssText = 'overflow:hidden;width:300px;height:40px'; c.innerHTML = '<div style="width:900px;height:20px">x</div>'; document.querySelector(sel).prepend(c) }],
      ['滚动容器里的 hidden 卡片', 'overflow', (sel) => { const c = document.createElement('div'); c.style.cssText = 'overflow:auto;width:320px;height:60px'; c.innerHTML = '<div style="overflow:hidden;width:300px;height:40px"><div style="width:900px;height:20px">x</div></div>'; document.querySelector(sel).prepend(c) }],
      ['向左伸出的浮层', 'overflow', () => { const c = document.createElement('div'); c.style.cssText = 'position:fixed;top:0;right:0;width:' + (innerWidth + 200) + 'px;height:20px'; c.textContent = 'x'; document.body.appendChild(c) }],
      ['hidden 卡片里不换行的长文字', 'overflow', (sel) => { const c = document.createElement('div'); c.style.cssText = 'overflow:hidden'; c.innerHTML = '<p style="white-space:nowrap">' + '字'.repeat(120) + '</p>'; document.querySelector(sel).prepend(c) }],
      ['内容区清空', 'blank', (sel) => { document.querySelector(sel).innerHTML = '' }],
      ['内容区 opacity:0', 'blank', (sel) => { document.querySelector(sel).style.opacity = '0' }],
      ['不该报：滚动容器和省略号', 'none', (sel) => { const c = document.createElement('div'); c.innerHTML = '<div style="overflow-x:auto;width:300px"><div style="width:900px;height:20px">x</div></div><div style="width:300px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis"><span>' + '长'.repeat(200) + '</span></div><div style="width:300px;overflow:hidden"><p style="overflow:hidden;white-space:nowrap;text-overflow:ellipsis">' + '长'.repeat(200) + '</p></div>'; document.querySelector(sel).prepend(c) }],
    ]
    // 自检的一项：出异常（页面打不开等）也算失败，不能悄悄跳过
    const selftest = (vp, tag, fn) => tags.push({ vp, tag }) && jobs.push({ run: () => inCtx(mobile(vp), 'light', fn).catch((e) => fail(`${tag}：${String(e.message || e).split('\n')[0]}，自检没法做`)) })
    if (!ONLY) for (const vp of vps) for (const app of ['board', 'admin']) for (const [kind, expect, inject] of CASES) {
      const pg = PAGES.find((p) => p.app === app && !p.public)
      const sel = contentSel(pg), tag = `${vp.name} 自检（${pg.name}·${kind}）`
      selftest(vp, tag, async (page) => {
        await page.goto(url(pg), { waitUntil: 'domcontentloaded' }); await settle(page, sel)
        const before = await measure(page, pg.ignore, sel)
        await page.evaluate(inject, sel)
        const w = await measure(page, pg.ignore, sel)
        const got = { overflow: overflow(w), blank: w.text < MIN_TEXT }
        const want = { overflow: expect === 'overflow', blank: expect === 'blank' }
        if (overflow(before) || before.text < MIN_TEXT) fail(`${tag}：注入之前就有溢出或白屏，自检没法做`)
        else if (got.overflow !== want.overflow) fail(`${tag}：${want.overflow ? '造了溢出却没量出来' : '没有溢出却报了：' + describe(w)}，检查失效`)
        else if (got.blank !== want.blank) fail(`${tag}：${want.blank ? '内容区看不见了却没报白屏' : '内容还在却报了白屏'}（${w.text} 个字），检查失效`)
        else console.log(`ok    ${tag}：${expect === 'overflow' ? '能量出溢出' : expect === 'blank' ? '能报白屏' : '没有误报'}`)
      })
    }
    // strict 的自检（每个竖屏视口）：往 strict 那一块里塞一行 10px 的字、一个 30px 的按钮、一个 14px 字号的输入框、一个要横向滚动的宽表，四样都得被量出来；塞之前不能有问题
    // 自检用标了 selftest 的那一页（塞进去的东西不能挤坏原有内容：底栏这类一行排满的块不适合），没标就用第一个 strict 页
    const spg = PAGES.find((p) => p.selftest) || PAGES.find((p) => p.strict)
    if (!ONLY && spg) for (const vp of vps.filter((v) => v.width < v.height)) {
      const tag = `${vp.name} 自检（${spg.name}·strict）`
      selftest(vp, tag, async (page) => {
        await page.goto(url(spg), { waitUntil: 'domcontentloaded' }); await settle(page, contentSel(spg))
        for (const s of spg.steps || []) { await doStep(page, s); await settle(page, contentSel(spg)) }
        const before = await strictCheck(page, spg.strict)
        await page.evaluate((sel) => { const c = document.createElement('div'); c.innerHTML = '<span style="font-size:10px">小字</span><button style="width:30px;height:30px;font-size:12px">点</button><input aria-label="窄" style="font-size:14px;width:120px;height:44px"><div style="overflow-x:auto;width:200px"><div style="width:900px;height:20px"></div></div>'; document.querySelector(sel).prepend(c) }, spg.strict[0])
        const got = await strictCheck(page, spg.strict)
        const miss = ['字号 10px', '可点区域 30×30', '输入框字号 14px', '要横向滚动才看得全'].filter((k) => !got.some((m) => m.startsWith(k)))
        if (before.length) fail(`${tag}：注入之前就有问题，自检没法做：${before[0]}`)
        else if (miss.length || got.length !== 4) fail(`${tag}：造了 4 个问题，量出来 ${got.length} 个${miss.length ? `，漏了 ${miss.join('、')}` : ''}，检查失效`)
        else console.log(`ok    ${tag}：小字、小按钮、小字号输入框、横向滚动的宽表都能量出来`)
      })
    }
    order = vps.flatMap((vp) => tags.filter((t) => t.vp === vp).map((t) => t.tag))
    await runSplit(jobs, N)   // 要 WebGL 的页单独一队、一次一个（见 pool.mjs）
  } finally {
    if (glBrowser !== browser) await glBrowser.close(); await browser.close(); await srv.stop()
  }
  if (fails.length) { console.log('\n失败汇总（按清单顺序：视口 → 页 → 自检）：'); for (const m of inListOrder(fails, order)) console.log('FAIL ' + m) }
  console.log(failed ? `\n${failed} 项失败（截图在 ${SHOTS}）` : `\n全部通过（${pages.length} 页，共量了 ${measured} 个「页 × 视口」）`)
  console.log(`用时 ${secs()} 秒（并发 ${N}）`)
  process.exit(failed ? 1 : 0)
}
main().catch((e) => { console.error(e); process.exit(1) })
