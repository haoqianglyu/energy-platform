<script setup>
// 平台设置页「AI 问答用量」：谁问得多、谁老问和平台无关的。只在 AI_CHAT_SCOPE 开着且是平台管理员时出现（Settings.vue 判断）；只有数，没有问题原文。
import { computed, ref, watch } from 'vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { api, errText } from '../api.js'

const RANGES = [['today', '今天'], ['7d', '近 7 天'], ['30d', '近 30 天']]
const CATS = { write: '写作翻译', code: '编程', chat: '闲聊', general: '其他', inject: '改规则' }
const range = ref('7d'), data = ref(null), err = ref(''), loading = ref(false)
let seq = 0
async function load() {
  const my = ++seq
  loading.value = true; err.value = ''
  try {
    const d = await api.aiChatUsage(range.value)
    if (my === seq) data.value = d
  } catch (e) {
    if (my === seq) { data.value = null; err.value = `加载失败（${errText(e)}）` }
  } finally { if (my === seq) loading.value = false }
}
watch(range, load, { immediate: true })

const when = (t) => (t ? new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false, month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—')
const pct = (r) => (r.asked ? `${Math.round((r.blocked / r.asked) * 100)}%` : '—')
const cats = (r) => Object.entries(CATS).filter(([k]) => r.by_category?.[k]).map(([k, v]) => `${v} ${r.by_category[k]}`).join('，') || '—'
const money = (v) => (v > 0 && v < 0.01 ? '<0.01' : v.toFixed(2))
const rows = computed(() => (data.value ? [...data.value.accounts, ...(data.value.accounts.length ? [{ ...data.value.total, sum: true }] : [])] : []))
const name = (r) => (r.sum ? `合计（${data.value.users} 人）` : r.login)
</script>

<template>
  <section class="rounded-lg border" data-testid="ai-usage">
    <div class="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-4">
      <div class="min-w-0">
        <h2 class="font-medium">AI 问答用量</h2>
        <p class="mt-0.5 text-sm text-muted-foreground">和平台无关的问题会被拦下，不花主模型的钱。这里只有次数，不显示问题内容。</p>
      </div>
      <div role="group" aria-label="时间范围" class="flex gap-1">
        <Button v-for="[k, t] in RANGES" :key="k" size="sm" :variant="range === k ? 'secondary' : 'ghost'" :aria-pressed="range === k"
          class="max-sm:h-10" :data-testid="`ai-usage-${k}`" @click="range = k">{{ t }}</Button>
      </div>
    </div>
    <p v-if="err" class="flex items-center gap-3 px-5 py-4 text-sm text-destructive">{{ err }}<Button variant="outline" size="sm" @click="load">重试</Button></p>
    <Skeleton v-else-if="!data" class="m-5 h-24" />
    <p v-else-if="!rows.length" class="px-5 py-6 text-sm text-muted-foreground" data-testid="ai-usage-empty">这段时间没有人用过 AI 问答。</p>
    <div v-else :aria-busy="loading" :class="loading && 'opacity-60'">
      <table class="hidden w-full text-sm md:table">
        <thead class="text-left text-xs text-muted-foreground">
          <tr class="border-b">
            <th class="px-5 py-2.5 font-normal">账号</th>
            <th class="px-3 py-2.5 text-right font-normal">提问</th>
            <th class="px-3 py-2.5 text-right font-normal">被拦</th>
            <th class="px-3 py-2.5 text-right font-normal">占比</th>
            <th class="px-3 py-2.5 text-right font-normal" title="一句里夹了无关的要求：相关的答了，无关的没答">夹带</th>
            <th class="px-3 py-2.5 font-normal">拦的是什么</th>
            <th class="px-3 py-2.5 text-right font-normal">估算费用（元）</th>
            <th class="px-5 py-2.5 text-right font-normal">最近被拦</th>
          </tr>
        </thead>
        <tbody class="divide-y">
          <tr v-for="r in rows" :key="r.sum ? '' : r.login" :class="r.sum && 'bg-muted/30 font-medium'" :data-testid="r.sum ? 'ai-usage-total' : 'ai-usage-row'">
            <td class="px-5 py-2.5 break-all">{{ name(r) }}</td>
            <td class="px-3 py-2.5 text-right tabular-nums">{{ r.asked }}</td>
            <td class="px-3 py-2.5 text-right tabular-nums">{{ r.blocked }}</td>
            <td class="px-3 py-2.5 text-right tabular-nums">{{ pct(r) }}</td>
            <td class="px-3 py-2.5 text-right tabular-nums">{{ r.mixed }}</td>
            <td class="px-3 py-2.5">{{ cats(r) }}</td>
            <td class="px-3 py-2.5 text-right tabular-nums">{{ money(r.cost_cny_est) }}</td>
            <td class="px-5 py-2.5 text-right whitespace-nowrap tabular-nums">{{ when(r.last_blocked_at) }}</td>
          </tr>
        </tbody>
      </table>
      <ul class="divide-y text-sm md:hidden">
        <li v-for="r in rows" :key="r.sum ? '' : r.login" class="flex flex-col gap-1 px-5 py-3" :class="r.sum && 'bg-muted/30'">
          <div class="flex items-baseline justify-between gap-3">
            <span class="min-w-0 font-medium break-all">{{ name(r) }}</span>
            <span class="shrink-0 tabular-nums">被拦 {{ r.blocked }} / 提问 {{ r.asked }}</span>
          </div>
          <div class="text-xs text-muted-foreground">占比 {{ pct(r) }} · 夹带 {{ r.mixed }} · {{ money(r.cost_cny_est) }} 元<template v-if="r.last_blocked_at"> · 最近被拦 {{ when(r.last_blocked_at) }}</template></div>
          <div v-if="r.blocked" class="text-xs text-muted-foreground">{{ cats(r) }}</div>
        </li>
      </ul>
      <p v-if="data.users > data.accounts.length" class="border-t px-5 py-2.5 text-xs text-muted-foreground">只列被拦最多的 {{ data.accounts.length }} 人，合计含全部 {{ data.users }} 人。</p>
    </div>
  </section>
</template>
