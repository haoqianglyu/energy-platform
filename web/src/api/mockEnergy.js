// P1-13a 用电分类只读接口的模拟（/api/admin/energy-categories、/api/admin/projects/{id}/energy-meters|areas）。
// 返回形状照 newco/api_admin_energy.py（docs/api/openapi.json 的 Energy* 模型）；规则以后端为准。写接口在 13b。
const err = (status, detail, code) => ({ status, json: code ? { detail, code } : { detail } })
const ok = (json) => ({ status: 200, json })
const sees = (me) => ['platform', 'agent'].includes(me?.caps?.devices?.scope) && me.caps.devices.access !== 'none'
const sub = (id, name) => ({ id, name, std_code: null })
const CATS = [
  { code: 'hvac', name: '暖通空调', std_code: null, sort: 10, status: 'active', subitems: [sub(1, '主机'), sub(2, '水泵'), sub(3, '冷却塔'), sub(4, '末端')] },
  { code: 'lighting', name: '照明', std_code: null, sort: 20, status: 'active', subitems: [] },
  { code: 'production', name: '生产加工', std_code: null, sort: 30, status: 'active', subitems: [] },
  { code: 'power', name: '动力', std_code: null, sort: 40, status: 'active', subitems: [sub(5, '空压'), sub(6, '电梯'), sub(7, '给排水'), sub(8, '通风')] },
  { code: 'office', name: '办公', std_code: null, sort: 50, status: 'active', subitems: [] },
  { code: 'other', name: '其他', std_code: null, sort: 60, status: 'active', subitems: [] },
]
const T = '2026-12-09T10:00:00+08:00'
const meter = (sid, k, code, name, cfg) => ({ device_id: sid * 100 + k, code, name, status: 'active', configured: !!cfg, is_total: false,
  category_code: null, subitem_id: null, area_id: null, measures_device_id: null, max_kw: null, updated_at: cfg ? T : null, ...cfg })

/** visible()：可见的项目 id（同 devcfgApi 的可见范围：平台全部、代理商本代理商名下） */
export function energyApi(method, p, me, { visible }) {
  let m
  const hit = p === '/admin/energy-categories' || /^\/admin\/projects\/\d+\/(energy-meters|areas)$/.test(p)
  if (!hit) return null
  if (!sees(me)) return err(403, '用电分类只给平台和代理商管理员', 'forbidden')
  if (method !== 'GET') return err(405, 'Method Not Allowed')
  if (p === '/admin/energy-categories') {
    const plat = me.caps.devices.scope === 'platform'
    return ok({ items: CATS.filter((c) => plat || c.status === 'active').map((c) => JSON.parse(JSON.stringify(c))) })
  }
  m = p.match(/^\/admin\/projects\/(\d+)\/(energy-meters|areas)$/)
  const sid = +m[1]
  if (!visible().includes(sid)) return err(404, '项目不存在', 'not_found')
  const a1 = sid * 10 + 1, a2 = sid * 10 + 2
  if (m[2] === 'areas') {
    return ok({ station_id: sid, items: [{ id: a1, parent_id: null, name: '1 号楼', kind: 'building' }, { id: a2, parent_id: a1, name: '1 层', kind: 'floor' }] })
  }
  return ok({ station_id: sid, items: [
    meter(sid, 1, 'meter-ch1', 'CH-1 电表', { category_code: 'hvac', subitem_id: 1, area_id: a2, measures_device_id: sid * 100 + 50, max_kw: 220 }),
    meter(sid, 2, 'meter-main', '总进线电表', { is_total: true }),
    meter(sid, 3, 'meter-new', '新装电表', null),
  ] })
}
