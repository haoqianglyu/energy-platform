// 全景悬浮件排版检查：内嵌（/pano）和全屏演示（/pano/show），在常见电脑 / 平板 / 手机宽度下逐个量：
// ① 悬浮件里的字没有断行（每段文字只占一行）；② 悬浮件两两不重叠；③ 不伸出全景画面、内容没被裁掉；④ 该有的件都在（不能靠藏起来过关）。
// 窄屏另外打开统计抽屉再量一遍；宽屏收起右侧面板再量一遍（把手和搜索图标要在、别的件重新贴边）；全屏演示再换一个很长的项目名量一遍（⑤ 要用省略号收住，不挤别的件）。mobile-overflow 只量手机视口的横向溢出，中间宽度的断字和重叠量不到，所以单独一份。
//   cd web && node tests/e2e/pano-layout.e2e.mjs      # 自己起 dev server（CI 跟在 test:mobile 后面跑）
//   BASE=http://localhost:5173 SHOTS=/tmp/x ...       # 用现成的 dev server；每个组合存一张截图
//   GPU=1 ...                                          # 本机有显卡时：3D 照常画，截图里有画面（默认停画，只量排版）
import { spawn } from 'node:child_process'
import { createServer } from 'node:net'
import { mkdir } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const HERE = dirname(fileURLToPath(import.meta.url))
const SHOTS = process.env.SHOTS || '', FAILED = join(HERE, 'shots-failed')
const DESKTOP = [[1920, 1080], [1728, 1000], [1536, 730], [1440, 800], [1366, 660], [1280, 640], [1180, 520], [1024, 768], [768, 1024], [1440, 800]]   // 最后再拉宽回来：收进抽屉的统计面板要自己回到右边
const PHONE = [[390, 844]]
const MODES = [['embed', '/pano'], ['show', '/pano/show']]

async function devServer() {
  if (process.env.BASE) return { base: process.env.BASE.replace(/\/$/, ''), stop() {} }
  const port = await new Promise((res) => { const s = createServer().listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)) }) })
  const env = { ...process.env }; delete env.VITE_API_TARGET
  const p = spawn(process.execPath, [join(HERE, '../../node_modules/vite/bin/vite.js'), '--port', String(port), '--strictPort', '--host', '127.0.0.1'], { cwd: join(HERE, '../..'), env, stdio: 'ignore' })
  const base = `http://127.0.0.1:${port}`
  for (let i = 0; i < 120; i++) {
    try { if ((await fetch(base + '/')).ok) return { base, stop: () => p.kill() } } catch { /* 还没起来 */ }
    await new Promise((r) => setTimeout(r, 500))
  }
  p.kill(); throw new Error('dev server 60 秒没起来')
}

