<script setup>
// 添加设备 · 带协议设备那套多出来的字段（P2-04a，开关 CATEGORY_FORMS）：所在区域（选填，区域接口在用电分类开关 ENERGY_CONFIG 后面，关着时不出），
// 和「这台设备有没有单独的电表」的提示：有的话配入后再加一块电表，在电表的「计量对象」里指回这台。
// 规格（带出额定参数）沿用公共部分的「规格」一级（P2-02）；规划说的「额定参数可改」后端配入接口不收，这一版不做。
import { computed } from 'vue'
import { areaTree } from '../energy.js'

const area = defineModel('area', { type: [String, Number], default: '' })
const props = defineProps({ refs: { type: Object, required: true }, showArea: Boolean })
const SEL = 'h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-2 text-sm shadow-xs disabled:cursor-not-allowed disabled:opacity-50 max-md:h-10 max-md:text-base dark:bg-input/30'
const areas = computed(() => areaTree(props.refs.areas))
</script>

<template>
  <div class="grid grid-cols-1 gap-3 border-t pt-4 sm:grid-cols-2" data-testid="device-form">
    <div v-if="showArea"><label class="mb-1.5 block text-xs text-muted-foreground" for="add-area">所在区域（选填）</label>
      <select id="add-area" v-model="area" :class="SEL" data-testid="df-area">
        <option value="">不填</option><option v-for="a in areas" :key="a.id" :value="String(a.id)">{{ a.path }}</option></select></div>
    <p class="text-xs text-muted-foreground sm:col-span-2 [overflow-wrap:anywhere]" data-testid="df-meter-hint">这台设备有单独的电表吗？有的话配入后再添加一块电表，在电表用电配置的「计量对象」里选这台设备。</p>
  </div>
</template>
