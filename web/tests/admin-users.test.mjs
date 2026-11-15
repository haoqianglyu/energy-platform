// 用户与权限页的显隐逻辑（src/admin/users.js），按计划 §1.3 细则 2：六个角色视角。
import test from 'node:test'
import assert from 'node:assert/strict'
import { grantableRoles, grantStations, rowActions, filterUsers } from '../src/admin/users.js'
import { fixtureMe } from './admin-me-fixtures.mjs'

const ST = [{ id: 11, roles: ['site_manager'] }, { id: 12, roles: ['viewer'] }, { id: 21, roles: ['agent_admin'] }, { id: 31, roles: ['tenant_admin'] }]
const u = (over = {}) => ({ id: 9, login: 'x', status: 'active', manageable: true, grants: [{ id: 1, role: 'viewer', role_name: '巡查员', station_id: 11, station_name: 'A', editable: true }], ...over })

test('平台管理员：任一站可授三个项目角色', () => {
  assert.deepEqual(grantableRoles(fixtureMe('platform_admin'), { roles: [] }), ['site_manager', 'operator', 'viewer'])
})
test('代理商管理员 / 租户管理员：自己持有角色的站上可授三个项目角色', () => {
  assert.deepEqual(grantableRoles(fixtureMe('agent_admin'), ST[2]), ['site_manager', 'operator', 'viewer'])
  assert.deepEqual(grantableRoles(fixtureMe('tenant_admin'), ST[3]), ['site_manager', 'operator', 'viewer'])
})
test('管理员：只在自己是管理员的站上，只能授运维员 / 巡查员', () => {
  const me = fixtureMe('site_manager')
  assert.deepEqual(grantableRoles(me, ST[0]), ['operator', 'viewer'])
  assert.deepEqual(grantableRoles(me, ST[1]), [])
  assert.deepEqual(grantStations(me, ST.slice(0, 2)).map((s) => s.id), [11])
})
test('运维员 / 巡查员 / 只读账号：没有写按钮', () => {
  for (const r of ['operator', 'viewer']) { assert.deepEqual(grantStations(fixtureMe(r), ST), []); assert.deepEqual(rowActions(fixtureMe(r), u(), ST), []) }
  const ro = fixtureMe('tenant_admin'); ro.caps.users.access = 'ro'
  assert.deepEqual(rowActions(ro, u(), ST), [])
})
test('动不了的行没有「更多」菜单；能管的行有撤销 / 重置 / 停用', () => {
  const me = fixtureMe('site_manager')
  assert.deepEqual(rowActions(me, u({ manageable: false, grants: [{ ...u().grants[0], editable: false, role: 'site_manager' }] }), ST), [])
  assert.deepEqual(rowActions(me, u(), ST).map((a) => a.key), ['grant', 'expiry', 'revoke', 'reset', 'disable'])
  assert.deepEqual(rowActions(me, u({ manageable: false }), ST).map((a) => a.key), ['grant', 'expiry', 'revoke'])
  assert.deepEqual(rowActions(me, u({ status: 'disabled' }), ST).map((a) => a.key), ['expiry', 'revoke', 'reset', 'enable'])
})
test('按角色和关键字筛选', () => {
  const list = [u(), u({ id: 2, login: 'op', grants: [{ role: 'operator', station_name: '冷站' }] })]
  assert.equal(filterUsers(list, 'operator', '').length, 1)
  assert.equal(filterUsers(list, '', '冷站')[0].login, 'op')
})
