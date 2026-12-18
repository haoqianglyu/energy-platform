// 程序生成的贴图（canvas 画，不下载任何素材）：压型钢板墙、光伏屋面、窗带、地面细节噪声、光斑、夜空。
import * as THREE from 'three'

export function canvas(w, h, draw) {
  const cv = document.createElement('canvas')
  cv.width = w; cv.height = h
  const g = cv.getContext('2d')
  if (g) draw(g, w, h)
  return cv
}
export function tex(cv, { srgb = true, repeat = true, aniso = 8 } = {}) {
  const t = new THREE.CanvasTexture(cv)
  if (srgb) t.colorSpace = THREE.SRGBColorSpace
  if (repeat) t.wrapS = t.wrapT = THREE.RepeatWrapping
  t.anisotropy = aniso
  return t
}

// 可复现的伪随机（固定种子：同一份布局每次画出来一样）
export function rng(seed = 1) {
  let s = seed >>> 0
  return () => { s = (s + 0x6d2b79f5) >>> 0; let t = s; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296 }
}

/** 由灰度高度图生成法线贴图（canvas → canvas） */
function normalFrom(src, strength = 2) {
  const w = src.width, h = src.height, sg = src.getContext('2d'), d = sg.getImageData(0, 0, w, h).data
  return canvas(w, h, (g) => {
    const out = g.createImageData(w, h), o = out.data
    const H = (x, y) => d[(((y + h) % h) * w + ((x + w) % w)) * 4] / 255
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const dx = (H(x + 1, y) - H(x - 1, y)) * strength, dy = (H(x, y + 1) - H(x, y - 1)) * strength
      const l = Math.hypot(dx, dy, 1), i = (y * w + x) * 4
      o[i] = (-dx / l * 0.5 + 0.5) * 255; o[i + 1] = (dy / l * 0.5 + 0.5) * 255; o[i + 2] = (1 / l * 0.5 + 0.5) * 255; o[i + 3] = 255
    }
    g.putImageData(out, 0, 0)
  })
}

const cache = new Map()
const once = (k, f) => { if (!cache.has(k)) cache.set(k, f()); return cache.get(k) }
export function disposeTextures() { for (const v of cache.values()) for (const t of Object.values(v)) t?.dispose?.(); cache.clear() }

/** 压型钢板（竖向波纹）。一张贴图 = 4 m 宽 × 4 m 高；墙面 UV 按米 / 4 */
export function corrugated(base = '#c3c8cc') {
  return once('corr' + base, () => {
    const W = 512, ribs = 16 // 4 m 里 16 条肋，间距 0.25 m
    const hcv = canvas(W, 64, (g) => {
      for (let x = 0; x < W; x++) {
        const p = (x / W) * ribs % 1, v = p < 0.18 ? 1 : p < 0.3 ? 1 - (p - 0.18) / 0.12 : p > 0.88 ? (p - 0.88) / 0.12 : 0
        g.fillStyle = `rgb(${v * 255},${v * 255},${v * 255})`; g.fillRect(x, 0, 1, 64)
      }
    })
    const r = rng(7)
    const col = canvas(W, W, (g) => {
      g.fillStyle = base; g.fillRect(0, 0, W, W)
      for (let x = 0; x < W; x++) {
        const p = (x / W) * ribs % 1, sh = p < 0.18 ? 0.06 : p < 0.3 ? -0.05 : 0
        g.fillStyle = sh > 0 ? `rgba(255,255,255,${sh})` : `rgba(0,0,0,${-sh})`; g.fillRect(x, 0, 1, W)
      }
      // 雨痕、轻微脏污（上浅下深）
      const gr = g.createLinearGradient(0, 0, 0, W); gr.addColorStop(0, 'rgba(0,0,0,0)'); gr.addColorStop(1, 'rgba(40,40,30,0.10)'); g.fillStyle = gr; g.fillRect(0, 0, W, W)
      for (let i = 0; i < 60; i++) { g.fillStyle = `rgba(60,60,55,${0.02 + r() * 0.04})`; g.fillRect(r() * W, r() * W * 0.3, 1 + r() * 2, 40 + r() * 200) }
    })
    const nrm = normalFrom(canvas(W, 64, (g) => g.drawImage(hcv, 0, 0)), 6)
    const map = tex(col), normalMap = tex(nrm, { srgb: false })
    return { map, normalMap }
  })
}

