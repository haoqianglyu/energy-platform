// 平台自检（GET /api/admin/system/status）的文字：每项一个名字、一个主要的数、一句补充。阈值在服务器脚本 scripts/ops-check.sh，这里只管怎么说。
export const OPS_NAME = { disk: '磁盘', memory: '内存', db: '数据库', ingest: '网关数据', backup: '备份', containers: '服务' }
export const OPS_LEVEL = { ok: '正常', warn: '要看一下', crit: '马上处理', unknown: '没查出来' }
// compose 服务名 → 干什么的；没列的（模拟站等）照原名
export const OPS_SERVICE = { db: '数据库', mosquitto: '网关接入', ingest: '数据入库', api: '平台接口', caddy: '网页入口', configd: '配置下发', automation: '规则判定', agent: 'AI', 'llm-relay': '大模型中转' }
const names = (l) => l.map((s) => OPS_SERVICE[s] || s).join('、')
const gb = (mb) => (mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb} MB`)
export const ago = (min) => (min < 1 ? '刚刚' : min < 60 ? `${min} 分钟前` : min < 2880 ? `${Math.floor(min / 60)} 小时前` : `${Math.floor(min / 1440)} 天前`)

/** 一项 → { value, note }；没查出来的只有名字和级别 */
export function opsText(c) {
  const full = c.id === 'db' && c.up && c.level !== 'ok'
  if (full) return { value: `连接 ${c.connections} / ${c.max_connections}`, note: '快用满了，满了平台就打不开' }
  if (c.level === 'unknown') return { value: '—', note: '这次没查出来' }
  switch (c.id) {
    case 'disk': return { value: `已用 ${c.used_pct}%`, note: c.inode_pct >= 90 ? `文件数也快满了（${c.inode_pct}%）` : '' }
    case 'memory': return { value: `可用 ${c.available_pct}%`, note: c.swap_pct >= 80 ? `交换分区已用 ${c.swap_pct}%` : '' }
    case 'db': return c.up ? { value: gb(c.size_mb), note: `连接 ${c.connections} / ${c.max_connections}` } : { value: '连不上', note: '' }
    case 'ingest': {
      if (!c.gateways && c.level === 'ok') return { value: '没有在用网关', note: '' }
      const last = c.last_min < 0 ? '从来没有' : ago(c.last_min)
      if (c.real_stuck && c.silent < c.gateways) return { value: '真网关全断了', note: '模拟站还有数据' }
      return { value: c.level === 'crit' ? '全部断了' : last, note: c.level === 'crit' ? (c.last_min < 0 ? '从来没有收到过' : `最近一条是 ${last}`) : `${c.gateways} 台在用网关${c.silent ? `，${c.silent} 台 10 分钟没数据` : ''}` }
    }
    case 'backup': return { value: c.hours == null ? '没有成功记录' : `上次成功 ${ago(c.hours * 60)}`, note: c.failed ? '最近一次失败了' : '' }
    case 'containers': {
      const down = c.down || [], again = c.restarted || []
      return { value: down.length ? `${names(down)} 没在运行` : `${c.running} 个在跑`, note: again.length ? `15 分钟内重启过：${names(again)}` : '' }
    }
    default: return { value: '', note: '' }
  }
}

// 出事先看哪里（只给平台管理员看，只写通用的）
const HINT = { disk: '磁盘：先清旧镜像和日志，再考虑扩容', memory: '内存：看哪个服务占得多，先重启它', db: '数据库：看 db 服务在不在跑、日志里报什么', ingest: '网关数据：先看「服务」一项，再看网关接入端口和证书',
  backup: '备份：看 newco-backup 这个定时服务的日志', containers: '服务：看它的日志，再重启' }
export const opsHints = (d) => (d.state === 'stale' ? ['下面是最后一次的结果。看 newco-ops 这个定时服务的日志；磁盘写满也会这样'] : (d.checks || []).filter((c) => c.level === 'crit').map((c) => HINT[c.id]))

/** 标题那一句 */
export function opsHead(d) {
  if (d.state === 'absent') return '服务器上还没装自检（deploy/ops/install.sh）'
  if (d.state === 'broken') return '自检结果读不了，到服务器上看一下'
  if (d.state === 'stale') return `自检停了，最后一次是 ${ago(Math.floor(d.age_s / 60))}`
  const pick = (f, t) => { const l = (d.checks || []).filter(f).map((c) => OPS_NAME[c.id]); return l.length ? [l.join('、') + t] : [] }
  return [...pick((c) => c.level === 'crit', '有问题'), ...pick((c) => ['warn', 'unknown'].includes(c.level), '要看一下')].join('，') || '都正常'
}
