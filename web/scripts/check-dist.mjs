// 构建后检查：生产产物里不能有测试夹具（web/tests/fixtures、仓库根 tests/fixtures 下的 JSON / CSV）。
// src/api/mock.js 只在本地开发时引冷站夹具；管理平台的模拟模式会把 mock.js 打进生产包，引法写错时夹具会跟着进去（#143 Codex 第 1 轮建议 2）。
// 通用做法（#143 Opus 第 2 轮细节 2）：从每个夹具里取「独有字符串」当标记——长度 ≥ 8、src/ 里没有出现过的字符串值 / 单元格，
// 每个夹具最多取 40 个；产物（js / html / json）里出现任一个就失败。新加夹具不用改这里。
// 用法：npm run build 最后一步自动跑（node scripts/check-dist.mjs [dist]）；也可传 --self-test 看取到的标记数
import { readdirSync, readFileSync, statSync, existsSync } from 'node:fs'
import { join, dirname, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const WEB = join(dirname(fileURLToPath(import.meta.url)), '..')
const DIST = process.argv.find((a, i) => i > 1 && !a.startsWith('--')) || join(WEB, 'dist')
const FIXTURE_DIRS = [join(WEB, 'tests/fixtures'), join(WEB, '../tests/fixtures')]
const walk = (d) => (existsSync(d) ? readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)])) : [])

// 产品源码全文：夹具里的字符串若在源码里也有（设备类型名、单位、通用文案），不算独有
const srcText = walk(join(WEB, 'src')).filter((f) => /\.(js|mjs|vue|json|css|html)$/.test(f)).map((f) => readFileSync(f, 'utf8')).join('\n')

function stringsOf(file) {
  const t = readFileSync(file, 'utf8')
  if (file.endsWith('.json')) {
    const out = []
    const visit = (v) => { if (typeof v === 'string') out.push(v); else if (v && typeof v === 'object') Object.values(v).forEach(visit) }
    try { visit(JSON.parse(t)) } catch { return [] }
    return out
  }
  if (file.endsWith('.csv')) return t.split(/[\r\n,]+/)
  return []
}
const markers = []
for (const dir of FIXTURE_DIRS) for (const f of walk(dir)) {
  const seen = new Set()
  for (const s0 of stringsOf(f)) {
    const s = s0.trim()
    if (s.length < 8 || seen.has(s) || /^[\d\s.:\-+TZ]+$/.test(s) || srcText.includes(s)) continue   // 纯数字 / 时间戳不算
    seen.add(s)
    if (seen.size >= 40) break
  }
  for (const s of seen) markers.push({ s, f: relative(WEB, f) })
}

if (process.argv.includes('--self-test')) { console.log(`夹具标记 ${markers.length} 个，来自 ${new Set(markers.map((m) => m.f)).size} 个夹具`); process.exit(0) }
const bad = []
for (const f of walk(DIST)) {
  if (!/\.(js|mjs|html|json)$/.test(f)) continue
  const t = readFileSync(f, 'utf8')
  for (const m of markers) if (t.includes(m.s)) { bad.push(`${relative(WEB, f)}：含 ${m.f} 的「${m.s.slice(0, 60)}」`); break }
}
if (bad.length) { console.error('生产产物里有测试夹具内容：\n' + bad.join('\n')); process.exit(1) }
console.log(`check-dist：${relative(WEB, DIST) || DIST} 里没有测试夹具（${markers.length} 个标记）`)
