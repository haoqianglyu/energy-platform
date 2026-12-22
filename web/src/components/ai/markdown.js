// AI 回答的排版：只认段落、粗体、小标题、两种列表、表格，其余当普通文字。不出 HTML（不用 v-html），由 AiMarkdown.vue 画。
import { splitNumbers, TOKEN_CHAT } from '../../ai.js'

const SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/
const cells = (l) => l.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim())
const NUMERIC = /^[-−+]?\s*[\d,]+(?:\.\d+)?\s*[^\d\s]{0,6}$|^[—–-]$/

/** 原文 → 块：{t:'p', lines} / {t:'h', text} / {t:'ul'|'ol', items, start} / {t:'table', head, rows, num: [每列是不是数]} */
export function parseBlocks(src) {
  const lines = String(src ?? '').replace(/\r\n?/g, '\n').split('\n')
  const out = []
  let open = false   // 上一行是不是还能接着写的段落 / 列表
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i], last = out[out.length - 1]
    if (!l.trim()) { open = false; continue }
    if (l.includes('|') && SEP.test(lines[i + 1] || '') && lines[i + 1].includes('|')) {
      const head = cells(l), rows = []
      for (i += 2; i < lines.length && lines[i].includes('|') && lines[i].trim(); i++) rows.push(head.map((_, k) => cells(lines[i])[k] ?? ''))
      i--
      out.push({ t: 'table', head, rows, num: head.map((_, k) => k > 0 && rows.length > 0 && rows.every((r) => NUMERIC.test(r[k]))) })
      open = false
      continue
    }
    const h = /^\s*#{1,6}\s+(.+?)\s*#*$/.exec(l) || /^\s*\*\*([^*]+)\*\*\s*[:：]?\s*$/.exec(l)
    if (h) { out.push({ t: 'h', text: h[1].replace(/\*\*/g, '') }); open = false; continue }
    const li = /^\s*(?:([-*•])|(\d{1,3})[.、)])\s+(.+)$/.exec(l)
    if (li) {
      const t = li[1] ? 'ul' : 'ol'
      if (last?.t === t) last.items.push(li[3])   // 列表项之间空一行也算同一个列表
      else out.push({ t, items: [li[3]], ...(t === 'ol' ? { start: Number(li[2]) } : {}) })
      open = false
      continue
    }
    if (open && last?.t === 'p') last.lines.push(l.trim())
    else out.push({ t: 'p', lines: [l.trim()] })
    open = true
  }
  return out
}

/** 一段文字 → [{b: 是否粗体, s: 文字, n?, u?}]；带 n 的是「数字 + 单位」，s 保持原样 */
export function inline(text) {
  const plain = String(text ?? '').replace(/!?\[([^\]]*)\]\([^)\s]*\)/g, '$1')
  return plain.split(/(\*\*[^*]+\*\*)/).filter(Boolean).flatMap((part) => {
    const b = /^\*\*[^*]+\*\*$/.test(part), s = b ? part.slice(2, -2) : part
    let pos = 0
    return splitNumbers(s, [], TOKEN_CHAT).map((x) => {
      if (x.t === 'text') { pos += x.s.length; return { b, s: x.s } }
      const from = pos
      pos += x.n.length
      if (x.u) pos = s.indexOf(x.u, pos) + x.u.length
      return { b, s: s.slice(from, pos), n: x.n, u: x.u }
    })
  })
}
