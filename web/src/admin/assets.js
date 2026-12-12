// 硬件详情（原设备库）共用的文案、状态色和导入文件解析（纯函数，tests/admin-assets.test.mjs 覆盖）。
// 状态色走 admin.css 的 data-ac；「在线」不是存的状态，是已安装设备按最近数据算出来的（后端 online 字段）。
export const ASSET_STATUS = { in_stock: '在库', allocated: '已分配', installed: '已安装', repair: '维修中', scrapped: '已报废' }
export const ASSET_TONE = { in_stock: 'none', allocated: 'info', installed: 'success', repair: 'warning', scrapped: 'destructive' }
export const OWNERSHIP = { platform: '平台供货', customer: '客户自有' }   // P1-10：同添加设备对话框的「硬件归属」
export const SN_SOURCE = { vendor: '铭牌', platform: '没填，用资产编码代替', legacy: '回填生成' }
export const ACTION = { create: '登记', import: '导入', backfill: '回填', allocate: '分配给服务商', recall: '从服务商收回', transfer: '随项目换服务商',
  install: '配入项目', remove: '移出项目', replace: '更换', repair: '报修', return: '修好', scrap: '报废', register: '项目里登记' }
/** 列表上方的状态筛选（顺序即显示顺序）；online / offline 只在已安装里算 */
export const STATUS_FILTERS = [['', '全部'], ['in_stock', '在库'], ['allocated', '已分配'], ['installed', '已安装'], ['online', '在线'], ['offline', '离线'], ['repair', '维修中'], ['scrapped', '已报废']]

/** 运行状态三态：true 在线 / false 离线 / null 不适用（没装或没测点） */
export const runState = (a) => (a.online === true ? 'on' : a.online === false ? 'off' : 'na')
export const RUN = { on: ['在线', 'bg-[var(--ui-success)]'], off: ['离线', 'bg-destructive'], na: ['—', 'bg-muted-foreground/40'] }

/** 迁移回填的设备挂在编码 unregistered 的品牌下（registry.py backfill），型号号是「未登记网关」这类占位：
 *  列表上不显示占位型号号，主行写类别名、副行写「型号未登记」。按品牌编码判断（名称可改）；旧接口没有 code 时退回按名称 */
export const PLACEHOLDER_BRAND = 'unregistered'
export const isPlaceholder = (b) => (b?.code != null ? b.code === PLACEHOLDER_BRAND : b?.name === '未登记')
export function modelLabel(a) {
  const cat = a?.category?.name || ''
  if (isPlaceholder(a?.brand)) return { main: cat || '未登记设备', sub: '型号未登记', title: '迁移回填的设备，品牌和型号还没登记，可在编辑里补录', placeholder: true }
  return { main: `${a?.brand?.name ?? ''} ${a?.model?.model_no ?? ''}`.trim(), sub: cat, title: '', placeholder: false }
}

// ---------- 导入文件 ----------
export const MAX_IMPORT = 2000
/** 表头 → 接口字段。中文、英文都认，忽略大小写和空格 */
export const HEADERS = {
  category: ['类别', '类别编码', 'category'], brand: ['品牌', 'brand'], model: ['型号', '型号号', '厂家型号', 'model'], sn: ['sn', '序列号', '出厂编号'],
  mfg_date: ['出厂日期', 'mfg_date'], warranty_until: ['质保到期', '质保到期日', 'warranty_until'], mac: ['mac'], dev_eui: ['deveui', 'dev_eui'], note: ['备注', 'note'],
}
export const REQUIRED = ['category', 'brand', 'model', 'sn']
export const FIELD_NAME = { category: '类别', brand: '品牌', model: '型号', sn: 'SN', mfg_date: '出厂日期', warranty_until: '质保到期', mac: 'MAC', dev_eui: 'DevEUI', note: '备注' }
const hk = (s) => String(s ?? '').normalize('NFKC').replace(/^﻿/, '').replace(/\s+/g, '').toLowerCase()

