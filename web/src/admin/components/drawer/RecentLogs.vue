<script setup>
// 抽屉里的「最近操作」：最近 5 条操作日志。范围和字段由 /api/admin/audit 按角色裁剪；没有日志就整块不出。
import { ref, watch } from 'vue'
import { api } from '../../api.js'

const props = defineProps({ params: { type: Object, required: true } })
const items = ref([])
let gen = 0
watch(() => JSON.stringify(props.params), async () => {
  const my = ++gen; items.value = []
  try { const r = await api.audit({ ...props.params, page: 1, page_size: 5 }); if (my === gen) items.value = (r.items || []).slice(0, 5) } catch { if (my === gen) items.value = [] }
}, { immediate: true })
const fmt = (t) => new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
</script>

<template>
  <section v-if="items.length" data-testid="drawer-logs">
    <h3 class="mb-2 text-sm font-medium">最近操作</h3>
    <ol class="flex flex-col divide-y rounded-md border text-sm">
      <li v-for="it in items" :key="it.id" class="flex items-baseline justify-between gap-3 px-3 py-2">
        <div class="min-w-0">
          <div class="truncate">{{ it.action_name || it.action }}<span v-if="it.result && it.result !== 'ok'" class="ml-1.5 text-xs text-destructive">未成功</span></div>
          <div class="truncate text-xs text-muted-foreground">{{ it.actor_name || it.actor_login || '—' }}</div>
        </div>
        <time class="shrink-0 text-xs tabular-nums text-muted-foreground" :datetime="it.at">{{ fmt(it.at) }}</time>
      </li>
    </ol>
  </section>
</template>
