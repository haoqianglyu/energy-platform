// 端到端：孪生图编辑器 E2a 外壳（编辑器设计 §3.7「端到端」），用 vite dev 的内置假数据（不连后端、不要账号）。
// 走一遍：页签「编辑孪生图」进编辑器（4# 空压机在「未摆放」框里）→ 缩放按钮 → 重新自动排布 → ⌘Z / ⇧⌘Z → 有改动时离开先问 → ⌘S 保存
// → 回页签再点草稿行「继续编辑」，改动还在（假数据存在页面内存里，刷新会丢，所以用站内跳转代替刷新）；
// 冲突（假数据 newco.mock.twinCase = conflict / conflict-pub / conflict-drop：第一次存时先模拟李工存过 / 发布了 / 丢弃了）：
// 继续编辑 / 用我的覆盖 / 载入第 N 版 / 丢弃的文案各走一遍；手机宽度只出「编辑请用电脑打开」且不请求编辑器的代码；只读角色看到「没有编辑权限」。
//   cd web && node tests/e2e/twin-editor.e2e.mjs                  # 自己起 dev server
//   BASE=http://127.0.0.1:5173 node tests/e2e/twin-editor.e2e.mjs   # 用已经起着的
// 不在 CI 跑（改 CI 工作流按高风险处理，另开 PR）；失败时退出码 1。
import { createRequire } from 'node:module'
import { spawn } from 'node:child_process'
import { createServer } from 'node:net'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
let base = process.env.BASE?.replace(/\/$/, ''), dev = null, failed = 0
if (!base) {
  const port = await new Promise((res) => { const s = createServer(); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => res(port)) }) })
  const env = { ...process.env }; delete env.VITE_API_TARGET
  dev = spawn('npx', ['vite', '--port', String(port), '--strictPort', '--host', '127.0.0.1'], { cwd: join(dirname(fileURLToPath(import.meta.url)), '../..'), env, stdio: 'ignore' })
  base = `http://127.0.0.1:${port}`
  for (let i = 0; i < 120; i++) { try { if ((await fetch(base + '/admin.html')).ok) break } catch {} await sleep(500) }
}
const check = (ok, what) => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}`); if (!ok) failed++ }
const browser = await chromium.launch()
async function page(storage = {}, vp = { width: 1280, height: 800 }) {
  const ctx = await browser.newContext({ viewport: vp, reducedMotion: 'reduce' })
  await ctx.addInitScript((kv) => { localStorage.setItem('newco.adminMock', '1'); sessionStorage.setItem('newco.admin.alive', '1'); for (const [k, v] of Object.entries(kv)) localStorage.setItem(k, v) }, storage)
  const p = await ctx.newPage(); p.errs = []; p.on('pageerror', (e) => p.errs.push(String(e)))
  p.loads = 0; p.gotos = 0; p.on('load', () => p.loads++); live.add(p); return p
}
const live = new Set()   // 还没关的页面：中途抛错（重载后等元素超时）时也要核对重载
const reloaded = (p) => { if (p.loads !== p.gotos) check(false, `页面被重载了 ${p.loads - p.gotos} 次（vite 现场构建依赖？假数据丢了，后面的断言不可信）`) }
const go = async (p, path) => { p.gotos++; await p.goto(`${base}/admin.html#${path}`); await sleep(300) }
// 关页面前确认没被整页重载过：假数据存在页面内存里，vite 现场构建依赖时会整页重载、把它清掉（vite.config.js optimizeDeps）
async function close(p) { reloaded(p); live.delete(p); await p.context().close() }
const node = (p, id) => p.locator(`[data-testid=twin-canvas] [data-id="${id}"]`)
const state = (p) => p.getByTestId('twin-save-state').getAttribute('data-state')
// 做一处改动：重新自动排布（假数据的草稿是固化过的整张图，所以有手工位置可清）
async function relayout(p) { await p.getByTestId('twin-relayout').click(); await p.getByTestId('twin-ask-重新排布').click(); await sleep(200) }
const ready = (p) => p.waitForSelector('[data-testid=twin-canvas] [data-id="c4"]', { timeout: 20000 })
const mod = process.platform === 'darwin' ? 'Meta' : 'Control'

