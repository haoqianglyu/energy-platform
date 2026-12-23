// 组态孪生图 PR-10a：挂真实的 Twin3D.vue（WebGLRenderer 换成不画图的桩，其余 three 对象照建）。
// ① 旧格式转模型库失败 → 回退旧套件，不报错切 2D；新格式出错不误走旧路径
// ② 六种状态在 3D 标签、侧边栏、2D、图例四处图标和文字一致（实际组件，不是辅助函数）
// ③ 同一视口（1280 × 800）默认视角下，st-demo-01 的空压机屏上宽度不小于合并前旧套件的 90%；默认视角不是「细长站」那一档
// ④ 告警地环：严重 / 警告显示，提示级不显示；⑤ 默认视角里看得到用气车间（旧格式站、自动图）
import { describe, test, expect, vi, beforeAll, afterEach } from 'vitest'
import { h, nextTick, ref } from 'vue'
import { readFileSync } from 'node:fs'
import { mount, flushPromises } from '@vue/test-utils'

vi.mock('three', async (orig) => {
  const T = await orig()
  class WebGLRenderer {
    constructor() { this.domElement = document.createElement('canvas'); this.shadowMap = {}; this.info = { render: {} }; this.pr = 1 }
    setPixelRatio(p) { this.pr = p } getPixelRatio() { return this.pr } setSize() {} render() {} dispose() {} forceContextLoss() {}
  }
  return { ...T, WebGLRenderer }
})
const FAIL = vi.hoisted(() => ({ legacy: false, scene: false }))
vi.mock('@/twin/legacy3d.js', async (orig) => {
  const m = await orig()
  return { ...m, fromLegacy: (L) => { if (FAIL.legacy) throw new Error('转换失败（测试注入）'); return m.fromLegacy(L) } }
})
vi.mock('@/twin/scene.js', async (orig) => {
  const m = await orig()
  return { ...m, buildScene: (...a) => { if (FAIL.scene) throw new Error('建场景失败（测试注入）'); return m.buildScene(...a) } }
})
const KIT = vi.hoisted(() => ({ calls: 0 }))
vi.mock('@/twin/models3d.js', async (orig) => {
  const m = await orig()
  return { ...m, buildPlant: (...a) => { KIT.calls++; return m.buildPlant(...a) } }
})
vi.mock('@/api/client.js', async (orig) => ({ ...(await orig()), getSeries: async () => ({ series: [] }), getHistory: async () => ({ points: [] }) }))

HTMLCanvasElement.prototype.getContext = function () {
  return new Proxy({}, { get: (t, k) => (k in t ? t[k] : () => ({ addColorStop() {}, width: 0 })), set: (t, k, v) => ((t[k] = v), true) })
}
beforeAll(() => {
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get() { return this.classList?.contains('tw3') ? 1280 : 0 } })
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get() { return this.classList?.contains('tw3') ? 800 : 0 } })
})
const THREE = await import('three')
const Twin3D = (await import('@/components/twin/Twin3D.vue')).default
const TwinSidebar = (await import('@/components/twin/TwinSidebar.vue')).default
const TwinProcess2D = (await import('@/components/twin/TwinProcess2D.vue')).default
const TwinLegend = (await import('@/components/twin/TwinLegend.vue')).default
const { devView, stText } = await import('@/twin/state.js')

