// 空压站 2D 孪生图（设计稿用）：3 台空压机 → 集气管 → 湿罐 → 前置过滤 → 冷干机 → 精密过滤 → 干罐 → 流量计 → 总管 → 车间
// 纯函数，输出 SVG 字符串；颜色全部走 CSS 变量（--tw-* / --st-*），深浅色由外层 data-theme 决定。

const W = (s) => [...String(s)].reduce((n, c) => n + (/[⺀-￿]/.test(c) ? 1 : 0.58), 0)   // 以「字高」为单位的估算宽度

// 折线 → 圆角路径
export function rpath(pts, r = 9) {
  if (pts.length < 3) return `M${pts.map((p) => p.join(',')).join('L')}`
  let d = `M${pts[0][0]},${pts[0][1]}`
  for (let i = 1; i < pts.length - 1; i++) {
    const [x0, y0] = pts[i - 1], [x1, y1] = pts[i], [x2, y2] = pts[i + 1]
    const l1 = Math.hypot(x1 - x0, y1 - y0), l2 = Math.hypot(x2 - x1, y2 - y1), rr = Math.min(r, l1 / 2, l2 / 2)
    const ax = x1 - ((x1 - x0) / l1) * rr, ay = y1 - ((y1 - y0) / l1) * rr
    const bx = x1 + ((x2 - x1) / l2) * rr, by = y1 + ((y2 - y1) / l2) * rr
    d += `L${ax},${ay}Q${x1},${y1} ${bx},${by}`
  }
  const e = pts[pts.length - 1]
  return `${d}L${e[0]},${e[1]}`
}

const ST = { run: '运行', stop: '停机', alarm: '告警', offline: '离线', nopoint: '无测点' }
// 状态图标：形状也不同（不只靠颜色）——实心圆 / 空心环 / 三角 / 斜杠圆 / 虚线环
export function stIcon(st, x = 0, y = 0) {
  const t = `transform="translate(${x},${y})"`
  if (st === 'run') return `<circle ${t} r="4" class="st-fill-run"/>`
  if (st === 'stop') return `<circle ${t} r="3.25" class="st-ring-stop"/>`
  if (st === 'alarm') return `<path ${t} d="M0,-4.6L4.8,3.8H-4.8Z" class="st-fill-alarm"/>`
  if (st === 'offline') return `<g ${t} class="st-ring-offline"><circle r="3.25"/><path d="M-2.3,2.3L2.3,-2.3"/></g>`
  return `<circle ${t} r="3.25" class="st-ring-nopoint"/>`
}

const chip = (x, y, s, anchor = 'start') => {
  const w = W(s) * 10 + 10
  const x0 = anchor === 'middle' ? x - w / 2 : x
  return `<g><rect x="${x0}" y="${y - 10.5}" width="${w}" height="15" rx="4" class="tw-chip"/><text x="${x0 + w / 2}" y="${y + 0.5}" text-anchor="middle" class="tw-tag">${s}</text></g>`
}

// 标签块：名称 + 位号 / 读数 / 状态。pos = below | right | above
function label(n, w, h, pos) {
  const lines = []
  const nameW = W(n.name) * 12, tagW = n.tag ? W(n.tag) * 10 + 10 : 0, tot = nameW + (tagW ? tagW + 6 : 0)
  const row = (y, x0, mid) => {
    let o = ''
    const sx = mid ? x0 - tot / 2 : x0
    o += `<text x="${sx}" y="${y}" class="tw-name">${n.name}</text>`
    if (n.tag) o += chip(sx + nameW + 6, y, n.tag)
    return o
  }
  const val = (y, x0, mid) => {
    if (n.val == null) return ''
    const a = mid ? 'middle' : 'start'
    return `<text x="${x0}" y="${y}" text-anchor="${a}" class="tw-val${n.state === 'nopoint' || n.state === 'offline' ? ' dim' : ''}">${n.pre ? `<tspan class="tw-unit">${n.pre} </tspan>` : ''}${n.val}<tspan class="tw-unit" dx="3">${n.unit || ''}</tspan></text>`
  }
  const st = (y, x0, mid) => {
    if (!n.state || n.quiet) return ''
    const txt = n.stateText || ST[n.state], tw = W(txt) * 11 + 12
    const sx = mid ? x0 - tw / 2 : x0
    return `${stIcon(n.state, sx + 4, y - 4)}<text x="${sx + 12}" y="${y}" class="tw-st st-txt-${n.state}">${txt}</text>`
  }
  const parts = [row, n.inVal ? null : val, st].filter(Boolean)
  if (pos === 'right') {
    const x0 = w / 2 + 14, used = parts.map((f, i) => f).length
    let y = -((used - 1) * 18) / 2 + 4
    for (const f of parts) { const s = f(y, x0, false); if (s) { lines.push(s); y += 18 } }
  } else if (pos === 'above') {
    let y = -h / 2 - 12 - (parts.filter((f) => f(0, 0, true)).length - 1) * 17
    for (const f of parts) { const s = f(y, 0, true); if (s) { lines.push(s); y += 17 } }
  } else {
    let y = h / 2 + 19
    for (const f of parts) { const s = f(y, 0, true); if (s) { lines.push(s); y += 17 } }
  }
  return lines.join('')
}

