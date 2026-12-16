<script setup>
// 时长：数 + 单位，存成整秒。改单位 = 数不变、换单位。fallback = 没写时按多少秒算：打开时照它显示；删空了框先空着（好接着打），失焦还空着才填回它。
import { ref, watch } from 'vue'
import NumField from './NumField.vue'
import Pick from './Pick.vue'
import { UNITS, joinSecs, splitSecs } from '../../rule-draft.js'
const props = defineProps({ modelValue: { type: [Number, String], default: null }, label: { type: String, required: true }, path: { type: String, required: true }, bad: Boolean, fallback: { type: Number, default: null } })
const emit = defineEmits(['update:modelValue'])
const [n0, u0] = splitSecs(props.modelValue ?? props.fallback), n = ref(n0), unit = ref(u0)
watch(() => props.modelValue, (v) => { if (joinSecs(n.value, unit.value) !== (v ?? null)) [n.value, unit.value] = splitSecs(v ?? props.fallback) })
const put = () => emit('update:modelValue', joinSecs(n.value, unit.value))
function refill() { if (n.value === null && props.fallback !== null) { [n.value, unit.value] = splitSecs(props.fallback); put() } }
</script>
<template>
  <span class="inline-flex items-center gap-2"><NumField v-model="n" :aria-label="label" :aria-invalid="bad" :data-path="path" @update:model-value="put" @change="refill" />
    <Pick v-model="unit" class="w-24" :options="UNITS" :aria-label="`${label}的单位`" @update:model-value="put" /></span>
</template>