const read = (p) => JSON.parse(readFileSync(p, 'utf8'))
const demo = () => { const L = read('../config/twin/st-demo-01.json'); return { ...L, devices: L.devices.map((d) => ({ ...d, has_points: !!Object.keys(d.points || {}).length })) } }
const V = (key, value) => ({ key, label: key, unit: 'kW', value, quality: 'GOOD', kind: 'measured' })
test('两路以上出口：第 2 路起挨着第 1 路并排放在管尾，不落到场地前沿', async () => {
  const L = read('tests/fixtures/twin-out4.json').layout
  const { x, S } = await mount3d(L); expect(x.emitted('error')).toBeUndefined()
  const at = (name) => S.plant.devices.get(L.devices.find((d) => d.name === name).id).holder.position, a = at('A 车间'); for (const [k, m] of [['B 车间', 1.1], ['C 线', 2.2], ['D 线', 3.3]]) { expect(at(k).x).toBeCloseTo(a.x, 3); expect(at(k).y).toBeCloseTo(a.y, 3); expect(Math.abs(at(k).z - a.z)).toBeCloseTo(m, 3) }
})
test('支路上串着过滤器、车间上挂着件：第 2 路照样并排放，件跟着车间走', async () => {
  const L = read('tests/fixtures/twin-out4.json').layout, id = (n) => L.devices.find((d) => d.name === n).id, b = id('B 车间'), P = L.topology.pipes, i = P.findIndex((p) => p.pb[0] === b), f = L.devices.find((d) => d.name === '前置过滤')
  const pipe = (n, x, y) => ({ id: n, from: x.join(':'), to: y.join(':'), medium: 'air', a: x, b: y, pa: x, pb: y, kind: 'pipe' }), from = P[i].pa
  P.splice(i, 1, pipe('z1', from, ['zf', 'in']), pipe('z2', ['zf', 'out'], [b, 'a']), { ...pipe('z3', [b, 'b'], ['zo', 'in']), kind: 'direct' }); L.devices.push({ ...structuredClone(f), id: 'zf', name: '支路过滤' }, { ...structuredClone(f), id: 'zo', name: '墙上的件' })
  const { x, S } = await mount3d(L); expect(x.emitted('error')).toBeUndefined(); const at = (k) => S.plant.devices.get(k).holder.position, a = at(id('A 车间'))
  expect(at(b).x).toBeCloseTo(a.x, 3); expect(Math.abs(at(b).z - a.z)).toBeCloseTo(1.1, 3); for (const k of ['zf', 'zo']) expect([k, S.plant.issues.some((m) => m.startsWith(`${k}：没有摆放信息`))]).toEqual([k, false])
  const mid = (k) => S.plant.devices.get(k).box.getCenter(new THREE.Vector3()), B = mid(b); for (const k of ['zo','zf']) { expect(Math.abs(mid(k).z - B.z)).toBeLessThan(0.3); expect(Math.abs(mid(k).x - B.x)).toBeLessThan(2.5) }
})
test('出口并排放时，总管的标签靠进气那头；手工摆的站锚点不动', async () => {
  const L = read('tests/fixtures/twin-out4.json').layout, { S } = await mount3d(L), P = S.plant, h = P.devices.get('hdr'), port = (k) => h.holder.localToWorld(h.model.ports[k].pos.clone())
  expect(h.anchor.distanceTo(port('a'))).toBeLessThan(h.anchor.distanceTo(port('b')) * 0.4)
  const one = structuredClone(L), gone = one.devices.filter((d) => /^(B 车间|C 线|D 线)$/.test(d.name)).map((d) => d.id); one.devices = one.devices.filter((d) => !gone.includes(d.id)); one.topology.pipes = one.topology.pipes.filter((p) => !gone.includes(p.pb[0]))
  const { S: S1 } = await mount3d(one), h1 = S1.plant.devices.get('hdr'), p1 = (k) => h1.holder.localToWorld(h1.model.ports[k].pos.clone()); expect(h1.anchor.distanceTo(p1('a')) / h1.anchor.distanceTo(p1('b'))).toBeCloseTo(1, 1)   // 只有一路：照旧在中间
})
test('镜头点名的没接数据的设备照出标签；自动摆的站标签少盖自己那台，手工摆的不变', async () => {
  const L = read('tests/fixtures/twin-out4.json').layout, { S } = await mount3d(L), id = L.devices.find((d) => d.name === '前置过滤').id, lb = S.labels.get(id), run = () => window.__twin3d.layoutLabels()
  run(); expect(lb.idle).toBe(true); expect(lb.el.style.display).toBe('none')
  S.shotTargets = new Set([id]); S.shotCompact = false; run(); expect(lb.el.style.display).toBe(''); S.shotTargets = null
  const cover = (derived) => { S.derived = derived; let sum = 0; for (const [k, x] of S.labels) {   // 一次只留一个标签，免得互相挤
      for (const y of S.labels.values()) y.idle = y !== x; run(); Object.assign(x, { lastCand: null, w: 150, h: 26 }); run(); const m = x.el.style.transform.match(/translate\((-?\d+)px, ?(-?\d+)px\)/), b = S.plant.devices.get(k).box; if (x.el.style.display === 'none' || !m || S.plant.devices.get(k).d.type === 'workshop') continue
      const xs = [], ys = []; for (const X of [b.min.x, b.max.x]) for (const Y of [b.min.y, b.max.y]) for (const Z of [b.min.z, b.max.z]) { const v = new THREE.Vector3(X, Y, Z).project(S.camera); xs.push((v.x + 1) / 2 * S.W); ys.push((1 - v.y) / 2 * S.H) }
      sum += Math.max(0, Math.min(+m[1] + x.w, Math.max(...xs)) - Math.max(+m[1], Math.min(...xs))) * Math.max(0, Math.min(+m[2] + x.h, Math.max(...ys)) - Math.max(+m[2], Math.min(...ys))) } return sum }
  const was = cover(false), now = cover(true); expect(was).toBeGreaterThan(0); expect(now).toBeLessThan(was)
  const { S: H } = await mount3d(read('../config/twin/st-chiller-01.json')); expect(H.derived).toBe(false)   // 手工摆的站不走避让那一段
})
test('没点「对」的读数：流程图、手机清单、3D（看板和展示模式同一套组件）都不出猜的数，按没接数据画', async () => {
  const L = demo(), off = (d) => (d.id === 'v1' || d.id === 'hdr' ? { ...d, points: {}, has_points: false } : d), G = { src: 'rule', conf: 'mid', why: '按测点名称猜的', ref: 'ai8:x1', value: 0.987 }
  const layout = { ...L, devices: L.devices.map(off), review: { 'bind:v1.p': G, 'bind:hdr.p': G }, starter: { template: 'air' } }, live = { devices: { ...LIVE.devices, v1: { state: 'NO_POINT', values: [] }, hdr: { state: 'NO_POINT', values: [] } } }   // 就算标记漏到前端，也没有地方会画
  const TwinList = (await import('@/components/twin/TwinList.vue')).default, seen = []
  for (const [C, x] of [[TwinProcess2D, { orient: 'h' }], [TwinProcess2D, { orient: 'v' }], [TwinList, {}]]) { const m = mount(C, { props: { layout, live, ...x } }); w.push(m); seen.push(m.text()) }
  const { S } = await mount3d(layout, live); window.__twin3d.layoutLabels(); for (const id of ['v1', 'hdr']) { expect(S.labels.get(id).idle).toBe(true); expect(S.labels.get(id).el.style.display).toBe('none') }
  seen.push([...S.labels.values()].map((l) => l.el.textContent).join(' ')); expect(seen).toHaveLength(4); for (const t of seen) { expect(t).toContain('30'); expect(t).not.toMatch(/0\.98|0\.99|猜的|待核对|ai8/) }
})
test('管接头：3D 里是一小段三通，不挂标签、点不中', async () => {
  const L = demo(); L.devices.push({ id: 'jt', type: 'joint', template: 'pipe.merge', name: '汇流接头', model: { type: 'pipeTee', params: { dn: 50, branchDn: 50 } }, ports: ['a', 'b', 'branch'], points: {} })
  const { x, S } = await mount3d(L); expect(x.emitted('error')).toBeUndefined()
  expect(S.plant.devices.has('jt')).toBe(true); expect(S.labels.has('jt')).toBe(false); expect(S.labels.has('c1')).toBe(true)
  expect(S.pick.some((o) => o.userData.id === 'jt')).toBe(false); expect(S.pick.some((o) => o.userData.id === 'c1')).toBe(true)
})
// 六种状态：运行 / 故障（告警）/ 停机 / 离线 / 状态未知（hdr 有测点但没有实时数据）/ 无测点（f1）
const LIVE = { devices: { c1: { state: 'LOAD', values: [V('kw', 30)] }, c2: { state: 'FAULT', values: [V('kw', 0)] }, c3: { state: 'STOP', values: [V('kw', 0)] }, v1: { state: 'OFFLINE', values: [] } } }
const CAT = { run: '运行', unload: '卸载', stop: '停机', alarm: '告警', offline: '离线', nopoint: '无测点', unknown: '状态未知' }   // 图例的类别文字
const WANT = { c1: 'run', c2: 'alarm', c3: 'stop', v1: 'offline', hdr: 'unknown', f1: 'nopoint' }

// 盒子 8 个角投影到 NDC，都在 [-1, 1] 以内 = 整个在画内
const inFrame = (S, b) => [b.min.x, b.max.x].every((x) => [b.min.y, b.max.y].every((y) => [b.min.z, b.max.z].every((z) => {
  const v = new THREE.Vector3(x, y, z).project(S.camera)
  return Math.abs(v.x) <= 1 && Math.abs(v.y) <= 1
})))
const workshopInView = (S, name) => {
  const ws = [...S.plant.devices.values()].find((x) => x.d.type === 'workshop')
  const a = ws.anchor.clone().project(S.camera)
  expect(Math.abs(a.x) <= 0.95 && Math.abs(a.y) <= 0.95, `${name}：用气车间标签锚点 NDC ${a.x.toFixed(2)}, ${a.y.toFixed(2)}`).toBe(true)
  const wall = S.plant.root.children.find((o) => o.userData.id === ws.d.id && o.geometry?.type === 'BoxGeometry')
  expect(wall, `${name}：车间墙`).toBeTruthy()
  expect(inFrame(S, new THREE.Box3().setFromObject(wall)), `${name}：车间墙整块在画内`).toBe(true)
}

