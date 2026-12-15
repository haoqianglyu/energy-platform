// 看板现有的图走线不变：web/tests/fixtures/twin-*.json、前后端共用样例里所有的布局，加看板模拟数据的空压站图，
// 挂上看板的 2D 组件（TwinSchematic2D）画出来的每根管道路径（path.tsc-pipe 的 d），和 fixtures/twin-routes-golden.json 逐字一样。
// 那份文件是 main 上改走线之前的组件画出来的（c65df45b）：TWIN_GOLDEN=1 npx vitest run tests/twin-routes-golden.vitest.js 重新生成——
// 只在有意改看板走线、并且逐张看过变化时才重新生成
// F6（旋转）有意改了一条：「twin-chiller-01 · 去掉折线」，泵带朝向又没有折线时，从管嘴出线（以前接在泵的侧面）。真的冷站每根都有折线，不变
import { test, expect, afterEach } from 'vitest'
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount } from '@vue/test-utils'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import { goldenLayouts } from './twin-routes-golden.layouts.mjs'
import { mockTwinLayout } from '../src/api/mock.js'

const FILE = resolve(__dirname, 'fixtures/twin-routes-golden.json')
let w
afterEach(() => w?.unmount())
const draw = (lay) => { w?.unmount(); w = mount(TwinSchematic2D, { props: { layout: lay, live: null } }); return w.findAll('path.tsc-pipe').map((p) => p.attributes('d')) }

test('现有的图（自动排布固化、手摆过的、前后端共用样例、看板模拟数据）看板画出的每根管道路径和改走线前一样', () => {
  const cur = Object.fromEntries(goldenLayouts([['mockTwinLayout', mockTwinLayout()]]).map(([name, lay]) => [name, draw(lay)]))
  if (process.env.TWIN_GOLDEN) writeFileSync(FILE, JSON.stringify({ _note: 'main 上改走线之前的看板 2D 组件画出的管道路径（见 twin-routes-golden.vitest.js）', ...cur }, null, 1) + '\n')
  const { _note, ...gold } = JSON.parse(readFileSync(FILE, 'utf8'))
  expect(Object.keys(gold).length).toBeGreaterThanOrEqual(23)
  expect(Object.values(gold).flat().length).toBeGreaterThanOrEqual(101)
  // 金样里的每张图都还在、逐字一样（以后夹具里新加的图不在金样里，不比）
  expect(Object.fromEntries(Object.keys(gold).map((k) => [k, cur[k]]))).toEqual(gold)
})
