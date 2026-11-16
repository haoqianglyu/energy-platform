import test from 'node:test'
import assert from 'node:assert/strict'
import { loadFolded, saveFolded, setOpen, unfoldFor, groupOf, FOLD_KEY } from '../src/admin/navFold.js'

const groups = [
  { label: '组织', items: [{ name: 'agents' }, { name: 'users' }] },
  { label: '运营', items: [{ name: 'projects' }, { name: 'gateways' }] },
]
const mem = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v) } }

test('当前页所在的组也能折叠', () => {
  assert.deepEqual(setOpen({}, '运营', false), { 运营: true })
  assert.deepEqual(setOpen({ 运营: true }, '运营', true), { 运营: false })
})

test('跳转时展开目标页所在的组，其他组不动', () => {
  const f = { 组织: true, 运营: true }
  assert.deepEqual(unfoldFor(f, groups, 'gateways'), { 组织: true, 运营: false })
  const same = { 组织: true }
  assert.equal(unfoldFor(same, groups, 'projects'), same, '目标组本来就展开：原样返回')
  assert.equal(unfoldFor(same, groups, 'nope'), same, '不在菜单里的页面：不改')
  assert.equal(groupOf(groups, 'users').label, '组织')
})

test('折叠状态存取 localStorage，坏数据回落为空', () => {
  const s = mem()
  saveFolded(s, { 运营: true })
  assert.deepEqual(loadFolded(s), { 运营: true })
  s.setItem(FOLD_KEY, '{bad'); assert.deepEqual(loadFolded(s), {})
  s.setItem(FOLD_KEY, 'null'); assert.deepEqual(loadFolded(s), {})
  assert.deepEqual(loadFolded(undefined), {})
})
