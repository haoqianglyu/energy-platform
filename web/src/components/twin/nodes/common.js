// 2D 图元共用（components/twin/nodes/*.vue）：自动排布图（TwinProcess2D）和坐标式图（TwinSchematic2D）画同一套图元。
// 每个图元组件的入参都是 nodeProps：
//   x：节点视图 { dev（布局里的设备）, d（live 里这台的实时数据）, v（view(d)）, pv（primaryValue）, alarm, card, n: { x, y, w, h, mini } }
//   o：'h' 横向（桌面；坐标式图固定横向）| 'v' 纵向（手机自动排布）
//   gw：画布宽度，居中文字贴画布边时往里挪（只有联控柜用；0 = 不挪，坐标式图）
import { tw } from '../../../twin/state.js'
import { kindShort, simStation } from '../../../twin/sim.js'

export const nodeProps = { x: { type: Object, required: true }, o: { type: String, default: 'h' }, gw: { type: Number, default: 0 } }
// 模拟站：设备状态「实测」显示为「模拟」，与「模拟信号」徽标一致
export const stLabel = (l) => (l === '实测' && simStation.value ? '模拟' : l)
export const short = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + '…' : s)
export const K = (kind) => kindShort(kind, simStation.value)
// 按像素宽度截断 / 换行（tw() 估算文字宽度）
export const fitText = (s, px) => { if (!s) return s; if (tw(s) <= px) return s; let t = s; while (t.length > 1 && tw(t + '…') > px) t = t.slice(0, -1); return t + '…' }
export const wrapName = (s, px) => { if (!s || tw(s) <= px) return [s]; let a = s; while (a.length > 1 && tw(a) > px) a = a.slice(0, -1); const b = s.slice(a.length); return [a, fitText(b, px)] }
