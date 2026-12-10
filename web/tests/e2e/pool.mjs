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
