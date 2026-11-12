<script setup>
// 层级站点选择器：集团 → 分厂（org_unit，可多级）→ 空压站。树来自 GET /api/stations，只含当前用户可见的站。
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { stations, stationId, selectStation } from '../store.js'

const open = ref(false)
const root = ref(null)

// 树拍平成带层级的行：分组行（集团 / 分厂）只显示，站行可选
const rows = computed(() => {
  const out = []
  const walk = (n, lv) => {
    out.push({ ...n, lv, key: `${n.type}:${n.id}` })
    for (const ch of n.children || []) walk(ch, lv + 1)
  }
  for (const t of stations.value?.tree || []) walk(t, 0)
  return out
})
const current = computed(() => (stations.value?.stations || []).find((s) => s.id === stationId.value))
const label = computed(() => {
  const p = current.value?.path
  if (!p) return stations.value ? '无可见站点' : '加载中…'
  return p.slice(1).join(' · ')
})
function pick(id) { selectStation(id); open.value = false }
const onDoc = (e) => { if (root.value && !root.value.contains(e.target)) open.value = false }
const onKey = (e) => { if (e.key === 'Escape') open.value = false }
onMounted(() => { document.addEventListener('click', onDoc); document.addEventListener('keydown', onKey) })
onBeforeUnmount(() => { document.removeEventListener('click', onDoc); document.removeEventListener('keydown', onKey) })
</script>

<template>
  <div class="site" ref="root">
    <button type="button" class="site-btn" :aria-expanded="open" aria-haspopup="tree" :title="current?.path?.join(' / ')"
            @click="open = !open">
      <span>{{ label }}</span><span class="caret" aria-hidden="true">▾</span>
    </button>
    <div v-if="open" class="site-pop" role="tree" aria-label="选择站点">
      <template v-for="r in rows" :key="r.key">
        <button v-if="r.type === 'station'" type="button" role="treeitem" class="site-node site-st"
                :class="{ on: r.id === stationId }" :style="{ paddingLeft: 8 + r.lv * 12 + 'px' }"
                :aria-selected="r.id === stationId" @click="pick(r.id)">
          <span>{{ r.name }}</span>
          <small v-if="r.status === 'pending'" class="site-pending">等待接入</small>
          <span v-if="r.id === stationId" class="check" aria-hidden="true">✓</span>
        </button>
        <div v-else class="site-node site-grp" :class="`lv${Math.min(r.lv, 1)}`" :style="{ paddingLeft: 8 + r.lv * 12 + 'px' }"
             role="presentation">{{ r.name }}</div>
      </template>
      <div v-if="!rows.length" class="site-node site-grp">没有可见的站点</div>
    </div>
  </div>
</template>
