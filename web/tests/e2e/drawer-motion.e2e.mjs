// 端到端（WebKit）：侧边 / 底部抽屉打开时不能「弹两次」，关闭时仍有退出动画（回归 fix/sheet-double-slide）。
// 背景：Sheet（@animate-ui motion-v）内容层曾残留 Tailwind duration 类，WebKit 在 motion 动画结束后又用 CSS 过渡再滑一遍。
// 做法：每个场景连开两次，rAF 逐帧采样抽屉元素的 left/top/opacity 1.8s；位置轨迹反向、或 opacity 升到 0.9 以上又掉回 0.5 以下 = 弹两次。
// 再按 Esc（或场景的 close 选择器）关闭，1.5s 内元素要消失或 opacity < 0.05，且中途至少一帧 opacity 在 0.05–0.95 之间（有退出动画）。
// 只读：只打开抽屉、取消，不提交任何写操作。不在 CI 跑（要浏览器 + 账号），发版前后手动跑：
//   ADMIN_PW=... [ADMIN_USER=admin] [AGENT_USER=demo-agent AGENT_PW=...] [ADMIN_BASE=...] [DASH_BASE=...] [LOCAL_DIST=$PWD/dist] \
//   PLAYWRIGHT=/path/to/node_modules/playwright node tests/e2e/drawer-motion.e2e.mjs
// 没给服务商账号就跳过需要服务商的场景；失败时退出码 1。
import { createRequire } from 'node:module'
import { readFile } from 'node:fs/promises'
import { join, extname } from 'node:path'
const require = createRequire(import.meta.url)
const { webkit } = require(process.env.PLAYWRIGHT || 'playwright')
const ADMIN = process.env.ADMIN_BASE || 'https://controliot.cosyhome.com.cn'
const DASH = process.env.DASH_BASE || 'https://iot.cosyhome.com.cn'
const USERS = {
  admin: { user: process.env.ADMIN_USER || 'admin', pw: process.env.ADMIN_PW },
  agent: { user: process.env.AGENT_USER, pw: process.env.AGENT_PW },
}
if (!USERS.admin.pw) { console.error('ADMIN_PW is required'); process.exit(1) }

// as：admin / agent（服务商）；mobile：390×844 + 触屏；vw：桌面视口宽（默认 1440）
// instantClose：SheetContent 跟着选中项 v-if 挂 / 卸，关闭即卸载、本来就没有退出动画（Applications.vue、Alarms.vue），关闭只查「消失」
const SCENARIOS = [
  { name: '管理平台·项目·登记项目', base: ADMIN, as: 'agent', path: '/projects', trigger: '[data-testid=project-apply]', drawer: '[data-testid=application-drawer]' },
  { name: '管理平台·我的登记·登记项目', base: ADMIN, as: 'agent', path: '/projects/applications', trigger: '[data-testid=project-apply]', drawer: '[data-testid=application-drawer]' },
  { name: '管理平台·登记审核抽屉（点登记单）', base: ADMIN, as: 'admin', path: '/projects/applications', pre: ['[role=tab]:has-text("全部")'], trigger: '[data-testid^=app-row-]', drawer: '[data-testid=app-sheet]', instantClose: true },
  { name: '管理平台·新建服务商', base: ADMIN, as: 'admin', path: '/agents', trigger: '[data-testid=agent-new]', drawer: '[data-testid=agent-drawer]' },
  { name: '管理平台·新建账号', base: ADMIN, as: 'admin', path: '/users', trigger: '[data-testid=user-new]', drawer: '[data-testid=user-drawer]' },
  { name: '管理平台·项目行详情抽屉（ListDrawer）', base: ADMIN, as: 'admin', path: '/projects', trigger: '[data-open-id]:visible', drawer: '[data-testid=list-drawer]' },
  { name: '管理平台·设备台账行详情抽屉（ListDrawer）', base: ADMIN, as: 'admin', path: '/devices', trigger: '[data-open-id]:visible', drawer: '[data-testid=list-drawer]' },
  { name: '管理平台·手机侧边栏', base: ADMIN, as: 'admin', mobile: true, path: '/projects', trigger: '[data-testid=sidebar-trigger]:visible', drawer: '[data-mobile=true]' },
  { name: '管理平台·操作日志·日期范围（手机底部抽屉）', base: ADMIN, as: 'admin', mobile: true, path: '/logs?range=custom&from=2026-12-01&to=2026-12-03', trigger: '[data-testid=logs-from]:visible', drawer: '[data-slot=sheet-content]' },
  { name: '看板·告警详情抽屉', base: DASH, as: 'admin', vw: 1024, path: '/alarms', trigger: '[data-alarm-rows] tr', drawer: '[data-slot=sheet-content]', instantClose: true },
  { name: '看板·历史·测点（手机底部抽屉）', base: DASH, as: 'admin', mobile: true, path: '/history', trigger: 'button:has-text("测点"):visible', drawer: '[data-slot=sheet-content]' },
  { name: '看板·历史·自定义时间（手机底部抽屉）', base: DASH, as: 'admin', mobile: true, path: '/history', trigger: 'button:has-text("自定义"):visible', drawer: '[data-slot=sheet-content]' },
]

