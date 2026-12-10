// P1-07 模拟数据的许可口径同后端 newco/license.py：没有许可行时只有跟进阶段（stage = lead）是「未开通」，已签合同 / 已交付仍是「已停用」。
// 改回「没有许可一律未开通」这里会红。
import { describe, test, expect, beforeAll, afterAll } from 'vitest'
import { fixtureMe } from './admin-me-fixtures.mjs'
import { mockAdmin, _mockTestDb } from '../src/api/mock.js'

const me = { ...fixtureMe('platform_admin'), username: 'admin', display_name: '平台' }
const get = (path) => mockAdmin('GET', path, undefined, me)
const ROWS = { 9101: 'lead', 9102: 'signed', 9103: 'delivered', 9104: 'lead' }
const far = new Date(Date.now() + 200 * 86400e3).toISOString().slice(0, 10)
const LIC = { id: 9901, station_id: 9104, kind: 'paid', starts_on: '2026-01-01', ends_on: far, note: null, created_by: null, created_at: '2026-01-01T09:00:00+08:00' }

beforeAll(() => {
  const base = _mockTestDb.stations[0]
  for (const [id, stage] of Object.entries(ROWS)) _mockTestDb.stations.push({ ...base, id: +id, code: `zz-p107-${id}`, name: `zz-p107 ${stage} ${id}`, application_id: null, stage })
  _mockTestDb.licenses.push(LIC)
})
afterAll(() => {
  for (const id of Object.keys(ROWS)) _mockTestDb.stations.splice(_mockTestDb.stations.findIndex((s) => s.id === +id), 1)
  for (let i = _mockTestDb.licenses.length - 1; i >= 0; i--) if (_mockTestDb.licenses[i].station_id in ROWS) _mockTestDb.licenses.splice(i, 1)   // 含续费追加的
})

describe('mock 许可状态按项目阶段', () => {
  const want = { 9101: 'not_activated', 9102: 'suspended', 9103: 'suspended', 9104: 'active' }
  test('许可详情和项目详情（licInfo）', () => {
    for (const [id, st] of Object.entries(want)) {
      const r = get(`/admin/projects/${id}/license`)
      expect(r.status).toBe(200)
      expect(r.json.state, `station ${id}`).toBe(st)
      expect(get(`/admin/projects/${id}`).json.license.state, `station ${id}`).toBe(st)
    }
  })
  test('项目列表按许可状态筛选、许可列表按状态筛选', () => {
    const ids = (path) => get(path).json.items.map((x) => x.id ?? x.station_id).filter((id) => id in want).sort()
    expect(ids('/admin/projects?license_state=not_activated&page_size=100')).toEqual([9101])
    expect(ids('/admin/projects?license_state=suspended&page_size=100')).toEqual([9102, 9103])
    expect(ids('/admin/projects?license_state=active&page_size=100')).toEqual([9104])
    expect(get('/admin/licenses?state=not_activated&page_size=100').json.items.filter((x) => x.station_id in want).map((x) => x.station_id)).toEqual([9101])
    expect(get('/admin/licenses?state=suspended&page_size=100').json.items.filter((x) => x.station_id in want).map((x) => x.station_id).sort()).toEqual([9102, 9103])
  })
  test('跟进阶段续费 409（同后端），已签合同的照常', () => {
    const body = { starts_on: '2026-01-01', ends_on: far, confirm: 'zz-p107-9101' }
    const r = mockAdmin('POST', '/admin/projects/9101/license/renew', body, me)
    expect([r.status, r.json.code]).toEqual([409, 'state_changed'])
    expect(get('/admin/projects/9101/license').json.state).toBe('not_activated')
    expect(mockAdmin('POST', '/admin/projects/9102/license/renew', { ...body, confirm: 'zz-p107-9102' }, me).status).toBe(200)
    expect(get('/admin/projects/9102/license').json.state).toBe('active')
  })
})
