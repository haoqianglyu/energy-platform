// WCAG 2.x 对比度检查：tokens.md §3 的前景 / 背景配对，在浅色 / 暖色 / 深色三套主题上逐对计算，低于 AA 就退出码 1。
// 用法：node scripts/contrast.mjs（npm test 里的 tests/contrast.test.mjs 也调用它）。token 从 tailwind.css + admin.css 读，半透明色叠在所给背景上再算。
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8')
const CSS = read('../src/styles/tailwind.css') + read('../src/admin/admin.css')

function block(sel) {
  const out = {}
  const re = new RegExp(sel.replace(/[[\]"().]/g, '\\$&') + '\\s*\\{([^}]*)\\}', 'g')
  for (const m of CSS.matchAll(re)) for (const d of m[1].matchAll(/--(ui-|tw-)([\w-]+)\s*:\s*([^;]+);/g)) out[(d[1] === 'tw-' ? 'tw-' : '') + d[2]] = d[3].trim()   // 孪生图画布变量记成 tw-xxx
  return out
}
const root = block(':root')
export const THEMES = { light: root, warm: { ...root, ...block(':root[data-theme="warm"]') }, dark: { ...root, ...block(':root[data-theme="dark"]') } }

function resolve(t, v, depth = 0) {
  const m = /^var\(--ui-([\w-]+)\)$/.exec(v)
  return m && depth < 8 ? resolve(t, t[m[1]], depth + 1) : v
}
function rgba(v) {
  let m = /^#([0-9a-f]{6})$/i.exec(v)
  if (m) return [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16)).concat(1)
  m = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:\s*[/,]\s*([\d.]+)(%?))?\s*\)$/.exec(v)
  if (m) return [+m[1], +m[2], +m[3], m[4] == null ? 1 : m[5] ? m[4] / 100 : +m[4]]
  throw new Error('无法解析颜色 ' + v)
}
const over = (fg, bg) => fg.slice(0, 3).map((c, i) => c * fg[3] + bg[i] * (1 - fg[3])).concat(1)
const lum = (c) => { const [r, g, b] = c.slice(0, 3).map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4 }); return 0.2126 * r + 0.7152 * g + 0.0722 * b }
export function ratio(t, fg, bg, base = 'card') {
  // 'primary/90' = 这个 token 再乘 90% 透明度（对应 Tailwind 的 bg-primary/90 这类写法）
  const col = (k) => {
    const m = /^([\w-]+)\/(\d+)$/.exec(k)
    if (!m) return k.startsWith('#') ? k : resolve(t, t[k])
    const c = rgba(resolve(t, t[m[1]]))
    return `rgb(${c[0]} ${c[1]} ${c[2]} / ${c[3] * m[2] / 100})`
  }
  const b = over(rgba(col(bg)), rgba(col(base === bg ? 'background' : base)))
  const f = over(rgba(col(fg)), b)
  const [hi, lo] = [lum(f), lum(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

// [前景, 背景, 最低值, 只查哪些主题（省略 = 三套都查）]。半透明背景默认叠在 card 上
export const PAIRS = [
  // 孪生图画布（组态孪生图-界面设计 3.2）：图元里的字对图元底、画布上的字对画布底；告警字红；符号线对图标底、选中框 / 管道边对画布 ≥ 3
  ...['tw-ink', 'tw-ink2', 'tw-muted', 'tw-crit-ink', 'warning-ink'].flatMap((f) => [[f, 'tw-tile', 4.5], [f, 'tw-bg', 4.5], [f, 'tw-chip', 4.5]]),
  ['tw-sym', 'tw-well', 3], ['tw-sym', 'tw-tile', 3], ['tw-sel', 'tw-bg', 3],
  // 编辑器叠加层（编辑器设计 §6）：对齐线和它的字（等间距的数字也是这个色）对画布底 / 胶囊底（card）是字 ≥ 4.5；
  // 选中框角上的小方块描边对设备卡底 ≥ 3。拖到别的设备上时选中框换成 warning-ink（warning 在浅色画布上只有 2.95），上面 warning-ink / tw-bg 已经查 4.5
  ['tw-guide', 'tw-bg', 4.5], ['tw-guide', 'card', 4.5], ['tw-sel', 'tw-tile', 3],
  // 管道：浅色 / 暖色靠深一档的外沿、深色靠内芯从画布上分出来
  ['tw-air-edge', 'tw-bg', 3, ['light', 'warm']], ['tw-air', 'tw-bg', 3, ['dark']],
  ['foreground', 'background', 4.5], ['foreground', 'card', 4.5], ['popover-foreground', 'popover', 4.5],
  ['muted-foreground', 'background', 4.5], ['muted-foreground', 'card', 4.5], ['muted-foreground', 'muted', 4.5], ['muted-foreground', 'accent', 4.5],
  ['muted-foreground', 'sidebar', 4.5], ['muted-foreground', 'popover', 4.5],
  ['text-2', 'background', 4.5], ['text-2', 'card', 4.5],
  ['primary-foreground', 'primary', 4.5], ['primary', 'card', 4.5], ['primary', 'background', 4.5],
  // 按钮悬停实际用的是 bg-primary/90（叠在卡片上），不是 --ui-primary-hover；深色下这是余量最小的一对
  ['primary-foreground', 'primary/90', 4.5],
  ['sidebar-accent-foreground', 'sidebar-accent', 4.5], ['sidebar-foreground', 'sidebar', 4.5],
  ['warning-ink', 'card', 4.5], ['success-ink', 'card', 4.5], ['destructive-ink', 'card', 4.5],
  ['ai', 'ai-soft', 4.5], ['ai', 'card', 4.5],
  ['success-ink', 'success-soft', 4.5], ['warning-ink', 'warning-soft', 4.5],
  ['destructive-ink', 'destructive-soft', 4.5], ['primary', 'primary-soft', 4.5, ['warm', 'dark']],
  ['muted-foreground', 'primary-soft', 4.5, ['warm', 'dark']], ['#ffffff', 'destructive', 4.5, ['warm']], ['#ffffff', 'primary-hover', 4.5, ['warm']],
  ['info', 'card', 4.5, ['warm']], ['info', 'muted', 4.5, ['warm']],
  // 暖色选中 / hover 底（2026-11-15 去冷色）：侧栏选中项、列表选中项都是暖灰褐底 + 墨褐字
  ['sidebar-foreground', 'sidebar-accent', 4.5, ['warm']], ['foreground', 'accent', 4.5, ['warm']], ['foreground', 'muted', 4.5, ['warm']],
  // 非文字（WCAG 1.4.11 ≥ 3:1）。输入框 / 复选框边是控件边界，三套主题都查
  // 侧栏选中底只靠底色区分（没有指示条），和侧栏底至少 1.2:1；未选中项的 muted 图标在 hover 底上 ≥ 3:1
  ['sidebar-accent', 'sidebar', 1.2, ['warm']], ['muted-foreground', 'sidebar-accent', 3, ['warm']],
  ['ring', 'card', 3], ['ring', 'background', 3], ['input', 'card', 3], ['input', 'background', 3], ['input', 'muted', 3],
  // 豁免：冷浅色的状态绿 success（#2ca677）和图表序列 chart-1..5（chart-2 同为品牌绿，约 2.9:1）只查暖色 / 深色。
  // 原因：曲线和序列都配了图例、轴标签和数值行，颜色不单独承载信息（1.4.11 只要求「理解内容所必需」的图形部分 ≥ 3:1）；
  // 状态绿旁边一律带文字 / 图标。冷浅色是历史配色，按技术负责人 2026-11-15 的决定保持不动。
  // 加色稿（docs/design/accent-pass/tokens.md §6.2，2026-11-15）：浅色 success 改 #1f8f63、图表序列改类别色后，原先冷浅色的豁免取消，三套主题都查
  ['success', 'card', 3], ['warning', 'card', 3], ['destructive', 'card', 3], ['info', 'card', 3], ['ai', 'card', 3],
  ['success', 'muted', 3], ['info', 'info-soft', 4.5],
  ...[1, 2, 3, 4, 5].map((i) => [`chart-${i}`, 'card', 3]),
  ...['pressure', 'energy', 'cycles', 'load', 'leak'].map((c) => [`cat-${c}`, 'card', 3]),
  // 标题图标块：图标对块 ≥ 3；浅色 / 暖色是实底，块对页面底也 ≥ 3（深色是 16% 透明底，不作为独立图形）
  ['title-icon-fg', 'title-icon-bg', 3], ['title-icon-bg', 'background', 3, ['light', 'warm']],
  // 浅色侧栏选中改青底青字
  ['sidebar-accent-foreground', 'sidebar-accent', 4.5],
  // 豁免：数量为 0 的状态统计卡顶部色条用 border 灰（对卡片约 1.2:1），不进表。它是装饰性占位：数量、标签都是文字，
  // 色条不承载信息，1.4.11 不要求 3:1；和卡片边框同色，正是要它「不像一种状态」（加色稿 tokens.md §1 / §3，2026-11-15）
  // 对象色：细色条对卡片、图标对图标块（soft 透明的叠在卡片上算）
  ...['agent', 'project', 'account', 'device', 'gateway', 'alarm'].flatMap((o) => [[`obj-${o}`, 'card', 3], [`obj-${o}`, `obj-${o}-soft`, 3]]),
]

export function check() {
  const rows = []
  for (const [name, t] of Object.entries(THEMES)) for (const [fg, bg, min, only] of PAIRS) {
    if (only && !only.includes(name)) continue
    if (!fg.startsWith('#') && t[fg] == null) { rows.push({ theme: name, fg, bg, min, r: NaN, fail: true, why: '缺 token' }); continue }
    if (t[bg.replace(/\/\d+$/, '')] == null) { rows.push({ theme: name, fg, bg, min, r: NaN, fail: true, why: '缺 token' }); continue }
    const r = ratio(t, fg, bg)
    rows.push({ theme: name, fg, bg, min, r, fail: !(r >= min) })
  }
  return rows
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const rows = check(), bad = rows.filter((x) => x.fail)
  for (const x of rows) console.log(`${x.fail ? '✗' : '✓'} ${x.theme.padEnd(5)} ${x.fg} / ${x.bg}  ${Number.isNaN(x.r) ? x.why : x.r.toFixed(2)}  (≥ ${x.min})`)
  console.log(bad.length ? `\n${bad.length} 对低于 AA` : `\n全部 ${rows.length} 对达到 AA`)
  process.exit(bad.length ? 1 : 0)
}