let w = []
afterEach(() => { w.forEach((x) => x.unmount()); w = []; FAIL.legacy = FAIL.scene = false; KIT.calls = 0; vi.restoreAllMocks() })
async function mount3d(layout, live = LIVE, extra = {}) {
  const x = mount(Twin3D, { props: { layout, live, theme: 'warm', ...extra }, attachTo: document.body })
  w.push(x)
  await flushPromises()
  return { x, S: window.__twin3d.S }
}

test('旧格式转模型库失败：回退旧套件（buildPlant），不 emit error，留一条警告；新格式出错照常 emit error、不走旧路径', async () => {
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
  FAIL.legacy = true
  const { x, S } = await mount3d(demo())
  expect(x.emitted('error')).toBeUndefined()
  expect(KIT.calls).toBe(1)
  expect(S.v2).toBe(false)
  expect(S.plant.devices.has('c1')).toBe(true)
  expect(S.labels.size).toBeGreaterThan(0)
  expect(S.lib).toBeNull()                                        // 没有残留的模型库场景
  expect(S.scene.children.filter((o) => o.name === 'site')).toEqual([])
  expect(warn.mock.calls.some((c) => String(c[0]).includes('旧格式转模型库失败'))).toBe(true)

  FAIL.legacy = false; FAIL.scene = true
  const auto = read('../docs/platform-plan/组态孪生图-3D效果图/src/data/auto-air.json').layout
  const y = await mount3d(auto, { devices: {} })
  expect(y.x.emitted('error')).toBeTruthy()
  expect(KIT.calls).toBe(1)                                       // 新格式没有走旧套件
})

// F4c（#238 Codex 第 1 轮必须修 1）：手写 / 旧版本的压力带缺数时，3D 照常出图，只是不出压力刻度牌和罐压分镜说明
describe('储气罐压力带缺数：3D 不报错，只少刻度牌', () => {
  const FULL = { low_mpa: 0.5, load_mpa: 0.6, unload_mpa: 0.7, high_mpa: 0.8 }
  const BAD = [['缺加载', { low_mpa: 0.5, unload_mpa: 0.7, high_mpa: 0.8 }], ['不是数', { ...FULL, high_mpa: '0.8' }], ['空的', {}]]
  const plant = (band) => { const L = demo(); Object.assign(L.devices.find((d) => d.id === 'v1'), { band, has_points: true, points: { p: 'x:p' } }); return L }
  const live = { devices: { ...LIVE.devices, v1: { state: 'MEASURED', label: '实测', values: [{ key: 'p', label: '压力', unit: 'MPa(G)', value: 0.65, quality: 'GOOD', kind: 'measured' }] } } }
  test.each([['旧套件回退', true], ['模型库场景', false]])('%s', async (_, old) => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    FAIL.legacy = old
    const ok = await mount3d(plant(FULL), live)
    expect(ok.S.v2).toBe(!old); expect(ok.S.tanks.map((t) => t.id)).toEqual(['v1'])
    for (const [name, band] of BAD) {
      const { x, S } = await mount3d(plant(band), live)
      expect(x.emitted('error'), name).toBeUndefined()
      expect(S.v2, name).toBe(!old); expect(S.tanks, name).toEqual([])
      expect([...S.plant.devices.keys()].sort(), name).toEqual([...ok.S.plant.devices.keys()].sort())
      expect(S.labels.get('v1').el.textContent, name).toContain('0.65')   // 罐压读数照常在标签上
    }
  })
  test('罐压分镜：压力带完整时说明写罐压，缺数时空着，切过去不报错', async () => {
    const shots = (band) => { const L = read('../docs/platform-plan/组态孪生图-3D效果图/src/data/auto-air.json').layout, t = L.devices.find((d) => d.type === 'tank')
      Object.assign(t, { band, has_points: true, points: { p: 'x:p' } }); L.scene = { ...L.scene, shots: [{ id: 'tank', targets: [t.id], caption: 'tank' }] }; return [L, t.id] }
    const cap = async (band) => { const [L, id] = shots(band), { x, S } = await mount3d(L, { devices: { [id]: live.devices.v1 } }), s = S.shotList.find((q) => q.name === 'tank')
      expect(s).toBeTruthy(); s.run(); const c = s.caption(); await flushPromises(); expect(x.emitted('error')).toBeUndefined(); return c }
    expect(await cap(FULL)).toMatch(/0\.6/)
    for (const [name, band] of BAD) expect(await cap(band), name).not.toMatch(/undefined|NaN|0\.6/)
  })
})

// F4（#232 Codex 第 1 轮必须修 2）：过滤器压差、车间流量绑上以后，3D 标签和侧边栏都要有读数；没读到时都要写明原因
describe('过滤器、车间绑了点：3D 标签和侧边栏', () => {
  const BIND = { f1: ['dp', '压差', 'kPa', 6, '6.0'], ws: ['flow', '用气流量', 'm³/h', 120, '120.0'] }
  const CASES = [['MEASURED', '实测', 'GOOD', 'meas'], ['FAULT', '断线', 'BAD_OPEN', 'alarm', '断线'], ['FAULT', '超量程', 'BAD_OVER', 'alarm', '超量程'],
    ['UNKNOWN', '数据质量差', 'UNCERTAIN', 'unknown', '不确定'], ['OFFLINE', '离线', 'STALE', 'offline', '超时'], ['OFFLINE', '离线（未接入）', 'PENDING', 'offline', '未接入']]
  test.each(CASES)('%s %s %s', async (state, label, quality, st, qual) => {
    const layout = demo(), devices = {}
    for (const d of layout.devices) {
      const b = BIND[d.id]
      if (!b) continue
      Object.assign(d, { points: { [b[0]]: 'x:y' }, has_points: true })
      devices[d.id] = { state, label: quality === 'BAD_OPEN' ? `${b[1]} 断线` : label, values: [{ key: b[0], label: b[1], unit: b[2], value: quality === 'GOOD' ? b[3] : null, quality, kind: 'measured' }] }
    }
    const { S } = await mount3d(layout, { devices })
    for (const [id, b] of Object.entries(BIND)) {
      const el = S.labels.get(id).el, dev = layout.devices.find((d) => d.id === id)
      const sb = mount(TwinSidebar, { props: { dev, d: devices[id] } }); w.push(sb)
      expect(el.querySelector('.tw-ic').classList.contains(`st-${st}`), id).toBe(true)
      expect(sb.find('.tws-state').text(), id).toContain(devices[id].label)
      if (quality === 'GOOD') { for (const t of [el.textContent, sb.text()]) { expect(t, id).toContain(b[4]); expect(t, id).toContain(b[2]) } } else {
        expect(el.querySelector('.tw3-st')?.textContent, id).toBe(devices[id].label)
        expect(el.querySelector('.tw3-v .num').textContent, id).toBe('—')
        expect(sb.text(), id).toContain(qual); expect(sb.text(), id).not.toContain(quality)
      }
    }
  })
  test.each(['BAD_OPEN', 'BAD_OVER'])('没绑点的站：别的设备侧边栏画面不变，%s 照旧写原码（#232 Codex 第 2 轮必须修 1）', (quality) => {
    for (const type of ['sensor', 'tank', 'header', 'panel', 'module']) {
      const dev = { id: 'x', type, name: 'x', has_points: true, points: { p: { point: 'a:b' } } }, d = { state: 'FAULT', label: '故障', values: [{ key: 'p', label: '压力', unit: 'MPa(G)', value: null, quality, kind: 'measured' }] }
      const sb = mount(TwinSidebar, { props: { dev, d } }); w.push(sb)
      expect(sb.text(), type).toContain(quality); expect(sb.text(), type).not.toMatch(/断线|超量程/)
    }
  })
  test('车间没绑点：3D 标签只有名称一行，不加状态字', async () => {
    const layout = demo(), { S } = await mount3d(layout)
    expect(S.labels.get('ws').el.querySelector('.tw3-b')).toBeNull()
  })
})

