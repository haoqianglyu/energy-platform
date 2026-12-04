// 备案号按域名显示（12-04 keduyun.cn 备案通过，和老域名 cosyhome 并行）：
// keduyun.cn 下显示刻度云备案号，cosyhome.com.cn 下显示科希家备案号，其他域名不显示；登录页（看板 / 管理平台）和主框架页脚都挂上
import { test, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { icpFor, ICP_URL } from '../src/icp.js'
import IcpLink from '../src/components/icp/IcpLink.vue'
import SiteFooter from '../src/components/icp/SiteFooter.vue'

const KD = '苏ICP备2026097813号-2'
const COSY = '苏ICP备18008267号-1'

test('icpFor：按域名选备案号', () => {
  expect(icpFor('data.keduyun.cn')).toBe(KD)
  expect(icpFor('control.keduyun.cn')).toBe(KD)
  expect(icpFor('KEDUYUN.CN.')).toBe(KD)
  expect(icpFor('iot.cosyhome.com.cn')).toBe(COSY)
  expect(icpFor('controliot.cosyhome.com.cn')).toBe(COSY)
  for (const h of ['localhost', '127.0.0.1', 'iot.haoqianglyu.com', 'notkeduyun.cn', 'keduyun.cn.evil.com', '', null]) expect(icpFor(h), String(h)).toBe(null)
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
