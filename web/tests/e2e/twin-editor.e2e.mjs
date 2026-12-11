// 端到端：孪生图编辑器 E2（编辑器设计 §3.7「端到端」里外壳和拖动这一块），用 vite dev 的内置假数据（不连后端、不要账号）。
// 走一遍：页签「编辑孪生图」进编辑器 → 点一下不进撤销栈 → 从「未摆放」拖出 4# 空压机（拖动中有提示条 / 坐标）→ ⌘Z / ⇧⌘Z → ⌘S 保存
// → 回页签再点草稿行「继续编辑」，位置还在（假数据存在页面内存里，刷新会丢，所以用站内跳转代替刷新）；
// 冲突（假数据 newco.mock.twinCase = conflict：第一次存时先模拟李工存过）：继续编辑 / 用我的覆盖 / 载入对方的各走一遍；有改动时离开先问；
// 手机宽度只出「编辑请用电脑打开」且不请求编辑器的代码；只读角色看到「没有编辑权限」。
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
  const p = await ctx.newPage(); p.errs = []; p.on('pageerror', (e) => p.errs.push(String(e))); return p
}
const go = async (p, path) => { await p.goto(`${base}/admin.html#${path}`); await sleep(300) }
const node = (p, id) => p.locator(`[data-testid=twin-canvas] [data-id="${id}"]`)
const at = async (p, id) => (await node(p, id).getAttribute('transform')).match(/[-\d.]+/g).map(Number)
const state = (p) => p.getByTestId('twin-save-state').getAttribute('data-state')
async function drag(p, id, dx, dy, mid) {
  const b = await node(p, id).boundingBox(), x = b.x + b.width / 2, y = b.y + b.height / 2
  await p.mouse.move(x, y); await p.mouse.down()
  for (let i = 1; i <= 10; i++) await p.mouse.move(x + dx * i / 10, y + dy * i / 10)
  if (mid) await mid(); await p.mouse.up(); await sleep(150)
}
const ready = (p) => p.waitForSelector('[data-testid=twin-canvas] [data-id="c4"]', { timeout: 20000 })
const mod = process.platform === 'darwin' ? 'Meta' : 'Control'

