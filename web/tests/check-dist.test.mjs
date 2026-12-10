// scripts/check-dist.mjs（构建后检查产物里没有测试夹具）的回归测试：#143 第 3 轮 Codex / Opus 遗留
// 1. 取不到标记的夹具要报出来（不能静默放过）；仓库里现有的每个夹具都要取得到（手写摆位快照只有键和数字数组）
// 2. 标记在全部候选里等距取：只打进夹具后半段也抓得到
// 3. 第三方依赖里也有的字符串，产物里出现不算夹具泄漏
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, readFileSync, copyFileSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { posix } from 'node:path'
import { join, dirname } from 'node:path'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import { checkDist, markersOf, canonNums, CAP, FIXTURE_DIRS } from '../scripts/check-dist.mjs'

const WEB = join(dirname(fileURLToPath(import.meta.url)), '..')
function sandbox(files) {
  const root = mkdtempSync(join(tmpdir(), 'chkdist-t-'))
  for (const [p, body] of Object.entries(files)) { mkdirSync(dirname(join(root, p)), { recursive: true }); writeFileSync(join(root, p), typeof body === 'string' ? body : JSON.stringify(body)) }
  const opts = { root, dist: join(root, 'dist'), fixtureDirs: [join(root, 'fx')], srcDirs: [join(root, 'src')], libDirs: [join(root, 'nm/lib')] }
  return { opts, done: () => rmSync(root, { recursive: true, force: true }) }
}

test('仓库里每个夹具都取得到标记（含只有键和数字数组的手写摆位快照）', () => {
  const { counts } = markersOf({ root: WEB, fixtureDirs: [join(WEB, 'tests/fixtures'), join(WEB, '../tests/fixtures')], srcDirs: [join(WEB, 'src')] })
  assert.ok(counts.size >= 6)
  for (const [f, n] of counts) assert.ok(n > 0, `${f} 取不到标记`)
  assert.ok(counts.get('tests/fixtures/twin-hand-place-664f5f1.json') > 0)
})

test('嵌套的坐标数组（[[x, y], …]）摊平后也取得到标记', () => {
  const s = sandbox({ 'fx/n.json': { path: [[13500, 0], [8400, 1], [3600, 2]] }, 'src/a.js': '', 'dist/a.js': '' })
  try { assert.deepEqual(markersOf(s.opts).markers.map((m) => m.s), ['[13500,0,8400,1,3600,2]']) } finally { s.done() }
})

test('取不到标记的夹具报出来', () => {
  const s = sandbox({ 'fx/short.json': { a: 'x', b: [1, 2] }, 'fx/ok.json': { name: '某夹具独有的名字 abc' }, 'src/a.js': '', 'dist/a.js': '' })
  try {
    const r = checkDist(s.opts)
    assert.deepEqual(r.empty, ['fx/short.json'])
    assert.deepEqual(r.bad, [])
  } finally { s.done() }
})

test('数字数组（坐标）也是标记，太普通的不要：产物里被压缩写法（.7071、去空白）照样认出', () => {
  const s = sandbox({ 'fx/place.json': { 'st-x': { ch1: [13500, 0, 800, -0.7071, 0.7071], rgb: [255, 255, 255, 1], z: [0, 0, 4200, 0, 1] } }, 'src/a.js': '', 'dist/a.js': 'const p={ch1:[13500,0,800,-.7071,.7071]}' })
  try {
    assert.equal(canonNums('[-.7071, 0.70710]'), '[-0.7071,0.7071]')
    assert.deepEqual(markersOf(s.opts).markers.map((m) => m.s), ['[13500,0,800,-0.7071,0.7071]'])
    assert.equal(checkDist(s.opts).bad.length, 1)
  } finally { s.done() }
})

test(`标记在全部候选里等距取（最多 ${CAP} 个）：只打进夹具后半段也抓得到`, () => {
  const n = CAP * 4, items = Array.from({ length: n }, (_, i) => `夹具第 ${i} 条独有记录 zz`)
  const tail = items.slice(-Math.ceil(n / 8)).map((x) => JSON.stringify(x)).join(',')
  const s = sandbox({ 'fx/big.json': { items }, 'src/a.js': '', 'dist/a.js': `const t=[${tail}]` })
  try {
    const r = checkDist(s.opts)
    assert.equal(r.markers.length, CAP)
    assert.equal(r.bad.length, 1, '后 1/8 的记录进了产物，要报出来')
  } finally { s.done() }
})