test('六种状态在 3D 标签、侧边栏、2D、图例四处：图标形状（StateIcon 的 st-*）和文字一致', async () => {
  const layout = demo()
  const { S } = await mount3d(layout)
  const p2 = mount(TwinProcess2D, { props: { layout, live: LIVE, orient: 'h' } }); w.push(p2)
  const lg2 = mount(TwinLegend, { props: { layout } }); w.push(lg2)
  const lg3 = mount(TwinLegend, { props: { layout, is3d: true } }); w.push(lg3)            // 看板 ProcessCard / 展示页 Display 在 3D 时都传 is3d
  expect(lg3.findAll('[data-st]').map((x) => x.attributes('data-st'))).toEqual(Object.keys(CAT))
  for (const [id, st] of Object.entries(WANT)) {
    const dev = layout.devices.find((d) => d.id === id), d = LIVE.devices[id]
    const text = stText(devView(dev, d).label)
    expect(devView(dev, d).st, id).toBe(st)
    // 3D 标签（实际 DOM）
    const el = S.labels.get(id).el
    expect(el.querySelector('.tw-ic').classList.contains(`st-${st}`), `3D ${id}`).toBe(true)
    expect(el.textContent, `3D ${id}`).toContain(text)
    // 侧边栏
    const sb = mount(TwinSidebar, { props: { dev, d } }); w.push(sb)
    expect(sb.find('.tws-state .tw-ic').classes(), `侧栏 ${id}`).toContain(`st-${st}`)
    expect(sb.find('.tws-state').text(), `侧栏 ${id}`).toContain(text)
    // 2D 图元
    const node = p2.find(`[data-id="${id}"]`)
    if (st === 'nopoint') expect(node.find('rect.tw-tile').classes(), `2D ${id}`).toContain('dashed')   // 没接数据的不逐个写状态：虚线框，图例里说一次
    else expect(node.find('.tw-ic').classes(), `2D ${id}`).toContain(`st-${st}`)
    expect(node.text().replace(/加载|卸载/, '运行 · $&') + node.attributes('aria-label'), `2D ${id}`).toContain(text)
    // 图例（3D 和 2D 两种挂法）：同一个图标形状、同一套类别文字；图形和 3D 标签里的那个一模一样
    const shape = (e) => e.innerHTML.replace(/<!--.*?-->/g, '').replace(/\s+/g, ' ').trim()
    for (const [k, lg] of [['3D', lg3], ['2D', lg2]]) {
      if (st === 'offline' && k === '2D') { expect(lg.find('[data-st="offline"]').text()).toBe('断数'); continue }   // 2D 图上写「断数」
      if (st === 'unknown' && k === '2D') continue   // 图例只在图上出现时才写（twin-states 有用例）
      if (st === 'nopoint' && k === '2D') { expect(lg.find('[data-st="nopoint"] .twl-dash').exists()).toBe(true); expect(lg.find('[data-st="nopoint"]').text()).toBe('未接数据'); continue }
      const it = lg.find(`[data-st="${st}"]`)
      expect(it.find('.tw-ic').classes(), `图例${k} ${st}`).toContain(`st-${st}`)
      expect(it.element.lastChild.textContent, `图例${k} ${st}`).toBe(CAT[st])
      expect(shape(it.find('.tw-ic').element), `图例${k} ${st} 图形`).toBe(shape(el.querySelector('.tw-ic')))
    }
  }
})

