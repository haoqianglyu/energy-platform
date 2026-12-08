// 备案号：按当前域名显示（参考恒境云 Icp.tsx）。等于其中一个域名或以「.它」结尾才显示，新窗口打开；
// 其他域名（localhost、IP、香港备用 iot.haoqianglyu.com 等）一律不显示。登录页底部和主框架页脚共用。
export const ICP_URL = 'https://beian.miit.gov.cn/'

// 每个主域名一条，按顺序匹配：
//   icp    ICP 备案号（必填），链到工信部备案系统 ICP_URL
//   psb    公安备案号（如「苏公网安备32021102001234号」）；还没拿到写 null，页面上就不显示这一段
//   psbUrl 公安备案链接（https://beian.mps.gov.cn/#/query/webSearch?code=<纯数字编号>）；psb 有值时必填
// 公安备案号到了只改这张表，不用改组件。
// keducloud.com.cn / keduyun.cn = 刻度云自己的备案（-1 / -2），cosyhome.com.cn = 科希家的备案（老域名）
export const FILINGS = Object.freeze([
  Object.freeze({ domain: 'keducloud.com.cn', icp: '苏ICP备2026097813号-1', psb: null, psbUrl: null }),
  Object.freeze({ domain: 'keduyun.cn', icp: '苏ICP备2026097813号-2', psb: null, psbUrl: null }),
  Object.freeze({ domain: 'cosyhome.com.cn', icp: '苏ICP备18008267号-1', psb: null, psbUrl: null }),
])

/** 当前域名的备案记录 { domain, icp, psb, psbUrl }；不显示返回 null */
export function filingFor(hostname, filings = FILINGS) {
  const h = String(hostname || '').trim().toLowerCase().replace(/\.$/, '')
  if (!h) return null
  return filings.find((x) => h === x.domain || h.endsWith('.' + x.domain)) || null
}

/** 当前域名该显示的 ICP 备案号；不显示返回 null */
export function icpFor(hostname, filings = FILINGS) {
  return filingFor(hostname, filings)?.icp ?? null
}

export const currentHost = () => (typeof location !== 'undefined' ? location.hostname : '')
