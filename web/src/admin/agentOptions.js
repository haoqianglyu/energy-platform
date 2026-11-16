// 代理商下拉（列表分页规范第 7 项）：远程搜索 /api/admin/agents?view=brief&q=，每次最多 50 个；
// 已选中的那一个不在当前结果里时用 ids= 补回名字，触发器照常显示。
import { ref, computed, unref } from 'vue'
import { api } from './api.js'

export function useAgentOptions({ status = null, size = 50 } = {}) {
  const rows = ref([]), known = ref(new Map()), loading = ref(false)
  let timer = null, seq = 0
  const remember = (items) => { const m = new Map(known.value); for (const a of items) m.set(a.id, a); known.value = m }
  async function run(q) {
    const my = ++seq; loading.value = true
    try {
      const r = await api.agents({ view: 'brief', q: q || null, status, page_size: size })
      if (my !== seq) return
      remember(r.items); rows.value = r.items
    } catch { if (my === seq) rows.value = [] } finally { if (my === seq) loading.value = false }
  }
  function search(q = '') { clearTimeout(timer); const k = String(q || '').trim(); timer = setTimeout(() => run(k), k ? 250 : 0) }
  async function ensure(...ids) {
    const miss = ids.map((x) => Number(unref(x))).filter((x) => x && !known.value.has(x))
    if (!miss.length) return
    try { remember((await api.agents({ view: 'brief', ids: miss.join(','), page_size: 100 })).items) } catch { /* 名字补不回来就显示空 */ }
  }
  const byId = (id) => known.value.get(Number(unref(id)))
  // 选项 = 本次搜索结果 + 已选中项（不在结果里时补在最前）
  const options = (selected, map, keep = () => true) => computed(() => {
    const sel = byId(unref(selected)), out = rows.value.filter(keep)
    if (sel && !out.some((a) => a.id === sel.id)) out.unshift(sel)
    return out.map(map)
  })
  return { rows, loading, search, ensure, byId, options }
}