// T5：3D 标签写名字，不写位号；没接数据的默认不出标签，点了、有告警才出
test('3D 标签：名字在前、不出位号；没接数据的设备默认不出标签', async () => {
  const layout = demo(); layout.devices = layout.devices.map((d) => (d.id === 'c1' ? { ...d, name: '1# 空压机', tag: 'C-01' } : d.id === 'f1' ? { ...d, name: '前置过滤器', tag: 'F-01' } : d))
  const { S, x } = await mount3d(layout), at = (id) => S.labels.get(id)
  expect(at('c1').el.textContent).toMatch(/^1# 空压机30\.0kW/); expect(at('c1').el.textContent).not.toContain('C-01')
  expect(at('f1').el.textContent).toContain('前置过滤器'); expect(at('f1').el.textContent).not.toContain('F-01')
  expect(at('c1').idle).toBe(false); expect(at('f1').idle).toBe(true); expect(at('v1').idle).toBe(false)   // v1 断数：标签照出
  const seen = (id) => at(id).el.style.display !== 'none'
  await x.setProps({ selected: null }); window.__twin3d.layoutLabels(); expect(seen('f1')).toBe(false)
  await x.setProps({ selected: 'f1' }); window.__twin3d.layoutLabels(); expect(at('f1').el.style.display).toBe('')
})

test('3D 标签：只绑了功率、没绑运行信号的照写读数；没接数据但有告警的照出；估算的数前加 ≈', async () => {
  const layout = demo(); layout.devices = layout.devices.map((d) => (d.id === 'f1' ? { ...d, has_points: true } : d))
  const { S, x } = await mount3d(layout), at = (id) => S.labels.get(id), set = async (f1) => { await x.setProps({ live: { devices: { ...LIVE.devices, f1 } } }); window.__twin3d.layoutLabels() }
  await set({ state: 'NO_POINT', values: [V('p_kw', 11.2)] }); expect(at('f1').idle).toBe(false); expect(at('f1').el.textContent).toContain('11.2')
  await set({ state: 'NO_POINT', values: [{ ...V('p_kw', 11.2), kind: 'estimated' }] }); expect(at('f1').el.textContent).toContain('≈11.2')
  await set({ state: 'NO_POINT', values: [] }); expect(at('f1').idle).toBe(true); expect(at('f1').el.style.display).toBe('none')
  at('f1').alarm = true; window.__twin3d.layoutLabels(); expect(at('f1').el.style.display).toBe('')
})
test('st-demo-01 默认视角：不是细长站那一档；1280 × 800 下空压机屏上宽度 ≥ 合并前旧套件的 90%', async () => {
  const width = (S, id) => {
    const b = S.plant.devices.get(id).box, v = new THREE.Vector3()
    let x0 = Infinity, x1 = -Infinity
    for (const x of [b.min.x, b.max.x]) for (const y of [b.min.y, b.max.y]) for (const z of [b.min.z, b.max.z]) {
      v.set(x, y, z).project(S.camera)
      x0 = Math.min(x0, v.x); x1 = Math.max(x1, v.x)
    }
    return ((x1 - x0) / 2) * 1280
  }
  const { S } = await mount3d(demo())
  expect(S.v2).toBe(true)
  expect(S.long).toBe(false)
  const now = ['c1', 'c2', 'c3'].map((id) => width(S, id))
  workshopInView(S, 'st-demo-01')                                // 工艺终点在全景里（第 2 轮 Opus 建议 1），且没为它把整站缩小（下面 90%）
  w.forEach((x) => x.unmount()); w = []
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  FAIL.legacy = true                                            // 同一视口下的旧套件（合并前的样子）
  const { S: O } = await mount3d(demo())
  expect(O.v2).toBe(false)
  const before = ['c1', 'c2', 'c3'].map((id) => width(O, id))
  now.forEach((v, i) => expect(v, `c${i + 1}：现在 ${v.toFixed(0)} px，合并前 ${before[i].toFixed(0)} px`).toBeGreaterThanOrEqual(before[i] * 0.9))
})

test('旧格式站 st-demo-02 / 03 和自动图的默认视角里，看得到「用气车间」（标签锚点和车间墙都在画内）', async () => {
  for (const f of ['../config/twin/st-demo-02.json', '../config/twin/st-demo-03.json', '../docs/platform-plan/组态孪生图-3D效果图/src/data/auto-air.json']) {
    const L = read(f).layout || read(f)
    const { S } = await mount3d({ ...L, devices: L.devices.map((d) => ({ ...d, has_points: d.has_points ?? !!Object.keys(d.points || {}).length })) }, { devices: {} })
    expect(S.derived, f).toBe(true)
    workshopInView(S, f)
    w.forEach((x) => x.unmount()); w = []
  }
})

test('告警地环：严重 / 警告的落地设备脚下显示对应颜色的地环，提示级和没告警的不显示', async () => {
  const live = { devices: { ...LIVE.devices, c2: { ...LIVE.devices.c2, alarm: { severity: 'critical', title: '排气温度高' } },
    c3: { ...LIVE.devices.c3, alarm: { severity: 'warning', title: '保养到期' } }, v1: { ...LIVE.devices.v1, alarm: { severity: 'info', title: '提示' } } } }
  const { S } = await mount3d(demo(), live)
  expect(S.rings.get('c2').visible).toBe(true)
  expect(S.rings.get('c2').material).toBe(S.ringMats.critical)
  expect(S.rings.get('c3').visible).toBe(true)
  expect(S.rings.get('c3').material).toBe(S.ringMats.warning)
  expect(S.rings.get('v1').visible).toBe(false)                   // 提示级不画地环
  expect(S.rings.get('c1').visible).toBe(false)                   // 没告警
  expect(S.ringMats.critical.color.equals(S.colors.crit)).toBe(true)
})

test('预设视角按钮：总览 / 俯视 / 正面 + 空压机组 / 后处理 + 回到默认；点了镜头换方向，拖动后不再高亮', async () => {
  const { x, S } = await mount3d(demo(), LIVE, { views: true })
  const btns = x.findAll('[data-testid=tw3-views] button')
  expect(btns.map((b) => b.text()).slice(0, 5)).toEqual(['总览', '俯视', '正面', '空压机组', '后处理'])
  expect(x.find('[data-testid=tw3-views] [aria-label=回到默认视角]').exists()).toBe(true)
  await btns[1].trigger('click')
  expect(btns[1].attributes('aria-pressed')).toBe('true')
  const f = S.fly
  expect(f).toBeTruthy()
  const d = f.pos.clone().sub(f.target).normalize()
  expect(d.y).toBeGreaterThan(0.95)                                // 俯视
  await x.find('[aria-label=回到默认视角]').trigger('click')
  expect(btns[0].attributes('aria-pressed')).toBe('true')
  const y = mount(Twin3D, { props: { layout: demo(), live: LIVE, theme: 'warm' } }); w.push(y)
  expect(y.find('[data-testid=tw3-views]').exists()).toBe(false)   // 展示模式不给
})

test('点着分区时画框变宽变窄：还对着这个分区；场景重建后高亮和镜头一起回总览，旧的飞行作废；选着设备时点分区先取消选中再飞过去', async () => {
  const { x, S } = await mount3d(demo(), LIVE, { views: true }), b = (t) => x.findAll('[data-testid=tw3-views] button').find((e) => e.text() === t)
  const ids = demo().devices.filter((d) => d.type === 'compressor').map((d) => d.id)
  const near = (p) => { const c = new THREE.Box3(); for (const id of ids) c.union(S.plant.devices.get(id).box); return p.distanceTo(c.getCenter(new THREE.Vector3())) < 0.5 }
  await b('空压机组').trigger('click'); expect(near(S.fly.target)).toBe(true)
  viewport(1000, 700)
  try { window.__twin3d.resize(); await nextTick(); expect(near(S.controls.target)).toBe(true); expect(S.fly).toBeFalsy(); expect(b('空压机组').attributes('aria-pressed')).toBe('true') } finally { viewport(1280, 800) }
  await b('空压机组').trigger('click'); expect(S.fly).toBeTruthy()
  await x.setProps({ layout: demo() }); await nextTick()
  expect(b('总览').attributes('aria-pressed')).toBe('true'); expect(S.fly).toBeFalsy(); expect(near(S.controls.target)).toBe(false)
  await x.setProps({ selected: 'v1' }); await nextTick(); await b('空压机组').trigger('click')
  expect(x.emitted('select').at(-1)).toEqual([null]); await x.setProps({ selected: null }); await nextTick()
  expect(near(S.fly.target)).toBe(true); expect(b('空压机组').attributes('aria-pressed')).toBe('true')
})

test('点了总览还在飞时画框变了：直接到位，不再飞回旧目标；宽画框点着俯视缩窄（没有这个按钮了）：回总览并高亮', async () => {
  const { x, S } = await mount3d(demo(), LIVE, { views: true }), b = (t) => x.findAll('[data-testid=tw3-views] button').find((e) => e.text() === t)
  // 镜头真的在当前画框的总览上：记下现在的位置，再点一次「总览」，飞行目标就是该在的地方
  const atHome = async () => { const p = S.camera.position.clone(), t = S.controls.target.clone(); await b('总览').trigger('click'); expect(S.fly.pos.distanceTo(p)).toBeLessThan(1e-3); expect(S.fly.target.distanceTo(t)).toBeLessThan(1e-3) }
  await b('俯视').trigger('click'); await b('总览').trigger('click'); expect(S.fly).toBeTruthy()
  viewport(1000, 700)
  try {
    window.__twin3d.resize(); await nextTick(); expect(S.fly).toBeFalsy()
    const home = S.camera.position.clone(); await atHome(); await b('俯视').trigger('click'); window.__twin3d.resize(); await nextTick(); expect(S.camera.position.distanceTo(home)).toBeGreaterThan(1); expect(b('俯视').attributes('aria-pressed')).toBe('true')
    viewport(390, 700); window.__twin3d.resize(); await nextTick(); expect(b('俯视')).toBeUndefined(); expect(b('总览').attributes('aria-pressed')).toBe('true'); expect(S.fly).toBeFalsy(); await atHome()
    S.controls.dispatchEvent({ type: 'start' }); await nextTick(); expect(b('总览').attributes('aria-pressed')).toBe('false')   // 手动拖过
    viewport(420, 700); window.__twin3d.resize(); await nextTick(); expect(b('总览').attributes('aria-pressed')).toBe('true'); await atHome()
  } finally { viewport(1280, 800) }
})

test('手机：视角条通栏，只有总览和分区；区域框当视角，镜头对准框里的设备', async () => {
  viewport(390, 700)
  try {
    const L = demo(), dev = L.devices.filter((d) => d.type === 'compressor').slice(0, 2)
    L.view2d = { ...(L.view2d || {}), nodes: Object.fromEntries(L.devices.map((d, i) => [d.id, [dev.includes(d) ? 100 + 50 * dev.indexOf(d) : 2000 + 150 * i, 100]])), areas: [{ rect: [0, 0, 300, 200], label: '机房' }] }
    const { x, S } = await mount3d(L, LIVE, { views: true })
    const bar = x.find('[data-testid=tw3-views]'), btns = bar.findAll('button')
    expect(btns.map((b) => b.text())).toEqual(['总览', '机房']); expect(bar.classes()).toContain('tw3-vnarrow')
    await btns[1].trigger('click')
    expect(btns[1].attributes('aria-pressed')).toBe('true')
    const c = new THREE.Box3(); for (const d of dev) c.union(S.plant.devices.get(d.id).box)
    expect(S.fly.target.distanceTo(c.getCenter(new THREE.Vector3()))).toBeLessThan(c.getSize(new THREE.Vector3()).length() / 2)
  } finally { viewport(1280, 800) }
})

test('手机低档：标签最多 8 个、都是紧凑卡片（不出名称）、字不小于 12 px 的样式类；阴影关；太卡（4 s 平均 > 45 ms）退回 2D', async () => {
  const many = demo()
  const q = { tier: 'low', pixelRatio: 1.5, shadows: false, fps: 30, labels: 8 }
  const { x, S } = await mount3d(many, LIVE, { quality: q })
  expect(x.find('.tw3').classes()).toContain('tw3-low')
  expect(S.renderer.shadowMap.enabled).toBe(false)
  expect(S.lib.mat.edge.visible).toBe(false)
  // 走一帧标签布局
  const shown = () => [...S.labels.values()].filter((l) => l.el.style.display !== 'none')
  S.perf.warmUntil = 0
  for (let i = 0; i < 3; i++) await new Promise((r) => setTimeout(r, 40))
  expect(shown().length).toBeLessThanOrEqual(8)
  for (const l of shown()) if (!l.alarm && !l.part) expect(l.el.classList.contains('tw3-compact'), l.x.d.id).toBe(true)
  // 太卡：连续 4 s 平均 50 ms
  let slow = false
  for (let i = 0; i < 100 && !slow; i++) slow = window.__twin3d.watchSlow(0.05)
  expect(slow).toBe(true)
  expect(x.emitted('slow')?.[0]?.[0]).toBeGreaterThan(45)
})

test('手机低档不太卡（30 帧 = 33 ms）不退回', async () => {
  await mount3d(demo(), LIVE, { quality: { tier: 'low', pixelRatio: 1.5, shadows: false, fps: 30, labels: 8 } })
  window.__twin3d.S.perf.warmUntil = 0
  let slow = false
  for (let i = 0; i < 300; i++) slow = slow || window.__twin3d.watchSlow(0.034)
  expect(slow).toBe(false)
})

test('系统「减少动态效果」：流向 / 风扇不动；点视角按钮镜头直接到位不飞', async () => {
  const mm = window.matchMedia
  window.matchMedia = (q) => ({ matches: /reduced-motion/.test(q), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  try {
    const { S } = await mount3d(demo(), LIVE, { views: true })
    expect(S.reduced).toBe(true)
    expect(S.lib.motion).toBe(false)
    const p0 = S.camera.position.clone()
    window.__twin3d.pickView('top')
    expect(S.fly).toBeFalsy()
    expect(S.camera.position.distanceTo(p0)).toBeGreaterThan(0.01)
  } finally { window.matchMedia = mm }
})

test('建场景后 3 s 内（shader 编译）再慢的帧也不算卡，不退回 2D', async () => {
  const { x, S } = await mount3d(demo(), LIVE, { quality: { tier: 'low', pixelRatio: 1.5, shadows: false, fps: 30, labels: 8 } })
  S.perf.warmUntil = performance.now() + 60000
  let slow = false
  for (let i = 0; i < 100; i++) slow = slow || window.__twin3d.watchSlow(0.2)
  expect(slow).toBe(false)
  expect(x.emitted('slow')).toBeFalsy()
})

test('阴影图按需重画：读数刷新、状态不变时不重画；有设备状态变了才重画（预算：画阴影那一帧只在建场景 / 换主题 / 状态变化时出现）', async () => {
  const { x, S } = await mount3d(demo())
  const sm = S.renderer.shadowMap
  expect(sm.autoUpdate).toBe(false)
  sm.needsUpdate = false
  for (let i = 0; i < 3; i++) {
    await x.setProps({ live: { devices: { ...LIVE.devices, c1: { state: 'LOAD', values: [V('kw', 30 + i)] } } } })
    await flushPromises()
    expect(sm.needsUpdate, `第 ${i + 1} 次刷新`).toBe(false)
  }
  await x.setProps({ live: { devices: { ...LIVE.devices, c1: { state: 'STOP', values: [V('kw', 0)] } } } })
  await flushPromises()
  expect(sm.needsUpdate).toBe(true)
})

// 取色（#192）：颜色变量从画布容器上取。看板 token 在根上 → 和原来（只读根）一样；管理平台只在 .twin-host 容器内补 token（根上没有或不同）→ 取容器内的
describe('3D 取色：看板读根上的 token 不变，管理平台读 .twin-host 容器内的', () => {
  const VARS = ['--st-good', '--st-warn', '--st-crit', '--st-off', '--st-info', '--ink-2', '--sel', '--q-flow', '--tw-air']
  const ROOT = { '--st-good': '#102030', '--st-warn': '#203040', '--st-crit': '#304050', '--st-off': '#405060', '--st-info': '#506070', '--ink-2': '#607080', '--sel': '#708090', '--q-flow': '#8090a0', '--tw-air': '#90a0b0' }
  const HOST = Object.fromEntries(VARS.map((k, i) => [k, `#a${i}b${i}c${i}`]))
  const pick = (C) => [C.good, C.warn, C.crit, C.off, C.info, C.neutral, C.sel].map((c) => '#' + c.getHexString()).concat([C.flow, C.air])
  const order = ['--st-good', '--st-warn', '--st-crit', '--st-off', '--st-info', '--ink-2', '--sel', '--q-flow', '--tw-air']
  afterEach(() => { VARS.forEach((k) => document.documentElement.style.removeProperty(k)) })
  test.each(['warm', 'dark', 'light'])('看板（token 在根上，主题 %s）：取根上的值', async (theme) => {
    VARS.forEach((k) => document.documentElement.style.setProperty(k, ROOT[k]))
    const { S } = await mount3d(demo(), LIVE, { theme })
    expect(pick(S.colors)).toEqual(order.map((k) => ROOT[k]))
  })
  test('管理平台（token 只在 .twin-host 容器内，根上是别的值）：取容器内的', async () => {
    VARS.forEach((k) => document.documentElement.style.setProperty(k, ROOT[k]))
    const box = document.createElement('div'); box.className = 'twin-host'
    VARS.forEach((k) => box.style.setProperty(k, HOST[k])); document.body.append(box)
    // jsdom 的 getComputedStyle 不做自定义属性继承：按浏览器的规则补上（自己没有就往上找父元素，到根为止）
    const real = window.getComputedStyle
    vi.spyOn(window, 'getComputedStyle').mockImplementation((el, ...r) => {
      const cs = real(el, ...r)
      return new Proxy(cs, { get: (t, k) => (k === 'getPropertyValue' ? (n) => { if (!n.startsWith('--')) return t.getPropertyValue(n); for (let e = el; e; e = e.parentElement) { const v = e.style?.getPropertyValue(n); if (v) return v } return '' } : Reflect.get(t, k)) })
    })
    const x = mount({ render: () => h(Twin3D, { layout: demo(), live: LIVE, theme: 'warm' }) }, { attachTo: box }); w.push(x)
    await flushPromises()
    expect(pick(window.__twin3d.S.colors)).toEqual(order.map((k) => HOST[k]))
    box.remove()
  })
  // 换主题：看板 / 管理平台都是先换 token（根上的 data-theme / 容器的类）再换 theme prop，3D 跟着 build() 重新取色
  const DARK = Object.fromEntries(VARS.map((k, i) => [k, `#0${i}1${i}2${i}`]))
  const mockCascade = () => {   // jsdom 不做自定义属性继承：按浏览器规则补上（自己没有就往上找父元素）
    const real = window.getComputedStyle
    vi.spyOn(window, 'getComputedStyle').mockImplementation((el, ...r) => {
      const cs = real(el, ...r)
      return new Proxy(cs, { get: (t, k) => (k === 'getPropertyValue' ? (n) => { if (!n.startsWith('--')) return t.getPropertyValue(n); for (let e = el; e; e = e.parentElement) { const v = e.style?.getPropertyValue(n); if (v) return v } return '' } : Reflect.get(t, k)) })
    })
  }
  test('看板换主题（暖 → 深 → 浅）：根上 token 换了，3D 取到新值', async () => {
    VARS.forEach((k) => document.documentElement.style.setProperty(k, ROOT[k]))
    const { x, S } = await mount3d(demo(), LIVE, { theme: 'warm' })
    expect(pick(S.colors)).toEqual(order.map((k) => ROOT[k]))
    VARS.forEach((k) => document.documentElement.style.setProperty(k, DARK[k]))
    await x.setProps({ theme: 'dark' }); await flushPromises()
    expect(pick(window.__twin3d.S.colors)).toEqual(order.map((k) => DARK[k]))
    VARS.forEach((k) => document.documentElement.style.setProperty(k, ROOT[k]))
    await x.setProps({ theme: 'light' }); await flushPromises()
    expect(pick(window.__twin3d.S.colors)).toEqual(order.map((k) => ROOT[k]))
  })
  test('管理平台换主题：.twin-host 容器内的 token 换了，3D 取到新值（根上的不管）', async () => {
    mockCascade()
    VARS.forEach((k) => document.documentElement.style.setProperty(k, ROOT[k]))
    const box = document.createElement('div'); box.className = 'twin-host'
    VARS.forEach((k) => box.style.setProperty(k, HOST[k])); document.body.append(box)
    const theme = ref('warm')
    const x = mount({ render: () => h(Twin3D, { layout: demo(), live: LIVE, theme: theme.value }) }, { attachTo: box }); w.push(x)
    await flushPromises()
    expect(pick(window.__twin3d.S.colors)).toEqual(order.map((k) => HOST[k]))
    VARS.forEach((k) => box.style.setProperty(k, DARK[k])); theme.value = 'dark'; await flushPromises()
    expect(pick(window.__twin3d.S.colors)).toEqual(order.map((k) => DARK[k]))
    box.remove()
  })
  test('根和容器都没有：用内置默认色（和原来一样）', async () => {
    const { S } = await mount3d(demo())
    expect(pick(S.colors)).toEqual(['#0ca30c', '#fab219', '#d03b3b', '#6b747c', '#8d98a5', '#a3abb3', '#ffffff', '#1a9e93', '#3aa7bf'])
  })
})

// 看板总览卡片的 3D 画框约 1310 × 460（电脑 1440 宽）、管理平台编辑器 3D 预览约 1440 × 750
const viewport = (W, H) => {
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get() { return this.classList?.contains('tw3') ? W : 0 } })
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get() { return this.classList?.contains('tw3') ? H : 0 } })
}
test('细长站放进宽画框（看板卡片 1310 × 460）：全景改从正面斜看，不斜成对角线；用气车间墙整块在画内（Fable 12-12 评审）', async () => {
  const L = read('tests/fixtures/twin-long-site.json')
  viewport(1310, 460)
  const { S } = await mount3d(L, { devices: {} }).finally(() => viewport(1280, 800))
  expect(S.v2).toBe(true); expect(S.derived).toBe(true)
  expect(S.long).toBe(true)                                     // 站形仍是细长站（手机竖屏照旧从一端看）
  const dir = S.camera.position.clone().sub(S.controls.target).normalize()
  const want = new THREE.Vector3(0.55, 1.15, 1).normalize()      // DIR_DERIVED：正面斜看
  expect(dir.angleTo(want), `全景方向 ${dir.toArray().map((v) => v.toFixed(2))}`).toBeLessThan(0.05)
  workshopInView(S, '细长站')
})

