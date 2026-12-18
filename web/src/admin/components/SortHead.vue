<script setup>
// 可点的表头（服务端排序）：点一下按 field 排，再点反向，第三下回默认排序。first = 'desc' 时先倒序（时间列）。
import { computed } from 'vue'
import { ArrowUp, ArrowDown, ChevronsUpDown } from '@lucide/vue'
const props = defineProps({ list: Object, field: String, label: String, first: { type: String, default: 'asc' } })
const asc = computed(() => props.list.sort === props.field), desc = computed(() => props.list.sort === `-${props.field}`)
function cycle() {
  const a = props.field, d = `-${props.field}`, [one, two] = props.first === 'desc' ? [d, a] : [a, d]
  props.list.sort = props.list.sort === one ? two : props.list.sort === two ? null : one
}
</script>

<template>
  <button type="button" class="-mx-1 inline-flex items-center gap-1 rounded px-1 hover:text-foreground max-sm:min-h-10" :aria-label="`按${label}排序`"
    :aria-sort="asc ? 'ascending' : desc ? 'descending' : 'none'" :data-testid="`sort-${field}`" @click="cycle">
    {{ label }}<ArrowUp v-if="asc" class="size-3.5" /><ArrowDown v-else-if="desc" class="size-3.5" /><ChevronsUpDown v-else class="size-3.5 opacity-40" />
  </button>
</template>
