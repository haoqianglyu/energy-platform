// 一串真操作：接管 → 给 p5 拖拐点 → 隐藏车间 → 隐藏期间删 p1、改 p4 介质 → 存盘（过一遍 JSON）→ 重新打开（没有 stash）→ 恢复车间。
// 两份改动层都在 tests/fixtures/twin_editor_cases.json 里，后端用 twin_store 算同一份（tests/test_twin_editor_cases.py）
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { emptyOverlay, applyOverlay, openOverlay, hideNode, restoreNode, takeover, deletePipe, setPipeMedium, setRoute } from '../src/admin/twin-editor/model.js'
import { freeze2D } from '../src/twin/state.js'
import { routes2D } from '../src/twin/ports.js'
import { addBend } from '../src/admin/twin-editor/bends.js'
const FX = JSON.parse(readFileSync(resolve(import.meta.dirname, '../../tests/fixtures/twin_editor_cases.json'), 'utf8'))
export function flow() {
  const auto = structuredClone(FX.stations['st-demo-01']), own = FX.ports['st-demo-01'], at = (o) => applyOverlay(auto, o, undefined, own)
  auto.topology.pipes = auto.topology.pipes.map((p) => ({ ...p, from: p.a.join(':'), to: p.b.join(':'), medium: 'air', kind: 'pipe' }))
  let o = takeover(emptyOverlay(), at(emptyOverlay()), auto)
  const L = at(o), nodes = freeze2D(L), line = routes2D({ ...L, view2d: { nodes } }).find((r) => r.p.id === 'p5').pts
  o = setRoute(o, 'p5', addBend(line, [(line[0][0] + line[1][0]) / 2, line[0][1]]), { auto, layout: L, freeze: freeze2D })
  o = hideNode(o, 'ws').overlay
  o = deletePipe(o, at(o), 'p1'); o = setPipeMedium(o, at(o), 'p4', 'water')
  const saved = JSON.parse(JSON.stringify(o)), re = openOverlay({ mode: 'overlay', draft_rev: 1, content: saved }, null)
  return { saved, restored: restoreNode(re.overlay, 'ws', undefined, auto, own) }
}
