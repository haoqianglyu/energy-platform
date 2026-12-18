<script setup>
// 设备台账「分级」：项目 → 区域 → 类别。电脑上是左边一棵树，手机上一级一级点进去（面包屑返回）。只出台数，设备列表还是外面那张表，按选中的节点筛。
// 台数来自设备列表接口的 facets（page_size=1）。区域层只在用电分类开着、自己看得到区域、而且真有设备划了区域时才出；选上级区域含下级。
import { ref, reactive, computed, watch, onMounted, nextTick } from 'vue'
import { ChevronRight, MapPin, Shapes, FolderClosed, LoaderCircle } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { api, errText } from '../api.js'
import { me } from '../me.js'
import { canSeeEnergy } from '../energy.js'

const props = defineProps({ stations: { type: Array, default: () => [] }, kinds: { type: Object, required: true }, sel: { type: Object, required: true }, hide: Boolean })   // sel = { sid, area, kind }，都是字符串或 null；hide = 手机上只留面包屑（正在搜索、或在看这一层全部）
const emit = defineEmits(['select'])
const top = ref(null), err = ref(''), projs = reactive({}), areaKinds = reactive({}), open = reactive(new Set())
const energy = computed(() => canSeeEnergy(me.value))
const facets = async (p, dims) => (await api.devices({ ...p, facets: dims, page_size: 1 })).facets || {}

async function loadTop() { err.value = ''; try { top.value = (await facets({}, 'station_id')).station_id || {} } catch (e) { err.value = errText(e) } }
async function loadProject(sid) {
  if (projs[sid]?.kinds || projs[sid]?.busy) return
  projs[sid] = { busy: true }
  try {
    const [f, a] = await Promise.all([facets({ station_id: sid }, energy.value ? 'area_id,kind' : 'kind'),
      energy.value ? api.energyAreas(sid).catch((e) => { if ([403, 404].includes(e?.status)) return null; throw e }) : null])
    projs[sid] = { kinds: f.kind || {}, areas: a?.items || [], direct: a ? f.area_id || {} : {} }
  } catch (e) { projs[sid] = { err: errText(e) } }
}
async function loadArea(sid, area) {
  const k = `${sid}/${area}`
  if (areaKinds[k]?.kinds || areaKinds[k]?.busy) return
  areaKinds[k] = { busy: true }
  try { areaKinds[k] = { kinds: (await facets({ station_id: sid, area_id: area }, 'kind')).kind || {} } } catch (e) { areaKinds[k] = { err: errText(e) } }
}
const load = (sid, area) => (area ? loadArea(sid, area) : loadProject(sid))
onMounted(loadTop)

const order = computed(() => new Map(props.stations.map((s, i) => [String(s.id), i])))
const nameOf = computed(() => new Map(props.stations.map((s) => [String(s.id), s.name])))
const projects = computed(() => Object.entries(top.value || {}).map(([v, n]) => ({ type: 'project', sid: v, area: null, kind: null, name: nameOf.value.get(v) || `项目 ${v}`, n }))
  .sort((a, b) => (order.value.get(a.sid) ?? 1e9) - (order.value.get(b.sid) ?? 1e9) || a.sid - b.sid))