/** 屋面：光伏阵列。一张贴图 = 20 m × 20 m（一组阵列 + 检修通道）。lit：夜里白天都一样，光伏不发光 */
export function pvRoof() {
  return once('pv', () => {
    const S = 1024, px = S / 20, r = rng(3)
    const col = canvas(S, S, (g) => {
      g.fillStyle = '#8e959b'; g.fillRect(0, 0, S, S) // 灰色屋面
      // 板 1.0 × 2.0 m，横排 8 块一组，组间 0.8 m 通道
      for (let gz = 0; gz < 2; gz++) for (let gx = 0; gx < 2; gx++) {
        const ox = gx * 10 * px + 0.4 * px, oz = gz * 10 * px + 0.5 * px
        for (let i = 0; i < 9; i++) for (let j = 0; j < 4; j++) {
          const x = ox + i * 1.03 * px, y = oz + j * 2.15 * px
          const t = 0.85 + r() * 0.25
          g.fillStyle = `rgb(${24 * t},${34 * t},${56 * t})`; g.fillRect(x, y, px * 1.0, px * 2.08)
          g.strokeStyle = 'rgba(160,175,190,0.55)'; g.lineWidth = 1.2; g.strokeRect(x + 0.5, y + 0.5, px * 1.0 - 1, px * 2.08 - 1)
          g.strokeStyle = 'rgba(90,110,140,0.35)'; g.lineWidth = 0.6
          for (let k = 1; k < 6; k++) { g.beginPath(); g.moveTo(x, y + k * px * 2.08 / 6); g.lineTo(x + px, y + k * px * 2.08 / 6); g.stroke() }
        }
      }
    })
    const rough = canvas(256, 256, (g) => {
      g.fillStyle = '#c8c8c8'; g.fillRect(0, 0, 256, 256)
      const k = 256 / 20
      for (let gz = 0; gz < 2; gz++) for (let gx = 0; gx < 2; gx++) for (let i = 0; i < 9; i++) for (let j = 0; j < 4; j++) {
        g.fillStyle = '#383838'; g.fillRect(gx * 10 * k + 0.4 * k + i * 1.03 * k, gz * 10 * k + 0.5 * k + j * 2.15 * k, k, 2.08 * k)
      }
    })
    return { map: tex(col), roughnessMap: tex(rough, { srgb: false }) }
  })
}

/** 普通金属屋面（不铺光伏）：顺坡的细肋。一张 = 8 m × 8 m */
export function plainRoof(base = '#9ba1a6') {
  return once('roof' + base, () => {
    const S = 256, r = rng(11)
    const col = canvas(S, S, (g) => {
      g.fillStyle = base; g.fillRect(0, 0, S, S)
      for (let i = 0; i < 32; i++) { g.fillStyle = 'rgba(255,255,255,0.07)'; g.fillRect(i * 8, 0, 2, S); g.fillStyle = 'rgba(0,0,0,0.06)'; g.fillRect(i * 8 + 2, 0, 1, S) }
      for (let i = 0; i < 40; i++) { g.fillStyle = `rgba(40,40,40,${r() * 0.05})`; g.beginPath(); g.ellipse(r() * S, r() * S, 10 + r() * 40, 6 + r() * 20, 0, 0, Math.PI * 2); g.fill() }
    })
    return { map: tex(col) }
  })
}

