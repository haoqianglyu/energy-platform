// 看板现有的图走线不变（F2 改了 routePts：上下错开的两台先试一个弯的 L）：
// web/tests/fixtures/twin-*.json、前后端共用样例里所有的布局，加看板模拟数据的空压站图，按 routes2D 画出的每根管道折线
// 和 fixtures/twin-routes-golden.json 一个点都不差。那份文件是改走线之前的代码生成的：
// TWIN_GOLDEN=1 npx vitest run tests/twin-routes-golden.vitest.js 重新生成（只在有意改看板走线时）
import { test, expect } from 'vitest'
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { goldenLayouts } from './twin-routes-golden.layouts.mjs'
import { routes2D } from '../src/twin/ports.js'
import { mockTwinLayout } from '../src/api/mock.js'
import { withTopology } from '../src/api/mockTwin.js'

const FILE = resolve(__dirname, 'fixtures/twin-routes-golden.json')
const r2 = (v) => Math.round(v * 100) / 100
const now = () => Object.fromEntries(goldenLayouts([['mockTwinLayout', mockTwinLayout()], ['mockTwinLayout+topology', withTopology(mockTwinLayout())]])
  .map(([name, lay]) => [name, routes2D(lay).map((r) => [r.p.id, r.pts.map(([x, y]) => [r2(x), r2(y)])])]))

test('现有的图（自动排布固化、手摆过的、前后端共用样例、看板模拟数据）每根管道的折线和改走线前一样', () => {
  const cur = now()
  if (process.env.TWIN_GOLDEN) writeFileSync(FILE, JSON.stringify({ _note: '现有的图按 routes2D 画出的管道折线（改走线前的代码生成，见 twin-routes-golden.vitest.js）', ...cur }) + '\n')
  const { _note, ...gold } = JSON.parse(readFileSync(FILE, 'utf8'))
  expect(Object.keys(cur).length).toBeGreaterThan(20)
  expect(Object.values(gold).flat().length).toBeGreaterThan(100)
  expect(cur).toEqual(gold)
})
