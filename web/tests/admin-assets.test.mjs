import { test } from 'node:test'
import assert from 'node:assert/strict'
import { parseCsv, tableToRows, cellText, runState, MAX_IMPORT } from '../src/admin/assets.js'
import { fileLineMsg } from '../src/admin/assets.js'

test('parseCsv：引号、逗号、换行、BOM、CRLF', () => {
  assert.deepEqual(parseCsv('﻿a,b\r\n"x,1","he said ""hi"""\r\n"多\n行",z'), [['a', 'b'], ['x,1', 'he said "hi"'], ['多\n行', 'z']])
  assert.deepEqual(parseCsv('a,b\n'), [['a', 'b']])
})

test('tableToRows：中英文表头、类别中文名换编码、空行跳过且行号对得上文件', () => {
  const cats = [{ code: 'power_meter', name: '电表' }]
  const t = [['类别', '品牌', 'Model', 'SN', '出厂日期', '备注'], ['电表', '正泰', 'DTSU666', 2311050123, new Date(Date.UTC(2026, 8, 1)), ''], ['', '', '', '', '', ''], ['power_meter', 'CHINT', 'DTSU666', 'B2', '2026/9/2', 'x']]
  const { rows, lines, problems } = tableToRows(t, cats)
  assert.deepEqual(problems, [])
  assert.deepEqual(lines, [2, 4])
  assert.deepEqual(rows[0], { category: 'power_meter', brand: '正泰', model: 'DTSU666', sn: '2311050123', mfg_date: '2026-09-01', note: '' })
  assert.equal(rows[1].mfg_date, '2026-09-02')
})

test('tableToRows：缺必填列 / 超行数 / 没数据都是文件级问题', () => {
  assert.match(tableToRows([['类别', '品牌', '型号']]).problems[0], /缺少必填列：SN/)
  assert.deepEqual(tableToRows([['类别', '品牌', '型号', 'SN']]).problems, ['文件里没有数据行'])
  const big = [['类别', '品牌', '型号', 'SN'], ...Array.from({ length: MAX_IMPORT + 1 }, (_, i) => ['a', 'b', 'c', String(i)])]
  assert.match(tableToRows(big).problems[0], /最多导入 2000 行/)
})

test('cellText / runState', () => {
  assert.equal(cellText(' 2026.1.5 ', true), '2026-01-05')
  assert.equal(cellText(null), '')
  assert.deepEqual([runState({ online: true }), runState({ online: false }), runState({ online: null })], ['on', 'off', 'na'])
})

test('fileLineMsg：接口的数据行序号换成文件行号', () => {
  assert.equal(fileLineMsg('SN 和第 3 行重复', [2, 3, 5, 6]), 'SN 和第 5 行重复')
  assert.equal(fileLineMsg('和第 9 行 SN 重复', [2]), '和第 9 行 SN 重复')
  assert.equal(fileLineMsg(null, [2]), '')
})

test('parseCsv：引号没闭合报错', () => { assert.throws(() => parseCsv('a,b\n"x,1\n2,3\n'), /没闭合/) })

test('modelLabel：回填占位型号显示类别 + 「型号未登记」，正常型号显示品牌 + 型号号', async () => {
  const { modelLabel } = await import('../src/admin/assets.js')
  const ph = modelLabel({ brand: { name: '未登记' }, model: { model_no: '未登记网关' }, category: { name: '边缘网关' } })
  assert.equal(ph.main, '边缘网关'); assert.equal(ph.sub, '型号未登记'); assert.ok(ph.placeholder)
  assert.equal(modelLabel({ brand: { name: '未登记' }, model: { model_no: 'x' }, category: null }).main, '未登记设备')
  // 按编码判断：占位品牌改了名仍识别；别的品牌恰好叫「未登记」但编码不同则不算
  assert.ok(modelLabel({ brand: { name: '待补录', code: 'unregistered' }, model: { model_no: '未登记网关' }, category: { name: '边缘网关' } }).placeholder)
  assert.equal(modelLabel({ brand: { name: '未登记', code: 'acme' }, model: { model_no: 'X1' }, category: { name: '电表' } }).placeholder, false)
  const ok = modelLabel({ brand: { name: '格力' }, model: { model_no: 'LH-200' }, category: { name: '冷水机组' } })
  assert.deepEqual([ok.main, ok.sub, ok.placeholder], ['格力 LH-200', '冷水机组', false])
})