/** 窗带：一张 = 12 m 宽 × 1 窗高。lit 比例决定亮窗多少（夜里有的窗亮有的暗）。返回 { map, emissiveMap } */
export function windowBand(seed = 1, lit = 0.75, warm = true) {
  return once(`win${seed}_${lit}_${warm}`, () => {
    const W = 512, H = 48, panes = 16, r = rng(seed), pw = W / panes
    const on = Array.from({ length: panes }, () => r() < lit)
    const map = canvas(W, H, (g) => {
      g.fillStyle = '#6b737a'; g.fillRect(0, 0, W, H) // 窗框
      for (let i = 0; i < panes; i++) {
        const gr = g.createLinearGradient(0, 0, 0, H); gr.addColorStop(0, '#5d6d7c'); gr.addColorStop(1, '#3a4652') // 暗窗：玻璃反一点天光
        g.fillStyle = gr; g.fillRect(i * pw + 3, 4, pw - 6, H - 8)
      }
    })
    const em = canvas(W, H, (g) => {
      g.fillStyle = '#000'; g.fillRect(0, 0, W, H)
      for (let i = 0; i < panes; i++) {
        if (!on[i]) continue
        const k = 0.7 + r() * 0.3
        g.fillStyle = warm ? `rgb(${255 * k},${226 * k},${178 * k})` : `rgb(${215 * k},${232 * k},${255 * k})`
        g.fillRect(i * pw + 3, 4, pw - 6, H - 8)
        g.fillStyle = 'rgba(0,0,0,0.25)'; g.fillRect(i * pw + 3, H * 0.55, pw - 6, 2) // 窗横档
      }
    })
    return { map: tex(map), emissiveMap: tex(em) }
  })
}

/** 地面细节（第二套 UV，按米平铺）：沥青 / 混凝土的颗粒感，做 bumpMap 和 roughnessMap 用 */
export function groundDetail() {
  return once('gdet', () => {
    const S = 512, r = rng(5)
    const cv = canvas(S, S, (g) => {
      g.fillStyle = '#808080'; g.fillRect(0, 0, S, S)
      for (let i = 0; i < 26000; i++) { const v = 100 + r() * 70 | 0; g.fillStyle = `rgba(${v},${v},${v},0.5)`; g.fillRect(r() * S, r() * S, 1 + r() * 1.5, 1 + r() * 1.5) }
      for (let i = 0; i < 30; i++) { g.strokeStyle = `rgba(40,40,40,${0.15 + r() * 0.2})`; g.lineWidth = 0.6; g.beginPath(); let x = r() * S, y = r() * S; g.moveTo(x, y); for (let k = 0; k < 8; k++) { x += (r() - 0.5) * 30; y += (r() - 0.5) * 30; g.lineTo(x, y) } g.stroke() }
    })
    const t = tex(cv, { srgb: false }); t.channel = 1
    return { bump: t }
  })
}

/** 径向光斑（地面灯光池、灯头光晕用） */
export function glow(color = '255,214,160', soft = 2) {
  return once('glow' + color + soft, () => {
    const S = 128
    const cv = canvas(S, S, (g) => {
      const gr = g.createRadialGradient(S / 2, S / 2, 0, S / 2, S / 2, S / 2)
      gr.addColorStop(0, `rgba(${color},1)`); gr.addColorStop(0.25, `rgba(${color},${0.55 / soft * 2})`); gr.addColorStop(0.6, `rgba(${color},${0.16 / soft * 2})`); gr.addColorStop(1, `rgba(${color},0)`)
      g.fillStyle = gr; g.fillRect(0, 0, S, S)
    })
    return { map: tex(cv, { repeat: false }) }
  })
}

