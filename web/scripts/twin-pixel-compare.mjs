// 孪生图逐像素对比（编辑器 E0 的验收证据，组态孪生图-编辑器设计 §2.2）：看板「工艺流程」卡片 + 展示模式 2D，
// 数据钉死（模拟数据 + 固定时钟 + 固定随机数 + 减少动效），截图后按 RGB 逐像素比。不加依赖：PNG 用 node:zlib 自己解。
//
//   拍：node scripts/twin-pixel-compare.mjs shoot <web 目录> <输出目录> <前缀>
//       例：before 用 origin/main 的 web（git worktree add --detach /tmp/base origin/main，node_modules 链过去），after 用本分支
//   比：node scripts/twin-pixel-compare.mjs compare <输出目录>
//       before-<站>-<宽>-<区域>.png 对 after-<站>-<宽>-<区域>.png；另比 before-air 对 after-frozen（固化前后）。任何一对有差异退出码 1
//
// 站：air = st-demo-01 模拟默认图（自动排布）；chiller = st-chiller-01；frozen = 默认图固化成 views.2d.nodes（只有本分支有）
import { readFileSync, readdirSync, mkdirSync } from 'node:fs'
import { inflateSync } from 'node:zlib'
import { join, resolve } from 'node:path'
import { spawn } from 'node:child_process'
import { createServer } from 'node:net'

const FIXED = '2026-12-10T08:00:00+08:00'

// ---- PNG 解码（8 位灰度 / RGB / RGBA、不隔行；playwright 截图就是这种）→ { w, h, rgb: Uint8Array } ----
export function decodePng(buf) {
  let p = 8, w, h, ct, idat = []
  while (p < buf.length) {
    const len = buf.readUInt32BE(p), type = buf.toString('latin1', p + 4, p + 8), d = buf.subarray(p + 8, p + 8 + len)
    if (type === 'IHDR') {
      w = d.readUInt32BE(0); h = d.readUInt32BE(4); ct = d[9]
      if (d[8] !== 8 || d[12] !== 0 || ![0, 2, 6].includes(ct)) throw new Error(`不支持的 PNG（位深 ${d[8]}、类型 ${ct}、隔行 ${d[12]}）`)
    } else if (type === 'IDAT') idat.push(d)
    else if (type === 'IEND') break
    p += 12 + len
  }
  const bpp = { 0: 1, 2: 3, 6: 4 }[ct], stride = w * bpp, raw = inflateSync(Buffer.concat(idat)), px = Buffer.alloc(h * stride)
  for (let y = 0; y < h; y++) {
    const f = raw[y * (stride + 1)], src = raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1)), o = y * stride
    for (let x = 0; x < stride; x++) {
      const a = x >= bpp ? px[o + x - bpp] : 0, b = y ? px[o - stride + x] : 0, c = x >= bpp && y ? px[o - stride + x - bpp] : 0
      const pa = Math.abs(b - c), pb = Math.abs(a - c), pc = Math.abs(a + b - 2 * c)
      px[o + x] = (src[x] + [0, a, b, (a + b) >> 1, pa <= pb && pa <= pc ? a : pb <= pc ? b : c][f]) & 255
    }
  }
  const rgb = new Uint8Array(w * h * 3)
  for (let i = 0; i < w * h; i++) for (let k = 0; k < 3; k++) rgb[i * 3 + k] = px[i * bpp + (bpp === 1 ? 0 : k)]
  return { w, h, rgb }
}
/** RGB 逐像素比：{ same, size?, n（不同的像素数）, box: [x0, y0, x1, y1] } */
export function diffPng(a, b) {
  const A = decodePng(a), B = decodePng(b)
  if (A.w !== B.w || A.h !== B.h) return { same: false, size: [A.w, A.h, B.w, B.h] }
  let n = 0, x0 = Infinity, y0 = Infinity, x1 = -1, y1 = -1
  for (let i = 0; i < A.w * A.h; i++) {
    const j = i * 3
    if (A.rgb[j] === B.rgb[j] && A.rgb[j + 1] === B.rgb[j + 1] && A.rgb[j + 2] === B.rgb[j + 2]) continue
    n++; const x = i % A.w, y = (i / A.w) | 0
    x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y)
  }
  return { same: n === 0, n, ...(n && { box: [x0, y0, x1, y1] }) }
}

