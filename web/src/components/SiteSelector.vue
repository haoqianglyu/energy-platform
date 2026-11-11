<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'

// 层级：集团 → 分厂 → 空压站。一期只有一条，结构先按树写好。
const TREE = [
  { id: 'g1', name: '试点集团', children: [
    { id: 'f1', name: '试点站', children: [ { id: 'lab-sim', name: '1 号空压站' } ] },
  ] },
]
const current = ref('lab-sim')
const open = ref(false)
const root = ref(null)

const path = computed(() => {
  for (const g of TREE) for (const f of g.children) for (const s of f.children) if (s.id === current.value) return [g, f, s]
  return []
})
function pick(id) { current.value = id; open.value = false }
const onDoc = (e) => { if (root.value && !root.value.contains(e.target)) open.value = false }
onMounted(() => document.addEventListener('click', onDoc))
onBeforeUnmount(() => document.removeEventListener('click', onDoc))
</script>

<template>
  <div class="site" ref="root">
    <button type="button" class="site-btn" :aria-expanded="open" aria-haspopup="tree" @click="open = !open">
      <span>{{ path[1]?.name }} · {{ path[2]?.name }}</span><span class="caret" aria-hidden="true">▾</span>
    </button>
    <div v-if="open" class="site-pop" role="tree">
      <div v-for="g in TREE" :key="g.id" role="treeitem" aria-expanded="true">
        <div class="site-node lv0">{{ g.name }}</div>
        <div v-for="f in g.children" :key="f.id" role="group">
          <div class="site-node lv1">{{ f.name }}</div>
          <button v-for="s in f.children" :key="s.id" type="button" role="treeitem" class="site-node lv2"
                  :class="{ on: s.id === current }" :aria-selected="s.id === current" @click="pick(s.id)">
            {{ s.name }}<span v-if="s.id === current" class="check" aria-hidden="true">✓</span>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
