// 端到端：设备库切 8 个状态标签，页面宽度不变、没有横向溢出（回归 ui/registry-layout：长 SN / 型号 / 项目名不换行把 flex 容器撑宽，右边被裁）。
// 同时检查型号库、设备台账、网关状态、运营概览没有横向溢出。只读，不提交任何写操作。不在 CI 跑，发版前后手动跑：
//   BASE=https://controliot.cosyhome.com.cn ADMIN_USER=admin ADMIN_PW=... PLAYWRIGHT=/path/to/node_modules/playwright [LOCAL_DIST=web/dist] [SHOTS=/tmp/shots] node tests/e2e/registry-layout.e2e.mjs
// 本地模拟数据（npx vite 起 dev server，不连后端）：MOCK=1 BASE=http://localhost:5173 node tests/e2e/registry-layout.e2e.mjs
//   dev server 的回退页是看板 index.html，管理端要从 /admin.html# 进（hash 路由）；模拟数据不发 /api 请求，所以跳过列表接口检查（模拟数据里也带长 SN）。
// 项目详情「设备配置」页签（二期第 8 段）：DEVCFG_PROJECT=<项目 id>，模拟数据默认 21（惠山一号，两条总线 + 版本表）；暖色各宽度与 390 都查横向溢出。
// 组合：1280 / 1440 / 1920 × 侧栏展开 / 折叠 × 浅 / 暖 / 深，外加 390 手机；失败时退出码 1。
import { createRequire } from 'node:module'
import { readFile, mkdir } from 'node:fs/promises'
import { join, extname } from 'node:path'
const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright')
const BASE = process.env.BASE || 'http://localhost:4173'
const SHOTS = process.env.SHOTS || ''
const MOCK = process.env.MOCK === '1'
const ENTRY = MOCK ? '/admin.html#' : ''
const url = (p) => BASE + ENTRY + p
const route = (u) => (ENTRY ? u.hash.slice(1) : u.pathname)
const TABS = ['all', 'in_stock', 'allocated', 'installed', 'online', 'offline', 'repair', 'scrapped']
const PAGES = ['/models', '/devices', '/gateways', '/overview']
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
let failed = 0
const fail = (m) => { failed++; console.log('FAIL ' + m) }

// LOCAL_DIST：前端用本地构建、接口仍走 BASE，发版前就能在真实数据上验证
async function localDist(ctx) {
  if (MOCK) await ctx.addInitScript(() => { try { localStorage.setItem('newco.adminMock', '1') } catch {} })
  if (!process.env.LOCAL_DIST) return
  const TYPES = { '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.woff2': 'font/woff2' }
  await ctx.route((u) => u.origin === new URL(BASE).origin && !u.pathname.startsWith('/api/'), async (r) => {
    const u = new URL(r.request().url()), file = u.pathname.startsWith('/assets/') || u.pathname.startsWith('/fonts/') ? u.pathname : (extname(u.pathname) ? u.pathname : '/admin.html')
    try { await r.fulfill({ status: 200, contentType: TYPES[extname(file)] || 'text/html', body: await readFile(join(process.env.LOCAL_DIST, file)) }) } catch { await r.fulfill({ status: 404, body: '' }) }
  })
}
// 文档和 <main> 的宽度：scrollWidth > clientWidth 就是有横向溢出
const widths = (page) => page.evaluate(() => {
  const d = document.documentElement, m = document.querySelector('main[data-slot=sidebar-inset]') || document.querySelector('main')
  return { doc: d.scrollWidth, docClient: d.clientWidth, main: m.scrollWidth, mainClient: m.clientWidth }
})
const settle = async (page) => { await page.waitForLoadState('networkidle').catch(() => {}); await sleep(350) }