/** CSV（RFC 4180：引号、引号内逗号 / 换行、"" 转义；容忍 BOM 和 CRLF）→ 二维数组 */
export function parseCsv(text) {
  const out = []; let row = [], cell = '', q = false
  const s = String(text || '').replace(/^﻿/, '')
  for (let i = 0; i < s.length; i++) {
    const ch = s[i]
    if (q) { if (ch === '"') { if (s[i + 1] === '"') { cell += '"'; i++ } else q = false } else cell += ch; continue }
    if (ch === '"') q = true
    else if (ch === ',') { row.push(cell); cell = '' }
    else if (ch === '\n' || ch === '\r') { if (ch === '\r' && s[i + 1] === '\n') i++; row.push(cell); out.push(row); row = []; cell = '' }
    else cell += ch
  }
  // 引号没闭合会把后面的行都吞进一个单元格，宁可报错也不静默少导
  if (q) throw new Error('CSV 里有没闭合的引号')
  if (cell !== '' || row.length) { row.push(cell); out.push(row) }
  return out
}

const pad = (n) => String(n).padStart(2, '0')
/** 单元格 → 字符串。Excel 日期（Date 对象）按本地日期转 YYYY-MM-DD；2026/9/1 这类写法也归一 */
export function cellText(v, isDate) {
  if (v == null) return ''
  // read-excel-file 给的日期是 UTC 零点，按 UTC 取年月日，UTC 以西的时区也不会少一天
  if (v instanceof Date) return isNaN(v) ? '' : `${v.getUTCFullYear()}-${pad(v.getUTCMonth() + 1)}-${pad(v.getUTCDate())}`
  let s = String(v).trim()
  if (isDate) { const m = s.match(/^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?$/); if (m) s = `${m[1]}-${pad(m[2])}-${pad(m[3])}` }
  return s
}

/**
 * 二维表（第一行表头）→ 接口要的 rows。cats：类别列表，类别列写中文名也换成编码。
 * 返回 { rows, lines, problems }：lines[i] = rows[i] 在文件里的行号（表头是第 1 行），整行空白的跳过；
 * problems 是文件级问题（缺必填列、超行数、没有数据行），有就不调接口。
 */
export function tableToRows(table, cats = []) {
  const problems = []
  const head = (table[0] || []).map(hk)
  const col = {}
  for (const [f, names] of Object.entries(HEADERS)) { const i = head.findIndex((h) => names.some((n) => hk(n) === h)); if (i >= 0) col[f] = i }
  const miss = REQUIRED.filter((f) => col[f] == null)
  if (miss.length) problems.push(`缺少必填列：${miss.map((f) => FIELD_NAME[f]).join('、')}（表头要有 ${REQUIRED.map((f) => HEADERS[f][0]).join(' / ')}）`)
  const byName = new Map(cats.flatMap((c) => [[hk(c.name), c.code], [hk(c.code), c.code]]))
  const rows = [], lines = []
  table.slice(1).forEach((r, i) => {
    if (!r || r.every((v) => cellText(v) === '')) return
    const o = {}
    for (const [f, ci] of Object.entries(col)) {
      const t = cellText(r[ci], f === 'mfg_date' || f === 'warranty_until')
      if (f === 'category') o[f] = byName.get(hk(t)) || t
      else if (t !== '' || f === 'note') o[f] = t
    }
    for (const f of REQUIRED) if (o[f] == null) o[f] = ''
    if (o.note == null) o.note = ''
    rows.push(o); lines.push(i + 2)
  })
  rows.forEach((o, i) => { for (const [k, n] of Object.entries(MAX_LEN)) if ((o[k] || '').length > n) problems.push(`第 ${lines[i]} 行「${FIELD_NAME[k]}」超过 ${n} 个字`) })
  if (!miss.length && !rows.length) problems.push('文件里没有数据行')
  if (rows.length > MAX_IMPORT) problems.push(`一次最多导入 ${MAX_IMPORT} 行，这个文件有 ${rows.length} 行，请拆成几个文件`)
  return { rows, lines, problems }
}

/** 接口报错里的「第 N 行」是数据行序号（从 1 起），换成文件行号，和报告的「文件行」列对齐 */
/** 接口字段长度上限（后端 ImportRow），超了整包 422；前端先逐行查出来 */
export const MAX_LEN = { category: 40, brand: 80, model: 80, sn: 80, mac: 40, dev_eui: 40, note: 200 }
export const fileLineMsg = (msg, lines) => String(msg ?? '').replace(/第 ?(\d+) ?行/g, (x, n) => (lines?.[n - 1] ? `第 ${lines[n - 1]} 行` : x))

/** 下载用的 CSV 模板（带 BOM，Excel 直接打开不乱码） */
export const TEMPLATE_CSV = '﻿类别,品牌,型号,SN,出厂日期,质保到期,MAC,DevEUI,备注\n电表,正泰,DTSU666,2311050123,2026-09-01,2028-09-01,,,11 月到货\n'
