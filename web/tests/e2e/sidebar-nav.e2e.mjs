// 端到端：各种弹层 / 抽屉流程之后侧栏菜单仍能点进别的页面，包括「发版后旧分包 404」的情况（回归 fix/stuck-pointer）。
// 只读：只打开、取消，不提交任何写操作。不在 CI 跑（要浏览器 + 账号），发版前后手动跑：
//   BASE=https://controliot.cosyhome.com.cn ADMIN_USER=admin ADMIN_PW=... PLAYWRIGHT=/path/to/node_modules/playwright [CH=chrome] node tests/e2e/sidebar-nav.e2e.mjs
// 宽度默认桌面 1400 + 手机 390 各跑一遍；失败时退出码 1。
import { createRequire } from 'node:module'
const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright')
const BASE = process.env.BASE || 'http://localhost:4173'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
let failed = 0

async function run(W) {
  const b = await chromium.launch({ channel: process.env.CH || undefined })
  const page = await b.newPage({ viewport: { width: W, height: 900 } })
  // LOCAL_DIST=web/dist：前端用本地构建、接口仍走 BASE，发版前就能在真实数据上验证
  if (process.env.LOCAL_DIST) {
    const { readFile } = await import('node:fs/promises'), { join, extname } = await import('node:path')
    const TYPES = { '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.woff2': 'font/woff2' }
    await page.route((u) => u.origin === new URL(BASE).origin && !u.pathname.startsWith('/api/'), async (r) => {
      const u = new URL(r.request().url()), file = u.pathname.startsWith('/assets/') ? u.pathname : (extname(u.pathname) ? u.pathname : '/admin.html')
      try { r.fulfill({ status: 200, contentType: TYPES[extname(file)] || 'text/html', body: await readFile(join(process.env.LOCAL_DIST, file)) }) } catch { r.fulfill({ status: 404, body: '' }) }
    })
  }
  const narrow = W < 768
  await page.goto(BASE + '/login'); await page.waitForSelector('input[type=password]')
  await page.locator('input:not([type=password]):not([type=checkbox])').first().fill(process.env.ADMIN_USER || 'admin')
  await page.locator('input[type=password]').fill(process.env.ADMIN_PW); await page.keyboard.press('Enter')
  await page.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 15000 })
  const visible = (sel) => page.locator(sel).filter({ visible: true })
  // 断言：body 没有残留 pointer-events:none / 滚动锁，#app 没有残留 inert，侧栏菜单点得到，点了 URL 真的变
  async function sidebarWorks(path, tag) {
    const st = await page.evaluate(() => ({ pe: getComputedStyle(document.body).pointerEvents, inert: !!document.querySelector('#app[inert]'), lock: !!document.querySelector('[data-scroll-locked]') }))
    const problems = []
    if (st.pe === 'none') problems.push('body pointer-events:none')
    if (st.inert) problems.push('#app inert')
    if (st.lock) problems.push('scroll lock')
    if (narrow) await page.getByTestId('sidebar-trigger').click({ timeout: 3000 }).catch(() => problems.push('sidebar trigger not clickable'))
    await page.locator(`[data-sidebar=menu-button][href="${path}"]`).filter({ visible: true }).first().click({ timeout: 3000 }).catch(() => problems.push('menu not clickable'))
    await page.waitForURL((u) => u.pathname === path, { timeout: 10000 }).catch(() => problems.push(`URL stayed ${page.url()}`))
    console.log(`${problems.length ? 'FAIL' : 'ok  '} @${W} ${tag} → ${path}${problems.length ? '  ' + problems.join('; ') : ''}`)
    if (problems.length) { failed++; await page.goto(BASE + path) }
    await sleep(500)
  }
  const go = async (p) => { await page.goto(BASE + p); await page.waitForLoadState('networkidle').catch(() => {}); await sleep(400) }
  const row = () => visible('[data-testid^=agent-row-]').first()
  const closeDrawer = async () => { await page.getByTestId(narrow ? 'drawer-back' : 'drawer-close').click(); await sleep(400) }

  // 1 列表抽屉：Esc / X / 后退关闭
  await go('/agents'); await row().click(); await sleep(400); await page.keyboard.press('Escape'); await sleep(400); await sidebarWorks('/projects', 'drawer Esc')
  await go('/agents'); await row().click(); await sleep(400); await closeDrawer(); await sidebarWorks('/projects', 'drawer X/back button')
  await go('/agents'); await row().click(); await sleep(400); await page.goBack(); await sleep(500); await sidebarWorks('/projects', 'drawer browser back')
  // 2 抽屉开着直接点侧栏（手机全屏抽屉按设计盖住侧栏，先返回）
  await go('/agents'); await row().click(); await sleep(400); if (narrow) await closeDrawer(); await sidebarWorks('/users', 'drawer open → sidebar')
  // 3 行菜单 → 确认框 → 取消
  await go('/agents')
  const menus = visible('[data-testid^=agent-menu-]'); let got = false
  for (let i = (await menus.count()) - 1; i >= 0 && !got; i--) { await menus.nth(i).click(); await sleep(300); got = !!(await page.getByTestId('menu-status').count()); if (!got) { await page.keyboard.press('Escape'); await sleep(200) } }
  if (got) { await page.getByTestId('menu-status').click(); await sleep(400); await visible('[data-testid=confirm-cancel]').first().click(); await sleep(500); await sidebarWorks('/projects', 'menu → confirm → cancel') }
  // 4 菜单里跳详情（菜单与路由同时关闭）
  await go('/agents'); await visible('[data-testid^=agent-menu-]').first().click(); await sleep(300); await page.getByRole('menuitem', { name: '查看详情' }).click(); await sleep(800); await sidebarWorks('/projects', 'menu → detail')
  // 5 抽屉 → 编辑（Sheet）→ 下拉 → 一路 Esc 关掉
  await go('/agents'); await row().click(); await sleep(400)
  if (await page.getByTestId('drawer-edit').count()) {
    await page.getByTestId('drawer-edit').click(); await sleep(500)
    const cb = visible('[role=dialog] [role=combobox], [role=dialog] button[aria-haspopup]'); if (await cb.count()) { await cb.first().click(); await sleep(300) }
    for (let i = 0; i < 3; i++) { await page.keyboard.press('Escape'); await sleep(500) }
    await sidebarWorks('/projects', 'drawer → edit sheet → combobox → Esc')
  }
  // 6 新建账号（Sheet）→ 下拉开着 → 取消
  await go('/users'); await page.getByTestId('user-new').click(); await sleep(500)
  { const cb = visible('[role=dialog] [role=combobox]'); if (await cb.count()) { await cb.first().click(); await sleep(300); await page.keyboard.press('Escape'); await sleep(300) } }
  await visible('[role=dialog] button:has-text("取消")').first().click({ timeout: 3000 }).catch(() => page.keyboard.press('Escape')); await sleep(500)
  await sidebarWorks('/agents', 'new user sheet → combobox → cancel')
  // 7 日期弹层开着直接点侧栏
  await go('/logs'); await visible('[data-testid=logs-range-custom]').first().click(); await sleep(400)
  { const dp = visible('[data-testid=logs-from]'); if (await dp.count()) { await dp.first().click(); await sleep(300) } }
  if (narrow) await page.keyboard.press('Escape')
  await sidebarWorks('/agents', 'date popover open → sidebar')
  // 8 发版后旧标签页：没加载过的页面分包 404（这次的根因）→ 应整页跳到目标页
  // 从页面加载起就 404（预取也拿不到），点菜单 → 分包失败 → 应整页重载；重载后（第 2 次文档请求）放行 = 拿到了新版
  let docs = 0   // 按文档请求计数（先于新文档的分包请求），不用 load 事件，免得和重载后的 import 抢先后（fable）
  page.on('request', (q) => { if (q.isNavigationRequest() && q.frame() === page.mainFrame()) docs++ })
  await page.route(/\/assets\/(Devices|Gateways)-[^/]*\.js$/, (r) => (docs >= 2 ? r.fallback() : r.fulfill({ status: 404, body: '' })))
  await go('/agents')
  await sidebarWorks('/devices', 'stale chunk after deploy')
  // 只看 URL 不够：重载后目标页要真的渲染出来（codex）
  if (!(await page.locator('main [data-testid$="-page"]').first().waitFor({ timeout: 10000 }).then(() => true, () => false))) { failed++; console.log(`FAIL @${W} stale chunk: /devices did not render after reload`) }
  await b.close()
}

for (const w of (process.env.WIDTHS || '1400,390').split(',').map(Number)) await run(w)
console.log(failed ? `${failed} FAILED` : 'all ok')
process.exit(failed ? 1 : 0)
