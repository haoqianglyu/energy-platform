// 手机端检查（规划 1.4、P1-19）：按 mobile-pages.mjs 的清单，在 390 / 430 / 横屏三个视口下逐页打开，
// 查三件事：① 没有横向溢出（文档和 <main> 的 scrollWidth 不大于 clientWidth，并且没有元素伸出视口右边被裁掉，见 measure）；② 页面没有白屏；③ 没有未捕获的 JS 错误。
// 数据用开发模式的内置假数据（vite dev，不连后端），所以 CI 里不需要库、不需要账号，也不碰线上。
//
// 在 CI 跑（.github/workflows/ci.yml 的 web-mobile 任务）。本地：
//   cd web && npm run test:mobile            # 自己起 dev server，跑完关掉
//   BASE=http://localhost:5173 node tests/e2e/mobile-overflow.e2e.mjs   # 用已经起着的 dev server
//   SHOTS=/tmp/shots ...                     # 每页存一张截图（PR 里要贴窄屏截图时用）
//   ONLY=设备配置 ...                         # 只跑名字里带这几个字的页面
// 失败时退出码 1，并把出问题那一页的截图存到 SHOTS（默认 tests/e2e/.shots，CI 会当产物上传）。
//
// 这里只查「溢出 / 白屏 / 报错」这三样能自动判定的；字号、可点区域、抽屉这些仍然靠评审看截图。
import { createRequire } from 'node:module'
import { mkdir } from 'node:fs/promises'
import { spawn } from 'node:child_process'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { PAGES, VIEWPORTS } from './mobile-pages.mjs'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright')
const HERE = dirname(fileURLToPath(import.meta.url))
const SHOTS_ALL = process.env.SHOTS || ''
const SHOTS = SHOTS_ALL || join(HERE, '.shots')
const ONLY = process.env.ONLY || ''
const PORT = Number(process.env.PORT || 5179)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

let failed = 0
const fail = (m) => { failed++; console.log('FAIL ' + m) }

// 没给 BASE 就自己起一个 dev server（不设 VITE_API_TARGET → /api 不通 → 前端用内置假数据）
async function devServer() {
  if (process.env.BASE) return { base: process.env.BASE.replace(/\/$/, ''), stop: () => {} }
  const env = { ...process.env }; delete env.VITE_API_TARGET
  const p = spawn('npx', ['vite', '--port', String(PORT), '--strictPort', '--host', '127.0.0.1'], { cwd: join(HERE, '../..'), env, stdio: ['ignore', 'pipe', 'pipe'] })
  let log = ''; p.stdout.on('data', (d) => { log += d }); p.stderr.on('data', (d) => { log += d })
  const base = `http://127.0.0.1:${PORT}`
  for (let i = 0; i < 120; i++) {
    if (p.exitCode != null) throw new Error('dev server 起不来：\n' + log)
    try { if ((await fetch(base + '/')).ok) return { base, stop: () => p.kill() } } catch {}
    await sleep(500)
  }
  p.kill(); throw new Error('dev server 60 秒没起来：\n' + log)
}

