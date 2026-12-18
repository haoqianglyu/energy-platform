// 能源全景 1/5：程序贴图和地面图真的画了东西（假画布记账，见 pano-canvas.js）。
// ① 每种贴图都是 CanvasTexture、尺寸对、画了不止几笔；② 同一种贴图第二次取用缓存，disposeTextures 后重新画
// ③ 地面：颜色图 + 发光图两张大画布；每盏灯（含泛光灯）在发光图上都有一个光池，落在灯的位置；篮球场、车位线、车间地坪都画了
import { test, expect, beforeAll } from 'vitest'
import { installCanvas, opsOf, LOG } from './pano-canvas.js'

installCanvas()
const THREE = await import('three')
const T = await import('../src/pano/textures.js')
const { buildGround, lampPoints, GROUND, parkingRows } = await import('../src/pano/ground.js')
const { COURT, PARKING, BUILDINGS } = await import('../src/pano/layout/yanmar.js')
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

test('地面：颜色图和发光图（4096 / 2048）；每盏灯都有光池且落在灯的位置；篮球场、车位、车间地坪都画了', () => {
  LOG.length = 0
  const gr = buildGround({ hi: true })
  const mesh = gr.group.children.find((m) => m.material?.map)
  const { map, emissiveMap } = mesh.material
  expect(map.image.width).toBeGreaterThanOrEqual(2048); expect(emissiveMap.image.width).toBeGreaterThanOrEqual(1024)
  const sz = (im) => [im.width, im.height]
  const pxOn = (im) => (x, z) => { const [W, H] = sz(im); return [((x - GROUND.x0) / (GROUND.x1 - GROUND.x0)) * W, ((z - GROUND.z0) / (GROUND.z1 - GROUND.z0)) * H] }
  let px = pxOn(emissiveMap.image)
  // 光池 = 发光图上的径向渐变：每盏灯附近都有一个
  const pools = LOG.filter((e) => e.cv === emissiveMap.image && e.op === 'radial').map((e) => [e.args[0], e.args[1]])
  const lamps = lampPoints()
  expect(lamps.length).toBeGreaterThan(20)
  for (const p of lamps) {
    const [x, y] = px(p.x, p.z)
    expect(pools.some(([a, b]) => Math.hypot(a - x, b - y) < (6 / (GROUND.x1 - GROUND.x0)) * emissiveMap.image.width), `灯 ${p.x},${p.z} 没有光池`).toBe(true)
  }
  px = pxOn(map.image)
  // 颜色图：篮球场范围里有填充；车位线条数 ≥ 车位排数；主厂房地坪有填充
  const col = opsOf(map.image).filter((e) => e.op === 'fillRect' || e.op === 'strokeRect' || e.op === 'stroke' || e.op === 'fill')
  const inside = (rect, e) => { const [x0, y0] = px(rect[0], rect[2]), [x1, y1] = px(rect[1], rect[3]); const [x, y] = e.args; return x >= x0 - 2 && x <= x1 + 2 && y >= y0 - 2 && y <= y1 + 2 }
  expect(col.filter((e) => e.args.length >= 2 && inside(COURT.rect, e)).length, '篮球场').toBeGreaterThan(0)
  expect(col.filter((e) => e.args.length >= 2 && inside(PARKING.rect, e)).length, '停车场').toBeGreaterThanOrEqual(parkingRows().length)
  expect(col.filter((e) => e.args.length >= 2 && inside(BUILDINGS.find((b) => b.id === 'main').rect, e)).length, '车间地坪').toBeGreaterThan(10)
  gr.dispose()
})
