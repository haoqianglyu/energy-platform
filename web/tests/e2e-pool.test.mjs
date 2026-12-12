// 手机端检查的并发工具（tests/e2e/pool.mjs）
import test from 'node:test'
import assert from 'node:assert/strict'
import { pool, concurrency, inListOrder, runSplit, readyTimeout } from './e2e/pool.mjs'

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

test('inListOrder：失败行按清单顺序排，同一页的几行和对不上的行保持原先后', () => {
  const tags = ['390 看板 登录', '390 看板 总览', '390 自检（看板 总览·塞宽块）', '430 看板 登录', '430 看板 总览']
  const lines = [
    '430 看板 总览：横向溢出 文档 500/430',
    '清单里没有名字带「x」的页面',
    '390 看板 总览：JS 报错：a',
    '390 自检（看板 总览·塞宽块）：造了溢出却没量出来，检查失效',
    '390 看板 总览：横向溢出 main 400/390',
    '430 看板 登录：打开的是 /login，停在了 /',
    '没有冒号的行',
  ]
  assert.deepEqual(inListOrder(lines, tags), [
    '390 看板 总览：JS 报错：a',
    '390 看板 总览：横向溢出 main 400/390',
    '390 自检（看板 总览·塞宽块）：造了溢出却没量出来，检查失效',
    '430 看板 登录：打开的是 /login，停在了 /',
    '430 看板 总览：横向溢出 文档 500/430',
    '清单里没有名字带「x」的页面',
    '没有冒号的行',
  ])
  assert.deepEqual(inListOrder([], tags), [])
})

test('inListOrder：tag 只认整段匹配（「390 看板 登录」不会被当成「390 看板」）', () => {
  assert.deepEqual(inListOrder(['390 看板 登录：x', '390 看板：y'], ['390 看板', '390 看板 登录']), ['390 看板：y', '390 看板 登录：x'])
})

test('runSplit：要 WebGL 的页一次只跑一个，和普通页同时跑；普通页照样并发到 n；每个都正好跑一次', async () => {
  let gl = 0, glMax = 0, other = 0, otherMax = 0, both = false
  const ran = []
  const mk = (isGl, i) => ({ gl: isGl, run: async () => {
    if (isGl) { gl++; glMax = Math.max(glMax, gl) } else { other++; otherMax = Math.max(otherMax, other) }
    if (gl && other) both = true
    await new Promise((r) => setTimeout(r, 15))
    if (isGl) gl--; else other--
    ran.push(`${isGl ? 'g' : 'o'}${i}`)
  } })
  const jobs = [...Array.from({ length: 3 }, (_, i) => mk(true, i)), ...Array.from({ length: 8 }, (_, i) => mk(false, i))]
  await runSplit(jobs, 4)
  assert.equal(glMax, 1)
  assert.equal(otherMax, 4)
  assert.ok(both, 'GL 队列和普通队列应同时在跑')
  assert.deepEqual(ran.filter((x) => x[0] === 'g'), ['g0', 'g1', 'g2'])   // GL 页按清单顺序一个接一个
  assert.equal(ran.length, 11)
})

test('readyTimeout：要 WebGL 的页等 45 秒，其余 15 秒', () => {
  assert.equal(readyTimeout({ gl: true }), 45000)
  assert.equal(readyTimeout({}), 15000)
  assert.equal(readyTimeout(undefined), 15000)
})

test('runSplit：一队抛错时等另一队跑完再抛（不打断另一队在跑的检查）', async () => {
  let glDone = false
  const jobs = [{ gl: false, run: async () => { throw new Error('普通页出错') } },
    { gl: true, run: async () => { await new Promise((r) => setTimeout(r, 30)); glDone = true } }]
  await assert.rejects(runSplit(jobs, 4), /普通页出错/)
  assert.ok(glDone, '抛错前 GL 队应已跑完')
})

test('runSplit：n = 1 时两队也不重叠（MOBILE_CONCURRENCY=1 一页一页来）', async () => {
  let live = 0, max = 0
  const mk = (gl) => ({ gl, run: async () => { live++; max = Math.max(max, live); await new Promise((r) => setTimeout(r, 10)); live-- } })
  await runSplit([mk(true), mk(false), mk(true), mk(false)], 1)
  assert.equal(max, 1)
})

test('runSplit：两队都抛错时抛普通队的', async () => {
  const jobs = [{ gl: true, run: async () => { throw new Error('GL 页出错') } }, { gl: false, run: async () => { await new Promise((r) => setTimeout(r, 10)); throw new Error('普通页出错') } }]
  await assert.rejects(runSplit(jobs, 4), /普通页出错/)
})
