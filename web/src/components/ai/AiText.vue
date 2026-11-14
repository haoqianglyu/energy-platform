<script setup>
// AI 正文：数字按「平台计算」样式（等宽带底），后端核对不上的数字标「未核实」
import { computed } from 'vue'
import { splitNumbers } from '../../ai.js'
const props = defineProps({ text: { type: String, default: '' }, bad: { type: Array, default: () => [] } })
const segs = computed(() => splitNumbers(props.text, props.bad))
</script>
<template><template v-for="(s, i) in segs" :key="i"><template v-if="s.t === 'text'">{{ s.s }}</template><template v-else><span class="aiv" :class="{ bad: s.bad }" :title="s.bad ? '这个数字没能和平台计算结果对上，请人工核实' : '平台计算'">{{ s.n }}<small v-if="s.u">{{ s.u }}</small></span><span v-if="s.bad" class="ai-unv">未核实</span></template></template></template>
