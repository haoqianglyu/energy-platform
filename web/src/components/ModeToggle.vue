<script setup>
// 数据模式（看板）⇄ 展示模式（全屏孪生）：一个醒目的主按钮（11-12 用户：原来的分段文字切换像一串字，容易被忽略）
// 数据模式时显示「展示模式」（立方体图标 + 强调色描边），展示模式时显示「返回数据模式」；跟随当前站点
// compact：只显示图标（手机页头，文字放 aria-label / title）
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { stationId } from '../store.js'
defineProps({ compact: { type: Boolean, default: false } })
const route = useRoute()
const router = useRouter()
const display = computed(() => route.name === 'display')
const label = computed(() => (display.value ? '返回数据模式' : '展示模式'))
const go = () => (display.value ? router.push('/') : router.push({ name: 'display', query: { station: stationId.value } }))
</script>

<template>
  <button type="button" class="mode-btn" :class="{ 'mode-btn-back': display, 'mode-btn-c': compact }" :aria-label="label" :title="display ? label : '进入展示模式：全屏 3D 孪生（大屏 / 展厅）'" @click="go">
    <svg v-if="!display" class="mode-ic" viewBox="0 0 20 20" aria-hidden="true"><path d="M10 2.2 17 6v8L10 17.8 3 14V6z" /><path d="M3 6l7 3.8L17 6M10 9.8v8" /></svg>
    <svg v-else class="mode-ic" viewBox="0 0 20 20" aria-hidden="true"><path d="M3 4.5h14v9H3zM7 16.5h6M10 13.5v3" /></svg>
    <span v-if="!compact" class="mode-txt">{{ label }}</span>
  </button>
</template>
