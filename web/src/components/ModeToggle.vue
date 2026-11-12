<script setup>
// 数据模式（看板）/ 展示模式（全屏孪生）切换，和主题切换并列；跟随当前站点
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { stationId } from '../store.js'
const route = useRoute()
const router = useRouter()
const display = computed(() => route.name === 'display')
const go = (d) => (d ? router.push({ name: 'display', query: { station: stationId.value } }) : router.push('/'))
</script>

<template>
  <div class="mode-seg" role="group" aria-label="模式">
    <button type="button" :aria-pressed="!display" @click="go(false)">数据模式</button>
    <button type="button" :aria-pressed="display" @click="go(true)">展示模式</button>
  </div>
</template>