const frame = (w, h, n, rx = 10) => {
  const cls = `tw-tile${n.state === 'offline' || n.state === 'nopoint' ? ' dashed' : ''}${n.state === 'alarm' ? ' alarm' : ''}`
  return `${n.state === 'alarm' ? `<rect x="${-w / 2 - 4}" y="${-h / 2 - 4}" width="${w + 8}" height="${h + 8}" rx="${rx + 4}" class="tw-alarm-halo"/>` : ''}<rect x="${-w / 2}" y="${-h / 2 + 1.5}" width="${w}" height="${h}" rx="${rx}" class="tw-shadow"/><rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="${rx}" class="${cls}"/>`
}
const accent = (w, h, st) => `<rect x="${-w / 2 + 5}" y="${-h / 2 + 12}" width="3" height="${h - 24}" rx="1.5" class="st-fill-${st}"/>`

export const SIZE = {
  compressor: (n) => [n.w || 120, n.h || 84], tank: (n) => [56, n.h || 176], filter: (n) => (n.vert ? [40, 56] : [44, 20]),
  dryer: (n) => [n.w || 116, n.h || 84], header: (n) => (n.horiz ? [n.len, 14] : [14, n.len]), manifold: (n) => (n.horiz ? [n.len, 12] : [12, n.len]),
  meter: () => [30, 16], workshop: (n) => [n.w || 140, 64], pt: () => [32, 32],
}