// 默认镜头不变的范围（#193 Codex 第 1 轮）：宽站任何画框、细长站竖屏和「收益不到 10%」的画框，镜头位置 / 目标和合并前（1294a54）逐位一致。
// 基线是在合并前那一版上用同一 fixture、同一画框跑出来的
const camAt = (S) => [...S.camera.position.toArray(), ...S.controls.target.toArray()].map((v) => +v.toFixed(3))
const BEFORE = {
  'demo 1280×800': [8.21, 15.064, 11.802, 1.719, 1.492, 0],
  'demo 1440×750': [7.218, 12.989, 9.998, 1.719, 1.492, 0],
  'demo 390×700': [18.391, 24.832, 6.335, 1.719, 1.492, 0],
  'long 390×700': [11.898, 14.813, 3.687, 2.196, 1.23, 0],
  'long 1280×800': [9.595, 10.108, 4.587, 2.196, 1.23, 0],
}
test.each(Object.keys(BEFORE))('默认镜头和合并前一致：%s（宽站 / 竖屏 / 细长站换方向收益不到 10%）', async (k) => {
  const [site, size] = k.split(' '), [W, H] = size.split('×').map(Number)
  viewport(W, H)
  const { S } = await mount3d(site === 'demo' ? demo() : read('tests/fixtures/twin-long-site.json'), { devices: {} }).finally(() => viewport(1280, 800))
  expect(S.homeWall).toBe(false)
  camAt(S).forEach((v, i) => expect(v, `${k} 第 ${i} 位`).toBeCloseTo(BEFORE[k][i], 2))
})