/** 在页面里量，返回问题列表（空 = 通过） */
export const measure = ({ phone, compact, drawer, long, folded }) => {
  const root = document.querySelector('.pano'), R = root.getBoundingClientRect(), out = []
  const seen = (el) => el && el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) && el.getBoundingClientRect().width > 0
  const names = { 品牌: '.pn-brand', 页签: '.views', 右上按钮: '.right', 大数字: '.hero .big', 大数字标题: '.hero .cap', 大数字说明: '.hero .line:not(.dim)', 大数字说明2: '.hero .line.dim', 标签: '.chips', 统计面板: '.side', 把手: '.edge', 搜索图标: '.find', 问AI: '.zz-fab', 图例: '.lg', 机位条: '.shots', 更新时间: '.upd' }
  const must = ['品牌', '右上按钮', '大数字', '大数字标题', '大数字说明', '大数字说明2', '机位条', ...(compact ? [] : ['页签', '标签', '把手', folded ? '搜索图标' : '统计面板', '图例', '更新时间'])]
  if (compact && drawer) must.push('统计面板', '把手')
  if (![...root.querySelectorAll('.sim')].some(seen)) out.push('没有「模拟数据」标注')
  if (folded && seen(root.querySelector('.side'))) out.push('面板没收起')
  if (compact && !drawer && seen(root.querySelector('.edge'))) out.push('抽屉收着时不该有把手')
  const box = {}
  for (const [n, sel] of Object.entries(names)) {
    const el = root.querySelector(sel)
    if (!seen(el)) { if (must.includes(n)) out.push(`${n} 看不见`); continue }
    let r = el.getBoundingClientRect()
    if (n.startsWith('大数字')) { const g = document.createRange(); g.selectNodeContents(el); const q = g.getBoundingClientRect(); r = new DOMRect(q.left, r.top, q.width, r.height) }   // 块级文字：宽按字量（不按整行的盒子），高按行高
    box[n] = r
    if (r.left < R.left - 1 || r.right > R.right + 1 || r.top < R.top - 1 || r.bottom > R.bottom + 1) out.push(`${n} 伸出画面`)
    const scrolls = (n === '机位条' && phone) || n === '品牌' || n === '把手'   // 手机机位条本来就横滑；品牌名太长用省略号；把手只有图标，伸出去的是看不见的点按区
    if (!scrolls && el.scrollWidth > el.clientWidth + 1 && el.clientWidth) out.push(`${n} 内容被裁（${el.scrollWidth} > ${el.clientWidth}）`)
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
    while (w.nextNode()) {
      const t = w.currentNode, s = t.nodeValue.trim()
      if (!s || !seen(t.parentElement) || t.parentElement.closest('.pn-note, svg')) continue
      const g = document.createRange(); g.selectNodeContents(t)
      const lines = new Set([...g.getClientRects()].filter((q) => q.width > 0).map((q) => Math.round(q.top)))
      if (lines.size > 1) out.push(`${n}「${s}」断成 ${lines.size} 行`)
    }
  }
  const ks = Object.keys(box)
  for (let i = 0; i < ks.length; i++) for (let j = i + 1; j < ks.length; j++) {
    const a = box[ks[i]], b = box[ks[j]]
    if (drawer && ['统计面板', '把手'].some((k) => k === ks[i] || k === ks[j])) continue   // 抽屉（和它上沿的把手）本来就盖在画面下半部分上
    if (ks[i] === '把手' && ks[j] === '搜索图标') continue   // 搜索图标就在把手里
    if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) out.push(`${ks[i]} 和 ${ks[j]} 重叠`)
  }
  if (folded) {   // 收起后各件贴右边：标签、更新时间标签离右边缘 16，更新时间不超过 46（矮窗口给把手让位）；机位条单独一行时在整个画面正中，和图例、更新时间同一行时夹在两者中间
    for (const [k, max] of [['标签', 17], ['更新时间', 47]]) if (box[k] && R.right - box[k].right > max) out.push(`${k} 没有重新贴边（离右边 ${Math.round(R.right - box[k].right)}）`)
    if (box.把手 && R.right - box.把手.right > 1) out.push('把手没有贴在右边缘')
    if (box.机位条 && box.图例 && box.更新时间) {
      const b = box.机位条, mid = (b.left + b.right) / 2, sameRow = Math.abs(b.bottom - box.图例.bottom) < 30, pad = parseFloat(getComputedStyle(root.querySelector('.bottom')).paddingRight) - 16
      const want = sameRow ? (box.图例.right + box.更新时间.left) / 2 : (R.left + R.right - pad) / 2
      if (Math.abs(mid - want) > 3) out.push(`机位条没有重新居中（差 ${Math.round(mid - want)}）`)
    }
  }
  if (long) {   // 项目名换成很长的：要真的放不下，并且用省略号收住
    const el = root.querySelector('.pn-brand .name')
    if (el.scrollWidth <= el.clientWidth || getComputedStyle(el).textOverflow !== 'ellipsis' || getComputedStyle(el).overflowX === 'visible') out.push('长项目名没有用省略号收住')
  }
  return out
}