const G = {
  compressor(n) {
    const [w, h] = SIZE.compressor(n), r = 18, sx = -w / 2 + 15 + r, tx = sx + r + 8
    const dim = n.state === 'stop' || n.state === 'offline'
    return `${frame(w, h, n)}${accent(w, h, n.state)}
      <circle cx="${sx}" cy="0" r="${r}" class="tw-well"/>
      <path d="M${sx - r + 4},${-10}L${sx + r - 3},${-4}M${sx - r + 4},${10}L${sx + r - 3},${4}" class="tw-sym st-stroke-${n.state}"/>
      <circle cx="${sx}" cy="0" r="${r}" class="tw-sym"/>
      <text x="${tx}" y="-3" class="tw-val big${dim ? ' dim' : ''}">${n.val}</text><text x="${tx}" y="12" class="tw-unit">${n.unit}</text>
      ${n.sub ? `<text x="${tx}" y="27" class="tw-unit">${n.sub}</text>` : ''}`
  },
  tank(n) {
    const [w, h] = SIZE.tank(n), top = -h / 2 + 30, bot = h / 2 - 30, span = bot - top
    const y = (v) => bot - ((v - 0.4) / (0.9 - 0.4)) * span
    const lo = y(n.band[0]), hi = y(n.band[1]), cur = y(n.p)
    const legs = n.vertFlow ? '' : `<path d="M${-w / 2 + 10},${h / 2 - 6}v12m${w - 20},-12v12M${-w / 2 + 4},${h / 2 + 6}h12m${w - 32},0h12" class="tw-sym thin"/>`
    return `${legs}<rect x="${-w / 2}" y="${-h / 2 + 1.5}" width="${w}" height="${h}" rx="${w / 2}" class="tw-shadow"/><rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="${w / 2}" class="tw-tile"/>
      <path d="M${-w / 2 + 3},${-h / 2 + 26}h${w - 6}M${-w / 2 + 3},${h / 2 - 26}h${w - 6}" class="tw-seam"/>
      <rect x="-5" y="${top}" width="10" height="${span}" rx="5" class="tw-track"/>
      <rect x="-5" y="${hi}" width="10" height="${lo - hi}" class="tw-band"/>
      <path d="M-9,${hi}h18M-9,${lo}h18" class="tw-bandline"/>
      <path d="M-13,${cur}h26" class="tw-cur"/><path d="M-13,${cur}l-6,-4v8z" class="tw-cur-fill"/>
      <text x="13" y="${hi - 3}" class="tw-tick">${n.band[1].toFixed(2)}</text><text x="13" y="${lo + 10}" class="tw-tick">${n.band[0].toFixed(2)}</text>`
  },
  filter(n) {
    if (n.vert) {
      const [w, h] = SIZE.filter(n)
      return `<rect x="${-w / 2}" y="${-h / 2 + 1.5}" width="${w}" height="${h}" rx="9" class="tw-shadow"/><rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="9" class="tw-tile${n.state === 'nopoint' ? ' dashed' : ''}"/>
        <path d="M${-w / 2 + 8},-12h${w - 16}M${-w / 2 + 8},-4h${w - 16}M${-w / 2 + 8},4h${w - 16}M${-w / 2 + 8},12h${w - 16}" class="tw-sym thin dash"/>`
    }
    // 管道穿过滤头，滤杯挂在下面
    return `<rect x="-22" y="-8.5" width="44" height="20" rx="5" class="tw-shadow"/><rect x="-15" y="10" width="30" height="42" rx="9" class="tw-tile${n.state === 'nopoint' ? ' dashed' : ''}"/>
      <path d="M-9,20h18M-9,27h18M-9,34h18M-9,41h18" class="tw-sym thin dash"/>
      <rect x="-22" y="-10" width="44" height="20" rx="5" class="tw-tile${n.state === 'nopoint' ? ' dashed' : ''}"/>
      <path d="M-10,0h20m-5,-4l5,4l-5,4" class="tw-sym thin"/>`
  },
  dryer(n) {
    const [w, h] = SIZE.dryer(n), sx = -w / 2 + 32
    return `${frame(w, h, n)}${accent(w, h, n.state)}
      <rect x="${sx - 18}" y="-18" width="36" height="36" rx="8" class="tw-well"/>
      <path d="M${sx},-12v24M${sx - 10.4},-6l20.8,12M${sx - 10.4},6l20.8,-12M${sx - 3.5},-12l3.5,3.5l3.5,-3.5M${sx - 3.5},12l3.5,-3.5l3.5,3.5" class="tw-sym st-stroke-${n.state}"/>
      <text x="${sx + 26}" y="-3" class="tw-val big">${n.val}</text><text x="${sx + 26}" y="12" class="tw-unit">${n.unit}</text>
      ${n.sub ? `<text x="${sx + 26}" y="27" class="tw-unit">${n.sub}</text>` : ''}
      ${n.state === 'alarm' ? `<g transform="translate(${w / 2 - 4},${-h / 2 + 4})"><circle r="9" class="st-fill-alarm"/><path d="M0,-4.5v5M0,3.6v.4" class="tw-badge-ink"/></g>` : ''}`
  },
  header(n) {
    const [w, h] = SIZE.header(n)
    return `<rect x="${-w / 2}" y="${-h / 2 + 1.5}" width="${w}" height="${h}" rx="7" class="tw-shadow"/><rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="7" class="tw-header"/>
      ${n.horiz ? `<path d="M${-w / 2 + 8},0h${w - 16}" class="tw-flow"/>` : `<path d="M0,${-h / 2 + 8}v${h - 16}" class="tw-flow"/>`}`
  },
  manifold(n) {
    const [w, h] = SIZE.manifold(n)
    return `<rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="6" class="tw-header"/>`
  },
  meter(n) {
    // 管道上的流量计：表体 + 引线 + 仪表圈
    const off = n.state === 'offline'
    const b = n.vertFlow ? { sx: -15, sy: 0, ex: -34, ey: 0, cx: -50, cy: 0 } : { sx: 0, sy: -8, ex: 0, ey: -26, cx: 0, cy: -42 }
    return `<rect x="-15" y="-8" width="30" height="16" rx="4" class="tw-tile${off ? ' dashed' : ''}"/><path d="M-5,-3l5,3l-5,3M2,-3l5,3l-5,3" class="tw-sym thin"/>
      <path d="M${b.sx},${b.sy}L${b.ex},${b.ey}" class="tw-sym thin"/><circle cx="${b.cx}" cy="${b.cy}" r="16" class="tw-tile${off ? ' dashed' : ''}"/>
      <text x="${b.cx}" y="${b.cy - 1}" text-anchor="middle" class="tw-inst">FT</text><text x="${b.cx}" y="${b.cy + 9}" text-anchor="middle" class="tw-inst sm">101</text>`
  },
  pt(n) {
    return `<path d="M0,16v${n.stem || 26}" class="tw-sym thin"/><circle r="16" class="tw-tile"/>
      <text y="-1" text-anchor="middle" class="tw-inst">PT</text><text y="9" text-anchor="middle" class="tw-inst sm">101</text>`
  },
  workshop(n) {
    const [w, h] = SIZE.workshop(n), sx = -w / 2 + 30
    return `${frame(w, h, n)}
      <rect x="${sx - 17}" y="-17" width="34" height="34" rx="8" class="tw-well"/>
      <path d="M${sx - 10},10v-12l7,4.5v-4.5l7,4.5v-13h6v20.5z" class="tw-sym thin"/>
      <text x="${sx + 26}" y="-5" class="tw-name">${n.name}</text>
      <text x="${sx + 26}" y="14" class="tw-val">${n.val}<tspan class="tw-unit" dx="3">${n.unit}</tspan></text>`
  },
}

