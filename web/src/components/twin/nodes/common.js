// 2D 图元共用（components/twin/nodes/*.vue）：自动排布图（TwinProcess2D）和坐标式图（TwinSchematic2D）画同一套图元。
// 每个图元组件的入参都是 nodeProps：
//   x：节点视图 { dev（布局里的设备）, d（live 里这台的实时数据）, v（view(d)）, pv（primaryValue）, alarm, card, n: { x, y, w, h, mini } }
//   o：'h' 横向（桌面；坐标式图固定横向）| 'v' 纵向（手机自动排布）
//   x 另有：kind（坐标式图的 pump / fm）、rot（朝向 90 / 180 / 270，坐标式图；90、270 时 o = 'v'。泵是出口方向）、lb（流量计标签位置）、up（泵的字写在上面）、n.flush（卡片 = 占位框，坐标式图）
import { tw } from '../../../twin/state.js'
import { kindShort, simStation } from '../../../twin/sim.js'

export const nodeProps = { x: { type: Object, required: true }, o: { type: String, default: 'h' } }
// 模拟站：设备状态「实测」显示为「模拟」，与「模拟信号」徽标一致
export const stLabel = (l) => (l === '实测' && simStation.value ? '模拟' : l)
export const short = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + '…' : s)
export const K = (kind) => kindShort(kind, simStation.value)
// 按像素宽度截断 / 换行（tw() 估算文字宽度）
export const fitText = (s, px, fs = 12) => { if (!s) return s; if (tw(s, fs) <= px) return s; let t = s; while (t.length > 1 && tw(t + '…', fs) > px) t = t.slice(0, -1); return t + '…' }   // fs：按多大字号量（默认 12）
export const fitState = (s, px) => fitText(tw(s, 11) > px ? s.replace(/^.+ (?=断线$)/, '') : s, px, 11)   // 状态行（11 号字）：「用气流量 断线」放不下先去掉测点名，留下「断线」，再放不下才截断
export const wrapName = (s, px) => { if (!s || tw(s) <= px) return [s]; let a = s; while (a.length > 1 && tw(a) > px) a = a.slice(0, -1); let b = s.slice(a.length); { const j = Math.max(a.lastIndexOf('，'), a.lastIndexOf('、'), a.lastIndexOf(' ')); if (j >= a.length / 2 && j < a.length - 1) { a = s.slice(0, j + 1); b = s.slice(j + 1) } }   // 优先在「，、 空格」后断行
  { let k = a.length; while (k > 1 && /[\w.%]/.test(s[k - 1]) && /[\w.%]/.test(s[k])) k--; if (k > 1 && k < a.length) { a = s.slice(0, k); b = s.slice(k) } }   // 不把数字 / 英文词拆开
  while (a.length > 1 && /^[，。、；：）》」』,.;:)\]·]/.test(b)) { b = a.slice(-1) + b; a = a.slice(0, -1) } return [a, fitText(b, px)] }   // 不把标点留在第二行行首
