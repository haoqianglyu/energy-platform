// 品牌图片上传前的检查（P1-18）：只为了早点给一句好懂的提示，最终以后端 422 brand_invalid 的原话为准（newco/brand.py 按内容校验）。
// 限值同 newco/brand.py IMAGE_LIMITS / MAX_BYTES。这里只看文件头和 IHDR 里的宽高，不解码像素。
export const MAX_BYTES = 256 * 1024
export const KINDS = ['logo_light', 'logo_dark', 'icon']
// 种类 → [中文名, 最小宽, 最大宽, 最小高, 最大高, 必须正方形, 用途]
export const LIMITS = {
  logo_light: ['浅色底 logo', 32, 1600, 16, 800, false, '页头、侧栏（浅色主题）用，建议透明底、高 96 像素左右'],
  logo_dark: ['深色底 logo', 32, 1600, 16, 800, false, '深色主题用；不传就用浅色底那张'],
  icon: ['方形图标', 32, 1024, 32, 1024, true, '管理平台侧栏用；看板页头没传横版 logo 时也用它，正方形'],
}
const SIG = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]

/** bytes（Uint8Array）是不是能传的图：能传 → ''，否则返回一句提示 */
export function checkPng(kind, bytes, size = bytes?.length ?? 0) {
  const [label, w0, w1, h0, h1, square] = LIMITS[kind]
  if (size > MAX_BYTES) return `${label}：文件 ${Math.ceil(size / 1024)} KB，超过 ${MAX_BYTES / 1024} KB，请压缩后再传`
  if (!bytes || bytes.length < 24 || SIG.some((x, i) => bytes[i] !== x)) return `${label}：只能传 PNG 图片（SVG、JPG 等请先转成 PNG）`
  if (String.fromCharCode(...bytes.slice(12, 16)) !== 'IHDR') return `${label}：PNG 文件不完整`
  const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  const w = dv.getUint32(16), h = dv.getUint32(20)
  if (square && w !== h) return `${label}：必须是正方形（现在是 ${w}×${h}）`
  if (w < w0 || w > w1 || h < h0 || h > h1) return `${label}：尺寸 ${w}×${h} 不在允许范围（宽 ${w0}–${w1}、高 ${h0}–${h1} 像素）`
  return ''
}

/** 字节 → 标准 base64（不带 data: 前缀，后端 png_base64 要这样） */
export function toBase64(bytes) {
  let s = ''
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(s)
}
