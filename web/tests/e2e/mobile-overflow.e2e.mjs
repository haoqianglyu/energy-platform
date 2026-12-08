// 手机端检查（规划 1.4、P1-19）：按 mobile-pages.mjs 的清单，在 390 / 430 / 横屏三个视口下逐页打开，
// 查三件事：① 没有横向溢出（文档和 <main> 的 scrollWidth 不大于 clientWidth，并且没有元素伸出视口右边被裁掉，见 measure）；② 页面没有白屏；③ 没有未捕获的 JS 错误。
// 数据用开发模式的内置假数据（vite dev，不连后端），所以 CI 里不需要库、不需要账号，也不碰线上。
//
// 在 CI 跑（.github/workflows/ci.yml 的 web-mobile 任务）。本地：
//   cd web && npm run test:mobile            # 自己起 dev server，跑完关掉
//   BASE=http://localhost:5173 node tests/e2e/mobile-overflow.e2e.mjs   # 用已经起着的 dev server
//   SHOTS=/tmp/shots ...                     # 每页存一张截图（PR 里要贴窄屏截图时用）
//   ONLY=设备配置 ...                         # 只跑名字里带这几个字的页面
// 失败时退出码 1，并把出问题那一页的截图存到 SHOTS（默认 tests/e2e/shots-failed，CI 会当产物上传）。
//
// 这里只查「溢出 / 白屏 / 报错」这三样能自动判定的；字号、可点区域、抽屉这些仍然靠评审看截图。
import { createRequire } from 'node:module'
import { mkdir, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { spawn } from 'node:child_process'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { PAGES, VIEWPORTS } from './mobile-pages.mjs'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright')
const HERE = dirname(fileURLToPath(import.meta.url))
const SHOTS_ALL = process.env.SHOTS || ''
const SHOTS = SHOTS_ALL || join(HERE, 'shots-failed')
const ONLY = process.env.ONLY || ''
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

let failed = 0
const fail = (m) => { failed++; console.log('FAIL ' + m) }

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

// 量横向溢出，两种办法都用：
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
const measure = (page, ignore = []) => page.evaluate((ignore) => {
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
  // 内容区的字数（判白屏）：有 <main> 量 <main>，否则量整页。侧栏、页头的字不算（自审建议 2）
  const text = ((m || document.body).innerText || '').trim().length
  return { vw, doc: d.scrollWidth, docClient: d.clientWidth, main: m ? m.scrollWidth : 0, mainClient: m ? m.clientWidth : 0, out: tops.length, tops: show, text }
}, ignore)
const overflow = (w) => w.doc > w.docClient || w.main > w.mainClient || w.out > 0
const describe = (w) => [w.doc > w.docClient ? `文档 ${w.doc}/${w.docClient}` : '', w.main > w.mainClient ? `main ${w.main}/${w.mainClient}` : '', w.out ? `${w.out} 处伸出视口（宽 ${w.vw}）：${w.tops.join('；')}` : ''].filter(Boolean).join('，')
// 等页面渲染出来：内容区有字了，再留一点时间给图表和过渡。不等「网络空闲」：管理平台会在后台一个个预取分包，
// 每页要 4 秒多才空闲，而数据是假数据、不走网络
const settle = async (page, timeout = 20000) => {
  await page.waitForFunction(() => ((document.querySelector('main') || document.body).innerText || '').trim().length >= 20, null, { timeout }).catch(() => {})
  await page.waitForLoadState('networkidle', { timeout: 1200 }).catch(() => {})
  await sleep(500)
}

async function main() {
  if (!SHOTS_ALL) await rm(SHOTS, { recursive: true, force: true })   // 默认目录只留这一次失败的截图
  await mkdir(SHOTS, { recursive: true })
  const srv = await devServer()
  let browser
  try { browser = await chromium.launch({ channel: process.env.CH || undefined }) } catch (e) { await srv.stop(); throw e }
  // 起着的确实是本项目的 dev server（不是别的东西占着这个地址）
  const home = await (await fetch(srv.base + '/admin.html')).text().catch(() => '')
  if (!home.includes('/src/admin/main.js')) { await browser.close(); await srv.stop(); throw new Error(`${srv.base} 不是本项目的 dev server（/admin.html 里没有 /src/admin/main.js）`) }
  const url = (pg) => srv.base + (pg.app === 'admin' ? '/admin.html#' : '') + pg.path
  const pages = PAGES.filter((p) => !ONLY || p.name.includes(ONLY))
  if (!pages.length) fail(`清单里没有名字带「${ONLY}」的页面`)
  try {
    // 预热：vite dev 第一次打开某一页要现编译它的模块，碰到新依赖还会重新预构建并刷新页面，冷启动时一页可能要十几秒
    // （CI 上第一个管理平台页面就因此被量成了白屏）。先把清单里的页面各开一遍、不量，后面再量就都是热的
    {
      const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } })
      await ctx.addInitScript(() => { try { localStorage.setItem('newco.adminMock', '1'); sessionStorage.setItem('newco.admin.alive', '1') } catch {} })
      const seen = new Set()
      for (const pg of pages) {
        if (seen.has(url(pg))) continue
        seen.add(url(pg))
        const page = await ctx.newPage()
        if (pg.public) await page.route('**/api/auth/me', (r) => r.fulfill({ status: 401, contentType: 'application/json', body: '{"detail":"未登录"}' }))
        await page.goto(url(pg), { waitUntil: 'domcontentloaded', timeout: 90000 }).catch(() => {})
        await settle(page, 60000)
        for (const st of pg.steps || []) { await page.locator(st.click).filter({ visible: true }).first().click({ timeout: 10000 }).catch(() => {}); await settle(page) }
        await page.close()
      }
      await ctx.close()
      // 预热过程中 vite 会陆续发现新依赖、重新预构建。实测冷启动时这之后偶尔出现同一个库的新旧两份同时被加载
      // （运营概览的 ECharts 报 Cannot read properties of undefined (reading '__ec_inner_…')），和被测代码无关。
      // 自己起的 dev server 预热完重启一次：依赖缓存（node_modules/.vite）已经齐了，重启后不再重新预构建
      await srv.restart()
      console.log(`预热完成（${seen.size} 个地址）`)
    }
    for (const vp of VIEWPORTS) {
      // 手机视口 + 触屏；管理平台的假数据开关和「会话还在」标记（同 registry-layout.e2e.mjs）
      const ctx = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 })
      await ctx.addInitScript(() => { try { localStorage.setItem('newco.adminMock', '1'); localStorage.setItem('newco.theme', 'light'); sessionStorage.setItem('newco.admin.alive', '1') } catch {} })
      for (const pg of pages) {
        const tag = `${vp.name} ${pg.name}`
        const page = await ctx.newPage()
        const errors = []
        // 登录页：假数据模式下 /api/auth/me 不通会直接给开发用户、跳走；这里明确回 401 = 未登录
        if (pg.public) await page.route('**/api/auth/me', (r) => r.fulfill({ status: 401, contentType: 'application/json', body: '{"detail":"未登录"}' }))
        page.on('pageerror', (e) => errors.push(String(e.message || e).split('\n')[0]))
        try {
          await page.goto(url(pg), { waitUntil: 'domcontentloaded' })
          await settle(page)
          for (const s of pg.steps || []) { await page.locator(s.click).filter({ visible: true }).first().click({ timeout: 10000 }); await settle(page) }
          if (pg.ready) await page.locator(pg.ready).first().waitFor({ state: 'visible', timeout: 15000 })
          // 没有被守卫踢到别的页面（踢走了量的就不是这一页）
          const at = pg.app === 'admin' ? new URL(page.url()).hash.slice(1).split('?')[0] : new URL(page.url()).pathname
          if (at !== pg.path) throw new Error(`打开的是 ${pg.path}，停在了 ${at || '/'}`)
          const w = await measure(page, pg.ignore)
          const shot = () => page.screenshot({ path: join(SHOTS, `${tag.replace(/[^\w一-龥]+/g, '-')}.png`) }).catch(() => {})
          const problems = []
          if (w.text < 20) problems.push(`内容区几乎没有内容（${w.text} 个字），白屏或没渲染出来`)
          if (errors.length) problems.push(`JS 报错：${[...new Set(errors)].slice(0, 3).join(' | ')}`)
          const over = overflow(w)
          if (over && !pg.known) problems.push(`横向溢出 ${describe(w)}`)
          if (!over && pg.known && vp === VIEWPORTS[0]) problems.push(`已经不溢出了，请把清单里的 known 去掉（原因写的是：${pg.known}）`)
          if (problems.length) { await shot(); for (const m of problems) fail(`${tag}：${m}`) }
          else { if (SHOTS_ALL) await shot(); console.log(`${over ? 'known' : 'ok   '} ${tag}${over ? `（已知未适配：${pg.known}）${describe(w)}` : ''}${pg.empty ? `（只查了空状态：${pg.empty}）` : ''}`) }
        } catch (e) {
          await page.screenshot({ path: join(SHOTS, `${tag.replace(/[^\w一-龥]+/g, '-')}.png`) }).catch(() => {})
          fail(`${tag}：${String(e.message || e).split('\n')[0]}`)
        }
        await page.close()
      }
      // 自检：故意造两种溢出，检查必须都能量出来。量不出来说明这个检查本身失效了，前面的「ok」都不可信。
      //   A 往 <main> 里塞一个 2000px 宽的块；B 把 <main> 自己撑到 900px（外层 overflow-x: clip 会把它裁掉，scrollWidth 不变）；
      //   C 在一个 overflow: hidden 的卡片里放 900px 宽的表（表格外层丢了滚动）；D 右对齐的 600px 浮层（左半边被裁）。
      //   反过来 E：能横向滚动的容器里放宽表、带省略号的长文字，不能报
      if (!ONLY) for (const app of ['board', 'admin']) {
        const pg = PAGES.find((p) => p.app === app && !p.public)
        for (const [kind, inject, expect = true] of [['塞宽块', () => { const el = document.createElement('div'); el.style.cssText = 'width:2000px;height:10px'; (document.querySelector('main') || document.body).appendChild(el) }],
          ['撑宽 main', () => { (document.querySelector('main') || document.body.firstElementChild).style.minWidth = '900px' }],
          ['hidden 卡片里的宽表', () => { const c = document.createElement('div'); c.style.cssText = 'overflow:hidden;width:300px;height:40px'; c.innerHTML = '<div style="width:900px;height:20px">x</div>'; (document.querySelector('main') || document.body).prepend(c) }],
          ['滚动容器里的 hidden 卡片', () => { const c = document.createElement('div'); c.style.cssText = 'overflow:auto;width:320px;height:60px'; c.innerHTML = '<div style="overflow:hidden;width:300px;height:40px"><div style="width:900px;height:20px">x</div></div>'; (document.querySelector('main') || document.body).prepend(c) }],
          ['向左伸出的浮层', () => { const c = document.createElement('div'); c.style.cssText = 'position:fixed;top:0;right:0;width:' + (innerWidth + 200) + 'px;height:20px'; c.textContent = 'x'; document.body.appendChild(c) }],
          ['不该报：滚动容器和省略号', () => { const c = document.createElement('div'); c.innerHTML = '<div style="overflow-x:auto;width:300px"><div style="width:900px;height:20px">x</div></div><div style="width:300px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis"><span>' + '长'.repeat(200) + '</span></div>'; (document.querySelector('main') || document.body).prepend(c) }, false]]) {
          const page = await ctx.newPage()
          await page.goto(url(pg), { waitUntil: 'domcontentloaded' }); await settle(page)
          const before = await measure(page)
          await page.evaluate(inject)
          const w = await measure(page)
          if (overflow(before)) fail(`${vp.name} 自检（${pg.name}）：注入之前就有溢出，自检没法做`)
          else if (overflow(w) !== expect) fail(`${vp.name} 自检（${pg.name}·${kind}）：${expect ? '造了溢出却没量出来' : '没有溢出却报了：' + describe(w)}，检查失效`)
          else console.log(`ok    ${vp.name} 自检（${pg.name}·${kind}）：${expect ? '能量出溢出' : '没有误报'}`)
          await page.close()
        }
      }
      await ctx.close()
    }
  } finally {
    await browser.close(); await srv.stop()
  }
  console.log(failed ? `\n${failed} 项失败（截图在 ${SHOTS}）` : `\n全部通过（${pages.length} 页 × ${VIEWPORTS.length} 个视口）`)
  process.exit(failed ? 1 : 0)
}
main().catch((e) => { console.error(e); process.exit(1) })