export function node(n) {
  const [w, h] = SIZE[n.kind](n)
  let lab = ''
  if (n.kind === 'pt') {
    lab = `<text x="24" y="-3" class="tw-val">${n.val}<tspan class="tw-unit" dx="3">${n.unit}</tspan></text><text x="24" y="12" class="tw-unit">${n.name}</text>`
  } else if (n.kind === 'meter') {
    const off = n.state === 'offline'
    if (n.vertFlow) lab = `<text x="28" y="-4" class="tw-name">${n.name}</text><g transform="translate(28,13)">${off ? `${stIcon('offline', 4, -4)}<text x="12" y="0" class="tw-st st-txt-offline">${n.stateText}</text>` : `<text class="tw-val">${n.val}<tspan class="tw-unit" dx="3">${n.unit}</tspan></text>`}</g>`
    else lab = `<g transform="translate(22,-47)">${off ? `<text class="tw-val dim">— <tspan class="tw-unit" dx="2">${n.unit}</tspan></text>${stIcon('offline', 4, 13)}<text x="12" y="17" class="tw-st st-txt-offline">${n.stateText}</text>` : `<text class="tw-val">${n.val}<tspan class="tw-unit" dx="3">${n.unit}</tspan></text><text y="15" class="tw-unit">${n.name}</text>`}</g>`
  } else if (n.kind === 'header' || n.kind === 'manifold') {
    if (n.labelAt) lab = `<text x="${n.labelAt[0]}" y="${n.labelAt[1]}" text-anchor="${n.labelAt[2] || 'middle'}" class="tw-name">${n.name}${n.spec ? `<tspan class="tw-unit" dx="5">${n.spec}</tspan>` : ''}</text>`
  } else if (n.kind !== 'workshop') {
    const lh = n.kind === 'filter' && !n.vert ? 104 + 0 : h
    lab = n.kind === 'filter' && !n.vert && (n.label || 'below') === 'below' ? `<g transform="translate(0,${52 - 10})">${label(n, w, 20, 'below')}</g>` : label(n, w, lh, n.label || 'below')
  }
  const dim = n.state === 'offline' ? ' is-offline' : ''
  return `<g class="tw-node k-${n.kind}${dim}" data-id="${n.id}" transform="translate(${n.x},${n.y})">${G[n.kind](n)}${lab}</g>`
}

export function pipe(p) {
  const d = rpath(p.pts, 10)
  const idle = p.idle ? ' idle' : ''
  // 箭头放在最长一段的中点
  let best = 0, bi = 0
  for (let i = 0; i < p.pts.length - 1; i++) { const l = Math.hypot(p.pts[i + 1][0] - p.pts[i][0], p.pts[i + 1][1] - p.pts[i][1]); if (l > best) { best = l; bi = i } }
  const [a, b] = [p.pts[bi], p.pts[bi + 1]], mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2, ang = (Math.atan2(b[1] - a[1], b[0] - a[0]) * 180) / Math.PI
  const arrow = best > 44 && !p.idle && !p.noArrow ? `<path d="M-4,-5.5L4.5,0L-4,5.5Z" class="tw-arrow" transform="translate(${mx},${my}) rotate(${ang})"/>` : ''
  return `<g class="tw-pipe-g${idle}" data-id="${p.id}"><path d="${d}" class="tw-pipe-case"/><path d="${d}" class="tw-pipe"/>${p.idle ? '' : `<path d="${d}" class="tw-flow"/>`}${arrow}</g>`
}

