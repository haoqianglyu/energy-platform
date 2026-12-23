// 手机清单（规划 T4、图 02）：空压站的图在手机上换成「一行一台、左边一根管」。这里把布局 + 实时数据排成一行行，组件 TwinList.vue 只管画。
// 顺序按工艺走：空压机 → 后处理（湿罐、过滤、干燥、干罐）→ 供气（总管、车间），并联的框在一起，没接数据的连续几项并成一行；不在气路上的放最后、不画管。
import { depths, only3d, mergeJoints, linkStates, mapView, primaryValue, isCard, autoLook } from './state.js'

/** 用不用清单：空压站（没有冷站设备），手工摆过的也用。冷站照旧用原图 */
export const canList = (layout) => !!layout?.devices?.length && autoLook(layout) && layout.devices.some((d) => d.type === 'compressor')

/** 没接数据：没有测点，也没有实测读数（只绑了功率的泵有；没绑压力的总管带的「供气量」是估算，不算） */
export const bare = (x) => x.v.st === 'nopoint' && !(x.pv?.kind === 'measured' && x.pv.value != null)
const RANK = { off: 1, unknown: 2, on: 3 }
/** 几根管汇在一起：有一根有气就有气；都没气但有看不出来的就是「不知道」 */
const mix = (xs) => xs.filter(Boolean).reduce((a, b) => (!a || RANK[b] > RANK[a] ? b : a), null)
const GROUP = { dryer: '干燥', filter: '过滤', tank: '储气罐', compressor: '空压机', header: '总管' }, CN = ['', '一', '两', '三', '四', '五', '六', '七', '八']

/**
 * 返回 { rows, extra }。rows 从上到下一条条：
 *   { kind: 'title', zone: 'src' | 'post' | 'out', up, down }
 *   { kind: 'dev', x, up, down, stub }            x = 节点视图 { dev, d, v, pv, alarm }（同 2D 图元）
 *   { kind: 'idle', devs: [设备…], up, down, stub }  连续几台没接数据的
 *   { kind: 'group', label, bypass: '关' | null, xs: [x…], up, down, stub }  并联的
 * up / down = 这一行上半截、下半截主管的样子，stub = 接到这一行的短管：'on' 有气 / 'off' 没气 / 'unknown' 不知道 / null 没有管
 */
export function twinList(input, live) {
  const layout = mergeJoints(only3d(input)), D = live?.devices || {}, dm = depths(layout), st = linkStates(layout, live)
  const view = (dev) => { const d = D[dev.id]; return { dev, d, v: mapView(dev, d), pv: primaryValue(dev, d), alarm: d?.alarm } }
  const zone = (d) => (d.type === 'compressor' ? 'src' : ['header', 'workshop', 'vent'].includes(d.type) ? 'out' : 'post')
  const cols = []; for (const d of layout.devices) if (dm.has(d.id)) (cols[dm.get(d.id)] ||= []).push(d)
  const into = (id) => mix(layout.links.filter((l) => l[1] === id).map((l) => st.get(l.join('>')))), outOf = (id) => mix(layout.links.filter((l) => l[0] === id).map((l) => st.get(l.join('>'))))
  const bypass = (layout.topology?.pipes || []).filter((p) => p.bypass), inBypass = (ds) => bypass.some((p) => ds.every((d) => dm.get(d.id) > dm.get(p.a[0]) && dm.get(d.id) < dm.get(p.b[0])))
  const idle = (x) => !x.alarm && bare(x)   // 没绑运行点、但有读数的（只绑了功率的泵）照常列一行
  // 同一深度的不一定是并联：上游一样或下游一样的才框在一起；空压机一台台列，不框
  const near = (id, k) => [...new Set(layout.links.filter((l) => l[1 - k] === id).map((l) => l[k]))].sort().join(), same = (ds) => !ds.some((d) => d.type === 'compressor') && [0, 1].some((k) => near(ds[0].id, k) && ds.every((d) => near(d.id, k) === near(ds[0].id, k)))

  // ---- 先排出一条条（不带管）；branch：主管从上面一路汇进来（空压机）或往下一路分出去（车间） ----
  const items = []
  cols.filter(Boolean).forEach((ds) => {
    const xs = ds.map(view)
    if (ds.length > 1 && same(ds) && !ds.every((d) => ['compressor', 'workshop', 'vent'].includes(d.type))) {
      const t = ds.every((d) => d.type === ds[0].type) ? GROUP[ds[0].type] : '', n = `${CN[ds.length] || ds.length}台并联`
      items.push({ kind: 'group', zone: zone(ds[0]), label: t ? `${t} · ${n}` : n, bypass: inBypass(ds) ? '关' : null, xs, flow: mix(ds.map((d) => into(d.id))), next: mix(ds.map((d) => outOf(d.id))) })
      return
    }
    for (const x of xs) {
      const id = x.dev.id, z = zone(x.dev), last = items.at(-1), end = ['workshop', 'vent'].includes(x.dev.type)
      if (x.dev.type === 'compressor') items.push({ kind: 'dev', zone: z, x, stub: outOf(id), src: true })
      else if (idle(x) && !end && x.dev.type !== 'header' && last?.kind === 'idle' && last.zone === z) { last.devs.push(x.dev); last.next = outOf(id) }
      else items.push({ kind: idle(x) && !end && x.dev.type !== 'header' ? 'idle' : 'dev', zone: z, ...(idle(x) && !end && x.dev.type !== 'header' ? { devs: [x.dev] } : { x }), flow: into(id), next: outOf(id), end })
    }
  })
  // ---- 主管：一路往下算每一行上、下半截 ----
  const rows = []; let run = null   // run：到这里为止主管的样子
  items.forEach((it, i) => {
    const first = i === 0, tail = items.slice(i + 1), z0 = items[i - 1]?.zone
    if (it.zone !== z0) rows.push({ kind: 'title', zone: it.zone, up: first ? null : run, down: first ? null : run })
    const { src, end, flow, next, zone: _z, ...r } = it
    if (src) { const down = mix([run, it.stub]); rows.push({ ...r, up: run, down: tail.length ? down : null }); run = down; return }
    if (end) {   // 车间：主管往下还有别的出口才继续；每一路自己的短管各画各的
      const more = tail.filter((x) => x.end).map((x) => x.flow)
      rows.push({ ...r, up: mix([flow, ...more]), down: more.length ? mix(more) : null, stub: flow }); run = more.length ? mix(more) : null; return
    }
    const up = run ?? flow, down = tail.length ? next ?? run ?? flow : null
    rows.push({ ...r, up, down, stub: flow ?? up }); run = down
  })
  const extra = layout.devices.filter((d) => !dm.has(d.id)).map((d) => ({ ...view(d), card: isCard(d) }))
  return { rows, extra }
}