const total = computed(() => projects.value.reduce((a, p) => a + p.n, 0))
/** 一个区域连下级一共几台 */
function rolled(p, id, seen = new Set()) { if (seen.has(id)) return 0; seen.add(id); return (p.direct[id] || 0) + p.areas.filter((a) => a.parent_id === id).reduce((n, a) => n + rolled(p, a.id, seen), 0) }
const byKind = (o, at) => Object.entries(o || {}).sort(([a, x], [b, y]) => y - x || (a < b ? -1 : 1)).map(([k, n]) => ({ type: 'kind', ...at, kind: k, name: props.kinds[k] || k, n }))
/** 某个节点下面一层：项目 → 区域（没有区域就直接是类别）；区域 → 下级区域 + 类别 */
function childrenOf(sid, area) {
  const p = projs[sid]
  if (!p?.kinds) return []
  const zones = (pid) => p.areas.filter((a) => (a.parent_id ?? null) === pid).map((a) => ({ type: 'area', sid, area: String(a.id), kind: null, name: a.name, n: rolled(p, a.id) })).filter((a) => a.n)
    .sort((a, b) => a.name.localeCompare(b.name, 'zh-CN', { numeric: true }))
  if (area) return [...(area === 'none' ? [] : zones(+area)), ...byKind(areaKinds[`${sid}/${area}`]?.kinds, { sid, area })]
  const z = zones(null)
  return z.length ? [...z, ...(p.direct.none ? [{ type: 'area', sid, area: 'none', kind: null, name: '未划区域', n: p.direct.none }] : [])] : byKind(p.kinds, { sid, area: null })
}
const stateOf = (sid, area) => (area && !projs[sid]?.err ? areaKinds[`${sid}/${area}`] || projs[sid] : projs[sid])
const key = (x) => `${x.sid}/${x.area || ''}/${x.kind || ''}`
const cur = computed(() => key({ sid: props.sel.sid || '', area: props.sel.area, kind: props.sel.kind }))
// 选中的节点一路展开；从地址栏直接进来也一样
watch([() => props.sel.sid, () => props.sel.area, () => projs[props.sel.sid]?.areas], async () => {
  const { sid, area } = props.sel
  if (!sid) return
  open.add(`${sid}//`); await loadProject(sid)
  if (!area) return
  loadArea(sid, area)
  for (let a = +area, i = 0; a && i < 32; i++) { open.add(`${sid}/${a}/`); if (String(a) !== area) loadArea(sid, String(a)); a = projs[sid]?.areas?.find((x) => x.id === a)?.parent_id }
  if (area === 'none') open.add(`${sid}/none/`)
}, { immediate: true })
function toggle(x) { const k = key(x); if (open.has(k)) open.delete(k); else { open.add(k); load(x.sid, x.area) } }
const pick = (x) => emit('select', { sid: x.sid || null, area: x.area || null, kind: x.kind || null })
const flat = computed(() => {
  const out = [], add = (x, depth) => { out.push({ ...x, depth, key: key(x) }); if (x.type === 'kind' || !open.has(key(x))) return
    const st = stateOf(x.sid, x.area); if (st?.busy || st?.err) out.push({ type: st.err ? 'err' : 'busy', key: `${key(x)}~`, depth: depth + 1, of: x, name: st.err })
    childrenOf(x.sid, x.area).forEach((y) => add(y, depth + 1)) }
  projects.value.forEach((p) => add(p, 0)); return out
})
// 手机：面包屑 + 当前这一层
const crumbs = computed(() => {
  const { sid, area, kind } = props.sel, out = [{ name: '全部项目', sid: null }]
  if (!sid) return out
  out.push({ name: nameOf.value.get(sid) || `项目 ${sid}`, sid })
  if (area === 'none') out.push({ name: '未划区域', sid, area })
  else if (area) { const up = []; for (let a = +area, i = 0; a && i < 32; i++) { const x = projs[sid]?.areas?.find((y) => y.id === a); up.unshift({ name: x?.name || '区域', sid, area: String(a) }); a = x?.parent_id } out.push(...up) }
  if (kind) out.push({ name: props.kinds[kind] || kind, sid, area, kind })
  return out
})
const level = computed(() => (props.sel.kind ? [] : props.sel.sid ? childrenOf(props.sel.sid, props.sel.area) : projects.value))
const levelState = computed(() => (props.sel.kind ? {} : props.sel.sid ? stateOf(props.sel.sid, props.sel.area) || { busy: true } : { busy: !top.value && !err.value, err: err.value }))
// 手机上点了一层，原来的按钮没了：焦点放到面包屑的当前这一级，键盘和读屏接得上
const here = ref(null); let moved = false
const step = (x) => { moved = true; pick(x) }
watch(cur, () => { if (moved) nextTick(() => here.value?.[0]?.focus()); moved = false })
const retry = () => (props.sel.sid ? load(props.sel.sid, projs[props.sel.sid]?.err ? null : props.sel.area) : loadTop())
const ICON = { project: FolderClosed, area: MapPin, kind: Shapes }
</script>

