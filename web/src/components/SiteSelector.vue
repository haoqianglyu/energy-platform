<script setup>
// 站点选择器（Fable 规格，11-12 业主「下拉太乱」后重做）。树来自 GET /api/stations（只含当前用户可见的站），
// 顺序 = 后端给的显式顺序（实验台第一），前端不再按名称排序。
// - ≤ 8 站：分组列表（分厂 = 不可点的组标题，站 = 可选行）；> 8 站：顶部搜索框 + 「最近」置顶组（最多 3 个）
// - 多级组织：组标题写路径「华东 / 一厂」，可折叠，不做级联
// - 状态点：绿 = 在线、灰空心 = 等待接入、红 = 离线（文字只在 tooltip 里）；「模拟」用描边徽标，整组都是模拟只在组标题标一次
// - 手机（≤ 600px）：底部抽屉全宽 80vh，搜索框常驻
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { stations, stationId, selectStation, recentStations } from '../store.js'

const SEARCH_MIN = 9
const open = ref(false)
const root = ref(null)
const panel = ref(null)
const q = ref('')
const collapsed = ref(new Set())
const mq = window.matchMedia('(max-width:600px)')
const mobile = ref(mq.matches)
const onMq = (e) => { mobile.value = e.matches }

const clean = (s) => String(s ?? '').replace(/\s*[（(]模拟[)）]\s*$/, '')
const tenant = computed(() => stations.value?.tenant?.name || stations.value?.tree?.[0]?.name || '')
const flat = computed(() => (stations.value?.stations || []).map((s) => ({
  ...s, label: clean(s.name), org: (s.path || []).slice(1, -1).map(clean).join(' / '),
  simulated: s.simulated ?? /（模拟）$/.test(s.name || ''),
})))
const byId = computed(() => new Map(flat.value.map((s) => [s.id, s])))

// 树 → 组：每个直接挂站的 org_unit 一组，标题 = 组织路径（不含集团）
const groups = computed(() => {
  const out = []
  const walk = (n, path) => {
    const here = n.type === 'org_unit' ? [...path, clean(n.name)] : path
    const sts = (n.children || []).filter((c) => c.type === 'station').map((c) => byId.value.get(c.id)).filter(Boolean)
    if (sts.length) {
      const allSim = n.simulated ?? sts.every((s) => s.simulated)
      out.push({ key: `${n.type}:${n.id}`, title: here.join(' / ') || clean(n.name), depth: here.length, sim: allSim && sts.every((s) => s.simulated), stations: sts })
    }
    for (const c of n.children || []) if (c.type !== 'station') walk(c, here)
  }
  for (const t of stations.value?.tree || []) walk(t, [])
  return out
})
const multiLevel = computed(() => groups.value.some((g) => g.depth > 1))
const searchable = computed(() => mobile.value || flat.value.length >= SEARCH_MIN)
const recent = computed(() => (flat.value.length >= SEARCH_MIN
  ? recentStations.value.map((id) => byId.value.get(id)).filter(Boolean).slice(0, 3) : []))
const results = computed(() => {
  const k = q.value.trim().toLowerCase()
  if (!k) return null
  return flat.value.filter((s) => [s.label, s.code, s.org, ...(s.path || [])].some((x) => String(x || '').toLowerCase().includes(k)))
})
const current = computed(() => byId.value.get(stationId.value))

function status(s) {
  if (!s) return { cls: 'off', text: '' }
  if (s.status === 'pending') return { cls: 'pending', text: '等待接入：测点尚未上报数据' }
  if (s.online === true) return { cls: 'good', text: '在线' }
  if (s.online === false) return { cls: 'crit', text: '离线：网关超时未上报' }
  return { cls: 'unknown', text: '状态未知' }
}
const tip = (s) => [s.label, status(s).text, s.simulated ? '模拟站（数据来自模拟器）' : ''].filter(Boolean).join(' · ')

function toggleGroup(g) {
  if (!multiLevel.value) return
  const c = new Set(collapsed.value)
  c.has(g.key) ? c.delete(g.key) : c.add(g.key)
  collapsed.value = c
}
function pick(id) { selectStation(id); close() }
function close() { open.value = false; q.value = '' }
async function toggle() {
  open.value = !open.value
  if (open.value) {
    await nextTick()
    const el = panel.value?.querySelector(searchable.value && !mobile.value ? '.sp-search input' : '.sp-row.on') || panel.value?.querySelector('.sp-row')
    el?.focus({ preventScroll: false })
  }
}
function onPanelKey(e) {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
  const rows = [...(panel.value?.querySelectorAll('.sp-search input, .sp-row') || [])]
  const i = rows.indexOf(document.activeElement)
  const n = rows[Math.max(0, Math.min(rows.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))]
  if (n) { e.preventDefault(); n.focus() }
}
watch(stationId, () => { if (open.value) close() })
const onDoc = (e) => { if (open.value && root.value && !root.value.contains(e.target)) close() }
const onKey = (e) => { if (e.key === 'Escape' && open.value) { close(); root.value?.querySelector('.site-btn')?.focus() } }
onMounted(() => { document.addEventListener('click', onDoc); document.addEventListener('keydown', onKey); mq.addEventListener('change', onMq) })
onBeforeUnmount(() => { document.removeEventListener('click', onDoc); document.removeEventListener('keydown', onKey); mq.removeEventListener('change', onMq) })
</script>