async function main() {
  const b = await chromium.launch({ channel: process.env.CH || undefined })
  // 登录一次，存下会话给各组合复用
  const lc = await b.newContext({ viewport: { width: 1440, height: 900 } }); await localDist(lc)
  const lp = await lc.newPage()
  await lp.goto(url('/login'))
  // 模拟数据下后端不可用会直接给开发用户（auth.js devUser），登录页可能立即跳走
  const away = () => !route(new URL(lp.url())).startsWith('/login')
  await lp.waitForFunction(() => document.querySelector('input[type=password]') || !/\/login/.test(location.hash + location.pathname.replace('/admin.html', '')), null, { timeout: 30000 })
  if (!away()) {
    await lp.locator('input:not([type=password]):not([type=checkbox])').first().fill(process.env.ADMIN_USER || 'admin')
    await lp.locator('input[type=password]').fill(process.env.ADMIN_PW || (MOCK ? 'mock' : '')); await lp.keyboard.press('Enter')
    await lp.waitForURL((u) => !route(u).startsWith('/login'), { timeout: 15000 })
  }
  const state = await lc.storageState(); await lc.close()
  if (SHOTS) await mkdir(SHOTS, { recursive: true })

  const combos = []
  for (const W of [1280, 1440, 1920]) for (const side of ['open', 'collapsed']) for (const theme of ['light', 'warm', 'dark']) combos.push({ W, side, theme })
  combos.push({ W: 390, side: 'open', theme: 'warm' })
  for (const { W, side, theme } of combos) {
    const tag = `${W}-${side}-${theme}`
    const ctx = await b.newContext({ viewport: { width: W, height: 900 }, storageState: state }); await localDist(ctx)
    // 新上下文没有登录页写的 sessionStorage 标记，会被当成「关了浏览器」退出登录；补上（同 session.js）
    await ctx.addInitScript((t) => { try { localStorage.setItem('newco.theme', t); sessionStorage.setItem('newco.admin.alive', '1') } catch {} }, theme)
    const page = await ctx.newPage()
    // 接口失败会显示空表，宽度检查照样能过 → 任何 /api/ 4xx/5xx 都算失败
    // 模拟数据下没有后端：/api/auth/me、/api/admin/me 404 后前端自动用开发用户，不算失败
    page.on('response', (r) => { if (r.url().includes('/api/') && r.status() >= 400 && !(MOCK && /\/api\/(auth|admin)\/me$/.test(new URL(r.url()).pathname))) fail(`${tag} 接口 ${r.status()} ${r.url()}`) })
    await page.goto(url('/registry')); await page.waitForSelector('[data-testid=registry-page]'); await settle(page)
    if (side === 'collapsed') { await page.getByTestId('sidebar-trigger').first().click(); await sleep(400) }
    let ref = null
    for (const t of TABS) {
      const tab = page.getByTestId(`st-${t}`)
      if (!(await tab.count())) continue
      const listed = MOCK ? Promise.resolve(null) : page.waitForResponse((r) => { const u = new URL(r.url()); return u.pathname === '/api/admin/assets' && u.searchParams.get('limit') === '50' && (u.searchParams.get('status') || 'all') === t }, { timeout: 15000 })
      await tab.click()
      // 「全部」本来就是初始状态，点击不一定再发请求
      const resp = await listed.catch(() => null)
      if (!MOCK && t !== 'all' && (!resp || !resp.ok())) fail(`${tag} 设备库[${t}] 列表接口没有成功返回`)
      await settle(page)
      if (t === 'all') {
        // 必须有能触发原问题的长 SN（≥ 30 字符），否则这组数据测不出回归
        const sns = await page.locator('[data-testid^=asset-row-] td:nth-child(3), [data-testid^=asset-card-] .font-mono').allTextContents()
        if (!sns.length) fail(`${tag} 设备库[全部] 没有行`)
        else if (!sns.some((s) => s.trim().length >= 30)) fail(`${tag} 设备库[全部] 没有 ≥ 30 字符的 SN，测不出回归`)
      }
      const w = await widths(page)
      if (w.doc > w.docClient) fail(`${tag} 设备库[${t}] 文档横向溢出 ${w.doc}>${w.docClient}`)
      if (w.main > w.mainClient) fail(`${tag} 设备库[${t}] main 横向溢出 ${w.main}>${w.mainClient}`)
      if (!ref) ref = w
      else if (w.doc !== ref.doc || w.main !== ref.main) fail(`${tag} 设备库[${t}] 宽度变了 doc ${ref.doc}→${w.doc} main ${ref.main}→${w.main}`)
      // 统计卡选中态和标签同步
      const pressed = await page.locator('[data-testid=asset-counts] [aria-pressed=true]').evaluateAll((els) => els.map((e) => e.dataset.testid))
      const want = (await page.getByTestId(`count-${t}`).count()) ? [`count-${t}`] : []
      if (pressed.join() !== want.join()) fail(`${tag} 设备库[${t}] 选中的统计卡是 [${pressed}]，应为 [${want}]`)
      if (SHOTS && (t === 'installed' || (t === 'all' && W !== 1440))) await page.screenshot({ path: join(SHOTS, `registry-${tag}-${t}.png`) })
    }
    // 点统计卡筛选、再点取消（回到全部）
    if (await page.getByTestId('count-installed').count()) {
      await page.getByTestId('count-installed').click(); await settle(page)
      if ((await page.getByTestId('st-installed').getAttribute('aria-selected')) !== 'true') fail(`${tag} 点「已安装」卡后标签没同步`)
      await page.getByTestId('count-installed').click(); await settle(page)
      if ((await page.getByTestId('st-all').getAttribute('aria-selected')) !== 'true' || (await page.getByTestId('count-installed').getAttribute('aria-pressed')) !== 'false') fail(`${tag} 再点「已安装」卡没有取消筛选`)
    }
    // 线上复现：直接打开 ?status=offline 与 ?status=online（在线列表 SN、代理商名更长，曾把整页撑宽），两者 scrollWidth 必须一致
    const byUrl = {}
    for (const st of ['offline', 'online']) {
      await page.goto(url('/registry?status=' + st)); await page.waitForSelector('[data-testid=registry-page]'); await settle(page)
      if (side === 'collapsed' && (await page.locator('[data-state=expanded][data-collapsible]').count())) { await page.getByTestId('sidebar-trigger').first().click(); await sleep(400) }
      byUrl[st] = await widths(page)
    }
    if (byUrl.offline.doc !== byUrl.online.doc || byUrl.offline.main !== byUrl.online.main || byUrl.online.doc > byUrl.online.docClient)
      fail(`${tag} ?status=offline vs online 宽度不同：doc ${byUrl.offline.doc}/${byUrl.online.doc} main ${byUrl.offline.main}/${byUrl.online.main}`)
    console.log(`ok   ${tag} 设备库 8 个标签 doc=${ref?.doc} main=${ref?.main}`)
    if (W !== 390 && theme === 'warm') for (const p of PAGES) {
      await page.goto(url(p)); await settle(page)
      if (side === 'collapsed' && (await page.locator('[data-state=expanded][data-collapsible]').count())) { await page.getByTestId('sidebar-trigger').first().click(); await sleep(400) }
      const w = await widths(page)
      if (w.doc > w.docClient || w.main > w.mainClient) fail(`${tag} ${p} 横向溢出 doc ${w.doc}/${w.docClient} main ${w.main}/${w.mainClient}`)
      else console.log(`ok   ${tag} ${p}`)
    }
    const DP = process.env.DEVCFG_PROJECT || (MOCK ? '21' : '')
    if (DP && (theme === 'warm' || W === 390)) {
      await page.goto(url('/projects/' + DP)); await page.getByTestId('tab-devcfg').click(); await page.getByTestId('devcfg').waitFor(); await settle(page)
      const w = await widths(page)
      if (w.doc > w.docClient || w.main > w.mainClient) fail(`${tag} 设备配置页签 横向溢出 doc ${w.doc}/${w.docClient} main ${w.main}/${w.mainClient}`)
      else console.log(`ok   ${tag} 设备配置页签`)
    }
    await ctx.close()
  }
  await b.close()
  console.log(failed ? `\n${failed} 项失败` : '\n全部通过')
  process.exit(failed ? 1 : 0)
}
main().catch((e) => { console.error(e); process.exit(1) })