// homeWall 只在「这一次取景换了方向」时为真：同一个实例上 宽 → 竖屏 → 宽 → 不够 10% 的画框 → 手写 home → 换宽站，每一步都重新算，不留旧值
test('细长站换方向的状态不残留：竖屏、收益不够、手写 home、换站都清掉 homeWall，取景跟着变', async () => {
  const L = read('tests/fixtures/twin-long-site.json')
  const dirOf = (S) => S.camera.position.clone().sub(S.controls.target).normalize()
  const FRONT = new THREE.Vector3(0.55, 1.15, 1).normalize(), END = new THREE.Vector3(1, 1.2, 0.62).normalize()
  const step = async (W, H) => { viewport(W, H); window.__twin3d.resize(); await flushPromises() }
  viewport(1310, 460)
  const { x, S } = await mount3d(L, { devices: {} })
  try {
    expect(S.homeWall).toBe(true); expect(dirOf(S).angleTo(FRONT)).toBeLessThan(0.05)
    await step(390, 700)                                             // 竖屏：专门的竖屏方向，不连墙
    expect(S.homeWall).toBe(false)
    camAt(S).forEach((v, i) => expect(v, `竖屏第 ${i} 位`).toBeCloseTo(BEFORE['long 390×700'][i], 2))   // 和直接竖屏打开一样
    await step(1440, 750)                                            // 回到宽画框：再换一次
    expect(S.homeWall).toBe(true); expect(dirOf(S).angleTo(FRONT)).toBeLessThan(0.05)
    workshopInView(S, '细长站 1440 × 750')
    await step(1280, 800)                                            // 收益不到 10%：照旧从一端看
    expect(S.homeWall).toBe(false); expect(dirOf(S).angleTo(END)).toBeLessThan(0.05)
    await step(1310, 460)
    expect(S.homeWall).toBe(true)
    await x.setProps({ layout: { ...L, scene: { ...L.scene, shots: [{ id: 'home', dir: [-0.45, 0.72, 1] }] } } }); await flushPromises()
    expect(S.homeWall).toBe(false)                                   // 手写 home 方向优先，不连墙
    expect(dirOf(S).angleTo(new THREE.Vector3(-0.45, 0.72, 1).normalize())).toBeLessThan(0.05)
    await x.setProps({ layout: demo() }); await flushPromises()
    expect(S.homeWall).toBe(false); expect(S.long).toBe(false)       // 换成宽站
  } finally { viewport(1280, 800) }
})