<template>
  <div class="min-w-0">
    <nav class="hidden max-h-[70vh] overflow-y-auto rounded-lg border p-1.5 text-sm md:block" aria-label="设备分级" data-testid="device-tree">
      <button type="button" class="flex h-8 w-full items-center justify-between gap-2 rounded-md px-2 hover:bg-muted" :class="!sel.sid && 'bg-accent font-medium'" :aria-current="!sel.sid || undefined" data-testid="tree-all" @click="pick({})"><span>全部项目</span><span class="text-xs text-muted-foreground tabular-nums">{{ top ? total : '' }}</span></button>
      <p v-if="err" class="px-2 py-1.5 text-xs text-destructive">没读出来：{{ err }}<Button variant="link" size="sm" class="h-auto p-0 pl-1" @click="loadTop">重试</Button></p>
      <LoaderCircle v-else-if="!top" class="m-2 size-4 animate-spin text-muted-foreground" aria-label="正在读取" />
      <ul v-else>
        <li v-for="x in flat" :key="x.key" :aria-level="x.depth + 1" :style="{ paddingLeft: `${x.depth * 14}px` }">
          <LoaderCircle v-if="x.type === 'busy'" class="my-1.5 ml-7 size-3.5 animate-spin text-muted-foreground" aria-label="正在读取" />
          <p v-else-if="x.type === 'err'" class="py-1 pl-7 text-xs text-destructive">没读出来<Button variant="link" size="sm" class="h-auto p-0 pl-1" @click="load(x.of.sid, projs[x.of.sid]?.err ? null : x.of.area)">重试</Button></p>
          <div v-else class="flex min-h-8 items-center rounded-md hover:bg-muted" :class="cur === x.key && 'bg-accent font-medium'">
            <button v-if="x.type !== 'kind'" type="button" class="grid h-8 w-6 shrink-0 place-items-center text-muted-foreground" :aria-expanded="open.has(x.key)" :aria-label="`${open.has(x.key) ? '收起' : '展开'}${x.name}`" :data-testid="`tree-toggle-${x.key}`" @click="toggle(x)"><ChevronRight class="size-3.5 transition-transform" :class="open.has(x.key) && 'rotate-90'" /></button>
            <span v-else class="w-6 shrink-0" />
            <button type="button" class="flex min-w-0 flex-1 items-center justify-between gap-2 py-1 pr-2 text-left" :aria-current="cur === x.key || undefined" :data-testid="`tree-${x.key}`" @click="pick(x)"><span class="min-w-0 truncate" :title="x.name">{{ x.name }}</span><span class="shrink-0 text-xs text-muted-foreground tabular-nums">{{ x.n }}<span class="sr-only"> 台</span></span></button>
          </div>
        </li>
      </ul>
      <p v-if="top && !projects.length" class="px-2 py-3 text-muted-foreground">还没有设备</p>
    </nav>

    <div class="flex min-w-0 flex-col gap-2 md:hidden" data-testid="device-drill">
      <nav class="flex min-w-0 flex-wrap items-center text-sm" aria-label="当前位置">
        <span v-for="(c, i) in crumbs" :key="i" class="inline-flex min-w-0 items-center"><ChevronRight v-if="i" class="size-3.5 shrink-0 text-muted-foreground" />
          <span v-if="i === crumbs.length - 1" ref="here" tabindex="-1" class="inline-flex min-h-10 min-w-0 items-center px-1 font-medium outline-none [overflow-wrap:anywhere]" aria-current="page">{{ c.name }}</span>
          <button v-else type="button" class="inline-flex min-h-10 min-w-10 items-center px-1 text-left text-muted-foreground underline underline-offset-4 decoration-muted-foreground/40 [overflow-wrap:anywhere]" :data-testid="`crumb-${i}`" @click="step(c)">{{ c.name }}</button></span>
      </nav>
      <ul v-if="!sel.kind && !hide" class="flex flex-col divide-y rounded-lg border">
        <li v-for="x in level" :key="key(x)"><button type="button" class="flex min-h-12 w-full min-w-0 items-center gap-3 px-3 py-2 text-left text-sm" :data-testid="`drill-${key(x)}`" @click="step(x)">
          <component :is="ICON[x.type]" class="size-4 shrink-0 text-muted-foreground" /><span class="min-w-0 flex-1 [overflow-wrap:anywhere]">{{ x.name }}</span><span class="shrink-0 text-muted-foreground tabular-nums">{{ x.n }} 台</span><ChevronRight class="size-4 shrink-0 text-muted-foreground" /></button></li>
        <li v-if="levelState.err" class="p-4 text-sm text-destructive">没读出来：{{ levelState.err }}<Button variant="link" class="h-10 px-1" @click="retry">重试</Button></li>
        <li v-else-if="levelState.busy" class="p-4"><LoaderCircle class="size-4 animate-spin text-muted-foreground" aria-label="正在读取" /></li>
        <li v-else-if="!level.length" class="p-4 text-center text-sm text-muted-foreground">这一层下面没有设备</li>
      </ul>
    </div>
  </div>
</template>
