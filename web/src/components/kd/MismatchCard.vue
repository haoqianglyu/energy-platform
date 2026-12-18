<script setup>
// 总览「对不上的数」：总表和分表、设备和数据、点表和上报、网关上报和平台配置之间对不上的地方，逐条给原因和去处（接口 /api/stations/{站}/mismatches）。
// 开关 DATA_MISMATCH 关时 /api/stations 不带 mismatch，总览不挂这张卡、不发请求；列表是旧的、接口已经 404 时整张卡收起。
// 编号、测点名可能来自网关上报（不可信）：只用文字插值，进链接时编码。
import { computed, ref, watch } from 'vue'
import { ChevronRight, ExternalLink } from '@lucide/vue'
import { cn } from '@/lib/utils'
import { getMismatches } from '../../api/client.js'
import { stationId, pageOk } from '../../store.js'
import { user } from '../../auth.js'
import { usePolling } from '../../lib/usePolling.js'
import { adminUrl } from '../../admin/links.js'
import Fresh from './Fresh.vue'
import LevelBadge from './LevelBadge.vue'

const FOLD_N = 5
const TIER = [180, 600]   // 60 秒取一次，后端再缓存 60 秒
// 电量没比的原因：空状态也要说，免得读成「都核对过、没问题」
const SKIPPED = { no_total: '项目没有总表', no_sub: '项目没有分表', incomplete: '昨天有电表缺数', jumps: '昨天有电表读数跳变', small: '昨天用电不到 10 度' }
const data = ref(null), err = ref(false), gone = ref(false), all = ref(false)
let gen = 0
async function load() {
  const sid = stationId.value, my = ++gen
  if (sid == null || gone.value) return
  try {
    const r = await getMismatches(sid)
    if (my === gen) { data.value = r; err.value = false }
  } catch (e) {
    if (my !== gen) return
    if (e?.code === 'feature_disabled') { gone.value = true; return }
    err.value = true
    throw e   // 交给轮询退避
  }
}
usePolling(load, { interval: 60000, onError() {} })
watch(stationId, () => { gen++; data.value = null; err.value = false; gone.value = false; all.value = false; load().catch(() => {}) })   // 直接取：旧站的请求还挂着时轮询会等它

const items = computed(() => data.value?.items || [])
const shown = computed(() => (all.value ? items.value : items.value.slice(0, FOLD_N)))
const nAct = computed(() => items.value.filter((i) => i.level === 'act').length)
const skipped = computed(() => SKIPPED[data.value?.checks?.energy])
const canAdmin = computed(() => (user.value?.scopes || []).length > 0)
/** 点过去看什么：{ to } 看板内 / { href } 管理平台新标签 / null */
function linkOf({ type, code, gateway_id: gw }) {
  if (type === 'energy') return pageOk('energy_analysis') ? { text: '用能分析', to: { path: '/energy' } } : { text: '历史曲线', to: { path: '/history', query: { points: 'site:p_total', range: '24h' } } }
  if (!canAdmin.value) return null
  const q = (o) => new URLSearchParams({ station_id: String(stationId.value), ...o })
  return type === 'device' ? { text: '看设备', href: adminUrl(`/devices?${q({ q: code })}`) } : { text: '看网关', href: adminUrl(`/gateways?${q({ q: gw })}`) }
}
const rows = computed(() => shown.value.map((i) => ({ ...i, link: linkOf(i.target) })))
const LINK = 'inline-flex h-7 shrink-0 items-center gap-1 rounded-md px-2 text-xs font-medium hover:bg-accent max-[600px]:h-10 [&_svg]:size-3'
</script>

<template>
  <section v-if="!gone" class="rounded-xl border bg-card text-card-foreground shadow-xs" data-testid="mismatch">
    <div class="px-5 pt-4 max-[600px]:px-4">
      <h2 class="text-[15px] font-semibold leading-snug">对不上的数</h2>
      <p class="mt-0.5 text-[13px] text-muted-foreground"><template v-if="data && !data.pending && items.length">{{ nAct ? `${nAct}${data.truncated && nAct === items.length ? ' 条以上' : ' 条'}要处理` : '都是提醒' }} · 共 {{ data.total }} 条</template><template v-else>总表和分表、设备和数据、网关和平台配置互相核对</template><template v-if="data"> · <Fresh :at="data.computed_at" :tier="TIER" /></template></p>
    </div>
    <div class="px-5 pb-4 pt-3 max-[600px]:px-4">
      <p v-if="!data" class="text-[13px] text-muted-foreground" role="status">{{ err ? '核对结果加载失败，稍后自动重试' : '正在核对…' }}</p>
      <p v-else-if="data.pending" class="text-[13px] text-muted-foreground" data-testid="mismatch-pending">项目还在接入，接通后再核对</p>
      <template v-else>
        <div v-if="!items.length" data-testid="mismatch-empty">
          <p class="text-sm font-medium">没有对不上的数</p>
          <p class="mt-1 text-xs text-muted-foreground">已核对：{{ skipped ? '' : '总表和分表（昨天）、' }}设备数据、测点上报、网关多报</p>
        </div>
        <ul v-else class="flex flex-col divide-y rounded-[10px] border">
          <li v-for="i in rows" :key="i.id" class="grid grid-cols-[3.75rem_minmax(0,1fr)_auto] items-start gap-x-3 px-3.5 py-3 max-[600px]:grid-cols-[3.75rem_minmax(0,1fr)]" :data-testid="`mismatch-${i.kind}`">
            <LevelBadge :level="i.level === 'act' ? '要处理' : '提醒'" class="justify-self-start" />
            <div class="min-w-0">
              <div class="text-sm leading-[22px] font-medium [overflow-wrap:anywhere]">{{ i.title }}</div>
              <div class="mt-0.5 text-[13px] leading-relaxed [overflow-wrap:anywhere]">{{ i.reason }}</div>
              <div class="mt-0.5 text-xs leading-relaxed text-muted-foreground [overflow-wrap:anywhere]">{{ i.hint }}</div>
            </div>
            <template v-if="i.link">
              <router-link v-if="i.link.to" :to="i.link.to" :class="cn(LINK, 'max-[600px]:col-start-2 max-[600px]:-ml-2 max-[600px]:justify-self-start')">{{ i.link.text }}<ChevronRight /></router-link>
              <a v-else :href="i.link.href" target="_blank" rel="noopener" title="在管理平台打开" :class="cn(LINK, 'max-[600px]:col-start-2 max-[600px]:-ml-2 max-[600px]:justify-self-start')">{{ i.link.text }}<ExternalLink /></a>
            </template>
          </li>
        </ul>
        <p v-if="skipped" class="mt-2 text-xs text-muted-foreground" data-testid="mismatch-skipped">总表和分表没有比：{{ skipped }}</p>
      </template>
    </div>
    <div v-if="data && !data.pending && items.length > FOLD_N" class="flex items-center border-t px-5 py-2 text-[13px] text-muted-foreground max-[600px]:px-4">
      <span v-if="!all">另有 {{ data.total - FOLD_N }} 条</span><span v-else-if="data.truncated">只列前 {{ items.length }} 条</span>
      <button type="button" :class="cn(LINK, 'ml-auto -mr-2')" :aria-expanded="all" data-testid="mismatch-all" @click="all = !all">{{ all ? '收起' : data.truncated ? `查看前 ${items.length} 条` : `查看全部 ${items.length} 条` }}<ChevronRight :class="all && '-rotate-90'" /></button>
    </div>
  </section>
</template>
