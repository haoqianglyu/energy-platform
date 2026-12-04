// 备案号：按当前域名显示（参考恒境云 Icp.tsx）。等于其中一个域名或以「.它」结尾才显示，链接到工信部备案系统、新窗口打开；
// 其他域名（localhost、IP、香港备用 iot.haoqianglyu.com 等）一律不显示。登录页底部和主框架页脚共用。
export const ICP_URL = 'https://beian.miit.gov.cn/'

// 按顺序匹配；keduyun.cn = 刻度云自己的备案（2026-12-04 通过），cosyhome.com.cn = 科希家的备案（老域名）
export const ICP_RULES = Object.freeze([
  Object.freeze({ domain: 'keduyun.cn', number: '苏ICP备2026097813号-2' }),
  Object.freeze({ domain: 'cosyhome.com.cn', number: '苏ICP备18008267号-1' }),
])

/** 当前域名该显示的备案号；不显示返回 null */
export function icpFor(hostname, rules = ICP_RULES) {
  const h = String(hostname || '').trim().toLowerCase().replace(/\.$/, '')
  if (!h) return null
  const r = rules.find((x) => h === x.domain || h.endsWith('.' + x.domain))
  return r ? r.number : null
}

export const currentHost = () => (typeof location !== 'undefined' ? location.hostname : '')
