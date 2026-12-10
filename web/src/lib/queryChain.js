// 地址栏写入的串行链（每个 router 一条，全页共用）：上一次 replace 落地（route.query 已更新）后再按最新地址栏算下一次。
// 同一 tick 里几处各写各的参数（列表的 q / page、项目详情的 ?tab=、设备配置的 ?gw= …）不会拿旧的 route.query 互相冲掉（PR #32 的教训）。
const tails = new WeakMap()

// run：真正去 replace 的函数，排到链尾才调（调的时候读到的是最新地址栏）
export function chainReplace(router, run) {
  const prev = tails.get(router)
  const p = (prev ? prev.then(run, run) : Promise.resolve().then(run)).catch(() => {})
  tails.set(router, p)
  p.then(() => { if (tails.get(router) === p) tails.delete(router) })
  return p
}

// 还有没落地的写入：这时地址栏变化可能是自己更早的一次写入，不能当成外部导航回读
export const queryBusy = (router) => tails.has(router)

// 改几个参数、别的原样留着；值为 null / undefined / '' 时删掉。排队期间已经离开了这一页（比如点进硬件详情）就不写，免得改到别的页的地址栏
export function patchQuery(router, extra) {
  const path = router.currentRoute.value.path
  return chainReplace(router, () => {
    if (router.currentRoute.value.path !== path) return
    const q = { ...(router.currentRoute.value.query || {}) }
    let changed = false
    for (const [k, v] of Object.entries(extra)) {
      const s = v == null || v === '' ? undefined : String(v)
      if (q[k] === s || (q[k] == null && s === undefined)) continue
      changed = true
      if (s === undefined) delete q[k]; else q[k] = s
    }
    return changed ? router.replace({ query: q }) : undefined
  })
}