// ---------- 横排（桌面）布局 ----------
export function sceneH() {
  const Y = 236
  const nodes = [
    { id: 'c1', kind: 'compressor', x: 110, y: 96, name: '1# 空压机', tag: 'C-01', state: 'run', stateText: '运行 · 加载', val: '30.5', unit: 'kW', sub: '37 kW 定频', inVal: true },
    { id: 'c2', kind: 'compressor', x: 110, y: 236, name: '2# 空压机', tag: 'C-02', state: 'run', stateText: '运行 · 卸载', val: '11.2', unit: 'kW', sub: '37 kW 定频', inVal: true },
    { id: 'c3', kind: 'compressor', x: 110, y: 376, name: '3# 空压机', tag: 'C-03', state: 'stop', stateText: '停机 · 备用', val: '0.0', unit: 'kW', sub: '55 kW 变频', inVal: true },
    { id: 'mf', kind: 'manifold', x: 218, y: 236, len: 316, name: '集气管' },
    { id: 'v1', kind: 'tank', x: 312, y: Y, name: '湿罐', tag: 'V-01', p: 0.652, band: [0.62, 0.75], val: '0.652', unit: 'MPa' },
    { id: 'f1', kind: 'filter', x: 412, y: Y, name: '前置过滤', tag: 'F-01', pre: 'ΔP', val: '8', unit: 'kPa' },
    { id: 'd1', kind: 'dryer', x: 524, y: Y, name: '冷干机', tag: 'D-01', state: 'alarm', stateText: '告警 · 露点偏高', val: '8.6', unit: '℃ 露点', sub: '运行 2.1 kW', inVal: true },
    { id: 'f2', kind: 'filter', x: 636, y: Y, name: '精密过滤', tag: 'F-02', state: 'nopoint', stateText: '无测点', pre: 'ΔP', val: '—', unit: 'kPa' },
    { id: 'v2', kind: 'tank', x: 736, y: Y, name: '干罐', tag: 'V-02', p: 0.634, band: [0.6, 0.72], val: '0.634', unit: 'MPa' },
    { id: 'ft', kind: 'meter', x: 826, y: Y, name: '供气流量', val: '12.4', unit: 'm³/min' },
    { id: 'hd', kind: 'header', x: 940, y: Y, len: 244, name: '总管', spec: 'DN80', labelAt: [0, 144] },
    { id: 'pt', kind: 'pt', x: 940, y: 72, stem: 26, name: '总管压力', val: '0.621', unit: 'MPa' },
    { id: 'w1', kind: 'workshop', x: 1090, y: 150, name: '总装车间', val: '7.8', unit: 'm³/min' },
    { id: 'w2', kind: 'workshop', x: 1090, y: 322, name: '喷涂车间', val: '4.6', unit: 'm³/min' },
  ]
  const pipes = [
    { id: 'p1', pts: [[170, 96], [212, 96]] },
    { id: 'p2', pts: [[170, 236], [212, 236]] },
    { id: 'p3', pts: [[170, 376], [212, 376]], idle: true },
    { id: 'p4', pts: [[224, Y], [284, Y]] },
    { id: 'p5', pts: [[340, Y], [390, Y]] },
    { id: 'p6', pts: [[434, Y], [466, Y]] },
    { id: 'p7', pts: [[582, Y], [614, Y]] },
    { id: 'p8', pts: [[658, Y], [708, Y]] },
    { id: 'p9', pts: [[764, Y], [811, Y]], noArrow: true },
    { id: 'p9b', pts: [[841, Y], [933, Y]] },
    { id: 'p10', pts: [[947, 196], [987, 196], [987, 150], [1020, 150]], noArrow: true },
    { id: 'p11', pts: [[947, 276], [987, 276], [987, 322], [1020, 322]], noArrow: true },
  ]
  return { nodes, pipes, size: [1180, 470] }
}

