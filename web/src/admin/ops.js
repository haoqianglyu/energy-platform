// 平台自检（GET /api/admin/system/status）的文字：每项一个名字、一个主要的数、一句补充。阈值在服务器脚本 scripts/ops-check.sh，这里只管怎么说。
export const OPS_NAME = { disk: '磁盘', memory: '内存', db: '数据库', ingest: '数据进来', backup: '备份', containers: '服务' }
export const OPS_LEVEL = { ok: '正常', warn: '要看一下', crit: '马上处理', unknown: '没查出来' }
// compose 服务名 → 干什么的；没列的（模拟站等）照原名
export const OPS_SERVICE = { db: '数据库', mosquitto: '网关接入', ingest: '数据入库', api: '平台接口', caddy: '网页入口', configd: '配置下发', automation: '规则判定', agent: 'AI', 'llm-relay': '大模型中转' }
const names = (l) => l.map((s) => OPS_SERVICE[s] || s).join('、')
const gb = (mb) => (mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb} MB`)
export const ago = (min) => (min < 1 ? '刚刚' : min < 60 ? `${min} 分钟前` : min < 2880 ? `${Math.floor(min / 60)} 小时前` : `${Math.floor(min / 1440)} 天前`)

/** 一项 → { value, note }；没查出来的只有名字和级别 */
export function opsText(c) {
  if (c.level === 'unknown') return { value: '—', note: '这次没查出来' }
  switch (c.id) {
    case 'disk': return { value: `已用 ${c.used_pct}%`, note: c.inode_pct >= 90 ? `文件数也快满了（${c.inode_pct}%）` : '' }
    case 'memory': return { value: `可用 ${c.available_pct}%`, note: c.swap_pct >= 80 ? `交换分区已用 ${c.swap_pct}%` : '' }
    case 'db': return c.up ? { value: gb(c.size_mb), note: `连接 ${c.connections} / ${c.max_connections}` } : { value: '连不上', note: '' }
    case 'ingest': {
      if (!c.gateways && c.level === 'ok') return { value: '没有在用网关', note: '' }
      const last = c.last_min < 0 ? '从来没有' : ago(c.last_min)
      if (c.level !== 'ok' && c.silent < c.gateways) return { value: '真网关全断了', note: `${c.real_silent} 台都没数据，模拟站还在` }
      return { value: c.level === 'crit' ? '全部断了' : last, note: c.level === 'crit' ? `最近一条是 ${last}` : `${c.gateways} 台在用网关${c.silent ? `，${c.silent} 台 10 分钟没数据` : ''}` }
    }
    case 'backup': return { value: c.hours == null ? '没有成功记录' : ago(c.hours * 60), note: c.failed ? '最近一次失败了' : '' }
    case 'containers': {
      const down = c.down || [], again = c.restarted || []
      return { value: down.length ? `${names(down)} 没在跑好` : `${c.running} 个在跑`, note: again.length ? `15 分钟内重启过：${names(again)}` : '' }
    }
    default: return { value: '', note: '' }
  }
}

/** 标题那一句 */
export function opsHead(d) {
  if (d.state === 'absent') return '还没有自检结果'
  if (d.state === 'stale') return `自检停了，最后一次是 ${ago(Math.floor(d.age_s / 60))}`
  const pick = (f, t) => { const l = d.checks.filter(f).map((c) => OPS_NAME[c.id]); return l.length ? [l.join('、') + t] : [] }
  return [...pick((c) => c.level === 'crit', '有问题'), ...pick((c) => ['warn', 'unknown'].includes(c.level), '要看一下')].join('，') || '都正常'
}