async function shoot(web, out, tag) {
  mkdirSync(out, { recursive: true })
  const { chromium } = await import('playwright')
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
  const port = await new Promise((res) => { const s = createServer(); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => res(port)) }) })
  const env = { ...process.env }; delete env.VITE_API_TARGET
  const dev = spawn('npx', ['vite', '--port', String(port), '--strictPort', '--host', '127.0.0.1'], { cwd: resolve(web), env, stdio: 'ignore' })
  const BASE = `http://127.0.0.1:${port}`
  for (let i = 0; i < 120; i++) { try { if ((await fetch(BASE + '/')).ok) break } catch { /* 还没起来 */ } await sleep(500) }
  const browser = await chromium.launch()
  const VP = { 1280: [1280, 800, 2], 1440: [1440, 900, 2], 390: [390, 844, 3] }
  const boards = tag === 'before' ? ['air', 'chiller'] : ['air', 'chiller', 'frozen']
  const jobs = boards.flatMap((b) => [...[1280, 1440, 390].map((vp) => [b, vp, 'card']), [b, 1280, 'display']])
  try {
    for (const [board, vp, where] of jobs) {
      const [width, height, dpr] = VP[vp]
      const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: dpr, isMobile: vp < 500, hasTouch: vp < 500, reducedMotion: 'reduce' })
      await ctx.addInitScript((b) => {
        localStorage.setItem('newco.theme', 'warm')
        if (b !== 'air') localStorage.setItem('newco.mock.twinBoard', b)
        let s = 42; Math.random = () => ((s = (s * 1103515245 + 12345) % 2147483648) / 2147483648)   // 固定随机数
      }, board)
      const p = await ctx.newPage()
      await p.clock.setFixedTime(new Date(FIXED))   // Date.now 固定：模拟读数（罐压按时间起伏）、冷站模拟都钉死
      await p.goto(BASE + (where === 'display' ? '/display?view=2d' : '/'))
      await p.waitForSelector('.tw2d-wrap svg', { timeout: 30000 })
      await sleep(1500)
      const name = `${tag}-${board}-${vp}-${where}`
      if (where === 'card') {
        const card = p.locator('section', { hasText: '工艺流程' }).first()
        await card.scrollIntoViewIfNeeded()
        await p.locator('.tw2d-wrap').first().screenshot({ path: join(out, `${tag}-${board}-${vp}-2d.png`) })
        await card.screenshot({ path: join(out, name + '.png') })
      } else await p.screenshot({ path: join(out, name + '.png') })
      console.log('拍', name)
      await ctx.close()
    }
  } finally { await browser.close(); dev.kill() }
}

function compare(dir) {
  const files = readdirSync(dir).filter((f) => f.startsWith('before-') && f.endsWith('.png')).sort()
  let bad = 0
  for (const f of files) {
    const pairs = [[f, f.replace('before-', 'after-')]]
    if (f.startsWith('before-air-')) pairs.push([f, f.replace('before-air-', 'after-frozen-')])
    for (const [a, b] of pairs) {
      let r
      try { r = diffPng(readFileSync(join(dir, a)), readFileSync(join(dir, b))) } catch (e) { r = { same: false, err: e.message } }
      if (!r.same) bad++
      console.log(`${r.same ? '相同' : '不同'}  ${a}  ↔  ${b}${r.same ? '' : '  ' + JSON.stringify(r)}`)
    }
  }
  const n = files.length + files.filter((f) => f.startsWith('before-air-')).length
  console.log(`共 ${n} 对，不同 ${bad} 对（RGB 逐像素，零容差）`)
  // 一对都没有 / 少了基线也算失败（#148 第 2 轮 Codex 建议）：shoot 固定拍 21 对
  if (n < 21) { console.log(`应有 21 对，只找到 ${n} 对：目录不对或少了 before-* 基线`); return bad || 1 }
  return bad
}

const [cmd, ...args] = process.argv.slice(2)
if (cmd === 'shoot') await shoot(...args)
else if (cmd === 'compare') process.exit(compare(args[0]) ? 1 : 0)
else if (cmd) { console.error('用法见文件开头'); process.exit(2) }
