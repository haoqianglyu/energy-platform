// 备案号按域名显示（12-04 keduyun.cn 备案通过，和老域名 cosyhome 并行）：
// keduyun.cn 下显示刻度云备案号，cosyhome.com.cn 下显示科希家备案号，其他域名不显示；登录页（看板 / 管理平台）和主框架页脚都挂上
import { test, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { icpFor, filingFor, FILINGS, ICP_URL } from '../src/icp.js'
import IcpLink from '../src/components/icp/IcpLink.vue'
import SiteFooter from '../src/components/icp/SiteFooter.vue'

const KD = '苏ICP备2026097813号-2'
const COSY = '苏ICP备18008267号-1'
const KC = '苏ICP备2026097813号-1'   // keducloud.com.cn（12-08 起第三套域名）

test('icpFor：按域名选备案号', () => {
  expect(icpFor('data.keduyun.cn')).toBe(KD)
  expect(icpFor('control.keduyun.cn')).toBe(KD)
  expect(icpFor('KEDUYUN.CN.')).toBe(KD)
  expect(icpFor('data.keducloud.com.cn')).toBe(KC)
  expect(icpFor('control.keducloud.com.cn')).toBe(KC)
  expect(icpFor('keducloud.com.cn')).toBe(KC)
  expect(icpFor('www.keducloud.com.cn')).toBe(KC)
  expect(icpFor('iot.cosyhome.com.cn')).toBe(COSY)
  expect(icpFor('controliot.cosyhome.com.cn')).toBe(COSY)
  for (const h of ['localhost', '127.0.0.1', 'iot.haoqianglyu.com', 'notkeduyun.cn', 'keduyun.cn.evil.com', 'keducloud.com', 'keducloud.cn', 'xkeducloud.com.cn', '', null]) expect(icpFor(h), String(h)).toBe(null)
})

test('IcpLink：显示时带前缀、链到工信部、新窗口；不显示时什么都不渲染', () => {
  const w = mount(IcpLink, { props: { hostname: 'data.keduyun.cn', prefix: ' · ' } })
  const a = w.get('a')
  expect(a.text()).toBe(KD)
  expect(a.attributes('href')).toBe(ICP_URL)
  expect(ICP_URL).toBe('https://beian.miit.gov.cn/')
  expect(a.attributes('target')).toBe('_blank')
  expect(a.attributes('rel')).toContain('noopener')
  expect(w.html({ raw: true })).toMatch(/^ · <a /)
  const none = mount(IcpLink, { props: { hostname: 'localhost', prefix: ' · ' } })
  expect(none.text()).toBe('')
  expect(none.find('a').exists()).toBe(false)
})

test('SiteFooter：cosyhome 显示科希家备案号；本地不渲染页脚', () => {
  expect(mount(SiteFooter, { props: { hostname: 'iot.cosyhome.com.cn' } }).get('[data-testid="site-icp-foot"] a').text()).toBe(COSY)
  expect(mount(SiteFooter, { props: { hostname: 'control.keduyun.cn' } }).get('footer a').text()).toBe(KD)
  expect(mount(SiteFooter, { props: { hostname: 'localhost' } }).find('footer').exists()).toBe(false)
})

test('挂载位置：两个登录页底部 + 看板主框架 + 管理平台主框架', () => {
  const src = (p) => readFileSync(resolve(__dirname, '..', p), 'utf8')
  expect(src('src/views/Login.vue')).toMatch(/class="lp3-foot"><span class="lp3-nw">[^<]*<\/span><IcpLink prefix=" · " \/><\/span>/)
  // 窄屏：登录页页脚允许折行（备案号加长后 nowrap 会在 320px 宽横向溢出）
  expect(src('src/views/Login.vue')).not.toMatch(/\.lp3-foot\{[^}]*white-space:nowrap/)
  expect(src('src/admin/views/Login.vue')).toMatch(/刻度云<IcpLink prefix=" · " \/><\/span>/)
  expect(src('src/App.vue')).toMatch(/<router-view \/>(<\/ProductGate>)?\s*<SiteFooter \/>/)   // P1-12：页面外面包一层 ProductGate（没开通模块的页面换成说明）
  expect(src('src/admin/layouts/AdminLayout.vue')).toMatch(/<\/motion\.main>\s*<SiteFooter \/>/)
})

test('备案表：每个域名一条（ICP 必填、公安备案号可空）；没有公安备案号的不显示、有就显示', () => {
  expect(FILINGS.map((f) => f.domain)).toEqual(['keducloud.com.cn', 'keduyun.cn', 'cosyhome.com.cn'])
  for (const f of FILINGS) {
    expect(Object.keys(f).sort()).toEqual(['domain', 'icp', 'psb', 'psbUrl'])
    expect(f.icp).toMatch(/^苏ICP备\d+号-\d+$/)
    expect(!!f.psb).toBe(!!f.psbUrl)   // 号和链接要么都有、要么都没有
  }
  expect(filingFor('data.keducloud.com.cn')).toMatchObject({ domain: 'keducloud.com.cn', icp: KC })
  // 没有公安备案号的域名（cosyhome 老域名）→ 只有 ICP 一个链接，没有图标
  const now = mount(IcpLink, { props: { hostname: 'iot.cosyhome.com.cn' } })
  expect(now.findAll('a').length).toBe(1)
  expect(now.find('[data-testid="psb-link"]').exists()).toBe(false)
  expect(now.find('img').exists()).toBe(false)
  // 注入一张表：有号就显示
  const filings = [{ domain: 'keducloud.com.cn', icp: KC, psb: '苏公网安备32021102009999号', psbUrl: 'https://beian.mps.gov.cn/#/query/webSearch?code=32021102009999' }]
  const w = mount(IcpLink, { props: { hostname: 'control.keducloud.com.cn', filings, prefix: ' · ' } })
  expect(w.get('[data-testid="icp-link"]').text()).toBe(KC)
  // 整体：前缀 · ICP 号 · 公安备案号（顺序和分隔符）
  expect(w.html({ raw: true }).replace(/<[^>]+>/g, '')).toBe(' · ' + KC + ' · 苏公网安备32021102009999号')
  const psb = w.get('[data-testid="psb-link"]')
  expect(psb.text()).toBe('苏公网安备32021102009999号')
  expect(psb.attributes('href')).toBe('https://beian.mps.gov.cn/#/query/webSearch?code=32021102009999')
  expect(psb.attributes('target')).toBe('_blank')
  expect(psb.attributes('rel')).toContain('noopener')
  // 只有号没有链接（数据填漏）不渲染半截
  expect(mount(IcpLink, { props: { hostname: 'keducloud.com.cn', filings: [{ domain: 'keducloud.com.cn', icp: KC, psb: 'x', psbUrl: null }] } }).findAll('a').length).toBe(1)
})

// 2026-12-09 公安备案号（强哥发的备案列表截图）：keducloud.com.cn → …2679，keduyun.cn → …2680；cosyhome 不显示刻度云的公安号
test('公安备案号：两个刻度云域名各显示各自的号，带图标，链到公安备案网的查询页；cosyhome 不显示', () => {
  const want = { 'keducloud.com.cn': ['苏公网安备32020502002679号', '32020502002679'], 'keduyun.cn': ['苏公网安备32020502002680号', '32020502002680'] }
  for (const f of FILINGS) {
    if (!want[f.domain]) { expect(f.psb, f.domain).toBe(null); expect(f.psbUrl, f.domain).toBe(null); continue }
    expect(f.psb).toBe(want[f.domain][0])
    expect(f.psbUrl).toBe('https://beian.mps.gov.cn/#/query/webSearch?code=' + want[f.domain][1])
    // 链接里的数字就是号里的数字，14 位
    expect(f.psb.match(/^苏公网安备(\d{14})号$/)[1]).toBe(f.psbUrl.split('code=')[1])
  }
  for (const [host, d] of [['data.keducloud.com.cn', 'keducloud.com.cn'], ['control.keducloud.com.cn', 'keducloud.com.cn'], ['data.keduyun.cn', 'keduyun.cn'], ['control.keduyun.cn', 'keduyun.cn']]) {
    for (const C of [IcpLink, SiteFooter]) {
      const w = mount(C, { props: { hostname: host } })
      const links = w.findAll('a')
      expect(links.length, host).toBe(2)
      expect(links[0].attributes('href')).toBe(ICP_URL)
      const psb = w.get('[data-testid="psb-link"]')
      expect(psb.text()).toBe(want[d][0])
      expect(psb.attributes('href')).toBe('https://beian.mps.gov.cn/#/query/webSearch?code=' + want[d][1])
      expect(psb.attributes('target')).toBe('_blank')
      // 图标在链接里、号的前面；装饰图（alt 空），用仓库里的文件不外链
      const img = psb.get('img')
      expect(psb.element.firstChild).toBe(img.element)
      expect(img.attributes('alt')).toBe('')
      expect(img.attributes('src')).not.toMatch(/^https?:/)
    }
  }
  for (const host of ['iot.cosyhome.com.cn', 'controliot.cosyhome.com.cn']) {
    const w = mount(SiteFooter, { props: { hostname: host } })
    expect(w.findAll('a').length, host).toBe(1)
    expect(w.text()).not.toContain('公网安备')
  }
  // 图标文件在仓库里，是 PNG
  const png = readFileSync(resolve(__dirname, '../src/assets/icp/psb-badge.png'))
  expect(png.subarray(1, 4).toString()).toBe('PNG')
})

test('SiteFooter：keducloud 显示 -1', () => {
  expect(mount(SiteFooter, { props: { hostname: 'data.keducloud.com.cn' } }).get('footer a').text()).toBe(KC)
})