// 带视角条（views）时的默认镜头和 view offset 也和合并前（1294a54）逐位一致：手机低档画质（视角条避让 58 px）、电脑高档（50 px）（Codex #193 第 2 轮）
const LOWQ = { tier: 'low', pixelRatio: 1.5, shadows: false, fps: 30, labels: 8 }
const BEFORE_VIEWS = {
  'long 390×700 low': [11.898, 14.813, 3.687, 2.196, 1.23, 0, 27.969, 47.284],
  'demo 390×700 low': [18.391, 24.832, 6.335, 1.719, 1.492, 0, -23.482, 37.601],
  'demo 1280×800 high': [8.21, 15.064, 11.802, 1.719, 1.492, 0, 11.992, 1.229],
  'long 1280×800 high': [10.012, 10.609, 4.846, 2.196, 1.23, 0, 83.853, 56.581],
}
test.each(Object.keys(BEFORE_VIEWS))('带视角条的默认镜头和合并前一致：%s', async (k) => {
  const [site, size, tier] = k.split(' '), [W, H] = size.split('×').map(Number)
  viewport(W, H)
  const { S } = await mount3d(site === 'demo' ? demo() : read('tests/fixtures/twin-long-site.json'), { devices: {} }, { views: true, ...(tier === 'low' ? { quality: LOWQ } : {}) }).finally(() => viewport(1280, 800))
  expect(S.homeWall).toBe(false)
  const got = [...camAt(S), +S.offset.x.toFixed(3), +S.offset.y.toFixed(3)]
  got.forEach((v, i) => expect(v, `${k} 第 ${i} 位`).toBeCloseTo(BEFORE_VIEWS[k][i], 2))
})
