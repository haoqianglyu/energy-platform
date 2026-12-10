// 截图：先在 web/ 里 npm ci，再在本目录 node src/shoot.mjs（playwright 用仓库 web/ 的 devDependency）
import { chromium } from '../../../../web/node_modules/playwright/index.mjs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
const D = join(dirname(fileURLToPath(import.meta.url)), '..')
const only = process.argv[2]
const JOBS = [
  ['01-tab-desktop', 1440, 900, true, ['warm', 'dark', 'light']],
  ['02-tab-mobile', 390, 844, true, ['warm', 'dark']],
  ['03a-editor-select', 1600, 960, false, ['warm', 'dark']],
  ['03b-editor-pipe', 1600, 960, false, ['warm', 'dark']],
  ['04-publish-dialog', 1440, 900, false, ['warm', 'dark']],
  ['04b-publish-blocked', 1440, 900, false, ['warm']],
]
const b = await chromium.launch()
for (const [name, w, h, full, themes] of JOBS) {
  if (only && !name.startsWith(only)) continue
  for (const t of themes) {
    const p = await b.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 2 })
    p.on('pageerror', (e) => console.log(name, String(e)))
    await p.goto(`file://${D}/${name}.html?theme=${t}`)
    await p.waitForTimeout(200)
    const ov = await p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    if (ov > 0) console.log(name, t, '横向溢出', ov)
    await p.screenshot({ path: `${D}/${name}${t === 'warm' ? '' : '-' + t}.png`, fullPage: full })
    await p.close()
  }
}
await b.close()
