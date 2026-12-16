<script setup>
// 一条条件。直接改传进来的对象；换条件种类时由上一层整条换掉（@retype）。
import { computed } from 'vue'
import { Trash2 } from '@lucide/vue'
import NumField from './NumField.vue'
import Duration from './Duration.vue'
import Pick from './Pick.vue'
import PickMany from './PickMany.vue'
import PeriodFields from './PeriodFields.vue'
import FieldMsg from './FieldMsg.vue'
import { LEAVES, OPS, TARGET, devOpts, hasPoints, keyOpts, plain, stateOpts, unitOf, withCurrent } from '../../rule-draft.js'
const props = defineProps({ leaf: { type: Object, required: true }, path: { type: String, required: true }, lib: { type: Array, required: true }, targets: { type: Array, default: null }, bad: { type: Function, required: true } })
const emit = defineEmits(['retype', 'remove'])
const ids = (d) => (d === TARGET ? props.targets || [] : [d])
const on = computed(() => ids(props.leaf.device))
// 触发设备只有一台时，选「触发的那台」和直接选它没差别，不多给一项
const devs = computed(() => { const f = props.leaf.type === 'state' ? (d) => d.states.length > 0 : hasPoints
  return withCurrent([...(props.targets?.length > 1 || props.leaf.type === 'fresh' && props.targets ? [[TARGET, '触发的那台设备']] : []), ...devOpts(props.lib, f)], props.leaf.type === 'fresh' ? props.leaf.devices || [] : props.leaf.device) })
const known = computed(() => LEAVES.some(([k]) => k === props.leaf.type))
</script>
<template>
  <div class="relative rounded-lg border bg-card p-3" :data-path="path" tabindex="-1">
    <div class="flex items-center gap-2">
      <div class="flex min-w-0 flex-1 flex-col gap-2 md:flex-row md:flex-wrap md:items-center">
        <Pick :model-value="leaf.type" class="max-md:w-[calc(100%-2.75rem)] md:w-28" :options="LEAVES" hint="认不出的条件" aria-label="条件种类" :aria-invalid="bad(`${path}.type`)" :data-path="`${path}.type`" @update:model-value="(t) => emit('retype', t)" />
        <PeriodFields v-if="leaf.type === 'period'" :value="leaf" :path="path" :bad="bad" />
        <PickMany v-else-if="leaf.type === 'fresh'" v-model="leaf.devices" class="md:w-72" label="设备" :path="`${path}.devices`" :bad="bad(`${path}.devices`)" :options="devs" />
        <Pick v-else-if="known" v-model="leaf.device" class="md:w-44" :options="devs" hint="哪台设备" aria-label="哪台设备" :aria-invalid="bad(`${path}.device`)" :data-path="`${path}.device`" />
        <template v-if="leaf.type === 'compare'">
          <Pick v-model="leaf.key" class="md:w-32" :options="keyOpts(lib, on, leaf.key)" hint="哪个读数" aria-label="哪个读数" :aria-invalid="bad(`${path}.key`)" :data-path="`${path}.key`" />
          <div class="flex items-center gap-2"><Pick v-model="leaf.op" class="w-24 max-md:flex-1" :options="OPS" aria-label="比较" :aria-invalid="bad(`${path}.op`)" :data-path="`${path}.op`" /><NumField v-model="leaf.value" aria-label="数值" :aria-invalid="bad(`${path}.value`)" :data-path="`${path}.value`" /><span class="text-sm text-muted-foreground">{{ unitOf(lib, on, leaf.key) }}</span></div>
          <span v-if="leaf.agg === 'avg'" class="text-[13px] text-muted-foreground" data-testid="leaf-avg">按最近 {{ leaf.window_s / 60 }} 分钟的平均值，<button type="button" class="font-medium text-primary underline underline-offset-4 max-md:min-h-10" :data-path="`${path}.window_s`" @click="plain(leaf)">改成按当前读数</button></span>
        </template>
        <Pick v-else-if="leaf.type === 'state'" v-model="leaf.is" class="md:w-28" :options="stateOpts(lib, on, leaf.is)" aria-label="什么状态" :aria-invalid="bad(`${path}.is`)" :data-path="`${path}.is`" />
        <div v-else-if="leaf.type === 'fresh'" class="flex items-center gap-2 text-sm"><Duration :model-value="leaf.within_s" :fallback="180" label="多久内" :path="`${path}.within_s`" :bad="bad(`${path}.within_s`)" @update:model-value="(v) => (leaf.within_s = v)" /><span>内有数据</span></div>
      </div>
      <button type="button" aria-label="删掉这一条" class="flex size-9 shrink-0 items-center justify-center text-muted-foreground hover:text-foreground max-md:absolute max-md:top-3 max-md:right-2 max-md:size-11" @click="emit('remove')"><Trash2 class="size-4" /></button>
    </div>
    <FieldMsg :path="path" deep />
  </div>
</template>