const { base, stop } = await devServer()
let bad = 0, n = 0, browser
try {
  browser = await chromium.launch({ args: process.env.GPU ? ['--use-angle=metal', '--enable-gpu'] : [] })
  // 四个组（电脑 / 手机 × 内嵌 / 全屏）互不相干，各开一页同时量
  const groups = [[DESKTOP, false], [PHONE, true]].flatMap(([sizes, phone]) => MODES.map(([mode, path]) => ({ sizes, phone, mode, path })))
  await Promise.all(groups.map(async ({ sizes, phone, mode, path }) => {
    const ctx = await browser.newContext({ viewport: { width: sizes[0][0], height: sizes[0][1] }, isMobile: phone, hasTouch: phone })
    await ctx.addInitScript(() => {
      localStorage.setItem('newco.mock.pano', '1'); localStorage.setItem('newco.station', '291')
      Object.defineProperty(Navigator.prototype, 'hardwareConcurrency', { get: () => 8 })
    })
    // 这里只量 DOM：舞台建好后就停掉 3D 的逐帧绘制。没有显卡的机器（CI）软件渲染 1080p 很慢，画面本身不归这份检查管
    if (!process.env.GPU) await ctx.addInitScript(() => {
      const raf = window.requestAnimationFrame.bind(window)
      window.requestAnimationFrame = (f) => (f.name === 'loop' && document.querySelector('.pano[data-ready]') ? 0 : raf(f))   // loop = stage.js 的逐帧循环；别的（面板滑动的过渡）照常走
    })
    const page = await ctx.newPage()
    await page.goto(`${base}${path}?q=low`)
    await page.waitForSelector('.pano[data-ready]', { timeout: 120000 })
    await page.waitForTimeout(1300)   // 看板页头是异步出来的，内嵌高度每秒重量一次
    const check = async (w, h, drawer, long = false, mark = '', folded = false) => {
      // 先等页面收到新宽度、换好版式（CI 慢时 resize 会晚到），再等画布跟着改大小；5 秒还没换就照样量，让它报出来。按毫秒轮询，不靠逐帧回调
      await page.waitForFunction((c) => document.querySelector('.pano').classList.contains('compact') === c, w < 1000, { polling: 50, timeout: 5000 }).catch(() => {})
      await page.waitForTimeout(300)
      // 面板滑动 320 毫秒，慢机器更久：等过渡都停了再量；5 秒还没停就照样量
      await page.waitForFunction(() => !document.querySelector('.side-enter-active, .side-leave-active') && [...document.querySelectorAll('.side, .edge, .chips, .bottom')].every((e) => !e.getAnimations().some((a) => a.playState === 'running')), null, { polling: 50, timeout: 5000 }).catch(() => {})
      const probs = await page.evaluate(measure, { phone, compact: w < 1000, drawer, long, folded }), tag = `${mode}-${w}${drawer ? '-drawer' : ''}${folded ? '-fold' : ''}${long ? '-long' : ''}${mark}`
      n++
      if (probs.length) bad++
      console.log(`${probs.length ? 'FAIL' : 'ok  '} ${tag}${probs.length ? '\n     ' + probs.join('\n     ') : ''}`)
      const dir = SHOTS || (probs.length ? FAILED : '')
      if (dir) { await mkdir(dir, { recursive: true }); await page.screenshot({ path: join(dir, `pano-${tag}.png`) }) }
    }
    for (const [i, [w, h]] of sizes.entries()) {
      await page.setViewportSize({ width: w, height: h })
      await check(w, h, false, false, i && w > sizes[i - 1][0] ? '-back' : '')
      const toggle = page.getByRole('button', { name: '统计', exact: true })
      if (w < 1000 && !(await toggle.count())) { bad++; n++; console.log(`FAIL ${mode}-${w} 没有「统计」按钮`) }
      if (w < 1000 && await toggle.count()) { await toggle.click(); await check(w, h, true); await toggle.click() }
      if (w >= 1000) { const grip = page.getByTestId('pano-grip'); await grip.click(); await check(w, h, false, false, '', true)
        if (mode === 'embed') {   // 开了「问 AI」的账号：右下角有悬浮按钮（位置大小照 AiChat.vue 的「问 AI」按钮），收起后不能盖住更新时间
          await page.evaluate(() => { document.body.classList.add('has-ai-fab'); const b = document.createElement('div'); b.className = 'zz-fab'; b.style.cssText = 'position:fixed;right:16px;bottom:24px;width:88px;height:44px;z-index:40'; document.querySelector('.pano').append(b) })
          await check(w, h, false, false, '-ai', true)
          await page.evaluate(() => { document.body.classList.remove('has-ai-fab'); document.querySelector('.zz-fab').remove() })
        }
        await grip.click() }
      if (mode === 'show') {   // 全屏演示左上角是项目名：换成很长的再量一遍，量完换回来
        const name = page.locator('.pn-brand .name'), old = await name.textContent()
        await name.evaluate((el) => { el.textContent = '某某农业机械制造（中国）有限公司第二生产基地一期二期联合厂房能源管理项目'.repeat(4) })
        await check(w, h, false, true)
        await name.evaluate((el, t) => { el.textContent = t }, old)
      }
    }
    await ctx.close()
  }))
} finally { await browser?.close(); stop() }
console.log(bad ? `全景排版：${n} 个组合里 ${bad} 个有问题` : `全景排版：${n} 个组合全部通过`)
process.exit(bad ? 1 : 0)
