// 2D 图元共用（components/twin/nodes/*.vue）：自动排布图（TwinProcess2D）和坐标式图（TwinSchematic2D）画同一套图元。
// 每个图元组件的入参都是 nodeProps：
//   x：节点视图 { dev（布局里的设备）, d（live 里这台的实时数据）, v（view(d)）, pv（primaryValue）, alarm, card, n: { x, y, w, h, mini } }
//   o：'h' 横向（桌面；坐标式图固定横向）| 'v' 纵向（手机自动排布）
//   x 另有：kind（坐标式图的 pump / fm）、rot（朝向 90 / 180 / 270，坐标式图；90、270 时 o = 'v'。泵是出口方向）、lb（流量计标签位置）、up（泵的字写在上面）、n.flush（卡片 = 占位框，坐标式图）
import { tw, stText, SEV_NAME, fmtVal, durText } from '../../../twin/state.js'
import { kindShort, simStation } from '../../../twin/sim.js'

export const nodeProps = { x: { type: Object, required: true }, o: { type: String, default: 'h' } }
// 模拟站：设备状态「实测」显示为「模拟」，与「模拟信号」徽标一致
export const stLabel = (l) => (l === '实测' && simStation.value ? '模拟' : l)
/** 图上写的名字：库里没起名（名称就是编码）时写位号，都没有写编码。位号平时不上图，在侧栏里 */
export const nameOf = (dev) => (!dev.name || ([dev.id, dev.device].includes(dev.name) && dev.tag) ? dev.tag || dev.name || dev.id || '' : dev.name)
/** 图上写的单位：表压的「(G)」不写（侧栏里有），等宽字体缺的「℃」写成 °C */
export const unitOf = (v) => (v?.unit === 'MPa(G)' ? 'MPa' : v?.unit === '℃' ? '°C' : v?.unit || '')
/** 图上的读数：压力两位小数（侧栏里三位；低于下限、超上限时调用方给三位，免得显示成正好等于上下限），其余同 fmtVal */
export const mapVal = (v, dp) => fmtVal(v, dp ?? (/^MPa/.test(v?.unit || '') ? 2 : undefined))
/** 估算的数前面加「≈」 */
export const estMark = (v) => v?.kind === 'estimated' && v.value != null
/** 告警原因里去掉开头的设备名（卡上已经写着名字） */
const cause = (title, name) => { const t = String(title || ''); return name && t.startsWith(name) ? t.slice(name.length).replace(/^[\s：:，,·-]+/, '') || t : t }
/** 横卡右上最多写四个字：「离线（未接入）」→「离线」、「用气流量 断线」→「断线」、「状态未知」→「未知」；全文放第二行 */
const brief = (t) => { const a = t.replace(/（.*$/, '').trim(), b = a.split(' ').at(-1); return b === '状态未知' ? '未知' : b.length > 4 ? b.slice(0, 4) : b }
/** 断数的第二行：「12 分钟 · 上次 36.2」，放不下先去掉时长。dur / last 单给：标签块分两行写（断数 12 分钟 / 上次 36.2） */
export function lostNote(x, room) {
  const v = x.pv, sec = x.d?.since_s ?? v?.last?.age_s ?? v?.age_s, dur = sec >= 60 ? durText(sec) : '', last = v?.last?.value != null ? `上次 ${mapVal({ ...v, value: v.last.value })}` : ''
  const all = [[dur, last].filter(Boolean).join(' · '), last, dur].filter(Boolean)
  return { dur, last, full: [dur && `断了 ${dur}`, last && `${last} ${unitOf(v)}`.trim()].filter(Boolean).join('，'), text: room == null ? all[0] || '' : all.find((s) => noteW(s) <= room) || '' }
}
/** 断数的状态字：「断数 12 分钟」，不是断数（或传感器断线）给空；放不下（room）只写「断数」 */
export function lostSt(x, room = 999) {
  if (x.v.st !== 'offline' || /断线/.test(x.v.label || '')) return ''
  const v = x.d?.values?.find((q) => q.last) || x.d?.values?.find((q) => q.age_s) || x.pv, { dur } = lostNote({ ...x, pv: v }), full = dur ? `断数 ${dur}` : '断数'
  return tw(full) <= room ? full : '断数'
}
/** 断数时一个读数的写法：「上次 36.2」；没有上次读数给空 */
export const lostVal = (x, v) => (v?.value == null && v?.last?.value != null && lostSt(x) ? `上次 ${typeof v.last.value === 'string' ? v.last.value : fmtVal({ ...v, value: v.last.value })}` : '')
/** 横卡右上的状态和右下的解释：{ text, icon, sev, note, only（第二行只写 note、不写读数）, pct（变频机的负载，按功率估的）, info（有提示级告警：只加一个小标记） } */
export function cardState(x) {
  const al = x.alarm, sev = al && al.severity !== 'info' ? al.severity : '', full = stText(stLabel(x.v.label)).replace(/^运行 · /, '')
  const off = ['nopoint', 'meas', ''].includes(x.v.st)   // 没接数据、只有读数没有运行状态的，不写状态字
  const none = x.pv?.value == null, lost = x.v.st === 'offline', t = off ? '' : lost && !/断线/.test(full) ? '断数' : brief(full)
  if (sev) return { text: sev === 'critical' ? '告警' : SEV_NAME[sev] || '告警', sev, note: `${none && lost ? `${t} · ` : ''}${cause(al.title, nameOf(x.dev))}` }
  const base = { text: t, icon: x.v.st, info: !!al, pct: x.d?.state === 'RUN' && x.d?.load_pct != null ? `≈${Math.round(x.d.load_pct)}%` : '' }
  if (lost) return { ...base, lost: true }
  if (x.d?.state === 'STOP' && x.d.since_s >= 60) return { ...base, only: true, note: `已停 ${durText(x.d.since_s)}` }
  return { ...base, note: x.d?.state === 'UNLOAD' ? '不出气' : t && none && t !== full && full !== '状态未知' ? full.replace(new RegExp(`^${t}（(.*)）$`), '$1') : '' }
}
/** 12 号字的实际宽度：空格、点比 tw() 估的窄得多（放不放得下要紧的地方用） */
export const noteW = (s) => [...String(s)].reduce((a, c) => a + (c.charCodeAt(0) > 255 ? 12 : ' .·:/'.includes(c) ? 3.8 : 'WMm%'.includes(c) ? 11 : 7.5), 0)
/** 按 noteW 的宽度截断 */
export const fitNote = (s, px) => { if (!s || noteW(s) <= px) return s; let t = s; while (t.length > 1 && noteW(t) + 11 > px) t = t.slice(0, -1); return t + '…' }
export const short = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + '…' : s)
export const K = (kind) => kindShort(kind, simStation.value)
// 按像素宽度截断 / 换行（tw() 估算文字宽度）
export const fitText = (s, px, fs = 12) => { if (!s) return s; if (tw(s, fs) <= px) return s; let t = s; while (t.length > 1 && tw(t + '…', fs) > px) t = t.slice(0, -1); return t + '…' }   // fs：按多大字号量（默认 12）
export const fitState = (s, px) => fitText(tw(s) > px ? s.replace(/^.+ (?=断线$)/, '') : s, px)   // 状态行：「用气流量 断线」放不下先去掉测点名，留下「断线」，再放不下才截断
export const wrapName = (s, px, fs = 12) => { if (!s || tw(s, fs) <= px) return [s]; let a = s; while (a.length > 1 && tw(a, fs) > px) a = a.slice(0, -1); let b = s.slice(a.length); { const j = Math.max(a.lastIndexOf('，'), a.lastIndexOf('、'), a.lastIndexOf(' ')); if (j >= a.length / 2 && j < a.length - 1) { a = s.slice(0, j + 1); b = s.slice(j + 1) } }   // 优先在「，、 空格」后断行
  { let k = a.length; while (k > 1 && /[\w.%]/.test(s[k - 1]) && /[\w.%]/.test(s[k])) k--; if (k > 1 && k < a.length) { a = s.slice(0, k); b = s.slice(k) } }   // 不把数字 / 英文词拆开
  while (a.length > 1 && /^[，。、；：）》」』,.;:)\]·]/.test(b)) { b = a.slice(-1) + b; a = a.slice(0, -1) } return [a, fitText(b, px, fs)] }   // 不把标点留在第二行行首
