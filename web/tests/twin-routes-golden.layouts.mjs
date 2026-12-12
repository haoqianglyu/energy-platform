// 现有的图：web/tests/fixtures/twin-*.json 和前后端共用样例（tests/fixtures/twin_editor_cases.json）里所有的编译后布局（带 devices 的对象），
// 加看板模拟数据的空压站图。没有坐标的（自动排布图）先固化成坐标式图（freeze2D），和看板画出来的一样；存了折线的图另加一份去掉折线的
import { readFileSync, readdirSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { freeze2D } from '../src/twin/state.js'

const here = dirname(fileURLToPath(import.meta.url))
const scan = (o, at, out) => {
  if (!o || typeof o !== 'object') return out
  if (Array.isArray(o.devices) && o.devices.length && (o.view2d || o.links || o.topology)) out.push([at, o])
  else for (const [k, v] of Object.entries(o)) scan(v, `${at}.${v?.name ?? k}`, out)   // 样例按名字（插了新样例序号会变）
  return out
}
/** [[名字, 布局], …]；每张都有 view2d.nodes（坐标式图，管道走 routePts） */
export function goldenLayouts(extra = []) {
  const found = []
  for (const f of readdirSync(resolve(here, 'fixtures')).filter((f) => /^twin-.*\.json$/.test(f) && f !== 'twin-routes-golden.json').sort()) scan(JSON.parse(readFileSync(resolve(here, 'fixtures', f), 'utf8')), f, found)
  scan(JSON.parse(readFileSync(resolve(here, '../../tests/fixtures/twin_editor_cases.json'), 'utf8')), 'twin_editor_cases', found)
  const out = [...found, ...extra].map(([name, l]) => {
    const lay = structuredClone(l)
    if (!lay.view2d?.nodes || !Object.keys(lay.view2d.nodes).length) lay.view2d = { ...(lay.view2d || {}), nodes: freeze2D(lay) }
    return [name, lay]
  })
  // 存了折线的图（冷站这类）再各出一份把折线全去掉的：这时每根管都按接口自动走线（站点文件少画几根折线、或者隐藏设备接通后新管道没有折线，就是这样）
  const bare = out.filter(([, l]) => l.view2d?.pipes && Object.keys(l.view2d.pipes).length).map(([name, l]) => {
    const lay = structuredClone(l)
    delete lay.view2d.pipes
    return [`${name} · 去掉折线`, lay]
  })
  return [...out, ...bare]
}
