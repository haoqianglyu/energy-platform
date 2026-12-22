// 上传前把照片缩小、转成 JPG：省流量，iPhone 的 HEIC 也一起转掉，拍摄地点等信息不会带上去。
// 浏览器打不开的图（电脑上的 HEIC）抛 bad_image，由托盘显示说明。
export const MAX_EDGE = 2048
const bad = () => Object.assign(new Error('bad image'), { code: 'bad_image' })

/** 缩放后的宽高：长边不超过 MAX_EDGE，不放大 */
export function fit(w, h, edge = MAX_EDGE) {
  const k = Math.min(1, edge / Math.max(w, h))
  return [Math.max(1, Math.round(w * k)), Math.max(1, Math.round(h * k))]
}

export async function shrinkImage(file) {
  const url = URL.createObjectURL(file)
  try {
    const img = new Image()
    img.src = url
    try { await img.decode() } catch { throw bad() }   // 按照片里记的方向显示，画到画布上方向就对了
    const [w, h] = fit(img.naturalWidth, img.naturalHeight), c = document.createElement('canvas')
    c.width = w; c.height = h
    const g = c.getContext('2d')
    g.fillStyle = '#fff'; g.fillRect(0, 0, w, h)       // 透明底的截图转 JPG 不变黑
    g.drawImage(img, 0, 0, w, h)
    const blob = await new Promise((r) => c.toBlob(r, 'image/jpeg', 0.88))
    if (!blob) throw bad()
    return new File([blob], `${(file.name || '图片').replace(/\.[^.]*$/, '')}.jpg`, { type: 'image/jpeg' })
  } finally { URL.revokeObjectURL(url) }
}
