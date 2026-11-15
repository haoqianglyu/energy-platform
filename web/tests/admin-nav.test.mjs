import test from 'node:test'
import assert from 'node:assert/strict'
import { visibleGroups, isAdmin, homePath, NAV } from '../src/admin/nav.js'

const titles = (u) => visibleGroups(u).flatMap((g) => g.items.map((i) => i.title))

test('平台管理员看到全部菜单', () => {
  assert.deepEqual(titles({ roles: ['platform_admin'] }), NAV.map((i) => i.title))
  assert.equal(homePath({ roles: ['platform_admin'] }), '/agents')
})
test('代理商管理员只看到项目 / 用户与权限 / 操作日志', () => {
  const u = { roles: ['agent_admin'] }
  assert.deepEqual(titles(u), ['项目', '用户与权限', '操作日志'])
  assert.deepEqual(visibleGroups(u).map((g) => g.label), ['运营', '系统'])
  assert.equal(homePath(u), '/projects')
})
test('客户侧角色没有管理权限', () => {
  for (const roles of [['viewer'], ['operator', 'owner'], []]) {
    assert.equal(isAdmin({ roles }), false)
    assert.deepEqual(titles({ roles }), [])
    assert.equal(homePath({ roles }), '/forbidden')
  }
  assert.equal(isAdmin(null), false)
})