// ---------- 竖排（手机）布局 ----------
export function sceneV() {
  const X = 150
  const nodes = [
    { id: 'c1', kind: 'compressor', x: 65, y: 100, w: 108, h: 76, name: '1#', tag: 'C-01', state: 'run', stateText: '加载', val: '30.5', unit: 'kW', inVal: true, label: 'above' },
    { id: 'c2', kind: 'compressor', x: 195, y: 100, w: 108, h: 76, name: '2#', tag: 'C-02', state: 'run', stateText: '卸载', val: '11.2', unit: 'kW', inVal: true, label: 'above' },
    { id: 'c3', kind: 'compressor', x: 325, y: 100, w: 108, h: 76, name: '3#', tag: 'C-03', state: 'stop', stateText: '停机', val: '0.0', unit: 'kW', inVal: true, label: 'above' },
    { id: 'mf', kind: 'manifold', x: 195, y: 170, len: 290, horiz: true, name: '集气管' },
    { id: 'v1', kind: 'tank', x: X, y: 280, h: 140, vertFlow: true, name: '湿罐', tag: 'V-01', p: 0.652, band: [0.62, 0.75], val: '0.652', unit: 'MPa', label: 'right' },
    { id: 'f1', kind: 'filter', vert: true, x: X, y: 408, name: '前置过滤', tag: 'F-01', pre: 'ΔP', val: '8', unit: 'kPa', label: 'right' },
    { id: 'd1', kind: 'dryer', x: X, y: 516, w: 120, h: 76, name: '冷干机', tag: 'D-01', state: 'alarm', stateText: '露点偏高', val: '8.6', unit: '℃ 露点', inVal: true, label: 'right' },
    { id: 'f2', kind: 'filter', vert: true, x: X, y: 624, name: '精密过滤', tag: 'F-02', state: 'nopoint', stateText: '无测点', label: 'right' },
    { id: 'v2', kind: 'tank', x: X, y: 752, h: 140, vertFlow: true, name: '干罐', tag: 'V-02', p: 0.634, band: [0.6, 0.72], val: '0.634', unit: 'MPa', label: 'right' },
    { id: 'ft', kind: 'meter', x: X, y: 866, vertFlow: true, name: '供气流量', val: '12.4', unit: 'm³/min' },
    { id: 'hd', kind: 'header', x: 195, y: 930, len: 300, horiz: true, name: '总管', spec: 'DN80', labelAt: [150, -14, 'end'] },
    { id: 'w1', kind: 'workshop', x: 100, y: 1016, w: 164, name: '总装车间', val: '7.8', unit: 'm³/min' },
    { id: 'w2', kind: 'workshop', x: 290, y: 1016, w: 164, name: '喷涂车间', val: '4.6', unit: 'm³/min' },
  ]
  const pipes = [
    { id: 'p1', pts: [[65, 138], [65, 164]], noArrow: true },
    { id: 'p2', pts: [[195, 138], [195, 164]], noArrow: true },
    { id: 'p3', pts: [[325, 138], [325, 164]], idle: true },
    { id: 'p4', pts: [[X, 176], [X, 210]], noArrow: true },
    { id: 'p5', pts: [[X, 350], [X, 380]], noArrow: true },
    { id: 'p6', pts: [[X, 436], [X, 478]], noArrow: true },
    { id: 'p7', pts: [[X, 554], [X, 596]], noArrow: true },
    { id: 'p8', pts: [[X, 652], [X, 682]], noArrow: true },
    { id: 'p9', pts: [[X, 822], [X, 858]], noArrow: true },
    { id: 'p9b', pts: [[X, 874], [X, 923]], noArrow: true },
    { id: 'p10', pts: [[100, 937], [100, 984]], noArrow: true },
    { id: 'p11', pts: [[290, 937], [290, 984]], noArrow: true },
  ]
  return { nodes, pipes, size: [390, 1064] }
}

export function render(scene, { overlay = '', under = '', pad = [0, 0, 0, 0], cls = '', skipPipes = [] } = {}) {
  const [w, h] = scene.size
  const vb = [-pad[3], -pad[0], w + pad[1] + pad[3], h + pad[0] + pad[2]]
  return `<svg class="tw ${cls}" viewBox="${vb.join(' ')}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="空压站工艺流程图">
  ${under}
  <g class="tw-pipes">${scene.pipes.filter((p) => !skipPipes.includes(p.id)).map(pipe).join('')}</g>
  <g class="tw-nodes">${scene.nodes.map(node).join('')}</g>
  ${overlay}
</svg>`
}