/** 墙面投光（从下往上的扇形光） */
export function wallWash() {
  return once('wash', () => {
    const W = 128, H = 256
    const cv = canvas(W, H, (g) => {
      const gr = g.createRadialGradient(0, 0, 0, 0, 0, H * 0.95)
      gr.addColorStop(0, 'rgba(255,226,190,0.9)'); gr.addColorStop(0.35, 'rgba(255,220,180,0.35)'); gr.addColorStop(1, 'rgba(255,220,180,0)')
      g.translate(W / 2, H); g.scale(W / 2 / H, 1); g.fillStyle = gr; g.fillRect(-H, -H, H * 2, H) // 压成竖椭圆：左右边上也淡到没有，墙上看不出方块
    })
    return { map: tex(cv, { repeat: false }) }
  })
}

/** 车间内墙：压型板竖纹，下面被车间灯照亮、往上暗下去（一张贴图正好一面墙高） */
export function innerWall() {
  return once('inner', () => ({ map: tex(canvas(128, 256, (g) => {
    const gr = g.createLinearGradient(0, 0, 0, 256); gr.addColorStop(0, '#4c5359'); gr.addColorStop(0.45, '#79828a'); gr.addColorStop(0.85, '#aab2b6'); gr.addColorStop(1, '#80888c')
    g.fillStyle = gr; g.fillRect(0, 0, 128, 256); g.fillStyle = 'rgba(0,0,0,0.12)'; for (let x = 0; x < 128; x += 8) g.fillRect(x, 0, 2, 256)
  })) })).map
}

/** 夜空：上深蓝、地平线带一点城市光污染的暖灰 */
export function nightSky() {
  return once('sky', () => {
    const cv = canvas(4, 512, (g, w, h) => {
      const gr = g.createLinearGradient(0, 0, 0, h)
      gr.addColorStop(0, '#070a12'); gr.addColorStop(0.3, '#0b0f18'); gr.addColorStop(0.44, '#1a1d26'); gr.addColorStop(0.49, '#3b2f2a'); gr.addColorStop(0.505, '#2c2a2c'); gr.addColorStop(1, '#1f2329')
      g.fillStyle = gr; g.fillRect(0, 0, w, h)
    })
    const t = tex(cv, { repeat: false }); t.mapping = THREE.EquirectangularReflectionMapping
    return { map: t }
  })
}

/** 画文字的贴图（招牌、地面字） */
export function textTexture(text, { color = '#fff', bg = null, px = 96, weight = 800, font = '"Arial Black","PingFang SC",sans-serif', pad = 12, italic = false } = {}) {
  const f = `${italic ? 'italic ' : ''}${weight} ${px}px ${font}`
  const m = canvas(8, 8, (g) => { g.font = f }).getContext('2d')
  m.font = f
  const w = Math.ceil(m.measureText(text).width) + pad * 2, h = Math.ceil(px * 1.25) + pad
  const cv = canvas(w, h, (g) => {
    if (bg) { g.fillStyle = bg; g.fillRect(0, 0, w, h) }
    g.font = f; g.fillStyle = color; g.textBaseline = 'middle'; g.fillText(text, pad, h / 2)
  })
  return { tex: tex(cv, { repeat: false }), aspect: w / h }
}

/** 虚构的红色 V 字标（不用任何真实商标） */
export function vLogo() {
  return once('vlogo', () => {
    const S = 256
    const cv = canvas(S, S * 0.6, (g, w, h) => {
      g.fillStyle = '#d0131b'
      // 两片斜翼组成的 V，中间留缝
      g.beginPath(); g.moveTo(w * 0.04, h * 0.12); g.lineTo(w * 0.36, h * 0.12); g.lineTo(w * 0.5, h * 0.62); g.lineTo(w * 0.46, h * 0.9); g.closePath(); g.fill()
      g.beginPath(); g.moveTo(w * 0.96, h * 0.12); g.lineTo(w * 0.64, h * 0.12); g.lineTo(w * 0.5, h * 0.62); g.lineTo(w * 0.54, h * 0.9); g.closePath(); g.fill()
    })
    return { map: tex(cv, { repeat: false }), aspect: 1 / 0.6 }
  })
}
