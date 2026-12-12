// 端到端：孪生图编辑器 E2a 外壳（编辑器设计 §3.7「端到端」），用 vite dev 的内置假数据（不连后端、不要账号）。
// 走一遍：页签「编辑孪生图」进编辑器（4# 空压机在「未摆放」框里）→ 缩放按钮 → 重新自动排布 → ⌘Z / ⇧⌘Z → 有改动时离开先问 → ⌘S 保存
// → 回页签再点草稿行「继续编辑」，改动还在（假数据存在页面内存里，刷新会丢，所以用站内跳转代替刷新）；
// 冲突（假数据 newco.mock.twinCase = conflict / conflict-pub / conflict-drop：第一次存时先模拟李工存过 / 发布了 / 丢弃了）：
// 继续编辑 / 用我的覆盖 / 载入第 N 版 / 丢弃的文案各走一遍；手机宽度只出「编辑请用电脑打开」且不请求编辑器的代码；只读角色看到「没有编辑权限」。
// E2b 画布：点一下不进撤销栈、从「未摆放」拖出 4#（一次拖动 = 一步撤销）、⌥ 暂时不吸附（松开当场吸回）、Esc 放回原处、
// ⌘ + 滚轮以鼠标为中心缩放、空格 + 拖平移（切走窗口后空格不卡住）、拖到边上自动滚但不会把设备甩出去。
// E3a：页签「去摆放」进编辑器选中（适应窗口后已经看得见就不挪；放大后看不见了，底栏「定位」挪到正中）、双击改名（图上即时变）、H 隐藏 / 眼睛恢复、底栏定位。
// E3b：切走标签页马上存、存完底栏换成草稿预览的问题；刷新后问要不要恢复本地没存的改动；⌘↵ 在编辑器里开发布弹窗、发布后回页签。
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
const at = async (p, id) => (await node(p, id).getAttribute('transform')).match(/[-\d.]+/g).map(Number)
const mid = async (p, id) => { const b = await node(p, id).boundingBox(); return [b.x + b.width / 2, b.y + b.height / 2] }
const near = (a, b, tol = 2) => Math.abs(a[0] - b[0]) <= tol && Math.abs(a[1] - b[1]) <= tol
async function press(p, id, dx, dy) {   // 按下并拖到 (dx, dy)，不松开
  const [x, y] = await mid(p, id); await p.mouse.move(x, y); await p.mouse.down()
  for (let i = 1; i <= 10; i++) await p.mouse.move(x + dx * i / 10, y + dy * i / 10)
  await sleep(100)
}
const state = (p) => p.getByTestId('twin-save-state').getAttribute('data-state')
// 做一处改动：重新自动排布（假数据的草稿是固化过的整张图，所以有手工位置可清）
async function relayout(p) { await p.getByTestId('twin-relayout').click(); await p.getByTestId('twin-ask-重新排布').click(); await sleep(200) }
const ready = (p) => p.waitForSelector('[data-testid=twin-canvas] [data-id="c4"]', { timeout: 20000 })
const mod = process.platform === 'darwin' ? 'Meta' : 'Control'

