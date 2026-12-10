// 编辑器两档（简易档 / 完整档）的视觉稿：自包含静态 HTML（内联 CSS / SVG，不依赖网络）。用法：node src/build.mjs
// 变量、图标、图元画法、编辑器外壳样式都复用《组态孪生图-界面设计》的脚本（那边定稿的 D1–D5），这里只加两档各自的画面。
import { writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { sceneH, sceneV, render, rpath } from '../../组态孪生图-界面设计/src/art.mjs'
import { P, ic, page, ED_CSS, DLG_CSS, bottomBar } from '../../组态孪生图-界面设计/src/build.mjs'

const OUT = join(dirname(fileURLToPath(import.meta.url)), '..')
Object.assign(P, {
  swap: 'M8 3 4 7l4 4M4 7h16M16 21l4-4-4-4M20 17H4', user: 'M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z',
  clock: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20ZM12 6v6l4 2', lock: 'M5 11h14a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2ZM7 11V7a5 5 0 0 1 10 0v4',
})

const CSS = `
.etop{gap:8px}.etop .grow{flex:1}.etop .title{font-size:14px}
.stage>svg.tw{left:0;top:0;transform:none;width:100%;height:100%;max-height:none}
.saved.dirty .ic{color:var(--muted-fg)}.saved.conf{color:var(--warning-ink);font-weight:500}.saved.conf .ic{color:var(--warning)}
.rp.min{width:300px}
.stat3{display:grid;grid-template-columns:repeat(3,1fr);gap:6px}
.stat3 div{padding:8px 10px;border-radius:9px;background:var(--muted)}.stat3 b{display:block;font:600 16px var(--font-mono)}.stat3 span{font-size:11.5px;color:var(--muted-fg)}
.stat3 .w b{color:var(--warning-ink)}
.row{display:flex;align-items:center;gap:9px;height:34px;padding:0 6px;border-radius:8px;font-size:13px;border:1px solid transparent}
.row .th{width:24px;height:24px;border-radius:7px;background:var(--muted);display:inline-flex;align-items:center;justify-content:center;color:var(--muted-fg);flex:none}
.row b{font-weight:500;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.row .tag{font:11px var(--font-mono);color:var(--muted-fg)}
.row .eye{width:26px;height:26px;border-radius:6px;display:inline-flex;align-items:center;justify-content:center;color:var(--muted-fg)}
.row.off b,.row.off .tag{color:var(--muted-fg);text-decoration:line-through;text-decoration-color:color-mix(in srgb,currentColor 45%,transparent)}
.row.new{border:1px dashed var(--warning);background:var(--warning-soft)}.row.new .th{background:var(--card);color:var(--warning-ink)}.row.new .tip{font-size:11.5px;color:var(--warning-ink);white-space:nowrap}
.row.hov{background:var(--muted)}
.fade{position:relative}.fade:after{content:"";position:absolute;left:0;right:0;bottom:0;height:34px;background:linear-gradient(transparent,var(--card));pointer-events:none}
.sw{width:34px;height:20px;border-radius:10px;background:var(--primary);position:relative;flex:none}.sw:after{content:"";position:absolute;right:2px;top:2px;width:16px;height:16px;border-radius:50%;background:var(--primary-fg)}
.kv{display:grid;grid-template-columns:68px 1fr auto;gap:4px 8px;font-size:12.5px;align-items:center}.kv label{color:var(--muted-fg)}.kv .v{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.kv .n{font:500 12px var(--font-mono);color:var(--muted-fg)}
.caret{display:inline-block;width:1.5px;height:15px;background:var(--fg);margin-left:1px;vertical-align:-2px}
.sub{font-size:12px;color:var(--muted-fg);line-height:1.5;margin:6px 0 0}
.guide-t{fill:var(--tw-guide) !important}
.ghost-rect{fill:none;stroke:var(--tw-line);stroke-width:1.25;stroke-dasharray:4 3}
.marq{fill:var(--tw-sel-soft);stroke:var(--tw-sel);stroke-width:1;stroke-dasharray:4 3}
.area{fill:color-mix(in srgb,var(--tw-ink) 4%,transparent);stroke:var(--tw-line);stroke-width:1;stroke-dasharray:5 4}
.area-t{font:600 11.5px var(--font-sans);fill:var(--tw-ink2) !important}
.note-t{font:400 12px var(--font-sans);fill:var(--tw-ink2) !important}
.dir{fill:none;stroke:var(--tw-flow);stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.lift{box-shadow:0 8px 20px rgb(0 0 0 / .16);border-color:var(--primary) !important;transform:translate(6px,-3px) rotate(-2deg);background:var(--card) !important}
.pop{position:absolute;left:16px;right:16px;border-radius:10px;border:1px solid var(--border-strong);background:var(--popover);box-shadow:var(--shadow-pop);overflow:hidden;z-index:3;font-size:13px}
.pop .ps{display:flex;align-items:center;gap:8px;padding:9px 12px;border-bottom:1px solid var(--border);color:var(--muted-fg)}.pop .ps b{color:var(--fg);font-weight:400}
.pop .pg{padding:8px 12px 3px;font-size:11.5px;color:var(--muted-fg);display:flex;justify-content:space-between}
.pop .po{display:flex;align-items:center;gap:8px;padding:7px 12px}.pop .po span{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.pop .po em{font:500 12px var(--font-mono);font-style:normal;color:var(--muted-fg)}
.pop .po.on{background:var(--primary-soft)}.pop .po small{font:10.5px var(--font-mono);color:var(--muted-fg)}
.pop .pf{padding:8px 12px;border-top:1px solid var(--border);font-size:11.5px;color:var(--muted-fg)}
.in.warn{border:1px dashed var(--warning);background:var(--warning-soft);color:var(--warning-ink)}
.algn{display:grid;grid-template-columns:repeat(6,1fr);gap:6px}.algn div{height:34px;border-radius:8px;border:1px solid var(--border);background:var(--bg);display:flex;align-items:center;justify-content:center;color:var(--fg)}
.algn div.on{border-color:var(--primary);box-shadow:inset 0 0 0 1px var(--primary);background:var(--primary-soft)}
.dlg.cf{width:560px}.vs{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.vs>div{padding:12px 14px;border-radius:10px;border:1px solid var(--border);background:var(--card)}.vs b{display:flex;align-items:center;gap:7px;font-size:13.5px}.vs p{margin:5px 0 0;font-size:12.5px;color:var(--muted-fg);line-height:1.55}
.vs .me{border-color:color-mix(in srgb,var(--primary) 35%,transparent);background:var(--primary-soft)}
.opts{display:flex;flex-direction:column;gap:8px}
.opt{display:flex;align-items:center;gap:12px;padding:11px 14px;border-radius:10px;border:1px solid var(--border);background:var(--card)}
.opt .oi{width:30px;height:30px;border-radius:8px;background:var(--muted);display:inline-flex;align-items:center;justify-content:center;flex:none;color:var(--muted-fg)}
.opt div{flex:1;min-width:0}.opt b{font-size:13.5px;font-weight:600;display:block}.opt span{font-size:12.5px;color:var(--muted-fg)}
.opt.rec{border-color:var(--primary);box-shadow:inset 0 0 0 1px var(--primary)}.opt.rec .oi{background:var(--primary);color:var(--primary-fg)}
.opt.dg .oi{background:var(--destructive-soft);color:var(--destructive-ink)}
`

// ---------- 画面共用 ----------
const saveBadge = { saved: `<span class="saved">${ic('cloud', 16)}已保存 14:32</span>`, dirty: `<span class="saved dirty"><span class="dot"></span>有改动没保存</span>`, conf: `<span class="saved conf">${ic('warn', 15)}别人刚改过这张图</span>` }
const topBar = (tier, { tool = '选择', save = 'saved', multi = false } = {}) => `<header class="etop">
  <button class="btn ghost sm">${ic('back', 16)}返回项目</button><span class="sep"></span>
  <div class="title">华东精密 · 一号空压站<span class="badge warn">草稿</span><span class="muted" style="font-weight:400;font-size:12.5px">基于第 7 版</span></div>
  <span class="sep"></span>
  <button class="btn ghost icon" title="撤销 ⌘Z">${ic('undo', 16)}</button><button class="btn ghost icon" title="重做 ⇧⌘Z" disabled>${ic('redo', 16)}</button>
  <span class="grow"></span>
  ${tier === 'full' ? `<div class="tool">${[['cursor', '选择', 'V'], ['pipe', '管道', 'P'], ['type', '文字', 'T'], ['area', '区域', 'R']].map(([i, t, k]) => `<button class="${t === tool ? 'on' : ''}">${ic(i, 15)}${t}<span class="kbd">${k}</span></button>`).join('')}</div>
  <div class="tool ico">${['alignL', 'alignC', 'alignT', 'distH'].map((i) => `<button ${multi ? '' : 'disabled'} title="对齐">${ic(i, 15)}</button>`).join('')}</div>` : ''}
  <button class="btn ghost sm" title="清掉全部手工位置">${ic('wand', 15)}${tier === 'full' ? '' : '重新自动排布'}</button>
  <span class="grow"></span>
  ${saveBadge[save]}<button class="btn ghost sm">${ic('eye', 15)}预览</button><button class="btn outline sm">${ic('save', 15)}保存<span class="kbd">⌘S</span></button><button class="btn primary sm">${ic('upload', 15)}发布…</button>
</header>`

// 画布：按给定视窗（图上坐标）铺满舞台，等于「缩放 + 平移到这里」
const view = (s, [x0, y0, vw, vh], opt) => render(s, { ...opt, pad: [-y0, vw - s.size[0] + x0, vh - s.size[1] + y0, -x0] })
const stage = (svg, { hint = '', pct, mini = null, extra = '' }) => `<div class="stage canvas">
  ${svg}${hint ? `<div class="hint">${hint}</div>` : ''}
  <div class="float" style="left:14px;bottom:14px"><button class="btn ghost icon">${ic('minus', 14)}</button><span class="pct">${pct}%</span><button class="btn ghost icon">${ic('plus', 14)}</button><span class="sep"></span><button class="btn ghost">适应窗口</button><span class="sep"></span><button class="btn ghost act">${ic('grid', 14)}网格</button><button class="btn ghost act">${ic('magnet', 14)}吸附</button></div>
  ${mini ? `<div class="mini"><div class="canvas" style="border-radius:6px;padding:6px">${render(sceneH())}</div><div class="vp" style="inset:auto;left:${14 + mini[0] * 0.1424}px;top:${14 + Math.max(0, mini[1]) * 0.1424}px;width:${mini[2] * 0.1424}px;height:${Math.min(470, mini[3] + Math.min(0, mini[1])) * 0.1424}px"></div></div>` : ''}${extra}
</div>`

const unplaced = `<g transform="translate(110,544)"><rect x="-78" y="-58" width="156" height="140" rx="12" class="unplaced"/><text x="-66" y="-40" class="unplaced-t">未摆放 · 1</text></g>`
const edScene = () => {
  const s = sceneH()
  s.size = [1180, 632]
  s.nodes.push({ id: 'c4', kind: 'compressor', x: 110, y: 554, w: 120, h: 72, name: '4# 空压机', tag: 'C-04', state: 'stop', stateText: '停机', val: '0.0', unit: 'kW', inVal: true, quiet: true })
  return s
}
const N = (s, id) => s.nodes.find((n) => n.id === id), PP = (s, id) => s.pipes.find((p) => p.id === id)
const selBox = (x, y, w, h) => `<rect x="${x - w / 2 - 4}" y="${y - h / 2 - 4}" width="${w + 8}" height="${h + 8}" rx="13" class="sel-box"/>${[[-1, -1], [1, -1], [-1, 1], [1, 1]].map(([a, b]) => `<rect x="${x + a * (w / 2 + 4) - 3.5}" y="${y + b * (h / 2 + 4) - 3.5}" width="7" height="7" rx="2" class="sel-h"/>`).join('')}`
const cursor = (x, y) => `<path d="M${x},${y}l0,17l4.6,-4.3l3.2,7l2.8,-1.3l-3.2,-6.9l6.3,-.3z" class="cur-arrow"/>`
const tip = (x, y, t, w) => `<g transform="translate(${x},${y})"><rect width="${w}" height="24" rx="7" class="tip-bg"/><text x="${w / 2}" y="16" text-anchor="middle" class="tip-t">${t}</text></g>`
const miniBar = (x, y, icons) => `<g transform="translate(${x},${y})"><rect width="${icons.length * 38 - 2}" height="30" rx="9" fill="var(--card)" stroke="var(--border)"/>
  <g fill="none" stroke="var(--muted-fg)" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${icons.map((n, i) => `<g transform="translate(${9 + i * 38},7) scale(.667)"><path d="${P[n]}"/></g>`).join('')}</g>
  <path d="${icons.slice(1).map((_, i) => `M${38 + i * 38},7v16`).join('')}" stroke="var(--border)"/></g>`
const field = (l, v, cls = '', extra = '') => `<div class="f"><label>${l}</label><div class="in ${cls}"><span>${v}</span>${extra}</div></div>`
const rpHead = (icon, name, sub, link = '') => `<div class="rp-h"><span class="th">${ic(icon, 18)}</span><div style="flex:1;min-width:0"><b>${name}</b><span>${sub}</span></div>${link ? `<a class="link" style="font-size:12.5px;display:inline-flex;gap:3px;align-items:center">${link}${ic('ext', 13)}</a>` : ''}</div>`
const html = (name, title, body, css = ED_CSS + DLG_CSS + CSS) => writeFileSync(join(OUT, `${name}.html`), page(title, css, body))
const editor = (tier, top, body, pos) => `${topBar(tier, top)}<div class="ebody">${body}</div>${bottomBar(pos)}`

// ================= 简易档（1280 × 800：画布 980 × 712，右栏 300，没有左栏） =================
const VM = [-30, -140, 1240, 901]   // 整张图适应窗口 = 79%
const DEV_ROWS = [['drive', '1# 空压机', 'C-01'], ['drive', '2# 空压机', 'C-02'], ['drive', '3# 空压机', 'C-03'], ['drive', '4# 空压机', 'C-04', 'new'], ['box', '湿罐', 'V-01'], ['box', '前置过滤', 'F-01'], ['box', '冷干机', 'D-01'], ['box', '精密过滤', 'F-02'], ['gauge', '总进线电表', 'M-00', 'off'], ['box', '干罐', 'V-02'], ['gauge', '供气流量', 'FT-101']]
const rpGraph = `<aside class="rp min">
  ${rpHead('layers', '这张图', '没有选中设备 · 点图上的设备改它')}
  <div class="rp-s"><h4>标题</h4><div class="in"><span>一号空压站 · 工艺流程</span></div>
    <div class="stat3" style="margin-top:10px"><div><b>13</b><span>已上图</span></div><div class="w"><b>1</b><span>未摆放</span></div><div><b>1</b><span>已隐藏</span></div></div></div>
  <div class="rp-s fade" style="flex:1;min-height:0;overflow:hidden;border-bottom:0"><h4>设备<i>点名字定位 · 点眼睛显示 / 隐藏</i></h4>
    ${DEV_ROWS.map(([i, n, t, k]) => `<div class="row ${k || ''}"><span class="th">${ic(k === 'new' ? 'plus' : i, 13)}</span><b>${n}</b>${k === 'new' ? '<span class="tip">拖到图上</span>' : `<span class="tag">${t}</span><span class="eye">${ic(k === 'off' ? 'eyeoff' : 'eye', 15)}</span>`}</div>`).join('')}</div>
  <div class="rp-f"><button class="btn outline sm" style="flex:1">${ic('phone', 14)}手机效果</button><button class="btn outline sm" style="flex:1">${ic('wand', 14)}重新自动排布</button></div>
</aside>`

// ① 主画面：没选中东西
{
  const s = edScene()
  const hint = `${ic('hand', 14)}拖设备调位置，管道自动跟着走<span style="opacity:.6">·</span>双击名字改名<span style="opacity:.6">·</span><span class="kbd">H</span>隐藏`
  html('m1-main', '简易档 · 主画面（1280）', editor('min', {}, `${stage(view(s, VM, { under: unplaced }), { hint, pct: 79 })}${rpGraph}`, 'X 612  Y 148'))
}

// ② 拖动中：对齐线、原位置虚框、管道跟着走
{
  const s = edScene()
  N(s, 'w2').y = 376
  PP(s, 'p11').pts = [[947, 276], [987, 276], [987, 376], [1020, 376]]
  const overlay = `
    <rect x="1020" y="290" width="140" height="64" rx="10" class="ghost-rect"/>
    <path d="M1020,96V424" class="guide"/><path d="M40,376H1168" class="guide"/>
    <text x="1027" y="108" class="guide-t">左对齐 · 总装车间</text><text x="600" y="369" text-anchor="middle" class="guide-t">中线对齐 · 3# 空压机</text>
    ${selBox(1090, 376, 140, 64)}${cursor(1108, 386)}${tip(1036, 420, 'X 1020 · Y 344 · 下移 54', 148)}`
  const rp = `<aside class="rp min">
    ${rpHead('building', '喷涂车间', '示意图元 · 用气车间')}
    <div class="rp-s"><h4>基本</h4>${field('名称', '喷涂车间')}${field('位号', '<span class="muted">没有位号</span>')}</div>
    <div class="rp-s"><h4>位置<i>正在拖动</i></h4>
      <div class="f2" style="grid-template-columns:1fr 1fr;gap:8px"><div class="in"><em>X</em><span class="mono">1020</span></div><div class="in focus"><em>Y</em><span class="mono">344</span></div></div>
      <p class="sub">吸附到 10 px 网格。方向键挪一格，<span class="kbd">⇧</span> + 方向键挪 1 px。</p></div>
    <div class="rp-s"><h4>在图上显示</h4><div style="display:flex;align-items:center;gap:10px;font-size:13px"><span style="flex:1">显示这个图元</span><span class="sw"></span></div></div>
    <div class="rp-s" style="border-bottom:0"><div class="note">${ic('info', 14)}<span>管道不用管：两头的设备挪到哪，管道自动重走横平竖直的线。</span></div></div>
    <div class="rp-f"><button class="btn outline sm" style="flex:1">${ic('wand', 14)}回到自动位置</button></div>
  </aside>`
  const hint = `与「总装车间」左对齐 · 与「3# 空压机」中线对齐<span style="opacity:.6">按住</span><span class="kbd">⌥</span><span style="opacity:.6">暂时不吸附</span>`
  html('m2-drag', '简易档 · 拖动设备', editor('min', { save: 'dirty' }, `${stage(view(s, VM, { overlay, under: unplaced }), { hint, pct: 79 })}${rp}`, 'X 1020  Y 344 · 正在拖动'))
}

// ③ 属性面板：改名、位号、显示 / 隐藏
{
  const s = edScene()
  N(s, 'c1').name = '1# 螺杆机'
  const overlay = `${selBox(110, 96, 120, 84)}${miniBar(53, 12, ['pencil', 'eyeoff', 'wand'])}`
  const rp = `<aside class="rp min">
    ${rpHead('drive', '1# 螺杆机', '本站设备 · 螺杆 37 kW', '设备配置')}
    <div class="rp-s"><h4>基本</h4>
      <div class="f"><label>名称</label><div class="in focus"><span>1# 螺杆机<i class="caret"></i></span></div></div>
      ${field('位号', '<span class="mono">C-01</span>')}
      <p class="sub">只改图上的显示。设备台账里仍叫「1# 空压机」。<a class="link">恢复原名</a></p></div>
    <div class="rp-s"><h4>位置</h4>
      <div class="f2" style="grid-template-columns:1fr 1fr;gap:8px"><div class="in"><em>X</em><span class="mono">50</span></div><div class="in"><em>Y</em><span class="mono">54</span></div></div></div>
    <div class="rp-s"><h4>在图上显示</h4><div style="display:flex;align-items:center;gap:10px;font-size:13px"><span style="flex:1">显示这台设备</span><span class="sw"></span></div>
      <p class="sub">关掉后进「已隐藏」，连着它的管道一起收起。不会删设备，随时能恢复。</p></div>
    <div class="rp-s" style="border-bottom:0"><h4>${ic('lock', 13)}绑点位<i>4 条 · 自动绑上的</i></h4>
      <div class="kv">${[['有功功率', '1# 电表 · 总有功功率', '30.5 kW'], ['运行状态', '1# 空压机 · 运行', '运行'], ['加载状态', '1# 空压机 · 加载', '加载'], ['排气压力', '采集模块 · AI2', '0.66 MPa']].map(([a, b, c]) => `<label>${a}</label><span class="v">${b}</span><span class="n">${c}</span>`).join('')}</div>
      <p class="sub">这一档只看不改。</p></div>
    <div class="rp-f"><button class="btn outline sm" style="flex:1">${ic('eyeoff', 14)}从图上隐藏<span class="kbd">H</span></button><button class="btn outline sm" style="flex:1">${ic('wand', 14)}回到自动位置</button></div>
  </aside>`
  html('m3-props', '简易档 · 属性面板', editor('min', { save: 'dirty' }, `${stage(view(s, VM, { overlay, under: unplaced }), { pct: 79 })}${rp}`, 'X 50  Y 54 · 已选 1 个'))
}

// ④ 冲突（409）：别人刚改过
{
  const s = edScene()
  const dlg = `<div class="ov" style="padding-top:96px"><div class="dlg cf" role="alertdialog" aria-modal="true">
    <div class="dlg-h"><h2>别人刚改过这张图</h2><p>李工在 4 分钟前保存了草稿，你这边是在那之前打开的。两份不能自动合并，选一种处理：</p></div>
    <div class="dlg-b">
      <div class="vs"><div class="me"><b>${ic('user', 15)}你的（还没保存）</b><p>5 处改动：挪了 4 台设备，1 台改名<br>从 14:21 开始改</p></div>
        <div><b>${ic('users', 15)}李工的（已保存）</b><p>3 处改动：挪了 2 台设备，隐藏 1 台<br>14:36 保存 <a class="link" style="font-size:12.5px">看看对方的 ${ic('ext', 12)}</a></p></div></div>
      <div class="opts">
        <div class="opt rec"><span class="oi">${ic('clock', 16)}</span><div><b>先不保存，继续编辑</b><span>你的改动留在这台电脑上，顶栏保持提醒，自动保存先停</span></div><button class="btn primary sm">继续编辑</button></div>
        <div class="opt"><span class="oi">${ic('download', 16)}</span><div><b>放弃我的，载入对方的</b><span>你这 5 处改动会丢掉</span></div><button class="btn outline sm">载入对方的</button></div>
        <div class="opt dg"><span class="oi">${ic('upload', 16)}</span><div><b>用我的覆盖</b><span>李工那 3 处改动会被盖掉，找不回来</span></div><button class="btn danger sm">用我的覆盖</button></div>
      </div>
    </div>
    <div class="dlg-f"><span class="sp">${ic('info', 14)} 发布过的第 7 版不受影响，客户看到的没变</span></div>
  </div></div>`
  html('m4-conflict', '冲突提示（409）', `${editor('min', { save: 'conf' }, `${stage(view(s, VM, { under: unplaced }), { pct: 79 })}${rpGraph}`, 'X 612  Y 148')}${dlg}`)
}

// ⑤ 手机 390：不加载编辑器，只读预览 + 一句话
{
  const css = `body{background:var(--bg)}
  .mtop{height:52px;display:flex;align-items:center;gap:10px;padding:0 14px;border-bottom:1px solid var(--border);position:sticky;top:0;background:var(--bg)}
  .mtop b{font-weight:500;font-size:15px;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  main{padding:16px;display:flex;flex-direction:column;gap:14px}
  .pc{padding:22px 18px 18px;text-align:center;display:flex;flex-direction:column;align-items:center;gap:8px}
  .pc .big{width:52px;height:52px;border-radius:14px;background:var(--primary-soft);color:var(--primary);display:flex;align-items:center;justify-content:center}:root[data-theme="dark"] .pc .big{color:#8fd6cb}
  .pc h1{margin:4px 0 0;font:600 18px/1.3 var(--font-serif)}.pc p{margin:0;font-size:13.5px;color:var(--muted-fg);line-height:1.6}
  .pc .acts{display:grid;grid-template-columns:1fr;gap:8px;width:100%;margin-top:8px}.pc .btn{height:42px}
  .pvh{display:flex;align-items:center;gap:8px;padding:10px 14px;border-bottom:1px solid var(--border);font-size:13px;font-weight:500}.pvh .badge{margin-left:auto}
  .pvc{padding:12px 6px 10px}`
  const body = `<header class="mtop">${ic('back', 20)}<b>华东精密 · 一号空压站</b></header>
  <main>
    <section class="card pc"><span class="big">${ic('monitor', 26)}</span><h1>编辑请用电脑打开</h1>
      <p>拖设备、改名字要用鼠标和大屏幕。<br>手机上可以看图、发布和回滚。</p>
      <div class="acts"><button class="btn primary">${ic('back', 16)}回到孪生图页签</button><button class="btn outline">${ic('copy', 16)}复制链接，到电脑上打开</button></div></section>
    <section class="card" style="overflow:hidden"><div class="pvh">${ic('eye', 15)}草稿 · 只读预览<span class="badge warn">未发布</span></div>
      <div class="pvc canvas">${render(sceneV(), { pad: [0, 0, 6, 0] })}</div></section>
  </main>`
  html('m5-phone', '手机 390 · 编辑请用电脑打开', body, css)
}

// ================= 完整档（1440 × 900：左栏 252，画布 872 × 812，右栏 316） =================
const symIcon = {
  储气罐: '<rect x="8" y="2" width="10" height="22" rx="5"/>', 过滤器: '<rect x="4" y="3" width="18" height="7" rx="2"/><rect x="8" y="10" width="10" height="14" rx="4"/>',
  总管: '<rect x="2" y="10" width="22" height="6" rx="3"/>', 分气块: '<rect x="3" y="8" width="20" height="7" rx="2"/><path d="M8 15v6M13 15v6M18 15v6"/>',
  车间: '<path d="M3 22V11l6 4v-4l6 4V5h6v17z"/>', 球阀: '<path d="M3 8v10l10-5zM23 8v10l-10-5zM13 13V6M9 6h8"/>',
  文字: '<path d="M6 6h14M13 6v15M10 21h6"/>', 区域框: '<rect x="3" y="5" width="20" height="16" rx="3" stroke-dasharray="3 2.5"/>',
}
const DEVS = [['空压机', 'drive', [['1# 空压机', 'C-01', 'c1'], ['2# 空压机', 'C-02', 'c2'], ['3# 空压机', 'C-03', 'c3']]], ['后处理', 'box', [['冷干机', 'D-01', 'd1']]], ['仪表', 'gauge', [['总管压力', 'PT-101'], ['供气流量', 'FT-101']]]]
const leftPanel = ({ sel = [], lift = '' } = {}) => `<aside class="lp">
  <div class="srch">${ic('search', 15)}<span>搜设备、位号、图元</span><span class="kbd">/</span></div>
  <div style="overflow:hidden;flex:1;min-height:0">
  <div class="lp-sec"><div class="lp-h">未摆放<i>1</i></div><div class="dev new"><span class="th">${ic('plus', 14)}</span><b>4# 空压机</b><span class="tip">拖到画布</span></div></div>
  <div class="lp-sec"><div class="lp-h">本站设备<i>6 台已上图</i></div>
    ${DEVS.map(([g, i, list]) => `<div class="muted" style="font-size:11.5px;padding:6px 8px 2px">${g}</div>${list.map(([n, t, id]) => `<div class="dev${sel.includes(id) ? ' sel' : ''}"><span class="th">${ic(i, 14)}</span><b>${n}</b><span class="tag">${t}</span><span class="on">${ic('check', 13)}</span></div>`).join('')}`).join('')}</div>
  <div class="lp-sec" style="padding-top:6px"><div class="lp-h">示意图元和标注<i>拖到画布</i></div>
    <div class="sym-grid">${Object.entries(symIcon).map(([n, p]) => `<div class="sym${n === lift ? ' lift' : ''}"><svg width="26" height="26" viewBox="0 0 26 26" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round">${p}</svg>${n}</div>`).join('')}</div></div>
  </div>
  <div class="lp-foot">${ic('eyeoff', 15)}已隐藏 1 台 · 总进线电表<a class="link" style="margin-left:auto">恢复</a></div>
</aside>`
const fullView = (x0, y0, vw) => [x0, y0, vw, Math.round((vw * 812) / 872)]
const area = `<rect x="372" y="150" width="308" height="196" rx="12" class="area"/><text x="386" y="170" class="area-t">后处理区</text>`

// ⑥ 画管道：接口显形、跟手虚线、吸到接口、介质和流向
{
  const s = edScene(), V = fullView(560, -66, 660)
  const used = [[582, 236], [614, 236], [658, 236], [708, 236], [764, 236], [811, 236], [841, 236], [933, 236], [947, 196], [1020, 150]]
  const overlay = `
    ${used.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="3" class="port used"/>`).join('')}
    <circle cx="947" cy="236" r="5" class="port"/>
    <path d="${rpath([[947, 276], [987, 276], [987, 322], [1011, 322]], 10)}" class="rubber"/>
    <path d="M962,271.5l4.5,4.5l-4.5,4.5M982.5,297l4.5,4.5l4.5,-4.5" class="dir" style="stroke:var(--tw-air-edge)"/>
    <circle cx="987" cy="276" r="4" class="bend"/><circle cx="987" cy="322" r="4" class="bend"/>
    <circle cx="947" cy="276" r="5.5" class="port src"/>
    <circle cx="1020" cy="322" r="11" class="port-ring"/><circle cx="1020" cy="322" r="5" class="port"/>
    ${tip(1004, 364, '松开即接到「喷涂车间 · 进口」', 172)}
    <g transform="translate(900,292)"><rect x="-66" y="0" width="96" height="24" rx="7" fill="var(--card)" stroke="var(--border)"/><rect x="-58" y="9" width="16" height="6" rx="3" fill="var(--tw-air)"/><text x="-37" y="16" class="tw-st">压缩空气</text><path d="M14,10l3.5,3.5l3.5,-3.5" fill="none" stroke="var(--muted-fg)" stroke-width="1.4"/></g>
    ${cursor(1013, 325)}`
  const rp = `<aside class="rp">
    ${rpHead('pipe', '新管道', '正在连接 · 还没接上终点')}
    <div class="rp-s"><h4>介质<i>记住上次选的</i></h4>
      <div class="media">${[['压缩空气', 'var(--tw-air)', 1], ['水', 'var(--m-water)'], ['冷冻水 · 供', 'var(--m-chws)'], ['冷冻水 · 回', 'var(--m-chwr)'], ['冷却水 · 供', 'var(--m-cws)'], ['冷却水 · 回', 'var(--m-cwr)']].map(([n, c, on]) => `<div class="med${on ? ' on' : ''}"><i style="background:${c}"></i>${n}</div>`).join('')}</div></div>
    <div class="rp-s"><h4>流向<i>从起点流到终点</i></h4>
      ${field('起点', '总管 · 出口 2')}${field('终点', '拖到设备的接口上…', 'empty')}
      <button class="btn outline sm" style="width:100%;margin-top:2px" disabled>${ic('swap', 14)}对调起点和终点</button></div>
    <div class="rp-s"><h4>走线</h4>
      <div class="seg" style="width:100%"><button class="on" style="flex:1;justify-content:center">自动</button><button style="flex:1;justify-content:center">L 形</button><button style="flex:1;justify-content:center">Z 形</button></div>
      <div class="note" style="margin-top:10px">${ic('info', 14)}<span>接上以后拐点可以直接拖；双击管道加一个拐点，选中拐点按 <span class="kbd">Del</span> 删掉。</span></div></div>
    <div class="rp-s" style="border-bottom:0"><div class="note">${ic('info', 14)}<span>空心圈是还能接的接口。一个接口只接一根管，要分支就从左边拖一个「分气块」或「总管」上来。</span></div></div>
    <div class="rp-f"><button class="btn outline sm" style="flex:1">取消<span class="kbd">Esc</span></button></div>
  </aside>`
  const hint = `${ic('pipe', 14)}从接口拖到另一个接口 · 松开完成<span class="kbd">Esc</span><span style="opacity:.6">取消</span>`
  html('f1-pipe', '完整档 · 画管道', editor('full', { tool: '管道', save: 'dirty' }, `${leftPanel()}${stage(view(s, V, { overlay, under: area, skipPipes: ['p11'] }), { hint, pct: 132, mini: V })}${rp}`, 'X 1013  Y 325 · 正在连管道'))
}

// ⑦ 设备库：从左栏拖一个「车间」上图
{
  const s = edScene(), V = fullView(340, -150, 880)
  s.size = [1180, 640]
  s.nodes.push({ id: 'w3', kind: 'workshop', x: 1090, y: 494, name: '用气车间 3', val: '—', unit: 'm³/min', state: 'nopoint' })
  const overlay = `
    <path d="M1020,96V548" class="guide"/>
    <g class="guide-s"><path d="M1178,182V290M1174,182h8M1174,290h8"/><path d="M1178,354V462M1174,354h8M1174,462h8"/></g>
    <text x="1186" y="240" class="guide-t">108</text><text x="1186" y="412" class="guide-t">108</text>
    ${selBox(1090, 494, 140, 64)}<circle cx="1020" cy="494" r="5" class="port"/><circle cx="947" cy="236" r="5" class="port"/>
    ${cursor(1112, 500)}${tip(752, 482, '松开放在这里 · 之后从「总管」拉一根管过来', 252)}
    <text x="700" y="118" class="note-t">干燥后露点目标 ≤ 3 ℃</text>`
  const svg = view(s, V, { overlay, under: area }).replace('data-id="w3"', 'data-id="w3" opacity=".6"')
  const rp = `<aside class="rp">
    ${rpHead('building', '车间', '示意图元 · 正在放置')}
    <div class="rp-s"><h4>基本</h4>${field('名称', '用气车间 3')}${field('位号', '<span class="muted">选填</span>')}${field('模板', '用气车间', '', ic('chevD', 14))}</div>
    <div class="rp-s"><h4>接口<i>1 个</i></h4><div class="kv" style="grid-template-columns:68px 1fr"><label>进口</label><span class="v">还没有接管</span></div></div>
    <div class="rp-s"><h4>绑点位<i>0 / 1 已绑</i></h4><div class="bind" style="margin-bottom:0"><label>用气流量<small>flow</small></label><div class="in empty"><span>选择测点（选填）</span>${ic('chevD', 14)}</div></div></div>
    <div class="rp-s" style="border-bottom:0"><div class="note">${ic('info', 14)}<span>示意图元是图上画的、设备台账里没有的东西（罐、过滤器、车间、总管）。本站设备不用加，录进台账就自动出现在「未摆放」。</span></div></div>
    <div class="rp-f"><button class="btn outline sm" style="flex:1">取消<span class="kbd">Esc</span></button></div>
  </aside>`
  const hint = `与两个车间左对齐 · 上下间距相等（108）<span style="opacity:.6">按住</span><span class="kbd">⌥</span><span style="opacity:.6">暂时不吸附</span>`
  html('f2-library', '完整档 · 设备库', editor('full', { save: 'dirty' }, `${leftPanel({ lift: '车间' })}${stage(svg, { hint, pct: 99, mini: V })}${rp}`, 'X 1020  Y 462 · 正在放置'))
}

// ⑧ 绑点位：下拉按设备分组、能搜、带当前值
{
  const s = edScene(), V = fullView(410, -66, 660)
  const overlay = `${selBox(636, 257, 52, 70)}${miniBar(580, 158, ['rotate', 'eyeoff', 'more'])}<circle cx="614" cy="236" r="3" class="port used"/><circle cx="658" cy="236" r="3" class="port used"/>`
  const rp = `<aside class="rp" style="position:relative">
    ${rpHead('box', '精密过滤', '示意图元 · 管路过滤器')}
    <div class="rp-s"><h4>基本</h4>${field('名称', '精密过滤')}${field('位号', '<span class="mono">F-02</span>')}${field('模板', '管路过滤器', '', ic('chevD', 14))}</div>
    <div class="rp-s"><h4>绑点位<i style="color:var(--warning-ink)">0 / 1 已绑 · 必绑没绑</i></h4>
      <div class="bind" style="margin-bottom:0"><label>压差 ΔP<small>dp · 必绑</small></label><div class="in focus"><span class="muted">选择测点</span>${ic('chevD', 14)}</div></div></div>
    <div class="pop" style="top:338px">
      <div class="ps">${ic('search', 14)}<b>压差<i class="caret"></i></b></div>
      <div class="po" style="color:var(--muted-fg)">${ic('xcircle', 14)}<span>解除绑定（现在没有绑）</span></div>
      <div class="pg"><span>采集模块 AI-01</span><span>当前值</span></div>
      <div class="po on">${ic('check', 14)}<span>AI3 · 精滤压差 <small>dp_f2</small></span><em>6 kPa</em></div>
      <div class="po"><i style="width:14px;flex:none"></i><span>AI1 · 前置压差 <small>dp_f1</small></span><em>8 kPa</em></div>
      <div class="pg"><span>冷干机 D-01</span><span></span></div>
      <div class="po"><i style="width:14px;flex:none"></i><span>进出口压差 <small>dp</small></span><em>12 kPa</em></div>
      <div class="pf">只列本站测点，共 3 个含「压差」· <span class="kbd">↑</span> <span class="kbd">↓</span> 选 · <span class="kbd">↵</span> 确定</div>
    </div>
    <div class="rp-s" style="border-bottom:0"><div class="note">${ic('info', 14)}<span>绑上以后图上马上显示读数；不绑，这个过滤器在图上是虚线框、写「无测点」。</span></div></div>
    <div class="rp-f"><button class="btn outline sm" style="flex:1">${ic('eyeoff', 14)}从图上隐藏</button><button class="btn outline sm" style="flex:1">${ic('wand', 14)}回到自动位置</button></div>
  </aside>`
  html('f3-bind', '完整档 · 绑点位', editor('full', {}, `${leftPanel()}${stage(view(s, V, { overlay, under: area }), { pct: 132, mini: V })}${rp}`, 'X 614  Y 226 · 已选 1 个'))
}

// ⑨ 多选对齐：框选三台空压机
{
  const s = sceneH(), V = fullView(-40, -110, 700)
  N(s, 'c2').x = 128
  PP(s, 'p2').pts = [[188, 236], [212, 236]]
  const bar = (d) => `<svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round">${d}</svg>`
  const A = ['<path d="M2 2v14"/><rect x="5" y="4" width="10" height="3.5" rx="1"/><rect x="5" y="10.5" width="6" height="3.5" rx="1"/>', '<path d="M9 2v14"/><rect x="4" y="4" width="10" height="3.5" rx="1"/><rect x="6" y="10.5" width="6" height="3.5" rx="1"/>', '<path d="M16 2v14"/><rect x="3" y="4" width="10" height="3.5" rx="1"/><rect x="7" y="10.5" width="6" height="3.5" rx="1"/>',
    '<path d="M2 2h14"/><rect x="4" y="5" width="3.5" height="10" rx="1"/><rect x="10.5" y="5" width="3.5" height="6" rx="1"/>', '<path d="M2 9h14"/><rect x="4" y="4" width="3.5" height="10" rx="1"/><rect x="10.5" y="6" width="3.5" height="6" rx="1"/>', '<path d="M2 16h14"/><rect x="4" y="3" width="3.5" height="10" rx="1"/><rect x="10.5" y="7" width="3.5" height="6" rx="1"/>']
  const overlay = `<rect x="30" y="34" width="186" height="404" rx="6" class="marq"/><path d="M50,30V442" class="guide"/>
    ${selBox(110, 96, 120, 84)}${selBox(128, 236, 120, 84)}${selBox(110, 376, 120, 84)}${tip(46, 2, '点「左对齐」后 2# 会左移 18', 168)}`
  const rp = `<aside class="rp">
    ${rpHead('layers', '已选 3 个', '1#、2#、3# 空压机')}
    <div class="rp-s"><h4>对齐<i>以最靠边的那个为准</i></h4><div class="algn">${A.map((d, i) => `<div class="${i ? '' : 'on'}">${bar(d)}</div>`).join('')}</div></div>
    <div class="rp-s"><h4>等距</h4><div class="algn" style="grid-template-columns:1fr 1fr"><div style="gap:8px;font-size:13px">${ic('distH', 16)}横向等距</div><div style="gap:8px;font-size:13px"><span style="display:inline-flex;transform:rotate(90deg)">${ic('distH', 16)}</span>纵向等距</div></div>
      <p class="sub">现在上下间距是 56、56，已经相等。</p></div>
    <div class="rp-s" style="border-bottom:0"><div class="note">${ic('info', 14)}<span>框选或按住 <span class="kbd">⇧</span> 点选。选中后整体拖动，相对位置不变；方向键一起挪。</span></div></div>
    <div class="rp-f"><button class="btn outline sm" style="flex:1">${ic('eyeoff', 14)}全部隐藏</button><button class="btn outline sm" style="flex:1">${ic('wand', 14)}全部回自动位置</button></div>
  </aside>`
  const hint = `已选 3 个<span style="opacity:.6">·</span>左对齐<span class="kbd">⌥A</span><span style="opacity:.6">·</span>整体拖动或用方向键挪`
  html('f4-multi', '完整档 · 多选对齐', editor('full', { multi: true }, `${leftPanel({ sel: ['c1', 'c2', 'c3'] })}${stage(view(s, V, { overlay }), { hint, pct: 125, mini: V })}${rp}`, '已选 3 个'))
}
console.log('editor mockups built')
