// 实验台（st-lab-01）3D 通用低模：只放实验台需要的简单图元，不改 models3d.js（另有升级在进行）。
// 以后按真实设备一比一建模时整体替换本文件。
//
// 用法：kit = createKit(...); if (layout.models3d === 'lab') extendKitLab(kit)；之后 buildPlant(layout, kit) 照常。
// buildPlant 按 kit[d.type](size) 建模，所以这里给 kit 加新类型（regulator / vent / panel / module / gateway /
// lora_gw / plug / shelf），并把 compressor / header / sensor 换成实验台版本（小型无油机、分气块、导轨小盒）。
// size = [长 x, 宽 z, 高 y, 安装高度?]：第 4 项是离地高度（装在货架 / 墙上的小件），缺省按类型。
// 所有 geometry / material 经 kit.geo / kit.M / kit.G 登记，kit.dispose() 统一释放（同 models3d.js 的约定）。
import * as THREE from 'three'
import { PIPE_Y } from './models3d.js'

export function extendKitLab(kit) {
  const { mat, mesh, box, cyl, geo, M, G } = kit
  const std = (o) => M(new THREE.MeshStandardMaterial({ roughness: 0.75, metalness: 0.08, ...o }))
  const m = {
    red: std({ color: 0xb8322c, metalness: 0.2, roughness: 0.55 }),       // 德力西机身红
    white: std({ color: 0xe9ebec, roughness: 0.6 }),
    blue: std({ color: 0x2f6fb0, roughness: 0.55 }),
    green: std({ color: 0x2d7d4f, roughness: 0.6 }),
    board: std({ color: 0x5b636b, metalness: 0.35, roughness: 0.6 }),
    peg: std({ color: 0x6d757c, metalness: 0.3, roughness: 0.7, transparent: true, opacity: 0.55 }),
    brass: std({ color: 0xb08d3c, metalness: 0.6, roughness: 0.35 }),
    black: std({ color: 0x1d2125, roughness: 0.5 }),
  }
  const sph = geo('lab:sph', () => new THREE.SphereGeometry(0.5, 20, 14))
  const edgeCache = new Map()
  function outline(gr) {   // 主体细描边（选中时换成 selEdge）
    const out = []
    for (const o of [...gr.children]) {
      if (!o.userData.outline) continue
      const key = o.geometry.uuid
      if (!edgeCache.has(key)) edgeCache.set(key, G(new THREE.EdgesGeometry(o.geometry, 35)))
      const l = new THREE.LineSegments(edgeCache.get(key), mat.edge)
      l.position.copy(o.position); l.scale.copy(o.scale); l.rotation.copy(o.rotation)
      l.userData.isOutline = true
      gr.add(l); out.push(l)
    }
    return out
  }
  const lamp = () => M(new THREE.MeshStandardMaterial({ color: 0x6b747c, emissive: 0x6b747c, emissiveIntensity: 0.9, roughness: 0.4 }))
  const done = (gr, extra = {}) => ({ group: gr, outlines: outline(gr), ...extra })
  const at = (s, def) => (s[3] ?? def)

  /** 小型无油静音空压机：卧式 12 L 罐 + 上置电机 / 气缸 + 提手 + 轮子；出口立管升到管道高度 */
  function compressor([l, w, h] = [1.2, 0.6, 1.15]) {
    const gr = new THREE.Group()
    const r = Math.min(w, h * 0.5) * 0.42
    gr.add(mesh(cyl, m.red, { y: r + 0.08, sx: r * 2, sy: l * 0.86, sz: r * 2, rz: Math.PI / 2, outline: true }))
    for (const s of [-1, 1]) gr.add(mesh(sph, m.red, { x: s * l * 0.43, y: r + 0.08, sx: r * 2, sy: r * 2, sz: r * 2 }))
    // 电机 + 双缸（无油活塞）+ 风罩
    gr.add(mesh(cyl, mat.body, { x: -l * 0.12, y: r * 2 + 0.08 + r * 0.55, sx: r * 1.1, sy: l * 0.38, sz: r * 1.1, rz: Math.PI / 2, outline: true }))
    for (const s of [-1, 1]) gr.add(mesh(cyl, mat.steel, { x: -l * 0.12 + s * l * 0.24, y: r * 2 + 0.08 + r * 0.9, sx: r * 0.7, sy: r * 1.1, sz: r * 0.7 }))
    gr.add(mesh(box, mat.trim, { x: l * 0.25, y: r * 2 + 0.08 + r * 0.45, sx: l * 0.22, sy: r * 0.9, sz: w * 0.55 }))   // 压力开关 + 表
    gr.add(mesh(cyl, mat.gauge, { x: l * 0.25, y: r * 2 + 0.08 + r * 0.55, z: w * 0.29, sx: r * 0.55, sy: 0.02, sz: r * 0.55, rx: Math.PI / 2, shadow: false }))
    // 提手 + 轮子 + 脚垫
    gr.add(mesh(box, mat.trim, { x: -l * 0.12, y: h - 0.03, sx: l * 0.5, sy: 0.04, sz: 0.05 }))
    for (const s of [-1, 1]) gr.add(mesh(box, mat.trim, { x: -l * 0.12 + s * l * 0.24, y: h - 0.2, sx: 0.04, sy: 0.34, sz: 0.04 }))
    for (const s of [-1, 1]) gr.add(mesh(cyl, m.black, { x: -l * 0.36, y: 0.08, z: s * w * 0.32, sx: 0.16, sy: 0.05, sz: 0.16, rx: Math.PI / 2 }))
    for (const s of [-1, 1]) gr.add(mesh(box, m.black, { x: l * 0.34, y: 0.03, z: s * w * 0.28, sx: 0.08, sy: 0.06, sz: 0.08 }))
    // 出口：快插母座 → 立管到管道高度
    gr.add(mesh(cyl, m.brass, { x: l / 2 + 0.05, y: r + 0.08, sx: 0.06, sy: 0.12, sz: 0.06, rz: Math.PI / 2 }))
    gr.add(mesh(cyl, mat.pipe, { x: l / 2 + 0.12, y: (r + 0.08 + PIPE_Y) / 2, sx: 0.05, sy: PIPE_Y - r - 0.08, sz: 0.05 }))
    const strip = lamp()
    gr.add(mesh(box, strip, { x: l * 0.25, y: r * 2 + 0.08 + r * 0.95, sx: 0.1, sy: 0.03, sz: 0.03, shadow: false }))
    gr.add(kit.contactShadow(l * 1.3, w * 1.6))
    const ring = kit.statusRing(Math.max(l, w) * 0.68)
    gr.add(ring)
    return done(gr, { strip, ring, anchorY: h + 0.25, top: Math.max(h, PIPE_Y + 0.1) })
  }

  /** 调压过滤器（AFR2000）：头座 + 透明杯 + 机械压力表，挂在管道高度，立柱支撑 */
  function regulator([l, w, h] = [0.35, 0.3, 0.6]) {
    const gr = new THREE.Group()
    gr.add(mesh(box, mat.trim, { y: PIPE_Y, sx: l * 0.7, sy: h * 0.22, sz: w * 0.7, outline: true }))
    gr.add(mesh(cyl, m.white, { y: PIPE_Y - h * 0.32, sx: l * 0.5, sy: h * 0.42, sz: l * 0.5, outline: true }))
    gr.add(mesh(cyl, mat.trim, { y: PIPE_Y + h * 0.2, sx: l * 0.45, sy: h * 0.16, sz: l * 0.45 }))      // 调压旋钮
    gr.add(mesh(cyl, mat.gauge, { y: PIPE_Y + 0.02, z: w * 0.38, sx: l * 0.42, sy: 0.02, sz: l * 0.42, rx: Math.PI / 2, shadow: false }))
    gr.add(...kit.support(PIPE_Y - h * 0.53, 0, 0))
    return done(gr, { anchorY: PIPE_Y + h * 0.5, top: PIPE_Y + h * 0.35 })
  }

  /** 分气块（1 进 4 出）：铝块 + 两只压力变送器（PT-1 / PT-2，竖装）+ Y-60 机械压力表 */
  function header([l, w, h] = [0.8, 0.25, 0.3]) {
    const gr = new THREE.Group()
    gr.add(mesh(box, mat.steel, { y: PIPE_Y, sx: l, sy: h * 0.6, sz: w, outline: true }))
    for (const [x, c] of [[-l * 0.28, m.blue], [-l * 0.02, m.blue]]) {
      gr.add(mesh(cyl, mat.steel, { x, y: PIPE_Y + h * 0.45, sx: 0.06, sy: h * 0.4, sz: 0.06 }))
      gr.add(mesh(cyl, c, { x, y: PIPE_Y + h * 0.95, sx: 0.12, sy: h * 0.75, sz: 0.12, outline: true }))
    }
    gr.add(mesh(cyl, mat.steel, { x: l * 0.26, y: PIPE_Y + h * 0.45, sx: 0.05, sy: h * 0.3, sz: 0.05 }))
    gr.add(mesh(cyl, mat.trim, { x: l * 0.26, y: PIPE_Y + h * 0.85, sx: 0.2, sy: 0.06, sz: 0.2, rx: Math.PI / 2 }))
    gr.add(mesh(cyl, mat.gauge, { x: l * 0.26, y: PIPE_Y + h * 0.85, z: 0.032, sx: 0.17, sy: 0.01, sz: 0.17, rx: Math.PI / 2, shadow: false }))
    gr.add(...kit.support(PIPE_Y - h * 0.3, 0, 0))
    return done(gr, { anchorY: PIPE_Y + h * 1.6, top: PIPE_Y + h * 1.35 })
  }

  /** 球阀 + 消音器：放气口（模拟用气） */
  function vent([l] = [0.35, 0.25, 0.4]) {
    const gr = new THREE.Group()
    const v = kit.valve(0.05)
    v.position.set(-l * 0.25, PIPE_Y, 0)
    gr.add(v)
    gr.add(mesh(cyl, m.brass, { x: l * 0.2, y: PIPE_Y, sx: 0.09, sy: l * 0.4, sz: 0.09, rz: Math.PI / 2, outline: true }))
    gr.add(mesh(cyl, mat.trim, { x: l * 0.43, y: PIPE_Y, sx: 0.1, sy: 0.04, sz: 0.1, rz: Math.PI / 2 }))
    gr.add(...kit.support(PIPE_Y - 0.06, 0, 0))
    return done(gr, { anchorY: PIPE_Y + 0.35, top: PIPE_Y + 0.12 })
  }

  /** 配电箱（明装 18 回路）：箱体挂墙 + 透明窗里一排导轨电器（漏保、电表、24 V 电源、小空开） */
  function panel([l, w, h, y0] = [1.1, 0.3, 0.9]) {
    const gr = new THREE.Group()
    const y = at([l, w, h, y0], 1.7)
    gr.add(mesh(box, m.white, { y: y + h / 2, sx: l, sy: h, sz: w, outline: true }))
    gr.add(mesh(box, m.black, { y: y + h * 0.55, z: w / 2 + 0.003, sx: l * 0.86, sy: h * 0.32, sz: 0.004, shadow: false }))
    const parts = [[0.16, m.white], [0.2, m.white], [0.12, m.green], [0.18, mat.trim], [0.06, m.white], [0.06, m.white]]
    let x = -l * 0.4
    for (const [pw, pm] of parts) {   // 漏保 / 电表（DDSU666 两模）/ 24 V 电源 / 小空开 ×2
      gr.add(mesh(box, pm, { x: x + pw * l / 2, y: y + h * 0.55, z: w / 2 + 0.015, sx: pw * l * 0.9, sy: h * 0.26, sz: 0.03, shadow: false }))
      x += pw * l
    }
    gr.add(mesh(box, mat.screen, { x: -l * 0.4 + 0.16 * l + 0.1 * l, y: y + h * 0.6, z: w / 2 + 0.032, sx: 0.12 * l, sy: h * 0.06, sz: 0.004, shadow: false }))
    const strip = lamp()
    gr.add(mesh(box, strip, { y: y + h - 0.06, z: w / 2 + 0.004, sx: l * 0.3, sy: 0.025, sz: 0.004, shadow: false }))
    gr.add(mesh(box, mat.trim, { y: y / 2, x: l * 0.42, z: -w * 0.2, sx: 0.04, sy: y, sz: 0.04 }))   // 线管
    return done(gr, { strip, anchorY: y + h + 0.3, top: y + h })
  }

  /** 导轨小盒（8CH / UC100 / 温湿度）：浅色模块 + 端子 + 状态灯；装在洞洞板导轨上 */
  function railBox(s, def, color = m.white, antenna = false) {
    const [l, w, h] = s
    const y = at(s, def)
    const gr = new THREE.Group()
    gr.add(mesh(box, mat.steel, { y: y + h / 2, z: -w * 0.45, sx: l * 1.25, sy: 0.05, sz: 0.03, shadow: false }))   // DIN 导轨
    gr.add(mesh(box, color, { y: y + h / 2, sx: l, sy: h, sz: w, outline: true }))
    gr.add(mesh(box, m.green, { y: y + h * 0.9, z: w * 0.1, sx: l * 0.9, sy: h * 0.14, sz: w * 0.6, shadow: false }))   // 端子排
    const strip = lamp()
    gr.add(mesh(box, strip, { x: l * 0.3, y: y + h * 0.55, z: w / 2 + 0.003, sx: l * 0.18, sy: 0.03, sz: 0.004, shadow: false }))
    if (antenna) gr.add(mesh(cyl, m.black, { x: -l * 0.35, y: y + h + 0.18, sx: 0.025, sy: 0.36, sz: 0.025 }))
    return done(gr, { strip, anchorY: y + h + 0.3, top: y + h + (antenna ? 0.36 : 0) })
  }
  const module = (s = [0.5, 0.2, 0.35]) => railBox(s, 2.5, m.white, s[0] > 0.42)
  const sensor = (s = [0.35, 0.2, 0.35]) => railBox(s, s[3] ?? 2.5, m.white)

  /** 树莓派 5（海景房机箱）：透明顶盖 + 风扇 + 两只 USB 转 485 */
  function gateway(s = [0.4, 0.3, 0.25]) {
    const [l, w, h] = s
    const y = at(s, 1.62)
    const gr = new THREE.Group()
    gr.add(mesh(box, mat.dark, { y: y + h * 0.35, sx: l, sy: h * 0.7, sz: w, outline: true }))
    gr.add(mesh(box, std({ color: 0xa9c6d6, transparent: true, opacity: 0.35 }), { y: y + h * 0.82, sx: l * 0.98, sy: h * 0.3, sz: w * 0.98, shadow: false }))
    gr.add(mesh(cyl, mat.trim, { y: y + h * 0.75, sx: w * 0.5, sy: 0.02, sz: w * 0.5 }))
    for (const z of [-w * 0.2, w * 0.2]) gr.add(mesh(box, m.white, { x: l / 2 + 0.08, y: y + h * 0.3, z, sx: 0.16, sy: 0.05, sz: 0.07 }))
    const strip = lamp()
    gr.add(mesh(box, strip, { x: -l * 0.3, y: y + h * 0.4, z: w / 2 + 0.003, sx: 0.04, sy: 0.02, sz: 0.004, shadow: false }))
    return done(gr, { strip, anchorY: y + h + 0.3, top: y + h })
  }

  /** UG65 LoRa 网关：白色壳体 + 两根天线 */
  function lora_gw(s = [0.45, 0.3, 0.45]) {
    const [l, w, h] = s
    const y = at(s, 3.05)
    const gr = new THREE.Group()
    gr.add(mesh(kit.box, m.white, { y: y + h / 2, sx: l, sy: h, sz: w, outline: true }))
    for (const x of [-l * 0.3, l * 0.3]) gr.add(mesh(cyl, m.black, { x, y: y + h + 0.3, sx: 0.035, sy: 0.6, sz: 0.035 }))
    const strip = lamp()
    gr.add(mesh(box, strip, { y: y + h * 0.7, z: w / 2 + 0.003, sx: l * 0.4, sy: 0.025, sz: 0.004, shadow: false }))
    return done(gr, { strip, anchorY: y + h + 0.7, top: y + h + 0.6 })
  }

  /** 小米智能插座：白色方块 + 按键灯（灯带 = 通断状态色）+ 到空压机的线 */
  function plug(s = [0.3, 0.2, 0.3]) {
    const [l, w, h] = s
    const y = at(s, 0.45)
    const gr = new THREE.Group()
    gr.add(mesh(box, mat.trim, { y: y + h / 2, z: -w * 0.6, sx: l * 1.4, sy: h * 1.3, sz: 0.03 }))   // 墙插
    gr.add(mesh(kit.box, m.white, { y: y + h / 2, sx: l, sy: h, sz: w, outline: true }))
    const strip = lamp()
    gr.add(mesh(cyl, strip, { y: y + h * 0.7, z: w / 2 + 0.004, sx: 0.07, sy: 0.01, sz: 0.07, rx: Math.PI / 2, shadow: false }))
    gr.add(mesh(cyl, m.black, { x: l * 0.9, y: y / 2 + 0.02, sx: 0.025, sy: y, sz: 0.025 }))
    return done(gr, { strip, anchorY: y + h + 0.3, top: y + h })
  }

  /** 洞洞板货架（170 × 90 × 46 cm 的放大示意）：4 根立柱、3 层板、金属洞洞板背板 */
  function shelf([l, w, h] = [4.6, 1.15, 4.25]) {
    const gr = new THREE.Group()
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) gr.add(mesh(box, m.board, { x: sx * (l / 2 - 0.04), y: h / 2, z: sz * (w / 2 - 0.04), sx: 0.07, sy: h, sz: 0.07 }))
    for (const y of [0.12, 1.45, 2.95]) gr.add(mesh(box, m.board, { y, sx: l, sy: 0.05, sz: w, outline: y > 1 }))
    gr.add(mesh(box, m.peg, { y: h * 0.62, z: -w / 2 + 0.02, sx: l - 0.1, sy: h * 0.72, sz: 0.02, shadow: false }))
    return done(gr, { anchorY: h + 0.2, top: h })
  }

  Object.assign(kit, { compressor, regulator, header, vent, panel, module, sensor, gateway, lora_gw, plug, shelf })
  return kit
}
