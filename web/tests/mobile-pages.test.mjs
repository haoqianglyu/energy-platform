// 手机端检查清单（tests/e2e/mobile-pages.mjs）不能漏菜单里的页面：新加一个菜单页却没进清单，这里就红。
// 清单本身在 CI 的 web-mobile 任务里跑（tests/e2e/mobile-overflow.e2e.mjs）。
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { PAGES, VIEWPORTS } from './e2e/mobile-pages.mjs'
import { NAV as BOARD_NAV } from '../src/nav.js'
import { NAV as ADMIN_NAV } from '../src/admin/nav.js'

const has = (app, path) => PAGES.some((p) => p.app === app && p.path === path)

test('看板菜单里的每个页面都在手机端检查清单里', () => {
  for (const n of BOARD_NAV) assert.ok(has('board', n.path), `看板「${n.title}」(${n.path}) 没在 tests/e2e/mobile-pages.mjs 里`)
})

test('管理平台菜单里的每个页面都在手机端检查清单里', () => {
  for (const n of ADMIN_NAV) assert.ok(has('admin', n.path), `管理平台「${n.title}」(${n.path}) 没在 tests/e2e/mobile-pages.mjs 里`)
})

test('两个登录页都在清单里，并且标了 public', () => {
  for (const app of ['board', 'admin']) assert.ok(PAGES.some((p) => p.app === app && p.path === '/login' && p.public), `${app} 登录页`)
})

test('视口含 390、430 和一个横屏（11-12 定的标准）', () => {
  const w = VIEWPORTS.map((v) => v.width)
  assert.ok(w.includes(390) && w.includes(430))
  assert.ok(VIEWPORTS.some((v) => v.width > v.height), '缺横屏')
})

test('清单项字段齐全：名字不重复；known / empty 必须写原因', () => {
  const names = PAGES.map((p) => p.name)
  assert.equal(new Set(names).size, names.length, '名字有重复（截图文件名会互相覆盖）')
  for (const p of PAGES) {
    assert.ok(['board', 'admin'].includes(p.app) && p.path.startsWith('/') && p.name, JSON.stringify(p))
    for (const k of ['known', 'empty']) if (k in p) assert.ok(typeof p[k] === 'string' && p[k].length >= 6, `${p.name} 的 ${k} 要写原因`)
  }
})

test('CI 里真的在跑这份清单（web-mobile 任务调用 npm run test:mobile）', () => {
  const ci = readFileSync(new URL('../../.github/workflows/ci.yml', import.meta.url), 'utf8')
  const pkg = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'))
  // 只认 web-mobile 任务里没被注释掉的那一步
  const job = ci.slice(ci.indexOf('\n  web-mobile:'))
  assert.match(job, /^ {4}name: web-mobile$/m)
  assert.match(job, /^ {6}- run: npm run test:mobile$/m)
  assert.match(pkg.scripts['test:mobile'], /mobile-overflow\.e2e\.mjs/)
})
