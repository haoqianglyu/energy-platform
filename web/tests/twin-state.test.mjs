// node --test：数字孪生前端纯函数（状态 → 显示、管道通断、自动布局）
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { view, linkFlows, depths, layout2D, bandScale, worstAlarmDevice, fmtVal, maskStale, withGaps, trendArrow, sampleStepS, meanStepS, pipePath, devView, stText, legendMedia, STATE_VIEW } from '../src/twin/state.js'
import { seriesAggText } from '../src/ranges.js'

const layout = {
  devices: [
    { id: 'c1', type: 'compressor' }, { id: 'c2', type: 'compressor' }, { id: 'v1', type: 'tank' },
    { id: 'd1', type: 'dryer' }, { id: 'hdr', type: 'header' }, { id: 'ws', type: 'workshop' }, { id: 'cc', type: 'controller' },
  ],
  links: [['c1', 'v1'], ['c2', 'v1'], ['v1', 'd1'], ['d1', 'hdr'], ['hdr', 'ws']],
}
const P = (v, q = 'GOOD') => ({ values: [{ key: 'p', value: v, quality: q }] })

test('状态显示：形状 + 文字，不只靠颜色', () => {
  assert.equal(view({ state: 'LOAD' }).icon, 'dot')
  assert.equal(view({ state: 'UNLOAD' }).icon, 'ring')
  assert.equal(view({ state: 'UNLOAD' }).cls, 'warn')
  assert.equal(view({ state: 'OFFLINE', label: '离线（未接入）' }).label, '离线（未接入）')
  assert.equal(view({ state: 'OFFLINE' }).icon, 'unlink')
  assert.equal(view({ state: 'LOW' }).cls, 'crit')
  assert.equal(view({ state: 'HIGH' }).cls, 'warn')
  assert.equal(view({ state: 'NORMAL' }).cls, 'good')
  assert.equal(view({ state: '???' }).cls, 'unknown')
})

test('管道通断：卸载机支路断，加载机支路通；主管看供气或罐压', () => {
  const live = { devices: { c1: { delivering: true }, c2: { delivering: false }, v1: P(0.6), hdr: P(0.58) } }
  const f = linkFlows(layout, live)
  assert.equal(f.get('c1>v1'), true)
  assert.equal(f.get('c2>v1'), false)
  assert.equal(f.get('v1>d1'), true)
  // 全部卸载但罐里有压力：主管仍在给车间供气
  const f2 = linkFlows(layout, { devices: { c1: { delivering: false }, c2: { delivering: false }, v1: P(0.6) } })
  assert.equal(f2.get('c1>v1'), false)
  assert.equal(f2.get('hdr>ws'), true)
  // 离线：全断
  const f3 = linkFlows(layout, { devices: { v1: P(null, 'STALE') } })
  assert.equal([...f3.values()].some(Boolean), false)
})

test('工艺深度和 2D 自动布局', () => {
  const d = depths(layout)
  assert.equal(d.get('c1'), 0)
  assert.equal(d.get('v1'), 1)
  assert.equal(d.get('ws'), 4)
  assert.equal(d.has('cc'), false)
  for (const o of ['h', 'v']) {
    const g = layout2D(layout, o)
    assert.equal(g.nodes.size, layout.devices.length)
    assert.ok(g.w > 0 && g.h > 0)
    assert.deepEqual(g.extras, ['cc'])
    assert.ok(g.links.every((l) => l.d.startsWith('M')))
    const [c1, c2] = [g.nodes.get('c1'), g.nodes.get('c2')]
    if (o === 'h') { assert.equal(c1.x, c2.x); assert.ok(c1.y < c2.y) } else { assert.equal(c1.y, c2.y); assert.ok(c1.x < c2.x) }
  }
})

test('压力条刻度、告警设备、格式化', () => {
  const s = bandScale({ low_mpa: 0.52, high_mpa: 0.78, scale: [0.45, 0.85] })
  assert.equal(s.f(0.45), 0)
  assert.equal(s.f(0.95), 1)
  assert.ok(Math.abs(s.f(0.65) - 0.5) < 1e-9)
  const live = { devices: { c1: { alarm: { severity: 'warning' } }, v1: { alarm: { severity: 'critical' } } } }
  assert.equal(worstAlarmDevice(layout, live), 'v1')
  assert.equal(worstAlarmDevice(layout, { devices: {} }), null)
  assert.equal(fmtVal({ value: 0.61234, unit: 'MPa(G)' }), '0.612')
  assert.equal(fmtVal({ value: null }), '—')
  assert.equal(fmtVal({ value: '通' }), '通')
})