test('第三方依赖里也有的字符串：产物里出现不算泄漏；依赖里没有就算', () => {
  const files = { 'fx/f.json': { a: 'ShaderChunk_common_part', b: '另一个独有的夹具字符串' }, 'src/a.js': '', 'dist/vendor.js': 'var x="ShaderChunk_common_part"' }
  const s = sandbox({ ...files, 'nm/lib/index.js': 'export const c = "ShaderChunk_common_part"' })
  try { assert.deepEqual(checkDist(s.opts).bad, []) } finally { s.done() }
  const s2 = sandbox(files)
  try { assert.equal(checkDist(s2.opts).bad.length, 1) } finally { s2.done() }
})

test('产品源码里有的字符串不当标记（设备类型名、单位这类）', () => {
  const s = sandbox({ 'fx/f.json': { t: 'oilFreeCompressor', u: '夹具独有说明文字' }, 'src/a.js': 'const T = "oilFreeCompressor"', 'dist/a.js': 'const T="oilFreeCompressor"' })
  try {
    const r = checkDist(s.opts)
    assert.deepEqual(r.markers.map((m) => m.s), ['夹具独有说明文字'])
    assert.deepEqual(r.bad, [])
  } finally { s.done() }
})

test('检查等于没开要报：产物目录不存在 / 没有 js、夹具目录不存在、夹具不是合法 JSON', () => {
  const s = sandbox({ 'fx/bad.json': '{ "a": ', 'fx/ok.json': { name: '某夹具独有的名字 abc' }, 'src/a.js': '' })
  try {
    const r = checkDist({ ...s.opts, fixtureDirs: [...s.opts.fixtureDirs, join(s.opts.root, 'nope')] })
    assert.ok(r.errors.some((e) => e.startsWith('产物目录不存在')), r.errors.join('；'))
    assert.ok(r.errors.some((e) => e.startsWith('夹具目录不存在')))
    assert.ok(r.errors.some((e) => e.includes('fx/bad.json 不是合法 JSON')))
  } finally { s.done() }
})

test('不当标记：会被转义的字符串（引号、换行）、短的普通英文词、CSV 里带引号被拆开的单元格；1e3 写法的数字照样认', () => {
  const s = sandbox({
    'fx/f.json': { q: '带"引号"的夹具字符串', nl: '带换行\n的夹具字符串', w: 'ethernet', ok: '夹具独有的说明 zz', p: [1000, 13500, 0, 1] },
    'fx/c.csv': '"甲, 乙 两个单元格",夹具独有单元格 cc\n',
    'src/a.js': '', 'dist/a.js': 'const p=[1e3,13500,0,1]',
  })
  try {
    const r = checkDist(s.opts)
    assert.deepEqual(r.markers.map((m) => m.s).sort(), ['[1000,13500,0,1]', '夹具独有单元格 cc', '夹具独有的说明 zz'].sort())
    assert.equal(r.bad.length, 1)
  } finally { s.done() }
})

