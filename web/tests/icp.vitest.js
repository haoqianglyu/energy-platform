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
  expect(src('src/App.vue')).toMatch(/<router-view \/>\s*<SiteFooter \/>/)
  expect(src('src/admin/layouts/AdminLayout.vue')).toMatch(/<\/motion\.main>\s*<SiteFooter \/>/)
})

test('备案表：每个域名一条（ICP 必填、公安备案号可空）；公安备案号没到时不显示、到了只改数据就显示', () => {
  expect(FILINGS.map((f) => f.domain)).toEqual(['keducloud.com.cn', 'keduyun.cn', 'cosyhome.com.cn'])
  for (const f of FILINGS) {
    expect(Object.keys(f).sort()).toEqual(['domain', 'icp', 'psb', 'psbUrl'])
    expect(f.icp).toMatch(/^苏ICP备\d+号-\d+$/)
    expect(!!f.psb).toBe(!!f.psbUrl)   // 号和链接要么都有、要么都没有
  }
  expect(filingFor('data.keducloud.com.cn')).toMatchObject({ domain: 'keducloud.com.cn', icp: KC })
  // 现在：没有公安备案号 → 只有 ICP 一个链接
  const now = mount(IcpLink, { props: { hostname: 'data.keducloud.com.cn' } })
  expect(now.findAll('a').length).toBe(1)
  expect(now.find('[data-testid="psb-link"]').exists()).toBe(false)
  // 号到了：只换数据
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

test('SiteFooter：keducloud 显示 -1', () => {
  expect(mount(SiteFooter, { props: { hostname: 'data.keducloud.com.cn' } }).get('footer a').text()).toBe(KC)
})