try {
  // 1 入口 + 缩放 + 改动 + 撤销重做 + 离开先问 + 保存 + 继续编辑
  let p = await page({ 'newco.twinEditor.tipSeen': '1' })
  await go(p, '/projects/21?tab=twin'); await p.getByTestId('twin-edit').waitFor({ timeout: 20000 })
  // 「编辑孪生图」是 as-child 的 RouterLink：admin.css 的 a { color: inherit } 曾把字压成深色、落在深蓝底上（E3d 修 1）
  const cr = await p.getByTestId('twin-edit').evaluate((el) => { const s = getComputedStyle(el), rgb = (c) => c.match(/[\d.]+/g).slice(0, 3).map(Number)
    const L = (c) => { const [r, g, b] = rgb(c).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }); return 0.2126 * r + 0.7152 * g + 0.0722 * b }
    const a = L(s.color), b = L(s.backgroundColor); return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05) })
  check(cr >= 4.5, `页签「编辑孪生图」按钮的字看得清（对比度 ${cr.toFixed(1)}）`)
  await p.getByTestId('twin-edit').click(); await ready(p)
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
  // 1280 宽、长站名、草稿 + 已保存：顶栏按钮和字都不折行、不溢出，只有站名截断（E3d 截图回归）
  await p.getByTestId('twin-editor-title').evaluate((el) => { el.textContent = '宁波华晟机械有限公司 · 华晟机械 1 号空压站（二期扩建）' })
  const hd = await p.evaluate(() => { const h = document.querySelector('[data-testid=twin-editor] header')
    // 每个文字节点占几行（Range.getClientRects 按行给框；只看文字，图标和文字的上沿本来就不齐）
    const tall = [], w = document.createTreeWalker(h, NodeFilter.SHOW_TEXT)
    for (let n; (n = w.nextNode());) { const r = document.createRange(); r.selectNodeContents(n)
      if (n.textContent.trim() && new Set([...r.getClientRects()].filter((x) => x.width).map((x) => Math.round(x.top))).size > 1) tall.push(n.textContent.trim()) }
    const t = h.querySelector('[data-testid=twin-editor-title]'), sub = h.querySelector('[data-testid=twin-base]')
    return { tall, over: h.scrollWidth - h.clientWidth, cut: t.scrollWidth > t.clientWidth, sub: sub.scrollWidth <= sub.clientWidth && sub.textContent }
  })
  check(!hd.tall.length && hd.over <= 0 && hd.cut && hd.sub, `顶栏 1280 宽长站名：没有折成两行的（${hd.tall.join(' / ') || '无'}），不溢出，只截站名，副标题完整（${hd.sub}）`)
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

  // 4 画布（E2b）
  p = await page({ 'newco.twinEditor.tipSeen': '1' }); await go(p, '/projects/21/twin'); await ready(p)
  const c1 = await at(p, 'c1'); await node(p, 'c1').click(); await sleep(150)
  check(await p.getByTestId('twin-undo').isDisabled() && (await state(p)) !== 'dirty', '点一下没挪：不进撤销栈、不算改动')
  const c4 = await at(p, 'c4')
  await press(p, 'c4', 260, -120)
  check(await p.getByTestId('twin-drag-tip').isVisible() && await p.getByTestId('twin-hint').isVisible(), '拖动中：坐标小黑条 + 顶部提示条')
  await p.mouse.up(); await sleep(150)
  const moved = await at(p, 'c4')
  check(moved[0] !== c4[0] && Number.isInteger(moved[0]) && Number.isInteger(moved[1]) && (await p.getByTestId('twin-tray').count()) === 0, `4# 摆上图，坐标是整数 ${moved}`)
  check(String(await at(p, 'c1')) === String(c1) && (await state(p)) === 'dirty', '其余设备原地不动；顶栏「有改动没保存」')
  await p.keyboard.press(`${mod}+z`); await sleep(150)
  check(String(await at(p, 'c4')) === String(c4) && (await p.getByTestId('twin-tray').count()) === 1 && await p.getByTestId('twin-undo').isDisabled(), '一次拖动 = 一步撤销：⌘Z 一下回到完全自动（4# 回到未摆放）')
  await p.keyboard.press(`${mod}+Shift+z`); await sleep(150)
  check(String(await at(p, 'c4')) === String(moved), '⇧⌘Z 重做')
  // 拖动 → 保存 → 离开 → 从草稿行「继续编辑」再进来：位置还在、别的没动（假数据存在页面内存里，用站内跳转代替刷新）
  const before = await p.locator('[data-testid=twin-canvas] .tw-node[data-id]').evaluateAll((ns) => Object.fromEntries(ns.map((n) => [n.dataset.id, n.getAttribute('transform')])))
  await p.keyboard.press(`${mod}+s`); await sleep(400); await p.getByTestId('twin-editor-back').click(); await p.getByTestId('twin-continue').click(); await ready(p); await sleep(200)
  const after = await p.locator('[data-testid=twin-canvas] .tw-node[data-id]').evaluateAll((ns) => Object.fromEntries(ns.map((n) => [n.dataset.id, n.getAttribute('transform')])))
  check(String(await at(p, 'c4')) === String(moved) && JSON.stringify(after) === JSON.stringify(before) && (await p.getByTestId('twin-tray').count()) === 0, `保存后从草稿行重新打开：4# 还在 ${moved}，其余 ${Object.keys(before).length - 1} 台位置不变`)
  // ⌥ 和 Esc：把 c2 拖到和 c1 差 3 px 的高度上（会吸上中线），按住 ⌥ 不吸、松开当场吸回；Esc 放回原处
  const c2 = await at(p, 'c2'), [ax, ay] = await mid(p, 'c1'), [bx, by] = await mid(p, 'c2'), undo0 = await p.getByTestId('twin-undo').getAttribute('title')
  await press(p, 'c2', ax - bx + 330, ay - by + 3)
  const snapped = await at(p, 'c2'), g1 = await p.getByTestId('twin-guide').count()
  await p.keyboard.down('Alt'); await sleep(120)
  const free = await at(p, 'c2'), g2 = await p.getByTestId('twin-guide').count()
  await p.keyboard.up('Alt'); await sleep(120)
  check(g1 > 0 && snapped[1] === c1[1] && g2 === 0 && free[1] !== c1[1] && String(await at(p, 'c2')) === String(snapped) && (await p.getByTestId('twin-guide').count()) > 0,
    `⌥ 按住不吸附、没有对齐线（y ${free[1]}），松开当场吸回 c1 的中线（y ${snapped[1]}）`)
  await p.keyboard.press('Escape'); await sleep(150); await p.mouse.up(); await sleep(150)
  check(String(await at(p, 'c2')) === String(c2) && (await p.getByTestId('twin-undo').getAttribute('title')) === undo0, 'Esc：放回原处，撤销栈没多一步')
  // 关掉「吸附」：同样拖到差 3 px 的地方，不吸、没有对齐线
  await p.getByRole('button', { name: '吸附' }).click()
  await press(p, 'c2', ax - bx + 330, ay - by + 3)
  check((await at(p, 'c2'))[1] !== c1[1] && (await p.getByTestId('twin-guide').count()) === 0, `关掉吸附：不吸（y ${(await at(p, 'c2'))[1]}）、没有对齐线`)
  await p.keyboard.press('Escape'); await p.mouse.up(); await p.getByRole('button', { name: '吸附' }).click(); await sleep(100)
  // 重叠：把 4# 拖到干罐上，选中框变警示色、提示条写「重叠」，Esc 放回
  const [vx, vy] = await mid(p, 'v2'), [kx, ky] = await mid(p, 'c4')
  await press(p, 'c4', vx - kx + 20, vy - ky + 40)
  const ht = await p.getByTestId('twin-hint').textContent(), hh = (await p.getByTestId('twin-hint').boundingBox()).height
  check(/与「干罐」(等 \d 台)?重叠/.test(ht) && (ht.match(/重叠/g) || []).length === 1 && hh < 40 && (await p.locator('[data-testid=twin-sel].ted-warn').count()) === 1, `拖到干罐上：提示条一行「${ht.split(' · ')[0]}」、选中框变警示色（仍可放下）`)
  await p.keyboard.press('Escape'); await p.mouse.up(); await sleep(100)
  // 普通滚轮 / 双指：平移，缩放不变；中键拖：平移
  const zp = await p.getByTestId('twin-zoom').textContent(), w0 = await mid(p, 'c1'), cvb = await p.getByTestId('twin-canvas').boundingBox()
  await p.mouse.move(cvb.x + cvb.width / 2, cvb.y + cvb.height / 2); await p.mouse.wheel(80, 120); await sleep(150)
  check(near(await mid(p, 'c1'), [w0[0] - 80, w0[1] - 120]) && (await p.getByTestId('twin-zoom').textContent()) === zp, '普通滚轮 / 双指：整张图平移 (80, 120)，缩放不变')
  const w1 = await mid(p, 'c1')
  await p.mouse.move(cvb.x + cvb.width - 150, cvb.y + 100); await p.mouse.down({ button: 'middle' }); await p.mouse.move(cvb.x + cvb.width - 90, cvb.y + 150, { steps: 5 }); await p.mouse.up({ button: 'middle' }); await sleep(150)
  check(near(await mid(p, 'c1'), [w1[0] + 60, w1[1] + 50]) && (await p.getByTestId('twin-undo').getAttribute('title')) === undo0, '中键拖：整张图平移，不进撤销栈')
  // ⌘ + 滚轮：以鼠标为中心
  const zw0 = await p.getByTestId('twin-zoom').textContent(), m0 = await mid(p, 'c1')
  await p.mouse.move(...m0); await p.keyboard.down(mod); await p.mouse.wheel(0, -150); await p.keyboard.up(mod); await sleep(200)
  check((await p.getByTestId('twin-zoom').textContent()) !== zw0 && near(await mid(p, 'c1'), m0), `⌘ + 滚轮缩放 ${zw0} → ${await p.getByTestId('twin-zoom').textContent()}，鼠标下的设备不动`)
  // 空格 + 拖：平移；切走窗口（收不到 keyup）后空格不卡住
  const cv = await p.getByTestId('twin-canvas').boundingBox(), s0 = await mid(p, 'c1'), t0 = await at(p, 'c1')
  await p.keyboard.down(' '); await p.mouse.move(cv.x + cv.width - 200, cv.y + 80); await p.mouse.down(); await p.mouse.move(cv.x + cv.width - 100, cv.y + 140, { steps: 5 }); await p.mouse.up(); await p.keyboard.up(' '); await sleep(150)
  const s1 = await mid(p, 'c1')
  check(near(s1, [s0[0] + 100, s0[1] + 60]) && String(await at(p, 'c1')) === String(t0) && (await p.getByTestId('twin-undo').getAttribute('title')) === undo0, '空格 + 拖：整张图平移，设备坐标不变、不进撤销栈')
  const c3 = await at(p, 'c3')
  await p.keyboard.down(' '); await p.evaluate(() => dispatchEvent(new Event('blur')))   // 按着空格切走窗口：回来时收不到 keyup
  await press(p, 'c3', 0, 60); await p.mouse.up(); await sleep(150); await p.keyboard.up(' ')
  check((await at(p, 'c3'))[1] !== c3[1], '按着空格切走窗口再回来：空格不卡住，设备照样能拖')
  // 拖到边上：自动滚，但设备夹在整幅图 ± 400 以内
  await p.getByRole('button', { name: '适应窗口' }).click(); await sleep(150)
  const xs = await p.locator('[data-testid=twin-canvas] .tw-node[data-id]').evaluateAll((ns) => ns.map((n) => +n.getAttribute('transform').match(/[-\d.]+/)[0]))
  const right = Math.max(...xs), q0 = await at(p, 'c1'), [qx, qy] = await mid(p, 'c1')
  await p.mouse.move(qx, qy); await p.mouse.down(); await p.mouse.move(cv.x + cv.width - 4, qy, { steps: 10 }); await sleep(4000); await p.mouse.up(); await sleep(150)
  const q1 = await at(p, 'c1')
  check(q1[0] > right && q1[0] <= right + 400 + 160, `拖到右边缘停 4 秒：自动滚了（1# x ${q0[0]} → ${q1[0]}），夹在整幅图右边 + 400 以内（最右设备 ${right}）`)
  check(p.errs.length === 0, `没有 JS 报错 ${p.errs.join(' | ')}`)
  await p.context().close()

  // 5 右栏、隐藏 / 恢复、底栏（E3a）：页签问题清单「去摆放」→ 编辑器选中 4#、居中；双击改名；H 隐藏、眼睛恢复；底栏定位
  p = await page({ 'newco.twinEditor.tipSeen': '1' }); await go(p, '/projects/21?tab=twin')
  await p.getByTestId('twin-issue-place').first().focus(); await p.keyboard.press('Enter'); await ready(p); await sleep(300)   // 用键盘：回车不被整行拦下
  const cb = await p.getByTestId('twin-canvas').boundingBox(), ub = await node(p, 'c4').boundingBox()
  check(p.url().includes('/twin?select=c4') && (await p.getByTestId('twin-dev-props').textContent()).includes('4# 空压机') && ub.x >= cb.x && ub.x + ub.width <= cb.x + cb.width && ub.y >= cb.y && ub.y + ub.height <= cb.y + cb.height,
    '「去摆放」（键盘回车）进编辑器：选中 4#、右栏是它、4# 整个在画布里（适应窗口后已经看得见，不再挪）')
  await p.getByRole('button', { name: '适应窗口' }).click(); await sleep(150); await node(p, 'c1').dblclick(); await sleep(150)
  check(await p.getByTestId('twin-name').evaluate((el) => el === document.activeElement), '双击设备：焦点进右栏名称框')
  await p.keyboard.type('主机 A'); await sleep(100)
  const live1 = await node(p, 'c1').textContent()
  await p.keyboard.press('Enter'); await sleep(150)
  check(live1.includes('主机 A') && (await p.getByTestId('twin-undo').getAttribute('title')).includes('改名 1# 空压机') && (await p.getByTestId('twin-name-note').textContent()).includes('仍叫「1# 空压机」'),
    '改名：打字时图上即时变，回车算一步「改名」，写明台账里仍叫原名')
  await node(p, 'c2').click(); await p.keyboard.press('h'); await sleep(150)
  check((await node(p, 'c2').count()) === 0 && (await p.getByTestId('twin-undo').getAttribute('title')).includes('隐藏 2# 空压机'), 'H：2# 从图上隐藏')
  await p.getByTestId('twin-panel-map').click(); await p.getByTestId('twin-eye-c2').click(); await sleep(150)
  check((await node(p, 'c2').count()) === 1 && (await p.locator('[data-testid=twin-dev-list] [data-id=c2]').getAttribute('data-state')) === 'placed', '眼睛按钮：2# 恢复回原位')
  check((await p.getByTestId('twin-issue-bar').textContent()).includes('4# 空压机'), '底栏：第一条是「4# 空压机 没摆到图上」')
  for (let i = 0; i < 4; i++) await p.getByRole('button', { name: '放大' }).click()
  await p.keyboard.press('Escape'); await sleep(100)   // 先取消选中，再从底栏定位回 4#
  await p.getByTestId('twin-issue-locate').click(); await sleep(150)
  const [lx, ly] = await mid(p, 'c4'), lb = await p.getByTestId('twin-canvas').boundingBox()
  check((await p.getByTestId('twin-dev-props').textContent()).includes('4# 空压机') && Math.abs(lx - lb.x - lb.width / 2) < 40 && Math.abs(ly - lb.y - (lb.height - 44) / 2) < 40,
    `放大后 4# 出了画布，底栏「定位」：选中 4#、挪到可见区正中（缩放条上面那块；离中心 ${Math.round(lx - lb.x - lb.width / 2)}, ${Math.round(ly - lb.y - (lb.height - 44) / 2)} px）`)
  check(p.errs.length === 0, `没有 JS 报错 ${p.errs.join(' | ')}`)
  await close(p)

  // 6 自动保存 / 本地恢复 / 发布（E3b）
  p = await page({ 'newco.twinEditor.tipSeen': '1' }); await go(p, '/projects/21/twin'); await ready(p)
  await relayout(p); check((await state(p)) === 'dirty', '改了：有改动没保存')
  await p.evaluate(() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => true }); document.dispatchEvent(new Event('visibilitychange')) }); await sleep(600)
  check((await state(p)) === 'saved' && (await p.getByTestId('twin-issue-bar').textContent()).includes('必绑测点'), '切走标签页：马上存上；底栏换成草稿预览的问题（F-02 必绑测点）')
  await p.evaluate(() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => false }); document.dispatchEvent(new Event('visibilitychange')) })
  await node(p, 'c1').dblclick(); await p.keyboard.type('主机 A'); await p.keyboard.press('Enter'); await sleep(150)   // 再改一处，不存，刷新（假数据在内存里，刷新后服务端回到初始草稿）
  p.gotos++; await p.reload(); await ready(p); await sleep(300)
  check((await p.getByTestId('twin-editor-ask').textContent()).includes('1 处改动没保存上'), '刷新后：问「上次有 1 处改动没保存上，要恢复吗」')
  await p.keyboard.press('Escape'); await sleep(200); await p.mouse.click(8, 300); await sleep(200)   // 真浏览器里才验得到：happy-dom 里 reka 不响应这两种关法
  const askBtns = await p.getByTestId('twin-editor-ask').locator('button').allTextContents()
  check((await p.getByTestId('twin-editor-ask').isVisible()) && askBtns.map((t) => t.trim()).filter(Boolean).join('|') === '不要了|恢复', `恢复提问按 Esc、点外面都关不掉，只有「不要了」「恢复」（${askBtns.join('|')}）`)
  await p.getByTestId('twin-ask-恢复').click(); await sleep(150)
  check((await state(p)) === 'dirty' && (await p.getByTestId('twin-undo').getAttribute('title')).includes('恢复上次没保存的改动'), '恢复：算一步改动，待保存')
  await p.keyboard.press(`${mod}+Enter`); await p.waitForSelector('[data-testid=twin-publish-dialog]', { timeout: 5000 }); await sleep(300)
  check((await state(p)) === 'saved' && (await p.getByTestId('twin-publish-dialog').textContent()).includes('发布为第'), `${mod === 'Meta' ? '⌘' : 'Ctrl'}↵：先存，再在编辑器里开发布弹窗`)
  await p.getByTestId('twin-publish-ok').click(); await p.waitForSelector('[data-testid=twin-tab]', { timeout: 10000 }); await sleep(300)
  check(p.url().includes('tab=twin') && !(await p.evaluate(() => Object.keys(localStorage).some((k) => k.startsWith('newco.twinEditor.local.')))), '发布成功：回到页签，本地副本删掉')
  check(p.errs.length === 0, `没有 JS 报错 ${p.errs.join(' | ')}`)
  await close(p)

  // 7 键盘、小浮条、快捷键表、窄窗口（E3c）
  p = await page({ 'newco.twinEditor.tipSeen': '1' }); await go(p, '/projects/21/twin'); await ready(p)
  await p.getByRole('button', { name: '适应窗口' }).click(); await node(p, 'c1').click(); await sleep(200)
  const mb = await p.getByTestId('twin-mini').boundingBox(), nb = await p.getByTestId('twin-sel').boundingBox()   // 选中框
  check(mb && mb.y + mb.height <= nb.y + 4 && Math.abs(mb.x + mb.width / 2 - (nb.x + nb.width / 2)) < 8, '选中 1#：小浮条在它正上方（视觉稿 m3）')
  await node(p, 'c2').click(); await sleep(200)
  const m2 = await p.getByTestId('twin-mini').boundingBox(), n1 = await node(p, 'c1').locator(':scope > g').first().boundingBox()
  const lab1 = await p.evaluate(() => { const r = [...document.querySelectorAll('[data-testid=twin-canvas] [data-id="c1"] text')].map((t) => t.getBoundingClientRect()); return { top: Math.min(...r.map((x) => x.top)), bottom: Math.max(...r.map((x) => x.bottom)) } })
  const clear = (a, t, b) => a.y >= b || a.y + a.height <= t
  check(m2 && clear(m2, n1.y, lab1.bottom) && clear(m2, n1.y, n1.y + n1.height), `选中 2#：小浮条不盖住上面 1# 的卡片和名称 / 状态行（放在${await p.getByTestId('twin-mini').getAttribute('data-side') === 'below' ? '下方' : '上方'}）`)
  await node(p, 'c1').click(); await sleep(200)
  const a0 = await at(p, 'c1')
  await p.keyboard.press('ArrowRight'); await p.keyboard.press('Shift+ArrowDown'); await sleep(200)
  const a1 = await at(p, 'c1')
  check(near(a1, [a0[0] + 10, a0[1] + 1], 0.01) && (await state(p)) === 'dirty', `方向键挪 10（一格）、⇧ + 方向键挪 1（${a0} → ${a1}）`)
  await sleep(450); check((await p.getByTestId('twin-said').textContent()).startsWith('已移到 X'), '读屏播报新坐标（停下 400 ms 后）')
  await p.keyboard.press(`${mod}+z`); await sleep(150)
  check(near(await at(p, 'c1'), a0, 0.01), '连着按的两下一次撤销')
  await p.keyboard.press('Tab'); await sleep(150)
  const tabbed = await p.evaluate(() => document.activeElement?.closest?.('.tw-node')?.dataset.id)
  const tb0 = tabbed && await at(p, tabbed); await p.keyboard.press('ArrowLeft'); await sleep(150)
  check(tabbed && tabbed !== 'c1' && near(await at(p, tabbed), [tb0[0] - 10, tb0[1]], 0.01), `Tab 选下一台（${tabbed}），焦点跟着，方向键挪的是它`)
  await p.keyboard.press('F2'); await sleep(150)
  check(await p.evaluate(() => document.activeElement?.dataset.testid === 'twin-name'), 'F2：光标进名称框')
  await p.keyboard.press('Escape'); await sleep(150)
  check(await p.evaluate((id) => document.activeElement?.closest?.('.tw-node')?.dataset.id === id, tabbed), '名称框 Esc：焦点回到图上这台')
  await p.keyboard.press('?'); await sleep(250)
  const keysTxt = await p.getByTestId('twin-shortcuts').textContent()
  check(keysTxt.includes(mod === 'Meta' ? '⌘Z / ⇧⌘Z' : 'Ctrl+Z / Ctrl+Shift+Z'), '? 打开快捷键表（按系统写 ⌘ 或 Ctrl）')
  await p.keyboard.press('Escape'); await sleep(300)
  check((await p.locator('[data-testid=twin-shortcuts][data-state=open]').count()) === 0 && await p.evaluate((id) => document.activeElement?.closest?.('.tw-node')?.dataset.id === id, tabbed), 'Esc 关掉快捷键表：焦点回到原来那台')
  await p.keyboard.press(']'); await sleep(150); const shut = (await p.getByTestId('twin-panel').count()) === 0
  await p.keyboard.press(']'); await sleep(150)
  check(shut && (await p.getByTestId('twin-panel').count()) === 1, '] 收起、再按展开右栏')
  // 640 宽 = 1280 的屏放大到 200%：右栏收起、没有横向滚动条；展开时盖在画布上，也不出横向滚动条
  await p.setViewportSize({ width: 640, height: 800 }); await sleep(400)
  const noX = () => p.evaluate(() => document.documentElement.scrollWidth <= innerWidth && document.body.scrollWidth <= innerWidth)
  check((await p.getByTestId('twin-panel').count()) === 0 && (await noX()), '640 宽（放大 200%）：右栏收起，没有横向滚动')
  await p.getByTestId('twin-panel-toggle').click(); await sleep(200)
  const pb = await p.getByTestId('twin-panel').boundingBox()
  check(pb && pb.x + pb.width <= 640 + 1 && (await noX()) && (await p.getByTestId('twin-editor-publish').isVisible()), '窄窗口展开右栏：盖在画布上，发布按钮还在，没有横向滚动')
  check(p.errs.length === 0, `没有 JS 报错 ${p.errs.join(' | ')}`)
  await close(p)
  // 7b Tab 的顺序（真浏览器）：DOM 顺序和坐标顺序不一样（1# 挪到下面）、3# 整个压在 2# 上
  p = await page({ 'newco.twinEditor.tipSeen': '1' }); await go(p, '/projects/21/twin'); await ready(p)
  const place = async (id, x, y) => {
    await p.locator('#twin-tab-map').click(); await sleep(100)
    await p.locator(`[data-testid=twin-dev-list] [data-id="${id}"] button`).first().click(); await sleep(150)
    await p.getByTestId('twin-pos-x').fill(String(x)); await p.keyboard.press('Enter'); await sleep(100)
    await p.getByTestId('twin-pos-y').fill(String(y)); await p.keyboard.press('Enter'); await sleep(150)
  }
  const [c2x, c2y] = await at(p, 'c2'); await place('c1', 300, 560); await place('c3', c2x, c2y)
  await p.keyboard.press('Escape'); await sleep(150)   // 取消选中：Tab 进来该落在排序的第一台
  const expected = await p.evaluate(() => [...document.querySelectorAll('[data-testid=twin-canvas] .tw-node')]
    .map((n) => { const [x, y] = n.getAttribute('transform').match(/[-\d.]+/g).map(Number); return { id: n.dataset.id, x, y } })
    .sort((a, b) => a.y - b.y || a.x - b.x || (a.id < b.id ? -1 : 1)).map((n) => n.id))
  const domOrder = await p.evaluate(() => [...document.querySelectorAll('[data-testid=twin-canvas] .tw-node')].map((n) => n.dataset.id))
  check(domOrder.join() !== expected.join() && expected.indexOf('c3') === expected.indexOf('c2') + 1, `夹具：DOM 顺序（${domOrder.join(' ')}）和坐标顺序（${expected.join(' ')}）不同，3# 压在 2# 上`)
  const here = () => p.evaluate(() => ({ id: document.activeElement?.closest?.('.tw-node')?.dataset.id || null, pos: document.querySelector('[data-testid=twin-issue-bar]').textContent.match(/X (-?\d+) Y (-?\d+)/)?.slice(1).map(Number) || null }))
  async function walk(key, start) {
    await start.focus(); const seen = []; let sync = true, skipped = 0
    for (let i = 0; i < expected.length + 12; i++) {
      await p.keyboard.press(key); await sleep(60); const h = await here()
      if (!h.id && !seen.length) { skipped++; continue }   // ⇧Tab 从右栏回来先经过画布自己的按钮（缩放条，DOM 在设备后面）
      if (!h.id) break
      seen.push(h.id); if (!near(h.pos || [NaN, NaN], await at(p, h.id), 0.01)) sync = false
    }
    return { seen, sync, skipped, out: await p.evaluate(() => ({ inNode: !!document.activeElement?.closest?.('.tw-node'), label: document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent?.trim().slice(0, 8) })) }
  }
  let w = await walk('Tab', p.getByTestId('twin-panel-toggle'))
  check(w.seen.join() === expected.join() && w.sync && !w.out.inNode && w.skipped === 0, `从顶栏 Tab 进来：按坐标一台一台走，每台一次、焦点和选中一致，最后一台再 Tab 出了设备（到「${w.out.label}」）`)
  await p.keyboard.press('Escape'); await sleep(100); await p.getByTestId('twin-panel-toggle').focus(); await p.keyboard.press('Tab'); await sleep(100)
  const first = expected[0], f0 = await at(p, first); await p.keyboard.press('ArrowDown'); await sleep(150)
  check((await here()).id === first && near(await at(p, first), [f0[0], f0[1] + 10], 0.01), `Tab 进画布后马上按方向键：挪的是第一台（${first}）`)
  await p.keyboard.press(`${mod}+z`); await sleep(100); await p.keyboard.press('Escape'); await sleep(100)
  w = await walk('Shift+Tab', p.locator('[data-testid=twin-panel] [role=tab]').first())
  check(w.seen.join() === [...expected].reverse().join() && w.sync && !w.out.inNode, `从右栏 ⇧Tab 进来：落在最后一台，倒着每台一次，第一台再 ⇧Tab 出了设备（到「${w.out.label}」）`)
  check(p.errs.length === 0, `没有 JS 报错 ${p.errs.join(' | ')}`)
  await close(p)
  // 900 宽直接进：右栏默认收起，没有横向滚动
  p = await page({ 'newco.twinEditor.tipSeen': '1' }, { width: 900, height: 800 }); await go(p, '/projects/21/twin'); await ready(p)
  check((await p.getByTestId('twin-panel').count()) === 0 && await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), '900 宽直接进：右栏收起，没有横向滚动')
  await close(p)

  // 3 手机：不加载编辑器代码；只读角色：没有编辑权限
  p = await page({}, { width: 390, height: 844 }); const urls = []; p.on('request', (r) => urls.push(r.url()))
  await go(p, '/projects/21/twin'); await p.waitForSelector('[data-testid=twin-phone-preview] svg', { timeout: 20000 })
  check((await p.getByTestId('twin-notice').textContent()).includes('请在电脑上编辑') && !urls.some((u) => /TwinEditor(\.vue|-[\w-]+\.js)/.test(u)), '手机：请在电脑上编辑，没请求编辑器代码')
  check(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), '手机 390：没有横向滚动')
  await close(p)
  p = await page({ 'newco.adminMockRole': 'viewer' }); await go(p, '/projects/21/twin'); await p.waitForSelector('[data-testid=twin-notice]', { timeout: 20000 })
  check((await p.getByTestId('twin-notice').textContent()).includes('没有编辑权限'), '只读角色：没有编辑权限')
  await close(p)

  // 4 3D 预览（#192）：拖一台没保存 → 点「3D 预览」时 three 分包请求失败 → 回编辑、写原因 +「再试一次」，位置不变；
  // 网恢复后点「再试一次」→ 重新取分包、3D 画出来（不刷新页面）；回编辑位置不变、还能撤销
  p = await page({ 'newco.twinEditor.tipSeen': '1' }); let block = true, hits = 0
  await p.route(/\/Twin3D(\.vue|-[\w-]+\.js)/, (r) => { hits++; return block ? r.abort('internetdisconnected') : r.continue() })
  await go(p, '/projects/21/twin'); await ready(p)
  const was3d = await at(p, 'c1'); await press(p, 'c1', 0, 80); await p.mouse.up(); await sleep(200)
  const moved3d = await at(p, 'c1')
  await p.getByTestId('twin-mode-3d').click()
  await p.getByTestId('twin-3d-retry').waitFor({ timeout: 20000 })
  check(hits > 0 && (await p.getByTestId('twin-mode-edit').getAttribute('aria-pressed')) === 'true' && near(await at(p, 'c1'), moved3d, 0.01) && !near(moved3d, was3d),
    `3D 分包没加载出来（请求 ${hits} 次）：回到编辑、有「再试一次」，拖过没保存的位置还在`)
  block = false; const hits0 = hits
  await p.getByTestId('twin-3d-retry').click()
  await p.locator('[data-testid=twin-3d-preview] canvas').waitFor({ timeout: 30000 })
  await p.getByTestId('twin-3d-loading').waitFor({ state: 'detached', timeout: 30000 })
  check(hits > hits0 && (await p.getByTestId('twin-mode-3d').getAttribute('aria-pressed')) === 'true', `网恢复后「再试一次」：重新取了分包（${hits - hits0} 次），3D 画出来，没刷新页面`)
  await p.getByTestId('twin-mode-edit').click(); await ready(p)
  check(near(await at(p, 'c1'), moved3d, 0.01), '回编辑：位置还是拖过的')
  await p.keyboard.press(`${mod}+z`); await sleep(200)
  check(near(await at(p, 'c1'), was3d, 0.01), '回编辑：⌘Z 撤销拖动（历史还在）')
  check(p.errs.length === 0, `3D 重试：没有 JS 报错 ${p.errs.join(' | ')}`)
  await close(p)
} catch (e) { console.log('FAIL 跑不下去：' + e.message); failed++ } finally { for (const p of live) reloaded(p) }   // 重载导致的超时也写明原因
await browser.close(); dev?.kill()
console.log(failed ? `${failed} 项失败` : '全部通过'); process.exit(failed ? 1 : 0)
