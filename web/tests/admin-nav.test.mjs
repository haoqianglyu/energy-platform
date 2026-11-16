import test from 'node:test'
import assert from 'node:assert/strict'
import { visibleGroups, homePath, can, roleLabel, scopeLabel, NAV } from '../src/admin/nav.js'
import { fixtureMe } from './admin-me-fixtures.mjs'

const titles = (m) => visibleGroups(m).flatMap((g) => g.items.map((i) => i.title))
const writable = (m) => NAV.filter((i) => can(m, i.cap, 'rw')).map((i) => i.title)

// 计划 §1.3 矩阵：六个角色各一条（菜单、落地页、可写菜单、侧栏顶部的角色与范围）
test('平台管理员：全部菜单，落地运营概览', () => {
  const m = fixtureMe('platform_admin')
  assert.deepEqual(titles(m), NAV.map((i) => i.title))
  assert.equal(homePath(m), '/overview')
  assert.deepEqual(writable(m), ['代理商', '项目', '用户与权限', '设备库', '型号库', '平台设置'])
  assert.deepEqual([roleLabel(m), scopeLabel(m)], ['平台管理员', '全部项目'])
})
test('代理商管理员：代理商只读 + 项目 / 用户可写 + 设备库 / 设备台账可写 + 网关 / 型号库 / 日志只读', () => {
  const m = fixtureMe('agent_admin')
  assert.deepEqual(titles(m), ['运营概览', '代理商', '项目', '用户与权限', '设备库', '设备台账', '网关状态', '型号库', '操作日志'])
  assert.equal(homePath(m), '/overview')
  assert.deepEqual(writable(m), ['项目', '用户与权限', '设备库', '设备台账'])
  assert.equal(scopeLabel(m), '示例代理商（无锡）')
})
test('租户管理员：用户与权限可写（11-15 二改），其余只读', () => {
  const m = fixtureMe('tenant_admin')
  assert.deepEqual(titles(m), ['项目', '用户与权限', '设备台账', '网关状态', '操作日志'])
  assert.equal(homePath(m), '/projects')
  assert.deepEqual(writable(m), ['用户与权限'])
  assert.equal(scopeLabel(m), '刻度云演示')
})
test('管理员：同租户管理员，范围是本项目', () => {
  const m = fixtureMe('site_manager')
  assert.deepEqual(titles(m), ['项目', '用户与权限', '设备台账', '网关状态', '操作日志'])
  assert.equal(homePath(m), '/projects')
  assert.deepEqual(writable(m), ['用户与权限'])
  assert.equal(scopeLabel(m), '实验台空压站')
})
test('运维员：没有用户与权限，有操作日志（11-15 二改），全部只读；多站显示「等 N 个」', () => {
  const m = fixtureMe('operator')
  assert.deepEqual(titles(m), ['项目', '设备台账', '网关状态', '操作日志'])
  assert.equal(homePath(m), '/projects')
  assert.deepEqual(writable(m), [])
  assert.equal(scopeLabel(m), '实验台空压站 等 2 个')
})
test('巡查员：同运维员', () => {
  const m = fixtureMe('viewer')
  assert.deepEqual(titles(m), ['项目', '设备台账', '网关状态', '操作日志'])
  assert.equal(homePath(m), '/projects')
  assert.deepEqual(writable(m), [])
  assert.ok(can(m, 'account', 'rw'))
})
test('没有任何有效授权 → 无权限页', () => {
  assert.equal(homePath({ ...fixtureMe('viewer'), scopes: [] }), '/forbidden')
  assert.equal(homePath({ scopes: [{}], caps: {} }), '/forbidden')
  assert.equal(homePath(null), '/forbidden')
  assert.equal(can(null, 'projects'), false)
  assert.equal(roleLabel(null), '无有效授权')
})

test('第 17 段：三个占位菜单已有页面，平台设置不再带「保存设置」按钮', () => {
  for (const n of ['models', 'logs', 'settings']) assert.ok(NAV.find((x) => x.name === n), n)
  assert.ok(!NAV.some((x) => x.action === '保存设置'))
})

test('二期第 2 段：型号库菜单认 models 能力（代理商只读），3D 图元库仍是看板的 twin_models', () => {
  const n = NAV.find((x) => x.name === 'models')
  assert.deepEqual([n.title, n.cap, n.path], ['型号库', 'models', '/models'])
  assert.ok(can(fixtureMe('platform_admin'), 'models', 'rw'))
  assert.ok(can(fixtureMe('agent_admin'), 'models') && !can(fixtureMe('agent_admin'), 'models', 'rw'))
  for (const r of ['tenant_admin', 'site_manager', 'operator', 'viewer']) assert.ok(!can(fixtureMe(r), 'models'), r)
  assert.ok(!NAV.some((x) => x.cap === 'twin_models'))
})

test('型号库：品牌别名查重（去空格、忽略大小写）和校验问题拆分', async () => {
  const { brandDupHint, splitProblems } = await import('../src/admin/models.js')
  const brands = [{ id: 1, code: 'chint', name: '正泰', aliases: ['CHINT', 'CHNT'] }, { id: 2, code: 'rika', name: '建大仁科', aliases: ['仁科'] }]
  assert.equal(brandDupHint(brands, ['chnt']), '与已有品牌「正泰」（别名 CHNT）重复')
  assert.equal(brandDupHint(brands, [' Ch int ']), '与已有品牌「正泰」（别名 CHINT）重复')
  assert.equal(brandDupHint(brands, ['正泰']), '与已有品牌「正泰」重复')
  assert.equal(brandDupHint(brands, ['正泰'], 1), '')
  assert.equal(brandDupHint(brands, ['施耐德']), '')
  assert.deepEqual(splitProblems('点表校验不通过：a 不对；b 重叠'), ['a 不对', 'b 重叠'])
})
