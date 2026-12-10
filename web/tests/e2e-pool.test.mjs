// 手机端检查的并发工具（tests/e2e/pool.mjs）
import test from 'node:test'
import assert from 'node:assert/strict'
import { pool, concurrency } from './e2e/pool.mjs'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

test('concurrency：正整数照用，其余用默认值', () => {
  assert.equal(concurrency('6'), 6)
  assert.equal(concurrency('1'), 1)
  assert.equal(concurrency(undefined), 4)
  assert.equal(concurrency(''), 4)
  assert.equal(concurrency('0'), 4)
  assert.equal(concurrency('-2'), 4)
  assert.equal(concurrency('2.5'), 4)
  assert.equal(concurrency('abc'), 4)
  assert.equal(concurrency(undefined, 2), 2)
})

test('pool：同时在跑的不超过 n 个，并且确实并发到 n 个', async () => {
  let running = 0, peak = 0
  await pool(Array.from({ length: 10 }, (_, i) => i), 3, async () => {
    running++; peak = Math.max(peak, running)
    await sleep(5)
    running--
  })
  assert.equal(peak, 3)
  assert.equal(running, 0)
})

test('pool：结果按原顺序，不按完成顺序', async () => {
  const out = await pool([30, 1, 15, 2], 4, async (ms, i) => { await sleep(ms); return `${i}:${ms}` })
  assert.deepEqual(out, ['0:30', '1:1', '2:15', '3:2'])
})

test('pool：每个任务都正好跑一次；n 比任务多、n = 1、空清单都行', async () => {
  for (const n of [1, 2, 50]) {
    const seen = []
    await pool(['a', 'b', 'c', 'd', 'e'], n, async (x) => { await sleep(1); seen.push(x) })
    assert.deepEqual([...seen].sort(), ['a', 'b', 'c', 'd', 'e'])
  }
  assert.deepEqual(await pool([], 4, async () => 1), [])
})

test('pool：n = 1 时严格按顺序一个接一个', async () => {
  const log = []
  await pool([3, 1, 2], 1, async (x) => { log.push('start ' + x); await sleep(x); log.push('end ' + x) })
  assert.deepEqual(log, ['start 3', 'end 3', 'start 1', 'end 1', 'start 2', 'end 2'])
})

test('pool：任务抛错时不再领新任务，等在跑的结束后抛出第一个错误', async () => {
  const started = [], finished = []
  await assert.rejects(pool([0, 1, 2, 3, 4, 5], 2, async (x) => {
    started.push(x)
    if (x === 1) throw new Error('坏了 1')
    await sleep(10)
    finished.push(x)
  }), /坏了 1/)
  assert.deepEqual(started, [0, 1])   // 1 抛错后谁都不再领新任务
  assert.deepEqual(finished, [0])     // 但已经在跑的 0 要等它跑完
})