// #145 Codex 第 1 轮：Caddy 镜像在容器里 npm run build（deploy/caddy/Dockerfile），check-dist 要的每个夹具目录都得拷进构建阶段，
// 否则「夹具目录不存在」让镜像构建失败；最终镜像不能带夹具。本机没有 docker，这里按 COPY 行推一遍容器里的路径。
// （Dockerfile.prebuilt 是开发机在仓库里 npm run build，两个目录都在，不用拷）
test('deploy/caddy/Dockerfile：构建阶段拷了 check-dist 要的全部夹具目录，最终镜像不带；.dockerignore 没排除它们', () => {
  const REPO = join(WEB, '..')
  const lines = readFileSync(join(REPO, 'deploy/caddy/Dockerfile'), 'utf8').split('\n').map((l) => l.trim()).filter((l) => l && !l.startsWith('#'))
  const stages = []
  for (const l of lines) { if (/^FROM\s/i.test(l)) stages.push([]); stages.at(-1)?.push(l) }
  const build = stages.find((st) => st.some((l) => /^RUN\s.*npm run build/.test(l)))
  assert.ok(build, '没找到 npm run build 的构建阶段')
  let wd = '/', copies = []
  for (const l of build) {
    if (/^RUN\s.*npm run build/.test(l)) break
    const w = l.match(/^WORKDIR\s+(\S+)/); if (w) wd = posix.resolve(wd, w[1])
    const c = l.match(/^COPY\s+(?!--from)(.+)$/)
    if (c) { const parts = c[1].trim().split(/\s+/), dest = posix.resolve(wd, parts.pop()); for (const src of parts) copies.push({ src: posix.normalize(src).replace(/\/$/, ''), dest }) }
  }
  for (const { dir: d } of FIXTURE_DIRS) {
    const inRepo = posix.normalize(posix.join('web', d)), inBox = posix.resolve(wd, d)
    const ok = copies.some(({ src, dest }) => (inRepo === src || inRepo.startsWith(src + '/')) && posix.join(dest, posix.relative(src, inRepo)) === inBox)
    assert.ok(ok, `${inRepo} 没拷到容器的 ${inBox}`)
  }
  const final = stages.at(-1)
  assert.ok(!final.some((l) => /^COPY\s/.test(l) && /tests/.test(l)), '最终镜像不能拷夹具')
  const ignore = readFileSync(join(REPO, '.dockerignore'), 'utf8').split('\n').map((l) => l.trim()).filter((l) => l && !l.startsWith('#'))
  for (const { dir: d } of FIXTURE_DIRS) {
    const inRepo = posix.normalize(posix.join('web', d))
    assert.ok(!ignore.some((p) => !p.includes('*') && (inRepo === p.replace(/\/$/, '') || inRepo.startsWith(p.replace(/\/$/, '') + '/'))), `.dockerignore 排除了 ${inRepo}`)
  }
})

test('可选夹具目录（仓库根 tests/fixtures）不在：不算错，只记一行提示；必需目录照样要有', () => {
  const s = sandbox({ 'fx/ok.json': { name: '某夹具独有的名字 abc' }, 'src/a.js': '', 'dist/a.js': '' })
  try {
    const r = checkDist({ ...s.opts, optionalFixtureDirs: [join(s.opts.root, 'no-root-fixtures')] })
    assert.deepEqual(r.errors, [])
    assert.equal(r.notes.length, 1)
  } finally { s.done() }
})

// 只拷出 web/（上级没有 tests/，比如别的容器布局）跑 CLI：照样检查、退出码 0；夹具取不到标记也只是警告，不挡构建（仓库里由上面那条测试硬失败）
test('只有 web/ 的布局跑 check-dist：退出码 0；取不到标记的夹具只警告；产物里有夹具照样失败', () => {
  const root = mkdtempSync(join(tmpdir(), 'chkdist-web-')), w = join(root, 'web')
  try {
    for (const d of ['scripts', 'tests/fixtures', 'src', 'dist']) mkdirSync(join(w, d), { recursive: true })
    copyFileSync(join(WEB, 'scripts/check-dist.mjs'), join(w, 'scripts/check-dist.mjs'))
    writeFileSync(join(w, 'package-lock.json'), JSON.stringify({ packages: {} }))
    writeFileSync(join(w, 'tests/fixtures/a.json'), JSON.stringify({ name: '某夹具独有的名字 abc' }))
    writeFileSync(join(w, 'tests/fixtures/empty.json'), JSON.stringify({ a: 'x' }))
    writeFileSync(join(w, 'src/a.js', ), '')
    writeFileSync(join(w, 'dist/a.js'), 'const x = 1')
    const run = () => spawnSync(process.execPath, [join(w, 'scripts/check-dist.mjs')], { encoding: 'utf8' })
    let r = run()
    assert.equal(r.status, 0, r.stderr)
    assert.match(r.stderr, /可选夹具目录不在/)
    assert.match(r.stderr, /tests\/fixtures\/empty\.json/)
    writeFileSync(join(w, 'dist/a.js'), 'const x = "某夹具独有的名字 abc"')
    r = run()
    assert.equal(r.status, 1, r.stderr)
  } finally { rmSync(root, { recursive: true, force: true }) }
})