try {
  // 1 入口 + 缩放 + 改动 + 撤销重做 + 离开先问 + 保存 + 继续编辑
  let p = await page({ 'newco.twinEditor.tipSeen': '1' })
  await go(p, '/projects/21?tab=twin'); await p.getByTestId('twin-edit').click(); await ready(p)
  check(p.url().includes('/projects/21/twin'), '页签「编辑孪生图」进 /projects/21/twin')
  check((await p.getByTestId('twin-tray').count()) === 1, '新录入的 4# 空压机在「未摆放」框里')
  const trayTop = (await p.locator('[data-testid=twin-tray] rect').boundingBox()).y, cardTop = (await node(p, 'c4').locator(':scope > g').first().boundingBox()).y
  check(cardTop - trayTop > 15 && cardTop - trayTop < 30, `未摆放框上沿贴着卡片（框到卡片 ${Math.round(cardTop - trayTop)} px，视觉稿 m1）`)
  const z0 = await p.getByTestId('twin-zoom').textContent()
  await p.getByRole('button', { name: '放大' }).click(); const z1 = await p.getByTestId('twin-zoom').textContent()
  await p.getByRole('button', { name: '适应窗口' }).click()
  check(parseInt(z1) > parseInt(z0) && (await p.getByTestId('twin-zoom').textContent()) === z0, `缩放按钮 ${z0} → ${z1}，适应窗口回到 ${z0}`)
  check(await p.getByTestId('twin-undo').isDisabled() && (await state(p)) !== 'dirty', '打开时：撤销不可点、没有改动')
  await relayout(p)
  check((await state(p)) === 'dirty' && (await p.getByTestId('twin-undo').getAttribute('title')).includes('重新自动排布') && (await p.getByTestId('twin-tray').count()) === 0, '重新自动排布：顶栏「有改动没保存」，撤销写明是哪一步')
  await p.keyboard.press(`${mod}+z`); await sleep(150)
  check((await state(p)) !== 'dirty' && (await p.getByTestId('twin-tray').count()) === 1, '⌘Z 撤回')
  await p.keyboard.press(`${mod}+Shift+z`); await sleep(150)
  check((await state(p)) === 'dirty', '⇧⌘Z 重做')
  await p.getByTestId('twin-editor-back').click(); await sleep(200)
  check(await p.getByTestId('twin-editor-ask').isVisible() && p.url().includes('/twin'), '有改动没保存时点返回：先问，不直接走')
  await p.getByRole('button', { name: '取消' }).click(); await sleep(200)
  await p.keyboard.press(`${mod}+s`); await sleep(400)
  check((await state(p)) === 'saved', '⌘S 保存，顶栏「已保存」')
  await p.getByTestId('twin-editor-back').click(); await p.getByTestId('twin-continue').click(); await ready(p)
  check((await p.getByTestId('twin-tray').count()) === 0 && (await p.getByTestId('twin-relayout').isDisabled()), '回页签再点「继续编辑」：改动还在')
  check(p.errs.length === 0, `没有 JS 报错 ${p.errs.join(' | ')}`)
  await close(p)

  // 2 冲突：对方存了草稿（继续编辑 → 用我的覆盖）、对方发布了（载入第 8 版）、对方丢弃了（存成新草稿）
  p = await page({ 'newco.twinEditor.tipSeen': '1', 'newco.mock.twinCase': 'conflict' }); await go(p, '/projects/21/twin'); await ready(p)
  await relayout(p); await p.getByTestId('twin-save').click(); await sleep(400)
  check((await p.getByTestId('twin-conflict').textContent()).includes('李工在 4 分钟前保存了草稿'), '冲突弹窗：对方是谁、几分钟前')
  check(await p.getByTestId('twin-conflict-keep').evaluate((el) => el === document.activeElement), '默认焦点在「继续编辑」')
  await p.getByTestId('twin-conflict-keep').click(); await sleep(300)
  check((await state(p)) === 'conflict', '继续编辑：顶栏保持「别人刚改过这张图」，本地改动还在')
  await p.getByTestId('twin-save').click(); await sleep(400); await p.getByTestId('twin-conflict-overwrite').click(); await sleep(400)
  check((await state(p)) === 'saved', '用我的覆盖：存上了')
  await close(p)
  p = await page({ 'newco.twinEditor.tipSeen': '1', 'newco.mock.twinCase': 'conflict-pub' }); await go(p, '/projects/21/twin'); await ready(p)
  await relayout(p); await p.getByTestId('twin-save').click(); await sleep(400)
  check((await p.getByTestId('twin-conflict').textContent()).includes('刚把草稿发布成了第 8 版'), '对方发布了：弹窗写第 8 版')
  await p.getByTestId('twin-conflict-load').click(); await ready(p); await sleep(300)
  check(await p.getByTestId('twin-undo').isDisabled() && (await state(p)) !== 'dirty' && (await p.getByTestId('twin-editor').textContent()).includes('基于第 8 版'), '载入第 8 版：本地改动丢掉、撤销栈清空、顶栏基于第 8 版')
  await close(p)
  p = await page({ 'newco.twinEditor.tipSeen': '1', 'newco.mock.twinCase': 'conflict-drop' }); await go(p, '/projects/21/twin'); await ready(p)
  await relayout(p); await p.getByTestId('twin-save').click(); await sleep(400)
  check((await p.getByTestId('twin-conflict').textContent()).includes('刚丢弃了草稿'), '对方丢弃了：弹窗写「刚丢弃了草稿」')
  await p.getByTestId('twin-conflict-overwrite').click(); await sleep(400)
  check((await state(p)) === 'saved', '存成新草稿：存上了')
  await close(p)

  // 3 手机：不加载编辑器代码；只读角色：没有编辑权限
  p = await page({}, { width: 390, height: 844 }); const urls = []; p.on('request', (r) => urls.push(r.url()))
  await go(p, '/projects/21/twin'); await p.waitForSelector('[data-testid=twin-phone-preview] svg', { timeout: 20000 })
  check((await p.getByTestId('twin-notice').textContent()).includes('编辑请用电脑打开') && !urls.some((u) => /TwinEditor(\.vue|-[\w-]+\.js)/.test(u)), '手机：编辑请用电脑打开，没请求编辑器代码')
  await close(p)
  p = await page({ 'newco.adminMockRole': 'viewer' }); await go(p, '/projects/21/twin'); await p.waitForSelector('[data-testid=twin-notice]', { timeout: 20000 })
  check((await p.getByTestId('twin-notice').textContent()).includes('没有编辑权限'), '只读角色：没有编辑权限')
  await close(p)
} catch (e) { console.log('FAIL 跑不下去：' + e.message); failed++ } finally { for (const p of live) reloaded(p) }   // 重载导致的超时也写明原因
await browser.close(); dev?.kill()
console.log(failed ? `${failed} 项失败` : '全部通过'); process.exit(failed ? 1 : 0)