const TYPES = { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html', '.svg': 'image/svg+xml', '.png': 'image/png', '.webp': 'image/webp', '.woff2': 'font/woff2', '.json': 'application/json', '.webmanifest': 'application/manifest+json' }
const b = await webkit.launch()
const pages = {}
let failed = 0

// 每个 站点 × 账号 × 视口 一个 context，登录一次复用
async function pageFor(s) {
  const key = [s.base, s.as, s.mobile ? 'm' : s.vw || 1440].join('|')
  if (pages[key]) return pages[key]
  const ctx = await b.newContext(s.mobile ? { viewport: { width: 390, height: 844 }, hasTouch: true } : { viewport: { width: s.vw || 1440, height: 900 } })
  // LOCAL_DIST=web/dist：前端用本地构建、接口仍走线上，发版前就能在真实数据上验证
  if (process.env.LOCAL_DIST) {
    const origin = new URL(s.base).origin, entry = s.base === ADMIN ? '/admin.html' : '/index.html'
    await ctx.route((u) => u.origin === origin && !u.pathname.startsWith('/api/'), async (r) => {
      const u = new URL(r.request().url()), file = extname(u.pathname) ? u.pathname : entry   // 无扩展名 = 前端路由，回入口 html
      try { r.fulfill({ status: 200, contentType: TYPES[extname(file)] || 'application/octet-stream', body: await readFile(join(process.env.LOCAL_DIST, file)) }) } catch { r.fulfill({ status: 404, body: '' }) }
    })
  }
  const p = await ctx.newPage(), acct = USERS[s.as]
  await p.goto(s.base + '/login'); await p.waitForTimeout(800)
  await p.getByLabel('用户名').fill(acct.user); await p.getByLabel('密码', { exact: true }).fill(acct.pw)
  const keep = p.getByLabel(/保持登录/); if (await keep.count()) await keep.check().catch(() => {})
  await p.getByRole('button', { name: /^登录/ }).click()
  await p.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 15000 })
  await p.waitForLoadState('networkidle').catch(() => {}); await p.waitForTimeout(3000)
  return (pages[key] = p)
}

// rAF 采样 [ms, left, top, opacity]，元素不存在记 null；取最后一个匹配（最新打开的那层）
const startSampling = (p, sel, ms) => p.evaluate(([sel, ms]) => {
  window.__s = []; const t0 = performance.now()
  const tick = () => {
    const el = [...document.querySelectorAll(sel)].pop(), r = el?.getBoundingClientRect(), cs = el && getComputedStyle(el)
    window.__s.push([Math.round(performance.now() - t0), r ? Math.round(r.left) : null, r ? Math.round(r.top) : null, cs ? +(+cs.opacity).toFixed(2) : null])
    if (performance.now() - t0 < ms) requestAnimationFrame(tick)
  }
  requestAnimationFrame(tick)
}, [sel, ms])
const samples = (p) => p.evaluate(() => window.__s)

