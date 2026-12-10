// 构建后检查：生产产物里不能有测试夹具（tests/fixtures）。src/api/mock.js 只在本地开发时引冷站夹具，
// 管理平台的模拟模式会把 mock.js 打进生产包，引法写错时夹具会跟着进去（#143 第 1 轮 Codex 建议 2）。
// 用法：npm run build 最后一步自动跑；找到就非 0 退出
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
const DIST = process.argv[2] || 'dist'
// 夹具里独有的字符串（站号 / 生成说明），产品代码不会出现
const MARKERS = ['st-chiller-01', 'resolve_layout + build_live 生成']
const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]))
const bad = []
for (const f of walk(DIST)) {
  if (!/\.(js|mjs|html|json)$/.test(f)) continue
  const t = readFileSync(f, 'utf8')
  for (const m of MARKERS) if (t.includes(m)) bad.push(`${f}: ${m}`)
}
if (bad.length) { console.error('生产产物里有测试夹具内容：\n' + bad.join('\n')); process.exit(1) }
console.log(`check-dist：${DIST} 里没有测试夹具`)
