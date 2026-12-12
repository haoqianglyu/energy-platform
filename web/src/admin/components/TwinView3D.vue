<script setup>
// 管理平台里的 3D 预览（强哥 12-12：「2D 结束之后给一个 3D 的预览，不用非得去看板平台」）。
// 编辑器（草稿即时合并的图）、孪生图页签（正在看的那一份）、手机进编辑器链接时的只读预览都用它；只看不改。
// 渲染就是看板那个 Twin3D（components/twin，同一套模型库和取景），three.js 单独分包、切到 3D 才加载。
// 画质和看板总览卡片同一套规则（twin/quality.js）：电脑高档，手机低档；设备不够（twin3dOk() 为 false）入口不出。
// 出错（分包没加载出来 / WebGL 出错 / 太卡）不弹窗：emit('fallback', 原因)，由外面切回 2D 并把原因写出来。
import { defineAsyncComponent, computed } from 'vue'
import { theme } from '@/theme.js'
import { qualityOf } from '@/twin/quality.js'
import { env3d } from '../twin3d.js'

const props = defineProps({
  layout: Object, live: Object, selected: String,
  phone: { type: Boolean, default: false },   // 手机宽度：低档画质
})
const emit = defineEmits(['select', 'fallback'])
const Twin3D = defineAsyncComponent({
  loader: () => import('@/components/twin/Twin3D.vue'),
  onError(e, retry, fail) { console.warn('[twin3d] 3D 分包加载失败', e?.message || e); emit('fallback', '3D 没加载出来（网络中断或版本已更新），已切回 2D；刷新页面可再试'); fail() },
})
const quality = computed(() => { const e = env3d(); return e && qualityOf({ ...e, phone: e.phone || props.phone }) })
</script>

<template>
  <div class="relative overflow-hidden" data-testid="twin-3d-preview">
    <Twin3D v-if="layout && quality" :key="quality.tier" :layout="layout" :live="live" :selected="selected" :theme="theme" :quality="quality" views
      @select="(id) => emit('select', id)" @error="emit('fallback', '3D 不可用（WebGL 出错或上下文丢失），已切回 2D')"
      @slow="(ms) => emit('fallback', `这台电脑显示 3D 太卡（平均 ${ms} ms / 帧），已切回 2D`)" />
  </div>
</template>
