// 构建后检查：生产产物里不能有测试夹具（web/tests/fixtures、仓库根 tests/fixtures 下的 JSON / CSV）。
// src/api/mock.js 只在本地开发时引冷站夹具；管理平台的模拟模式会把 mock.js 打进生产包，引法写错时夹具会跟着进去（#143）。
// 做法：从每个夹具里取「独有标记」，产物（js / html / json）里出现任一个就失败。新加夹具不用改这里。
// - 标记来源：字符串值和对象键（长度 ≥ 8，不是纯数字 / 时间戳）；数字数组（≥ 4 个数、至少两个数有 4 位以上数字，
//   如手写摆位的坐标；[255,255,255] 这种太普通的不要），按「规范数字」比对（产物里 0.7071 可能被压成 .7071，两边都先换成 Number→String）
// - 不独有的不要：产品源码 src/ 里有的；第三方依赖（package-lock 里非开发依赖的包）里有的——依赖很大（约 150 MB），
//   只对在产物里命中的那几个标记再去依赖里查一遍，是依赖带进来的就不算（平时一个都不命中，不花时间）
// - 每个夹具在全部候选里等距取最多 CAP 个（不是只取前面几个：只打进夹具后半段也要抓得到）
// - 有夹具一个标记都取不到：构建只打警告（不因新加的测试数据挡住部署）；仓库测试 tests/check-dist.test.mjs 里硬失败（CI 红）
// - 夹具目录：web/tests/fixtures 必需（没有就报错）；仓库根 tests/fixtures 可选（只拷出 web/ 构建时没有它，打一行提示跳过；
//   deploy/caddy/Dockerfile 照样把它拷进构建阶段，容器里构建两处都查）
// 用法：npm run build 最后一步自动跑（node scripts/check-dist.mjs [dist]）；--list 打印每个夹具的标记数
import { readdirSync, readFileSync, statSync, existsSync, realpathSync } from 'node:fs'
import { join, dirname, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

export const CAP = 120
/** 夹具目录（相对 web/）：required 的没有就报错，其余没有只提示。容器里构建（deploy/caddy/Dockerfile）把它们都拷进构建阶段，tests/check-dist.test.mjs 对照着查 */
export const FIXTURE_DIRS = [{ dir: 'tests/fixtures', required: true }, { dir: '../tests/fixtures', required: false }]
const walk = (d) => (existsSync(d) ? readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)])) : [])
const NUM = /-?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?/gi
/** 文本里的数字字面量一律换成 String(Number(x))，去掉空白：「.7071」「0.70710」「 0.7071」都成「0.7071」 */
export const canonNums = (t) => t.replace(/\s+/g, '').replace(NUM, (m) => String(Number(m)))