test('断连：前端按数据年龄把读数置空、状态离线、管道全断（codex 第 1 条）', () => {
  const live = { summary: { total_kw: { value: 74 }, running: 2, treatment_drop: { value: 0.04, warn: false } },
    devices: { c1: { state: 'LOAD', delivering: true, running: true, values: [{ key: 'p_kw', value: 37, quality: 'GOOD', kind: 'measured' }] },
      v1: { state: 'NORMAL', values: [{ key: 'p', value: 0.6, quality: 'GOOD', kind: 'measured' }] }, d1: { state: 'NO_POINT', values: [] } } }
  const m = maskStale(live, 21000)
  assert.equal(m.stale, true)
  assert.equal(m.devices.c1.state, 'OFFLINE')
  assert.match(m.devices.c1.label, /数据中断 21 s/)
  assert.equal(m.devices.c1.values[0].value, null)
  assert.equal(m.devices.c1.values[0].last.value, live.devices.c1.values[0].value)   // 原来的数挪到 last：侧栏写「上次 …」
  assert.equal(m.devices.d1.state, 'NO_POINT')            // 无测点设备不变
  assert.equal(m.summary.total_kw.value, null)
  assert.equal([...linkFlows(layout, m).values()].some(Boolean), false)
  assert.equal(live.devices.c1.state, 'LOAD')             // 不改原对象
})

test('曲线断点：间隔过大插 null 断开，并给出灰底区间（fable 第 1 条）', () => {
  const g = withGaps([[0, 30], [1000, 31], [9000, 0], [10000, 37], [11000, null], [12000, 38]], 3000)
  assert.deepEqual(g.data.map((x) => x[1]), [30, 31, null, 0, 37, null, 38])
  assert.deepEqual(g.gaps, [[1000, 9000], [10000, 12000]])
})

test('KPI 涨跌：最后一个完整小时 vs 前 3 小时；降是好时降显示绿', () => {
  const pts = [{ sp: 7 }, { sp: 7 }, { sp: 7 }, { sp: 6.3 }, { sp: 9 }]   // 最后一点是未满的当前小时，不算
  const a = trendArrow(pts, 'sp', true)
  assert.equal(a.dir, 'down')
  assert.equal(a.good, true)
  assert.equal(trendArrow(pts, 'sp', false).good, false)
  assert.equal(trendArrow([{ sp: 1 }], 'sp'), null)
})

test('手机：连续无测点处理设备压成一行（fable 第 9 条）', () => {
  const lay = {
    devices: [{ id: 'c1', type: 'compressor', has_points: true }, { id: 'v1', type: 'tank', has_points: true },
      { id: 'f1', type: 'filter' }, { id: 'd1', type: 'dryer' }, { id: 'f2', type: 'filter' }, { id: 'v2', type: 'tank' },
      { id: 'hdr', type: 'header', has_points: true }],
    links: [['c1', 'v1'], ['v1', 'f1'], ['f1', 'd1'], ['d1', 'f2'], ['f2', 'v2'], ['v2', 'hdr']],
  }
  const g = layout2D(lay, 'v')
  assert.equal(g.rows.length, 1)
  assert.deepEqual(g.rows[0].ids, ['f1', 'd1', 'f2', 'v2'])
  const ys = new Set(g.rows[0].ids.map((id) => g.nodes.get(id).y))
  assert.equal(ys.size, 1)
  assert.equal(layout2D(lay, 'h').rows.length, 0)          // 桌面横向不合并
})

test('sampleStepS / seriesAggText：低频测点按实际点距判断断档，高频不变', () => {
  const lora = Array.from({ length: 59 }, (_, i) => [i * 60e3, -75])
  assert.equal(sampleStepS(lora, 2), 60)
  assert.equal(withGaps(lora, 60e3 * 3).gaps.length, 0)       // 修前按 2 s × 3 判断：58 段断档，每点孤立
  assert.equal(withGaps(lora, 2e3 * 3).gaps.length, 58)
  const fast = Array.from({ length: 600 }, (_, i) => [i * 2e3, 1])
  assert.equal(sampleStepS(fast, 2), 2)
  assert.equal(sampleStepS([], 2), 2)
  assert.equal(seriesAggText(2, 2), '每 2 秒平均')
  assert.equal(seriesAggText(1, 1), '原始值（1 s）')
  assert.equal(seriesAggText(2, 60), '原始值（约 1 min 一点）')
  assert.equal(seriesAggText(2, 30), '原始值（约 30 s 一点）')
})

