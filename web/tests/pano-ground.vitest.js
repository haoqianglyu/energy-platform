// 能源全景 1/5：程序贴图和地面图真的画了东西（假画布记账，见 pano-canvas.js）。
// ① 每种贴图都是 CanvasTexture、尺寸对、画了不止几笔；② 同一种贴图第二次取用缓存，disposeTextures 后重新画
// ③ 地面：颜色图 + 发光图两张大画布；每盏灯（含泛光灯）在发光图上都有一个光池，落在灯的位置；篮球场、车位线、车间地坪都画了
import { test, expect, beforeAll } from 'vitest'
import { installCanvas, opsOf, LOG } from './pano-canvas.js'

installCanvas()
const THREE = await import('three')
const T = await import('../src/pano/textures.js')
const { buildGround, lampPoints, GROUND, parkingSlots } = await import('../src/pano/ground.js')
const { COURT, PARKING, BUILDINGS, ROADS, SITE, edgeX } = await import('../src/pano/layout/yanmar.js')
beforeAll(() => { LOG.length = 0 })

test('程序贴图：都是画布贴图、尺寸不为 0、确实画了东西', () => {
  const all = { corrugated: T.corrugated(), pv: T.pvRoof(), roof: T.plainRoof(), win: T.windowBand(1), det: T.groundDetail(), glow: T.glow(), wash: T.wallWash(), sky: T.nightSky(), logo: T.vLogo(), text: T.textTexture('YANMAR') }
  for (const [name, v] of Object.entries(all)) {
    const texs = v instanceof THREE.Texture ? [v] : Object.values(v).filter((x) => x instanceof THREE.Texture)
    expect(texs.length, name).toBeGreaterThan(0)
    for (const [i, t] of texs.entries()) {
      expect(t, name).toBeInstanceOf(THREE.CanvasTexture)
      const { width: w, height: h } = t.image
      expect(w > 0 && h > 0, name).toBe(true)
      expect(opsOf(t.image).length, `${name} 没画东西`).toBeGreaterThan(0)   // 渐变天空、法线图一笔就能画完，所以只要求画过
    }
  }
})

test('贴图缓存：同一种取第二次是同一张；disposeTextures 之后重新画', () => {
  const a = T.pvRoof(), b = T.pvRoof()
  expect(b).toBe(a)
  T.disposeTextures()
  expect(T.pvRoof()).not.toBe(a)
})

test('地面：颜色图和发光图（4096 / 2048）；每盏灯的光池真的填到灯的位置；道路、篮球场、车位、车间地坪按各自的颜色画在各自的位置', () => {
  LOG.length = 0
  const gr = buildGround({ hi: true })
  const mesh = gr.group.children.find((m) => m.material?.map)
  const { map, emissiveMap } = mesh.material
  expect(map.image.width).toBe(4096); expect(emissiveMap.image.width).toBe(2048)
  const pxOn = (im) => (x, z) => [((x - GROUND.x0) / (GROUND.x1 - GROUND.x0)) * im.width, ((z - GROUND.z0) / (GROUND.z1 - GROUND.z0)) * im.height]
  // 某种填充（颜色字符串或渐变对象）的 fillRect 盖住了点 (x, z)（米）
  const fills = (im, fill) => opsOf(im).filter((e) => e.op === 'fillRect' && (typeof fill === 'function' ? fill(e.fill) : e.fill === fill))
  const covers = (im, fill, x, z) => { const [u, v] = pxOn(im)(x, z); return fills(im, fill).some(({ args: [a, b, w, h] }) => u >= a && u <= a + w && v >= b && v <= b + h) }
  // 光池：渐变中心在灯上，并且真的用这个渐变填过一块盖住灯的矩形
  const lamps = lampPoints()
  expect(lamps.length).toBeGreaterThan(20)
  const grads = LOG.filter((e) => e.cv === emissiveMap.image && e.op === 'radial')
  for (const p of lamps) {
    const [u, v] = pxOn(emissiveMap.image)(p.x, p.z)
    const mine = grads.filter((e) => Math.hypot(e.args[0] - u, e.args[1] - v) < 30).map((e) => e.gr)
    expect(covers(emissiveMap.image, (f) => mine.includes(f), p.x, p.z), `灯 ${p.x},${p.z} 没有光池`).toBe(true)
  }
  const mid = (r) => [(r[0] + r[1]) / 2, (r[2] + r[3]) / 2]
  for (const rd of ROADS) expect(covers(map.image, '#3b3e41', ...mid(rd)), `道路 ${rd}`).toBe(true)
  expect(covers(map.image, '#6b3a2e', COURT.rect[0] + 1, COURT.rect[2] + 1), '篮球场底色').toBe(true)
  expect(covers(map.image, '#2f5d73', ...mid(COURT.rect)), '篮球场场地').toBe(true)
  // 停车场按多边形填：先 fill 的那次路径就是布局里的多边形
  const ops = opsOf(map.image), px = pxOn(map.image)
  const filled = (fill, poly) => ops.some((e, i) => e.op === 'fill' && e.fill === fill && poly.every(([x, z], j) => { const q = ops[i - 1 - poly.length + j], [u, v] = px(x, z); return ['moveTo', 'lineTo'].includes(q?.op) && Math.hypot(q.args[0] - u, q.args[1] - v) < 1.5 }))
  expect(filled('#35383b', PARKING.poly), '停车场沥青（斜边）').toBe(true)
  expect(fills(map.image, 'rgba(235,235,225,0.85)').length, '车位线').toBe(parkingSlots().length * 2)
  const main = BUILDINGS.find((b) => b.id === 'main')
  expect(covers(map.image, '#5c6669', ...mid(main.rect)), '车间地坪').toBe(true)
  expect(fills(map.image, '#d9ad22').length, '车间黄色通道线').toBeGreaterThanOrEqual(8)
  gr.dispose()
})

test('地面：混凝土按围墙多边形裁、绿化带跟着斜', () => {
  const g = buildGround({ hi: false }), img = g.group.children[0].material.map.image, ops = opsOf(img), k = img.width / (GROUND.x1 - GROUND.x0)
  const path = (op, poly, fill) => ops.some((e, i) => e.op === op && (!fill || e.fill === fill) && poly.every(([x, z], j) => { const q = ops[i - 1 - poly.length + j]; return q?.args && Math.hypot(q.args[0] - (x - GROUND.x0) * k, q.args[1] - (z - GROUND.z0) * k) < 1.5 }))
  expect(path('fill', [[edgeX(-112), -112], [edgeX(-112) - 18, -112], [edgeX(100) - 18, 100], [edgeX(100), 100]], '#22301c'), '绿化带').toBe(true)
  expect(path('clip', SITE.poly), '混凝土裁切').toBe(true)
  g.dispose()
})
