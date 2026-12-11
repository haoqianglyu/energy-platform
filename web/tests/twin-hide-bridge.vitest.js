// 问题 B = A（编辑器设计 §9）：冷站坐标式 2D 只画有走线的管道。隐藏挂在母管上的冷冻泵 chwp1 以后，后端把 p1、p3
// 接成 p1+p3（一端是母管 rh），并把两段走线接起来；这里确认看板的 TwinSchematic2D 真的画出这根管。
// 合并结果取自 fixtures/twin-hide-bridge-chiller.json（后端测试核对它和 twin_store.apply 的输出一致）。
import { test, expect, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount, flushPromises } from '@vue/test-utils'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'

const read = (p) => JSON.parse(readFileSync(resolve(process.cwd(), p), 'utf8'))   // vitest 在 web/ 下跑

let w
afterEach(() => { w?.unmount(); w = null })

test('冷站隐藏 chwp1：母管 rh 到冷机的新管道 p1+p3 画出来，旧的两根和 chwp1 都不在', async () => {
  const { layout: base } = read('tests/fixtures/twin-chiller-01.json')
  const fx = read('tests/fixtures/twin-hide-bridge-chiller.json')
  expect(base.view2d.bars).toHaveProperty(fx.pipe.a[0])                    // 一端是母管：#148 的自动走线也不管这种
  const layout = {
    ...base,
    devices: base.devices.filter((d) => d.id !== fx.hide),
    topology: { ...base.topology, pipes: [...base.topology.pipes.filter((p) => !fx.replaces.includes(p.id)), fx.pipe] },
    view2d: { ...base.view2d, nodes: Object.fromEntries(Object.entries(base.view2d.nodes).filter(([k]) => k !== fx.hide)),
      pipes: { ...Object.fromEntries(Object.entries(base.view2d.pipes).filter(([k]) => !fx.replaces.includes(k))), [fx.pipe.id]: fx.route } },
  }
  const count = (lay) => { w?.unmount(); w = mount(TwinSchematic2D, { props: { layout: lay, live: null } }); return w.findAll('path.tsc-pipe').length }
  const before = count(base)
  const after = count(layout)
  await flushPromises()
  expect(after).toBe(before - 1)                                            // 两根换一根
  const ds = w.findAll('path.tsc-pipe').map((p) => p.attributes('d'))
  expect(ds).toContain('M520,570L520,422')                                    // 拼起来的走线：母管 rh 竖直到冷机进水口
})
