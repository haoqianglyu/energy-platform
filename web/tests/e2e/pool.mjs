// 手机端检查（mobile-overflow.e2e.mjs）用的并发小工具：同时最多跑 n 个任务，跑完一个再接下一个。
// 不依赖浏览器，单测在 tests/e2e-pool.test.mjs。

// MOBILE_CONCURRENCY 之类的环境变量 → 并发数：没给 / 不是正整数就用默认值
export function concurrency(raw, fallback = 4) {
  const n = Number(raw)
  return raw != null && raw !== '' && Number.isInteger(n) && n >= 1 ? n : fallback
}

// 按 items 的顺序领任务，同时最多 n 个在跑；返回的结果按 items 原来的顺序排（不是完成顺序）。
// 某个任务抛错：不再领新任务，等已经在跑的结束后把第一个错误抛出去（调用方自己在任务里 catch 的错误不算）
export async function pool(items, n, fn) {
  const list = [...items], out = new Array(list.length)
  let next = 0, err = null
  const worker = async () => {
    while (!err && next < list.length) {
      const i = next++
      try { out[i] = await fn(list[i], i) } catch (e) { err = err || { e } }
    }
  }
  await Promise.all(Array.from({ length: Math.max(1, Math.min(n, list.length)) }, worker))
  if (err) throw err.e
  return out
}

// 并发时 FAIL 行是按完成顺序打出来的；最后汇总时按清单顺序再排一遍。
// lines 是「<tag>：<原因>」形式的失败信息，tags 是清单顺序的 tag 列表（视口 → 页 → 自检）。
// 按 tag 在 tags 里的位置排，同一个 tag 的几行保持原来的先后；对不上任何 tag 的行放最后，也保持原来的先后
export function inListOrder(lines, tags) {
  const pos = new Map(tags.map((t, i) => [t, i]))
  const at = (line) => { const k = line.indexOf('：'); const i = k < 0 ? undefined : pos.get(line.slice(0, k)); return i === undefined ? tags.length : i }
  return lines.map((line, i) => ({ line, i, p: at(line) })).sort((a, b) => a.p - b.p || a.i - b.i).map((x) => x.line)
}

// 要 WebGL 的页（swiftshader 软渲染，很吃 CPU）单独排一队、一次一个，和其余页（并发 n）同时跑。
// 4 核的 CI 机器上几个 3D 页一起跑，建场景会拖过等待时间（12-11 #196 的 CI 偶发超时）
export const GL_READY_MS = 45000, READY_MS = 15000
export const readyTimeout = (pg) => (pg?.gl ? GL_READY_MS : READY_MS)
// 一队抛错时等另一队也跑完再抛（调用方抛错后马上关浏览器，不能打断另一队在跑的检查）；两队都抛错时抛普通队的
export async function runSplit(jobs, n) {
  const gl = jobs.filter((j) => j.gl), other = jobs.filter((j) => !j.gl)
  if (n === 1) return [await pool(other, 1, (j) => j.run()), await pool(gl, 1, (j) => j.run())]   // MOBILE_CONCURRENCY=1：真的一页一页来（查并发问题用）
  const rs = await Promise.allSettled([pool(other, n, (j) => j.run()), pool(gl, 1, (j) => j.run())])
  const bad = rs.find((r) => r.status === 'rejected')
  if (bad) throw bad.reason
  return rs.map((r) => r.value)
}
