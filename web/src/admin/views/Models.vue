<script setup>
// 模型库（第 17 段）：设备模板与标准测点的只读清单（GET /api/admin/model-library，只给平台管理员）。
// 模板以 config/twin/templates.yaml 为准，这里不能增删改；3D 展示在看板的「模型库」页，管理平台不打包 three.js。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, watch } from 'vue'
import { Search, X, ChevronRight, ExternalLink } from '@lucide/vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import FacetFilter from '../components/FacetFilter.vue'
import { api, errText } from '../api.js'
import { dashboardUrl } from '../links.js'

const rows = ref(null), loadErr = ref(''), q = ref(''), open = ref(new Set()), fType = reactive(new Set())
const TYPE = { compressor: '空压机', tank: '储气罐', dryer: '干燥机', regulator: '调压阀', header: '分气包 / 分气块', vent: '放气阀', panel: '配电箱',
  flowmeter: '流量计', chiller: '冷水机组', pump: '水泵', tower: '冷却塔', gateway: '网关', meter: '电表', sensor: '传感器', part: '部件' }
const typeName = (t) => TYPE[t] || t
async function load() {
  try {
    const r = await api.modelLibrary()
    rows.value = Object.entries(r.templates || {}).map(([name, t]) => {
      const pts = Object.entries(t.points || {}).map(([k, p]) => ({ k, ...p }))
      return { name, label: t.label || name, type: t.type, model: t.model?.type || null, ports: (t.ports || []).length, pts, req: pts.filter((p) => p.required).length, extra: !!t.extra_points }
    })
  } catch (e) { loadErr.value = `加载失败（${errText(e)}）`; rows.value = [] }
}
load()
const facets = computed(() => {
  const r = rows.value || []
  return [{ key: 'type', label: '类型', set: fType, opts: [...new Set(r.map((x) => x.type))].map((v) => ({ v, t: typeName(v), n: r.filter((x) => x.type === v).length })) }]
})
const filtered = computed(() => {
  const k = q.value.trim().toLowerCase()
  return (rows.value || []).filter((x) => (!k || x.name.toLowerCase().includes(k) || x.label.toLowerCase().includes(k)) && (!fType.size || fType.has(x.type)))
})
watch([q, () => fType.size], () => { open.value = new Set() })
const toggle = (n) => { const s = new Set(open.value); s.has(n) ? s.delete(n) : s.add(n); open.value = s }
const anyFilter = computed(() => q.value || fType.size)
const LIB = dashboardUrl('/library')
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="models-page">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />模型库</h1>
        <p class="mt-1 max-w-2xl text-sm text-muted-foreground">孪生画面用到的设备模板与标准测点。模板在代码仓库里维护，这里只读。</p>
      </div>
      <Button as="a" :href="LIB" target="_blank" rel="noopener" variant="outline" data-testid="models-open-dashboard"><ExternalLink />在看板打开 3D 模型库</Button>
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <div class="relative w-full sm:w-80">
        <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input v-model="q" placeholder="搜索模板名或中文名…" class="pl-8" data-testid="models-search" />
      </div>
      <FacetFilter v-for="fc in facets" :key="fc.key" :fkey="fc.key" :label="fc.label" :set="fc.set" :opts="fc.opts" />
      <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="q = ''; fType.clear()">重置<X /></Button>
    </div>

    <div class="overflow-x-auto rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead class="w-8" /><TableHead class="sm:min-w-56">模板</TableHead><TableHead class="hidden sm:table-cell">类型</TableHead><TableHead class="hidden md:table-cell">3D 模型</TableHead>
            <TableHead class="text-right">标准测点</TableHead><TableHead class="hidden text-right sm:table-cell">必绑</TableHead><TableHead class="hidden text-right md:table-cell">接口</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 6" :key="i"><TableCell :colspan="7"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <template v-for="t in filtered" v-else :key="t.name">
            <TableRow class="cursor-pointer" :data-testid="`model-row-${t.name}`" :aria-expanded="open.has(t.name)" @click="toggle(t.name)">
              <TableCell class="pr-0"><ChevronRight class="size-4 text-muted-foreground transition-transform duration-150" :class="open.has(t.name) && 'rotate-90'" /></TableCell>
              <TableCell class="whitespace-normal"><div class="font-medium">{{ t.label }}</div><div class="text-xs text-muted-foreground sm:hidden">{{ typeName(t.type) }}</div></TableCell>
              <TableCell class="hidden whitespace-nowrap sm:table-cell">{{ typeName(t.type) }}</TableCell>
              <TableCell class="hidden whitespace-nowrap md:table-cell"><span v-if="t.model" class="font-mono text-xs">{{ t.model }}</span><span v-else class="text-muted-foreground">由宿主模型画</span></TableCell>
              <TableCell class="text-right whitespace-nowrap tabular-nums">{{ t.pts.length || '—' }}</TableCell>
              <TableCell class="hidden text-right tabular-nums sm:table-cell" :class="!t.req && 'text-muted-foreground'">{{ t.req || '—' }}</TableCell>
              <TableCell class="hidden text-right tabular-nums md:table-cell">{{ t.ports || '—' }}</TableCell>
            </TableRow>
            <TableRow v-if="open.has(t.name)" class="bg-muted/30 hover:bg-muted/30" :data-testid="`model-points-${t.name}`">
              <TableCell />
              <TableCell :colspan="6" class="max-w-0 py-3">
                <p class="mb-2 text-xs text-muted-foreground md:hidden">3D 模型 <span class="font-mono text-foreground">{{ t.model || '由宿主模型画' }}</span> · 接口 <span class="tabular-nums text-foreground">{{ t.ports || 0 }}</span><template v-if="t.req"> · 必绑 {{ t.req }}</template></p>
                <p v-if="!t.pts.length" class="text-sm text-muted-foreground">没有标准测点（纯管路部件，只在画面里出现）。</p>
                <div v-else class="overflow-x-auto"><table class="w-full max-w-2xl text-sm">
                  <thead class="text-xs text-muted-foreground"><tr><th class="py-1 pr-4 text-left font-normal">测点名</th><th class="py-1 pr-4 text-left font-normal">中文名</th><th class="py-1 pr-4 text-left font-normal">单位</th><th class="py-1 pr-4 text-right font-normal">小数位</th><th class="py-1 text-left font-normal">必绑</th></tr></thead>
                  <tbody>
                    <tr v-for="p in t.pts" :key="p.k" class="border-t border-border/60">
                      <td class="py-1.5 pr-4 font-mono text-xs">{{ p.k }}</td><td class="py-1.5 pr-4">{{ p.label }}</td><td class="py-1.5 pr-4 text-muted-foreground">{{ p.unit || '—' }}</td>
                      <td class="py-1.5 pr-4 text-right tabular-nums">{{ p.dp ?? '—' }}</td><td class="py-1.5"><Badge v-if="p.required" variant="secondary">必绑</Badge></td>
                    </tr>
                  </tbody>
                </table></div>
                <p v-if="t.extra" class="mt-2 text-xs text-muted-foreground">允许绑定模板以外的测点（个数按现场）。</p>
              </TableCell>
            </TableRow>
          </template>
          <TableRow v-if="rows && !filtered.length"><TableCell :colspan="7" class="h-24 text-center text-muted-foreground">{{ loadErr || '没有符合条件的模板' }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <div class="text-sm text-muted-foreground">共 {{ filtered.length }} 个模板</div>
  </div>
</template>