function judgeOpen(S0) {
  // 先剔除单帧跳变（前后两帧一致、只有这一帧不同）：WebKit 里 ListDrawer 的 CSS 过渡结束那一帧偶尔采到一次中间值，
  // 不是「再滑一遍」（那是连续多帧的第二段动画）；单独计数 blip 打出来，不判失败
  const same = (a, b) => a[1] === b[1] && a[2] === b[2] && a[3] === b[3]
  const S = S0.filter((r, k) => !(k > 0 && k < S0.length - 1 && r[1] != null && S0[k - 1][1] != null && same(S0[k - 1], S0[k + 1]) && !same(r, S0[k - 1])))
  const blip = S0.length - S.length
  // 弹两次：left 或 top 轨迹反向；或 opacity 到 0.9 以上后又掉回 0.5 以下
  let rev = 0, reop = 0
  for (const i of [1, 2]) {
    const v = S.map((r) => r[i]).filter((x) => x != null); let dir = 0
    for (let k = 1; k < v.length; k++) { const d = Math.sign(v[k] - v[k - 1]); if (d && dir && d !== dir) rev++; if (d) dir = d }
  }
  let peak = false
  for (const r of S) { if (r[3] == null) continue; if (r[3] > 0.9) peak = true; else if (peak && r[3] < 0.5) { reop++; peak = false } }
  return { seen: S.filter((r) => r[1] != null).length, rev, reop, blip }
}
function judgeClose(S) {
  // 1.5s 内消失（元素没了或 opacity < 0.05）；消失前至少一帧 opacity 在 0.05–0.95 之间
  const g = S.findIndex((r) => r[3] == null || r[3] < 0.05)
  const before = g < 0 ? S : S.slice(0, g)
  return { goneAt: g < 0 ? null : S[g][0], mid: before.filter((r) => r[3] != null && r[3] >= 0.05 && r[3] <= 0.95).length }
}

for (const s of SCENARIOS) {
  if (s.as === 'agent' && !(USERS.agent.user && USERS.agent.pw)) { console.log(`skip ${s.name}  (no AGENT_USER/AGENT_PW)`); continue }
  const problems = [], runs = []
  try {
    const p = await pageFor(s)
    // 登录后有一次跳 /overview 的导航，第一次 goto 可能被打断
    try { await p.goto(s.base + s.path) } catch { await p.waitForTimeout(1500); await p.goto(s.base + s.path) }
    await p.waitForTimeout(2500)
    for (const c of s.pre || []) { await p.locator(c).first().click(); await p.waitForTimeout(1200) }
    for (let round = 1; round <= 2; round++) {
      await startSampling(p, s.drawer, 1800)
      await p.locator(s.trigger).first().click({ timeout: 5000 }); await p.waitForTimeout(2000)
      const o = judgeOpen(await samples(p))
      await startSampling(p, s.drawer, 1500)
      if (s.close) await p.locator(s.close).first().click({ timeout: 3000 }).catch(() => {}); else await p.keyboard.press('Escape')
      await p.waitForTimeout(1700)
      const c = judgeClose(await samples(p))
      runs.push({ ...o, ...c })
      if (!o.seen) problems.push(`#${round} not opened`)
      if (o.rev || o.reop) problems.push(`#${round} double (rev=${o.rev} reop=${o.reop})`)
      if (c.goneAt == null) problems.push(`#${round} not closed in 1.5s`)
      else if (!c.mid && !s.instantClose) problems.push(`#${round} close has no exit fade`)
      await p.waitForTimeout(400)
    }
  } catch (e) { problems.push(String(e.message || e).split('\n')[0]) }
  const nums = runs.map((r, i) => `#${i + 1} seen=${r.seen} rev=${r.rev} reop=${r.reop}${r.blip ? ` blip=${r.blip}` : ''} gone=${r.goneAt ?? '-'}ms mid=${r.mid}`).join('  ')
  console.log(`${problems.length ? 'FAIL' : 'ok  '} ${s.name}  ${nums}${problems.length ? '  → ' + problems.join('; ') : ''}`)
  if (problems.length) failed++
}
await b.close()
console.log(failed ? `${failed} FAILED` : 'all ok')
process.exit(failed ? 1 : 0)