<template>
  <div class="site" ref="root">
    <button type="button" class="site-btn" :aria-expanded="open" aria-haspopup="listbox"
            :title="current ? `${current.path?.map(clean).join(' / ')} · ${status(current).text}` : ''" @click.stop="toggle">
      <i v-if="current" class="sp-dot" :class="`sp-${status(current).cls}`" aria-hidden="true"></i>
      <span class="sp-btn-name">{{ current ? current.label : stations ? '无可见站点' : '加载中…' }}</span>
      <span v-if="current?.org" class="sp-btn-org">{{ current.org }}</span>
      <span class="caret" aria-hidden="true">▾</span>
    </button>
    <template v-if="open">
      <div v-if="mobile" class="sp-scrim" aria-hidden="true" @click="close"></div>
      <div ref="panel" class="sp-panel" :class="{ 'sp-sheet': mobile }" role="dialog" aria-label="选择站点" @keydown="onPanelKey" @click.stop>
        <div class="sp-head"><span class="sp-tenant">{{ tenant }}</span><button v-if="mobile" type="button" class="sp-close" aria-label="关闭" @click="close">✕</button></div>
        <div v-if="searchable" class="sp-search">
          <input v-model="q" type="search" placeholder="搜索站点 / 分厂 / 编码" aria-label="搜索站点" autocomplete="off" />
        </div>
        <div class="sp-body" role="listbox" aria-label="站点">
          <!-- 搜索结果：平铺，主文字下加路径 -->
          <template v-if="results">
            <button v-for="s in results" :key="'r' + s.id" type="button" role="option" class="sp-row sp-row-2" :class="{ on: s.id === stationId }"
                    :aria-selected="s.id === stationId" :title="tip(s)" @click="pick(s.id)">
              <i class="sp-dot" :class="`sp-${status(s).cls}`" aria-hidden="true"></i>
              <span class="sp-txt"><span class="sp-name">{{ s.label }}</span><small class="sp-path">{{ s.org }}</small></span>
              <span v-if="s.simulated" class="sp-badge">模拟</span>
              <span class="sp-check" aria-hidden="true">{{ s.id === stationId ? '✓' : '' }}</span>
            </button>
            <div v-if="!results.length" class="sp-empty">没有匹配的站点</div>
          </template>
          <template v-else>
            <div v-if="recent.length" class="sp-group" role="group" aria-label="最近">
              <div class="sp-gh">最近</div>
              <button v-for="s in recent" :key="'m' + s.id" type="button" role="option" class="sp-row" :class="{ on: s.id === stationId }"
                      :aria-selected="s.id === stationId" :title="tip(s)" @click="pick(s.id)">
                <i class="sp-dot" :class="`sp-${status(s).cls}`" aria-hidden="true"></i>
                <span class="sp-name">{{ s.label }}</span>
                <span v-if="s.simulated" class="sp-badge">模拟</span>
                <span class="sp-check" aria-hidden="true">{{ s.id === stationId ? '✓' : '' }}</span>
              </button>
            </div>
            <div v-for="g in groups" :key="g.key" class="sp-group" role="group" :aria-label="g.title">
              <component :is="multiLevel ? 'button' : 'div'" :type="multiLevel ? 'button' : undefined" class="sp-gh"
                         :class="{ 'sp-gh-btn': multiLevel }" :aria-expanded="multiLevel ? !collapsed.has(g.key) : undefined" @click="toggleGroup(g)">
                <span v-if="multiLevel" class="sp-fold" aria-hidden="true">{{ collapsed.has(g.key) ? '▸' : '▾' }}</span>
                <span class="sp-gt">{{ g.title }}</span>
                <span v-if="g.sim" class="sp-badge" title="本分厂所有站都是模拟站">模拟</span>
              </component>
              <template v-if="!collapsed.has(g.key)">
                <button v-for="s in g.stations" :key="s.id" type="button" role="option" class="sp-row" :class="{ on: s.id === stationId }"
                        :aria-selected="s.id === stationId" :title="tip(s)" @click="pick(s.id)">
                  <i class="sp-dot" :class="`sp-${status(s).cls}`" aria-hidden="true"></i>
                  <span class="sp-name">{{ s.label }}</span>
                  <span v-if="s.simulated && !g.sim" class="sp-badge">模拟</span>
                  <span class="sp-check" aria-hidden="true">{{ s.id === stationId ? '✓' : '' }}</span>
                </button>
              </template>
            </div>
            <div v-if="!groups.length" class="sp-empty">没有可见的站点</div>
          </template>
        </div>
      </div>
    </template>
  </div>
</template>

