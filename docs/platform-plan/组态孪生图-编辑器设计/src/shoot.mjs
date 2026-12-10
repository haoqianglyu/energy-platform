// 截图：先在 web/ 里 npm ci，再 node src/build.mjs && node src/shoot.mjs [名字前缀]
// PNG 不进仓库。默认出在本目录；SHOTS=/别的目录 可以改输出位置；PW=…/playwright/index.mjs 可以指定别处装好的 playwright。
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
const D = join(dirname(fileURLToPath(import.meta.url)), '..')
const { chromium } = await import(process.env.PW || '../../../../web/node_modules/playwright/index.mjs')
const OUT = process.env.SHOTS || D
const only = process.argv[2]
const JOBS = [
  ['m1-main', 1280, 800, false, ['warm', 'dark', 'light']],
  ['m2-drag', 1280, 800, false, ['warm']],
  ['m3-props', 1280, 800, false, ['warm']],
  ['m4-conflict', 1280, 800, false, ['warm', 'dark']],
  ['m5-phone', 390, 844, true, ['warm', 'dark']],
  ['f1-pipe', 1440, 900, false, ['warm', 'dark']],
  ['f2-library', 1440, 900, false, ['warm']],
  ['f3-bind', 1440, 900, false, ['warm']],
  ['f4-multi', 1440, 900, false, ['warm']],
]
const b = await chromium.launch()
for (const [name, w, h, full, themes] of JOBS) {
  if (only && !name.startsWith(only)) continue
  for (const t of themes) {
    const p = await b.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 2 })
    p.on('pageerror', (e) => console.log(name, String(e)))
    await p.goto(`${pathToFileURL(join(D, name + '.html'))}?theme=${t}`)
    await p.waitForTimeout(200)
    const ov = await p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    if (ov > 0) console.log(name, t, '横向溢出', ov)
    await p.screenshot({ path: `${OUT}/${name}${t === 'warm' ? '' : '-' + t}.png`, fullPage: full })
    await p.close()
  }
}
await b.close()