try {
  // 1 入口 + 拖动 + 撤销重做 + 保存 + 继续编辑
  let p = await page({ 'newco.twinEditor.tipSeen': '1' })
  await go(p, '/projects/21?tab=twin'); await p.getByTestId('twin-edit').click(); await ready(p)
  check(p.url().includes('/projects/21/twin'), '页签「编辑孪生图」进 /projects/21/twin')
  check((await p.getByTestId('twin-tray').count()) === 1, '新录入的 4# 空压机在「未摆放」框里')
  const c1 = await at(p, 'c1'); await node(p, 'c1').click(); await sleep(150)
  check(await p.getByTestId('twin-undo').isDisabled() && (await state(p)) !== 'dirty', '点一下没挪：不进撤销栈、不算改动')
  const c4 = await at(p, 'c4')
  await drag(p, 'c4', 260, -120, async () => { check(await p.getByTestId('twin-drag-tip').isVisible() && await p.getByTestId('twin-hint').isVisible(), '拖动中：坐标小黑条 + 顶部提示条') })
  const moved = await at(p, 'c4')
  check(moved[0] !== c4[0] && Number.isInteger(moved[0]) && Number.isInteger(moved[1]) && (await p.getByTestId('twin-tray').count()) === 0, `4# 摆上图，坐标是整数 ${moved}`)
  check(String(await at(p, 'c1')) === String(c1) && (await state(p)) === 'dirty', '其余设备原地不动；顶栏「有改动没保存」')
  await p.keyboard.press(`${mod}+z`); await sleep(150)
  check(String(await at(p, 'c4')) === String(c4) && (await p.getByTestId('twin-tray').count()) === 1, '⌘Z 回到完全自动（4# 回到未摆放）')
  await p.keyboard.press(`${mod}+Shift+z`); await sleep(150)
  check(String(await at(p, 'c4')) === String(moved), '⇧⌘Z 重做')
  await p.keyboard.press(`${mod}+s`); await sleep(400)
  check((await state(p)) === 'saved', '⌘S 保存，顶栏「已保存」')
  await p.getByTestId('twin-editor-back').click(); await p.getByTestId('twin-continue').click(); await ready(p)
  check(String(await at(p, 'c4')) === String(moved), '回页签再点「继续编辑」：位置还在')
  // 有改动时离开先问
  await drag(p, 'c4', 40, 0); await p.getByTestId('twin-editor-back').click(); await sleep(200)
  check(await p.getByTestId('twin-editor-ask').isVisible() && p.url().includes('/twin'), '有改动没保存时点返回：先问，不直接走')
  await p.getByRole('button', { name: '取消' }).click(); await sleep(200)
  check(p.errs.length === 0, `没有 JS 报错 ${p.errs.join(' | ')}`)
  await p.context().close()

  // 2 冲突：继续编辑 → 用我的覆盖；载入对方的
  p = await page({ 'newco.twinEditor.tipSeen': '1', 'newco.mock.twinCase': 'conflict' }); await go(p, '/projects/21/twin'); await ready(p)
  await drag(p, 'c4', 260, -120); await p.getByTestId('twin-save').click(); await sleep(400)
  check((await p.getByTestId('twin-conflict').textContent()).includes('李工在 4 分钟前保存了草稿'), '冲突弹窗：对方是谁、几分钟前')
  check(await p.getByTestId('twin-conflict-keep').evaluate((el) => el === document.activeElement), '默认焦点在「继续编辑」')
  await p.getByTestId('twin-conflict-keep').click(); await sleep(300)
  check((await state(p)) === 'conflict', '继续编辑：顶栏保持「别人刚改过这张图」，本地改动还在')
  await p.getByTestId('twin-save').click(); await sleep(400); await p.getByTestId('twin-conflict-overwrite').click(); await sleep(400)
  check((await state(p)) === 'saved', '用我的覆盖：存上了')
  await p.context().close()
  p = await page({ 'newco.twinEditor.tipSeen': '1', 'newco.mock.twinCase': 'conflict' }); await go(p, '/projects/21/twin'); await ready(p)
  await drag(p, 'c4', 260, -120); await p.getByTestId('twin-save').click(); await sleep(400)
  await p.getByTestId('twin-conflict-load').click(); await ready(p); await sleep(300)
  check(await p.getByTestId('twin-undo').isDisabled() && (await state(p)) !== 'dirty', '载入对方的：本地改动丢掉、撤销栈清空')
  await p.context().close()

  // 3 手机：不加载编辑器代码；只读角色：没有编辑权限
  p = await page({}, { width: 390, height: 844 }); const urls = []; p.on('request', (r) => urls.push(r.url()))
  await go(p, '/projects/21/twin'); await p.waitForSelector('[data-testid=twin-phone-preview] svg', { timeout: 20000 })
  check((await p.getByTestId('twin-notice').textContent()).includes('编辑请用电脑打开') && !urls.some((u) => /TwinEditor(\.vue|-[\w-]+\.js)/.test(u)), '手机：编辑请用电脑打开，没请求编辑器代码')
  await p.context().close()
  p = await page({ 'newco.adminMockRole': 'viewer' }); await go(p, '/projects/21/twin'); await p.waitForSelector('[data-testid=twin-notice]', { timeout: 20000 })
  check((await p.getByTestId('twin-notice').textContent()).includes('没有编辑权限'), '只读角色：没有编辑权限')
  await p.context().close()
} catch (e) { console.log('FAIL 跑不下去：' + e.message); failed++ }
await browser.close(); dev?.kill()
console.log(failed ? `${failed} 项失败` : '全部通过'); process.exit(failed ? 1 : 0)