<style>
[data-theme="dark"]{--sp-sec:#8b949e}
:is([data-theme="light"],[data-theme="warm"]){--sp-sec:#6b7280}
.site{position:relative;white-space:nowrap}
.site .site-btn{display:flex;align-items:center;gap:6px;max-width:240px;min-width:0;color:var(--ink-1)}
.sp-btn-name{font-size:14px;font-weight:500;overflow:hidden;text-overflow:ellipsis;min-width:0;flex:0 1 auto}
.sp-btn-org{font-size:12px;color:var(--sp-sec);overflow:hidden;text-overflow:ellipsis;min-width:0;flex:0 10 auto}
.sp-dot{flex:0 0 6px;width:6px;height:6px;border-radius:50%;background:var(--st-off);box-sizing:border-box}
.sp-good{background:var(--st-good)}
.sp-crit{background:var(--st-crit)}
.sp-pending{background:transparent;border:1.5px solid var(--st-off);width:7px;height:7px;flex-basis:7px}
.sp-unknown,.sp-off{background:var(--st-off)}

.sp-panel{position:absolute;top:calc(100% + 6px);left:0;width:320px;max-height:min(480px,70vh);overflow-y:auto;overscroll-behavior:contain;
  background:var(--panel);border:1px solid var(--line);box-shadow:0 8px 24px rgba(0,0,0,.22);z-index:45;color:var(--ink-1);white-space:normal;padding-bottom:4px}
:is([data-theme="light"],[data-theme="warm"]) .sp-panel{border-radius:8px}
[data-theme="dark"] .sp-panel{border-radius:2px}
.sp-head{display:flex;align-items:center;justify-content:space-between;padding:10px 12px 6px;font-size:12px;font-weight:500;color:var(--sp-sec)}
.sp-tenant{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sp-close{width:40px;height:40px;margin:-10px -8px -10px 0;font-size:16px;color:var(--ink-2)}
.sp-search{position:sticky;top:0;z-index:3;padding:4px 12px 8px;background:var(--panel)}
.sp-search input{width:100%;height:32px;padding:0 10px;font:inherit;font-size:14px;color:var(--ink-1);background:var(--page);border:1px solid var(--line);border-radius:6px;outline:none}
.sp-search input:focus{border-color:var(--series-1)}
.sp-group+.sp-group{border-top:1px solid var(--line);margin-top:4px;padding-top:4px}
.sp-gh{position:sticky;top:0;z-index:2;display:flex;align-items:center;gap:6px;width:100%;height:28px;padding:0 12px;
  font-size:12px;font-weight:500;color:var(--sp-sec);background:var(--panel);text-align:left}
.sp-search+.sp-body .sp-gh{top:44px}
.sp-gh-btn{cursor:pointer}
.sp-gh-btn:hover{color:var(--ink-1)}
.sp-fold{width:10px;font-size:12px}
.sp-gt{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;min-width:0}
.sp-row{position:relative;display:flex;align-items:center;gap:8px;width:100%;min-height:36px;padding:0 12px;text-align:left;color:var(--ink-1);font-size:14px;font-weight:400}
.sp-row:hover{background:color-mix(in srgb,var(--ink-1) 6%,transparent)}
.sp-row.on{font-weight:500}
.sp-row.on::before{content:"";position:absolute;left:0;top:6px;bottom:6px;width:2px;background:var(--series-1)}
.sp-row-2{padding-top:6px;padding-bottom:6px}
.sp-name{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sp-txt{flex:1;min-width:0;display:flex;flex-direction:column}
.sp-txt .sp-name{flex:none}
.sp-path{font-size:12px;color:var(--sp-sec);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sp-badge{flex:none;font-size:11px;line-height:16px;padding:0 5px;border:1px solid var(--axisline);border-radius:3px;color:var(--sp-sec);font-weight:400}
.sp-check{flex:0 0 14px;text-align:right;color:var(--series-1);font-weight:600}
.sp-empty{padding:12px;font-size:12px;color:var(--sp-sec)}
.sp-scrim{position:fixed;inset:0;background:rgba(0,0,0,.4);z-index:44}
/* 手机：底部抽屉 */
.sp-panel.sp-sheet{position:fixed;left:0;right:0;bottom:0;top:auto;width:100%;height:80vh;max-height:80vh;border-radius:12px 12px 0 0;
  box-shadow:0 -8px 28px rgba(0,0,0,.3);padding-bottom:max(8px,env(safe-area-inset-bottom))}
.sp-sheet .sp-head{font-size:13px;padding:12px 16px 4px}
.sp-sheet .sp-search{padding:4px 16px 10px}
.sp-sheet .sp-search input{height:40px;font-size:16px}
.sp-sheet .sp-search+.sp-body .sp-gh{top:54px}
.sp-sheet .sp-row{min-height:44px}
.sp-sheet .sp-gh-btn{min-height:40px}
/* 窄屏菜单里（601–900px）：从右侧展开，不超出屏幕 */
.mmenu-row .sp-panel:not(.sp-sheet){left:auto;right:0;max-width:calc(100vw - 40px)}
@media (max-width:600px){
  .sp-btn-org{display:none}
  .site .site-btn{min-height:40px}
}
</style>
