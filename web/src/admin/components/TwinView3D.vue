<script setup>
// 管理平台里的 3D 预览（强哥 12-12：「2D 结束之后给一个 3D 的预览，不用非得去看板平台」；交互按 Fable 设计评审 12-12）。
// 编辑器（草稿即时合并的图）、孪生图页签（正在看的那一份）、手机进编辑器链接时的只读预览都用它；只看不改。
// 渲染就是看板那个 Twin3D（components/twin，同一套模型库和取景），three.js 单独分包、切到 3D 才加载。
// 画质和看板总览卡片同一套规则（twin/quality.js）：电脑高档（太卡自己降分辨率），手机低档；设备不够（twin3dOk() 为 false）入口不出。
// 加载态：区域保持原高度，转圈 +「正在加载 3D…」；4 秒还没好加一句「网络有点慢」和「回到 2D」（emit('back')）；15 秒算没加载出来。
// 出错（分包没加载出来 / 超时 / WebGL 出错 / 太卡）不弹窗：emit('fallback', 原因)，由外面切回进 3D 之前的样子并给「再试一次」。
// 异步组件每个实例各建一个：失败后再点 3D 会重新取分包（共用一个定义的话，失败的那次会被一直复用）。
// 「拖动旋转、滚轮缩放」是画面左上角的淡字（下边是预设视角条，手机上它占满一行），第一次动手后消失。
import { defineAsyncComponent, computed, ref, onBeforeUnmount, h } from 'vue'
import { LoaderCircle } from '@lucide/vue'
import { theme } from '@/theme.js'
import { qualityOf } from '@/twin/quality.js'
import { env3d } from '../twin3d.js'

const props = defineProps({
  layout: Object, live: Object, selected: String,
  phone: { type: Boolean, default: false },   // 手机宽度：低档画质
})
const emit = defineEmits(['select', 'fallback', 'back'])
const LOAD_SLOW_MS = 4000, LOAD_FAIL_MS = 15000
const loaded = ref(false), slow = ref(false), touched = ref(false)
let gone = false
const fail = (why) => { if (!gone) emit('fallback', why) }
const tSlow = setTimeout(() => { slow.value = true }, LOAD_SLOW_MS)
const tFail = setTimeout(() => { if (!loaded.value) fail('3D 没加载出来（网络太慢），已切回 2D') }, LOAD_FAIL_MS)
onBeforeUnmount(() => { gone = true; clearTimeout(tSlow); clearTimeout(tFail) })
const Twin3D = defineAsyncComponent({
  loader: () => import('@/components/twin/Twin3D.vue').then((m) => { loaded.value = true; clearTimeout(tFail); return m }),
  onError(e, retry, giveUp) { console.warn('[twin3d] 3D 分包加载失败', e?.message || e); fail('3D 没加载出来，已切回 2D'); giveUp() },
  errorComponent: { render: () => h('div') },
})
const quality = computed(() => { const e = env3d(); return e && qualityOf({ ...e, phone: e.phone || props.phone }) })
const hint = computed(() => (props.phone ? '单指旋转 · 双指缩放' : '拖动旋转 · 滚轮缩放'))
</script>

<template>
  <div class="relative overflow-hidden bg-[var(--tw-bg)]" role="img" aria-label="3D 预览（只看不改）" data-testid="twin-3d-preview" @pointerdown="touched = true" @wheel.passive="touched = true">
    <Twin3D v-if="layout && quality" :key="quality.tier" :layout="layout" :live="live" :selected="selected" :theme="theme" :quality="quality" views
      @select="(id) => emit('select', id)" @error="fail('3D 不可用（WebGL 出错），已切回 2D')"
      @slow="(ms) => fail(`这台设备显示 3D 太卡（平均 ${ms} ms / 帧），已切回 2D`)" />
    <div v-if="!loaded" class="absolute inset-0 flex flex-col items-center justify-center gap-2 text-[13px] text-muted-foreground" role="status" data-testid="twin-3d-loading">
      <LoaderCircle class="size-5 animate-spin" />正在加载 3D…
      <template v-if="slow"><span class="text-xs">网络有点慢</span>
        <button type="button" class="mt-1 inline-flex h-9 items-center rounded-md border bg-card px-3 font-medium text-foreground hover:bg-muted" data-testid="twin-3d-back" @click="emit('back')">回到 2D</button></template>
    </div>
    <span v-else-if="!touched" class="pointer-events-none absolute left-3 top-2.5 text-xs text-muted-foreground/80" data-testid="twin-3d-hint">{{ hint }}</span>
  </div>
</template>