/** 一个夹具的候选标记（按在文件里出现的顺序）：{ s, num }（num = 规范数字形式的数组） */
export function candidatesOf(file) {
  const t = readFileSync(file, 'utf8'), out = []
  if (file.endsWith('.csv')) { for (const c of t.split(/[\r\n,]+/)) out.push({ s: c.trim() }); return out.filter((m) => okStr(m.s)) }   // 带引号的单元格被逗号拆开，okStr 不要
  if (!file.endsWith('.json')) return []
  const j = JSON.parse(t)   // 解析不了直接抛（上层报「夹具不是合法 JSON」，不当成取不到标记）
  const visit = (v) => {
    if (typeof v === 'string') { if (okStr(v.trim())) out.push({ s: v.trim() }) }
    else if (Array.isArray(v)) {
      if (v.length && v.every((x) => Array.isArray(x) && x.every((y) => typeof y === 'number'))) v = v.flat()   // 嵌套坐标 [[x, y], …] 摊平再看
      if (v.length >= 4 && v.every((x) => typeof x === 'number') && v.filter((x) => String(Math.abs(x)).replace(/[.\-e+]/g, '').replace(/^0+/, '').length >= 4).length >= 2) out.push({ s: canonNums(JSON.stringify(v)), num: true })
      else v.forEach(visit)
    } else if (v && typeof v === 'object') for (const [k, x] of Object.entries(v)) { if (okStr(k)) out.push({ s: k }); visit(x) }
  }
  visit(j)
  return out
}
// 不当标记的字符串：太短；纯数字 / 时间戳；含引号、反斜杠、控制字符（产物里会被转义成 \" \n，原样搜不到）；
// 不到 10 个字符、只有字母空格的普通英文词（ethernet、recorded 这类第三方库里也常见）
const okStr = (s) => s.length >= 8 && !/^[\d\s.:\-+TZ]+$/.test(s) && !/["'\\\u0000-\u001f\u2028\u2029]/.test(s) && !(s.length < 10 && /^[A-Za-z ]+$/.test(s))

/** marks 里哪些在第三方依赖的 js / json 里出现过（数字数组按规范数字比） */
function foundIn(dirs, marks) {
  const left = new Set(marks), hit = new Set()
  for (const f of dirs.flatMap(walk)) {
    if (!left.size) break
    if (!/\.(c?js|mjs|json)$/.test(f)) continue
    const t = readFileSync(f, 'utf8')
    let tc = null
    for (const m of left) if ((m.num ? (tc ??= canonNums(t)) : t).includes(m.s)) { hit.add(m.s); left.delete(m) }
  }
  return hit
}

/** 取标记。fixtureDirs 必需（没有报错），optionalFixtureDirs 可选（没有记进 notes）。
 *  返回 { markers: [{ s, num, f }], counts: Map(夹具 → 标记数), errors: [文字], notes: [文字] } */
export function markersOf({ fixtureDirs, optionalFixtureDirs = [], srcDirs, root }) {
  const errors = fixtureDirs.filter((d) => !existsSync(d)).map((d) => `夹具目录不存在：${relative(root, d)}`)
  const notes = optionalFixtureDirs.filter((d) => !existsSync(d)).map((d) => `可选夹具目录不在（只拷出 web/ 构建时正常），跳过：${relative(root, d)}`)
  fixtureDirs = [...fixtureDirs, ...optionalFixtureDirs]
  const src = srcDirs.flatMap(walk).filter((f) => /\.(js|mjs|vue|json|css|html)$/.test(f)).map((f) => readFileSync(f, 'utf8')).join('\n')
  const srcCanon = canonNums(src)
  const per = []
  for (const f of fixtureDirs.flatMap(walk)) {
    if (!/\.(json|csv)$/.test(f)) continue
    const seen = new Set()
    let all
    try { all = candidatesOf(f) } catch (e) { errors.push(`${relative(root, f)} 不是合法 JSON：${e.message}`); continue }
    const cands = all.filter((m) => !seen.has(m.s) && seen.add(m.s) && !(m.num ? srcCanon : src).includes(m.s))
    per.push({ f: relative(root, f), cands })
  }
  const markers = [], counts = new Map()
  for (const { f, cands } of per) {
    const pick = cands.length <= CAP ? cands : Array.from({ length: CAP }, (_, i) => cands[Math.round((i * (cands.length - 1)) / (CAP - 1))])
    counts.set(f, pick.length)
    for (const m of pick) markers.push({ ...m, f })
  }
  return { markers, counts, errors, notes }
}

/** 检查产物。返回 { bad: [文字], empty: [取不到标记的夹具], markers } */
export function checkDist({ dist, ...opts }) {
  const { markers, counts, errors, notes } = markersOf(opts)
  const empty = [...counts].filter(([, n]) => !n).map(([f]) => f)
  // 产物目录写错 / 是空的 / 一个夹具都没有：检查等于没开，要报出来
  if (!walk(dist).some((f) => /\.(js|html)$/.test(f))) errors.push(`产物目录不存在或没有 js / html：${relative(opts.root, dist) || dist}`)
  if (!counts.size) errors.push('一个夹具都没找到')
  const hits = []
  for (const file of walk(dist)) {
    if (!/\.(js|mjs|html|json)$/.test(file)) continue
    const t = readFileSync(file, 'utf8'), tc = markers.some((m) => m.num) ? canonNums(t) : ''
    for (const m of markers) if ((m.num ? tc : t).includes(m.s)) hits.push({ file, m })
  }
  // 命中的标记若第三方依赖里也有，是依赖带进产物的，不算
  const lib = foundIn(opts.libDirs || [], [...new Set(hits.map((h) => h.m))])
  const bad = [], done = new Set()
  for (const { file, m } of hits) {
    if (lib.has(m.s) || done.has(file)) continue
    done.add(file)
    bad.push(`${relative(opts.root, file)}：含 ${m.f} 的「${m.s.slice(0, 60)}」`)
  }
  return { bad, empty, errors, notes, markers, counts, lib }
}

// 直接运行时才跑（被测试 import 时不跑）；路径按真实路径比（macOS 的 /var → /private/var 这类符号链接下也认得出）
if (process.argv[1] && realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url))) {
  const WEB = join(dirname(fileURLToPath(import.meta.url)), '..')
  // 第三方：package-lock 里不是 dev 的包（生产依赖的整个闭包：echarts 带的 zrender、vue 带的 @vue/* 都算；playwright、happy-dom 这类开发依赖不算）
  let lock
  try { lock = JSON.parse(readFileSync(join(WEB, 'package-lock.json'), 'utf8')) } catch (e) { console.error(`check-dist 没法检查：读不了 package-lock.json（${e.message}），分不出哪些是第三方依赖`); process.exit(2) }
  const prodPkgs = Object.entries(lock.packages || {}).filter(([k, v]) => k.startsWith('node_modules/') && !v.dev && !v.devOptional).map(([k]) => join(WEB, k))
  const opts = {
    root: WEB,
    dist: process.argv.find((a, i) => i > 1 && !a.startsWith('--')) || join(WEB, 'dist'),
    fixtureDirs: FIXTURE_DIRS.filter((d) => d.required).map((d) => join(WEB, d.dir)),
    optionalFixtureDirs: FIXTURE_DIRS.filter((d) => !d.required).map((d) => join(WEB, d.dir)),
    srcDirs: [join(WEB, 'src')],
    libDirs: prodPkgs,
  }
  const r = checkDist(opts)
  if (process.argv.includes('--list')) for (const [f, n] of r.counts) console.log(`${n}\t${f}`)
  if (r.errors.length) { console.error('check-dist 没法检查：\n' + r.errors.join('\n')); process.exit(2) }
  for (const n of r.notes) console.warn('check-dist 提示：' + n)
  if (r.empty.length) console.warn('check-dist 警告：这些夹具取不到独有标记，这次检查不到它们（npm test 会失败；请在 check-dist.mjs 的 candidatesOf 里补一种取法）：\n' + r.empty.join('\n'))
  if (r.bad.length) { console.error('生产产物里有测试夹具内容：\n' + r.bad.join('\n')); process.exit(1) }
  console.log(`check-dist：${relative(WEB, opts.dist) || opts.dist} 里没有测试夹具（${r.markers.length} 个标记，${r.counts.size} 个夹具）`)
}