// 量横向溢出，两种办法都用：
// ① 文档和 <main> 的 scrollWidth > clientWidth；
// ② 逐个元素看有没有伸出视口右边。光靠 ① 不够：html / body / .app 上有 overflow-x: clip（base.css、tailwind.css），
//    伸出去的内容直接被裁掉，scrollWidth 不变，页面不能横向滚动，但右边的内容看不到也点不到（实测：把看板一页的
//    <main> 设成 min-width 640px，① 量不出来）。
// ② 的口径：元素左边在视口内、右边超出视口 1px 以上，就算伸出去了；除非它外面有一层「自己没超出视口」的容器接住：
//    能横向滚动的（overflow-x: auto / scroll，例如表格外面那层），或者局部裁剪的（hidden / clip，例如省略号、圆角卡片）。
//    铺满整个视口的裁剪容器（html、body、应用外壳）不算接住，那正是把问题藏起来的那一层。
const measure = (page) => page.evaluate(() => {
  const d = document.documentElement, m = document.querySelector('main[data-slot=sidebar-inset]') || document.querySelector('main')
  const vw = d.clientWidth, vh = window.innerHeight
  const out = new Set()
  for (const el of document.body.querySelectorAll('*')) {
    const r = el.getBoundingClientRect()
    if (!r.width || !r.height || r.right <= vw + 1 || r.left >= vw) continue
    const cs = getComputedStyle(el)
    if (cs.visibility === 'hidden' || cs.display === 'none' || Number(cs.opacity) === 0) continue
    let caught = false
    for (let p = el.parentElement; p && p !== document.body && p !== d; p = p.parentElement) {
      const o = getComputedStyle(p).overflowX
      if (o === 'visible') continue
      const pr = p.getBoundingClientRect()
      if (pr.right > vw + 1) continue                                   // 这层容器自己也伸出去了
      const shell = pr.width >= vw - 1 && pr.height >= vh - 1           // 铺满视口的外壳
      if ((o === 'auto' || o === 'scroll') || !shell) { caught = true; break }
    }
    if (!caught) out.add(el)
  }
  // 只报最外层的那几个（子元素跟着父元素一起伸出去，不重复报）
  const tops = [...out].filter((el) => !out.has(el.parentElement)).slice(0, 3).map((el) => {
    const r = el.getBoundingClientRect()
    return `<${el.tagName.toLowerCase()}${el.dataset?.testid ? ' data-testid=' + el.dataset.testid : ''} class="${String(el.className?.baseVal ?? el.className ?? '').slice(0, 60)}"> ${Math.round(r.left)}–${Math.round(r.right)}px`
  })
  return { vw, doc: d.scrollWidth, docClient: d.clientWidth, main: m ? m.scrollWidth : 0, mainClient: m ? m.clientWidth : 0, out: out.size, tops, text: (document.body.innerText || '').trim().length }
})
const overflow = (w) => w.doc > w.docClient || w.main > w.mainClient || w.out > 0
const describe = (w) => [w.doc > w.docClient ? `文档 ${w.doc}/${w.docClient}` : '', w.main > w.mainClient ? `main ${w.main}/${w.mainClient}` : '', w.out ? `${w.out} 个元素伸出视口（宽 ${w.vw}）：${w.tops.join('；')}` : ''].filter(Boolean).join('，')
const settle = async (page) => { await page.waitForLoadState('networkidle', { timeout: 8000 }).catch(() => {}); await sleep(400) }

async function main() {
  const srv = await devServer()
  const browser = await chromium.launch({ channel: process.env.CH || undefined })
  await mkdir(SHOTS, { recursive: true })
  const url = (pg) => srv.base + (pg.app === 'admin' ? '/admin.html#' : '') + pg.path
  const pages = PAGES.filter((p) => !ONLY || p.name.includes(ONLY))
  if (!pages.length) fail(`清单里没有名字带「${ONLY}」的页面`)
  try {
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
          const w = await measure(page)
          const shot = () => page.screenshot({ path: join(SHOTS, `${tag.replace(/[^\w一-龥]+/g, '-')}.png`) }).catch(() => {})
          const problems = []
          if (w.text < 20) problems.push(`页面几乎没有内容（${w.text} 个字）`)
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
      //   A 往 <main> 里塞一个 2000px 宽的块；B 把 <main> 自己撑到 900px（外层 overflow-x: clip 会把它裁掉，scrollWidth 不变）
      if (!ONLY) for (const app of ['board', 'admin']) {
        const pg = PAGES.find((p) => p.app === app && !p.public)
        for (const [kind, inject] of [['塞宽块', () => { const el = document.createElement('div'); el.style.cssText = 'width:2000px;height:10px'; (document.querySelector('main') || document.body).appendChild(el) }],
          ['撑宽 main', () => { (document.querySelector('main') || document.body.firstElementChild).style.minWidth = '900px' }]]) {
          const page = await ctx.newPage()
          await page.goto(url(pg), { waitUntil: 'domcontentloaded' }); await settle(page)
          const before = await measure(page)
          await page.evaluate(inject)
          const w = await measure(page)
          if (overflow(before)) fail(`${vp.name} 自检（${pg.name}）：注入之前就有溢出，自检没法做`)
          else if (!overflow(w)) fail(`${vp.name} 自检（${pg.name}·${kind}）：造了溢出却没量出来，检查失效`)
          else console.log(`ok    ${vp.name} 自检（${pg.name}·${kind}）：能量出溢出`)
          await page.close()
        }
      }
      await ctx.close()
    }
  } finally {
    await browser.close(); srv.stop()
  }
  console.log(failed ? `\n${failed} 项失败（截图在 ${SHOTS}）` : `\n全部通过（${pages.length} 页 × ${VIEWPORTS.length} 个视口）`)
  process.exit(failed ? 1 : 0)
}
main().catch((e) => { console.error(e); process.exit(1) })
