import test from 'node:test'
import assert from 'node:assert/strict'
import { visibleGroups, homePath, can, roleLabel, scopeLabel, NAV } from '../src/admin/nav.js'
import { fixtureMe } from './admin-me-fixtures.mjs'

const titles = (m) => visibleGroups(m).flatMap((g) => g.items.map((i) => i.title))
const writable = (m) => NAV.filter((i) => !i.feature && can(m, i.cap, 'rw')).map((i) => i.title)

// 计划 §1.3 矩阵：六个角色各一条（菜单、落地页、可写菜单、侧栏顶部的角色与范围）
test('平台管理员：全部菜单，落地运营概览', () => {
  const m = fixtureMe('platform_admin')
  assert.deepEqual(titles(m), NAV.filter((i) => !i.only).map((i) => i.title))   // 品牌设置只给服务商范围（P1-18），平台在服务商详情里改
  assert.equal(homePath(m), '/overview')
  assert.deepEqual(writable(m), ['服务商', '项目', '用户与权限', '型号库', '告警中心', '维护窗口', '平台设置', '品牌设置'])
  assert.deepEqual([roleLabel(m), scopeLabel(m)], ['平台管理员', '全部项目'])
})
test('型号审核（P2-10b）：开关开着、而且是平台才有', () => {
  for (const [role, features, want] of [['platform_admin', { model_review: true }, true], ['platform_admin', {}, false], ['agent_admin', { model_review: true }, false]]) assert.equal(titles({ ...fixtureMe(role), features }).includes('型号审核'), want)
})
test('网关升级：开关开着、而且是平台才有', () => {
  for (const [role, features, want] of [['platform_admin', { gateway_ota: true }, true], ['platform_admin', {}, false], ['agent_admin', { gateway_ota: true }, false]]) assert.equal(titles({ ...fixtureMe(role), features }).includes('网关升级'), want)
})
test('开通包：开关开着、而且是平台才有', () => {
  for (const [role, features, want] of [['platform_admin', { gateway_provision: true }, true], ['platform_admin', {}, false], ['agent_admin', { gateway_provision: true }, false]]) assert.equal(titles({ ...fixtureMe(role), features }).includes('开通包'), want)
})
// P1-10：设备库菜单删掉了，registry 能力还在（硬件详情、台账接口用它），只是不再对应菜单
test('设备库不在菜单里：平台和服务商都有 registry 能力，但菜单里没有设备库、没有 /registry', () => {
  for (const role of ['platform_admin', 'agent_admin']) {
    const m = fixtureMe(role)
    assert.equal(can(m, 'registry', 'rw'), true)
    assert.ok(!titles(m).includes('设备库'))
    assert.ok(!NAV.some((i) => i.cap === 'registry' || i.path.startsWith('/registry')))
  }
})
test('服务商管理员：服务商只读 + 项目 / 用户可写 + 设备台账可写 + 网关 / 型号库 / 日志只读', () => {
  const m = fixtureMe('agent_admin')
  assert.deepEqual(titles(m), ['运营概览', '服务商', '项目', '用户与权限', '设备台账', '网关状态', '型号库', '告警中心', '维护窗口', '操作日志', '品牌设置'])
  assert.equal(homePath(m), '/overview')
  assert.deepEqual(writable(m), ['项目', '用户与权限', '设备台账', '告警中心', '维护窗口', '品牌设置'])
  assert.equal(scopeLabel(m), '示例服务商（无锡）')
})
test('租户管理员：用户与权限、告警中心可写，其余只读', () => {
  const m = fixtureMe('tenant_admin')
  assert.deepEqual(titles(m), ['项目', '用户与权限', '设备台账', '网关状态', '告警中心', '维护窗口', '操作日志'])
  assert.equal(homePath(m), '/projects')
  assert.deepEqual(writable(m), ['用户与权限', '告警中心', '维护窗口'])
  assert.equal(scopeLabel(m), '刻度云演示')
})
test('管理员：同租户管理员，范围是本项目', () => {
  const m = fixtureMe('site_manager')
  assert.deepEqual(titles(m), ['项目', '用户与权限', '设备台账', '网关状态', '告警中心', '维护窗口', '操作日志'])
  assert.equal(homePath(m), '/projects')
  assert.deepEqual(writable(m), ['用户与权限', '告警中心', '维护窗口'])
  assert.equal(scopeLabel(m), '实验台空压站')
})
test('运维员：没有用户与权限，有操作日志（11-15 二改），只有告警中心可写；多站显示「等 N 个」', () => {
  const m = fixtureMe('operator')
  assert.deepEqual(titles(m), ['项目', '设备台账', '网关状态', '告警中心', '维护窗口', '操作日志'])
  assert.equal(homePath(m), '/projects')
  assert.deepEqual(writable(m), ['告警中心', '维护窗口'])
  assert.equal(scopeLabel(m), '实验台空压站 等 2 个')
})
test('巡查员：菜单同运维员，告警中心只读', () => {
  const m = fixtureMe('viewer')
  assert.deepEqual(titles(m), ['项目', '设备台账', '网关状态', '告警中心', '维护窗口', '操作日志'])
  assert.equal(homePath(m), '/projects')
  assert.deepEqual(writable(m), [])
  assert.ok(can(m, 'account', 'rw'))
  assert.ok(can(m, 'alarms') && !can(m, 'alarms', 'rw'))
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

test('二期第 2 段：型号库菜单认 models 能力（服务商只读），3D 图元库仍是看板的 twin_models', () => {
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

test('二期第 18 段：「告警」组排在设备和系统之间，六个角色都看得到告警中心，落地页不变', () => {
  const labels = (m) => visibleGroups(m).map((g) => g.label)
  const home = { platform_admin: '/overview', agent_admin: '/overview', tenant_admin: '/projects', site_manager: '/projects', operator: '/projects', viewer: '/projects' }
  for (const r of Object.keys(home)) {
    const m = fixtureMe(r)
    assert.ok(titles(m).includes('告警中心'), r)
    assert.equal(homePath(m), home[r], r)
    const ls = labels(m)
    assert.equal(ls.indexOf('告警'), ls.indexOf('系统') - 1, r)
  }
  const n = NAV.find((x) => x.name === 'alarms')
  assert.deepEqual([n.title, n.cap, n.path], ['告警中心', 'alarms', '/alarms'])
})

test('二期第 18 段 PR-K：「告警」组里加「维护窗口」（能力 maintenance），六个角色都看得到，落地页不变', () => {
  const home = { platform_admin: '/overview', agent_admin: '/overview', tenant_admin: '/projects', site_manager: '/projects', operator: '/projects', viewer: '/projects' }
  for (const r of Object.keys(home)) {
    const m = fixtureMe(r)
    assert.deepEqual(visibleGroups(m).find((g) => g.label === '告警').items.map((i) => i.title), ['告警中心', '维护窗口'], r)
    assert.equal(homePath(m), home[r], r)
  }
  const n = NAV.find((x) => x.name === 'maintenance')
  assert.deepEqual([n.title, n.cap, n.path], ['维护窗口', 'maintenance', '/maintenance'])
  assert.ok(can(fixtureMe('operator'), 'maintenance', 'rw') && !can(fixtureMe('viewer'), 'maintenance', 'rw'))
})
