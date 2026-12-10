// P1-11 模拟数据的产品模块口径同后端（newco/products.py、api_admin._license_append）：
// 许可带 products（客户侧也有，没有许可行 = null）；续费 / 改到期日不带模块沿用当前那一行；加购 = 追加一行、起止日期对齐；看板站点带 products。
import { describe, test, expect, beforeAll, afterAll } from 'vitest'
import { fixtureMe } from './admin-me-fixtures.mjs'
import { mockAdmin, mockStations, _mockTestDb } from '../src/api/mock.js'

const me = { ...fixtureMe('platform_admin'), username: 'admin', display_name: '平台' }
const get = (path, who = me) => mockAdmin('GET', path, undefined, who)
const post = (path, body) => mockAdmin('POST', path, body, me)
const far = new Date(Date.now() + 200 * 86400e3).toISOString().slice(0, 10)
const farther = new Date(Date.now() + 400 * 86400e3).toISOString().slice(0, 10)
const ROWS = { 9201: 'delivered', 9202: 'lead' }
const LIC = { id: 0.5,   // id 比模拟追加的行（从 21 起）小：续费 / 加购追加后，当前那一行是新追加的
   station_id: 9201, kind: 'paid', starts_on: '2026-01-01', ends_on: far, note: null, created_by: null, created_at: '2026-01-01T09:00:00+08:00', products: ['ops'] }

beforeAll(() => {
  const base = _mockTestDb.stations[0]
  for (const [id, stage] of Object.entries(ROWS)) _mockTestDb.stations.push({ ...base, id: +id, code: `zz-p111-${id}`, name: `zz-p111 ${id}`, application_id: null, stage })
  _mockTestDb.licenses.push(LIC)
})
afterAll(() => {
  for (const id of Object.keys(ROWS)) _mockTestDb.stations.splice(_mockTestDb.stations.findIndex((s) => s.id === +id), 1)
  for (let i = _mockTestDb.licenses.length - 1; i >= 0; i--) if (_mockTestDb.licenses[i].station_id in ROWS) _mockTestDb.licenses.splice(i, 1)
})

describe('mock 许可带产品模块', () => {
  test('详情、列表、项目都带 products；没有许可行为 null', () => {
    expect(get('/admin/projects/9201/license').json.products).toEqual(['ops'])
    expect(get('/admin/projects/9201').json.license.products).toEqual(['ops'])
    expect(get('/admin/licenses?page_size=100').json.items.find((x) => x.station_id === 9201).products).toEqual(['ops'])
    expect(get('/admin/projects/9202/license').json.products).toBeNull()
    expect(get('/admin/projects/9201/license').json.history[0].products).toEqual(['ops'])
  })
  test('客户侧也有 products，但没有备注 / 类型 / 许可 id', () => {
    const cust = { ...fixtureMe('site_manager'), username: 'lab', display_name: '客户' }
    const sid = _mockTestDb.stations.find((s) => get(`/admin/projects/${s.id}/license`, cust).status === 200)?.id
    expect(sid).toBeTruthy()
    const d = get(`/admin/projects/${sid}/license`, cust).json
    expect(Array.isArray(d.products)).toBe(true)
    for (const k of ['note', 'kind', 'license_id', 'history']) expect(d).not.toHaveProperty(k)
  })
  test('续费不带模块沿用当前那一行，带了就换', () => {
    expect(post('/admin/projects/9201/license/end-date', { ends_on: farther, confirm: 'zz-p111-9201' }).json.products).toEqual(['ops'])
    expect(post('/admin/projects/9201/license/renew', { starts_on: '2026-02-01', ends_on: farther, products: ['ops', 'energy', 'ops'], confirm: 'zz-p111-9201' }).json.products)
      .toEqual(['energy', 'ops'])
    expect(post('/admin/projects/9201/license/renew', { starts_on: '2026-02-01', ends_on: farther, products: ['x'], confirm: 'zz-p111-9201' }).status).toBe(422)
  })
  test('加购 / 减购：追加一行，起止日期对齐当前许可；相同模块 400；跟进阶段 409', () => {
    const before = get('/admin/projects/9201/license').json
    const r = post('/admin/projects/9201/license/products', { products: ['energy'], confirm: 'zz-p111-9201' })
    expect(r.status).toBe(200)
    expect([r.json.products, r.json.starts_on, r.json.ends_on]).toEqual([['energy'], before.starts_on, before.ends_on])
    expect(r.json.history.length).toBe(before.history.length + 1)
    expect(post('/admin/projects/9201/license/products', { products: ['energy'], confirm: 'zz-p111-9201' }).status).toBe(400)
    expect(post('/admin/projects/9202/license/products', { products: ['ops'], confirm: 'zz-p111-9202' }).json.code).toBe('state_changed')
  })
  test('看板站点的 products 跟管理平台许可当前行走：减成单模块、再加购，站点列表跟着变', () => {
    const n = _mockTestDb.licenses.length
    const prods = () => mockStations().stations.find((x) => x.code === 'st-demo-01').products
    try {
      expect(prods()).toEqual(['energy', 'ops'])
      expect(post('/admin/projects/31/license/products', { products: ['energy'], confirm: 'st-demo-01' }).status).toBe(200)
      expect(prods()).toEqual(['energy'])
      const node = mockStations().tree[0].children.flatMap((o) => o.children).find((x) => x.code === 'st-demo-01')
      expect(node.products).toEqual(['energy'])
      expect(post('/admin/projects/31/license/products', { products: ['ops', 'energy'], confirm: 'st-demo-01' }).status).toBe(200)
      expect(prods()).toEqual(['energy', 'ops'])
    } finally {
      _mockTestDb.licenses.splice(n)
    }
  })
  test('看板站点树每站带 products，另给页面归属表', () => {
    const s = mockStations()
    expect(s.stations.every((x) => Array.isArray(x.products) && x.products.length > 0)).toBe(true)
    expect(s.product_pages).toEqual({ energy_analysis: 'energy', realtime: 'ops', report: 'ops' })
  })
})