// 图本身的样式（放进每个页面的 <style>）
export const ART_CSS = `
.tw{display:block;width:100%;height:auto;font-family:var(--font-sans)}
.tw text{fill:var(--tw-ink)}
.tw-tile{fill:var(--tw-tile);stroke:var(--tw-line);stroke-width:1.25}
.tw-tile.dashed{stroke-dasharray:4 3;fill:var(--tw-tile-dim)}
.tw-tile.alarm{stroke:var(--st-crit);stroke-width:1.5}
.tw-alarm-halo{fill:var(--st-crit);opacity:.1}
.tw-shadow{fill:var(--tw-shadow)}
.tw-well{fill:var(--tw-well)}
.tw-seam{stroke:var(--tw-line);stroke-width:1;opacity:.55;fill:none}
.tw-sym{fill:none;stroke:var(--tw-sym);stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.tw-sym.thin{stroke-width:1.3}.tw-sym.dash{stroke-dasharray:2.5 2.5}
.tw-name{font-size:12px;font-weight:600;fill:var(--tw-ink)}
.tw-chip{fill:var(--tw-chip);stroke:var(--tw-chip-line);stroke-width:1}
.tw-tag{font:500 10px var(--font-mono);fill:var(--tw-ink2)}
.tw-val{font:600 13px var(--font-mono);fill:var(--tw-ink);font-variant-numeric:tabular-nums}
.tw-val.big{font-size:17px;letter-spacing:-.02em}
.tw-val.dim,.tw .dim{fill:var(--tw-muted)}
.tw-unit{font:400 10px var(--font-sans);fill:var(--tw-muted);letter-spacing:0}
.tw-st{font-size:11px;fill:var(--tw-ink2)}
.tw-tick{font:400 8.5px var(--font-mono);fill:var(--tw-muted)}
.tw-inst{font:600 9.5px var(--font-mono);fill:var(--tw-ink2)}.tw-inst.sm{font-weight:400;font-size:8.5px}
.tw-track{fill:var(--tw-well)}
.tw-band{fill:var(--q-pressure);opacity:.28}
.tw-bandline{stroke:var(--q-pressure);stroke-width:1;fill:none}
.tw-cur{stroke:var(--tw-ink);stroke-width:1.6;fill:none}.tw-cur-fill{fill:var(--tw-ink)}
.tw-header{fill:var(--tw-air);stroke:var(--tw-air-edge);stroke-width:1.25}
.tw-pipe-case{fill:none;stroke:var(--tw-air-edge);stroke-width:7;stroke-linecap:butt}
.tw-pipe{fill:none;stroke:var(--tw-air);stroke-width:4.5;stroke-linecap:butt}
.tw-flow{fill:none;stroke:var(--tw-flow);stroke-width:1.5;stroke-dasharray:4 10;stroke-linecap:round}
.tw-arrow{display:none}
.tw-pipe-g.idle .tw-pipe-case{stroke:var(--tw-idle-edge)}.tw-pipe-g.idle .tw-pipe{stroke:var(--tw-idle)}
.tw-badge-ink{stroke:#fff;stroke-width:1.8;stroke-linecap:round;fill:none}
.st-fill-run{fill:var(--st-good)}.st-fill-stop{fill:var(--st-off)}.st-fill-alarm{fill:var(--st-crit)}.st-fill-offline{fill:var(--st-off)}.st-fill-nopoint{fill:none}
.st-ring-stop{fill:none;stroke:var(--st-off);stroke-width:1.5}
.st-ring-offline{fill:none;stroke:var(--st-off);stroke-width:1.5;stroke-linecap:round}
.st-ring-nopoint{fill:none;stroke:var(--st-off);stroke-width:1.5;stroke-dasharray:2 2}
.st-stroke-run{stroke:var(--st-good)}.st-stroke-alarm{stroke:var(--st-crit)}.st-stroke-stop,.st-stroke-offline{stroke:var(--st-off)}
.st-txt-alarm{fill:var(--st-crit-ink);font-weight:600}.st-txt-stop,.st-txt-offline,.st-txt-nopoint{fill:var(--tw-muted)}
.tw-node.is-offline{opacity:.75}
`
