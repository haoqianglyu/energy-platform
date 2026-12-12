// P2-11c 设备别名的纯函数（规则照 newco/devalias.py）和模拟接口
import test from 'node:test'
import assert from 'node:assert/strict'
import { canSeeAlias, canEditAlias, aliasNorm, checkAlias, aliasErrText } from '../src/admin/alias.js'
import { devcfgApi } from '../src/api/mockDevcfg.js'

const plat = (access = 'rw', features = { ai_chat: true }) => ({ caps: { devices: { scope: 'platform', access } }, features })

test('显隐：要平台 / 服务商侧且 ai_chat === true；写要 rw', () => {
  assert.equal(canSeeAlias(plat()), true); assert.equal(canEditAlias(plat()), true)
  assert.equal(canSeeAlias(plat('rw', {})), false); assert.equal(canSeeAlias(plat('rw', { ai_chat: 'true' })), false)
  assert.equal(canSeeAlias(plat('ro')), true); assert.equal(canEditAlias(plat('ro')), false)
  assert.equal(canSeeAlias({ caps: { devices: { scope: 'tenant', access: 'rw' } }, features: { ai_chat: true } }), false)
})

test('norm 同 devalias.norm：全角转半角、只转 ASCII 大写、去首尾半角空格', () => {
  assert.equal(aliasNorm('　ＡＢｃ１号 '), 'abc1号')
  assert.equal(aliasNorm('ΣCHILLER'), 'Σchiller')   // 非 ASCII 字母不动
  assert.equal(aliasNorm('\t1号\t'), '\t1号\t')      // 只去半角空格（同 Python strip(" ")）
})

test('checkAlias：去首尾空白、1–40 字、无控制字符、查重、手工上限', () => {
  assert.deepEqual(checkAlias('　1号冷机 '), { value: '1号冷机', error: '' })
  assert.match(checkAlias('   ').error, /不能为空/)
  assert.match(checkAlias('　').error, /不能为空/)
  assert.match(checkAlias('a\nb').error, /控制字符/)
  assert.match(checkAlias('a​b').error, /控制字符/)
  assert.equal(checkAlias('冷'.repeat(40)).error, ''); assert.match(checkAlias('冷'.repeat(41)).error, /最多 40/)
  assert.equal(checkAlias('😀'.repeat(40)).error, '')   // 按字符数，不按 UTF-16
  assert.match(checkAlias('ＣＨ-1', [{ alias: 'ch-1', source: 'learned' }]).error, /已有别名「ch-1」/)
  const full = Array.from({ length: 20 }, (_, i) => ({ alias: `a${i}`, source: 'manual' }))
  assert.match(checkAlias('新的', full).error, /最多 20 个手工别名/)
  assert.equal(checkAlias('新的', full.map((x) => ({ ...x, source: 'learned' }))).error, '')
})

test('报错文案：409 两种 code、404、422', () => {
  const f = () => 'X'
  assert.match(aliasErrText({ status: 409, code: 'already_exists', detail: 'dup' }, f), /已有同名的别名/)
  assert.equal(aliasErrText({ status: 409, code: 'already_exists', detail: '这台设备已有别名「a」，和「A」算同一个' }, f), '这台设备已有别名「a」，和「A」算同一个')
  assert.match(aliasErrText({ status: 409, code: 'limit_reached', detail: 'x' }, f), /最多 20 个/)
  assert.match(aliasErrText({ status: 404 }, f), /请刷新/)
  assert.equal(aliasErrText({ status: 422, detail: 'alias: 别名最多 40 个字' }, f), '别名最多 40 个字')
  assert.equal(aliasErrText({ status: 500 }, f), 'X')
})

test('模拟接口：开关关 404、播种含学来的、加 / 重名 / 删、只读 403', () => {
  const ctx = { visible: () => [21], gwsOf: () => [{ id: 'gw-al' }], agentOf: () => 1, agents: [] }
  const call = (m, p, body, who = plat()) => devcfgApi(m, p, new URLSearchParams(), body, who, ctx)
  const did = call('GET', '/admin/projects/21/config-devices').json.items[0].id, base = `/admin/projects/21/devices/${did}/aliases`
  assert.equal(call('GET', base, null, plat('rw', {})).status, 404)
  const items = call('GET', base).json.items
  assert.ok(items.some((x) => x.source === 'learned')); assert.ok(items.some((x) => x.source === 'manual'))
  assert.equal(call('POST', base, { alias: '东边那台' }).status, 201)
  assert.equal(call('POST', base, { alias: ' 东边那台 ' }).json.code, 'already_exists')
  assert.equal(call('POST', base, { alias: '东边那台2' }, plat('ro')).status, 403)
  assert.equal(call('DELETE', `${base}/${items[1].id}`).status, 200)
  assert.equal(call('GET', base).json.items.length, items.length)
  assert.equal(call('GET', '/admin/projects/21/devices/1/aliases').status, 404)
})

test('去首尾空白同 Python str.strip（Codex r1）：U+0085、U+001C 去掉，U+FEFF 不去（后端按格式字符拒）', () => {
  assert.deepEqual(checkAlias('\u0085冷机\u0085'), { value: '冷机', error: '' })
  assert.deepEqual(checkAlias('\u001c冷机'), { value: '冷机', error: '' })
  assert.match(checkAlias('\ufeff冷机').error, /格式字符/)
  assert.deepEqual(checkAlias('\u3000冷机 '), { value: '冷机', error: '' })
})
