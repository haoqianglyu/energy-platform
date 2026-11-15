<script setup>
// 站点切换（shadcn DropdownMenu 版，逻辑同 SiteSelector.vue）：树来自 GET /api/stations，顺序按后端；
// 分组 = 直接挂站的组织（标题写组织路径），≥ 9 站出搜索框；状态点：绿在线 / 红离线 / 空心等待接入 / 灰未知
import { ref, computed, watch } from 'vue'
import { ChevronsUpDown, Check, Search } from '@lucide/vue'
import { stations, stationId, selectStation } from '../../store.js'
import { cn } from '@/lib/utils'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'

defineOptions({ inheritAttrs: false })
const SEARCH_MIN = 9
const open = ref(false)
const q = ref('')
const clean = (s) => String(s ?? '').replace(/\s*[（(]模拟[)）]\s*$/, '')
const tenant = computed(() => stations.value?.tenant?.name || stations.value?.tree?.[0]?.name || '')
const flat = computed(() => (stations.value?.stations || []).map((s) => ({
  ...s, label: clean(s.name), org: (s.path || []).slice(1, -1).map(clean).join(' / '),
  simulated: s.simulated ?? /（模拟）$/.test(s.name || ''),
})))
const byId = computed(() => new Map(flat.value.map((s) => [s.id, s])))
const groups = computed(() => {
  const out = []
  const walk = (n, path) => {
    const here = n.type === 'org_unit' ? [...path, clean(n.name)] : path
    const sts = (n.children || []).filter((c) => c.type === 'station').map((c) => byId.value.get(c.id)).filter(Boolean)
    if (sts.length) out.push({ key: `${n.type}:${n.id}`, title: here.join(' / ') || clean(n.name), sim: sts.every((s) => s.simulated), stations: sts })
    for (const c of n.children || []) if (c.type !== 'station') walk(c, here)
  }
  for (const t of stations.value?.tree || []) walk(t, [])
  return out
})
const searchable = computed(() => flat.value.length >= SEARCH_MIN)
const shown = computed(() => {
  const k = q.value.trim().toLowerCase()
  if (!k) return groups.value
  const hit = flat.value.filter((s) => [s.label, s.code, s.org, ...(s.path || [])].some((x) => String(x || '').toLowerCase().includes(k)))
  return hit.length ? [{ key: 'search', title: '搜索结果', stations: hit }] : []
})
const current = computed(() => byId.value.get(stationId.value))
function status(s) {
  if (!s) return { cls: 'bg-muted-foreground', text: '' }
  if (s.status === 'pending') return { cls: 'border border-muted-foreground bg-transparent', text: '等待接入：测点尚未上报数据' }
  if (s.online === true) return { cls: 'bg-success', text: '在线' }
  if (s.online === false) return { cls: 'bg-destructive', text: '离线：网关超时未上报' }
  return { cls: 'bg-muted-foreground', text: '状态未知' }
}
const tip = (s) => [s.label, status(s).text, s.simulated ? '模拟站（数据来自模拟器）' : ''].filter(Boolean).join(' · ')
watch(open, (v) => { if (!v) q.value = '' })
</script>

<template>
  <DropdownMenu v-model:open="open" :modal="false">
    <DropdownMenuTrigger as-child>
      <button type="button" :title="current ? `${current.path?.map(clean).join(' / ')} · ${status(current).text}` : ''"
              v-bind="$attrs"
              class="flex h-[34px] min-w-0 max-w-[320px] shrink items-center gap-2 rounded-lg border bg-background pl-2 pr-2.5 text-[13px] shadow-xs outline-none transition-colors hover:bg-accent focus-visible:ring-3 focus-visible:ring-ring/50">
        <span class="inline-flex size-5 shrink-0 items-center justify-center rounded-[5px] bg-primary text-[10px] font-semibold text-primary-foreground">{{ (current?.label || '站').slice(0, 1) }}</span>
        <span class="truncate font-medium">{{ current ? current.label : stations ? '无可见站点' : '加载中…' }}</span>
        <span v-if="current?.org" class="truncate text-xs text-muted-foreground">{{ current.org }}</span>
        <span v-if="current" :class="cn('size-1.5 shrink-0 rounded-full', status(current).cls)" aria-hidden="true" />
        <ChevronsUpDown class="size-3.5 shrink-0 text-muted-foreground" />
      </button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="start" class="max-h-[min(480px,70vh)] w-80 overflow-y-auto">
      <DropdownMenuLabel class="text-xs font-medium text-muted-foreground">{{ tenant }}</DropdownMenuLabel>
      <div v-if="searchable" class="relative px-1 pb-1">
        <Search class="pointer-events-none absolute left-3.5 top-2 size-4 text-muted-foreground" />
        <input v-model="q" type="search" placeholder="搜索站点 / 分厂 / 编码" aria-label="搜索站点" autocomplete="off"
               class="h-8 w-full rounded-md border border-input bg-transparent pl-8 pr-2 text-sm outline-none focus-visible:border-ring" @keydown.stop />
      </div>
      <template v-for="(g, i) in shown" :key="g.key">
        <DropdownMenuSeparator v-if="i" />
        <DropdownMenuLabel class="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
          <span class="truncate">{{ g.title }}</span>
          <span v-if="g.sim" class="rounded-sm border px-1 text-[10.5px] font-normal" title="本组所有站都是模拟站">模拟</span>
        </DropdownMenuLabel>
        <DropdownMenuItem v-for="s in g.stations" :key="s.id" :title="tip(s)" @select="selectStation(s.id)">
          <span :class="cn('size-1.5 shrink-0 rounded-full', status(s).cls)" aria-hidden="true" />
          <span class="flex min-w-0 flex-1 flex-col"><span class="truncate">{{ s.label }}</span>
            <span v-if="g.key === 'search' && s.org" class="truncate text-xs text-muted-foreground">{{ s.org }}</span></span>
          <span v-if="s.simulated && !g.sim" class="rounded-sm border px-1 text-[10.5px] text-muted-foreground">模拟</span>
          <Check v-if="s.id === stationId" class="text-primary" />
        </DropdownMenuItem>
      </template>
      <div v-if="!shown.length" class="px-2 py-3 text-xs text-muted-foreground">{{ q ? '没有匹配的站点' : '没有可见的站点' }}</div>
    </DropdownMenuContent>
  </DropdownMenu>
</template>