test('seriesAggText：冷站 4/6 s 交替点距时文字稳定，接近粒度不切换', () => {
  // 冷站约 5 s 一点、按 2 s 分桶：点距 4 / 6 交替，中位数随窗口在 4、6 间跳（修前文字来回跳）
  const mk = (first) => { const out = [[0, 1]]; for (let i = 1; i < 720; i++) out.push([out[i - 1][0] + ((i % 2) ^ first ? 4e3 : 6e3), 1]); return out }
  const a = mk(0), b = mk(1)
  assert.notEqual(sampleStepS(a, 2), sampleStepS(b, 2))       // 中位数确实在跳
  assert.equal(seriesAggText(2, meanStepS(a)), '原始值（约 5 s 一点）')
  assert.equal(seriesAggText(2, meanStepS(b)), '原始值（约 5 s 一点）')
  // 点距只比粒度略稀（2–3 s 抖动）：仍按聚合粒度标注
  assert.equal(seriesAggText(2, 3), '每 2 秒平均')
  assert.equal(seriesAggText(2, 2.6), '每 2 秒平均')
  assert.equal(seriesAggText(1, 1), '原始值（1 s）')
  // 低频：断档不拉高平均点距
  const lora = Array.from({ length: 50 }, (_, i) => [i * 60e3 + (i >= 25 ? 1200e3 : 0), -75])
  assert.equal(Math.round(meanStepS(lora)), 60)
  assert.equal(seriesAggText(2, meanStepS(lora)), '原始值（约 1 min 一点）')
  assert.equal(seriesAggText(2, 10), '原始值（约 10 s 一点）')
})

test('PR-5b 2D 状态：六种状态 st；UNKNOWN 不出英文（和后端 STATE_LABEL 同一个口径，只是显示成中文）；没有测点又没有数据的按无测点', () => {
  assert.equal(view({ state: 'UNKNOWN', label: 'UNKNOWN' }).label, '状态未知')
  assert.equal(view(null).label, '状态未知')
  assert.equal(view({ state: 'OFFLINE', label: '离线（未接入）' }).label, '离线（未接入）')
  for (const l of Object.values(STATE_VIEW).map((v) => v.label)) assert.doesNotMatch(l, /[A-Z]{3,}/)
  const st = (s) => view({ state: s }).st
  assert.deepEqual(['LOAD', 'UNLOAD', 'RUN', 'STOP', 'FAULT', 'OFFLINE', 'NO_POINT', 'UNKNOWN'].map(st), ['run', 'unload', 'run', 'stop', 'alarm', 'offline', 'nopoint', 'unknown'])   // UNKNOWN 有读数但判不出状态，单独一种形状（不是无测点）
  assert.equal(view({ state: 'UNLOAD' }).cls, 'warn')   // 3D / 侧栏的颜色不变
  assert.equal(devView({ has_points: false }, undefined).st, 'nopoint')
  assert.equal(devView({ has_points: true }, undefined).label, '状态未知')
  assert.equal(stText('运行加载'), '运行 · 加载')
  assert.equal(stText('运行卸载'), '运行 · 卸载')
  assert.equal(stText('停机'), '停机')
})

test('PR-5b 管道路径：只有横竖线段、拐角圆角、和先画的线段交叉处起小拱；端点 / 接在别的管上不起拱', () => {
  assert.equal(pipePath([[0, 0], [100, 0], [100, 50]]), 'M0,0L90,0Q100,0 100,10L100,50')
  assert.equal(pipePath([[0, 0], [100, 0]], [[[50, -20], [50, 20]]]), 'M0,0L44,0A6,6 0 0 1 56,0L100,0')
  assert.equal(pipePath([[0, 100], [0, 0]], [[[-20, 50], [20, 50]]]), 'M0,100L0,56A6,6 0 0 1 0,44L0,0')
  assert.equal(pipePath([[0, 0], [100, 0]], [[[50, -20], [50, 20], 9]]), 'M0,0L41,0A9,9 0 0 1 59,0L100,0')   // 跨过母管：拱大一点
  assert.equal(pipePath([[0, 0], [100, 0]], [[[50, 0], [50, 40]]]), 'M0,0L100,0')     // T 形接入（对方端点在本管上）
  assert.equal(pipePath([[0, 0], [100, 0]], [[[100, -20], [100, 20]]]), 'M0,0L100,0') // 本管端点接在对方上
  assert.equal(pipePath([[0, 0], [100, 0]], [[[10, 30], [90, 30]]]), 'M0,0L100,0')    // 平行不交
  // 自动排布图的连线也是圆角路径
  for (const o of ['h', 'v']) for (const l of layout2D(layout, o).links) assert.match(l.d, /^M[\d.,LQ -]+$/)
})

test('PR-5b 图例介质：自动排布图（只有压缩空气链路）只有压缩空气；坐标式图按画出来的管道介质', () => {
  assert.deepEqual(legendMedia(layout), ['air'])
  assert.deepEqual(legendMedia(null), [])
  const lay = { devices: [], links: [], topology: { pipes: [{ id: 'a', medium: 'chw_s' }, { id: 'b', medium: 'water' }, { id: 'c', medium: 'cw_r' }, { id: 'd' }] },
    view2d: { nodes: {}, pipes: { a: [], b: [], c: [] } } }   // d 没画出来，不算
  assert.deepEqual(legendMedia(lay), ['water', 'chw_s', 'cw_r'])
})
