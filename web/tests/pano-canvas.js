// 全景测试共用：happy-dom 没有 2D 画布，这里换成「记账」的假画布——每次绘制都记下来（方法名、参数、当时的填充色），
// 测试据此判断贴图 / 地面图确实画了东西、画在对的位置。不是 *.vitest.js，vitest 不会把它当测试跑。
export const LOG = []
export function installCanvas() {
  HTMLCanvasElement.prototype.getContext = function (kind) {
    if (kind !== '2d') return null
    const cv = this, st = { fillStyle: '#000', strokeStyle: '#000', globalAlpha: 1, font: '10px sans-serif' }
    const grad = () => ({ stops: [], addColorStop(o, c) { this.stops.push([o, c]) } })
    const api = {
      createRadialGradient: (...a) => { const gr = grad(); LOG.push({ cv, op: 'radial', args: a, gr }); return gr },
      createLinearGradient: (...a) => grad(),
      measureText: (t) => ({ width: String(t).length * (parseFloat(st.font.match(/(\d+(\.\d+)?)px/)?.[1]) || 10) * 0.6 }),
      getImageData: (x, y, w, h) => ({ width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }),
      createImageData: (w, h) => ({ width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }),
    }
    return new Proxy(st, {
      get: (t, k) => (k in api ? api[k] : k in t ? t[k] : (...args) => { LOG.push({ cv, op: k, args, fill: t.fillStyle, alpha: t.globalAlpha }) }),
      set: (t, k, v) => ((t[k] = v), true),
    })
  }
}
/** 某块画布上的绘制记录 */
export const opsOf = (cv) => LOG.filter((e) => e.cv === cv)
